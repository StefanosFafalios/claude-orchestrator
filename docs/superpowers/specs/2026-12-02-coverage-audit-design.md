# Coverage audit (issue #16, piece 4) design

Pieces 1 to 3 keep existing docs current: the docs check lists what a change made stale, and the router layout
gives every fact one home. Nothing yet finds what no doc covers. This piece adds that audit.

## Intent

Docs drift in two ways. A doc that names changed code goes stale; the docs check already catches that. An area
nobody documented stays undocumented however often it changes, and a list a doc keeps (env vars, CI jobs,
agents) silently misses its new members. Cheaper models pay for both gaps: they search instead of reading.

The audit collects deterministic, free evidence of those gaps, lets a cheap model group recent work into kinds
of change, proposes the smallest home for each gap, and writes only what the user approves. Every new doc is
wired into the docs check so it stays current. It ships to plugin users as a command; this repository runs it
first.

## Goals

1. **`python3 scripts/docs_check.py coverage [--months N]`** (default 6; `N` a positive integer, otherwise exit
   2). Deterministic, offline, no state. It writes the full evidence as JSON to
   `.claude/orchestrator/docs-sync/coverage.json` (the folder already ignores itself) and prints a compact text
   summary: the base, the commit count, each evidence list's size with its first entries, and the file's path.
   Exit 0, or 2 on invalid config or `--months`. Outside a git repository it prints that it was skipped and
   exits 0. The evidence:
   - **Base:** `git rev-list -1 --before=<N months ago> HEAD`; when that is empty (a younger repository), git's
     empty tree, so the root commit's own files count as changed inside the window; the same when the
     repository has no commit. The summary says which.
   - **Uncovered code:** `check(root, base)["uncovered"]`, the existing "changed code no doc covers" list, now
     taken since the base.
   - **Churn:** for every directory of a changed file, the number of commits since the base that touched it;
     sorted by count. The summary shows the directories that hold uncovered files, busiest first.
   - **Commit subjects:** `git log --format=%s <base>..HEAD`, for the classification step.
   - **List candidates** (heuristics, labelled as candidates, never as facts). Each is a name the code
     defines or reads that no doc in the reference set (the doc set plus `README.md` and `ref_docs`) names:
     - env vars: `getenv("X")`, `os.environ["X"]`, `os.environ.get("X")`, `process.env.X`,
       `process.env["X"]`, and shell `${X}` in tracked `*.sh` files (built-in shell variables such as `HOME`,
       `PATH`, `PWD` excluded);
     - CI jobs: the keys under `jobs:` in `.github/workflows/*.yml|*.yaml`;
     - compose services: the keys under `services:` in `compose*.yml|yaml` and `docker-compose*.yml|yaml`;
     - configured lists, new config key `docs_sync.lists`: a list of
       `{"files": "<glob>", "pattern": "<regex with one group>", "docs": ["<doc>", ...]}`. Every name the
       pattern captures in the files matching `files` (the file's stem when `pattern` is absent) must be
       named in one of `docs` (the reference set when absent). This covers enums, registries and test files.
     YAML keys are read with a small indentation-based parser (no YAML library): the keys one level under the
     `jobs:` or `services:` line. A name counts as named when it appears in a reference doc as a whole word,
     case-sensitive. `files` globs use the check's existing matcher (`*` matches `/`). A `pattern` that does
     not compile or has other than one group, or an entry with unknown keys or non-string values, exits 2; a
     `docs` entry that does not exist reads as empty, so its names are all candidates.
   - **Stale `Written from` lists:** for each doc with a `Written from` line, every directory the line names
     (a token ending in `/`, or the parent of a named file) and every file added to that directory since the
     doc's last commit (`git log -1 -- <doc>`, the base when the doc has none) that the doc does not name by
     path or file name. Renames count as additions (`--no-renames`); only committed files count.
   - **A repository with no commit** uses the empty tree, so every file is uncovered; the summary shows only
     counts and the first entries, the file holds the rest.
2. **`Stop` hook coverage notice.** New config key `docs_sync.coverage_hint` (non-negative integer, default 10).
   When the working tree's `uncovered` list (what the hook already computes) is longer than it, the hook adds
   one notice line once per session: `N changed files no doc covers; consider
   /cost-aware-orchestrator:docs-coverage.` The count is the working tree's (changes since `HEAD`), as the
   issue specifies; the accumulated view is the command's job. It never blocks, in either mode: it rides along
   with a block's `systemMessage` when one is returned, and is the whole `systemMessage` otherwise. A
   `coverage_noticed` flag in the session state records it as shown either way. `0` turns the notice off.
3. **`/cost-aware-orchestrator:docs-coverage [--months N]`**, a plugin command, `commands/docs-coverage.md`,
   packaged like `docs-sync.md` (every engine and session gets the same procedure). "Row" means the session's
   routing row (`scout=`, `docs=`, `implement=`):
   1. **Evidence:** run `docs_check.py coverage` and read the JSON file.
   2. **Classify (the scout row):** the scout groups the commit subjects into kinds of change (new endpoint,
      env var, CI job, migration, integration, ...). A kind with 3 or more commits and no matching recipe in
      `docs/agents/change-recipes.md` is a missing recipe.
   3. **Propose, then wait:** one table row per gap: gap, evidence (commit count, uncovered files, missing
      list entries), home (table row, section, new doc, nested `AI_CONTEXT.md`, recipe, or none) and reason.
      Nothing is written without the user's yes; the user may approve some rows. Headless `/smart-task`
      never runs the command, and the command says so.
   4. **Smallest home, in order:** a row in an existing table; a section in an existing doc whose `Read when`
      already covers the question; a new `docs/agents/` doc only when it answers a `Read when` no doc covers,
      has enough stable material for two sections or a table of about five rows, and the area changes often
      enough to maintain. A new package gets a nested `AI_CONTEXT.md`. Code does not get a doc just because it
      exists. Every rejected gap keeps its reason in the table.
   5. **Build (routed by tier):** dump the facts mechanically first (symbols and docstrings, the readers of
      each enum or registry, imports between packages) with `grep` or the language's own tools. New rows and
      sections go to `doc-updater` (the `docs=` row); a new doc or recipe goes to the implementer on the
      standard row. Doc conventions: an H1, then `Written from <exact files>`, then `Read when: <trigger>`;
      `## ` sections that stand alone; tables for anything enumerable, prose only for order, invariants and
      reasons; paths and symbols in backticks; each fact in exactly one doc; counts from the code; how to run
      something belongs in the router's routine or a recipe.
   6. **Done:** a new doc has its row in the router's docs table; ownership rows for the changes that make it
      stale (`AD` where only adding or removing files matters, `M` where it describes a file's content),
      unless its `Written from` line already covers them; `roots` and `allow_missing` entries when it cites
      paths relative to a new directory or generated paths; a `Read:` line in every recipe whose change
      touches its area. An approved recipe gets the four closing steps every recipe has.
   7. **Verify:** `docs_check.py report` shows no dead paths; for each new doc, a one-line edit to one of its
      source files makes `report` list that doc (the edit is then reverted); rerunning `coverage` leaves only
      the rejected gaps.
4. **Where it is suggested:** the hook notice; the router's working routine (this repository's and
   `templates/AI_CONTEXT.md.template`) gets one line: after adding a package or integration, run the coverage
   audit; the release recipe gets a step that runs it before a release.
5. **Shipped pieces:** `templates/orchestrator.config.json` gains `coverage_hint` and `lists` (empty);
   `/setup`'s docs-sync text mentions the notice; `README.md` documents the command, the two keys and the
   notice; `docs/agents/architecture.md` (Docs sync) describes the coverage mode; `.claude-plugin/plugin.json`
   goes to 0.24.0.
6. **This repository:** run the audit once over 6 months (all history: the repository is younger), show the
   gap table, build the approved gaps, and list every rejected gap with its reason in the PR. Same branch and
   PR as the code; the plan stops at the gap table for the user's yes.

## Non-goals

- A script that writes docs or decides homes: placing a fact is judgment, so the session proposes it.
- Parsing YAML fully, or languages beyond the listed env var patterns. New patterns can be added later.
- Running the audit automatically: the hook only suggests it.
- Ranking gaps by a score: the table shows the evidence and the user decides.

## Anti-goals

- A candidate presented as a fact: every extractor result is labelled a candidate in the JSON and the table.
- A doc nobody keeps current: a new doc without its ownership rows, docs-table row and `Read:` lines is not done.
- A notice that nags: at most once per session, never blocking, off at `0`.
- Writing before the yes, in any engine or headless run.

## Approaches

- **Evidence in `docs_check.py`, judgment in a command (chosen):** reuses the check's doc set, ownership,
  ignore lists and git helpers; free and repeatable; the model only classifies and proposes.
- **A separate `docs_coverage.py` with its own CLI:** rejected as the entry point; it would duplicate the
  config and doc-set handling. The code may still live in a helper module that `docs_check.py coverage` calls.
- **A model-only audit (the scout reads the repository):** rejected; costly on every run, not repeatable, and
  it misses list members a regex finds for free.

## Left to the builder

- The JSON's exact field names (one key per evidence list, plus `base`, `base_kind`, `months`, `commits`) and
  the summary's wording, within a short screen.
- Whether the extractors live in `docs_check.py` or a helper module it imports.
- Which built-in shell variables to exclude, and how the directory of a changed file is counted (its parent
  directory).
- Tests: base selection (old commit, young repository, no commit); each extractor on a fixture repository,
  including a name a doc already names; `lists` with and without `pattern`; the `Written from` check; invalid
  `--months`, `coverage_hint` and `lists`; the hook notice (over, at, under the hint, once per session, with a
  block, at `0`); the command text keeps its steps (wait for yes, smallest home, done list, verify, headless
  never); this repository's `report` stays clean.
