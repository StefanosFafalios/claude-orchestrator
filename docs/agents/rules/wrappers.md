---
paths:
  - "scripts/*.sh"
  - "scripts/orchestrate.py"
  - "scripts/openrouter_run.py"
  - "scripts/research_run.py"
  - "scripts/review_run.py"
  - "scripts/decide_route.py"
  - "scripts/engine_state.py"
  - "hooks/scripts/inject_orchestration_context.py"
  - "workflows/**"
---
# Wrappers and exit codes

- Bash wrappers stay thin: `set -uo pipefail`, quote every expansion, `shellcheck`-clean.
- Wrapper exit code 42 means usage limit and nothing else; 43 (OpenRouter runner only)
  means paused awaiting the user's decision and never triggers a fallback; 44 (Codex wrapper
  only) means the engine is unavailable (logged out, the model is not supported for the
  account, or the CLI cannot be launched): the caller runs `engine_state.py mark-unavailable` and reroutes like 42, and the
  `unavailable` status lasts until a successful run, `status --check-login` or a reset. Other
  auth, network, permission and ordinary errors exit 1 and must never trigger a fallback.
- Wrappers pass the prompt on stdin, never as an argument: Linux caps one argument at 128 KiB.
