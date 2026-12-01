# Docs Pass Uses the Docs Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every docs pass (`/smart-task`, the session, a new `/cost-aware-orchestrator:docs-sync`) starts from the `docs_check.py` report, `doc-updater` returns what it verified and what needs a human, and the doc rules ship to every engine.

**Architecture:** The report is written to a JSON file in the run directory and the docs brief names that path; `doc-updater`'s rules (and their verbatim copy `DOC_RULES`) say how to work from it. Commands and skills are markdown the session follows; text tests pin their key instructions.

**Tech Stack:** Markdown agent/command/skill files, `workflows/smart-task.js`, pytest with the Node workflow harness.

**Spec:** `docs/superpowers/specs/2026-12-01-docs-sync-pass-design.md`

## Global Constraints

- `DOC_RULES` in `workflows/smart-task.js` stays the body of `agents/doc-updater.md` up to `## Reporting`, verbatim (existing test `test_doc_updater_runs_on_openrouter_with_agent_rules`).
- `doc-updater` never edits README or other user-facing docs; it lists them in `user_docs`.
- Return JSON: `{"changed": true|false, "files": [...], "verified": [...], "user_docs": [...], "reason": "one line"}`; `required` stays `["changed", "files"]`.
- Report file names: `/smart-task` and the session use `.claude/orchestrator/runs/<task-id>/docs-report.json`; the command uses `.claude/orchestrator/docs-sync/report.json`.
- The result's `docs` object gains `verified` and `user_docs` only when non-empty.
- Version 0.21.0. Offline tests only; never Fable.

## Review Focus

1. The report command fails (invalid `docs_sync` config, exit 2): the docs pass still runs, without the report sentence (Task 2 test `test_docs_pass_without_a_report_still_runs`).
2. A `docs/agents/` edit by a Codex/OpenRouter docs pass must not count as out of scope (Task 1 test `test_docs_agents_edit_is_in_scope`).
3. The session and the command must pass the report path, never the report text, so nothing large goes through a relay (Task 3 text tests).
4. The coding-standards and AI_CONTEXT doc rules must not drift apart (Task 4 test `test_doc_rules_match`).
5. The hook message must keep blocking-once wording while naming the command (Task 3 test).

---

### Task 1: `doc-updater` works from the report

**Files:**
- Modify: `agents/doc-updater.md`, `workflows/smart-task.js` (`DOC_RULES`, `DOCS_SCHEMA`, `DOC_SCOPE`)
- Test: `tests/test_workflow.py`

**Interfaces:**
- Produces: the return contract in Global Constraints; `DOC_SCOPE` also matches `docs/agents/**/*.md`.

- [ ] **Step 1: Write the failing tests**
  - `test_doc_updater_works_from_the_report`: the rules text (as the existing test extracts it) contains `docs-sync report`, `docs_to_review`, `dead_paths`, `"verified"`, `"user_docs"` and `docs/agents/`.
  - `test_docs_agents_edit_is_in_scope`: copy of `test_out_of_scope_docs_edit_needs_human_review` where the fake engine's edit is `docs/agents/x.md`; the result has no `out_of_scope` and `requires_human_review` is false.

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_workflow.py -k "works_from_the_report or docs_agents_edit"`
Expected: FAIL (text missing; `docs/agents/x.md` out of scope)

- [ ] **Step 3: Rewrite the rules.** In `agents/doc-updater.md` add `docs/agents/**/*.md` to the scope, add a "Docs-sync report" paragraph (spec Design 1) and change the return line to the contract above; paste the same body into `DOC_RULES`; add `verified` and `user_docs` (string arrays) to `DOCS_SCHEMA.properties`; extend `DOC_SCOPE` with `|^docs\/agents\/.+\.md$`.

- [ ] **Step 4: Run the docs tests**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_workflow.py -k "doc"`
Expected: all pass, including the verbatim test

- [ ] **Step 5: Commit** `git commit -m "Have doc-updater work from the docs-sync report"`

### Task 2: `/smart-task` docs phase writes and passes the report

**Files:**
- Modify: `workflows/smart-task.js` (`docsPass`)
- Test: `tests/test_workflow.py`

**Interfaces:**
- Consumes: Task 1's contract; `docs_check.py report` (exit 0/1 = a report was written, 2 = none).

- [ ] **Step 1: Write the failing tests** (a helper commits `AGENTS.md` citing `` `app.py` `` and `app.py` in the `repo` fixture with git identity env, then changes `app.py`)
  - `test_docs_pass_starts_from_the_docs_check_report`: the `docs` agent prompt contains `docs-report.json`; that file under the run directory parses and lists `{"doc": "AGENTS.md", "path": "app.py", "why": "names"}`; with the docs agent answering `{"changed": False, "files": [], "verified": ["AGENTS.md"], "user_docs": ["README.md"], "reason": "x"}`, `result["docs"]` equals `{"engine": "claude", "changed": False, "files": [], "verified": ["AGENTS.md"], "user_docs": ["README.md"]}`.
  - `test_docs_pass_without_a_report_still_runs`: with `{"docs_sync": {"stop_hook": "loud"}}` in the project config, the docs agent still runs, its prompt has no `docs-report.json`, and a log line contains `docs report unavailable`.

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_workflow.py -k "docs_pass"`
Expected: FAIL (no report path in the prompt)

- [ ] **Step 3: Implement.** At the start of `docsPass`, one `bash()` call: `mkdir -p <RUN>; python3 <plugin>/scripts/docs_check.py report > <RUN>/docs-report.json; code=$?; [ $code -le 1 ] || rm -f <RUN>/docs-report.json; exit $code` (paths through `q()`); exit 0 or 1 appends `\nStart from the docs-sync report at <path>.` to the brief, otherwise log `docs report unavailable (exit N)`. Copy `verified` and `user_docs` into `docs` when non-empty, for both the Claude and the external-engine branch.

- [ ] **Step 4: Run the workflow tests**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_workflow.py`
Expected: all pass

- [ ] **Step 5: Commit** `git commit -m "Pass the docs-sync report to the smart-task docs phase"`

### Task 3: Session step, `/docs-sync` command and hook message

**Files:**
- Create: `commands/docs-sync.md`
- Modify: `skills/cost-aware-orchestration/SKILL.md` (step 16), `hooks/scripts/docs_sync_stop.py` (`DOCS_MESSAGE`)
- Test: `tests/test_docs_sync_command.py` (new), `tests/test_docs_sync_stop.py`

- [ ] **Step 1: Write the failing tests**
  - `test_command_runs_the_report_then_the_docs_step`: `commands/docs-sync.md` has frontmatter with `description` and `allowed-tools`, contains `scripts/docs_check.py" report`, `--since`, `.claude/orchestrator/docs-sync/report.json`, `--role docs`, `verified unchanged` and `needs a human`.
  - `test_session_docs_step_passes_the_report_path`: SKILL.md step 16 contains `docs_check.py" report >` and `docs-report.json`.
  - `test_block_message_names_the_command` (in `test_docs_sync_stop.py`): `DOCS_MESSAGE` contains `/cost-aware-orchestrator:docs-sync` and still ends with `This list blocks once.`

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_sync_command.py tests/test_docs_sync_stop.py -k "command or session or names_the"`
Expected: FAIL (file missing, text missing)

- [ ] **Step 3: Write the command, the step and the message** per spec Design 3, 4 and 7. Commands reference plugin files only through `${CLAUDE_PLUGIN_ROOT}`.

- [ ] **Step 4: Run them to verify they pass** (same command). Expected: all pass

- [ ] **Step 5: Commit** `git commit -m "Add /docs-sync and start the session docs step from the report"`

### Task 4: Setup, doc rules, README and version

**Files:**
- Modify: `commands/setup.md` (new step before "Git hygiene"), `skills/cost-aware-orchestration/references/coding-standards.md`, `docs/AI_CONTEXT.md`, `README.md`, `.claude-plugin/plugin.json`
- Test: `tests/test_docs_sync_command.py`

- [ ] **Step 1: Write the failing tests**
  - `test_setup_offers_the_docs_sync_config`: `commands/setup.md` mentions `docs_sync`, `stop_hook`, `report`, `off`, `allow_missing` and `docs_check.py" report`.
  - `test_doc_rules_match`: both `coding-standards.md` and `docs/AI_CONTEXT.md` have a `## Keeping docs current` section, and its bullet lines are identical in both.

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_sync_command.py`
Expected: FAIL

- [ ] **Step 3: Write the step, the rules (spec Design 5 and 6), the README lines for `/docs-sync` and the `docs` result fields, and bump the version to 0.21.0.**

- [ ] **Step 4: Verify everything**

Run: `~/anaconda3/bin/python3 -m pytest -q && ruff check . && shellcheck scripts/*.sh && python3 scripts/docs_check.py report; echo "exit=$?"`
Expected: all pass; `exit=0` (or only docs this branch already updated)

- [ ] **Step 5: Commit** `git commit -m "Ship the doc rules and offer docs sync in setup" -m "Refs #16"` (with the spec and plan files)
