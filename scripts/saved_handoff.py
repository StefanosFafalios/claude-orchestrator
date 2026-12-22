#!/usr/bin/env python3
"""Save a handoff on demand, then list or show saved handoffs to resume from.

``save`` reads the session's notes on stdin, one ``## <heading>`` per section in ``SECTIONS``, and writes
``write_handoff.py``'s document plus the decisions and the git state. ``show`` says what changed since then.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import write_handoff
from engine_state import TASK_ID_RE, ConfigError, load_config, now_iso, project_dir, redact
from model_map import ROUTES

SECTIONS = {"Objective": True, "Completed work": True, "Decisions": True, "Remaining work": True,
            "Relevant files": False, "Test output": False}  # name: required
HEADING = re.compile(rf"^## ({'|'.join(SECTIONS)})[ \t]*$", re.M)
MARK, MARK_END = "<!-- saved-handoff ", " -->"
META_KEYS = ("task_id", "task_route", "objective", "saved_at")
GIT_KEYS = ("branch", "head", "tree")
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
# The plugin's own state changes on every prompt and must not count as the user's work.
WORK_ONLY = ("--", ":/", ":(top,exclude,glob)**/.claude/orchestrator/**", ":(top,exclude,glob)**/.claude/engine-state.json*")


class HandoffError(Exception):
    """The notes or the saved handoff cannot be used."""


def parse_notes(text: str) -> dict:
    parts = HEADING.split(text)
    names = parts[1::2]
    # Other "## " lines go one level down, or they would pass for sections of the written document.
    notes = {name: re.sub(r"^## ", "### ", body, flags=re.M).strip() for name, body in zip(names, parts[2::2])}
    if parts[0].strip() or len(names) != len(notes):
        raise HandoffError("notes must start with a section heading and use each heading once")
    missing = [name for name, required in SECTIONS.items() if required and not notes.get(name)]
    if missing:
        raise HandoffError(f"notes have no text under: {', '.join(missing)} (write 'none' when there is nothing)")
    return notes


def git(root: Path, *args: str) -> bytes | None:
    try:
        run = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    except OSError:  # git is not installed
        return None
    return run.stdout if run.returncode == 0 else None


def fingerprint(path: Path) -> bytes:
    if path.is_symlink():
        return b"link " + os.fsencode(os.readlink(path))
    top = git(path, "rev-parse", "--show-toplevel") if (path / ".git").exists() else None
    if top and path.samefile(os.fsdecode(top.rstrip(b"\n"))):  # a nested repository, not a broken one inside the outer
        state = git_state(path)
        return f"repository {state and (state['head'], state['tree'])}".encode()
    if path.exists() and not path.is_file():  # opening a pipe would hang
        return b"special"
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            digest.update(b"x" if os.fstat(handle.fileno()).st_mode & 0o100 else b"-")
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError as exc:
        return type(exc).__name__.encode()
    return digest.hexdigest().encode()


def git_state(root: Path) -> dict | None:
    """Branch, commit and a fingerprint of the uncommitted work; ``None`` outside git."""
    top = git(root, "rev-parse", "--show-toplevel")
    if top is None:
        return None
    top_dir = Path(os.fsdecode(top.rstrip(b"\n")))
    head = (git(root, "rev-parse", "--verify", "-q", "HEAD") or b"").decode().strip()
    listings = [git(top_dir, *command, "-z", *WORK_ONLY) for command in (
        ("diff", "--name-only", "--no-renames", head or EMPTY_TREE), ("ls-files", "--others", "--exclude-standard"))]
    names = b"".join(listing or b"" for listing in listings)
    digest = hashlib.sha256()
    for name in sorted(set(names.split(b"\0")) - {b""}):  # contents, not the index: staging is no change
        path = top_dir / os.fsdecode(name)
        digest.update(name + b"\0" + fingerprint(path) + b"\0")
    branch = os.fsdecode(git(root, "branch", "--show-current") or b"").strip()
    return {"branch": branch or "(detached)", "head": head,
            "tree": "" if None in listings else digest.hexdigest()}  # "": git could not list the changes


def changes(saved: dict | None, now: dict | None) -> list:
    if saved is None or now is None:
        return [] if saved is now else ["the project was in a git repository at only one of the two times"]
    found = []
    if saved["branch"] != now["branch"]:
        found.append(f"branch was {saved['branch']}, now {now['branch']}")
    if saved["head"] != now["head"]:
        found.append(f"commit was {saved['head'][:12] or '(none)'}, now {now['head'][:12] or '(none)'}")
    if not (saved["tree"] and now["tree"]):
        found.append("git could not list the uncommitted changes, so they were not compared")
    elif saved["tree"] != now["tree"]:
        found.append("the uncommitted changes differ")
    return found


def handoff_dir(root: Path) -> Path:
    """Apart from the engine fallback's handoffs, which reuse the task id and would overwrite these."""
    return root / ".claude" / "orchestrator" / "handoffs" / "saved"


def load(path: Path) -> tuple:
    """``(meta, document)`` of a saved handoff."""
    try:
        first, _, body = path.read_text(encoding="utf-8").partition("\n")
    except FileNotFoundError:
        raise HandoffError(f"no handoff {path.stem!r}; run `list` to see the saved ones") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise HandoffError(f"{path} cannot be read: {exc}") from None
    try:
        meta = json.loads(first[len(MARK):-len(MARK_END)])
        state = meta["git"]
        valid = (all(isinstance(meta[key], str) for key in META_KEYS) and meta["task_route"] in ROUTES
                 and (state is None or all(isinstance(state[key], str) for key in GIT_KEYS)))
    except (ValueError, KeyError, TypeError):
        valid = False
    if not valid or not first.startswith(MARK) or "\n## Remaining work\n" not in body:
        raise HandoffError(f"{path} is malformed; read it by hand or save again with --replace")
    return meta, body


def save(root: Path, task_id: str, route: str, replace: bool, text: str) -> Path:
    # Prose such as "fix the token refresh" must survive; tool output gets the stricter patterns.
    notes = {name: redact(body, values_only=name != "Test output") for name, body in parse_notes(text).items()}
    path = handoff_dir(root) / f"{task_id}.md"
    if path.exists():
        if not replace:
            raise HandoffError(f"{path} exists; use another task id, or --replace to update the same task")
        try:
            old, _ = load(path)
        except HandoffError:
            old = None
        if old and ROUTES.index(route) < ROUTES.index(old["task_route"]) >= ROUTES.index("critical"):
            raise HandoffError(f"task {task_id} is {old['task_route']}; a tier is never lowered from critical")
    files = [line.strip().lstrip("-* ").strip("`") for line in notes.get("Relevant files", "").splitlines()]
    fields = write_handoff.build_fields(argparse.Namespace(
        task_id=task_id, objective="", task_route=route, source_engine="claude", target_engine="claude",
        completed_work="", remaining_work="", test_output="",
        relevant_file=[name for name in files if name and name.lower() != "none"]), load_config(), root)
    # Set here, not through build_fields, which would open text starting with "@" as a file.
    fields.update(objective=notes["Objective"], completed_work=notes["Completed work"],
                  remaining_work=notes["Remaining work"],
                  test_output=write_handoff.truncate(notes.get("Test output", ""), write_handoff.MAX_TEST_CHARS) or "(none)")
    meta = {"task_id": task_id, "task_route": route, "objective": notes["Objective"], "saved_at": now_iso(),
            "git": git_state(root)}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(f"{MARK}{json.dumps(meta)}{MARK_END}\n## Decisions\n{notes['Decisions']}\n\n"
                    + write_handoff.render(fields), encoding="utf-8")
    os.replace(temporary, path)  # a failed write leaves the old handoff whole
    return path


def listing(root: Path) -> list:
    rows, broken = [], []
    for path in sorted(handoff_dir(root).glob("*.md")):
        try:
            meta, _ = load(path)
        except HandoffError as exc:
            broken.append(f"error: {exc}")
            continue
        branch = meta["git"]["branch"] if meta["git"] else "no git"
        rows.append((meta["saved_at"], f"{path.stem} | {meta['task_route']} | {meta['saved_at']} | {branch} | "
                                       f"{meta['objective'].partition(chr(10))[0][:100]}"))
    return [line for _, line in sorted(rows, reverse=True)] + broken


def show(root: Path, task_id: str) -> str:
    path = handoff_dir(root) / f"{task_id}.md"
    meta, body = load(path)
    # Left out: the rules Claude loads itself, the diff still in the working tree, and the engines' reply format.
    start, end = body.find("\n## Project rules\n"), body.find("\n## Test output\n")
    if 0 <= start < end:
        body = body[:start] + body[end:]
    body = body.rpartition("\n## Output contract\n")[0] or body
    now = git_state(root)
    found = changes(meta["git"], now)
    status = ("CHANGED since saving: " + "; ".join(found) if found else
              "not a git repository: changes since saving cannot be checked" if now is None else
              "branch, commit and uncommitted changes are the same as when saved")
    return f"Saved {meta['saved_at']}, tier {meta['task_route']}\n{status}\nFull file with the diff: {path}\n\n{body.strip()}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    saving = sub.add_parser("save", help="write a handoff from the notes on stdin")
    saving.add_argument("--task-id", required=True)
    saving.add_argument("--task-route", choices=ROUTES, required=True)
    saving.add_argument("--replace", action="store_true", help="overwrite the handoff of the same task")
    sub.add_parser("list", help="saved handoffs, newest first")
    sub.add_parser("show", help="print one to resume from").add_argument("task_id")
    args = parser.parse_args(argv)

    root = project_dir()
    try:
        if args.command == "list":
            print("\n".join(listing(root)) or "no saved handoffs")
            return 0
        if not (write_handoff.TASK_ID.match(args.task_id) and TASK_ID_RE.match(args.task_id)):
            raise HandoffError(f"unsafe task id {args.task_id!r}")
        if args.command == "show":
            print(show(root, args.task_id))
            return 0
        path = save(root, args.task_id, args.task_route, args.replace,
                    sys.stdin.buffer.read().decode("utf-8", "replace"))
    except (HandoffError, ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(path)
    if git_state(root) and git(root, "check-ignore", "-q", str(path)) is None:
        print("warning: git does not ignore this file; add .claude/orchestrator/ to .gitignore", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
