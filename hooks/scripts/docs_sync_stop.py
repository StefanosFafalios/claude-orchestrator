#!/usr/bin/env python3
"""Stop hook: make the session deal with instruction docs its change made stale.

Runs ``docs_check.check`` on the working tree. In ``block`` mode (the default) a change-related dead
path blocks the stop up to three times per session, then stays silent; each doc to review blocks
once per session; older dead paths in untouched docs get one notice. More changed files than
``docs_sync.coverage_hint`` that no doc covers get one notice suggesting the coverage audit; it never
blocks. ``report`` mode only prints notices. The UserPromptSubmit hook records ``HEAD`` per session
(``record_turn_start``); when it is still an ancestor of ``HEAD`` the check runs ``--since`` it, so commits made during
the turn count too. Session state lives in ``.claude/orchestrator/docs-sync/<session_id>.json``. No git, no
instruction docs, ``stop_hook: off`` or ``automatic: false``: silent. Any error: a one-line notice.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import docs_check  # noqa: E402
from engine_state import load_config  # noqa: E402

PLUGIN = "cost-aware-orchestrator"
REF = re.compile(r"[0-9a-f]{40,64}")
SAFE_SESSION = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
MAX_DEAD_BLOCKS = 3
MAX_LINES = 20
STATE_DAYS = 7
# A cold cheap agent beats the session model re-reading docs; a one-line fix already in context is cheaper inline.
DOCS_MESSAGE = ("Docs sync required: the changed code is described in these docs. When more than one doc is listed "
                "or the fix needs reading, run `/cost-aware-orchestrator:docs-sync` or dispatch the cheap `doc-updater` "
                "agent on the docs below; fix inline only a one-line change you already have in context. Update what "
                "the change made stale, then state which docs were updated and which were verified unchanged. "
                "This list blocks once.")
AGENT_FILES = Path(__file__).resolve().parents[2] / "scripts" / "agent_files.py"
MIRROR_MESSAGE = ("Generated Codex agents no longer match their Claude agent files. Run "
                  f"`python3 \"{AGENT_FILES}\" --apply --kind agent` to regenerate them. This list blocks once.")
DEAD_MESSAGE = ("Docs sync required: these docs cite paths that no longer exist. Correct each path to the file's "
                "new location, or restore the file if it was removed by mistake.")


def _lines(entries: list) -> str:
    shown = entries[:MAX_LINES]
    extra = [f"  (+{len(entries) - MAX_LINES} more)"] if len(entries) > MAX_LINES else []
    return "\n".join(shown + extra)


def _normal(state: dict) -> dict:
    return {"seen_docs": list(state.get("seen_docs", [])), "dead": dict(state.get("dead", {})),
            "dead_noticed": bool(state.get("dead_noticed")), "mirrors_seen": list(state.get("mirrors_seen", [])),
            "coverage_noticed": bool(state.get("coverage_noticed")),
            "turn_start": str(state.get("turn_start") or "")}


def decide(result: dict, state: dict, mode: str, coverage_hint: int = 10) -> tuple:
    """``(hook output or None, new state)`` for one stop; pure, so every rule is testable without git."""
    state = _normal(state)
    related = [d for d in result["dead_paths"] if d["related"]]
    unrelated = [d for d in result["dead_paths"] if not d["related"]]
    keys = {f"{d['doc']}|{d['path']}": d for d in related}
    state["dead"] = {k: n for k, n in state["dead"].items() if k in keys}  # a fixed path is forgotten
    notes = []
    if unrelated and not state["dead_noticed"]:
        state["dead_noticed"] = True
        notes.append(f"[{PLUGIN}] {len(unrelated)} older dead path(s) in instruction docs; "
                     "see docs_check.py report.")
    uncovered = result.get("uncovered", [])
    if coverage_hint and len(uncovered) > coverage_hint and not state["coverage_noticed"]:
        state["coverage_noticed"] = True  # never a reason to block: one suggestion per session
        notes.append(f"[{PLUGIN}] {len(uncovered)} changed files no doc covers; "
                     "consider /cost-aware-orchestrator:docs-coverage.")
    if mode == "block":
        blocking = [k for k in sorted(keys) if state["dead"].get(k, 0) < MAX_DEAD_BLOCKS]
        if blocking:
            for k in blocking:
                state["dead"][k] = state["dead"].get(k, 0) + 1
            reason = DEAD_MESSAGE + "\n" + _lines([f"  {keys[k]['doc']}  <-  dead path {keys[k]['path']}" for k in blocking])
            if any(state["dead"][k] >= MAX_DEAD_BLOCKS for k in blocking):
                reason += ("\nThis is the third block for some of these paths: the hook will stop blocking on them "
                           "for this session so the user can take over.")
            return _out(reason, notes), state
    new = [d for d in result["docs_to_review"] if d["doc"] not in state["seen_docs"]]
    state["seen_docs"] += sorted({d["doc"] for d in new})
    if new and mode == "block":
        return _out(DOCS_MESSAGE + "\n" + _lines([f"  {d['doc']}  <-  {d['why']} {d['path']}" for d in new]), notes), state
    stale = result.get("stale_mirrors", [])
    state["mirrors_seen"] = [t for t in state["mirrors_seen"] if t in {m["target"] for m in stale}]  # fixed: forgotten
    mirrors = [m for m in stale if m["target"] not in state["mirrors_seen"]]
    state["mirrors_seen"] += sorted({m["target"] for m in mirrors})
    if mirrors and mode == "block":
        reason = MIRROR_MESSAGE.replace(" This list", "\n" + _lines([f"  {m['target']}  <-  {m['source']}" for m in mirrors])
                                        + "\nThis list")
        return _out(reason, notes), state
    if mirrors and mode == "report":
        notes.append(f"[{PLUGIN}] {len(mirrors)} generated Codex agent mirror(s) out of date; run agent_files.py --apply.")
    if mode == "report" and (new or related):
        notes.append(f"[{PLUGIN}] docs check: {len(related)} dead path(s), {len({d['doc'] for d in new})} doc(s) "
                     "to review; see docs_check.py report.")
    return ({"systemMessage": " ".join(notes)} if notes else None), state


def _out(reason: str, notes: list) -> dict:
    out = {"decision": "block", "reason": reason}
    if notes:
        out["systemMessage"] = " ".join(notes)
    return out


def _save(directory: Path, session: str, state: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    ignore = directory / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")  # session state never shows in git status
    tmp = directory / f".{session}.tmp"
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, directory / f"{session}.json")
    cutoff = time.time() - STATE_DAYS * 86400
    for old in directory.glob("*.json"):
        if old.stat().st_mtime < cutoff:
            old.unlink()


def record_turn_start(root: Path, session: str) -> None:
    """UserPromptSubmit: remember ``HEAD`` so the Stop check sees commits made this turn; silent on any failure."""
    if not SAFE_SESSION.fullmatch(session):
        return
    try:
        config = load_config(root)
        if docs_check.settings(config)["stop_hook"] == "off" or config.get("automatic") is False:
            return
        # An unborn HEAD fails rev-parse and records nothing; the short timeout keeps the prompt fast.
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, timeout=5,
                              check=True).stdout.strip()
        directory = root / ".claude" / "orchestrator" / "docs-sync"
        try:
            state = json.loads((directory / f"{session}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        if state.get("turn_start") != head:
            _save(directory, session, {**_normal(state), "turn_start": head})
    except Exception:  # noqa: BLE001 - recording is best effort; the Stop check falls back to the working tree
        pass


def _since(root: Path, ref: str) -> str:
    """``ref`` when it is an ancestor of ``HEAD`` (not rewritten away), else ``HEAD``."""
    try:
        if REF.fullmatch(ref) and docs_check._run_git(root, "merge-base", "--is-ancestor", ref, "HEAD").returncode == 0:
            return ref
    except (docs_check.GitError, subprocess.TimeoutExpired):  # no git: check() reports that itself
        pass
    return "HEAD"


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        payload = {}
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd())
    try:
        config = load_config(root)
        opts = docs_check.settings(config)
        mode = opts["stop_hook"]
        if mode == "off" or config.get("automatic") is False:
            return 0
        session = str(payload.get("session_id") or "")
        directory = root / ".claude" / "orchestrator" / "docs-sync"
        state: dict = {"dead_noticed": True, "coverage_noticed": True}  # no state: a one-time notice would repeat
        if SAFE_SESSION.fullmatch(session):
            try:
                state = json.loads((directory / f"{session}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
        else:
            mode = "report"  # no state to count blocks with: never block
        result = docs_check.check(root, base=_since(root, str(state.get("turn_start") or "")), config=config)
        if result.get("skipped") or not result["doc_count"]:
            return 0
        out, new_state = decide(result, state, mode, opts["coverage_hint"])
        if SAFE_SESSION.fullmatch(session) and new_state != _normal(state):
            _save(directory, session, new_state)
    except Exception as exc:  # noqa: BLE001 - a hook must never fail the stop
        out = {"systemMessage": f"[{PLUGIN}] docs check skipped: {str(exc)[:200]}"}
    if out:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
