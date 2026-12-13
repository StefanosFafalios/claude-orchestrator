---
paths:
  - "tests/**"
---
# Tests

- Tests never invoke the real `claude` or `codex`; use the fake CLIs and the workflow harness.
- `scripts/usage_sources.py` reads quota from two local sources (Claude status line input, Codex session
  logs). Tests must isolate both sources (the autouse `usage_files` fixture) and never read the real
  `~/.claude` or `~/.codex`.
- OpenRouter caches are isolated with `ORCHESTRATOR_OPENROUTER_USAGE_FILE` and
  `ORCHESTRATOR_OPENROUTER_MODELS_FILE` (the credits cache sits beside the usage file); the autouse
  `usage_files` fixture unsets `OPENROUTER_MANAGEMENT_KEY_FILE`; tests never touch the network, and
  `/credits` is served by the fake OpenRouter server, which accepts only its management key.
