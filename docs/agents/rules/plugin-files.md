---
paths:
  - "commands/**"
  - "agents/**"
  - "hooks/**"
  - "skills/**"
  - "workflows/**"
---
# Plugin files

- Reference plugin files only through `${CLAUDE_PLUGIN_ROOT}`; never absolute paths.
- Nothing repository-specific is hard-coded: no project paths, commands, model names or credentials; per-project
  settings come from `.claude/orchestrator.config.json`.
