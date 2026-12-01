# Docs pass uses the docs check (issue #16, piece 2) design

Short design, approved in conversation. Piece 1 shipped `scripts/docs_check.py` and the Stop hook (#17).

## Intent

The cheap docs pass (`doc-updater` on the `docs=` row) guesses which docs a change made stale. Give it
the deterministic report instead, everywhere it runs, so a cheap model edits exactly the listed docs and
says what it verified; ship the doc rules to every engine.

## Goals

- `/smart-task`'s docs phase, the session's docs step and a new `/cost-aware-orchestrator:docs-sync`
  command start from `docs_check.py report`.
- `doc-updater` (and the verbatim copy `DOC_RULES` for Codex and OpenRouter) works from the report and
  returns which docs it verified unchanged and which user-facing docs need a human.
- "Keeping docs current" rules in the shipped coding standards and in `docs/AI_CONTEXT.md`.
- `/setup` explains the Stop hook and offers its config.

## Non-goals

- Letting `doc-updater` edit README or other user-facing docs (it reports them in `user_docs`).
- Rule delivery, the `AI_CONTEXT.md` router layout and the coverage audit (pieces 3 and 4).

## Approaches

1. **Report file, brief points at it** (chosen): `docs_check.py report > <run dir>/docs-report.json`;
   the brief names the path. Small brief, no relay of large text, every engine can read a file.
2. Report inlined in the brief (rejected: large JSON through the Haiku `bash()` relay and the runner's
   2,000-character stdout cap).
3. Each engine runs the check itself (rejected: needs the plugin path in every engine's prompt; Codex and
   OpenRouter cannot rely on it).

## Design

1. **`agents/doc-updater.md` and `DOC_RULES`** (kept verbatim equal by the existing test): when the brief
   names a docs-sync report, start from it. For each `docs_to_review` entry, update what the change made
   stale or record the doc as verified unchanged; correct each `dead_paths` entry to the file's new
   location, or say in `reason` that the file was deleted. User-facing docs in the report (README and
   similar) are never edited: list them in `user_docs`. Scope adds `docs/agents/**/*.md`. Return JSON:
   `{"changed", "files", "verified", "user_docs", "reason"}`. `DOCS_SCHEMA` and `DOC_SCOPE` follow.
2. **`/smart-task` docs phase**: before routing the docs step, run the report into
   `<run dir>/docs-report.json` (one `bash()` call, output kept on disk); the brief says "Start from the
   docs-sync report at <path>". A failed report (no git, exit 2) only drops that sentence and logs it.
   The result's `docs` gains `verified` and `user_docs` when the pass returns them (non-empty only, so
   the existing shape stays).
3. **Session docs step** (SKILL.md step 16): the same two commands, the report file under
   `.claude/orchestrator/runs/<task-id>/`.
4. **`commands/docs-sync.md`** (`/cost-aware-orchestrator:docs-sync [--since <ref>]`): run the report
   (with `--since` when given) to `.claude/orchestrator/docs-sync/report.json`; nothing to do: say so and
   stop; otherwise run the routed docs step with that brief, then end with a two-column list
   `doc | updated / verified unchanged / needs a human (user-facing)`.
5. **`/setup` step**: the Stop hook is on (`block`); offer `report` or `off`; run the report once; for
   unrelated dead paths offer `allow_missing` or `roots` entries; write only what is confirmed.
6. **Doc rules**: a "Keeping docs current" section with the same bullets in
   `references/coding-standards.md` and `docs/AI_CONTEXT.md`: code and its doc update ship together;
   edit the stale sentence or row, no dated notes, history or TODOs; derive counts and lists from the
   code; fix a stale doc met during a task in that change; a moved or deleted file is fixed in every doc
   naming it; never touch a doc only to silence the check, say "verified unchanged".
7. **Stop hook message**: names `/cost-aware-orchestrator:docs-sync` as the way to run the pass.

## Constraints

Standard library, offline tests (workflow harness, text checks), never Fable, version bump (0.21.0).
