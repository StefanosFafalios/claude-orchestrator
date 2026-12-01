#!/usr/bin/env python3
"""Report which instruction docs a working-tree change made stale.

The change is the working tree against ``HEAD`` (or ``--since <ref>``) plus untracked files. A doc
is "to review" when it names a changed code file (full path, a path suffix of two or more segments,
or a non-generic basename) or owns it (a ``## Doc ownership`` table row or a ``Written from`` line).
Dead paths are backticked or linked paths in the docs that no longer exist. Nothing is edited and no
state is kept: the Stop hook (``hooks/scripts/docs_sync_stop.py``) decides what blocks.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine_state import ConfigError, load_config, project_dir  # noqa: E402

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git's empty tree: the base of a repo with no commit
MODES = ("block", "report", "off")
DEFAULTS = {
    "stop_hook": "block", "docs": [], "ref_docs": [], "roots": [], "allow_missing": [],
    "ignore": ["*.lock", "package-lock.json", "CHANGELOG*", ".claude/orchestrator/*"],
    "uncovered_ignore": ["tests/*", "test/*", "*/test_*", "test_*", "*_test.*", "*.spec.*", "*/migrations/*",
                         "*.lock", "package-lock.json"],
    "generic_basenames": ["__init__", "__main__", "index", "main", "utils", "util", "helpers", "common", "types",
                          "constants", "config", "settings", "models", "README", "setup", "conftest", "test"],
}
LIST_KEYS = [k for k, v in DEFAULTS.items() if isinstance(v, list)]
DOC_GLOBS = ("AI_CONTEXT.md", "*/AI_CONTEXT.md", "CLAUDE.md", "*/CLAUDE.md", "AGENTS.md", "*/AGENTS.md",
             "docs/agents/*.md", ".claude/skills/*/SKILL.md", ".claude/agents/*.md")
PLUGIN_GLOBS = ("skills/*/SKILL.md", "agents/*.md", "commands/*.md")  # doc-updater's scope for a plugin project
IDENTIFIER_STEM = re.compile(r"[_\-0-9]|.[A-Z]")  # a bare stem must look like an identifier, not a word
TICKED = re.compile(r"`([^`]+)`")
OWNERSHIP_HEADING = re.compile(r"^## Doc ownership[ \t]*$", re.M)
WRITTEN_FROM = re.compile(r"^Written from (.*)$", re.M)
LINK = re.compile(r"\]\(([^)\s]+)\)")
PATHLIKE = re.compile(r"[A-Za-z0-9_./-]*/[A-Za-z0-9_./-]*(?:/|\.[A-Za-z0-9]{1,8})")
NOT_A_PATH = ("*", "<", ">", "{", "}", "...", " ", "$", "http", "#", "(", "@")


class GitError(Exception):
    """git is missing or the directory is not inside a repository."""


def settings(config: dict | None) -> dict:
    """The validated ``docs_sync`` block, missing keys filled from DEFAULTS."""
    raw = (config or {}).get("docs_sync") or {}
    if not isinstance(raw, dict):
        raise ConfigError("docs_sync must be a JSON object")
    out = {**DEFAULTS, **raw}
    if out["stop_hook"] not in MODES:
        raise ConfigError(f"docs_sync.stop_hook must be one of {', '.join(MODES)}")
    for key in LIST_KEYS:
        if not isinstance(out[key], list) or not all(isinstance(v, str) for v in out[key]):
            raise ConfigError(f"docs_sync.{key} must be a list of strings")
    return out


def _git(root: Path, *args: str, stdin: str | None = None, check: bool = True) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=root, input=stdin, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
    except FileNotFoundError as exc:
        raise GitError("git not found") from exc
    if check and r.returncode != 0:
        raise GitError(r.stderr.strip()[:200] or f"git {args[0]} failed")
    return r.stdout


def _split(out: str) -> list[str]:
    return [p for p in out.split("\0") if p]


def _matches(path: str, globs) -> bool:
    return any(fnmatch.fnmatchcase(path, g) for g in globs)


def changed_files(root: Path, base: str) -> dict[str, str]:
    """``{path: status}`` with status ``A``, ``D`` or ``M``; a rename or copy gives its old path ``D`` and new ``A``."""
    if base == "HEAD" and not _git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", check=False).strip():
        base = EMPTY_TREE
    fields = _split(_git(root, "diff", "--name-status", "-z", "-M", "--relative", base))
    changed: dict[str, str] = {}
    i = 0
    while i < len(fields):
        status = fields[i][0]
        if status in "RC":
            if status == "R":
                changed[fields[i + 1]] = "D"
            changed[fields[i + 2]] = "A"
            i += 3
        else:
            changed[fields[i + 1]] = status if status in "AD" else "M"
            i += 2
    for path in _split(_git(root, "ls-files", "-z", "--others", "--exclude-standard")):
        changed[path] = "A"
    return changed


def _candidates(path: str, generic: set) -> list[str]:
    parts = path.split("/")
    out = ["/".join(parts[i:]) for i in range(len(parts) - 1)]  # the full path and every suffix of 2+ segments
    name = parts[-1]
    stem = name.rsplit(".", 1)[0] if "." in name.lstrip(".") else name
    if name not in generic and stem not in generic:
        out.append(name)
        if stem != name and IDENTIFIER_STEM.search(stem):
            out.append(stem)
    return out


def _pattern(candidates: list[str]) -> re.Pattern:
    alternatives = "|".join(re.escape(c) for c in sorted(set(candidates), key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9_./-])(?:{alternatives})(?![A-Za-z0-9_])")


def _read(root: Path, rel: str) -> str | None:
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def ownership(root: Path, docs: list) -> tuple:
    """``([(glob, "AD"|"M", doc)], warnings)`` from ``## Doc ownership`` tables and ``Written from`` lines."""
    rules, warnings = [], []
    for doc in docs:
        text = _read(root, doc) or ""
        for line in WRITTEN_FROM.findall(text):
            rules += [(path + "*" if path.endswith("/") else path, "M", doc) for path in TICKED.findall(line)]
        heading = OWNERSHIP_HEADING.search(text)
        if not heading:
            continue
        section = text[heading.end():].split("\n## ", 1)[0]
        for line in section.splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else []
            if len(cells) < 3 or "`" not in cells[0]:
                continue  # prose, the header or the separator row
            glob = TICKED.fullmatch(cells[0])
            mode = cells[1].strip("`")
            owners = TICKED.findall(cells[2])
            if not glob or mode not in ("AD", "M") or not owners:
                warnings.append(f"{doc}: ownership row skipped: {line.strip()[:120]}")
                continue
            rules += [(glob.group(1), mode, owner) for owner in owners]
    return rules, warnings


def path_tokens(text: str) -> list:
    """Backticked tokens and link targets that look like repo paths (no globs, placeholders, URLs or home paths)."""
    out = []
    for token in TICKED.findall(text) + LINK.findall(text):
        if token.startswith("./"):
            token = token[2:]
        if token.startswith(("~", "/")) or any(bad in token for bad in NOT_A_PATH) or not PATHLIKE.fullmatch(token):
            continue
        if token not in out:
            out.append(token)
    return out


def _suffixes(universe) -> set:
    """Every trailing suffix of every listed file, and of each of its directories (with a trailing ``/``)."""
    out = set()
    for path in universe:
        parts = path.split("/")
        for i in range(len(parts)):
            out.add("/".join(parts[i:]))
            out.update("/".join(parts[i:j]) + "/" for j in range(i + 1, len(parts)))
    return out


def dead_paths(root: Path, docs: list, universe: set, changed: dict, opts: dict) -> list:
    removed = [p for p, status in changed.items() if status == "D"]
    missing = []  # (doc, token)
    for doc in docs:
        text = _read(root, doc)
        for token in path_tokens(text or ""):
            bases = [root, root / Path(doc).parent] + [root / r for r in opts["roots"]]
            if not any((b / token).exists() for b in bases):
                missing.append((doc, token))
    if missing:
        index = _suffixes(universe)
        missing = [(d, t) for d, t in missing if t not in index and not _matches(t, opts["allow_missing"])]
    if missing:
        listed = "\0".join(sorted({t for _, t in missing})) + "\0"
        ignored = set(_split(_git(root, "check-ignore", "--stdin", "-z", stdin=listed, check=False)))
        missing = [(d, t) for d, t in missing if t not in ignored]

    def gone(token: str) -> bool:
        return any(r == token or r.endswith("/" + token) or (token.endswith("/") and (r.startswith(token) or "/" + token in r))
                   for r in removed)

    return [{"doc": d, "path": t, "related": d in changed or gone(t)} for d, t in missing]


def _empty(base: str, skipped: str | None = None) -> dict:
    result = {"base": base, "changed_code": [], "docs_modified": [], "docs_to_review": [], "dead_paths": [],
              "uncovered": [], "warnings": [], "doc_count": 0}
    if skipped:
        result["skipped"] = skipped
    return result


def check(root: Path, base: str = "HEAD", config: dict | None = None) -> dict:
    """One pass over the working tree; see the module docstring for the result's meaning."""
    opts = settings(load_config(root) if config is None else config)
    try:
        _git(root, "rev-parse", "--show-toplevel")
        changed = changed_files(root, base)
        universe = set(_split(_git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")))
    except GitError as exc:
        return _empty(base, str(exc))
    doc_globs = list(DOC_GLOBS) + opts["docs"]
    if (root / ".claude-plugin" / "plugin.json").is_file():
        doc_globs += PLUGIN_GLOBS
    ref_globs = doc_globs + ["README.md"] + opts["ref_docs"]
    result = _empty(base)
    result["docs_modified"] = sorted(p for p in changed if _matches(p, ref_globs))
    result["changed_code"] = sorted(p for p in changed if not _matches(p, ref_globs)
                                    and not p.endswith(".md") and not _matches(p, opts["ignore"]))
    generic = set(opts["generic_basenames"])
    patterns = {p: _pattern(_candidates(p, generic)) for p in result["changed_code"]}
    found: dict = {}  # (doc, path) -> why; the first reason wins
    for doc in sorted(p for p in universe if _matches(p, ref_globs)):
        text = _read(root, doc)
        for path, rx in patterns.items():
            if text is not None and rx.search(text):
                found.setdefault((doc, path), "names")
    rules, result["warnings"] = ownership(root, sorted(p for p in universe if _matches(p, doc_globs)))
    covered = {path for path in result["changed_code"] if any(fnmatch.fnmatchcase(path, g) for g, _, _ in rules)}
    for path in result["changed_code"]:
        for glob, mode, doc in rules:
            if fnmatch.fnmatchcase(path, glob) and (mode == "M" or changed[path] in "AD"):
                found.setdefault((doc, path), "owns")
    covered |= {path for _, path in found}
    result["uncovered"] = [p for p in result["changed_code"] if p not in covered and not _matches(p, opts["uncovered_ignore"])]
    result["docs_to_review"] = [{"doc": d, "path": p, "why": why} for (d, p), why in sorted(found.items())
                                if d not in changed]
    docs = sorted(p for p in universe if _matches(p, doc_globs))
    result["doc_count"] = len(docs)
    result["dead_paths"] = dead_paths(root, docs, universe, changed, opts)
    return result


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    report = sub.add_parser("report", help="print what the working tree made stale, as one JSON object")
    report.add_argument("--since", help="compare against this commit, so committed changes count too")
    args = parser.parse_args(argv)
    root = project_dir()
    base = "HEAD"
    try:
        if args.since:
            try:
                verified = _git(root, "rev-parse", "--verify", "--quiet", f"{args.since}^{{commit}}", check=False).strip()
            except GitError:
                verified = args.since  # check() reports the missing git as skipped
            if not verified:
                print(f"error: --since {args.since!r} is not a commit", file=sys.stderr)
                return 2
            base = verified
        result = check(root, base)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 1 if result["dead_paths"] else 0


if __name__ == "__main__":
    sys.exit(main())
