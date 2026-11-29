#!/usr/bin/env python3
"""Run one orchestration step in one call and print a compact JSON result.

``step`` routes a role, then runs it on Codex or OpenRouter through the existing wrappers, or
returns the Claude agent call (a script cannot launch a subagent), an OpenRouter question
(``ask``) or ``blocked``. Full output stays under ``.claude/orchestrator/runs/<task-id>/<NN>-<role>/``;
stdout is one JSON object of at most ``MAX_STDOUT`` characters. Exit 0 whenever a result was
produced (the status is inside), 2 for invalid configuration, 1 for an internal error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import route_engine
import write_handoff
from engine_state import TASK_ID_RE, ConfigError, load_config, load_synced_state, project_dir, redact
from model_map import ROUTES

SCRIPTS = Path(__file__).resolve().parent
PLUGIN = "cost-aware-orchestrator"
ROLES = ("implementation", "review", "style_review", "docs", "scout", "architecture", "research")
AGENTS = {"implementation": "implementer", "review": "reviewer", "style_review": "style-reviewer", "docs": "doc-updater",
          "scout": "scout", "architecture": "architect", "research": "researcher"}
WRITES = ("implementation", "docs")
MAX_STDOUT = 2000
WRAPPERS = {"codex": ["bash", str(SCRIPTS / "codex_with_fallback.sh")],
            "openrouter": [sys.executable, str(SCRIPTS / "openrouter_run.py")]}


def step_dir(task_id: str, role: str) -> Path:
    """A fresh ``<NN>-<role>`` directory; ``mkdir`` without ``exist_ok`` keeps parallel steps apart."""
    base = project_dir() / ".claude" / "orchestrator" / "runs" / task_id
    base.mkdir(parents=True, exist_ok=True)
    index = sum(1 for p in base.iterdir() if p.is_dir())
    while True:
        path = base / f"{index:02d}-{role}"
        try:
            path.mkdir()
            return path
        except FileExistsError:
            index += 1


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)


def snapshot(root: Path) -> dict:
    """Changed and untracked files outside ``.claude/`` mapped to a content hash ("" when deleted)."""
    diff = _git(root, "diff", "--name-only", "-z", "HEAD")
    if diff.returncode != 0:  # no commits yet
        diff = _git(root, "diff", "--name-only", "-z")
    names = set(diff.stdout.split("\0")) | set(_git(root, "ls-files", "--others", "--exclude-standard", "-z").stdout.split("\0"))
    out = {}
    for name in names:
        if name and not name.startswith(".claude/"):
            path = root / name
            out[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
    return out


def changed_files(before: dict, after: dict) -> list:
    return sorted(name for name, digest in after.items() if before.get(name) != digest)


def _tail(path: Path, chars: int) -> str:
    if not path.exists():
        return ""
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        handle.seek(max(0, handle.tell() - chars))
        return handle.read().decode("utf-8", "replace")


def run_wrapper(engine: str, routed: dict, prompt_file: Path, sandbox: str, log_dir: Path, env: dict) -> tuple:
    """Run the engine's wrapper on ``prompt_file``; returns ``(exit code, answer)``."""
    prefix = "CODEX" if engine == "codex" else "OPENROUTER"
    answer_file = log_dir / "answer.md"
    full = dict(os.environ, **env, **{f"{prefix}_MODEL": routed["model"], f"{prefix}_EFFORT": routed["effort"] or "",
                                      f"{prefix}_SANDBOX": sandbox, f"{prefix}_LAST_MESSAGE": str(answer_file)})
    with open(log_dir / "out", "w", encoding="utf-8") as out, open(log_dir / "err", "w", encoding="utf-8") as err:
        code = subprocess.run([*WRAPPERS[engine], str(prompt_file)], stdout=out, stderr=err, env=full,
                              cwd=project_dir(), check=False).returncode
    answer = answer_file.read_text(encoding="utf-8", errors="replace") if answer_file.exists() else _tail(log_dir / "out", 3000)
    return code, redact(answer)


def _slots(result: dict) -> list:
    """(container, key) pairs holding trimmable text."""
    slots = [(result, k) for k in ("answer", "error", "reason") if isinstance(result.get(k), str)]
    if isinstance(result.get("tests"), dict) and isinstance(result["tests"].get("tail"), str):
        slots.append((result["tests"], "tail"))
    for finding in result.get("findings") or []:
        slots += [(finding, k) for k in ("detail", "suggestion") if isinstance(finding.get(k), str)]
    return slots


def compact(result: dict) -> str:
    """The result as JSON within ``MAX_STDOUT``: trims the longest text first, then drops list tails."""
    result = json.loads(json.dumps(result))
    text = json.dumps(result)
    while len(text) > MAX_STDOUT:
        slots = [s for s in _slots(result) if len(s[0][s[1]]) > 40]
        if slots:
            obj, key = max(slots, key=lambda s: len(s[0][s[1]]))
            obj[key] = obj[key][:max(40, len(obj[key]) - (len(text) - MAX_STDOUT) - 10)] + "..."
        elif len(result.get("findings") or []) > 1:
            result["findings"].pop()
            result["truncated"] = True
        elif len(result.get("files_changed") or []) > 1:
            result["files_changed"].pop()
            result["truncated"] = True
        else:
            keep = ("status", "role", "engine", "model", "effort", "requires_human_review", "log_dir")
            return json.dumps(dict({k: result.get(k) for k in keep}, error="result too large; see log_dir"))[:MAX_STDOUT]
        text = json.dumps(result)
    return text


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _handoff(args: argparse.Namespace, log_dir: Path, target: str, objective: str, completed: str = "",
             remaining: str = "", test_output: str = "", name: str = "handoff.md") -> Path:
    """A handoff in the step directory; every text goes through a file so ``@``-prefixed text is never read as a path."""
    files = {k: _write(log_dir / f"{name}.{k}.txt", v) for k, v in
             (("objective", objective), ("completed", completed), ("remaining", remaining or objective), ("tests", test_output))}
    ns = argparse.Namespace(task_id=args.task_id, objective=f"@{files['objective']}", task_route=args.task_route,
                            source_engine="claude", target_engine=target, completed_work=f"@{files['completed']}",
                            remaining_work=f"@{files['remaining']}", relevant_file=args.relevant_file or [],
                            test_output=f"@{files['tests']}")
    config = load_config()
    return _write(log_dir / name, write_handoff.render(write_handoff.build_fields(ns, config, project_dir())))


def _route(args: argparse.Namespace, config: dict, exclude: tuple) -> dict:
    return route_engine.route(args.role, args.task_route, config, load_synced_state(config), task_key=args.task_id,
                              exclude=exclude, parent_task_id=args.parent_task_id, permission_mode=args.permission_mode,
                              headless=args.headless, task_type=args.task_type)


def step(args: argparse.Namespace) -> dict:
    config = load_config()
    root = project_dir()
    log_dir = step_dir(args.task_id, args.role)
    brief = redact(write_handoff.read_arg(args.brief)) if args.brief else ""
    routed = _route(args, config, tuple(args.exclude_engine or ()))
    result = {"role": args.role, "engine": routed["engine"], "model": routed["model"], "effort": routed["effort"],
              "requires_human_review": bool(routed.get("requires_human_review")), "fallback_events": [],
              "log_dir": str(log_dir)}
    offer = routed.get("openrouter_offer")
    if offer:
        subscription = {k: routed[k] for k in ("engine", "model", "effort")} if routed["engine"] != "none" else None
        return dict(result, status="ask", openrouter_offer=offer, subscription_route=subscription)
    if routed["engine"] == "none":
        return dict(result, status="blocked", reason=routed["reason"])
    if routed["engine"] == "claude":
        if args.handoff:
            prompt = (f"Read the orchestration handoff at {args.handoff}. Complete only its \"Remaining work\". "
                      "Do not redo anything listed under \"Do not redo\". Follow its constraints and output contract.")
        else:
            prompt = f"Read {_write(log_dir / 'brief.md', brief)} and do what it asks."
        return dict(result, status="agent", agent=f"{PLUGIN}:{AGENTS[args.role]}", prompt=prompt)
    before = snapshot(root)
    if args.handoff:
        prompt_file = Path(args.handoff)
    elif args.role == "implementation":
        prompt_file = _handoff(args, log_dir, routed["engine"], brief)
    else:
        prompt_file = _write(log_dir / "prompt.md", brief)
    code, answer = run_wrapper(routed["engine"], routed, prompt_file,
                               "workspace-write" if args.role in WRITES else "read-only", log_dir, {})
    result["files_changed"] = changed_files(before, snapshot(root))
    if code != 0:
        return dict(result, status="failed", error=redact(_tail(log_dir / "err", 1500) or answer[-1500:]))
    return dict(result, status="done", answer=answer)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("step", help="run one routed step")
    p.add_argument("--role", choices=ROLES, required=True)
    p.add_argument("--task-route", choices=ROUTES, required=True)
    p.add_argument("--task-id", required=True)
    p.add_argument("--task-type")
    p.add_argument("--parent-task-id")
    p.add_argument("--permission-mode")
    p.add_argument("--headless", action="store_true")
    what = p.add_mutually_exclusive_group()
    what.add_argument("--brief", help="what to do; @file reads a file")
    what.add_argument("--handoff", help="an existing handoff file")
    p.add_argument("--relevant-file", action="append")
    p.add_argument("--exclude-engine", action="append")
    p.add_argument("--no-tests", action="store_true")
    return parser


def main(argv: list | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not TASK_ID_RE.match(args.task_id) or (args.parent_task_id and not TASK_ID_RE.match(args.parent_task_id)):
        print(f"error: unsafe task id {args.task_id!r}", file=sys.stderr)
        return 2
    try:
        result = step(args)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - one internal-error code; never mistaken for a quota signal
        print(f"orchestrate failed: {redact(str(exc))[:300]}", file=sys.stderr)
        return 1
    print(compact(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
