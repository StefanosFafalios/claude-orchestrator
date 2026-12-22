# Change recipes

Read when: starting a change. Find the recipe for its kind, read the sections its `Read:` line names, then work
through the checklist in order. The scout returns the matching recipe's checklist.

## 1. Add or change a script (scripts, tests, docs)

Read: `docs/agents/architecture.md` (Repository map), `docs/AI_CONTEXT.md` (Coding standards)

1. `scripts/<name>.py`: import config, state and `redact` from `scripts/engine_state.py`; never re-implement them.
2. A Bash wrapper only when the script runs an engine CLI: `scripts/<name>.sh`, following `docs/agents/rules/wrappers.md`.
3. `tests/test_<name>.py`: offline, following `docs/agents/rules/tests.md`.
4. `docs/agents/architecture.md`: the script's sentence in the section that fits, and the repository map when a
   new directory appears.
5. Lint: `ruff check .` and `shellcheck scripts/*.sh`.
6. Tests: `python3 -m pytest -q tests/test_<name>.py`, then `python3 -m pytest -q`.
7. Docs check: `python3 scripts/docs_check.py report`; fix or verify every listed doc.
8. When the owner asks for a commit, commit the code and its docs together.

## 2. Add or change a hook (hooks, scripts, tests, docs)

Read: `docs/agents/architecture.md` (Hooks, Docs sync), `README.md` (How it works)

1. `hooks/scripts/<name>.py`, following `docs/agents/rules/hooks.md`.
2. `hooks/hooks.json`: the event, matcher and `timeout`.
3. `tests/test_hooks.py`, or `tests/test_docs_sync_stop.py` for the `Stop` hook.
4. `docs/agents/architecture.md` (Hooks) and the hook paragraphs in `README.md`.
5. Lint: `ruff check .` and `shellcheck scripts/*.sh`.
6. Tests: `python3 -m pytest -q tests/test_hooks.py tests/test_docs_sync_stop.py`, then `python3 -m pytest -q`.
7. Docs check: `python3 scripts/docs_check.py report`; fix or verify every listed doc.
8. When the owner asks for a commit, commit the code and its docs together.

## 3. Add or change an agent (agents, routing config, tests, docs)

Read: `docs/agents/architecture.md` (Repository map, Engine state and routing), `README.md` (claude-orchestrator)

1. `agents/<name>.md`: frontmatter `name`, `description`, `model`, `effort`, `tools`; end with the shared
   `## Reporting` block, following `docs/agents/rules/agents.md`.
2. `hooks/scripts/validate_agent_dispatch.py`: add the agent to `AGENTS`, or the dispatch guard ignores it.
3. A new role: `ROLES` in `scripts/model_map.py`, its rows in `templates/orchestrator.config.json` (`routing`)
   and the session steps in `skills/cost-aware-orchestration/SKILL.md`.
4. `tests/test_hooks.py` (the `## Reporting` check, the dispatch guard), `tests/test_model_map.py` for a new
   role, and any test that reads the agent's text.
5. The agent list in `README.md` and the agents row in the repository map.
6. Lint: `ruff check .` and `shellcheck scripts/*.sh`.
7. Tests: `python3 -m pytest -q tests/test_hooks.py tests/test_model_map.py`, then `python3 -m pytest -q`.
8. Docs check: `python3 scripts/docs_check.py report`; fix or verify every listed doc.
9. When the owner asks for a commit, commit the code and its docs together.

## 4. Add or change a command (commands, tests, docs)

Read: `README.md` (Example commands), `docs/agents/rules/plugin-files.md` (Plugin files)

1. `commands/<name>.md`: frontmatter `description` and `allowed-tools`; plugin paths only through
   `${CLAUDE_PLUGIN_ROOT}`.
2. A text test for the steps the command must keep, in `tests/test_docs_sync_command.py` or the command's own
   test file.
3. `README.md` (Example commands) and any section that describes the command.
4. Lint: `ruff check .` and `shellcheck scripts/*.sh`.
5. Tests: `python3 -m pytest -q tests/test_docs_sync_command.py`, then `python3 -m pytest -q`.
6. Docs check: `python3 scripts/docs_check.py report`; fix or verify every listed doc.
7. When the owner asks for a commit, commit the code and its docs together.

## 5. Change routing rows or the capability map (config, routing, tests, docs)

Read: `docs/agents/architecture.md` (Engine state and routing), `skills/cost-aware-orchestration/references/routing-policy.md` (Task routes), `README.md` (Routing policy, Capability map)

1. `templates/orchestrator.config.json`: `models` and `routing`. A model's `api` is `chat` (the default) or `decisions`; a decisions model may only be listed in `routing.decider`.
2. `scripts/model_map.py` when the row format or resolution changes.
3. `tests/test_model_map.py`, `tests/test_route_engine.py`, `tests/test_task_types.py`.
4. `skills/cost-aware-orchestration/references/routing-policy.md` and the `README.md` routing tables.
5. A model or score change goes through the `review-models` skill: it sets `map_meta.reviewed` and records the
   decision in its log.
6. Lint: `ruff check .` and `shellcheck scripts/*.sh`.
7. Tests: `python3 -m pytest -q tests/test_model_map.py tests/test_route_engine.py tests/test_task_types.py`,
   then `python3 -m pytest -q`.
8. Docs check: `python3 scripts/docs_check.py report`; fix or verify every listed doc.
9. When the owner asks for a commit, commit the code and its docs together.

## 6. Add a config key (config, scripts, setup, tests, docs)

Read: `docs/agents/architecture.md` (Engine state and routing), `README.md` (Per-project setup, Updating thresholds)

1. `templates/orchestrator.config.json`: the key with its default.
2. The script that reads it, through `engine_state.load_config`; invalid values exit 2 with a clear message.
3. `commands/setup.md` when setup should offer it.
4. A test for the default and for an invalid value.
5. `README.md`: the section that documents the key's area.
6. Lint: `ruff check .` and `shellcheck scripts/*.sh`.
7. Tests: the new test file, then `python3 -m pytest -q`.
8. Docs check: `python3 scripts/docs_check.py report`; fix or verify every listed doc.
9. When the owner asks for a commit, commit the code and its docs together.

## 7. Release (version, verification)

Read: `docs/AI_CONTEXT.md` (Verification, Commits and pull requests)

1. `.claude-plugin/plugin.json`: bump `version` for any user-visible change, and add its entry to `CHANGELOG.md`.
2. `python3 scripts/docs_check.py report --since $(git merge-base HEAD origin/HEAD)`: every doc the branch made
   stale.
3. Coverage: run `/cost-aware-orchestrator:docs-coverage` and handle the gaps it proposes.
4. Lint: `ruff check .` and `shellcheck scripts/*.sh`.
5. Tests: `python3 -m pytest -q`.
6. Docs check: `python3 scripts/docs_check.py report`; fix or verify every listed doc.
7. When the owner asks for a commit, commit the code and its docs together.

## 8. Add an engine or integration (scripts, config, hooks, commands, tests, docs)

Read: `docs/agents/architecture.md` (Engine state and routing, OpenRouter runners, Hooks), `skills/cost-aware-orchestration/references/routing-policy.md` (Task routes), `README.md` (Per-project setup)

1. `scripts/engine_state.py` and `scripts/route_engine.py`: the engine's availability, limit detection and routing; a new runner or wrapper follows recipe 1.
2. `templates/orchestrator.config.json`: any new config key, following recipe 6.
3. `hooks/scripts/inject_orchestration_context.py` and `hooks/scripts/validate_agent_dispatch.py`: the context text and the dispatch guard.
4. `scripts/orchestrate.py` and `workflows/smart-task.js`: how steps reach the engine.
5. `commands/setup.md` and `commands/engine-status.md`: how the engine is checked and shown.
6. `tests/test_engine_state.py`, `tests/test_route_engine.py`, `tests/test_hooks.py`, `tests/test_wrappers.py` and `tests/test_openrouter_run.py`: the files that match what changed.
7. `skills/cost-aware-orchestration/references/routing-policy.md`, `docs/agents/architecture.md` and `README.md`: the routes, sections and config keys that changed.
8. Lint: `ruff check .` and `shellcheck scripts/*.sh`.
9. Tests: `python3 -m pytest -q`.
10. Docs check: `python3 scripts/docs_check.py report`; fix or verify every listed doc.
11. When the owner asks for a commit, commit the code and its docs together.
