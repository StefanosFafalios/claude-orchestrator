---
description: Find what no instruction doc covers, propose the smallest home for each gap, build what the user approves
argument-hint: "[--months N]"
allowed-tools: Bash, Read, Agent
---

Argument: `$ARGUMENTS` (empty, or `--months N` with `N` a positive integer; anything else: show this usage
and stop). This is an interactive audit: headless `/smart-task` never runs it, and nothing is written without
the user's yes.

Each step that runs `orchestrate.py step` is handled as the orchestration skill's step 4 says: `agent` →
dispatch `cost-aware-orchestrator:<the role's agent>` with the returned `model`, `effort` and `prompt`; `done` →
read the JSON on the answer's last line; `blocked` → say no engine can run that step now and stop; `failed` →
show its `error` and stop; `ask` and `paused` → ask the user. Run `date -u +%Y%m%d%H%M%S` once and use
`docs-coverage-<that timestamp>` as every step's task id.

1. **Evidence.** Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docs_check.py" coverage [--months N]`. Exit 2 is an
   invalid config or window: show the error and stop. "skipped" (no git): say so and stop. Otherwise read
   `.claude/orchestrator/docs-sync/coverage.json`: `uncovered` (changed code no doc covers since the base),
   `churn` (commits per directory), `subjects`, `candidates` (env vars, CI jobs, compose services and configured
   lists that no doc names: heuristics, never facts) and `written_from` (new files in the directories a doc
   says it was written from).
2. **Classify.** Run
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/orchestrate.py" step --role scout --task-route complex --task-id <id> --brief "Read .claude/orchestrator/docs-sync/coverage.json (subjects) and docs/agents/change-recipes.md. Group the commit subjects into kinds of change (new endpoint, env var, CI job, migration, integration, ...), with a count per kind, and name the recipe that covers each kind or none."`
   A kind with 3 or more commits and no recipe in `docs/agents/change-recipes.md` is a missing recipe.
3. **Propose, then wait.** Show one table row per gap: gap | evidence (commit count, uncovered files, missing
   list entries; call candidates candidates) | home | reason. Areas that rarely change and code that only
   exists are usually no gap: say so in the reason. Nothing is written until the user says yes; they may
   approve some rows only.
4. **Smallest home, in this order:**
   1. a row in an existing table;
   2. a section in an existing doc whose `Read when` already covers the question;
   3. a new doc in `docs/agents/`, only when all three hold: it answers a `Read when` no doc covers; there is
      enough stable material for two sections or a table of about five rows; the area changes often enough to
      maintain.

   A new package gets a nested `AI_CONTEXT.md`. A missing recipe goes in `docs/agents/change-recipes.md`.
   Code does not get a doc just because it exists.
5. **Build the approved rows.** Dump the facts mechanically first (symbols and docstrings, the readers of each
   enum or registry, imports between packages) with `grep` or the language's own tools, into a file under
   `.claude/orchestrator/docs-sync/`. New rows and sections: `orchestrate.py step --role docs --task-route
   standard`. A new doc or recipe: `orchestrate.py step --role implementation --task-route standard`. Each brief
   names the gap, the home and the facts file. Docs follow one convention:
   - an H1, then `Written from <exact files>`, then `Read when: <trigger>`;
   - `## ` sections that make sense when read alone;
   - tables for anything enumerable, prose only for order, invariants and reasons;
   - paths and symbols in backticks;
   - each fact in exactly one doc, which the others link to;
   - counts taken from the code;
   - how to run something goes in the router's working routine or a recipe, not in a reference doc.
6. **Done** for a new doc means all of:
   - its row in the router's docs table;
   - rows in a `## Doc ownership` table for the changes that make it stale (`AD` where only adding or
     removing files matters, `M` where it describes a file's content), unless its `Written from` line already
     covers them;
   - `docs_sync.roots` and `allow_missing` entries when it cites paths relative to a new directory or names
     generated paths;
   - a `Read:` line naming it in every recipe whose change touches its area. A new recipe ends with the same
     four steps as the others (lint, tests, docs check, commit).
7. **Verify.**
   - `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docs_check.py" report` shows no dead paths.
   - For each new doc, add a blank line to one of its source files (add a file in its directory when its
     ownership row is `AD`), check that `report` lists the doc, then revert the edit.
   - Rerun `docs_check.py coverage`: only the rejected gaps remain.
8. End with the table: each row built, or rejected with its reason. Never commit.
