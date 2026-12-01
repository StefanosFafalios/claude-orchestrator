---
description: Update the AI instruction docs a change made stale, starting from the docs check
argument-hint: "[--since <ref>]"
allowed-tools: Bash, Read, Agent
---

Argument: `$ARGUMENTS` (empty, or `--since <ref>` where `<ref>` uses only letters, digits and
`._/~^@{}-`; anything else: show this usage and stop). Use `--since ORIG_HEAD` after a merge,
pull or rebase, and `--since $(git merge-base HEAD origin/<main branch>)` before opening a PR.

1. Run
   `mkdir -p .claude/orchestrator/docs-sync && python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docs_check.py" report [--since <ref>] > .claude/orchestrator/docs-sync/report.json`.
   Exit 0 or 1 wrote a report; exit 2 is an invalid config or ref: show the error and stop.
2. Read the report. When `docs_to_review` and `dead_paths` are both empty, say the docs are in
   sync (mention `uncovered` files, if any, in one line) and stop.
3. Run the docs step with a brief that points at the report, never its text:
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/orchestrate.py" step --role docs --task-route standard --task-id docs-sync-<UTC YYYYmmddHHMMSS> --brief "Start from the docs-sync report at .claude/orchestrator/docs-sync/report.json. Read the changes with git diff and git status."`
   (add `Changes since <ref>: read them with git diff <ref>.` when `--since` was given).
   Status `agent`: dispatch `cost-aware-orchestrator:doc-updater` with the returned model and
   effort and the same brief. Status `done`: read the JSON on the answer's last line. `ask` and
   `paused`: handle them as the orchestration skill says.
4. End with a two-column list, one row per doc in the report's `docs_to_review` and
   `dead_paths`: doc | updated, verified unchanged, or needs a human (user-facing docs from
   `user_docs`, which `doc-updater` never edits). Never commit.
