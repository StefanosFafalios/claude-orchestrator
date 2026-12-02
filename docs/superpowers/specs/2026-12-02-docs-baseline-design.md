# Docs baseline mode for the coverage audit design

The plugin is installed in projects that were never written with AI agents in mind: many have no instruction docs,
or only a thin `CLAUDE.md`. `/setup` step 5 then creates `docs/AI_CONTEXT.md` from
`templates/AI_CONTEXT.md.template`, a router whose purpose and conventions are placeholders. The coverage audit finds
gaps in docs that exist; nothing builds the first real set, and nothing trims docs that grew in the wrong shape.

## Intent

A baseline mode of `/cost-aware-orchestrator:docs-coverage` scouts the project, works out which instruction docs it
needs, and proposes creating, enhancing or trimming them, one row per change, written only on the user's yes. Cheap
models then read what they need instead of searching. The first run is lean and evidence-led: the router always,
other docs only where the project gives them material; the normal coverage audit grows the set later.

## Goals

1. **`python3 scripts/docs_check.py coverage --baseline [--months N]`.** The normal evidence plus a `baseline` key in
   `.claude/orchestrator/docs-sync/coverage.json`, and a few summary lines. Deterministic, offline, no state; exit
   codes as today. All lists are labelled candidates, never facts. Only tracked and untracked-not-ignored files count
   (the check's existing universe); `.env*` files and anything the docs check ignores are never read.
   - **`docs`:** every instruction doc that exists (the check's doc set plus `CLAUDE.md` and `AGENTS.md` files), with
     its line count; `router`: the root common file's path, resolved in this order (builder's call): the target of
     the root `CLAUDE.md` `@` pointer, then of the `AGENTS.md` "Read and follow" pointer, when the target exists;
     then `docs/AI_CONTEXT.md` when it exists; else `null`. When the two pointers name different existing files,
     `router_conflict` lists both. `inline`: root `CLAUDE.md`/`AGENTS.md` files that hold instructions instead of a
     pointer. `router_placeholders`: the template's placeholder lines still in the router (`Describe the project
     here.`, `Describe project conventions here.`, `Not configured`).
   - **`packages`:** directories below the root holding a manifest (`package.json`, `pyproject.toml`, `setup.py`,
     `go.mod`, `Cargo.toml`, `pom.xml`, `build.gradle`, `build.gradle.kts`, `Gemfile`, `composer.json`, `*.csproj`,
     `mix.exs`), each with whether it has a nested `AI_CONTEXT.md`. Directories under `node_modules`, `vendor`,
     `dist`, `build` or a dot-directory are skipped.
   - **`commands`:** candidate test, lint, typecheck, build and run commands: `package.json` script names and their
     commands (root and packages), `Makefile` targets, `[tool.pytest*]`, `[tool.ruff]`, `[tool.mypy]` in
     `pyproject.toml`, and `run:` lines in `.github/workflows/*.yml|yaml`. Each with the file it came from.
   - **`layout`:** top-level directories with their file counts, and the five most common file extensions overall.
   - **`repeated`:** paragraphs that appear in two or more instruction docs: blocks separated by blank lines,
     whitespace-normalized, at least 80 characters, outside code fences, leaving out headings, table rows and `@`
     pointer lines before comparing; each with the docs holding it.
2. **The command's `--baseline` mode** (`commands/docs-coverage.md`; argument `[--baseline] [--months N]`). Same
   steps, roles and rules as the normal run, with these differences:
   - **Evidence:** runs `coverage --baseline`.
   - **Scout:** besides grouping commit subjects, the scout reads the `baseline` evidence and the files it names
     (manifests, entry points it finds, the README) and returns a structure summary: components (directory,
     purpose, entry points), conventions it can see in config or consistent code (formatter, lint rules, test
     layout, naming), and the commands confirmed from their files. It never reads `.env*` or secret files.
   - **Proposal, lean:** the router is always a row. With `inline` instruction files or a `router_conflict`, the
     row is "run `/setup` first" and nothing else is proposed for the router (setup owns pointers). Otherwise:
     create it when `router` is `null` (never over an existing file), fill it when placeholders remain (purpose from the README or manifest description, commands from `commands`, the docs table, conventions).
     Other rows only with evidence: `docs/agents/architecture.md` when the scout finds two or more components;
     a recipe in `docs/agents/change-recipes.md` per kind of change with 3 or more commits (the existing rule);
     a rule in `docs/agents/rules/` per convention enforced by tooling or already written in a doc; a nested
     `AI_CONTEXT.md` per package that has none, holding only what differs from the root.
   - **Enhance rows** (builder's call) add evidence-backed content to a doc that exists: a confirmed command the
     router does not name, a component the scout found that `architecture.md` does not cover, a package the docs
     table does not route to. Nothing is added without evidence.
   - **Trim rows** for docs that exist: the router (only the router: 150 lines is its budget) over 150 lines split as `/setup` step 5 splits it (same table,
     same clean-tree condition); each `repeated` paragraph kept in one doc and linked from the others; prose lists
     of enumerable things turned into tables; router guidance not needed on every task moved to a
     `docs/agents/` doc with a docs-table row. A trim never drops a fact: the row names where each moved fact goes.
   - **Writing guard** (builder's call): before writing a row, every file it changes must show nothing in
     `git status --porcelain -- <files>`; a file changed since the evidence was collected is skipped with a note.
     Outside git, the mode proposes only and writes nothing.
   - Building, the done list, verify and the closing table are the normal run's steps 4 to 8, unchanged.
3. **Where it is offered.**
   - `/setup` step 5, after the instruction-file plan is applied: when the router is missing, still holds template
     placeholders, or the project has no doc besides the router and its pointers, offer
     `/cost-aware-orchestrator:docs-coverage --baseline`. Same condition as the split (`git status --porcelain` on
     the router, `docs/agents` and `.claude/rules` prints nothing); otherwise ask the user to commit and run it later.
   - The normal run (no flag): when the router is missing or still holds placeholders, the summary adds one line
     suggesting `--baseline` (builder's call: packages without a nested context are left out, as projects may
     have none on purpose and the line would nag). It computes only those two checks.
   - The router template's working routine names `--baseline` next to the existing coverage line.
4. **Shipped pieces:** `README.md` documents the mode; `docs/agents/architecture.md` (Docs sync) describes the
   baseline evidence; `commands/setup.md` step 5 the offer; `.claude-plugin/plugin.json` goes to 0.25.0.
5. **This repository:** run `--baseline` once; it should propose no creates (the baseline exists) and only the trim
   rows it finds evidence for. Show the table; build only what the user approves, in the same PR.

## Non-goals

- Running automatically, from the hook or headless `/smart-task`.
- A doc per directory, or docs for code that only exists.
- Deep language analysis: manifests and config only; the scout reads code where it needs to.
- New config keys: the thresholds (150 lines, 3 commits, 80 characters) are fixed.

## Anti-goals

- Thin docs nobody keeps current: every created doc meets the normal run's done list.
- A trim that loses a fact or rewrites hand-written guidance without showing where each piece goes.
- Writing before the yes, or overwriting a doc the user edited since the evidence was collected.
- Secrets in evidence, briefs or docs.

## Approaches

- **Explicit mode with its own evidence (chosen):** free, repeatable evidence in `docs_check.py coverage --baseline`,
  judgment in the command; mature projects never pay for a whole-project scout unless they ask.
- **Always on:** every run adds baseline rows; one command, but a whole-project scout on every run.
- **Scout only:** no script changes; costly per run, not repeatable, misses what a script finds for free.

## Left to the builder

- The exact JSON field shapes and summary wording, within a short screen.
- Whether the baseline extractors live in `docs_coverage.py` or a new helper module it imports.
- Manifest edge cases (workspaces, monorepo roots) as long as the listed manifests are found.
- Tests: each extractor on a fixture repository (a doc set with and without a router, placeholders, a package with
  and without a nested context, commands from each source, repeated paragraphs inside and outside code fences,
  `.env` never read); `--baseline` CLI and invalid arguments; the normal run's suggestion line; the command text
  keeps the lean rules, the trim rules and "never drops a fact"; `/setup` names the offer and its conditions; this
  repository's `report` stays clean.
