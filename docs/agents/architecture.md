# Architecture

Read when: you change a script, hook, agent or the workflow, or need to know how they fit together. Read the
section you need; each stands alone.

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
| `.agents/skills/review-models/` | (linked from `.claude/skills/`) maintainer-only skill for reviewing routed models (not shipped) |
| `templates/` | default config and handoff template |
| `tests/` | offline pytest suite, including a Node harness for the workflow |

## Engine state and routing

`scripts/engine_state.py` owns config loading, state I/O and secret redaction; the other scripts and hooks
import from it rather than re-implementing them.

`scripts/model_map.py` resolves the model-centric capability map (`models`, `routing`), including optional
task-type sub-rows. Claude and Codex (prepaid subscriptions) are chosen first and share the adaptive split;
OpenRouter is never picked without the owner's yes (a per-task `engine_state.py approve-openrouter`, valid 12
hours, or the decider's standing approval; the reviewers (main and style) need their own yes, `--role
review`). The router offers it (`openrouter_offer`) when no subscription engine serves a row model or all that
do are at or below `thresholds.openrouter_ask_pct` (5%) remaining; headless routes never offer.

The `sonar` models' `score` values are placeholders, not coding scores: keep them out of review and
implementation rows.

## Step runner and plans

`scripts/orchestrate.py` is the step runner: `step` routes one role and runs it on Codex or OpenRouter through
the wrappers (fallback on 42/44 with a handoff, 43 returned as `paused`, reviews built and parsed in-process: the diff plus the untracked files reported changed, up to a 200 KB
budget; other untracked files are listed by name only;
implementation followed by the tests and one fix pass), or returns the Claude agent call; full output stays in
`.claude/orchestrator/runs/<task-id>/<NN>-<role>/` and stdout is one JSON object of at most 2,000 characters.
`workflows/smart-task.js` calls it for every non-Claude step. `files_changed` comes from content hashes taken
before and after the step, so a dirty tree before the step never counts.

`orchestrate.py plan` stores an architect task list (`--plan`: validated, tiers capped at the overall tier and
raised to the keyword floor, one brief per task under `runs/<task-id>/tasks/`) and walks it (`--next --done
<tid> --model <m>`; `--model` without `--done` records a stopped task's writers; `next` and `complete` both
return `implementation_models`, every model recorded so far); the caller runs each task
with `step --task-id <task-id>.<tid> --parent-task-id <task-id>` (plus that task's own parent:
`--parent-task-id` repeats) and reviews once at the overall tier, or at `top_tier` when the floor raised a
task above it. `smart-task.js` does this for its own plans and resumes an unfinished one on a rerun with the
same task id (at the review when every task is done; `plan --next --reviewed` marks a passed review, after
which a rerun plans afresh).

`scripts/saved_handoff.py` (`/cost-aware-orchestrator:handoff`) saves a handoff when the user asks, not on a limit. It adds
a first-line JSON comment (tier, branch, commit, a hash of the uncommitted work without the plugin's own state) and the
decisions to `write_handoff.py`'s document, in
`.claude/orchestrator/handoffs/saved/` so a later fallback with the same task id cannot overwrite it.
`show` leaves out the project rules, diff and output contract, and reports what changed in git since the save.

## Docs sync

`scripts/docs_check.py report [--since <ref>]` reports which instruction docs the working tree made stale:
docs that name or own a changed code file (`## Doc ownership` tables, `Written from` lines), dead paths, and
changed code no doc covers. The `Stop` hook `hooks/scripts/docs_sync_stop.py` runs it after every turn
(`docs_sync.stop_hook`: `block` by default, `report`, `off`): a dead path this change caused blocks up to
three times, each doc to review once per session (more than one doc or a fix that needs reading goes to
`doc-updater`; only a one-line fix already in context stays inline); its state lives in `.claude/orchestrator/docs-sync/`. The
doc-updater pass after a non-trivial task is a separate switch, `docs_sync.doc_updater` (default `true`): `false` skips the
workflow's Docs phase and the session's docs step (`/smart-task`, `commands/smart-task.md`, `SKILL.md` step 16), and
`/setup` writes it with `docs_sync.stop_hook`. The
`UserPromptSubmit` hook records `HEAD` per session, so the check also sees commits made during the turn (`--since` that
ref while it is still an ancestor of `HEAD`), including commits a merge or pull brought in; a rebase rewrites that
ref, so the check falls back to the working tree and you run `docs_check.py report --since ORIG_HEAD`. The
docs passes (`/smart-task`'s docs phase, the session's docs step and `/cost-aware-orchestrator:docs-sync`)
write that report to a file and point `doc-updater` at it; `doc-updater` returns `verified` docs and the
`user_docs` (README-type) it never edits.

`scripts/docs_check.py coverage [--months N]` collects the coverage audit's evidence through
`scripts/docs_coverage.py` into `.claude/orchestrator/docs-sync/coverage.json`: the base (the last commit
older than the window, or the empty tree for a younger repository or a shallow clone), the uncovered code since it, commits per
directory, commit subjects, list candidates (env vars, CI jobs, compose services, `docs_sync.lists`) and new
files beside `Written from` sources, plus the router check (`router`) behind the summary's baseline suggestion.
`--baseline` adds `scripts/docs_baseline.py`'s project map under `baseline`: the router and its placeholders,
instruction docs with line counts, packages and their nested contexts, command candidates, layout and paragraphs
repeated across docs. No evidence reads `.env*` files (so a name only in `.env.example` is no env var
candidate), and the baseline skips vendored, hidden and ignored files.
`/cost-aware-orchestrator:docs-coverage` turns it into a gap table (create, enhance and trim rows in baseline
mode). The
`Stop` hook adds one notice per session when the working tree's uncovered files pass `docs_sync.coverage_hint`.

## Project rules and shared agent files

`scripts/doc_rules.py` matches path-scoped rules (`docs/agents/rules/*.md`, Claude Code's `paths:` frontmatter
and globs) and nested `AI_CONTEXT.md` files (directories with an `AGENTS.md` or `CLAUDE.md`) to a file list;
`write_handoff.py` and `orchestrate.py` put them in Codex and OpenRouter handoffs, review requests and plain
prompts (`## Project rules`, at most 12,000 characters), never in docs or research prompts. The files are the ones
the brief names plus the working tree's changes; absolute paths inside the project count as relative ones.
`scripts/agent_files.py` shares a consuming project's knowledge with Codex: `.claude/rules/*` and
`.claude/skills/*` become relative links to `docs/agents/rules/*.md` and `.agents/skills/*/`, commands become
skills (an `openai.yaml` policy in each skill's `agents` folder makes them explicit-only in Codex; `explicit_only`
adds it to skills a commit converted from a command before 0.24.2, found in git history), and `.codex/agents/*.toml` is generated
from `.claude/agents/*.md` (a `tools:` limit without an editing tool becomes a read-only instruction; an agent that loses its description
loses its TOML). `docs_check.py` reports
a drifted generated file in `stale_mirrors`, reading no agent file until one has been generated nor one older than
its TOML, and the `Stop`
hook blocks on it once each time it drifts.

## OpenRouter runners

`scripts/openrouter_budget.py` derives spend caps and owns the OpenRouter key, model and account-credits caches (credits are fetched only by `verify`/`refresh`; the model list also records which models accept a reasoning effort, and `model_list_lines` gives `status` its warnings about skipped models and an old list);
`scripts/openrouter_run.py` runs OpenRouter models through the Codex CLI (installed, not logged in: the OpenRouter key is its provider key, so no Codex subscription is used) and supervises spend (window caps plus a
`per_run_usd` allowance; context compacted at 64k tokens); `anthropic/*` models run through `claude -p --bare`
against OpenRouter's Anthropic API instead, for prompt caching. `scripts/review_run.py` runs OpenRouter
reviews in one chat call through `research_run.chat`.

## Decider and research

`scripts/decide_route.py` is the cheap tier decider: one direct OpenRouter call on the `routing.decider` row (`/chat/completions`, or `/decisions` for a model with `"api": "decisions"`),
clamped to the keyword floor (a `supercritical` answer below `decider.min_confidence` becomes `critical`; a confidence outside 0..1 counts as the nearest of the two);
exit 3 (never 42) hands classification back to the session model and marks
nothing; a decisions-model answer that is unusable, or an HTTP 400 or 404 from its endpoint (`JevFailure`), also prints a line asking the owner to open a GitHub issue on the plugin's repository (`https://github.com/StefanosFafalios/claude-orchestrator/issues`). It also reports `confidence`, `alternative` and `ask` (confidence below `decider.min_confidence`,
default 0.9): the session then asks the user.

`scripts/research_run.py` is the OpenRouter research runner (one chat call, redacted and capped generic query,
the routed effort only for models the cached list marks as accepting one, report with sources; exit 42 on a usage limit). `workflows/smart-task.js` `researchPass` runs it, the
`researcher` agent or Codex with `CODEX_SEARCH=1` when the decider flags `needs_research`; OpenRouter never
receives the task text. The `Cost:` line a research report prints is not written to the cached spend snapshot,
so the cap check can lag until the next `/key` refresh.

## Usage sources

`scripts/usage_sources.py` reads observed quota from local files only (Claude status line input, Codex session
logs); `engine_state.sync_usage` applies it.

`scripts/context_status.py` (model, folder and context bar) and `scripts/codex_status.py` (live Codex activity) print
status line segments from the same input. `commands/setup.md` holds the command that joins them, and
`tests/test_context_status.py` runs that command. They print nothing instead of an error.

## Hooks

The prompt hook supplies per-tier routes and a keyword safety floor; the main model classifies using the
rubric and full conversation. The floor checks only literal prompt text. The dispatch guard no longer checks
architect tier; the rows guide architect use.

## Instruction synchroniser

`scripts/sync_instructions.py` plans or applies a shared instruction file for each
scope. Root instructions default to `docs/AI_CONTEXT.md`; nested scopes use a local
`AI_CONTEXT.md`. Claude and Codex instruction files become pointers to that common
file; an `AGENTS.md` pointer in an earlier wording still counts as linked and is rewritten
(`stale_pointers`). A new router keeps only the template's `## Agent files` rows for kinds the project
has. A private journal and temporary backups allow the next `--apply` to recover an
interrupted run; successful runs remove them. Run without `--apply` to review the
plan and see whether recovery is pending.

## Environment variables

| Variable | Read by | Set by | Purpose |
|---|---|---|---|
| `CLAUDE_BIN` | `scripts/claude_with_fallback.sh`, `scripts/openrouter_run.py` | user | Claude executable (default `claude`) |
| `CLAUDE_CODE_SESSION_ID` | `scripts/session_usage.py` | Claude Code | Current session id for usage accounting |
| `CLAUDE_EFFORT` | `scripts/claude_with_fallback.sh` | user | Optional `--effort` for Claude runs |
| `CLAUDE_MODEL` | `scripts/claude_with_fallback.sh` | user | Optional `--model` for Claude runs |
| `CLAUDE_PERMISSION_MODE` | `scripts/claude_with_fallback.sh` | user | Permission mode for Claude runs (default `acceptEdits`) |
| `CLAUDE_PROJECT_DIR` | `scripts/engine_state.py`, `hooks/scripts/*.py` | Claude Code | Project root (default: current directory) |
| `CODEX_BIN` | `scripts/codex_with_fallback.sh`, `scripts/engine_state.py`, `scripts/openrouter_run.py` | user | Codex executable (default `codex`) |
| `CODEX_EFFORT` | `scripts/codex_with_fallback.sh` | `scripts/orchestrate.py` | Reasoning effort for a Codex run |
| `CODEX_HOME` | `scripts/session_usage.py`, `scripts/usage_sources.py` | user | Codex home for session logs (default `~/.codex`) |
| `CODEX_LAST_MESSAGE` | `scripts/codex_with_fallback.sh` | `scripts/orchestrate.py` | File that receives the final Codex message |
| `CODEX_MODEL` | `scripts/codex_with_fallback.sh` | `scripts/orchestrate.py` | Model for a Codex run |
| `CODEX_SANDBOX` | `scripts/codex_with_fallback.sh` | `scripts/orchestrate.py` | Sandbox for a Codex run (default `read-only`) |
| `CODEX_SEARCH` | `scripts/codex_with_fallback.sh` | `scripts/orchestrate.py` (research role) | `1` adds `--search` to a Codex run |
| `OPENROUTER_API_BASE` | `scripts/openrouter_budget.py` | user, tests | OpenRouter API base URL (default `https://openrouter.ai/api/v1`) |
| `OPENROUTER_API_KEY` | `scripts/engine_state.py`, `scripts/openrouter_budget.py`, `scripts/openrouter_run.py` | user (shell profile) | OpenRouter key, the default name in `openrouter.key_env`; never stored in the project |
| `OPENROUTER_MANAGEMENT_KEY_FILE` | `scripts/openrouter_budget.py` | user | Management key file for account credits; overrides `openrouter.management_key_file` |
| `OPENROUTER_EFFORT` | `scripts/openrouter_run.py`, `scripts/review_run.py` | `scripts/orchestrate.py`, user | Effort for an OpenRouter run |
| `OPENROUTER_LAST_MESSAGE` | `scripts/openrouter_run.py` | `scripts/orchestrate.py` | File that receives the final OpenRouter message |
| `OPENROUTER_MODEL` | `scripts/openrouter_run.py`, `scripts/review_run.py` | `scripts/orchestrate.py` | Model slug for an OpenRouter run (required) |
| `OPENROUTER_POLL_SECONDS` | `scripts/openrouter_run.py` | user | Poll interval for OpenRouter runs (default 30) |
| `OPENROUTER_SANDBOX` | `scripts/openrouter_run.py` | `scripts/orchestrate.py` | Sandbox for an OpenRouter run (default `read-only`) |
| `ORCHESTRATOR_CLAUDE_USAGE_FILE` | `scripts/usage_sources.py` | user | Override for the Claude status line input file |
| `ORCHESTRATOR_DEFAULT_CONFIG` | `scripts/engine_state.py` | user | Override for the default config path |
| `ORCHESTRATOR_OPENROUTER_MODELS_FILE` | `scripts/openrouter_budget.py` | tests | Override for the OpenRouter models cache |
| `ORCHESTRATOR_OPENROUTER_USAGE_FILE` | `scripts/openrouter_budget.py` | tests | Override for the OpenRouter key usage cache |
