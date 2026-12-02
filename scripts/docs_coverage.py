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
import re
from collections import Counter
from pathlib import Path

import docs_baseline
import docs_check
from engine_state import load_config

OUTPUT = Path(".claude") / "orchestrator" / "docs-sync" / "coverage.json"
SHOWN = 8  # entries per list in the summary
MAX_BYTES = 1_000_000  # larger files are data, not code
NAME = r"([A-Z_][A-Z0-9_]*)"
CODE_ENV = re.compile(rf"""(?:[gG]etenv|environ\.get|environ\.setdefault|env::var)\(\s*["']{NAME}["']"""
                      rf"""|environ\[\s*["']{NAME}["']\s*\]|process\.env\.{NAME}\b|process\.env\[\s*["']{NAME}["']""")
SHELL_REF = re.compile(rf"\${{?{NAME}")
NAMES = r"([A-Z_][A-Z0-9_]*(?:[ \t]+[A-Z_][A-Z0-9_]*)*)"  # read assigns every name it is given
CMD = r"(?:^|[;&|(]|\b(?:then|do|else|if|while|until)\b)[ \t]*"  # a builtin only assigns at command position
OPTS = r"""(?:-\w+(?:[ \t]+(?:\d+|"[^"]*"|'[^']*'))?[ \t]+)*"""  # flags, with a number or quoted argument
SHELL_SET = re.compile(rf"(?:^|[\s;(])(?:(?:local|export|readonly|declare|typeset)\s+(?:-\w+\s+)*)?{NAME}="
                       rf"|\bfor\s+{NAME}\s+in\b|{CMD}read[ \t]+{OPTS}{NAMES}"
                       rf"|{CMD}(?:local|readonly|declare|typeset|mapfile|readarray)[ \t]+{OPTS}{NAME}\b"
                       rf"""|{CMD}getopts[ \t]+(?:"[^"]*"|'[^']*'|\S+)[ \t]+{NAME}\b|{CMD}printf[ \t]+-v[ \t]+{NAME}\b""",
                       re.M)
SHELL_BUILTINS = {"HOME", "PATH", "PWD", "OLDPWD", "USER", "SHELL", "TMPDIR", "IFS", "RANDOM", "LINENO", "SECONDS",
                  "HOSTNAME", "LANG", "TERM", "REPLY", "OPTARG", "OPTIND", "OPTERR", "UID", "EUID", "PPID", "GROUPS",
                  "PIPESTATUS", "FUNCNAME", "SHLVL", "PS1", "PS2", "PS3", "PS4", "COLUMNS", "LINES", "MAPFILE",
                  "OSTYPE", "HOSTTYPE", "MACHTYPE", "EPOCHSECONDS", "EPOCHREALTIME"}
SHELL_PREFIXES = ("BASH", "COMP_")  # bash's own BASH_*, BASHPID and completion variables
WORKFLOWS = (".github/workflows/*.yml", ".github/workflows/*.yaml")
COMPOSE = re.compile(r"(?:docker-)?compose[^/]*\.ya?ml")


def coverage_base(root: Path, months: int) -> tuple:
    """``(base, kind)``: ``before`` (the last commit older than ``months``), ``all`` (a younger repository: the
    empty tree, so the root commit's own files count), ``shallow`` (the same for a shallow clone, whose
    fetched history may be younger than the window) or ``empty`` (no commit)."""
    if not docs_check._git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", check=False).strip():
        return docs_check.EMPTY_TREE, "empty"
    old = docs_check._git(root, "rev-list", "-1", f"--before={months} months ago", "HEAD").strip()
    if old:
        return old, "before"
    shallow = docs_check._git(root, "rev-parse", "--is-shallow-repository").strip() == "true"
    return docs_check.EMPTY_TREE, "shallow" if shallow else "all"


def _log(root: Path, kind: str, base: str, *args: str) -> str:
    if kind == "empty":
        return ""
    return docs_check._git(root, "-c", "core.quotePath=false", "log", *args,  # raw non-ASCII paths
                           f"{base}..HEAD" if kind == "before" else "HEAD")


def _churn(root: Path, kind: str, base: str) -> list:
    counts: Counter = Counter()
    for entry in _log(root, kind, base, "--format=%x01", "--name-only").split("\x01"):  # one entry per commit
        counts.update({os.path.dirname(p) or "." for p in entry.splitlines() if p.strip()})
    return [{"dir": d, "commits": n} for d, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def _text(root: Path, rel: str) -> str | None:
    """A file's text, or None for a missing, large or binary file."""
    path = root / rel
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data[:8192] else data.decode("utf-8", errors="replace")


def _named(name: str, text: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text) is not None


def _unnamed(found: dict, text: str) -> list:
    """``found`` ({name: first file}) minus the names ``text`` names, as sorted entries."""
    return [{"name": n, "file": f} for n, f in sorted(found.items()) if not _named(n, text)]


def _env_vars(text: str, shell: bool) -> set:
    names = {next(g for g in m.groups() if g) for m in CODE_ENV.finditer(text)}
    if shell:
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        assigned = {n for m in SHELL_SET.finditer(code) for g in m.groups() if g for n in g.split()}
        names |= {n for n in SHELL_REF.findall(code)
                  if n.strip("_") and not n.startswith(SHELL_PREFIXES)} - assigned - SHELL_BUILTINS
    return names


def yaml_keys(text: str, parent: str) -> list:
    """The keys one indentation level under a top-level ``<parent>:`` line; comments and blank lines skipped."""
    keys, inside, child = [], False, None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if not inside:
            inside = indent == 0 and re.match(rf"{parent}:\s*(#.*)?$", stripped) is not None
            continue
        if indent == 0:
            break
        child = indent if child is None else child
        m = re.match(r"""["']?([A-Za-z0-9_.-]+)["']?\s*:""", stripped) if indent == child else None
        if m:
            keys.append(m.group(1))
    return keys


def _candidates(root: Path, universe: list, refs: list, opts: dict) -> dict:
    ref_text = "\n".join(_read(root, d) for d in refs)
    skip = opts["ignore"] + opts["uncovered_ignore"]
    cache: dict = {}

    def text_of(path: str) -> str | None:  # a file matching several lists entries is read once
        if path not in cache:
            cache[path] = _text(root, path)
        return cache[path]

    env: dict = {}
    jobs: dict = {}
    services: dict = {}
    for path in universe:
        workflow, compose = docs_check._matches(path, WORKFLOWS), COMPOSE.fullmatch(os.path.basename(path))
        if path.endswith(".md") or path in refs or (docs_check._matches(path, skip) and not (workflow or compose)):
            continue
        if os.path.basename(path).startswith(".env"):  # secrets live there: never read, even for names
            continue
        text = text_of(path)
        if text is None:
            continue
        for name in _env_vars(text, path.endswith((".sh", ".bash"))):
            env.setdefault(name, path)
        for name in yaml_keys(text, "jobs") if workflow else []:
            jobs.setdefault(name, path)
        for name in yaml_keys(text, "services") if compose else []:
            services.setdefault(name, path)
    lists = []
    for entry in opts["lists"]:
        files = [p for p in universe if docs_check._matches(p, [entry["files"]])]
        found: dict = {}
        for path in files:
            text = text_of(path)
            if text is None:
                continue
            for name in re.findall(entry["pattern"], text, re.M) if "pattern" in entry else [Path(path).stem]:
                found.setdefault(name, path)
        docs = entry["docs"] if "docs" in entry else [d for d in refs if d not in files]
        lists += _unnamed(found, "\n".join(_read(root, d) for d in docs))
    return {"env_vars": _unnamed(env, ref_text), "ci_jobs": _unnamed(jobs, ref_text),
            "compose_services": _unnamed(services, ref_text), "lists": lists}


def _written_from(root: Path, docs: list, base: str, opts: dict) -> list:
    out = []
    for doc in docs:
        text = _read(root, doc)
        line = docs_check.WRITTEN_FROM.search(text)
        if not line:
            continue
        dirs = set()
        for token in docs_check.TICKED.findall(line.group(1)):
            if "*" in token or token.startswith("/") or ".." in token.split("/"):
                continue  # git refuses pathspecs outside the repository
            directory = token.rstrip("/") if token.endswith("/") or (root / token).is_dir() else os.path.dirname(token)
            if directory:
                dirs.add(directory)
        since = docs_check._git(root, "log", "-1", "--format=%H", "--", doc).strip() or base
        for directory in sorted(dirs):
            added = docs_check._split(docs_check._git(root, "diff", "--diff-filter=A", "--no-renames", "--name-only",
                                                      "-z", since, "HEAD", "--", directory))
            added = [p for p in added if p not in text and not _named(os.path.basename(p), text)
                     and not docs_check._matches(p, opts["ignore"])]
            if added:
                out.append({"doc": doc, "dir": directory, "added": sorted(added)})
    return out


def _read(root: Path, rel: str) -> str:
    return docs_check._read(root, rel) or ""


def collect(root: Path, months: int = 6, config: dict | None = None, baseline: bool = False) -> dict:
    """The full evidence as one JSON-ready dict; ``skipped`` instead when git is missing or ``root`` is no repo.

    ``router`` (always) is the router check behind the summary's baseline suggestion; ``baseline`` adds the project
    map of ``docs_baseline.baseline``.
    """
    config = load_config(root) if config is None else config
    docs_check.settings(config)  # invalid config fails before any git call
    try:
        docs_check._git(root, "rev-parse", "--show-toplevel")
        base, kind = coverage_base(root, months)
        report = docs_check.check(root, base, config)
        opts = docs_check.settings(config)
        doc_globs, ref_globs = docs_check.reference_globs(root, opts)
        universe = sorted(p for p in docs_check._split(docs_check._git(
            root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")) if (root / p).is_file())
        refs = [p for p in universe if docs_check._matches(p, ref_globs)]
        candidates = _candidates(root, universe, refs, opts)
        docs = [p for p in refs if docs_check._matches(p, doc_globs)]
        written = [] if kind == "empty" else _written_from(root, docs, base, opts)
        subjects = [s for s in _log(root, kind, base, "--format=%s").splitlines() if s]
        churn = _churn(root, kind, base)
    except docs_check.GitError as exc:
        return {"months": months, "skipped": str(exc)}
    result = {"months": months, "base": base, "base_kind": kind, "commits": len(subjects),
              "uncovered": report["uncovered"], "churn": churn, "subjects": subjects,
              "candidates": candidates, "written_from": written, "router": docs_baseline.router_state(root)}
    if baseline:
        result["baseline"] = docs_baseline.baseline(root, universe, docs, opts)
    return result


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
    since = {"before": f"since {result['base'][:7]}", "all": "all history", "empty": "no commits",
             "shallow": "shallow clone: all fetched history"}[result["base_kind"]]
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
    base = result.get("baseline")
    if base:
        lines.append(f"baseline router: {base['router'] or 'none'} ({base['router_lines']} lines, "
                     f"{len(base['router_placeholders'])} placeholders)")
        bare = [p["dir"] for p in base["packages"] if not p["context"]]
        lines.append(f"packages without a nested AI_CONTEXT.md: {len(bare)}" + (f"  {_first(bare)}" if bare else ""))
        lines.append(f"command candidates: {len(base['commands'])}; repeated paragraphs: {len(base['repeated'])}")
    elif not result["router"]["router"] or result["router"]["router_placeholders"]:
        lines.append("no project baseline yet: run /cost-aware-orchestrator:docs-coverage --baseline")
    lines.append(f"full evidence: {path}")
    return "\n".join(lines)
