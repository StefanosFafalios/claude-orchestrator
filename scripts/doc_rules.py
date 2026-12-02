#!/usr/bin/env python3
"""Path-scoped rules (``docs/agents/rules/*.md``) and nested ``AI_CONTEXT.md`` files that apply to a list of files.

Claude loads the rules natively through ``.claude/rules/`` links (``agent_files.py``); Codex and OpenRouter get them
in their briefs through ``section``. The frontmatter and glob semantics follow Claude Code's own rules.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RULES_DIR = "docs/agents/rules"
CAP = 12000
HEADING = "## Project rules"
INTRO = "Rules and directory instructions for the files in this task; a rule wins over other docs."


def _frontmatter(text: str):
    """The frontmatter lines, ``[]`` without frontmatter, ``None`` when it never ends."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            return lines[1:i]
    return None


def _body(text: str) -> str:
    front, lines = _frontmatter(text), text.splitlines()
    if front is None or not lines or lines[0].strip() != "---":
        return text.strip()
    return "\n".join(lines[len(front) + 2:]).strip()


def _split(value: str) -> list:
    """Split on commas outside ``{...}`` groups, so ``*.{ts,tsx}`` stays one glob."""
    parts, depth, current = [], 0, ""
    for ch in value:
        if ch == "," and depth == 0:
            parts, current = parts + [current], ""
            continue
        depth += (ch == "{") - (ch == "}")
        current += ch
    return parts + [current]


def _unquote(value: str) -> str:
    value = value.strip()
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"" else value


def rule_globs(path: Path) -> list | None:
    """The rule's ``paths`` globs; ``None`` (applies to every file) without them or when the frontmatter is broken."""
    try:
        front = _frontmatter(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    for i, line in enumerate(front or []):
        if not line.startswith("paths:"):
            continue
        value = line[len("paths:"):].strip()
        if value.startswith("[") and value.endswith("]"):
            globs = [_unquote(v) for v in _split(value[1:-1])]
        elif value:
            globs = [_unquote(v) for v in _split(_unquote(value))]
        else:
            globs = []
            for item in front[i + 1:]:
                if not item.strip().startswith("- "):
                    break
                globs.append(_unquote(item.strip()[2:]))
        return [g for g in globs if g] or None
    return None


def _glob_rx(glob: str) -> str:
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif glob[i] == "?":
            out, i = out + "[^/]", i + 1
        elif glob[i] == "{" and _close(glob, i) is not None:
            end = _close(glob, i)
            out, i = out + "(?:" + "|".join(_glob_rx(p) for p in _split(glob[i + 1:end])) + ")", end + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return out


def _close(glob: str, start: int) -> int | None:
    """The index of the ``}`` that closes the ``{`` at ``start``, so nested groups stay whole."""
    depth = 0
    for i in range(start, len(glob)):
        depth += (glob[i] == "{") - (glob[i] == "}")
        if depth == 0:
            return i
    return None


def glob_match(glob: str, path: str) -> bool:
    return re.fullmatch(_glob_rx(glob), path) is not None


def _relative(root: Path, path: str) -> str:
    """``path`` relative to the project when it is an absolute path inside it; otherwise unchanged."""
    if path.startswith("/"):
        try:
            return Path(path).resolve().relative_to(root.resolve()).as_posix()
        except (OSError, ValueError):
            return path
    return path[2:] if path.startswith("./") else path


def _safe(path: str) -> bool:
    return bool(path) and not path.startswith("/") and "\\" not in path and ".." not in path.split("/")


def _inside(root: Path, path: Path) -> bool:
    """False for a file a link takes out of the project, so no outside text reaches a brief."""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def matching(root: Path, files: list) -> dict:
    """``{"rules": [...], "contexts": [...]}``: rules whose globs match a file (or that have none) and the nested
    ``AI_CONTEXT.md`` files of the scopes (directories with an ``AGENTS.md`` or ``CLAUDE.md``) holding a file."""
    files = [_relative(root, f) for f in files]
    files = [f for f in files if _safe(f)]
    rules = []
    for path in sorted((root / RULES_DIR).glob("*.md")):
        if not _inside(root, path):
            continue
        globs = rule_globs(path)
        if globs is None or any(glob_match(g, f) for g in globs for f in files):
            rules.append(path.relative_to(root).as_posix())
    contexts = set()
    for f in files:
        parts = f.split("/")[:-1]
        for n in range(1, len(parts) + 1):
            directory = root.joinpath(*parts[:n])
            if (directory / "AI_CONTEXT.md").is_file() and _inside(root, directory / "AI_CONTEXT.md") and any(
                    (directory / name).exists() for name in ("AGENTS.md", "CLAUDE.md")):
                contexts.add("/".join(parts[:n]) + "/AI_CONTEXT.md")
    return {"rules": rules, "contexts": sorted(contexts)}


def section(root: Path, files: list) -> str:
    """The rules and contexts for ``files`` as a brief section, at most ``CAP`` characters of bodies; ``""`` if none."""
    found = matching(root, files)
    parts, rest, used = [], [], 0
    for rel in found["rules"] + found["contexts"]:
        try:
            body = _body((root / rel).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        if used + len(body) > CAP:
            rest.append(rel)
            continue
        used += len(body)
        parts.append(f"### {rel}\n{body}")
    if not parts and not rest:
        return ""
    text = f"{HEADING}\n{INTRO}\n\n" + "\n\n".join(parts)
    return text + (f"\n\nAlso read: {', '.join(rest)}" if rest else "")


def main(argv: list | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] != "match":
        print("usage: doc_rules.py match FILE...", file=sys.stderr)
        return 2
    print(json.dumps(matching(Path.cwd(), argv[1:])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
