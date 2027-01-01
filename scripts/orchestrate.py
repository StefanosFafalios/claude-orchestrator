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
import re
import subprocess
import sys
from pathlib import Path

import doc_rules
import engine_state
import route_engine
import write_handoff
from classify_task import FLOOR_ROUTES, classify
from engine_state import ENGINES, TASK_ID_RE, ConfigError, load_config, load_synced_state, project_dir, redact
from model_map import ROUTES

SCRIPTS = Path(__file__).resolve().parent
PLUGIN = "cost-aware-orchestrator"
ROLES = ("implementation", "review", "style_review", "docs", "scout", "architecture", "research")
AGENTS = {"implementation": "implementer", "review": "reviewer", "style_review": "style-reviewer", "docs": "doc-updater",
          "scout": "scout", "architecture": "architect", "research": "researcher"}
WRITES = ("implementation", "docs")
MAX_STDOUT = 2000
ANSWER_CHARS = 200_000  # findings JSON can be long; stdout is trimmed separately
TAIL_CHARS = 1200  # an agent run's stdout ends with its answer: small enough that the stdout cap never cuts the end
REVIEWS = ("review", "style_review")
SEVERITY = ("blocker", "high", "medium", "low")
MAIN_CATEGORIES = ("- correctness: regressions, edge cases, concurrency, missing tests\n"
                   "- efficiency: needless passes, repeated I/O or subprocesses, poor data structures, O(n^2)\n"
                   "- security: trust-boundary validation, injection, shell quoting, secrets, paths, data handling")
STYLE_CATEGORIES = ("- standards: the project's conventions and coding standards\n"
                    "- best-practice: idiomatic, maintainable code\n"
                    "- reduction: code, options or abstractions that can be deleted or simplified")
FINDINGS_FORMAT = ('{"findings": [{"severity": "...", "category": "...", "title": "...", "detail": "...", '
                   '"suggestion": "...", "file": "...", "line": 0}]}')
TRUNCATED = {"severity": "high", "category": "correctness", "title": "review truncated",
             "detail": "The reviewer hit its output limit; later findings are missing."}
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


def _head(path: Path, chars: int) -> str:
    if not path.exists():
        return ""
    with open(path, "rb") as handle:
        return handle.read(chars).decode("utf-8", "replace")


def _tail(path: Path, chars: int) -> str:
    if not path.exists():
        return ""
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        handle.seek(max(0, handle.tell() - chars))
        return handle.read().decode("utf-8", "replace")


def run_wrapper(engine: str, routed: dict, prompt_file: Path, sandbox: str, log_dir: Path, env: dict,
                argv: list | None = None) -> tuple:
    """Run the engine's wrapper on ``prompt_file`` (or ``argv`` as the whole command); returns ``(exit code, answer)``."""
    prefix = "CODEX" if engine == "codex" else "OPENROUTER"
    answer_file = log_dir / "answer.md"
    full = dict(os.environ, **env, **{f"{prefix}_MODEL": routed["model"], f"{prefix}_EFFORT": routed["effort"] or "",
                                      f"{prefix}_SANDBOX": sandbox, f"{prefix}_LAST_MESSAGE": str(answer_file)})
    with open(log_dir / "out", "w", encoding="utf-8") as out, open(log_dir / "err", "w", encoding="utf-8") as err:
        code = subprocess.run(argv or [*WRAPPERS[engine], str(prompt_file)], stdout=out, stderr=err, env=full,
                              cwd=project_dir(), check=False).returncode
    answer = answer_file.read_text(encoding="utf-8", errors="replace") if answer_file.exists() else ""
    if not answer.strip():
        # A single-call script prints just its answer (keep the start); an agent run ends with it (keep the end).
        answer = _head(log_dir / "out", ANSWER_CHARS) if argv else _tail(log_dir / "out", TAIL_CHARS)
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
            # Never longer than 40 afterwards, so a slot drops out of the filter instead of looping.
            obj[key] = obj[key][:max(37, len(obj[key]) - (len(text) - MAX_STDOUT) - 10)] + "..."
        elif len(result.get("findings") or []) > 1:
            result["findings"].pop()
            result["truncated"] = True
        elif len(result.get("files_changed") or []) > 1:
            result["files_changed"].pop()
            result["truncated"] = True
        else:
            short = {k: result.get(k) for k in ("status", "requires_human_review", "role", "engine", "effort", "model", "log_dir")}
            short["error"] = "result too large; see log_dir"
            while len(json.dumps(short)) > MAX_STDOUT:  # drop optional keys, never slice JSON
                short.pop(list(short)[-2])
            return json.dumps(short)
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
                              implementation_model=args.implementation_model, exclude=exclude, parent_task_id=args.parent_task_id, permission_mode=args.permission_mode,
                              headless=args.headless, task_type=args.task_type)


def _state_cmd(*argv: str) -> None:
    """Run an ``engine_state.py`` command in process; its stdout is not part of this result."""
    with contextlib.redirect_stdout(io.StringIO()):
        if engine_state.main(list(argv)) != 0:
            raise RuntimeError(f"engine_state.py {argv[0]} failed")


def _limit(engine: str, code: int, log_dir: Path, task_id: str, model: str = "") -> str:
    """Mark an engine limited (42) or unavailable (44), or just the model when it is unsupported, and return the fallback reason."""
    if code == 44:
        lines = [ln for ln in _tail(log_dir / "out", 4000).splitlines() if ln.startswith("CODEX_UNAVAILABLE ")]
        cause = lines[-1].split()[1] if lines and len(lines[-1].split()) > 1 else ""
        cause = cause if cause in ("logged_out", "model_unsupported", "launch_failed") else "unavailable"  # the wrapper's contract only
        if cause == "model_unsupported":
            _state_cmd("mark-model-unsupported", "--engine", engine, "--model", model)
            return f"{engine} model {model} unsupported"
        _state_cmd("mark-unavailable", "--engine", engine, "--message", f"{cause} during {task_id}")
        return f"{engine} unavailable ({cause})"
    _state_cmd("mark-limit", "--engine", engine, "--message", f"{engine} usage limit during {task_id}")
    return f"{engine} usage limit"


def _paused(log_dir: Path) -> dict:
    """Pause fields from the wrapper's own last ``OPENROUTER_PAUSED`` line (read only on exit 43)."""
    lines = [ln.split()[1] for ln in _tail(log_dir / "out", 4000).splitlines()
             if ln.startswith("OPENROUTER_PAUSED ") and len(ln.split()) > 1]
    run = lines[-1] if lines else ""
    window = ""
    if re.fullmatch(r"[0-9T]{15}-[0-9a-f]{6}", run):
        try:
            paused = project_dir() / ".claude" / "orchestrator" / "openrouter-runs" / run / "paused.json"
            window = str(json.loads(paused.read_text(encoding="utf-8")).get("window") or "")
        except (OSError, ValueError, AttributeError):
            pass  # the window only words the message
    return {"status": "paused", "run_id": run, "window": window, "requires_human_review": True,
            "resume": f"openrouter_run.py --resume {run}", "stop": f"openrouter_run.py --stop {run}"}


UNTRACKED_BUDGET = 200_000  # bytes of reported untracked files inlined per review


def review_request(objective: str, role: str, files: list, tests_text: str, style_skipped: bool, config: dict,
                   root: Path) -> str:
    """The whole review in one request: instructions, then the diff minus ``paths.exclude`` plus the untracked
    files reported changed; other untracked files (scratch, caches) are named, never inlined."""
    specs = ["--", "."] + [f":(exclude){p}" for p in config.get("paths", {}).get("exclude", [])] + [":(exclude).claude"]
    diff = _git(root, "diff", "-U10", "HEAD", *specs)
    if diff.returncode != 0:  # no commits yet
        diff = _git(root, "diff", "-U10", *specs)
    parts, budget, unshown = [diff.stdout], UNTRACKED_BUDGET, []
    reported = {os.path.normpath(os.path.relpath(os.path.join(root, f), root)) for f in files}
    names = [n for n in _git(root, "ls-files", "--others", "--exclude-standard", "-z", *specs).stdout.split("\0") if n]
    for name in names:
        if name not in reported:
            unshown.append(name)
            continue
        try:
            size = (root / name).lstat().st_size
        except OSError:
            size = budget + 1
        if size > budget:
            unshown.append(name)
            continue
        budget -= size
        parts.append(_git(root, "diff", "--no-index", "--", "/dev/null", name).stdout)  # exits 1 on success
    more = f", and {len(unshown) - 50} more" if len(unshown) > 50 else ""
    unshown_note = ("\nUntracked files not shown (not reported changed, or over the size budget): "
                    + ", ".join(json.dumps(n) for n in unshown[:50]) + more + "\n") if unshown else ""
    categories = STYLE_CATEGORIES if role == "style_review" else (
        MAIN_CATEGORIES + ("\n" + STYLE_CATEGORIES if style_skipped else ""))
    return redact(f"""Objective: {objective}
Files reported changed: {", ".join(files) or "(see diff)"}
Tests: {tests_text or "not reported"}

Review the uncommitted changes below. Return severity-ranked findings only (blocker, high, medium, low), each
tagged with one category:
{categories}
Give a concrete suggestion per finding. Skip pure taste. Do not implement anything.
Reply with only this JSON: {FINDINGS_FORMAT}

<diff>
{"".join(parts).strip() or "(no changes)"}
</diff>
{unshown_note}""" + _rules_tail(root, files + write_handoff.changed_names(root)))


def _rules_tail(root: Path, files: list) -> str:
    """The matching project rules as a trailing prompt section, or nothing."""
    text = doc_rules.section(root, files)
    return redact(f"\n{text}\n") if text else ""


def parse_findings(text: str) -> list | None:
    """The last decodable ``{"findings": [...]}`` object, or None; flags a review cut off at its token limit."""
    decoder = json.JSONDecoder()
    found = None
    for match in re.finditer(r'\{\s*"findings"', text):
        try:
            obj, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(obj.get("findings"), list) and all(isinstance(f, dict) for f in obj["findings"]):
            found = obj["findings"]
    if found is not None and "TRUNCATED at max_tokens" in text:
        found.append(dict(TRUNCATED))
    return found


def _rank(finding: dict) -> int:
    return SEVERITY.index(finding.get("severity")) if finding.get("severity") in SEVERITY else len(SEVERITY)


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
            reason = _limit(routed["engine"], code, fix_dir, args.task_id, routed["model"])
            result["fallback_events"].append({"from": routed["engine"], "to": None, "reason": f"{reason} during fix",
                                               "model": routed["model"]})
        elif code == 43:
            return dict(result, tests=tests, **_paused(fix_dir))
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
    query = redact(write_handoff.read_arg(args.query)) if args.query else ""
    if (args.role == "research" and not (args.handoff or args.limited_engine)
            and not (brief.strip() or query.strip())):
        raise ConfigError("research needs --brief or --query")
    if args.role == "research" and not query.strip():
        tried.append("openrouter")  # OpenRouter research sends only a generic query, never the task text
    events: list = []
    prompt_file = None  # reused across a fallback for every role but implementation
    handoff = Path(args.handoff) if args.handoff else None
    pending = None  # a limited caller's handoff, written once the engine that takes over is known
    if args.limited_engine:
        events.append({"from": args.limited_engine, "to": None, "reason": _limit(args.limited_engine, 42, log_dir, args.task_id)})
        tried.append(args.limited_engine)
        remaining = redact(write_handoff.read_arg(args.remaining))
        pending = (brief or remaining, redact(write_handoff.read_arg(args.completed)), remaining)
    human = False
    while True:
        routed = _route(args, config, tuple(tried))
        human = human or bool(routed.get("requires_human_review"))
        if events and events[-1]["to"] is None and routed["engine"] != "none" and not routed.get("openrouter_offer"):
            events[-1]["to"] = routed["engine"]
            if pending:
                handoff = _handoff(args, log_dir, routed["engine"], *pending, name=f"handoff-{args.limited_engine}.md",
                                   source=args.limited_engine)
                pending = None
        result = {"role": args.role, "engine": routed["engine"], "model": routed["model"], "effort": routed["effort"],
                  "requires_human_review": human, "fallback_events": events, "log_dir": str(log_dir)}
        if handoff:
            result["handoff"] = str(handoff)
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
                if args.role == "research" and query.strip():
                    prompt += f" The research question is in {_write(log_dir / 'query.txt', query)}."
            else:
                if args.role == "research" and query:
                    brief = (f"{brief}\n" if brief else "") + f"Research question: {query}\n"
                prompt = f"Read {_write(log_dir / 'brief.md', brief)} and do what it asks."
            return dict(result, status="agent", agent=f"{PLUGIN}:{AGENTS[args.role]}", prompt=prompt)
        engine = routed["engine"]
        before = snapshot(root)
        env, argv = {}, None
        # Research comes before the handoff: OpenRouter gets only the query, Codex keeps search and the question.
        if args.role == "research" and engine == "openrouter":
            argv = [sys.executable, str(SCRIPTS / "research_run.py"), "--query-file", str(_write(log_dir / "query.txt", query)),
                    "--model", routed["model"]] + (["--effort", routed["effort"]] if routed["effort"] else [])
        elif args.role == "research":
            env["CODEX_SEARCH"] = "1"
            task = redact((root / handoff).read_text(encoding="utf-8")) if handoff else brief
            prompt_file = _write(log_dir / "prompt.md", (
                f"Task ({args.task_route}): {task}\n" + (f"Research question: {query}\n" if query else "") +
                "\nFind the outside knowledge this task needs (current docs, API facts, recent changes) and return a short "
                "sourced report. Search only with generic queries: never include code, paths, project names or secrets."))
        elif handoff:
            prompt_file = handoff
        elif args.role == "implementation":
            prompt_file = _handoff(args, log_dir, engine, brief)
            result["handoff"] = str(prompt_file)
        elif args.role in REVIEWS:
            tests_text = redact(write_handoff.read_arg(args.test_output)) if args.test_output else ""
            prompt_file = prompt_file or _write(log_dir / "request.md", review_request(
                brief, args.role, args.relevant_file or [], tests_text, args.style_skipped, config, root))
            if engine == "openrouter":
                argv = [sys.executable, str(SCRIPTS / "review_run.py"), str(prompt_file)]
        elif args.role == "docs":
            prompt_file = prompt_file or _write(log_dir / "prompt.md", _docs_prompt(brief))
        else:
            prompt_file = prompt_file or _write(log_dir / "prompt.md",
                                                brief + _rules_tail(root, (args.relevant_file or []) + write_handoff.changed_names(root)))
        code, answer = run_wrapper(engine, routed, prompt_file, "workspace-write" if args.role in WRITES else "read-only",
                                   log_dir, env, argv)
        result["files_changed"] = changed_files(before, snapshot(root))
        if code in (42, 44):
            events.append({"from": engine, "to": None, "reason": _limit(engine, code, log_dir, args.task_id, routed["model"]),
                           "model": routed["model"]})
            tried.append(engine)
            if args.role == "implementation":
                name = "Codex" if engine == "codex" else "OpenRouter"
                handoff = _handoff(args, log_dir, engine, brief,
                                   f"{name} stopped at its usage limit; any partial changes are in the current diff.",
                                   brief, name=f"handoff-{engine}.md", source=engine)
            continue
        if code == 43:
            return dict(result, **_paused(log_dir))
        _state_cmd("record-result", "--engine", engine, "--task-id", args.task_id, "--status", "success" if code == 0 else "failed")
        if code != 0:
            return dict(result, status="failed", error=redact(_tail(log_dir / "err", 1500) or answer[-1500:]))
        if args.role in REVIEWS:
            findings = parse_findings(answer)
            if findings is None:
                return dict(result, status="failed", requires_human_review=True,
                            error="the reviewer returned no findings JSON; its answer is in log_dir")
            return dict(result, status="done", findings=sorted(findings, key=_rank))
        result = dict(result, status="done", answer=answer)
        if args.role == "implementation" and not args.no_tests:
            result = _fix_pass(args, config, routed, result, brief, before)
        return result


TASK_TIERS = ("standard", "complex", "critical")
MAX_TASKS = 8
SUB_ID_RE = re.compile(r"t\d{1,2}")
TYPE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")


def parse_tasks(text: str) -> list | None:
    """The last decodable ``{"tasks": [...]}`` object whose items are all objects, or None."""
    decoder = json.JSONDecoder()
    found = None
    for match in re.finditer(r'\{\s*"tasks"', text):
        try:
            obj, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(obj.get("tasks"), list) and all(isinstance(t, dict) for t in obj["tasks"]):
            found = obj["tasks"]
    return found


def _relative(path: str) -> bool:
    """A project-relative path: not absolute, not home-relative, no '..' with either separator."""
    posix = path.replace("\\", "/")
    return bool(path) and not posix.startswith(("/", "~")) and not re.match(r"[A-Za-z]:", posix) and ".." not in posix.split("/")


def _task_error(task: dict, seen: list, parent: str) -> str | None:
    tid = task.get("id")
    if not isinstance(tid, str) or not SUB_ID_RE.fullmatch(tid) or tid in seen:
        return f"bad or duplicate id {str(tid)[:20]!r}"
    if not isinstance(task.get("goal"), str) or not task["goal"].strip():
        return f"{tid}: no goal"
    if task.get("tier") not in TASK_TIERS:
        return f"{tid}: tier must be one of {', '.join(TASK_TIERS)}"
    if task.get("type") is not None and not (isinstance(task["type"], str) and TYPE_RE.fullmatch(task["type"])):
        return f"{tid}: bad type"
    files = task.get("files") or []
    if not isinstance(files, list) or not all(isinstance(f, str) and _relative(f) for f in files):
        return f"{tid}: each file must be a relative path without '..'"
    deps = task.get("depends_on") or []
    if not isinstance(deps, list) or not all(d in seen for d in deps):
        return f"{tid}: depends_on must name earlier tasks"
    if not TASK_ID_RE.match(f"{parent}.{tid}"):
        return f"{tid}: sub-task id {parent}.{tid} is not a valid task id"
    return None


def validate_tasks(tasks: list, route: str, parent: str) -> tuple:
    """``(tasks, notes, reason)``: normalized tasks and the clamps applied, or a reason not to split."""
    if ROUTES.index(route) < ROUTES.index("complex"):
        return [], [], f"route {route} is never split"
    if not tasks:
        return [], [], "no task list"
    if len(tasks) == 1:
        return [], [], "one task"
    if len(tasks) > MAX_TASKS:
        return [], [], f"at most {MAX_TASKS} tasks"
    cap = min(route, "critical", key=ROUTES.index)
    out, notes, seen = [], [], []
    for task in tasks:
        error = _task_error(task, seen, parent)
        if error:
            return [], [], error
        tid, tier, files = task["id"], task["tier"], [redact(f) for f in task.get("files") or []]
        seen.append(tid)
        if ROUTES.index(tier) > ROUTES.index(cap):
            notes.append(f"{tid}: {tier} capped at {cap}")
            tier = cap
        # The floor wins over the cap: a sub-goal naming a critical area is never cheaper than it.
        floor = classify(task["goal"] + " " + " ".join(files))["route"]
        if floor in FLOOR_ROUTES and ROUTES.index(floor) > ROUTES.index(tier):
            notes.append(f"{tid}: {tier} raised to {floor} by the keyword floor")
            tier = floor
        out.append({"id": tid, "sub_task_id": f"{parent}.{tid}", "goal": redact(task["goal"].strip()), "tier": tier,
                    "type": task.get("type"), "files": files, "depends_on": list(task.get("depends_on") or []),
                    "acceptance": redact(str(task.get("acceptance") or "")), "status": "pending", "models": []})
    return out, notes, None


def _docs_prompt(brief: str) -> str:
    """A docs brief for Codex/OpenRouter: the doc-updater rules (unless the caller already included them) first."""
    text = (SCRIPTS.parent / "agents" / "doc-updater.md").read_text(encoding="utf-8")
    rules = text.split("---\n", 2)[2].split("\n## Reporting")[0].strip()
    if rules in brief:
        return brief
    return f"{rules}\n\n{brief}\nPrint that JSON as your last line."


def plan_root(parent: str) -> Path:
    return project_dir() / ".claude" / "orchestrator" / "runs" / parent


def _save_plan(path: Path, plan: dict) -> None:
    tmp = path.with_suffix(".tmp")
    _write(tmp, json.dumps(plan, indent=1))
    os.replace(tmp, path)


def _next_task(plan: dict) -> dict | None:
    """The first pending task whose dependencies are done, as the caller's next object."""
    done = {t["id"] for t in plan["tasks"] if t["status"] == "done"}
    for task in plan["tasks"]:
        if task["status"] == "pending" and set(task["depends_on"]) <= done:
            nxt = {"id": task["id"], "sub_task_id": task["sub_task_id"], "tier": task["tier"],
                   "brief": str(plan_root(plan["parent"]) / "tasks" / f"{task['id']}.md")}
            if task["type"]:
                nxt["type"] = task["type"]
            return nxt
    return None


def _brief(plan: dict, task: dict) -> str:
    lines = []
    if plan["objective"]:
        lines += ["Overall objective:", plan["objective"], ""]
    lines.append(f"Your task ({task['id']}, {task['tier']}): {task['goal']}")
    if task["files"]:
        lines.append("Files: " + ", ".join(task["files"]))
    lines.append(f"Done when: {task['acceptance'] or 'the tests pass'}")
    lines += [f"Not yours: {t['id']}: {t['goal']}" for t in plan["tasks"] if t is not task]
    lines.append("Do only this task and leave the test suite passing.")
    return "\n".join(lines) + "\n"


def plan_create(args: argparse.Namespace) -> dict:
    root = plan_root(args.task_id)
    path = root / "plan.json"
    if path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        if any(t.get("status") != "done" for t in old.get("tasks", [])):
            return {"status": "failed", "reason": f"an unfinished plan exists for {args.task_id}"}
    try:
        text = write_handoff.read_arg(args.plan)
    except OSError:
        text = ""
    tasks, notes, reason = validate_tasks(parse_tasks(text) or [], args.task_route, args.task_id)
    if reason:
        return {"status": "no_split", "reason": reason}
    objective = redact(write_handoff.read_arg(args.objective)) if args.objective else ""
    plan = {"parent": args.task_id, "route": args.task_route, "objective": objective, "notes": notes, "tasks": tasks}
    briefs = root / "tasks"
    if briefs.exists():  # a finished earlier plan under this id
        for old_brief in briefs.glob("*.md"):
            old_brief.unlink()
    briefs.mkdir(parents=True, exist_ok=True)
    for task in tasks:
        _write(briefs / f"{task['id']}.md", _brief(plan, task))
    _save_plan(path, plan)
    listed = [dict({"id": t["id"], "tier": t["tier"], "depends_on": t["depends_on"]}, **({"type": t["type"]} if t["type"] else {}))
              for t in tasks]
    result = {"status": "split", "plan": str(path), "tasks": listed, "notes": notes, "next": _next_task(plan)}
    if len(json.dumps(result)) > MAX_STDOUT:  # compact would trim the paths first; the notes are in plan.json
        result["notes"] = [f"{len(notes)} notes in plan.json"]
    return result


def plan_next(args: argparse.Namespace) -> dict:
    """Mark ``--done`` (idempotent; new models are added) and return the next task, or ``complete``."""
    path = plan_root(args.task_id) / "plan.json"
    if not path.exists():
        return {"status": "failed", "reason": f"no plan for {args.task_id}"}
    plan = json.loads(path.read_text(encoding="utf-8"))
    if args.done:
        task = next((t for t in plan["tasks"] if t["id"] == args.done), None)
        if task is None:
            return {"status": "failed", "reason": f"no task {args.done[:20]!r} in the plan"}
        waiting = [d for d in task["depends_on"] if d not in {t["id"] for t in plan["tasks"] if t["status"] == "done"}]
        if waiting:
            return {"status": "failed", "reason": f"{task['id']} depends on unfinished {', '.join(waiting)}"}
        if task["status"] != "done" and all(t["status"] == "done" or t is task for t in plan["tasks"]):
            plan["reviewed"] = False  # the last task: the plan now waits for its review
        task["status"] = "done"
        task["models"] += [m for m in dict.fromkeys(redact(m) for m in args.model or ()) if m not in task["models"]]
        _save_plan(path, plan)
    elif args.model and _next_task(plan):  # a stopped task's writers: it stays pending, but they never review it
        task = next(t for t in plan["tasks"] if t["id"] == _next_task(plan)["id"])
        task["models"] += [m for m in dict.fromkeys(redact(m) for m in args.model) if m not in task["models"]]
        _save_plan(path, plan)
    task = _next_task(plan)
    if args.reviewed:  # the final review ran: a rerun with this id plans afresh instead of reviewing again
        if task:
            return {"status": "failed", "reason": f"{task['id']} is still pending"}
        plan["reviewed"] = True
        _save_plan(path, plan)
    done = [t["id"] for t in plan["tasks"] if t["status"] == "done"]
    models = list(dict.fromkeys(m for t in plan["tasks"] for m in t["models"]))
    if task:
        return {"status": "next", "task": task, "done": done, "route": plan["route"], "implementation_models": models}
    # A task the keyword floor raised above the overall tier makes the whole change that tier for review.
    top = max((t["tier"] for t in plan["tasks"]), key=ROUTES.index)
    return {"status": "complete", "implementation_models": models, "done": done, "top_tier": top,
            "route": plan["route"], "reviewed": plan.get("reviewed", True)}  # no key: finished before the mark existed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("step", help="run one routed step")
    p.add_argument("--role", choices=ROLES, required=True)
    p.add_argument("--task-route", choices=ROUTES, required=True)
    p.add_argument("--task-id", required=True)
    p.add_argument("--task-type")
    p.add_argument("--parent-task-id", action="append")
    p.add_argument("--permission-mode")
    p.add_argument("--headless", action="store_true")
    what = p.add_mutually_exclusive_group()
    what.add_argument("--brief", help="what to do; @file reads a file")
    what.add_argument("--handoff", help="an existing handoff file")
    p.add_argument("--relevant-file", action="append")
    p.add_argument("--exclude-engine", action="append")
    p.add_argument("--no-tests", action="store_true")
    p.add_argument("--implementation-model", action="append", help="review/style: every model that wrote code")
    p.add_argument("--style-skipped", action="store_true", help="the main review also covers style")
    p.add_argument("--test-output", help="review/style: test output; @file reads a file")
    p.add_argument("--query", help="research: the generic query; @file reads a file")
    p.add_argument("--limited-engine", choices=ENGINES, help="a Claude agent the caller ran hit its usage limit")
    p.add_argument("--completed", help="with --limited-engine: work done so far; @file reads a file")
    p.add_argument("--remaining", help="with --limited-engine: work left; @file reads a file")
    pl = sub.add_parser("plan", help="store an architect task list, or walk it")
    pl.add_argument("--task-id", required=True)
    pl.add_argument("--task-route", choices=ROUTES)
    walk = pl.add_mutually_exclusive_group()
    walk.add_argument("--plan", help="the architect's reply; @file reads a file")
    walk.add_argument("--next", action="store_true", help="print the next task (after --done)")
    pl.add_argument("--done", help="with --next: the task that just finished")
    pl.add_argument("--model", action="append", help="with --next: every model that wrote the --done task's code "
                                                     "(without --done: the pending task's, when it stopped)")
    pl.add_argument("--reviewed", action="store_true", help="with --next: the final review of a complete plan ran")
    pl.add_argument("--objective", help="the overall objective; @file reads a file")
    t = sub.add_parser("tests", help="run the configured test command")
    t.add_argument("--task-id", required=True)
    return parser


def main(argv: list | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "limited_engine", None) and not (args.completed and args.remaining):
        print("error: --limited-engine needs --completed and --remaining", file=sys.stderr)
        return 2
    if args.command == "plan" and (not (args.next or (args.plan and args.task_route))
                                   or ((args.done or args.model or args.reviewed) and not args.next)):
        print("error: plan needs --plan with --task-route, or --next [--done <id> [--model <m>]] [--reviewed]", file=sys.stderr)
        return 2
    parents = getattr(args, "parent_task_id", None) or []
    if not TASK_ID_RE.match(args.task_id) or not all(TASK_ID_RE.match(p) for p in parents):
        print(f"error: unsafe task id {args.task_id!r}", file=sys.stderr)
        return 2
    try:
        if args.command == "tests":
            result = {"status": "done", "tests": run_tests(load_config(), step_dir(args.task_id, "tests"))}
        elif args.command == "plan":
            result = plan_next(args) if args.next else plan_create(args)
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
