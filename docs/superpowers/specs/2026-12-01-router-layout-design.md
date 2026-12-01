# `AI_CONTEXT.md` as a router, change recipes and this repository's trim (issue #16, piece 3b) design

Piece 3a (PR #19) delivered path-scoped rules, shared skills and generated Codex agents to every engine. This
piece makes the shared instruction file short and points it at the rest.

## Intent

`docs/AI_CONTEXT.md` (or a project's chosen common file) is loaded by every engine in every session through the
`CLAUDE.md` and `AGENTS.md` pointers. Everything in it is paid for on every turn, by every model, whether the
task needs it or not. Most of it is reference material that only some tasks need. Cheaper models also start
work by guessing which files a kind of change touches, and they miss some.

The router keeps what every task needs, names where everything else lives and when to read it, and change
recipes give each common kind of change its file checklist. Ship this layout to plugin users; this repository
uses it first.

## Goals

1. **Router shape** for the common file, at most about 150 lines:
   - purpose (short);
   - a working routine: name the scopes, read the matching change recipe and the sections it names,
     implement, lint and test, run `docs_check.py report`, commit code and docs together;
   - a docs table, one row per doc: the doc, when to read it, and how (whole, by section, or by searching a
     term);
   - the rules that apply to every change (coding standards, verification, commits, keeping docs current);
   - `## Doc ownership` (stays here; `docs_check.py` reads it from any doc in its set).
2. **Reference docs** in `docs/agents/`, read on demand. Each opens with an H1, a `Read when: <trigger>` line
   and, when it describes specific files' content, a `Written from <files>` line. `## ` sections make sense
   when read alone. Tables for anything enumerable; each fact in exactly one doc.
3. **Change recipes** in `docs/agents/change-recipes.md`: `## N. <change kind> (<scopes, in order>)`, a
   `Read:` line naming doc sections, then an ordered file checklist. Every recipe ends with the same four
   steps: lint, the named tests, the docs check, a commit that includes the docs.
4. **Shipped to plugin users:**
   - `templates/AI_CONTEXT.md.template` becomes a router skeleton (purpose, working routine, docs table with
     the rows that exist, commands with the existing `{{test}}`, `{{lint}}`, `{{typecheck}}` fields, keeping
     docs current). `sync_instructions.py` behavior and defaults are unchanged.
   - `/setup` step 5: when the common file is over about 150 lines, offer a split. The session proposes a
     table (each section of the file → stays in the router, a `docs/agents/<doc>.md` section, or a
     `docs/agents/rules/<name>.md` rule with its `paths:`), writes only on yes, moves text without rewording
     it, then runs `agent_files.py` (so new rules get their `.claude/rules` links) and `docs_check.py report`.
     It offers the split only when the file has no uncommitted changes, so `git diff` shows the result and
     `git checkout` undoes it; otherwise it asks the user to commit first.
   - The scout returns the matching recipe's checklist from `docs/agents/change-recipes.md` when one fits
     the task.
   - `doc-updater`: a renamed heading in `docs/agents/` is renamed in every `Read:` line that cites it.
5. **This repository** (the first user of the layout):
   - `docs/AI_CONTEXT.md` becomes the router (target about 120 lines).
   - `docs/agents/architecture.md` takes the repository map, the per-script descriptions, the prompt hook and
     dispatch guard facts, the capability map notes (the `sonar` placeholder scores) and the instruction
     synchroniser section.
   - Path-only constraints become rules in `docs/agents/rules/`:

     | Rule | `paths:` | Content (from today's `AI_CONTEXT.md`) |
     |---|---|---|
     | `plugin-files.md` | `commands/**`, `agents/**`, `hooks/**`, `skills/**`, `workflows/**` | `${CLAUDE_PLUGIN_ROOT}` only; nothing repository-specific hard-coded |
     | `hooks.md` | `hooks/**` | under the 5 s timeout, no `claude`/`codex`/network, degrade to a notice; `additionalContext` nesting; dispatch guard emits only `deny`; `Stop` output shape |
     | `workflows.md` | `workflows/**` | plain JavaScript, no filesystem/process/`import()`/`Date.now()`/`Math.random()`, `bash()` agent, `args` |
     | `wrappers.md` | `scripts/*.sh`, `scripts/orchestrate.py`, `scripts/openrouter_run.py`, `workflows/**` | Bash style; exit codes 42/43/44 and what never triggers a fallback |
     | `agents.md` | `agents/*.md` | the shared `## Reporting` block stays identical across agents |
     | `tests.md` | `tests/**` | isolate usage sources (`usage_files` fixture), OpenRouter cache env vars, no network, fake CLIs, no real `~/.claude` or `~/.codex` |

   - `docs/agents/change-recipes.md` with recipes for: add or change a script; add or change a hook; add or
     change an agent; add or change a command; change routing rows or the capability map; add a config key;
     release.
   - Doc ownership rows move with the content: `scripts/*.py` AD → `docs/agents/architecture.md`;
     `hooks/*` M → `docs/agents/architecture.md`, `README.md`; `workflows/smart-task.js` M →
     `docs/agents/architecture.md`, `commands/smart-task.md`; `templates/orchestrator.config.json` M →
     `README.md`. The router's docs table has a row for `README.md` (read when: user-visible behavior, config
     keys or commands change; how: by heading).
   - Run `agent_files.py --apply`: `.claude/rules/*` links to the new rules, and `review-models` moves to
     `.agents/skills/review-models/` behind a `.claude/skills/review-models` link. Paths that name
     `.claude/skills/review-models/` keep working through the link and stay as they are.
   - `docs_check.py report` is clean afterwards.
6. `docs_check.py` already includes `docs/agents/rules/*.md` in its doc set (`fnmatch`'s `*` matches `/`
   in `docs/agents/*.md`); a test pins it, with no code change.
7. Bump `version` in `.claude-plugin/plugin.json` to 0.23.0 (template, `/setup`, scout and `doc-updater`
   change for users).

## Non-goals

- **The README.** It is for people installing the plugin, is not loaded into any session, and `docs_check`
  already reports it without editing it. It gets a row in the router's docs table and no restructuring. A
  later piece can trim its sections that repeat `routing-policy.md`.
- **The shipped policy skill** (`skills/cost-aware-orchestration/`). It already has a router shape (a body
  plus references read on demand), and changing its text changes routing behavior for every user, which
  needs a behavior check, not a docs check. Trimming its overlap with the prompt hook's injected policy is a
  separate piece.
- The coverage audit (piece 4) and its gap-driven new docs and recipes.
- A deterministic check that `Read:` lines cite existing headings (the `doc-updater` rule covers it now).
- A script that splits a consumer's file: which section goes where is judgment, so the session proposes it.

## Anti-goals

- Lost or reworded rules: every sentence of today's `AI_CONTEXT.md` lands in exactly one place (router,
  `architecture.md`, a rule or a recipe), moved verbatim unless the sentence was itself stale.
- A rule nobody loads: each rule needs its `.claude/rules` link in this repository.
- Empty placeholder docs in consumer projects.

## Approaches

- **Router plus `docs/agents/` (chosen):** what the issue specifies; the pointer files and existing projects
  need no migration, and 3a already delivers rules and nested contexts to every engine.
- **A separate router file:** rejected; whatever must load every session must be the file the pointers
  resolve to, or it is not loaded.
- **Splitting by a script:** rejected for the consumer offer (judgment work); used only where it is
  deterministic (`agent_files.py`, `docs_check.py`).

## Left to the builder

- Exact router wording, the docs table rows and the recipes' checklists, derived from the code.
- Whether a fact sits in `architecture.md` or a rule when both fit: a rule when it constrains editing
  specific paths, `architecture.md` when it explains how parts fit.
- Tests: the template renders (fields filled, router sections present), the scout and setup texts carry the
  new steps, the doc set includes rules, this repository's report is clean.
