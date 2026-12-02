#!/usr/bin/env python3
"""The coverage audit's baseline evidence: what a project needs for its first instruction docs.

``docs_check.py coverage --baseline`` adds ``baseline(...)`` to ``coverage.json``; every normal coverage run adds
``router_state`` so it can suggest the baseline mode. Deterministic, offline, and every list is a candidate.
"""
from __future__ import annotations

import re
from pathlib import Path

import docs_coverage
from sync_instructions import AGENTS_POINTER

PLACEHOLDERS = ("Describe the project here.", "Not configured", "Describe project conventions here.")
ROUTER_BUDGET = 150  # lines: past it the router is a split candidate
MIN_REPEAT = 80  # characters: shorter repeated paragraphs are boilerplate, not duplicated guidance
SHOWN = 120  # characters of a repeated paragraph kept in the evidence
AGENTS_RX = re.compile(re.escape(AGENTS_POINTER).replace(re.escape("{}"), "(.+?)"))


def _text(root: Path, rel: str) -> str | None:
    return docs_coverage._text(root, rel)


def _inside(root: Path, rel: str) -> bool:
    try:
        path = (root / rel).resolve()
        path.relative_to(root.resolve())
        return path.is_file()
    except (OSError, ValueError):
        return False


def _pointer(name: str, text: str):
    """``(target or None, whether the file holds anything besides its pointer)``."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if name == "CLAUDE.md":
        pointer = next((line for line in lines if line.startswith("@")), None)
        target = pointer[1:].replace("\\ ", " ") if pointer else None
        return target, any(line != pointer for line in lines)
    match = AGENTS_RX.search(text)
    rest = AGENTS_RX.sub("", text).strip() if match else text.strip()
    return (match.group(1) if match else None), bool(rest)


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
    return {"router": router, "router_conflict": found if len(found) > 1 else [], "inline": inline,
            "router_placeholders": placeholders, "router_lines": len(text.splitlines())}


def doc_state(root: Path, docs: list, universe: list) -> list:
    """Every instruction doc with its line count: ``docs`` plus each ``CLAUDE.md`` and ``AGENTS.md``."""
    paths = set(docs) | {p for p in universe if p.rsplit("/", 1)[-1] in ("CLAUDE.md", "AGENTS.md")}
    return [{"path": p, "lines": len((_text(root, p) or "").splitlines())} for p in sorted(paths)]


def _paragraphs(text: str) -> set:
    """Normalized prose paragraphs: no code fences, headings, table rows or ``@`` pointers; whitespace collapsed."""
    kept, fenced = [], False
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            kept.append("")
            continue
        stripped = line.strip()
        kept.append("" if fenced or stripped[:1] in ("#", "|", "@") else stripped)
    found = {" ".join(block.split()) for block in "\n".join(kept).split("\n\n")}
    return {p for p in found if len(p) >= MIN_REPEAT}


def repeated(root: Path, docs: list) -> list:
    """Paragraphs that appear in two or more of ``docs``."""
    seen: dict = {}
    for doc in docs:
        for paragraph in _paragraphs(_text(root, doc) or ""):
            seen.setdefault(paragraph, []).append(doc)
    return sorted(({"text": p[:SHOWN], "docs": sorted(set(d))} for p, d in seen.items() if len(set(d)) > 1),
                  key=lambda e: e["text"])
