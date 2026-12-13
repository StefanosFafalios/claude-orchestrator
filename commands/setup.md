---
description: Check Codex and usage tracking, then set up orchestration for this project
allowed-tools: Bash, Read
---

Set up the cost-aware orchestrator. Run each check, report the result in one line, and
ask before every change. Change only `.claude/`, instruction files (`CLAUDE.md`, `AGENTS.md`, their common files and backups),
`.gitignore`, `docs/agents/`, `.agents/` and `.codex/` in the project, and `~/.claude/settings.json`, and only with the user's yes.

1. **Python**: `python3 --version` (3.11+ recommended, 3.8+ works).

2. **Codex** (optional engine): run `command -v codex` and `codex login status`.
   - Missing: Codex is optional. To add it: `npm install -g @openai/codex`, then
     `codex login`. To run Claude-only, offer to set `"engines": {"codex": false}` in the
     project config.
   - Installed but not logged in: tell the user to run `! codex login`.
   - Logged in: Codex is ready. Nothing else is needed.

3. **Usage tracking**: run
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/usage_sources.py"` and show what it observed.
   - `codex: null` with Codex installed just means no Codex session has run yet.
   - `claude: null` means the status line does not save its input yet. Read
     `~/.claude/settings.json` and show the user the proposed `statusLine.command`:
     `input=$(cat); printf '%s' "$input" > ~/.claude/statusline-input.json.tmp && mv ~/.claude/statusline-input.json.tmp ~/.claude/statusline-input.json; printf '%s' "$input" | <existing command>`
     where `<existing command>` is the current command unchanged (if there is none, end
     after the `mv`, which leaves the status line blank). Show the before and after, and
     edit the file only on yes. Do not touch any other setting.

   - Offer to append live Codex activity to the status line, whether or not usage
     tracking is already active. Derive the stable plugin cache directory by removing
     the version component from `${CLAUDE_PLUGIN_ROOT}`; status line commands run
     outside plugin context. Shell-quote that directory without single quotes in paths,
     and JSON-escape the entire command when writing `settings.json`. Capture
     the existing command's output so its
     trailing newline does not put the Codex segment on another line, for example:
     `input=$(cat); output=$(printf '%s' "$input" | <existing command>); printf '%s' "$output"; plugin=$({ ls -d "<absolute plugin cache directory>"/*/ | sort -V | tail -1; } 2>/dev/null || true); if [ -n "$plugin" ] && [ -n "$(find "$HOME/.codex/sessions" -name "rollout-*.jsonl" -newermt "-15 seconds" -print -quit 2>/dev/null)" ]; then printf '%s' "$input" | python3 "${plugin}scripts/codex_status.py" 2>/dev/null || true; fi`
     Preserve the input-saving commands above if present; if there is no existing
     command, omit the output capture and print. Show the complete before and after,
     and edit only on yes. The lookup selects the highest installed version each time;
     if none is installed, it adds nothing.

4. **Project config**: if `.claude/orchestrator.config.json` is missing, ask
   "Create .claude/orchestrator.config.json with default orchestration settings?" On yes,
   copy `${CLAUDE_PLUGIN_ROOT}/templates/orchestrator.config.json`. Then detect the test,
   lint and typecheck commands from the project's own files (`pyproject.toml`,
   `package.json` scripts, `Makefile`, CI config). Propose them, and write only the ones
   the user confirms. Leave the rest empty.

5. **Instruction files**: run
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/sync_instructions.py" --json` (dry run).
   Show the plan for each directory: both instruction files become pointers to a common
   file, preserving existing instructions. Temporary private backups enable automatic
   recovery on the next apply after interruption and are removed on success. The root common
   file defaults to `docs/AI_CONTEXT.md`; `--common-file PATH` overrides it. Nested
   directories use their own `AI_CONTEXT.md`. Report Claude-only local files and rules
   directories. Ask once whether to apply the plans; on yes, run with `--apply`. For each
   `needs_dedupe` result, show the merged common file and ask whether to remove duplicates
   and contradictions; only on yes, edit that file to resolve them.

   Then run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/agent_files.py"` (dry run) and show its plan
   too: project rules move to `docs/agents/rules/*.md` and skills to `.agents/skills/*/`, each linked
   back from `.claude/` so Claude and Codex both read one copy; top-level commands in
   `.claude/commands/*.md` become skills (Claude keeps `/name`, Codex runs `$name` only when asked); Codex agents in
   `.codex/agents/*.toml` are generated from `.claude/agents/*.md`. List every `conflict` (left untouched)
   and `warn` (Claude-only syntax to check under Codex). The one question above covers both plans; on yes, also run
   it with `--apply` and report any failed action.

   When the instruction plan lists `stale_pointers`, apply rewrites those `AGENTS.md` files from an earlier pointer
   wording; nothing else in them changes. When the router has no `## Agent files` section and the project has rules,
   skills or agents, offer to add the template's section (in
   `${CLAUDE_PLUGIN_ROOT}/templates/AI_CONTEXT.md.template`) with only the rows for what exists, so Codex, which does
   not load `.claude/rules/`, finds the rules and nobody edits a generated file; write it only on yes.

   When `/setup` is rerun on a project set up by an earlier release, the same plan holds the upgrade steps.
   `generate` refreshes Codex agents that no longer match their Claude file. `explicit_only` adds the Codex policy
   that runs a skill only when asked to each skill converted from a command before 0.24.2; it is found in git
   history (a commit that deleted the command and added the skill), so a shallow clone or uncommitted conversion
   shows none.

   When the root common file is over 150 lines, offer to split it into a router and reference docs, so
   every session loads only what every task needs. Offer it only in a git repository where
   `git status --porcelain -- <file> docs/agents .claude/rules` prints nothing (no uncommitted changes), so the split is the only change
   there and `git checkout -- <file> docs/agents .claude/rules && git clean -fd docs/agents .claude/rules` undoes it. Otherwise (for
   example right after the apply above changed the file) ask the user to commit and rerun `/setup`. The router keeps `## Working routine`, a `## Docs` table (doc, when to read it, how), the rules
   for every change and any `## Doc ownership` table. Show a table of each section and its destination:
   the router, a section of a `docs/agents/<doc>.md` (opening with `Read when:`), or a
   `docs/agents/rules/<name>.md` rule with the `paths:` globs it applies to. Write only on yes: move the
   text without rewording it and create only docs that receive content. Then run
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/agent_files.py" --apply` so Claude loads the new rules and
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docs_check.py" report`, and fix any dead path it lists.

   When the router is missing, still holds the template's placeholders ("Describe the project here.", "Not
   configured"), or the project has no instruction doc besides the router and its pointers, offer
   `/cost-aware-orchestrator:docs-coverage --baseline` to scout the project and propose its first docs. Offer it
   only when `git status --porcelain -- <router> docs/agents .claude/rules` prints nothing; otherwise (as when
   setup just created or changed the router) ask the user to commit and then run it.

6. **OpenRouter** (optional engine): ask whether to enable it; skip on no. Never ask for or
   print the API key, and never store it in the project; only check that the variable is set.
   1. Account: open https://openrouter.ai, sign in, then Settings -> Credits -> add credits.
   2. Ask the yearly allowance in USD, run
      `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/openrouter_budget.py" caps --yearly-usd <N>`
      and show the monthly, weekly and daily caps.
   3. Settings -> Keys -> Create Key: name `cost-aware-orchestrator`, credit limit = the monthly
      cap, reset = monthly.
   4. Guardrails: check Settings for Guardrails/budgets. If present, add a daily budget (the
      daily cap) and a weekly budget (the weekly cap) to that key; if absent, say the plugin
      enforces daily and weekly caps by pausing runs.
   5. Key storage: the user adds `export OPENROUTER_API_KEY="sk-or-v1-..."` to `~/.bashrc`
      (or `~/.zshrc`) themselves, then runs `source` on it or opens a new terminal. Never in
      the project, never pasted into chat. Check with `[ -n "$OPENROUTER_API_KEY" ]` only.
   6. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/openrouter_budget.py" verify`. On
      `matches: false`, show the mismatch and repeat step 3. Then run `... openrouter_budget.py refresh`.
   7. On yes, write `engines.openrouter: true` and `openrouter.budget` (`yearly_usd`,
      `monthly_usd`, `weekly_usd`, `daily_usd`) into the project config.
   8. Optional account credits: ask whether to read the account balance too. On yes, ask for the path
      to a read-only management key file (a key from the OpenRouter account settings; its first line
      that is not blank or a `#` comment is the key). Never open, print or copy the file: check only
      with `[ -r "<path>" ]`, then write `openrouter.management_key_file` (keep `~` as typed) into the
      project config. Run `... openrouter_budget.py refresh` and show the credits line it caches, or the
      `credits_error` if any. Skip on no; without the file nothing changes.

7. **Docs sync**: in a git repository, say that the docs sync Stop hook is on: after each turn
   it blocks once per stale instruction doc, and up to three times for a dead path the change
   caused. Offer `"docs_sync": {"stop_hook": "report"}` (notices only) or `"off"`. Run
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docs_check.py" report` and show its `dead_paths`; for
   older ones (`related: false`) that point at generated or external files, offer
   `docs_sync.allow_missing` globs, or `docs_sync.roots` when the docs cite paths relative to a
   subdirectory. Say that when more changed files than `docs_sync.coverage_hint` (default 10) have no
   doc, the hook suggests `/cost-aware-orchestrator:docs-coverage` once per session. Write only what the
   user confirms.

8. **Git hygiene**: if the project is a git repository and `.gitignore` lacks them, offer
   to add `.claude/engine-state.json` and `.claude/orchestrator/`.

9. Finish with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/engine_state.py" status --check-login` and a
   summary: which engines are ready, whether usage tracking is active for each, and
   which config values are still empty.
