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
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import engine_state
import route_engine
import write_handoff
from engine_state import ENGINES, TASK_ID_RE, ConfigError, load_config, load_synced_state, project_dir, redact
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
             remaining: str = "", test_output: str = "", name: str = "handoff.md", source: str = "claude") -> Path:
    """A handoff in the step directory; every text goes through a file so ``@``-prefixed text is never read as a path."""
    files = {k: _write(log_dir / f"{name}.{k}.txt", v) for k, v in
             (("objective", objective), ("completed", completed), ("remaining", remaining or objective), ("tests", test_output))}
    ns = argparse.Namespace(task_id=args.task_id, objective=f"@{files['objective']}", task_route=args.task_route,
                            source_engine=source, target_engine=target, completed_work=f"@{files['completed']}",
                            remaining_work=f"@{files['remaining']}", relevant_file=args.relevant_file or [],
                            test_output=f"@{files['tests']}")
    config = load_config()
    return _write(log_dir / name, write_handoff.render(write_handoff.build_fields(ns, config, project_dir())))


def _route(args: argparse.Namespace, config: dict, exclude: tuple) -> dict:
    return route_engine.route(args.role, args.task_route, config, load_synced_state(config), task_key=args.task_id,
                              exclude=exclude, parent_task_id=args.parent_task_id, permission_mode=args.permission_mode,
                              headless=args.headless, task_type=args.task_type)


def _state_cmd(*argv: str) -> None:
    """Run an ``engine_state.py`` command in process; its stdout is not part of this result."""
    with contextlib.redirect_stdout(io.StringIO()):
        if engine_state.main(list(argv)) != 0:
            raise RuntimeError(f"engine_state.py {argv[0]} failed")


def _limit(engine: str, code: int, log_dir: Path, task_id: str) -> str:
    """Mark an engine limited (42) or unavailable (44) and return the fallback reason."""
    if code == 44:
        lines = [ln for ln in _tail(log_dir / "out", 4000).splitlines() if ln.startswith("CODEX_UNAVAILABLE ")]
        cause = lines[-1].split()[1] if lines and len(lines[-1].split()) > 1 else "unavailable"
        _state_cmd("mark-unavailable", "--engine", engine, "--message", f"{cause} during {task_id}")
        return f"{engine} unavailable ({cause})"
    _state_cmd("mark-limit", "--engine", engine, "--message", f"{engine} usage limit during {task_id}")
    return f"{engine} usage limit"


def _paused(log_dir: Path) -> str:
    """The run id from the wrapper's own last ``OPENROUTER_PAUSED`` line (read only on exit 43)."""
    lines = [ln.split()[1] for ln in _tail(log_dir / "out", 4000).splitlines()
             if ln.startswith("OPENROUTER_PAUSED ") and len(ln.split()) > 1]
    return lines[-1] if lines else ""


def run_tests(config: dict, log_dir: Path) -> dict:
    """The configured test command's outcome, ``{"skipped": True}`` when none is configured."""
    command = (config.get("commands", {}).get("test") or "").strip()
    if not command:
        return {"skipped": True}
    with open(log_dir / "test.out", "w", encoding="utf-8") as out:
        code = subprocess.run(["bash", "-c", command], stdout=out, stderr=subprocess.STDOUT, cwd=project_dir(),
                              check=False).returncode
    return {"command": command, "exit_code": code, "passed": code == 0, "tail": redact(_tail(log_dir / "test.out", 1500))}


def _fix_pass(args: argparse.Namespace, config: dict, routed: dict, result: dict, brief: str, before: dict) -> dict:
    """Tests after a Codex/OpenRouter implementation, then one fix pass on the same engine when they fail."""
    log_dir = Path(result["log_dir"])
    tests = run_tests(config, log_dir)
    if tests.get("passed") is False:
        fix_dir = log_dir / "fix"
        fix_dir.mkdir()
        handoff = _handoff(args, fix_dir, routed["engine"], brief,
                           "The implementation is in the current diff; the project tests fail.",
                           "Make the failing tests pass with the smallest change. Do not rewrite or broaden the implementation.",
                           tests["tail"], name="fix-handoff.md", source=routed["engine"])
        code, _ = run_wrapper(routed["engine"], routed, handoff, "workspace-write", fix_dir, {})
        result["files_changed"] = changed_files(before, snapshot(project_dir()))
        if code in (42, 44):
            reason = _limit(routed["engine"], code, fix_dir, args.task_id)
            result["fallback_events"].append({"from": routed["engine"], "to": None, "reason": f"{reason} during fix"})
        elif code == 43:
            run = _paused(fix_dir)
            return dict(result, status="paused", run_id=run, requires_human_review=True, tests=tests,
                        resume=f"openrouter_run.py --resume {run}", stop=f"openrouter_run.py --stop {run}")
        else:
            tests = run_tests(config, fix_dir)
    if tests.get("passed") is False:
        result["requires_human_review"] = True
    return dict(result, tests=tests)


def step(args: argparse.Namespace) -> dict:
    config = load_config()
    root = project_dir()
    log_dir = step_dir(args.task_id, args.role)
    brief = redact(write_handoff.read_arg(args.brief)) if args.brief else ""
    tried = list(args.exclude_engine or ())
    events: list = []
    handoff = Path(args.handoff) if args.handoff else None
    if args.limited_engine:
        events.append({"from": args.limited_engine, "to": None, "reason": _limit(args.limited_engine, 42, log_dir, args.task_id)})
        tried.append(args.limited_engine)
        remaining = redact(write_handoff.read_arg(args.remaining))
        handoff = _handoff(args, log_dir, "codex", brief or remaining, redact(write_handoff.read_arg(args.completed)),
                           remaining, name=f"handoff-{args.limited_engine}.md", source=args.limited_engine)
    human = False
    while True:
        routed = _route(args, config, tuple(tried))
        human = human or bool(routed.get("requires_human_review"))
        if events and events[-1]["to"] is None and routed["engine"] != "none" and not routed.get("openrouter_offer"):
            events[-1]["to"] = routed["engine"]
        result = {"role": args.role, "engine": routed["engine"], "model": routed["model"], "effort": routed["effort"],
                  "requires_human_review": human, "fallback_events": events, "log_dir": str(log_dir)}
        offer = routed.get("openrouter_offer")
        if offer:
            subscription = {k: routed[k] for k in ("engine", "model", "effort")} if routed["engine"] != "none" else None
            return dict(result, status="ask", openrouter_offer=offer, subscription_route=subscription)
        if routed["engine"] == "none":
            return dict(result, status="blocked", reason=routed["reason"])
        if routed["engine"] == "claude":
            if handoff:
                prompt = (f"Read the orchestration handoff at {handoff}. Complete only its \"Remaining work\". "
                          "Do not redo anything listed under \"Do not redo\". Follow its constraints and output contract.")
            else:
                prompt = f"Read {_write(log_dir / 'brief.md', brief)} and do what it asks."
            return dict(result, status="agent", agent=f"{PLUGIN}:{AGENTS[args.role]}", prompt=prompt)
        engine = routed["engine"]
        before = snapshot(root)
        if handoff:
            prompt_file = handoff
        elif args.role == "implementation":
            prompt_file = _handoff(args, log_dir, engine, brief)
        else:
            prompt_file = _write(log_dir / "prompt.md", brief)
        code, answer = run_wrapper(engine, routed, prompt_file, "workspace-write" if args.role in WRITES else "read-only",
                                   log_dir, {})
        result["files_changed"] = changed_files(before, snapshot(root))
        if code in (42, 44):
            events.append({"from": engine, "to": None, "reason": _limit(engine, code, log_dir, args.task_id)})
            tried.append(engine)
            name = "Codex" if engine == "codex" else "OpenRouter"
            handoff = _handoff(args, log_dir, engine, brief,
                               f"{name} stopped at its usage limit; any partial changes are in the current diff.",
                               brief, name=f"handoff-{engine}.md", source=engine)
            continue
        if code == 43:
            run = _paused(log_dir)
            return dict(result, status="paused", run_id=run, requires_human_review=True,
                        resume=f"openrouter_run.py --resume {run}", stop=f"openrouter_run.py --stop {run}")
        _state_cmd("record-result", "--engine", engine, "--task-id", args.task_id, "--status", "success" if code == 0 else "failed")
        if code != 0:
            return dict(result, status="failed", error=redact(_tail(log_dir / "err", 1500) or answer[-1500:]))
        result = dict(result, status="done", answer=answer)
        if args.role == "implementation" and not args.no_tests:
            result = _fix_pass(args, config, routed, result, brief, before)
        return result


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
    p.add_argument("--limited-engine", choices=ENGINES, help="a Claude agent the caller ran hit its usage limit")
    p.add_argument("--completed", help="with --limited-engine: work done so far; @file reads a file")
    p.add_argument("--remaining", help="with --limited-engine: work left; @file reads a file")
    t = sub.add_parser("tests", help="run the configured test command")
    t.add_argument("--task-id", required=True)
    return parser


def main(argv: list | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "limited_engine", None) and not (args.completed and args.remaining):
        print("error: --limited-engine needs --completed and --remaining", file=sys.stderr)
        return 2
    parent = getattr(args, "parent_task_id", None)
    if not TASK_ID_RE.match(args.task_id) or (parent and not TASK_ID_RE.match(parent)):
        print(f"error: unsafe task id {args.task_id!r}", file=sys.stderr)
        return 2
    try:
        if args.command == "tests":
            result = {"status": "done", "tests": run_tests(load_config(), step_dir(args.task_id, "tests"))}
        else:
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
