---
paths:
  - "hooks/**"
---
# Hooks

What each hook does and what it injects: `docs/agents/architecture.md` (Hooks).

- Hooks must finish well under their `timeout` in `hooks/hooks.json`, never call `claude`, `codex` or the
  network, and degrade to a notice instead of failing the prompt.
- The `Stop` hook prints `decision`/`reason` at the top level, or a `systemMessage` notice; it never fails the stop.
- `additionalContext` must be nested in `hookSpecificOutput`. The dispatch guard emits
  only `deny`; compliant dispatches produce no output so user permission rules apply.
