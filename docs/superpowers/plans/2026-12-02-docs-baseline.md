# Docs Baseline Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `--baseline` mode to the coverage audit that collects a project map and proposes creating, enhancing
or trimming instruction docs for projects that lack them.

**Architecture:** A new helper module `scripts/docs_baseline.py` holds the deterministic extractors (router and doc
state, packages, commands, layout, repeated paragraphs). `docs_coverage.collect` adds its result under `baseline`
when asked and always adds the cheap router check; `docs_check.py coverage --baseline` exposes it. The judgment lives
in `commands/docs-coverage.md`; `/setup` and the router template offer it.

**Tech Stack:** Python 3.8+-compatible standard library, git, markdown command files, pytest.

**Spec:** `docs/superpowers/specs/2026-12-02-docs-baseline-design.md`

## Global Constraints

- Standard library only; code runs on Python 3.8+ (`from __future__ import annotations`, no 3.9+ APIs). `tomllib` is
  3.11+: read `pyproject.toml` section headers with a regex, never a TOML library.
- Deterministic, offline, no state; exit codes as today (0, or 2 on invalid config or `--months`).
- Files read: the check's universe (`git ls-files -z --cached --others --exclude-standard`), never `.env*`, never a file
  matching `docs_sync.ignore`, never over `MAX_BYTES` or binary (reuse `docs_coverage._text`).
- Fixed thresholds, no new config keys: router over **150** lines, recipes at **3** or more commits, repeated
  paragraphs of at least **80** characters.
- Placeholder lines: `Describe the project here.`, `Describe project conventions here.`, `Not configured`.
- Manifests: `package.json`, `pyproject.toml`, `setup.py`, `go.mod`, `Cargo.toml`, `pom.xml`, `build.gradle`,
  `build.gradle.kts`, `Gemfile`, `composer.json`, `*.csproj`, `mix.exs`. Skipped directories: `node_modules`,
  `vendor`, `dist`, `build`, any dot-directory.
- Everything extracted is labelled a candidate in the summary and the command, never a fact.
- Nothing is written without the user's yes; headless `/smart-task` never runs the command.
- Version goes to `0.25.0`.

## Review Focus

1. A `CLAUDE.md` pointer with an escaped space (`@docs/AI\ CONTEXT.md`) or one leading outside the repository
   (`@../x.md`): the first resolves, the second is not a router.
2. An unparsable `package.json` (invalid JSON, or scripts not an object): skipped, never a crash.
3. A tracked vendored manifest (`node_modules/x/package.json`, `.venv/...`): never a package.
4. The same paragraph in two docs inside code fences, or differing only in whitespace or CRLF line endings: fenced
   ones never count, whitespace-only differences still match.
5. A tracked `.env.example` holding a `run:`-like line: never read.

---

### Task 1: Router and doc state

**Files:**
- Create: `scripts/docs_baseline.py`
- Test: `tests/test_docs_baseline.py`

**Interfaces:**
- Consumes: `docs_check._read(root, rel) -> str | None`, `docs_coverage._text(root, rel) -> str | None`,
  `sync_instructions.AGENTS_POINTER`.
- Produces:
  - `router_state(root: Path) -> dict` with keys `router` (posix rel path or `None`), `router_conflict` (list of
    two paths or `[]`), `inline` (list of root `CLAUDE.md`/`AGENTS.md` that hold instructions, not only a pointer),
    `router_placeholders` (placeholder lines found in the router, in file order), `router_lines` (int, 0 without one).
  - `doc_state(root: Path, docs: list) -> list` of `{"path": rel, "lines": int}` for the given docs plus every
    `CLAUDE.md`/`AGENTS.md` in the universe, sorted by path.
  - `repeated(root: Path, docs: list) -> list` of `{"text": first 120 chars of the normalized paragraph, "docs":
    [rel, ...]}`, sorted by text.
  - `PLACEHOLDERS: tuple`, `ROUTER_BUDGET = 150`, `MIN_REPEAT = 80`.

- [ ] **Step 1: Write the failing tests** (fixture: `git_repo`, `commit`, `write` from `test_docs_check`)
  - `test_router_from_claude_pointer`: `CLAUDE.md` = `@docs/AI_CONTEXT.md\n`, `docs/AI_CONTEXT.md` exists →
    `router == "docs/AI_CONTEXT.md"`, `inline == []`, `router_conflict == []`.
  - `test_router_from_escaped_pointer`: `CLAUDE.md` = `@docs/AI\ CONTEXT.md\n` and that file exists → resolved.
  - `test_router_from_agents_pointer_then_default`: only `AGENTS.md` with `AGENTS_POINTER.format("x/C.md")` → `x/C.md`;
    no pointers but `docs/AI_CONTEXT.md` exists → that path; nothing → `None` and `router_lines == 0`.
  - `test_pointer_outside_or_missing_is_no_router`: `@../x.md` (file exists outside) and `@docs/gone.md` → `None`.
  - `test_conflicting_pointers`: `CLAUDE.md` → `a.md`, `AGENTS.md` → `b.md`, both exist →
    `router_conflict == ["a.md", "b.md"]`, `router == "a.md"`.
  - `test_inline_instruction_files`: root `CLAUDE.md` = `# Rules\nUse tabs.\n` → `inline == ["CLAUDE.md"]`.
  - `test_placeholders_listed`: router rendered from `templates/AI_CONTEXT.md.template` with `{{test}}` etc. replaced
    by `Not configured` → `router_placeholders == ["Describe the project here.", "Not configured",
    "Describe project conventions here."]` in file order (each placeholder once, matched as a substring of a line).
  - `test_doc_state_counts_lines`: two docs of 3 and 5 lines → `[{"path": ..., "lines": 3}, ...]` sorted.
  - `test_repeated_paragraphs`: the same 90-character paragraph in `AGENTS.md` and `docs/agents/a.md` (one with CRLF
    and doubled spaces) → one entry with both docs; the same paragraph inside ``` fences in both → none; a 60-char
    paragraph → none; a block of only table rows and headings → none; a `@pointer` line → none.

- [ ] **Step 2: Run them and see each fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_baseline.py`
Expected: FAIL (`ModuleNotFoundError: docs_baseline`).

- [ ] **Step 3: Implement `router_state`, `doc_state`, `repeated` in `scripts/docs_baseline.py`**
  Pointer parsing: `CLAUDE.md` pointer is the first non-blank line starting with `@`, with `\ ` unescaped; `AGENTS.md`
  pointer via a regex built from `AGENTS_POINTER` (`re.escape` around the `{}` slot). A target counts only when it is a
  file inside the root after `resolve()`. A root file is `inline` when it has non-blank lines other than its pointer.
  Paragraphs: normalize `\r\n`, drop fenced blocks, split on blank lines, drop lines starting with `#`, `|` or `@`,
  collapse whitespace, keep paragraphs of `MIN_REPEAT` characters or more.

- [ ] **Step 4: Run the tests; all pass; `ruff check .` clean**

- [ ] **Step 5: Commit** `Add the baseline router, doc and repetition checks` (Refs the spec).

### Task 2: Project map (packages, commands, layout)

**Files:**
- Modify: `scripts/docs_baseline.py`
- Test: `tests/test_docs_baseline.py`

**Interfaces:**
- Consumes: Task 1's module; `docs_coverage._text`, `docs_check._matches`.
- Produces:
  - `packages(universe: list) -> list` of `{"dir": rel, "manifest": name, "context": bool}` (`context`: the
    directory's `AI_CONTEXT.md` is in the universe); root manifests are not packages.
  - `commands(root: Path, universe: list) -> list` of `{"source": rel, "name": str, "command": str}`, in universe
    order: `package.json` `scripts` entries (root and packages); `Makefile` targets (`^([A-Za-z0-9_.-]+):` not
    starting with `.`, command `make <target>`); `pyproject.toml` sections `[tool.pytest...]`, `[tool.ruff...]`,
    `[tool.mypy...]` (name `pytest`/`ruff`/`mypy`, command `pytest`/`ruff check .`/`mypy .`); single-line workflow
    `run:` steps in `.github/workflows/*.yml|yaml` (name `run`, command the text after `run:`).
  - `readable(universe: list, opts: dict) -> list`: the universe without `.env*` basenames, paths under `SKIP_DIRS`
    or a dot-directory (except `.github/workflows/`), and paths matching `opts["ignore"]`. `baseline` (Task 3) applies
    it before calling `packages`, `commands` and `layout`.
  - `layout(universe: list) -> dict` with `dirs` (`{"dir": top-level dir, "files": n}`, sorted by count desc then
    name) and `extensions` (top five `{"ext": ".py", "files": n}`; files without an extension are skipped).
  - `MANIFESTS: tuple`, `SKIP_DIRS: tuple`.

- [ ] **Step 1: Write the failing tests**
  - `test_packages_and_nested_contexts`: `web/package.json`, `api/pyproject.toml`, `api/AI_CONTEXT.md`,
    `package.json` at the root, `node_modules/x/package.json`, `.venv/y/setup.py`, `svc/App.csproj` →
    `[{"dir": "api", ..., "context": True}, {"dir": "svc", "manifest": "App.csproj", ...}, {"dir": "web", ...,
    "context": False}]`.
  - `test_commands_from_each_source`: `package.json` `{"scripts": {"test": "jest"}}`, a `Makefile` with `lint:` and
    `.PHONY:`, `pyproject.toml` with `[tool.pytest.ini_options]` and `[tool.ruff]`, `.github/workflows/ci.yml` with
    `      - run: npm test` → each appears once with its source; `.PHONY` does not.
  - `test_bad_manifests_are_skipped`: `package.json` = `{not json` and another with `"scripts": []` → no commands, no
    exception.
  - `test_readable_drops_env_vendored_and_ignored`: `readable([".env.example", "a/.env", "node_modules/x/a.js",
    ".venv/b.py", ".github/workflows/ci.yml", "gen/x.py", "src/a.py"], {"ignore": ["gen/*"]}) ==
    [".github/workflows/ci.yml", "src/a.py"]`.
  - `test_layout_counts`: 3 files in `src/`, 1 in `docs/`, a root file → dirs `src` 3 then `docs` 1; extensions
    counted; at most five.

- [ ] **Step 2: Run; each fails** (`AttributeError`).

- [ ] **Step 3: Implement `readable`, `packages`, `commands`, `layout`.** JSON errors and non-dict `scripts` are
  skipped; files are read through `docs_coverage._text`.

- [ ] **Step 4: Run the file's tests and `ruff check .`; pass.**

- [ ] **Step 5: Commit** `Add the baseline project map`.

### Task 3: Evidence wiring and CLI

**Files:**
- Modify: `scripts/docs_coverage.py` (`collect`, `summary`), `scripts/docs_check.py` (`coverage` subparser,
  `_coverage`), `scripts/docs_baseline.py` (`baseline`)
- Test: `tests/test_docs_coverage.py`

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces:
  - `docs_baseline.baseline(root: Path, universe: list, docs: list, opts: dict) -> dict` with keys `docs`
    (`doc_state`), every `router_state` key, `packages`, `commands`, `layout`, `repeated`.
  - `docs_coverage.collect(root, months=6, config=None, baseline=False)`: always adds `router_state(root)` under
    `"router"`; adds `"baseline"` only when `baseline` is true.
  - `summary(result, path)`: when `baseline` is present, adds lines `baseline router: <path or none>
    (<n> lines, <k> placeholders)`, `packages without a nested AI_CONTEXT.md: <n>  <first entries>`,
    `command candidates: <n>`, `repeated paragraphs: <n>`; without it, when the router is `None` or has placeholders,
    adds `no project baseline yet: run /cost-aware-orchestrator:docs-coverage --baseline`.
  - `docs_check.py coverage --baseline` passes `baseline=True`.

- [ ] **Step 1: Write the failing tests**
  - `test_baseline_evidence_in_the_file`: a repo with `CLAUDE.md` pointer, a placeholder router, `web/package.json`;
    `main(["coverage", "--baseline"])` → exit 0; the JSON has `baseline.router == "docs/AI_CONTEXT.md"`,
    `baseline.packages[0]["dir"] == "web"`; stdout has `baseline router:`.
  - `test_normal_run_suggests_the_baseline`: same repo without `--baseline` → no `baseline` key; stdout has
    `--baseline`; after replacing the placeholders with real text, stdout has no `--baseline`.
  - `test_baseline_never_reads_env_files`: a tracked `.env.example` with `run: x`; `docs_coverage._text`
    monkeypatched to record paths; `collect(..., baseline=True)` never requests `.env.example`.
  - `test_baseline_rejects_bad_months`: `coverage --baseline --months 0` → exit 2.
  - `test_baseline_outside_git_is_skipped`: as the existing skipped test, with `--baseline`.

- [ ] **Step 2: Run; each fails.**

- [ ] **Step 3: Implement.** `collect` computes the universe as today and passes the same filtered doc list
  (`docs`); the router check costs no git call beyond those `collect` already makes.

- [ ] **Step 4: Run `tests/test_docs_coverage.py tests/test_docs_baseline.py tests/test_docs_check.py`; pass.**

- [ ] **Step 5: Commit** `Collect the baseline evidence with coverage --baseline`.

### Task 4: Command, setup offer and router template

**Files:**
- Modify: `commands/docs-coverage.md`, `commands/setup.md` (step 5), `templates/AI_CONTEXT.md.template`
- Test: `tests/test_docs_sync_command.py`

**Interfaces:**
- Consumes: Task 3's `coverage --baseline` output and JSON keys.

- [ ] **Step 1: Write the failing tests**
  - `test_coverage_command_has_a_baseline_mode`: `commands/docs-coverage.md` front matter `argument-hint` contains
    `--baseline`; the text contains each of: `coverage --baseline`, `structure summary`, `.env`, `run /setup first`
    (exact phrase `` run `/cost-aware-orchestrator:setup` first ``), `router_placeholders`, `two or more components`,
    `3 or more`, `enforced by tooling`, `only what differs`, `Enhance`, `150 lines`, `repeated`,
    `never drops a fact`, `git status --porcelain`, `Outside git`, `steps 4 to 8`.
  - `test_setup_offers_the_baseline`: `commands/setup.md` contains `docs-coverage --baseline`, `placeholders` and
    `git status --porcelain`.
  - `test_template_routine_names_the_baseline`: the template contains `docs-coverage --baseline`.
  - Keep `test_coverage_command_keeps_its_steps` passing unchanged.

- [ ] **Step 2: Run; each fails.**

- [ ] **Step 3: Write the text.**
  - Command: argument line accepts `[--baseline] [--months N]`; a `## Baseline mode` section after step 8 listing,
    in the spec's words, the differences in evidence, scout brief (the brief text names the `baseline` keys, asks for
    a structure summary of components with directory, purpose and entry points, conventions seen in config or
    consistent code, and confirmed commands, and forbids reading `.env*` or secret files), proposal rows (router
    first with the `inline`/`router_conflict` rule; lean creates with their evidence conditions; Enhance rows; trim
    rows), the writing guard, and "Building, the done list, verify and the closing table are steps 4 to 8."
  - Setup step 5: after the split paragraph, the offer and its conditions, as the spec's "Where it is offered".
  - Template: after the existing coverage line, `For a project without these docs yet, run
    /cost-aware-orchestrator:docs-coverage --baseline.`

- [ ] **Step 4: Run `tests/test_docs_sync_command.py`; pass.**

- [ ] **Step 5: Commit** `Add the baseline mode to the coverage command and offer it from setup`.

### Task 5: Docs, version and this repository's run

**Files:**
- Modify: `README.md` (the docs-sync paragraph that describes `/cost-aware-orchestrator:docs-coverage`),
  `docs/agents/architecture.md` (Docs sync section, and the module list if it lists scripts),
  `.claude-plugin/plugin.json` (`0.25.0`)

- [ ] **Step 1:** Document the mode, the evidence it adds and the setup offer in README and architecture.md, in one
  place each; `docs_check.py report` lists them for `scripts/docs_baseline.py` (AD row) — fix or verify each.
- [ ] **Step 2:** Bump the version; run `ruff check .`, the full suite (`~/anaconda3/bin/python3 -m pytest -q`) and
  `python3 scripts/docs_check.py report`: no dead paths, no uncovered files.
- [ ] **Step 3: Commit** `Document the baseline mode; bump to 0.25.0`.
- [ ] **Step 4:** Run `python3 scripts/docs_check.py coverage --baseline` here, follow the command's baseline mode up
  to the proposal table, and **stop**: show the table and wait for the user's yes. Expected: no create rows (the
  router exists); trim rows only where evidence shows them.
