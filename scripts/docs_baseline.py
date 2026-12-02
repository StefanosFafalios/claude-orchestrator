#!/usr/bin/env python3
"""The coverage audit's baseline evidence: what a project needs for its first instruction docs.

``docs_check.py coverage --baseline`` adds ``baseline(...)`` to ``coverage.json``; every normal coverage run adds
``router_state`` so it can suggest the baseline mode. Deterministic, offline, and every list is a candidate.
"""
from __future__ import annotations

import fnmatch
import json
import re
from collections import Counter
from pathlib import Path

import docs_coverage
from sync_instructions import AGENTS_POINTERS

PLACEHOLDERS = ("Describe the project here.", "Not configured", "Describe project conventions here.")
ROUTER_BUDGET = 150  # lines: past it the router is a split candidate
MIN_REPEAT = 80  # characters: shorter repeated paragraphs are boilerplate, not duplicated guidance
SHOWN = 120  # characters of a repeated paragraph kept in the evidence
MANIFESTS = ("package.json", "pyproject.toml", "setup.py", "go.mod", "Cargo.toml", "pom.xml", "build.gradle",
             "build.gradle.kts", "Gemfile", "composer.json", "mix.exs")
SKIP_DIRS = ("node_modules", "vendor", "dist", "build", "target", "venv", "site-packages", "__pycache__")
PYPROJECT_TOOLS = {"pytest": "pytest", "ruff": "ruff check .", "mypy": "mypy ."}
TOOL_RX = re.compile(r"^\[tool\.(pytest|ruff|mypy)\b", re.M)
MAKE_RX = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*):(?!=)", re.M)
RUN_RX = re.compile(r"^(\s*(?:-\s+)?)run:[ \t]*(.*?)\s*$")
AGENTS_RX = re.compile("|".join(re.escape(p.rstrip("\n")).replace(re.escape("{}"), "(?P<t{}>.+?)".format(i)) + r"\r?\n?"
                                 for i, p in enumerate(AGENTS_POINTERS)))


def _text(root: Path, rel: str) -> str | None:
    return docs_coverage._text(root, rel)


def _inside(root: Path, rel: str) -> bool:
    """A file inside the project that is not a ``.env*`` file (secrets are never read)."""
    if Path(rel).name.startswith(".env"):
        return False
    try:
        path = (root / rel).resolve()
        path.relative_to(root.resolve())
        return path.is_file()
    except (OSError, ValueError):
        return False


def _pointer(name: str, text: str):
    """``(target or None, whether the file holds anything besides its pointer)``."""
    text = text.lstrip("\ufeff")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if name == "CLAUDE.md":  # every @ line is an import; the first is the router, comments are no instructions
        imports = [line for line in lines if line.startswith("@")]
        target = imports[0][1:].replace("\\ ", " ") if imports else None
        return target, any(not line.startswith(("@", "<!--")) for line in lines)
    match = AGENTS_RX.search(text)
    rest = AGENTS_RX.sub("", text).strip() if match else text.strip()
    return (next(t for t in match.groups() if t) if match else None), bool(rest)


def router_state(root: Path) -> dict:
    """The root common file (from the root pointers, else ``docs/AI_CONTEXT.md``) and its baseline signs."""
    targets, inline = [], []
    for name in ("CLAUDE.md", "AGENTS.md"):
        text = _text(root, name)
        if text is None:
            continue
        target, extra = _pointer(name, text)
        if extra:
            inline.append(name)
        if target and _inside(root, target):
            targets.append((root / target).resolve().relative_to(root.resolve()).as_posix())
    found = sorted(set(targets), key=targets.index)
    router = found[0] if found else ("docs/AI_CONTEXT.md" if _inside(root, "docs/AI_CONTEXT.md") else None)
    text = (_text(root, router) or "") if router else ""
    placeholders = []
    for line in text.splitlines():
        placeholders += [p for p in PLACEHOLDERS if p in line and p not in placeholders]
    unset = sum("Not configured" in line for line in text.splitlines())
    if placeholders == ["Not configured"] and unset < 3:  # setup writes it for a command the project lacks
        placeholders = []
    return {"router": router, "router_conflict": found if len(found) > 1 else [], "inline": inline,
            "router_placeholders": placeholders, "router_lines": len(text.splitlines())}


def doc_state(root: Path, docs: list, universe: list, read=None) -> list:
    """Every instruction doc with its line count: ``docs`` plus each ``CLAUDE.md`` and ``AGENTS.md``."""
    paths = set(docs) | {p for p in universe if p.rsplit("/", 1)[-1] in ("CLAUDE.md", "AGENTS.md")}
    read = read or (lambda rel: _text(root, rel))
    return [{"path": p, "lines": len((read(p) or "").splitlines())} for p in sorted(paths)]


def _paragraphs(text: str) -> set:
    """Normalized prose paragraphs: no code fences, headings, table rows or ``@`` pointers; whitespace collapsed."""
    kept, fenced = [], False
    for line in AGENTS_RX.sub("", text).replace("\r\n", "\n").split("\n"):  # generated pointers repeat by design
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            kept.append("")
            continue
        stripped = line.strip()
        kept.append("" if fenced or stripped[:1] in ("#", "|", "@") else stripped)
    found = {" ".join(block.split()) for block in "\n".join(kept).split("\n\n")}
    return {p for p in found if len(p) >= MIN_REPEAT}


def repeated(root: Path, docs: list, read=None) -> list:
    """Paragraphs that appear in two or more of ``docs``."""
    seen: dict = {}
    for doc in docs:
        for paragraph in _paragraphs((read or (lambda rel: _text(root, rel)))(doc) or ""):
            seen.setdefault(paragraph, []).append(doc)
    return sorted(({"text": p[:SHOWN], "docs": sorted(set(d))} for p, d in seen.items() if len(set(d)) > 1),
                  key=lambda e: e["text"])


def readable(universe: list, opts: dict) -> list:
    """The paths the baseline may read: no ``.env*`` file, nothing vendored, built, hidden or ignored."""
    def keep(path: str) -> bool:
        parts = path.split("/")
        if parts[-1].startswith(".env") or any(p in SKIP_DIRS for p in parts[:-1]):
            return False
        if any(p.startswith(".") for p in parts[:-1]) and not path.startswith(".github/workflows/"):
            return False
        return not any(fnmatch.fnmatchcase(path, g) for g in opts.get("ignore", []))
    return [p for p in universe if keep(p)]


def _vendored(path: str) -> bool:
    """Inside a dependency or build folder: another project's docs, not this one's."""
    return any(p in SKIP_DIRS or p in (".venv", "venv", "site-packages") for p in path.split("/")[:-1])


def _manifest(name: str) -> bool:
    return name in MANIFESTS or name.endswith(".csproj")


def packages(universe: list) -> list:
    """Directories below the root that hold a manifest, and whether each has a nested ``AI_CONTEXT.md``."""
    present, found = set(universe), {}
    for path in universe:
        directory, _, name = path.rpartition("/")
        if directory and _manifest(name):
            found.setdefault(directory, name)
    return [{"dir": d, "manifest": m, "context": f"{d}/AI_CONTEXT.md" in present} for d, m in sorted(found.items())]


def _scripts(text: str) -> dict:
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):  # deep nesting overflows the parser
        return {}
    scripts = data.get("scripts") if isinstance(data, dict) else None
    return {k: v for k, v in scripts.items() if isinstance(v, str)} if isinstance(scripts, dict) else {}


def commands(root: Path, universe: list) -> list:
    """Candidate test, lint, build and run commands with the file each came from."""
    found = []
    for path in universe:
        name = path.rsplit("/", 1)[-1]
        workflow = path.startswith(".github/workflows/") and path.endswith((".yml", ".yaml"))
        if name not in ("package.json", "Makefile", "pyproject.toml") and not workflow:
            continue
        text = _text(root, path)
        if text is None:
            continue
        if name == "package.json":
            found += [{"source": path, "name": n, "command": c} for n, c in _scripts(text).items()]
        elif name == "Makefile":
            found += [{"source": path, "name": t, "command": f"make {t}"} for t in dict.fromkeys(MAKE_RX.findall(text))]
        elif name == "pyproject.toml":
            found += [{"source": path, "name": t, "command": PYPROJECT_TOOLS[t]}
                      for t in dict.fromkeys(TOOL_RX.findall(text))]
        else:
            found += [{"source": path, "name": "run", "command": c} for c in _runs(text)]
    return found


def _runs(text: str) -> list:
    """The commands of a workflow's ``run:`` steps; a ``|`` or ``>`` block gives one per line."""
    found, lines = [], text.splitlines()
    for i, line in enumerate(lines):
        match = RUN_RX.match(line)
        if not match:
            continue
        value = match.group(2)
        if value[:1] not in ("|", ">"):
            found += [value] if value else []
            continue
        column = len(match.group(1))
        for item in lines[i + 1:]:
            if item.strip() and len(item) - len(item.lstrip()) <= column:
                break
            found += [item.strip()] if item.strip() else []
    return found


def layout(universe: list) -> dict:
    """Top-level directories by file count, and the five most common file extensions."""
    dirs = Counter(p.split("/", 1)[0] for p in universe if "/" in p)
    exts = Counter(Path(p).suffix for p in universe if Path(p).suffix)
    return {"dirs": [{"dir": d, "files": n} for d, n in sorted(dirs.items(), key=lambda e: (-e[1], e[0]))],
            "extensions": [{"ext": e, "files": n} for e, n in sorted(exts.items(), key=lambda e: (-e[1], e[0]))[:5]]}


def baseline(root: Path, universe: list, docs: list, opts: dict) -> dict:
    """The whole baseline evidence for ``coverage --baseline``."""
    files = readable(universe, opts)
    own, texts = [p for p in docs if not _vendored(p)], {}

    def read(rel: str):  # doc_state and repeated share one read per doc
        if rel not in texts:
            texts[rel] = _text(root, rel)
        return texts[rel]
    return dict(router_state(root), docs=doc_state(root, own, [p for p in universe if not _vendored(p)], read),
                packages=packages(files), commands=commands(root, files), layout=layout(files),
                repeated=repeated(root, own, read))
