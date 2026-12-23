---
description: Show Claude, Codex and OpenRouter quota/orchestration state
allowed-tools: Bash
---

If `engines.openrouter` is true, first run
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/openrouter_budget.py" verify`: it refreshes the credits cache that
the status command reads. Then run the same script with `refresh`: it updates the cached model list the
router checks, so a list cached by an older version cannot hide a routed model. Then run:

python3 "${CLAUDE_PLUGIN_ROOT}/scripts/engine_state.py" status --check-login

and, for the current routing decisions:

python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route_engine.py" --role implementation --task-route standard
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/route_engine.py" --role review --task-route critical

With `engines.openrouter` true, show the spend from verify against the daily/weekly/monthly caps (and any
`matches: false` mismatch), and any `credits_error` it reports. When `openrouter.management_key_file` is set, the
status command prints the `credits $X left of $Y (checked HH:MM)` line; show it. Show any
`OpenRouter model list` warning it prints: the router does not use the models it names through OpenRouter. Show any
`routing rows with their own model list` line it prints (information, not an error): the project's config sets
those rows' `models`, so plugin updates to the default models do not reach them; to follow the defaults again, remove
`models` (and any `model_effort` that names models outside the default list) from that row in
`.claude/orchestrator.config.json`, or for a `types.<type>` sub-row delete the whole `types.<type>` entry (without
`models` it is invalid when the default has no such sub-row). List pending pauses with
`ls .claude/orchestrator/openrouter-runs/*/paused.json`; for each, read it and show the
window, spend vs cap and task, with the `openrouter_run.py --resume <run-id>` / `--stop <run-id>`
choice.

Then explain:
- Which engine should handle implementation
- Which engine should handle review
- Whether fallback is active (an engine is `near_limit` or `limited`) or an OpenRouter run is paused
- What the user should do if all engines are constrained: wait for the quota reset shown
  in `last_error`, approve a single atomic task, or run
  `/cost-aware-orchestrator:reset-engine-state` once quota is restored.

To record quota you can see in `/usage` or the Codex status line, the user can run
`engine_state.py set --engine claude --remaining-pct 20`.
