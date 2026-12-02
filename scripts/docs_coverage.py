"""Evidence for the coverage audit (``docs_check.py coverage``): what no doc covers.

Since a base (the last commit older than the window, or the whole history when the repository is
younger) it collects the changed code no doc covers, commits per directory, the commit subjects, list
candidates (names the code defines or reads that no doc names) and new files in the directories a doc
says it was ``Written from``. Deterministic and offline; candidates are heuristics, never facts. The
``/cost-aware-orchestrator:docs-coverage`` command turns this into a gap table.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

import docs_check
from engine_state import load_config

OUTPUT = Path(".claude") / "orchestrator" / "docs-sync" / "coverage.json"
SHOWN = 8  # entries per list in the summary


def coverage_base(root: Path, months: int) -> tuple:
    """``(base, kind)``: ``before`` (the last commit older than ``months``), ``all`` (a younger repository: the
    empty tree, so the root commit's own files count) or ``empty`` (no commit)."""
    if not docs_check._git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", check=False).strip():
        return docs_check.EMPTY_TREE, "empty"
    old = docs_check._git(root, "rev-list", "-1", f"--before={months} months ago", "HEAD").strip()
    return (old, "before") if old else (docs_check.EMPTY_TREE, "all")


def _log(root: Path, kind: str, base: str, *args: str) -> str:
    if kind == "empty":
        return ""
    return docs_check._git(root, "log", *args, f"{base}..HEAD" if kind == "before" else "HEAD")


def _churn(root: Path, kind: str, base: str) -> list:
    counts: Counter = Counter()
    for entry in _log(root, kind, base, "--format=%x01", "--name-only").split("\x01"):  # one entry per commit
        counts.update({os.path.dirname(p) or "." for p in entry.splitlines() if p.strip()})
    return [{"dir": d, "commits": n} for d, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def collect(root: Path, months: int = 6, config: dict | None = None) -> dict:
    """The full evidence as one JSON-ready dict; ``skipped`` instead when git is missing or ``root`` is no repo."""
    config = load_config(root) if config is None else config
    docs_check.settings(config)  # invalid config fails before any git call
    try:
        docs_check._git(root, "rev-parse", "--show-toplevel")
        base, kind = coverage_base(root, months)
        report = docs_check.check(root, base, config)
        subjects = [s for s in _log(root, kind, base, "--format=%s").splitlines() if s]
        churn = _churn(root, kind, base)
    except docs_check.GitError as exc:
        return {"months": months, "skipped": str(exc)}
    return {"months": months, "base": base, "base_kind": kind, "commits": len(subjects),
            "uncovered": report["uncovered"], "churn": churn, "subjects": subjects,
            "candidates": {"env_vars": [], "ci_jobs": [], "compose_services": [], "lists": []},
            "written_from": []}


def write(root: Path, result: dict) -> Path:
    """Write the evidence to ``OUTPUT`` (its folder ignores itself) and return the path."""
    path = root / OUTPUT
    path.parent.mkdir(parents=True, exist_ok=True)
    ignore = path.parent / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    path.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return path


def _first(items: list) -> str:
    more = f" (+{len(items) - SHOWN} more)" if len(items) > SHOWN else ""
    return ", ".join(items[:SHOWN]) + more


def summary(result: dict, path: str) -> str:
    """A short text view of ``result``; the file at ``path`` holds the rest."""
    since = {"before": f"since {result['base'][:7]}", "all": "all history", "empty": "no commits"}[result["base_kind"]]
    lines = [f"docs coverage, {since} ({result['months']} months): {result['commits']} commits"]
    uncovered = result["uncovered"]
    lines.append(f"uncovered: {len(uncovered)}" + (f"  {_first(uncovered)}" if uncovered else ""))
    dirs = {os.path.dirname(p) or "." for p in uncovered}
    busy = [f"{c['dir']} ({c['commits']})" for c in result["churn"] if c["dir"] in dirs]
    if busy:
        lines.append(f"busiest uncovered directories: {_first(busy)}")
    counts = ", ".join(f"{k} {len(v)}" for k, v in result["candidates"].items())
    lines.append(f"candidates (heuristic, not facts): {counts}")
    lines.append(f"Written from lists with new files: {len(result['written_from'])}")
    lines.append(f"full evidence: {path}")
    return "\n".join(lines)
