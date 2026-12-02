# Coverage audit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Find what no doc covers (`docs_check.py coverage`), suggest the audit from the `Stop` hook, ship the
`/cost-aware-orchestrator:docs-coverage` command, and run it once on this repository.

**Architecture:** The evidence code lives in a new `scripts/docs_coverage.py` that reuses `docs_check`'s config,
doc set, git helpers and `check()`; `docs_check.py coverage` is its entry point. The hook reads the
`uncovered` list it already computes. Judgment (classify, propose, build) lives in a command file.

**Tech Stack:** Python 3 standard library, pytest, Markdown command files.

**Spec:** `docs/superpowers/specs/2026-12-02-coverage-audit-design.md`

## Global Constraints

- Standard library only; Python 3.8+ compatible; `from __future__ import annotations`; four-space indent.
- Invalid config exits 2 with a clear message (`ConfigError` → `error: ...` on stderr).
- Evidence output path: `.claude/orchestrator/docs-sync/coverage.json`; the folder holds a `.gitignore` of `*`.
- Every extractor result is a candidate, labelled `candidates` in the JSON.
- `coverage_hint` default 10, non-negative integer, `0` turns the notice off; notice at most once per session,
  never blocking.
- Notice text: `[cost-aware-orchestrator] N changed files no doc covers; consider /cost-aware-orchestrator:docs-coverage.`
- Nothing is written by the command before the user's yes; headless `/smart-task` never runs it.
- `.claude-plugin/plugin.json` version 0.24.0.
- Tests offline, following `docs/agents/rules/tests.md`; run with `~/anaconda3/bin/python3 -m pytest -q`.
- Never commit `.claude/orchestrator/`, `.claude/engine-state.json`, `.env`. No AI attribution in commits.

## Review Focus

1. A binary or very large tracked file (images, archives): the extractors must skip it, not crash or hang.
   Test in Task 3 (`test_binary_and_large_files_are_skipped`).
2. Shell scripts assign and read their own variables (`name=...; echo "$name"`, `local x`): those are not env
   vars. Test in Task 3 (`test_shell_locals_and_builtins_are_not_env_vars`).
3. Workflow YAML with comments, blank lines and nested keys inside `jobs:`: only the direct children are jobs.
   Test in Task 3 (`test_yaml_keys_one_level_under_the_parent`).
4. Running `coverage` in a repository whose history is younger than `--months` must cover the root commit's
   own files (they changed inside the window). Test in Task 2 (`test_young_repository_covers_all_history`).
5. The hook's coverage notice must ride on a block without hiding it, and stay silent on the next stop. Test
   in Task 4 (`test_coverage_notice_rides_on_a_block_once`).

---

### Task 1: Config keys `coverage_hint` and `lists`

**Files:**
- Modify: `scripts/docs_check.py` (`DEFAULTS`, `LIST_KEYS`, `settings`)
- Modify: `templates/orchestrator.config.json` (`docs_sync`)
- Test: `tests/test_docs_check.py`

**Interfaces:**
- Produces: `docs_check.settings(config) -> dict` now also returns `coverage_hint: int` (default 10) and
  `lists: list[dict]` (default `[]`), validated. `LIST_KEYS` stays the string-list keys only (excludes `lists`).

- [ ] **Step 1: Write the failing tests** in `tests/test_docs_check.py`

```python
def test_coverage_defaults():
    opts = docs_check.settings({})
    assert opts["coverage_hint"] == 10 and opts["lists"] == []


@pytest.mark.parametrize("value", [-1, True, "10", 1.5])
def test_invalid_coverage_hint(value):
    with pytest.raises(ConfigError, match="coverage_hint"):
        docs_check.settings({"docs_sync": {"coverage_hint": value}})


@pytest.mark.parametrize("entry", [
    "agents/*.md", {}, {"files": 3}, {"files": "a/*", "pattern": "("}, {"files": "a/*", "pattern": "x"},
    {"files": "a/*", "pattern": "(a)(b)"}, {"files": "a/*", "docs": "README.md"}, {"files": "a/*", "other": 1},
])
def test_invalid_lists_entry(entry):
    with pytest.raises(ConfigError, match="lists"):
        docs_check.settings({"docs_sync": {"lists": [entry]}})


def test_valid_lists_entry():
    entry = {"files": "agents/*.md", "pattern": r"^name: (\w+)", "docs": ["README.md"]}
    assert docs_check.settings({"docs_sync": {"lists": [entry]}})["lists"] == [entry]
```

- [ ] **Step 2: Run** `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py -k "coverage or lists"`
  Expected: FAIL (`KeyError: 'coverage_hint'`, no `ConfigError`).

- [ ] **Step 3: Implement** in `scripts/docs_check.py`: add `"coverage_hint": 10, "lists": []` to `DEFAULTS`;
  `LIST_KEYS` excludes `lists`; `settings` rejects a `coverage_hint` that is a `bool`, not an `int`, or negative
  (`docs_sync.coverage_hint must be a non-negative integer`), and a `lists` value that is not a list of objects
  whose keys are within `files` (required string), `pattern` (string that compiles with exactly one group,
  `re.compile(p).groups == 1`) and `docs` (list of strings); every message starts `docs_sync.lists`. Add both
  keys to `templates/orchestrator.config.json` in the same order (`test_template_defaults_match_the_module`
  keeps them equal).

- [ ] **Step 4: Run** `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py`
  Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/docs_check.py templates/orchestrator.config.json tests/test_docs_check.py
git commit -m "Add docs_sync coverage_hint and lists config keys"
```

### Task 2: `docs_check.py coverage`: base, uncovered, churn, subjects, output

**Files:**
- Create: `scripts/docs_coverage.py`
- Modify: `scripts/docs_check.py` (`ref_globs` helper, `main` subcommand)
- Test: `tests/test_docs_coverage.py`

**Interfaces:**
- Consumes: `docs_check.settings`, `docs_check.check(root, base, config)`, `docs_check._git`, `docs_check._split`,
  `docs_check.EMPTY_TREE`, `docs_check.GitError`, `engine_state.load_config`.
- Produces:
  - `docs_check.ref_globs(root: Path, opts: dict) -> tuple[list, list]`: `(doc_globs, ref_globs)`, exactly what
    `check()` computes inline today; `check()` uses it.
  - `docs_coverage.coverage_base(root: Path, months: int) -> tuple[str, str]`: `(base, kind)`, kind `"before"`
    (`git rev-list -1 --before="<months> months ago" HEAD`), `"all"` (commits exist, none old enough: base
    `EMPTY_TREE`, so the root commit's files count) or `"empty"` (no commit: `EMPTY_TREE`).
  - `docs_coverage.collect(root: Path, months: int = 6, config: dict | None = None) -> dict` with keys `months`,
    `base`, `base_kind`, `commits` (int), `uncovered` (list[str]), `churn` (list of `{"dir", "commits"}`, most
    first, `.` for the root), `subjects` (list[str], newest first), `candidates` (dict, filled in Task 3: keys
    `env_vars`, `ci_jobs`, `compose_services`, `lists`, each a list of `{"name", "file"}`), `written_from`
    (list, filled in Task 3), and `skipped` (str) instead of the evidence when git is missing.
  - `docs_coverage.write(root: Path, result: dict) -> Path`: writes the JSON, creating the folder and its
    `.gitignore` (`*\n`) when missing.
  - `docs_coverage.summary(result: dict, path: str) -> str`: at most about 15 lines: the base (`since <base7>`,
    `all history`, or `no commits`), the commit count, `uncovered: N` with the first entries, the busiest
    directories that hold uncovered files, each candidate list's size, the `Written from` count, and the path.
  - CLI: `docs_check.py coverage [--months N]`: N must be > 0 (else `error: --months must be a positive integer`,
    exit 2); prints the summary, exit 0; `ConfigError` exit 2; skipped prints `docs coverage skipped: <reason>`,
    exit 0, writes nothing.

- [ ] **Step 1: Write the failing tests** in `tests/test_docs_coverage.py` (reuse `git_repo`, `commit`, `write`
  from `test_docs_check`; add `commit_at(root, files, date)` setting `GIT_AUTHOR_DATE`/`GIT_COMMITTER_DATE`
  through `monkeypatch` or `env`):

```python
def test_base_is_the_last_commit_before_the_window(git_repo):
    commit_at(git_repo, {"a/x.py": "1"}, "2020-01-01T00:00:00")
    old = head(git_repo)
    commit(git_repo, {"a/y.py": "2"})
    assert docs_coverage.coverage_base(git_repo, 6) == (old, "before")
    result = docs_coverage.collect(git_repo, 6, config={})
    assert result["commits"] == 1 and "a/y.py" in result["uncovered"] and "a/x.py" not in result["uncovered"]


def test_young_repository_covers_all_history(git_repo):
    commit(git_repo, {"a/x.py": "1"})
    assert docs_coverage.coverage_base(git_repo, 6) == (docs_check.EMPTY_TREE, "all")
    assert "a/x.py" in docs_coverage.collect(git_repo, 6, config={})["uncovered"]


def test_repository_without_commits(git_repo):
    write(git_repo, {"a/x.py": "1"})
    result = docs_coverage.collect(git_repo, 6, config={})
    assert result["base_kind"] == "empty" and result["commits"] == 0 and "a/x.py" in result["uncovered"]


def test_churn_counts_commits_per_directory_and_subjects(git_repo):
    commit(git_repo, {"a/x.py": "1", "b/y.py": "1"})
    commit(git_repo, {"a/x.py": "2"})
    result = docs_coverage.collect(git_repo, 6, config={})
    assert result["churn"][0] == {"dir": "a", "commits": 2}
    assert {"dir": "b", "commits": 1} in result["churn"] and result["subjects"] == ["c", "c"]


def test_documented_code_is_not_uncovered(git_repo):
    commit(git_repo, {"a/x_tool.py": "1", "AGENTS.md": "Uses `a/x_tool.py`.\n"})
    assert "a/x_tool.py" not in docs_coverage.collect(git_repo, 6, config={})["uncovered"]


def test_cli_writes_the_file_and_prints_a_summary(git_repo, monkeypatch, capsys):
    commit(git_repo, {"a/x.py": "1"})
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(git_repo))
    assert docs_check.main(["coverage", "--months", "3"]) == 0
    out = capsys.readouterr().out
    path = git_repo / ".claude/orchestrator/docs-sync/coverage.json"
    assert json.loads(path.read_text())["months"] == 3
    assert (path.parent / ".gitignore").read_text() == "*\n"
    assert "uncovered: 1" in out and ".claude/orchestrator/docs-sync/coverage.json" in out


@pytest.mark.parametrize("months", ["0", "-2"])
def test_cli_rejects_a_bad_window(git_repo, monkeypatch, capsys, months):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(git_repo))
    assert docs_check.main(["coverage", "--months", months]) == 2
    assert "--months" in capsys.readouterr().err


def test_cli_outside_git_is_skipped(project, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    assert docs_check.main(["coverage"]) == 0
    assert "skipped" in capsys.readouterr().out
    assert not (project / ".claude/orchestrator/docs-sync/coverage.json").exists()
```

  (`head(root)` returns `git rev-parse HEAD`; `project` is the existing conftest fixture. If `project` is
  inside a git checkout, `chdir`/`GIT_CEILING_DIRECTORIES` as `test_docs_check`'s non-repo test does.)

- [ ] **Step 2: Run** `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_coverage.py`
  Expected: FAIL (`ModuleNotFoundError: docs_coverage`).

- [ ] **Step 3: Implement** `ref_globs` (move the inline computation out of `check()`), `docs_coverage.py`
  (module docstring; `coverage_base`, `collect`, `write`, `summary`; churn from
  `git log --format=%x00 --name-only <range>`, one count per commit per parent directory; the range is
  `<base>..HEAD` for `before`, `HEAD` for `all`, none for `empty`), and the `coverage` subparser in
  `docs_check.main` (imports `docs_coverage` inside `main`, avoiding a cycle).

- [ ] **Step 4: Run** `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_coverage.py tests/test_docs_check.py`
  Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/docs_coverage.py scripts/docs_check.py tests/test_docs_coverage.py
git commit -m "Add docs_check.py coverage: base, uncovered code and churn"
```

### Task 3: List candidates and stale `Written from` lists

**Files:**
- Modify: `scripts/docs_coverage.py`
- Test: `tests/test_docs_coverage.py`

**Interfaces:**
- Consumes: Task 2's `collect`, `docs_check.ref_globs`, `docs_check._matches`, `docs_check.TICKED`,
  `docs_check.WRITTEN_FROM`.
- Produces (all on `collect()`'s result):
  - `candidates.env_vars`, `candidates.ci_jobs`, `candidates.compose_services`, `candidates.lists`: sorted lists
    of `{"name": str, "file": str}`, one entry per (name, first file), for names no reference doc names as a
    whole word, case-sensitive (`(?<![A-Za-z0-9_])NAME(?![A-Za-z0-9_])`).
  - `written_from`: list of `{"doc": str, "dir": str, "added": [str]}`, only entries with files.

Rules the tests pin:
- Scanned files: tracked and untracked, not matching `ignore`, `uncovered_ignore` or the reference globs, not
  `.md`; skipped when larger than 1 MB or containing a NUL byte in the first 8 KB.
- Env var names are upper case (`[A-Z_][A-Z0-9_]*`). Patterns: `getenv("X")` / `Getenv("X")`,
  `environ["X"]`, `environ.get("X")`, `process.env.X`, `process.env["X"]`, Rust `env::var("X")`; in `*.sh` and
  `*.bash`, `$X` and `${X...}` except variables the same script assigns (`X=`, `local X`, `export X=`,
  `readonly X`, `for X in`, `read X`) and the shell built-ins
  `HOME PATH PWD OLDPWD USER SHELL TMPDIR IFS RANDOM LINENO SECONDS HOSTNAME LANG TERM BASH_SOURCE BASH_VERSION`.
- YAML: the keys one indentation level under a top-level `jobs:` (files `.github/workflows/*.yml|*.yaml`) or
  `services:` (basename `compose*.y?ml` or `docker-compose*.y?ml`), skipping blank and `#` lines, stopping at
  the next line indented no deeper than the parent.
- `lists`: `files` matched with `docs_check._matches`; names are the pattern's captures (`re.findall`, multiline)
  or the file's stem; checked against `docs` (missing docs read as empty) or the reference docs.
- `written_from`: for each doc in the doc set with a `Written from` line, each backticked token without `*`:
  its directory is the token without a trailing `/`, or its parent; skip `""` (a top-level file). Added files:
  `git diff --diff-filter=A --no-renames --name-only <since> HEAD -- <dir>`, `<since>` the doc's last commit
  (`git log -1 --format=%H -- <doc>`) or the coverage base when it has none; keep those whose path and
  basename the doc text does not contain.

- [ ] **Step 1: Write the failing tests**

```python
def names(result, key):
    return {e["name"] for e in result["candidates"][key]}


def test_env_vars_from_python_js_and_go(git_repo):
    commit(git_repo, {
        "a/x.py": 'os.getenv("API_URL"); os.environ["TOKEN_DIR"]; os.environ.get("DOCUMENTED")\n',
        "web/y.js": "process.env.PORT; process.env['NODE_MODE']\n",
        "cmd/z.go": 'os.Getenv("GO_FLAG")\n',
        "AGENTS.md": "Set `DOCUMENTED` first.\n",
    })
    got = names(docs_coverage.collect(git_repo, 6, config={}), "env_vars")
    assert got == {"API_URL", "TOKEN_DIR", "PORT", "NODE_MODE", "GO_FLAG"}


def test_shell_locals_and_builtins_are_not_env_vars(git_repo):
    commit(git_repo, {"s/run.sh": 'local name=1\nOUT=x\necho "$name $OUT $HOME ${CONFIG_DIR:-/etc} $PATH"\n'
                                  "for ITEM in a; do echo $ITEM; done\n"})
    assert names(docs_coverage.collect(git_repo, 6, config={}), "env_vars") == {"CONFIG_DIR"}


def test_yaml_keys_one_level_under_the_parent(git_repo):
    commit(git_repo, {
        ".github/workflows/ci.yml": "on: push\njobs:\n  # comment\n  lint:\n    runs-on: x\n    steps:\n"
                                    "      - run: a\n\n  test:\n    runs-on: x\nenv:\n  FOO: 1\n",
        "deploy/docker-compose.yml": "services:\n  db:\n    image: x\n  web:\n    image: y\nvolumes:\n  data:\n",
        "AGENTS.md": "The `web` service.\n",
    })
    result = docs_coverage.collect(git_repo, 6, config={})
    assert names(result, "ci_jobs") == {"lint", "test"} and names(result, "compose_services") == {"db"}


def test_configured_lists_with_and_without_pattern(git_repo):
    commit(git_repo, {"agents/alpha.md": "x", "agents/beta.md": "x", "README.md": "Agents: alpha.\n",
                      "m/roles.py": 'ROLES = ("scout", "docs")\n', "AGENTS.md": "Roles: scout.\n"})
    config = {"docs_sync": {"lists": [{"files": "agents/*.md", "docs": ["README.md"]},
                                      {"files": "m/roles.py", "pattern": r'"(\w+)"'}]}}
    assert names(docs_coverage.collect(git_repo, 6, config=config), "lists") == {"beta", "docs"}


def test_missing_list_doc_makes_every_name_a_candidate(git_repo):
    commit(git_repo, {"agents/alpha.md": "x", "AGENTS.md": "alpha\n"})
    config = {"docs_sync": {"lists": [{"files": "agents/*.md", "docs": ["nope.md"]}]}}
    assert names(docs_coverage.collect(git_repo, 6, config=config), "lists") == {"alpha"}


def test_binary_and_large_files_are_skipped(git_repo):
    commit(git_repo, {"a/big.py": "os.getenv('BIG_VAR')\n" + "#" * 1_100_000, "AGENTS.md": "x\n"})
    (git_repo / "a/blob.py").write_bytes(b"\x00os.getenv('BIN_VAR')")
    assert names(docs_coverage.collect(git_repo, 6, config={}), "env_vars") == set()


def test_new_files_in_a_written_from_directory(git_repo):
    commit(git_repo, {"docs/agents/api.md": "# API\n\nWritten from `api/routes.py`\n\nSee `api/auth.py`.\n",
                      "api/routes.py": "1", "api/auth.py": "1"})
    commit(git_repo, {"api/billing.py": "1", "api/auth.py": "2"})
    result = docs_coverage.collect(git_repo, 6, config={})
    assert result["written_from"] == [{"doc": "docs/agents/api.md", "dir": "api", "added": ["api/billing.py"]}]
```

- [ ] **Step 2: Run** `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_coverage.py`
  Expected: the new tests FAIL (empty candidate lists), Task 2's still PASS.

- [ ] **Step 3: Implement** the extractors and `written_from` in `scripts/docs_coverage.py` and call them from
  `collect`.

- [ ] **Step 4: Run** `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_coverage.py`
  Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/docs_coverage.py tests/test_docs_coverage.py
git commit -m "Report list candidates and stale Written from lists in the coverage evidence"
```

### Task 4: `Stop` hook coverage notice

**Files:**
- Modify: `hooks/scripts/docs_sync_stop.py` (`_normal`, `decide`, `main`)
- Test: `tests/test_docs_sync_stop.py`

**Interfaces:**
- Consumes: `docs_check.settings(config)["coverage_hint"]`, `result["uncovered"]` (absent in old test results:
  read with `.get("uncovered", [])`).
- Produces: `decide(result, state, mode, coverage_hint: int = 10) -> tuple`; state gains
  `coverage_noticed: bool`; `main` passes the configured hint.

- [ ] **Step 1: Write the failing tests**

```python
NOTICE = "consider /cost-aware-orchestrator:docs-coverage"


def uncovered(n, **kw):
    r = result(**kw)
    r["uncovered"] = [f"a/f{i}.py" for i in range(n)]
    return r


def test_coverage_notice_over_the_hint_once_per_session():
    out, state = docs_sync_stop.decide(uncovered(11), FRESH, "block")
    assert out == {"systemMessage": f"[cost-aware-orchestrator] 11 changed files no doc covers; {NOTICE}."}
    assert state["coverage_noticed"] is True
    assert docs_sync_stop.decide(uncovered(11), state, "block")[0] is None


def test_coverage_notice_at_or_under_the_hint_or_off():
    assert docs_sync_stop.decide(uncovered(10), FRESH, "report")[0] is None
    assert docs_sync_stop.decide(uncovered(50), FRESH, "report", coverage_hint=0)[0] is None
    assert NOTICE in docs_sync_stop.decide(uncovered(4), FRESH, "report", coverage_hint=3)[0]["systemMessage"]


def test_coverage_notice_rides_on_a_block_once():
    r = uncovered(12, docs=[("AGENTS.md", "a/b.py")])
    out, state = docs_sync_stop.decide(r, FRESH, "block")
    assert out["decision"] == "block" and NOTICE in out["systemMessage"]
    out, _ = docs_sync_stop.decide(r, state, "block")
    assert out is None
```

  Plus one `main`-level test that a config `{"docs_sync": {"coverage_hint": 0}}` with many uncovered files
  prints nothing, following the file's existing `main` tests.

- [ ] **Step 2: Run** `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_sync_stop.py`
  Expected: the new tests FAIL (`TypeError` for `coverage_hint`, no notice).

- [ ] **Step 3: Implement**: the notice joins `notes` right after the unrelated-dead-path notice, before any
  block returns; `0` disables it; `main` passes `settings["coverage_hint"]`. Update the module docstring.

- [ ] **Step 4: Run** `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_sync_stop.py`
  Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add hooks/scripts/docs_sync_stop.py tests/test_docs_sync_stop.py
git commit -m "Suggest the coverage audit when many changed files have no doc"
```

### Task 5: The command, its pointers and the docs

**Files:**
- Create: `commands/docs-coverage.md`
- Modify: `docs/AI_CONTEXT.md` (Working routine), `templates/AI_CONTEXT.md.template` (Working routine),
  `docs/agents/change-recipes.md` (7. Release), `commands/setup.md` (step 7), `README.md` (Docs sync check
  paragraph, Example commands), `docs/agents/architecture.md` (Docs sync), `.claude-plugin/plugin.json`
- Test: `tests/test_docs_sync_command.py`

**Interfaces:**
- Consumes: the CLI and JSON keys from Tasks 2 and 3; `orchestrate.py step --role scout|docs|implementation`.

- [ ] **Step 1: Write the failing tests** in `tests/test_docs_sync_command.py`

```python
COVERAGE = ROOT / "commands" / "docs-coverage.md"


def test_coverage_command_keeps_its_steps():
    text = COVERAGE.read_text()
    front = text.split("---\n", 2)[1]
    assert "description:" in front and "allowed-tools:" in front and "argument-hint:" in front
    for needle in ('scripts/docs_check.py" coverage', ".claude/orchestrator/docs-sync/coverage.json",
                   "--role scout", "3 or more", "change-recipes.md", "candidates", "Nothing is written",
                   "a row in an existing table", "Read when", "nested `AI_CONTEXT.md`", "--role docs",
                   "--role implementation", "Written from", "## Doc ownership", "allow_missing", "Read:",
                   "dead paths", "revert", "rejected", "/smart-task"):
        assert needle in text, needle


def test_smart_task_never_runs_the_audit():
    assert "docs-coverage" not in (ROOT / "workflows" / "smart-task.js").read_text()


def test_routines_and_release_recipe_suggest_the_audit():
    for path in ("docs/AI_CONTEXT.md", "templates/AI_CONTEXT.md.template", "docs/agents/change-recipes.md",
                 "README.md"):
        assert "/cost-aware-orchestrator:docs-coverage" in (ROOT / path).read_text(), path
    assert "coverage_hint" in (ROOT / "commands" / "setup.md").read_text()
    assert "coverage_hint" in (ROOT / "README.md").read_text()
```

- [ ] **Step 2: Run** `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_sync_command.py`
  Expected: FAIL (no command file).

- [ ] **Step 3: Write `commands/docs-coverage.md`** in `docs-sync.md`'s style: frontmatter (`description`,
  `argument-hint: "[--months N]"`, `allowed-tools: Bash, Read, Agent`); argument validation (a positive
  integer, else usage and stop); a line that headless `/smart-task` never runs it; then the spec's steps 1 to 7
  (Goal 3) in order: run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docs_check.py" coverage [--months N]` and read
  the JSON; the scout step (`orchestrate.py step --role scout --task-route complex --task-id
  docs-coverage-<timestamp>`, brief pointing at the file's `subjects` and `docs/agents/change-recipes.md`;
  handle statuses as `docs-sync.md` does); the gap table (gap | evidence | home | reason; candidates called
  candidates) and "Nothing is written" before the yes; smallest home order and the three conditions; build
  (facts dumped first; rows and sections `--role docs --task-route standard`, new docs and recipes
  `--role implementation --task-route standard`; the doc conventions); the done list; verify (no dead paths;
  edit a source file, check `report` lists the new doc, revert the edit; rerun `coverage`); end with the table,
  each row approved and built, or rejected with its reason.

- [ ] **Step 4: Update the pointers and docs**:
  - Routine in `docs/AI_CONTEXT.md` and the template: one line after the numbered steps, "After adding a
    package or integration, run `/cost-aware-orchestrator:docs-coverage`." (template: plain text, no dead
    paths; `test_template_is_a_router_without_dead_paths` must stay green).
  - Recipe 7: a step before Lint, "Coverage: run `/cost-aware-orchestrator:docs-coverage` and handle the gaps
    it proposes." (the tail test compares only the last four steps).
  - `commands/setup.md` step 7: the notice past `docs_sync.coverage_hint` (default 10) and the command.
  - `README.md`: the command in Example commands; in the Docs sync check paragraph, the coverage notice, the
    command, and `coverage_hint` and `lists` in the key list.
  - `docs/agents/architecture.md` (Docs sync): `docs_check.py coverage` and `scripts/docs_coverage.py`, the
    evidence file, the hook notice.
  - `.claude-plugin/plugin.json` version 0.24.0.

- [ ] **Step 5: Run** `~/anaconda3/bin/python3 -m pytest -q`, `ruff check .`, `python3 scripts/docs_check.py report`
  Expected: suite PASS; ruff clean; report has no `dead_paths` and every listed doc was updated in this task.

- [ ] **Step 6: Commit**

```bash
git add commands/docs-coverage.md docs/AI_CONTEXT.md templates/AI_CONTEXT.md.template docs/agents/change-recipes.md \
  commands/setup.md README.md docs/agents/architecture.md .claude-plugin/plugin.json tests/test_docs_sync_command.py
git commit -m "Add the docs-coverage command and point the routine and release at it"
```

### Task 6: Run the audit on this repository

**Files:** decided by the approved gaps (docs only, plus `docs_sync` config or ownership rows they need).

- [ ] **Step 1:** Run `python3 scripts/docs_check.py coverage` (6 months; this repository is younger, so all
  history). Expected: summary with base `all history`.
- [ ] **Step 2:** Follow `commands/docs-coverage.md` steps 2 and 3: classify the subjects (scout row), build the
  gap table.
- [ ] **Step 3: STOP.** Show the gap table to the user and wait for their yes per row. Nothing is written before.
- [ ] **Step 4:** Build the approved rows (step 5 of the command, routed by tier) and meet the done list.
- [ ] **Step 5:** Verify as the command says; rerun `coverage` and confirm only rejected gaps remain; run
  `~/anaconda3/bin/python3 -m pytest -q` and `ruff check .`.
- [ ] **Step 6: Commit** the built docs (`Fill the documentation gaps the coverage audit found`); keep the
  gap table, with every rejected gap's reason, for the PR body.
