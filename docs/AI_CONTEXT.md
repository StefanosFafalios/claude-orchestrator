# Shared AI Context

This is the canonical source of project knowledge and conventions for all agents
(Claude Code, Codex and others). Read it before making changes. Keep shared guidance
here or in the docs it routes to; keep `CLAUDE.md` and `AGENTS.md` focused on their respective tools. Every
session loads this file, so it holds only what every task needs; reference material lives in `docs/agents/`. Update this
document when repository behavior or workflows change. Source code determines
implemented behavior; flag stale documentation rather than treating it as a requirement.

## Purpose

`cost-aware-orchestrator` is a reusable Claude Code plugin. It routes work to the
cheapest sufficient model/effort across three engines (Claude, Codex and the optional
OpenRouter), falls back between them on usage limits through resumable handoffs, and
picks reviewers by capability: the cheapest model in the tier's review row that is at
least as capable as the implementer (within 4 points when the row has none stronger) and
never the exact same model. Top models (Fable, GPT-6.3-astra) appear only in supercritical rows, as fallbacks behind Opus;
Fable runs only on OpenRouter (the Claude subscription silently swaps it for another model, so
the dispatch guard denies Agent calls naming a model with no `claude` engine name). It must work in any project: no repository-specific paths, commands,
model names or credentials are hard-coded. Per-project settings live in the consuming
project's `.claude/orchestrator.config.json`.

## Working routine

1. Name the areas the task touches (scripts, hooks, agents, commands, the workflow, routing config).
2. Read the matching recipe in `docs/agents/change-recipes.md` and the doc sections its `Read:` line names.
3. Read the rules in `docs/agents/rules/` whose `paths:` match the files you change (Claude loads them
   automatically; Codex and OpenRouter get them in their briefs).
4. Implement, with an offline test for every behavior change.
5. Run the verification commands below.
6. Run `python3 scripts/docs_check.py report` and fix or verify every doc it lists.
7. When the owner asks for a commit, commit the code and its docs together.

After adding a package or integration, run `/cost-aware-orchestrator:docs-coverage` to find what no doc covers.

## Docs

| Doc | Read when | How |
|---|---|---|
| This file | every session | whole |
| `docs/agents/architecture.md` | changing or explaining scripts, hooks, agents or the workflow | by section |
| `docs/agents/change-recipes.md` | starting any change | the matching recipe |
| `docs/agents/rules/` | editing files their `paths:` match | loaded for you; read the match otherwise |
| `skills/cost-aware-orchestration/references/routing-policy.md` | changing routing behavior | by section |
| `README.md` | user-visible behavior, config keys or commands change | by heading |

## Agent files

Claude and Codex share one copy of each; edit it where this table says.

| Where | What | Edit |
|---|---|---|
| `docs/agents/rules/*.md` | rules for the files their `paths:` globs match; `.claude/rules/` links here | here |
| `.agents/skills/*/SKILL.md` | this repo's own skills; `.claude/skills/` links here | here |

## Coding standards

- Python 3.11+ is the target; code stays compatible with 3.8+ because hooks run on
  whatever `python3` the user has. Standard library only. Four-space indent,
  snake_case, module docstrings, `from __future__ import annotations`.
- JavaScript only in `workflows/`; no dependencies, no TypeScript syntax.
- No new dependencies. Prefer deletion over addition, the standard library over custom
  code, and the smallest diff that solves the problem.
- Match surrounding code: naming, comment density, idiom. Comments explain *why*.
- Fail explicitly: invalid config exits 2 with a clear message; never swallow errors
  that could lose data.
- Validate anything interpolated into shell commands (task ids, paths) and quote it.
- Never persist or hand off secrets: route text through `engine_state.redact`.
- Every behavior change ships with an offline test; `docs/agents/rules/tests.md` says how.

## Verification

```bash
python3 -m pytest -q      # offline suite (workflow tests need node)
ruff check .
shellcheck scripts/*.sh   # when installed
```

Smoke-test the plugin with `claude --plugin-dir /path/to/this/repo` in a scratch project.

## Commits and pull requests

These rules apply to every agent.

- Commit, push or open PRs only when the owner asks.
- Development happens on `dev`: each feature branch is merged into `dev` by a pull request. `main`
  receives `dev` only when the owner says to release.
- One logical change per commit; imperative subject of 72 characters or fewer, a body
  explaining why when it is not obvious. Reference the GitHub issue when one exists
  (`Refs #N` for partial work, `Closes #N` when resolved).
- **No agent attribution**: commit messages and pull requests carry no
  `Co-Authored-By` trailer for an AI agent and no "Generated with" line.
- Run the verification commands before committing; do not commit failing tests.
- Never commit secrets, `.env` files, or runtime state (`.claude/engine-state.json`,
  `.claude/orchestrator/`).
- Never force-push, rewrite published history or bypass hooks (`--no-verify`) unless
  the owner explicitly asks.
- Bump `version` in `.claude-plugin/plugin.json` for user-visible plugin changes.

## Keeping docs current

- A code change and the doc update it needs ship together; code whose docs are stale is not
  ready for review.
- Edit the sentence or table row that went stale. No dated notes, change history or TODOs: a
  fact is either written down or removed.
- Derive counts and lists (files, enum members, config keys, tests) from the code again; never
  adjust them from memory.
- A doc found stale while working on a task is fixed in that task's change, whoever made it stale.
- When a file is added, moved, renamed or deleted, fix every doc that names it in the same change.
- Never touch a doc only to silence the docs check; when a listed doc needs nothing, say
  "verified unchanged".

## Doc ownership

Read by `scripts/docs_check.py`: a change matching a row makes the listed docs due for review (`AD`: only when a
matching file is added, deleted or renamed; `M`: any change). Keep it to what each doc actually describes.

| Change | On | Docs |
|---|---|---|
| `scripts/*.py` | AD | `docs/agents/architecture.md` |
| `hooks/*` | M | `docs/agents/architecture.md`, `README.md` |
| `workflows/smart-task.js` | M | `docs/agents/architecture.md`, `commands/smart-task.md` |
| `agents/*.md` | AD | `README.md` |
| `templates/orchestrator.config.json` | M | `README.md`, `skills/cost-aware-orchestration/references/routing-policy.md` |

## Orchestrated-work standards

`skills/cost-aware-orchestration/references/coding-standards.md` is the subset of these
rules the plugin hands to every engine in consuming projects. Keep the two consistent.

## Claude Code-specific behavior

This repository *is* a Claude Code plugin. To try local changes, run
`claude --plugin-dir .` from a scratch project rather than installing from the
marketplace.

## Codex-specific behavior

Use Codex tools for repository work. Claude Code skills, hooks, agents and workflows
in this repository are product code you edit; Codex does not need Claude Code's skill
discovery to work on them. When a handoff from `.claude/orchestrator/handoffs/` is
your input, do only its "Remaining work" and nothing listed under "Do not redo".
