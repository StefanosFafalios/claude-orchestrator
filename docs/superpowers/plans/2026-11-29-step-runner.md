# Step Runner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One call (`orchestrate.py step`) runs a whole orchestration step on Codex or OpenRouter and returns a compact JSON result; `/smart-task` and the session both use it; `verifier` becomes `reviewer` and the `codex-reviewer` relay is deleted.

**Architecture:** A new standard-library script imports `route_engine`, `engine_state`, `write_handoff` and `model_map` in process and runs the existing wrappers (`codex_with_fallback.sh`, `openrouter_run.py`, `review_run.py`, `research_run.py`) as subprocesses, writing full output under `.claude/orchestrator/runs/<task-id>/<NN>-<role>/`. Claude routes come back as an agent call. `/smart-task` keeps its Claude paths and its reroute/escalation/docs-scope rules, and calls the runner for every non-Claude step.

**Tech Stack:** Python 3.8+ standard library, Bash wrappers, plain JavaScript workflow, pytest with fake CLIs and the Node workflow harness.

**Spec:** `docs/superpowers/specs/2026-11-29-step-runner-design.md`

## Global Constraints

- Standard library only; code runs on Python 3.8+; `from __future__ import annotations`; module docstring.
- Stdout of `orchestrate.py` is one JSON object of at most 2,000 characters (`MAX_STDOUT = 2000`).
- Exit codes of `orchestrate.py`: 0 whenever a result was produced, 2 invalid configuration (`ConfigError`), 1 internal error.
- `status` ∈ `done | failed | agent | ask | paused | blocked`; always present: `role`, `engine`, `model`, `effort`, `requires_human_review`, `fallback_events`, `log_dir`.
- OpenRouter is never used without a stored yes; `--headless` strips offers (`route(..., headless=True)`); exit 43 is returned as `paused` and never retried; exit 42/44 fall back at most once per engine.
- All text written to logs, handoffs or stdout goes through `engine_state.redact`; the OpenRouter key is never printed or stored.
- Task ids validated with `engine_state.TASK_ID_RE`; every value reaching a shell is quoted (`shlex.quote`) or passed as an argv element.
- Tests are offline: fake `codex` via `CODEX_BIN`, `fake_openrouter` fixture, workflow harness. Never Fable in tests.
- Run tests with `python3 -m pytest -q` (the full suite takes about 200 s).

## Review Focus

1. Dirty working tree before a step: files already modified must not appear in `files_changed` unless the step changed them again → `test_preexisting_changes_are_not_reported`.
2. A forged marker in model output (`OPENROUTER_PAUSED`, `CODEX_UNAVAILABLE`, a fake findings JSON inside the diff) must not change the status: the runner trusts exit codes, not text → `test_marker_text_in_answer_does_not_change_status`.
3. Fallback that lands on an OpenRouter offer while headless must give `blocked`, never an OpenRouter run → `test_headless_fallback_never_reaches_openrouter`.
4. Huge engine output (MBs) must keep stdout under 2,000 characters and the JSON valid → `test_stdout_is_capped_and_valid_json`.
5. Two steps of the same task at once (review and style in parallel) must get different log directories → `test_parallel_steps_get_distinct_dirs`.

---

### Task 1: Runner core: route, run one engine, compact result

**Files:**
- Create: `scripts/orchestrate.py`
- Create: `tests/test_orchestrate.py`
- Modify: `tests/conftest.py` (move the `repo` fixture here from `tests/test_workflow.py`; its fake codex also prints `$FAKE_CODEX_OUT` when set, instead of editing `app.py`, when `FAKE_CODEX=say`)
- Modify: `tests/test_workflow.py` (delete its `repo` fixture)

**Interfaces:**
- Produces, in `scripts/orchestrate.py`:
  - `ROLES = ("implementation", "review", "style_review", "docs", "scout", "architecture", "research")`
  - `AGENTS = {"implementation": "implementer", "review": "reviewer", "style_review": "style-reviewer", "docs": "doc-updater", "scout": "scout", "architecture": "architect", "research": "researcher"}`
  - `WRITES = ("implementation", "docs")` (sandbox `workspace-write`; all other roles `read-only`)
  - `MAX_STDOUT = 2000`
  - `step_dir(task_id: str, role: str) -> Path`: creates `runs/<task-id>/<NN>-<role>/` with `NN` the next free two-digit index, using `mkdir(exist_ok=False)` in a retry loop so parallel calls never share a directory.
  - `snapshot(root: Path) -> dict[str, str]`: path → sha256 of every file in `git diff --name-only HEAD` (fallback `git diff --name-only` without a HEAD) plus `git ls-files --others --exclude-standard`, excluding `.claude/`; a deleted file maps to `""`.
  - `changed_files(before: dict, after: dict) -> list[str]`: sorted paths whose hash differs or that are new.
  - `run_wrapper(engine: str, routed: dict, prompt_file: Path, sandbox: str, log_dir: Path, env: dict) -> tuple[int, str]`: runs the wrapper with `CODEX_*` / `OPENROUTER_*` variables and `*_LAST_MESSAGE=<log_dir>/answer.md`, stdout/stderr to `log_dir/out` and `log_dir/err`; returns `(exit_code, answer)` where `answer` is `answer.md` when it exists, else the last 3,000 characters of `out`.
  - `compact(result: dict) -> str`: `json.dumps` of the result, trimming `answer`, `error`, `tests.tail` and finding `detail`s (longest first) until it fits `MAX_STDOUT`.
  - `step(args: argparse.Namespace) -> dict` and `main(argv: list[str] | None = None) -> int` with subcommands `step` and `tests` (Task 3).
  - `step` flags in this task: `--role` (choices `ROLES`), `--task-route` (`model_map.ROUTES`), `--task-id`, `--task-type`, `--parent-task-id`, `--permission-mode`, `--headless`, `--brief @file` or `--handoff <file>` (mutually exclusive), `--relevant-file` (repeatable), `--exclude-engine` (repeatable), `--no-tests`; all passed to `route_engine.route` where it takes them. Later tasks add `--limited-engine/--completed/--remaining` (Task 2) and `--implementation-model/--style-skipped/--query` (Task 4).

- [ ] **Step 1: Write the failing tests** in `tests/test_orchestrate.py`, calling `orchestrate.main([...])` with `capsys`:

```python
def test_claude_route_returns_agent_call(repo, write_config):
    out = step(repo, "--role", "implementation", "--task-route", "standard", "--task-id", "t1", "--brief", "@brief.txt")
    assert out["status"] == "agent" and out["agent"] == "cost-aware-orchestrator:implementer"
    assert out["model"] and out["effort"] and "brief" in out["prompt"]

def test_codex_implementation_runs_and_reports_changed_files(repo, write_config):  # Codex-only row
    out = step(repo, "--role", "implementation", ..., "--no-tests")
    assert (out["status"], out["engine"], out["files_changed"]) == ("done", "codex", ["app.py"])
    assert Path(out["log_dir"], "out").exists()

def test_preexisting_changes_are_not_reported(repo, write_config): ...   # app2.py dirty before; not in files_changed
def test_offer_only_gives_ask(repo, write_config, monkeypatch): ...        # OpenRouter-only row, no yes
def test_no_engine_gives_blocked(repo, write_config): ...
def test_stdout_is_capped_and_valid_json(repo, write_config, monkeypatch): # FAKE_CODEX=say, 1 MB output
    assert len(raw) <= 2000 and json.loads(raw)["status"] == "done"
def test_parallel_steps_get_distinct_dirs(repo): ...                       # two threads call step_dir("t1", "review")
def test_bad_task_id_exits_2(repo): ...
```

- [ ] **Step 2: Run them; expect FAIL** (`ModuleNotFoundError: orchestrate`).
  Run: `python3 -m pytest -q tests/test_orchestrate.py`
- [ ] **Step 3: Implement the core in `scripts/orchestrate.py`.** `--brief @file` reads the file (the `write_handoff.read_arg` convention). For an `agent` result write the brief to `<log_dir>/brief.md` and set `prompt` to `Read <log_dir>/brief.md and do it.` (or the handoff path's equivalent sentence used by `smart-task.js` `runClaude`). For Codex/OpenRouter build the handoff with `write_handoff`'s `build_fields`/`render` into `<log_dir>/handoff.md`. `engine: none` with `openrouter_offer` → `ask` (copy the offer and the subscription route if `engine` was not `none`); without → `blocked` with `reason`.
- [ ] **Step 4: Run them; expect PASS.** Run the full suite too (the moved `repo` fixture).
- [ ] **Step 5: Commit** `Add orchestrate.py step: one call per routed step`.

### Task 2: Fallback, pause, Claude limit, recording

**Files:** Modify `scripts/orchestrate.py`; Test `tests/test_orchestrate.py`

**Interfaces:**
- Consumes: Task 1's `step`, `run_wrapper`, `step_dir`.
- Produces: result field `fallback_events: list[{"from": str, "to": str | None, "reason": str}]`; `paused` result fields `run_id`, `resume`, `stop` (the two `openrouter_run.py` commands).

- [ ] **Step 1: Failing tests:**

```python
def test_codex_limit_marks_it_and_hands_to_claude(repo, write_config, monkeypatch):  # FAKE_CODEX=limit
    out = step(repo, ...)
    assert out["status"] == "agent" and out["fallback_events"][0]["from"] == "codex"
    assert load_state()["codex"]["status"] == "limited" and "handoff" in out["prompt"]

def test_codex_unsupported_marks_unavailable(repo, write_config, monkeypatch): ...   # FAKE_CODEX=unsupported → 44
def test_headless_fallback_never_reaches_openrouter(repo, write_config, monkeypatch): # OpenRouter would be offered
    assert step(repo, ..., "--headless")["status"] == "blocked"
def test_openrouter_pause_is_returned_not_retried(repo, write_config, monkeypatch, fake_openrouter): ...  # exit 43
def test_marker_text_in_answer_does_not_change_status(repo, write_config, monkeypatch): # FAKE_CODEX=say with "OPENROUTER_PAUSED x"
    assert step(repo, ...)["status"] == "done"
def test_limited_claude_is_marked_and_rerouted(repo, write_config): # --limited-engine claude --completed @c --remaining @r
    assert load_state()["claude"]["status"] == "limited"
def test_success_records_result(repo, write_config): ...    # engine_state record-result for codex, success
def test_ordinary_error_is_failed_without_fallback(repo, write_config, monkeypatch): ...  # fake exits 1
```

- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** Exit 42/44: call `engine_state` `mark-limit` / `mark-unavailable` in process (the `main([...])` entry, message `"<engine> usage limit during <task-id>"` or the `CODEX_UNAVAILABLE` cause from `out`), write a handoff (`completed`: "`<Engine>` stopped at its usage limit; any partial changes are in the current diff.", `remaining`: the brief), route again with every tried engine in `exclude`, loop at most once per engine. Exit 43: read the run id from the last `OPENROUTER_PAUSED <id>` line of `out` (the wrapper's own stdout, not the answer). `--limited-engine` requires `--completed` and `--remaining` (exit 2 otherwise). Record `record-result` for every engine that ran and was not limited, `success` when `status == done`.
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `Runner: fall back on limits, return pauses, record results`.

### Task 3: Tests and one fix pass

**Files:** Modify `scripts/orchestrate.py`; Test `tests/test_orchestrate.py`

**Interfaces:**
- Produces: `run_tests(config: dict, log_dir: Path) -> dict`: `{"skipped": True}` with no `commands.test`; else `{"command", "exit_code", "passed", "tail"}` (`tail`: last 1,500 characters, redacted). Subcommand `orchestrate.py tests --task-id <id>` prints `compact({"status": "done", "tests": ...})`.

- [ ] **Step 1: Failing tests:**

```python
def test_no_test_command_reports_skipped(repo, write_config): ...
def test_failing_tests_get_one_fix_pass_then_flag_human(repo, write_config, monkeypatch):
    # commands.test = "test -f fixed"; fake codex never creates it
    out = step(repo, ...)
    assert out["status"] == "done" and out["tests"]["passed"] is False and out["requires_human_review"] is True
    assert sum(1 for d in Path(out["log_dir"]).parent.iterdir()) == 1  # the fix pass logs inside the same step dir
def test_fix_pass_that_passes(repo, write_config, monkeypatch): ...   # second codex run creates "fixed"
def test_tests_subcommand(repo, write_config): ...
```

- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** Only for `implementation` with `status == done` and no `--no-tests`. The fix pass reuses the same engine and model, writes `fix-handoff.md` (`completed`: "The implementation is in the current diff; the project tests fail.", `remaining`: "Make the failing tests pass with the smallest change. Do not rewrite or broaden the implementation.", test output: the tail), logs to `<log_dir>/fix/`, and adds its files to `files_changed`. A limit during the fix pass marks the engine and stops with the failing test state.
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `Runner: run the tests and one fix pass on the same engine`.

### Task 4: Reviews, style review and research

**Files:** Modify `scripts/orchestrate.py`; Test `tests/test_orchestrate.py`

**Interfaces:**
- Produces:
  - `review_request(objective: str, role: str, files: list[str], tests_text: str, style_skipped: bool, config: dict, root: Path) -> str`: objective, files changed, test output, `git diff -U10 HEAD -- . ':(exclude)<p>'` for each `paths.exclude` entry, `git diff --no-index /dev/null <f>` for each untracked file outside `.claude/`, then the instructions moved from `agents/codex-reviewer.md` (severity blocker/high/medium/low; categories correctness, efficiency, security; standards, best-practice, reduction for `style_review` or when `style_skipped`; concrete suggestion per finding; skip taste; do not implement), ending with: reply with only `{"findings": [{"severity", "category", "title", "detail", "suggestion", "file", "line"}]}`.
  - `parse_findings(text: str) -> list | None`: `json.JSONDecoder().raw_decode` from the first `{"findings"`; `None` when absent or invalid. A `TRUNCATED at max_tokens` line in the text adds a `high` finding titled `review truncated`.
  - Result field `findings` (sorted blocker, high, medium, low, unknown last).
  - Flags: `--implementation-model` (repeatable), `--style-skipped`, `--query @file` (research only; required for research on OpenRouter).

- [ ] **Step 1: Failing tests:**

```python
def test_codex_review_returns_findings(repo, write_config, monkeypatch): ...  # FAKE_CODEX=say + findings JSON
def test_openrouter_review_is_one_call(repo, write_config, monkeypatch, fake_openrouter): ...  # review yes stored
def test_malformed_review_is_failed_and_needs_human(repo, write_config, monkeypatch): ...
def test_review_request_excludes_paths_and_includes_untracked(repo, write_config): ...
def test_style_review_asks_only_style_categories(repo, write_config): ...
def test_review_never_uses_task_yes_for_openrouter(repo, write_config, monkeypatch): ...  # → ask
def test_research_on_openrouter_sends_only_the_query(repo, write_config, monkeypatch, fake_openrouter): ...
def test_research_on_codex_sets_search(repo, write_config, monkeypatch): ...   # CODEX_SEARCH=1 reached the fake
```

- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** Reviews write `<log_dir>/request.md` and run Codex with `codex_with_fallback.sh` (read-only) or OpenRouter with `review_run.py` (env `OPENROUTER_MODEL`, `OPENROUTER_EFFORT`); `review_run.py` exit 1 with "split the diff" → `failed` with that error. Research on OpenRouter runs `research_run.py --query-file <file> --model <m> [--effort <e>]`; on Codex the prompt is the `smart-task.js` `researchPass` prompt with `CODEX_SEARCH=1`. Scout/architecture/docs answers come back as trimmed `answer`.
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `Runner: reviews, style reviews and research in one call`.

### Task 5: Rename `verifier` to `reviewer`, delete `codex-reviewer`, session guidance

**Files:**
- Rename: `agents/verifier.md` → `agents/reviewer.md` (`name: reviewer`)
- Delete: `agents/codex-reviewer.md`
- Modify: `hooks/scripts/validate_agent_dispatch.py` (`AGENTS` set; drop the `codex-reviewer` branch), `hooks/scripts/inject_orchestration_context.py`, `tests/test_hooks.py`

**Interfaces:**
- Produces: per-prompt rows `review=reviewer/<model>/<effort>` on Claude and `review=reviewer[Codex]/…`, `review=reviewer[OpenRouter]/…` otherwise; the `Codex: write_handoff…` and `OpenRouter: write_handoff…` lines are replaced by one line shown when Codex or OpenRouter is used:
  `Codex/OpenRouter steps: orchestrate.py step --role <role> --task-route <tier> --task-id <id> [--brief @f] (Bash run_in_background); act on status: done | failed (report) | agent (launch it) | ask (AskUserQuestion) | paused (ask continue/stop) | blocked (ask user).`

- [ ] **Step 1: Failing tests** in `tests/test_hooks.py`: `test_review_rows_use_reviewer_name` (no `verifier`, no `codex-reviewer` in any row), `test_external_steps_point_at_orchestrate` (the line above; no `write_handoff.py` / `openrouter_run.py <handoff>`), guard test: an Agent call with `subagent_type` `cost-aware-orchestrator:reviewer` is allowed. Update existing assertions that quote the old lines (`test_openrouter_review_row_and_run_line` and the `codex-reviewer[OpenRouter]` checks).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** the rename, the deletion and the hook line.
- [ ] **Step 4: Run** `python3 -m pytest -q tests/test_hooks.py`; expect PASS.
- [ ] **Step 5: Commit** `Rename verifier to reviewer; point the session at orchestrate.py`.

### Task 6: `/smart-task` calls the runner

**Files:** Modify `workflows/smart-task.js`, `tests/test_workflow.py`

**Interfaces:**
- Consumes: `orchestrate.py step --headless` (Tasks 1–4).
- Produces: in `smart-task.js`, `async function runStep(role, opts) -> object` (one `bash()` call labelled `step:<role>` running `orchestrate.py step --headless --role <role> --task-route ${ROUTE} --task-id ${TASK_ID}` plus `ROUTE_FLAGS` and the options, 10-minute timeout, returns the parsed JSON). The workflow's result object keeps its current shape and fields.

- [ ] **Step 1: Adapt the workflow tests first.** Every behavior covered today stays covered: Codex/OpenRouter implementation, limit fallback to Claude, 44 handling, paused stop, fix pass and escalation, review and style on Codex/OpenRouter (now real runs against the fake CLIs / `fake_openrouter` instead of scripted `review:<engine>` agent results), research, docs scope, headless never using OpenRouter without a stored yes. Labels for external steps become `step:<role>`; the `codex-reviewer` agent label disappears; the Claude review label stays `review:claude` with `agentType` `cost-aware-orchestrator:reviewer`.
- [ ] **Step 2: Run** `python3 -m pytest -q tests/test_workflow.py`; expect FAIL on the new labels and real reviews.
- [ ] **Step 3: Replace** `runWrapper`, `runExternal`, `markLimit`, the external branch of `writeHandoff`, the non-Claude branches of `reviewOn`, `styleOn`, `docsPass`, `researchPass` and `scoutPass`, and the implementation fallback loop's external path with `runStep`. A Claude implementer reporting `usage_limited` calls `runStep('implementation', {limited: 'claude', completed, remaining})`. `agent` results launch `agent()` with the returned agent, model, effort and prompt; `paused` and `blocked` return the existing `stop(...)` result. Keep `reroute`, `escalation` (via `--exclude-engine`), `DOC_SCOPE` and `routeAll`.
- [ ] **Step 4: Run** the workflow tests, then the full suite; expect PASS.
- [ ] **Step 5: Commit** `smart-task: run every non-Claude step through orchestrate.py`.

### Task 7: Docs and version

**Files:** `skills/cost-aware-orchestration/SKILL.md` (steps 4, 6, 9, 11–13: one `orchestrate.py step` call per non-Claude step, act on `status`), `skills/cost-aware-orchestration/references/routing-policy.md`, `commands/smart-task.md`, `README.md` (agent list; a line that permission rules naming `cost-aware-orchestrator:verifier` must use `reviewer`), `docs/AI_CONTEXT.md` (repo map, `orchestrate.py` paragraph), `.claude-plugin/plugin.json` (`0.18.0`).

- [ ] **Step 1:** `grep -rn "verifier\|codex-reviewer\|write_handoff.py, then" README.md docs/AI_CONTEXT.md skills commands agents hooks workflows` returns nothing outside history docs.
- [ ] **Step 2:** Edit the docs; bump the version.
- [ ] **Step 3:** Run `python3 -m pytest -q`, `ruff check .`, `shellcheck scripts/*.sh`; expect all green.
- [ ] **Step 4: Commit** `Document the step runner; version 0.18.0`.
