# Docs Sync Check and Stop Hook Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A deterministic `scripts/docs_check.py` that reports which instruction docs a working-tree change made stale, and a Stop hook (on by default) that blocks a turn on change-related dead paths and, once per doc per session, on docs to review.

**Architecture:** `docs_check.py` holds every rule and a `report` CLI; `hooks/scripts/docs_sync_stop.py` imports it, keeps per-session state under `.claude/orchestrator/docs-sync/`, and turns a result into Stop hook JSON through a pure `decide()` function. Ownership is read from `## Doc ownership` tables and `Written from` lines inside the docs; config only holds knobs.

**Tech Stack:** Python 3.8+ standard library, git CLI, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-docs-sync-check-design.md`

## Global Constraints

- Standard library only; Python 3.8-compatible; `from __future__ import annotations`; module docstrings.
- Hooks: no network, no `claude`/`codex`, never fail the stop; errors become `{"systemMessage": "[cost-aware-orchestrator] docs check skipped: <reason>"}` and exit 0.
- Stop output: `{"decision": "block", "reason": ...}` at the top level; `report` mode and notices use `systemMessage`; a clean stop prints nothing.
- Hook registration: `hooks/hooks.json` `Stop`, command `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/docs_sync_stop.py"`, timeout 10.
- Exit codes (`docs_check.py report`): 0 clean, 1 dead paths present, 2 invalid config or `--since` not a commit.
- Block limits: a change-related dead path blocks at most 3 times per session, then stays silent; a doc to review blocks once per session; at most 20 listed lines, then `  (+N more)`.
- Session id must match `^[A-Za-z0-9_-]{1,128}$`; otherwise no state and docs to review never block.
- Offline tests with real temporary git repositories; never Fable; verification: `~/anaconda3/bin/python3 -m pytest -q`, `ruff check .`, `shellcheck scripts/*.sh`.

## Review Focus

1. File names with spaces or non-ASCII characters: git quotes them unless `-z` is used; they must appear as real paths (Task 1 test `test_unusual_file_names_are_real_paths`).
2. A repository with no commit yet: `HEAD` does not exist; staged and untracked files still count (Task 1 test `test_repo_without_commits`).
3. The project root is a subdirectory of the git repository: paths stay relative to the project root (Task 1 test `test_project_in_a_repo_subdirectory`).
4. A deleted doc-set file: it counts as a modified doc and is never read (Task 3 test `test_deleted_doc_is_not_read`).
5. No `git` on `PATH`: the CLI and the hook skip quietly (Task 4 test `test_no_git_skips`, Task 5 test `test_hook_without_git_is_silent`).

---

### Task 1: Changed set, doc sets and "names" matching

**Files:**
- Create: `scripts/docs_check.py`
- Modify: `templates/orchestrator.config.json` (add the `docs_sync` block)
- Test: `tests/test_docs_check.py`

**Interfaces:**
- Produces:
  - `settings(config: dict) -> dict`: the validated `docs_sync` block; raises `engine_state.ConfigError` for a bad `stop_hook` value or a non-list-of-strings list key.
  - `check(root: Path, base: str = "HEAD", config: dict | None = None) -> dict` with keys `base`, `changed_code`, `docs_modified`, `docs_to_review` (`[{"doc", "path", "why"}]`, `why` is `"names"` or `"owns"`), `dead_paths` (`[{"doc", "path", "related"}]`), `uncovered`, `warnings`; plus `"skipped": "<reason>"` with empty lists when git is missing or `root` is not in a repository. `config=None` loads it with `engine_state.load_config(root)`.
  - `GENERIC_BASENAMES` defaults and the template's `docs_sync` block:

```json
"docs_sync": {
  "stop_hook": "block", "docs": [], "ref_docs": [], "roots": [], "allow_missing": [],
  "ignore": ["*.lock", "package-lock.json", "CHANGELOG*", ".claude/orchestrator/*"],
  "uncovered_ignore": ["tests/*", "test/*", "*/test_*", "test_*", "*_test.*", "*.spec.*", "*/migrations/*", "*.lock", "package-lock.json"],
  "generic_basenames": ["__init__", "__main__", "index", "main", "utils", "util", "helpers", "common", "types", "constants", "config", "settings", "models", "README", "setup", "conftest", "test"]
}
```

- [ ] **Step 1: Write the failing tests** in `tests/test_docs_check.py`, with a local `git_repo` fixture (on top of `project`: `git init -q`, identity via `GIT_AUTHOR_NAME/EMAIL` and `GIT_COMMITTER_NAME/EMAIL` env, one initial commit of the files the test writes) and a helper `run(root, **docs_sync)` that calls `check(root, config={"docs_sync": {**defaults, **docs_sync}})`:
  - `test_doc_naming_a_changed_file_by_path_suffix_or_basename`: `docs/AI_CONTEXT.md` cites `` `scripts/route_engine.py` ``, `AGENTS.md` mentions `route_engine.py`, `CLAUDE.md` mentions `engine/route_engine` (no extension); editing `scripts/route_engine.py` lists all three with `why == "names"`.
  - `test_generic_basename_is_not_a_match`: a doc mentions `utils.py`; editing `pkg/utils.py` lists nothing.
  - `test_identifier_boundaries`: a doc citing `ascripts/a.py` and `scripts/ab.py` is not listed for a change to `scripts/a.py`.
  - `test_modified_doc_counts_as_addressed`: editing both the code file and the doc that names it lists the doc in `docs_modified`, not in `docs_to_review`.
  - `test_untracked_and_renamed_files_count`: an untracked new file is in `changed_code`; `git mv a.py b.py` puts both `a.py` and `b.py` in `changed_code`, and a doc naming `a.py` is listed.
  - `test_readme_is_reference_only`: root `README.md` naming a changed file is listed in `docs_to_review`.
  - `test_ignored_and_markdown_files_are_not_code`: changes to `x.lock` and `notes/plan.md` leave `changed_code` empty.
  - `test_plugin_project_docs_join_the_doc_set`: with `.claude-plugin/plugin.json` present, `agents/scout.md` naming a changed file is listed; without it, it is not.
  - `test_unusual_file_names_are_real_paths`: `café.py` and `my file.py` appear exactly so in `changed_code`.
  - `test_repo_without_commits`: a fresh repo with a staged `a.py` and an untracked `b.py` reports both.
  - `test_project_in_a_repo_subdirectory`: repo at `tmp`, project at `tmp/app`, a change to `tmp/app/x.py` is reported as `x.py` and matched by `app`'s docs.
  - `test_bad_settings_raise`: `stop_hook: "loud"` and `ignore: "x"` raise `ConfigError`.

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py`
Expected: FAIL (`ModuleNotFoundError: docs_check`)

- [ ] **Step 3: Implement `settings` and `check` (changed set, doc sets, names) in `scripts/docs_check.py` and add the template block**

Git calls run with `cwd=root` and `-z`: `git diff --name-status -z -M --relative <base>` (`<base>` is the empty-tree hash `4b825dc642cb6eb9a060e54bf8d69288fbee4904` when `HEAD` does not verify and `base == "HEAD"`), `git ls-files -z --others --exclude-standard`, and `git ls-files -z --cached --others --exclude-standard` for the file universe. Globs use `fnmatch.fnmatchcase` on repo-relative paths. Doc set and reference set as in the spec ("Doc set and reference set"). A boundary match is `(?<![A-Za-z0-9_./-])<candidate>(?![A-Za-z0-9_])`, compiled once per changed file. Deleted docs are never read. Docs are read with `errors="replace"`.

- [ ] **Step 4: Run them to verify they pass**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add scripts/docs_check.py templates/orchestrator.config.json tests/test_docs_check.py
git commit -m "Add docs_check: changed code and the docs that name it"
```

### Task 2: Ownership tables, `Written from` lines and uncovered code

**Files:**
- Modify: `scripts/docs_check.py`
- Test: `tests/test_docs_check.py`

**Interfaces:**
- Consumes: `check`, `settings` (Task 1).
- Produces: `ownership(root: Path, docs: list[str]) -> tuple[list[tuple[str, str, str]], list[str]]` returning `(glob, "AD"|"M", doc)` rules and warnings; `check` fills `docs_to_review` entries with `why == "owns"`, `uncovered` and `warnings`.

- [ ] **Step 1: Write the failing tests**
  - `test_ownership_table_ad_fires_only_on_add_delete_rename`: `docs/AI_CONTEXT.md` has `## Doc ownership` with `` | `scripts/*.py` | `AD` | `docs/AI_CONTEXT.md` | ``; adding `scripts/new.py` lists the doc with `why == "owns"`; editing an existing `scripts/old.py` does not.
  - `test_ownership_table_m_fires_on_any_change`: a row `` | `hooks/*` | `M` | `README.md` | `` lists `README.md` for an edit to `hooks/x.py`.
  - `test_written_from_line_owns_its_sources`: `docs/agents/routing.md` starts `Written from `scripts/route_engine.py`, `scripts/model_map/`` (with backticks around each path); editing `scripts/model_map/a.py` lists it as `owns`.
  - `test_bad_ownership_row_is_a_warning`: a row with `X` in the second column yields one entry in `warnings` and no crash.
  - `test_uncovered_lists_code_no_doc_covers`: an edited `src/lonely.py` that no doc names or owns is in `uncovered`; `tests/test_lonely.py` is not (default `uncovered_ignore`).
  - `test_ownership_pattern_covers_regardless_of_status`: with an `AD` row for `src/*.py`, an edited `src/lonely.py` is not in `uncovered` and not in `docs_to_review`.

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py -k "ownership or written_from or uncovered"`
Expected: FAIL (`KeyError`/assertion on `owns`, `uncovered`, `warnings`)

- [ ] **Step 3: Implement `ownership` and wire it into `check`**

Table rows parse only inside a `## Doc ownership` section (until the next `## `): first cell one backticked glob, second cell exactly `AD` or `M` (backticks optional), third cell backticked doc paths; header and separator rows are skipped. A `Written from` line contributes `(path, "M", doc)` per backticked path, with a trailing `/` turned into `path*`. A rule fires for `AD` only when the file's status is `A`, `D`, or either side of a rename or copy.

- [ ] **Step 4: Run the whole file to verify it passes**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add scripts/docs_check.py tests/test_docs_check.py
git commit -m "Read doc ownership from the docs and report uncovered code"
```

### Task 3: Dead paths

**Files:**
- Modify: `scripts/docs_check.py`
- Test: `tests/test_docs_check.py`

**Interfaces:**
- Consumes: `check` (Tasks 1-2).
- Produces: `path_tokens(text: str) -> list[str]` (backticked tokens and link targets that look like paths, per the spec's "Dead paths" filter) and `dead_paths` entries with `related` set.

- [ ] **Step 1: Write the failing tests**
  - `test_path_tokens_filter`: `path_tokens` keeps `scripts/a.py`, `docs/agents/`, `./x/y.md` (as `x/y.md`) and a link target `[t](docs/b.md)`; it drops `a.py`, `scripts/*.py`, `<dir>/x.py`, `{a,b}/c.py`, `a/.../b.py`, `my dir/a.py`, `$HOME/a.py`, `https://x.io/a.py`, `a/b.md#h`, `f(a/b.py)`, `@docs/AI_CONTEXT.md`, `~/a/b.py`, `/etc/a.conf`.
  - `test_dead_path_is_reported_and_related_when_the_doc_changed`: an edited doc citing `` `scripts/gone.py` `` gives `{"doc": ..., "path": "scripts/gone.py", "related": True}`.
  - `test_dead_path_related_when_this_change_deleted_it`: an untouched doc cites `scripts/old.py`; `git rm scripts/old.py` makes it `related: True`; a rename does too.
  - `test_old_dead_path_in_untouched_doc_is_unrelated`: an untouched committed doc citing a never-existing `scripts/nope.py` gives `related: False`.
  - `test_existing_paths_are_fine`: paths found from the root, from a `roots` entry, from the citing doc's own directory (nested `pkg/AI_CONTEXT.md` citing `sub/x.py` for `pkg/sub/x.py`), or as a suffix of a tracked file (`route_engine/x.py` for `scripts/route_engine/x.py`) are not reported.
  - `test_gitignored_and_allowed_paths_are_fine`: `.gitignore` lists `build/`; a doc citing `build/out.js` and an `allow_missing` glob `gen/*` citing `gen/a.py` report nothing.
  - `test_deleted_doc_is_not_read`: `git rm docs/agents/old.md` does not raise and the doc is in `docs_modified`.

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py -k "path"`
Expected: FAIL (`AttributeError: path_tokens` / empty `dead_paths`)

- [ ] **Step 3: Implement `path_tokens` and the dead-path pass**

Only doc-set files are scanned. Existence order as in the spec; the tracked-suffix index (`set` of every `/`-joined trailing suffix of every tracked file) is built only when a token fails the direct checks; the remaining candidates go to one `git check-ignore --stdin -z` call, and its output paths are fine. `related` is true when the citing doc is in the changed set or the token equals, or is a path suffix of, a path this change deleted or renamed away.

- [ ] **Step 4: Run the whole file to verify it passes**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add scripts/docs_check.py tests/test_docs_check.py
git commit -m "Report dead paths in instruction docs"
```

### Task 4: `report` CLI

**Files:**
- Modify: `scripts/docs_check.py`
- Test: `tests/test_docs_check.py`

**Interfaces:**
- Consumes: `check`.
- Produces: `main(argv: list | None = None) -> int`; `docs_check.py report [--since <ref>]` prints `json.dumps(result)` on one line.

- [ ] **Step 1: Write the failing tests** (call `main` with `contextlib.redirect_stdout`, as `tests/test_plan.py` does)
  - `test_report_exit_codes`: clean tree → 0; a related or unrelated dead path → 1.
  - `test_since_counts_committed_changes`: commit an edit to `scripts/a.py` after the initial commit; `report --since HEAD~1` lists it in `changed_code`; `report` alone does not.
  - `test_since_rejects_a_non_commit`: `report --since nonsense` → 2; `report --since 'HEAD; touch x'` → 2 and `x` is not created.
  - `test_invalid_config_exits_2`: `.claude/orchestrator.config.json` with `{"docs_sync": {"stop_hook": "loud"}}` → 2 with the message on stderr.
  - `test_no_git_skips`: with `PATH` set to an empty directory (monkeypatch), `report` → 0 and the JSON has `skipped`.

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py -k "report or since or invalid_config or no_git"`
Expected: FAIL (`AttributeError: main`)

- [ ] **Step 3: Implement `main`** with `argparse` (one `report` subcommand, `--since`), `--since` verified with `git rev-parse --verify --quiet <ref>^{commit}` passed as one argv element (no shell), `ConfigError` → stderr and 2. Add the `if __name__ == "__main__": sys.exit(main())` guard.

- [ ] **Step 4: Run the whole file to verify it passes**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add scripts/docs_check.py tests/test_docs_check.py
git commit -m "Add the docs_check report command"
```

### Task 5: Stop hook

**Files:**
- Create: `hooks/scripts/docs_sync_stop.py`
- Modify: `hooks/hooks.json`
- Test: `tests/test_docs_sync_stop.py`

**Interfaces:**
- Consumes: `docs_check.check`, `docs_check.settings`, `engine_state.load_config`, `engine_state.ConfigError`.
- Produces: `decide(result: dict, state: dict, mode: str) -> tuple[dict | None, dict]` (pure: the hook output or `None`, and the new state) and `main() -> int`. State shape: `{"seen_docs": [...], "dead": {"<doc>|<path>": count}, "dead_noticed": bool}`.

- [ ] **Step 1: Write the failing tests** (`decide` directly for the rules; `run_hook` from `tests/test_hooks.py`, imported, for the process-level cases)
  - `test_related_dead_path_blocks_three_times_then_stays_silent`: four `decide` calls with the same related dead path → block, block, block (third message contains "stop blocking"), then `None`.
  - `test_fixed_dead_path_is_dropped_from_state`: after one block, a result without it leaves `dead` empty.
  - `test_unrelated_dead_paths_notice_once`: first call → `{"systemMessage": ...}` naming the count; second call → `None`.
  - `test_docs_to_review_block_once_per_doc`: first call blocks with the message starting `Docs sync required:` and a line `  docs/AI_CONTEXT.md  <-  names scripts/a.py`; the same result again → `None`; a new doc in a later result blocks.
  - `test_dead_paths_take_priority`: a result with a related dead path and a doc to review blocks only on the dead path and leaves `seen_docs` empty.
  - `test_long_lists_are_capped`: 25 docs to review → 20 lines and `  (+5 more)`.
  - `test_report_mode_never_blocks`: `mode="report"` with dead paths and docs → one `systemMessage`, no `decision`.
  - `test_hook_blocks_in_a_project` (`run_hook`, real git repo in `project`): a doc naming an edited file → `decision == "block"`; state file `.claude/orchestrator/docs-sync/s1.json` exists; the second run with the same `session_id` → no output.
  - `test_hook_off_and_automatic_false_are_silent`: `docs_sync.stop_hook: "off"` → no output; `automatic: false` → no output.
  - `test_unsafe_session_id_keeps_no_state`: `session_id: "../x"` → docs to review do not block and no file is written outside `docs-sync/`.
  - `test_hook_without_git_is_silent`: `PATH` without git → no output.
  - `test_project_without_docs_is_silent`: a git project with an edited `a.py` and no instruction docs → no output and no state file.
  - `test_config_error_degrades_to_notice`: invalid project JSON → `{"systemMessage": "[cost-aware-orchestrator] docs check skipped: ..."}`.
  - `test_old_state_files_are_pruned`: a state file with an mtime 8 days old is deleted when the hook writes state.
  - `test_hooks_json_registers_stop`: `hooks/hooks.json` has a `Stop` entry with the command and timeout 10 from Global Constraints.

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_sync_stop.py`
Expected: FAIL (`ModuleNotFoundError: docs_sync_stop`)

- [ ] **Step 3: Implement `decide` and `main` in `hooks/scripts/docs_sync_stop.py` and register the hook**

`main` follows the spec's hook steps 1-8: reads stdin, resolves the root (`CLAUDE_PROJECT_DIR`, else `cwd`), returns silently for `off`, `automatic: false`, `skipped`, or no doc-set files; catches every exception into the notice; loads and saves the state atomically (`os.replace`) only for a valid session id; prunes state files older than 7 days on save. Message wording is fixed by the spec's step 5.

- [ ] **Step 4: Run the hook tests and the existing hook tests**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_sync_stop.py tests/test_hooks.py`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add hooks/scripts/docs_sync_stop.py hooks/hooks.json tests/test_docs_sync_stop.py
git commit -m "Add the docs sync Stop hook, on by default"
```

### Task 6: Adopt it in this repository

**Files:**
- Modify: `docs/AI_CONTEXT.md` (a `## Doc ownership` table, the hook in the repository map and platform constraints, a sentence on `docs_check.py`)
- Modify: `README.md` (the hook, the `docs_sync` config keys, `report --since` after pulls)
- Modify: `.claude-plugin/plugin.json` (`0.19.1` → `0.20.0`)
- Test: `tests/test_docs_check.py`

**Interfaces:**
- Consumes: `main` (Task 4).

- [ ] **Step 1: Write the failing test** `test_this_repository_has_no_dead_paths`: `check(ROOT, config=...)` on the repository itself (with the template's `docs_sync`) has no `dead_paths` entries; it runs in under 1 second.

- [ ] **Step 2: Run it.** Expected: it fails if the docs cite missing paths, or passes already; either way record the result before editing.

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_check.py -k this_repository`

- [ ] **Step 3: Write the docs.** Add the ownership table with rows derived from what each doc actually describes (at least: new or removed `scripts/*.py` → `docs/AI_CONTEXT.md`; `hooks/*` → `docs/AI_CONTEXT.md` and `README.md`; `agents/*.md` added or removed → `README.md`; `templates/orchestrator.config.json` → `README.md`). Describe the check and the hook where the docs list scripts and hooks. Fix any dead path the report finds. Bump the version.

- [ ] **Step 4: Verify the full suite and the report**

Run: `~/anaconda3/bin/python3 -m pytest -q && ruff check . && shellcheck scripts/*.sh && python3 scripts/docs_check.py report; echo "exit=$?"`
Expected: suite and linters pass; the report's `dead_paths` is empty, `exit=0`

- [ ] **Step 5: Commit**

```bash
git add docs/AI_CONTEXT.md README.md .claude-plugin/plugin.json tests/test_docs_check.py docs/superpowers/specs/2026-12-01-docs-sync-check-design.md docs/superpowers/plans/2026-12-01-docs-sync-check.md
git commit -m "Document the docs sync check and adopt it here" -m "Refs #16"
```
