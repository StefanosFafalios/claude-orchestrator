# Shared AI Context

This is the canonical source of project knowledge and conventions for all agents
(Claude Code, Codex and others). Read it before making changes. Keep shared guidance
here; keep `CLAUDE.md` and `AGENTS.md` focused on their respective tools. Update this
document when repository behavior or workflows change. Source code determines
implemented behavior; flag stale documentation rather than treating it as a requirement.

## Purpose

`cost-aware-orchestrator` is a reusable Claude Code plugin. It routes work to the
cheapest sufficient model/effort across three engines (Claude, Codex and the optional
OpenRouter), falls back between them on usage limits through resumable handoffs, and
picks reviewers by capability: the cheapest model in the tier's review row that is at
least as capable as the implementer (within 3 points when the row has none stronger) and
never the exact same model. Top models (Fable, GPT-6.2-astra) appear only in supercritical rows;
Fable runs only on OpenRouter (the Claude subscription silently swaps it for another model, so
the dispatch guard denies Agent calls naming a model with no `claude` engine name). It must work in any project: no repository-specific paths, commands,
model names or credentials are hard-coded. Per-project settings live in the consuming
project's `.claude/orchestrator.config.json`.

## Repository map

| Path | Role |
|---|---|
| `.claude-plugin/` | `plugin.json` manifest and `marketplace.json` only |
| `skills/cost-aware-orchestration/` | auto-activating policy skill and its references |
| `skills/request-feature/` | skill that files generic GitHub feature requests for missing plugin behavior |
| `commands/` | `/cost-aware-orchestrator:*` slash commands |
| `agents/` | tiered subagents (scout, implementer, architect, reviewer, style-reviewer, researcher, doc-updater) |
| `workflows/smart-task.js` | Workflow-tool script behind `/smart-task` |
| `hooks/` | `UserPromptSubmit` policy injection, `PreToolUse` dispatch guardrail, `Stop` docs sync check |
| `scripts/` | deterministic Python routing/state/handoff logic and Bash CLI wrappers |
| `.claude/skills/review-models/` | maintainer-only skill for reviewing routed models (not shipped) |
| `templates/` | default config and handoff template |
| `tests/` | offline pytest suite, including a Node harness for the workflow |

`scripts/engine_state.py` owns config loading, state I/O and secret redaction; the
other scripts and hooks import from it rather than re-implementing them.
`scripts/model_map.py` resolves the model-centric capability map (`models`, `routing`),
including optional task-type sub-rows. Claude and Codex (prepaid subscriptions) are chosen first and
share the adaptive split; OpenRouter is never picked without the owner's yes (a per-task
`engine_state.py approve-openrouter`, valid 12 hours, or the decider's standing approval; the reviewers (main and
style) need their own yes, `--role review`). The router offers it
(`openrouter_offer`) when no subscription engine serves a row model or all that do are at or below
`thresholds.openrouter_ask_pct` (5%) remaining; headless routes never offer.
`scripts/orchestrate.py` is the step runner: `step` routes one role and runs it on Codex or OpenRouter
through the wrappers (fallback on 42/44 with a handoff, 43 returned as `paused`, reviews built and parsed
in-process, implementation followed by the tests and one fix pass), or returns the Claude agent call; full
output stays in `.claude/orchestrator/runs/<task-id>/<NN>-<role>/` and stdout is one JSON object of at most
2,000 characters. `workflows/smart-task.js` calls it for every non-Claude step. `files_changed` comes from
content hashes taken before and after the step, so a dirty tree before the step never counts.
`orchestrate.py plan` stores an architect task list (`--plan`: validated, tiers capped at the overall
tier and raised to the keyword floor, one brief per task under `runs/<task-id>/tasks/`) and walks it
(`--next --done <tid> --model <m>`; `--model` without `--done` records a stopped task's writers); the caller
runs each task with `step --task-id <task-id>.<tid> --parent-task-id <task-id>` (plus that task's own parent:
`--parent-task-id` repeats) and reviews once at the overall tier, or at `top_tier` when the floor raised a task
above it. `smart-task.js` does this for its own plans and resumes an unfinished one on a rerun with the same task id
(at the review when every task is done; `plan --next --reviewed` marks a passed review, after which a rerun plans afresh).
`scripts/docs_check.py report [--since <ref>]` reports which instruction docs the working tree made stale: docs
that name or own a changed code file (`## Doc ownership` tables, `Written from` lines), dead paths, and changed
code no doc covers. The `Stop` hook `hooks/scripts/docs_sync_stop.py` runs it after every turn (`docs_sync.stop_hook`:
`block` by default, `report`, `off`): a dead path this change caused blocks up to three times, each doc to review
once per session; its state lives in `.claude/orchestrator/docs-sync/`. It sees only the working tree, so after
a merge, pull or rebase run `docs_check.py report --since ORIG_HEAD`. The docs passes (`/smart-task`'s docs phase,
the session's docs step and `/cost-aware-orchestrator:docs-sync`) write that report to a file and point `doc-updater`
at it; `doc-updater` returns `verified` docs and the `user_docs` (README-type) it never edits.
`scripts/doc_rules.py` matches path-scoped rules (`docs/agents/rules/*.md`, Claude Code's `paths:` frontmatter
and globs) and nested `AI_CONTEXT.md` files (directories with an `AGENTS.md` or `CLAUDE.md`) to a file list;
`write_handoff.py` and `orchestrate.py` put them in Codex and OpenRouter handoffs, review requests and plain
prompts (`## Project rules`, at most 12,000 characters), never in docs or research prompts. `scripts/agent_files.py`
shares a consuming project's knowledge with Codex: `.claude/rules/*` and `.claude/skills/*` become relative links to
`docs/agents/rules/*.md` and `.agents/skills/*/`, commands become skills, and `.codex/agents/*.toml` is generated from
`.claude/agents/*.md`; `docs_check.py` reports a drifted generated file in `stale_mirrors` and the `Stop` hook
blocks on it once.
`scripts/openrouter_budget.py` derives spend caps and owns the OpenRouter key/model caches;
`scripts/openrouter_run.py` runs OpenRouter models through Codex and supervises spend (window
caps plus a `per_run_usd` allowance; context compacted at 64k tokens); `anthropic/*` models run
through `claude -p --bare` against OpenRouter's Anthropic API instead, for prompt caching. `scripts/review_run.py`
runs OpenRouter reviews in one chat call through `research_run.chat`. Every agent prompt ends with
the shared `## Reporting` block (terse STATUS/RESULT/EVIDENCE/NEXT); keep it identical across agents.
`scripts/decide_route.py` is the cheap tier decider: one direct OpenRouter call on the
`routing.decider` row, clamped to the keyword floor; exit 3 (never 42) hands classification
back to the session model and marks nothing. It also reports `confidence`, `alternative` and
`ask` (confidence below `decider.min_confidence`, default 0.9): the session then asks the user.
`scripts/research_run.py` is the OpenRouter research runner (one chat call, redacted and capped
generic query, report with sources; exit 42 on a usage limit). `workflows/smart-task.js`
`researchPass` runs it, the `researcher` agent or Codex with `CODEX_SEARCH=1` when the decider
flags `needs_research`; OpenRouter never receives the task text. The `Cost:` line a research report
prints is not written to the cached spend snapshot, so the cap check can lag until the next `/key`
refresh. The `sonar` models' `score` values are placeholders, not coding scores: keep them out of
review and implementation rows.
`scripts/usage_sources.py` reads observed quota from local files only (Claude status line
input, Codex session logs); `engine_state.sync_usage` applies it. Tests must isolate both
sources (the autouse `usage_files` fixture) and never read the real `~/.claude` or `~/.codex`.
OpenRouter caches are isolated with `ORCHESTRATOR_OPENROUTER_USAGE_FILE` and
`ORCHESTRATOR_OPENROUTER_MODELS_FILE`; tests never touch the network.

## Platform constraints

- Reference plugin files only through `${CLAUDE_PLUGIN_ROOT}`; never absolute paths.
- Workflow scripts are plain JavaScript with no filesystem, process, `import()`,
  `Date.now()` or `Math.random()`. `smart-task.js` runs commands through a minimal
  Haiku `bash()` agent and receives `timestamp` and `plugin_root` via `args`.
- The prompt hook supplies per-tier routes and a keyword safety floor; the main model
  classifies using the rubric and full conversation. The floor checks only literal prompt
  text. The dispatch guard no longer checks architect tier; the rows guide architect use.
- Hooks must finish well under their 5 s timeout, never call `claude`, `codex` or the
  network, and degrade to a notice instead of failing the prompt.
- The `Stop` hook prints `decision`/`reason` at the top level, or a `systemMessage` notice; it never fails the stop.
- `additionalContext` must be nested in `hookSpecificOutput`. The dispatch guard emits
  only `deny`; compliant dispatches produce no output so user permission rules apply.
- Wrapper exit code 42 means usage limit and nothing else; 43 (OpenRouter runner only)
  means paused awaiting the user's decision and never triggers a fallback; 44 (Codex wrapper
  only) means the engine is unavailable (logged out, or the model is not supported for the
  account): the caller runs `engine_state.py mark-unavailable` and reroutes like 42, and the
  `unavailable` status lasts until a successful run, `status --check-login` or a reset. Other
  auth, network, permission and ordinary errors exit 1 and must never trigger a fallback.

## Coding standards

- Python 3.11+ is the target; code stays compatible with 3.8+ because hooks run on
  whatever `python3` the user has. Standard library only. Four-space indent,
  snake_case, module docstrings, `from __future__ import annotations`.
- Bash wrappers stay thin: `set -uo pipefail`, quote every expansion, `shellcheck`-clean.
- JavaScript only in `workflows/`; no dependencies, no TypeScript syntax.
- No new dependencies. Prefer deletion over addition, the standard library over custom
  code, and the smallest diff that solves the problem.
- Match surrounding code: naming, comment density, idiom. Comments explain *why*.
- Fail explicitly: invalid config exits 2 with a clear message; never swallow errors
  that could lose data.
- Validate anything interpolated into shell commands (task ids, paths) and quote it.
- Never persist or hand off secrets: route text through `engine_state.redact`.
- Every behavior change ships with an offline test. Tests never invoke the real
  `claude` or `codex`; use the fake CLIs and the workflow harness.

## Verification

```bash
python3 -m pytest -q      # offline suite (workflow tests need node)
ruff check .
shellcheck scripts/*.sh   # when installed
```

Smoke-test the plugin with `claude --plugin-dir /path/to/this/repo` in a scratch project.

## Commits and pull requests

These rules apply to every agent.

- Commit, push or open PRs only when the owner asks.
- One logical change per commit; imperative subject of 72 characters or fewer, a body
  explaining why when it is not obvious. Reference the GitHub issue when one exists
  (`Refs #N` for partial work, `Closes #N` when resolved).
- **No agent attribution**: commit messages and pull requests carry no
  `Co-Authored-By` trailer for an AI agent and no "Generated with" line.
- Run the verification commands before committing; do not commit failing tests.
- Never commit secrets, `.env` files, or runtime state (`.claude/engine-state.json`,
  `.claude/orchestrator/`).
- Never force-push, rewrite published history or bypass hooks (`--no-verify`) unless
  the owner explicitly asks.
- Bump `version` in `.claude-plugin/plugin.json` for user-visible plugin changes.

## Keeping docs current

- A code change and the doc update it needs ship together; code whose docs are stale is not
  ready for review.
- Edit the sentence or table row that went stale. No dated notes, change history or TODOs: a
  fact is either written down or removed.
- Derive counts and lists (files, enum members, config keys, tests) from the code again; never
  adjust them from memory.
- A doc found stale while working on a task is fixed in that task's change, whoever made it stale.
- When a file is added, moved, renamed or deleted, fix every doc that names it in the same change.
- Never touch a doc only to silence the docs check; when a listed doc needs nothing, say
  "verified unchanged".

## Doc ownership

Read by `scripts/docs_check.py`: a change matching a row makes the listed docs due for review (`AD`: only when a
matching file is added, deleted or renamed; `M`: any change). Keep it to what each doc actually describes.

| Change | On | Docs |
|---|---|---|
| `scripts/*.py` | AD | `docs/AI_CONTEXT.md` |
| `hooks/*` | M | `docs/AI_CONTEXT.md`, `README.md` |
| `workflows/smart-task.js` | M | `docs/AI_CONTEXT.md`, `commands/smart-task.md` |
| `templates/orchestrator.config.json` | M | `README.md` |

## Orchestrated-work standards

`skills/cost-aware-orchestration/references/coding-standards.md` is the subset of these
rules the plugin hands to every engine in consuming projects. Keep the two consistent.

## Instruction synchroniser

`scripts/sync_instructions.py` plans or applies a shared instruction file for each
scope. Root instructions default to `docs/AI_CONTEXT.md`; nested scopes use a local
`AI_CONTEXT.md`. Claude and Codex instruction files become pointers to that common
file. A private journal and temporary backups allow the next `--apply` to recover an
interrupted run; successful runs remove them. Run without `--apply` to review the
plan and see whether recovery is pending.


## Claude Code-specific behavior

This repository *is* a Claude Code plugin. To try local changes, run
`claude --plugin-dir .` from a scratch project rather than installing from the
marketplace.

## Codex-specific behavior

Use Codex tools for repository work. Claude Code skills, hooks, agents and workflows
in this repository are product code you edit; Codex does not need Claude Code's skill
discovery to work on them. When a handoff from `.claude/orchestrator/handoffs/` is
your input, do only its "Remaining work" and nothing listed under "Do not redo".
