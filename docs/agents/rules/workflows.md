---
paths:
  - "workflows/**"
---
# Workflow scripts

- Workflow scripts are plain JavaScript with no filesystem, process, `import()`,
  `Date.now()` or `Math.random()`. `smart-task.js` runs commands through a minimal
  Haiku `bash()` agent and receives `timestamp` and `plugin_root` via `args`.
