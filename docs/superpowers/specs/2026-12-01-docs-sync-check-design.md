# Docs sync check and Stop hook design (issue #16, piece 1)

Piece 1 of 4 for issue #16. Later pieces: (2) the docs pass uses the report, doc rules in the
shipped standards, `/docs-sync` and setup; (3) rules for every engine and the `AI_CONTEXT.md`
router layout; (4) the coverage audit. This piece ships the deterministic check and the Stop hook
that enforces it.

## Intent

Instruction docs go stale silently: a moved file leaves a dead path, a changed module leaves a
paragraph describing the old behavior. Every later session and every engine then pays to work
around them. The owner wants a free, deterministic check that names exactly which docs a change
made stale, and a Stop hook, on by default for every plugin user, that makes the session deal with
them before it ends a turn. Cheap models do the edits (piece 2 wires the docs pass; here the block
message already points at `doc-updater`).

## Goals

- `scripts/docs_check.py`: one deterministic pass over the working tree that reports changed code,
  docs already modified, docs to review (with why), dead paths, and changed code no doc covers.
- A Stop hook, `block` by default, that blocks a turn on dead paths and, once per doc per session,
  on docs to review.
- Ownership declared once, in tracked text every engine can read.
- No false dead paths on a fresh clone; no locked sessions; fast on large repositories.

## Non-goals

- Editing any doc (the check reports; models edit).
- Calling a model, the network, `claude` or `codex`.
- The docs-pass integration, `/docs-sync`, setup changes, rule delivery and the coverage audit
  (pieces 2 to 4). The coverage notice line in the hook waits for piece 4's command.
- Checking code that arrived as commits from the hook; `--since` covers that by hand.

## Anti-goals

- A hook that loops or locks a session, or nags about the same doc every turn.
- Noticeable delay at the end of every turn.
- False blocks: gitignored or generated paths reported dead, generic file names matched everywhere.
- Projects without instruction docs, without git, or with a broken config being blocked at all.

## Approaches (settled with the owner)

1. **Which changes count:** the working tree against `HEAD` plus untracked files (chosen). A
   session that inherits a dirty tree gets one nudge per doc; stale docs never drop out of view.
   Rejected: only this session's edits via a SessionStart hash snapshot (unsynced edits from the
   previous session would vanish for good, and a third hook runs at every session start).
2. **Where the code lives** (Claude's call): `scripts/docs_check.py` holds all logic and the CLI; a
   thin `hooks/scripts/docs_sync_stop.py` imports it and adds the session state and the block
   message, like the existing hooks import from `scripts/`. Rejected: the script registered
   directly as the hook (mixes hook-only concerns into the CLI); Bash (breaks the plugin's
   Python-for-logic convention, Windows path issues).
3. **How it blocks** (Claude's call): Stop hook JSON `{"decision": "block", "reason": ...}`;
   `report` mode and degraded errors print `{"systemMessage": ...}` and never block.

## `docs_check.py`

```
docs_check.py report [--since <ref>]
```

Prints one JSON object:

```json
{"base": "HEAD", "changed_code": ["..."], "docs_modified": ["..."],
 "docs_to_review": [{"doc": "...", "path": "...", "why": "names|owns"}],
 "dead_paths": [{"doc": "...", "path": "...", "related": true}], "uncovered": ["..."]}
```

Exit 0, or 1 when `dead_paths` is non-empty. Exit 2 for an invalid config or a `--since` that is
not a commit (`git rev-parse --verify --quiet <ref>^{commit}`). Not a git repository, or no git:
exit 0 with all lists empty and `"skipped": "<reason>"`. It never keeps state. The module also
exposes `check(root, base="HEAD", config=None) -> dict` for the hook.

### Doc set and reference set

- **Doc set** (checked for dead paths, can be "to review"): every `AI_CONTEXT.md`, `CLAUDE.md` and
  `AGENTS.md` at any depth; `docs/agents/**/*.md`; `.claude/skills/**/SKILL.md`;
  `.claude/agents/*.md`; plus `docs_sync.docs` globs from config. When `.claude-plugin/plugin.json`
  exists (the project is a Claude Code plugin), also `skills/**/SKILL.md`, `agents/*.md` and
  `commands/*.md`, matching `doc-updater`'s existing scope for plugin projects.
- **Reference set** (can be "to review" by naming, never checked for dead paths, never
  auto-edited): the doc set plus the root `README.md` and `docs_sync.ref_docs` globs.
- Only tracked or untracked-not-ignored files count (from `git ls-files`), so vendored or
  gitignored copies are never scanned.

### Changed set

`git diff --name-status -M <base>` plus `git ls-files --others --exclude-standard` (status `A`). A
rename or copy contributes both paths (old as `D`, new as `A`). Split:

- `docs_modified`: changed files in the reference set.
- `changed_code`: everything else, minus `docs_sync.ignore` globs. Default ignore: `*.md` outside
  the reference set, `CHANGELOG*`, `*.lock`, `package-lock.json`, `.claude/orchestrator/**`.
  Markdown outside the reference set is not code; a doc citing a moved one is still caught as a
  dead path.

### Docs to review

For each changed code file, candidates are: the full path; every trailing suffix with two or more
segments; the basename and the basename without extension, unless generic. Default generic names
(`docs_sync.generic_basenames` replaces the list): `__init__`, `__main__`, `index`, `main`,
`utils`, `util`, `helpers`, `common`, `types`, `constants`, `config`, `settings`, `models`,
`README`, `setup`, `conftest`, `test`. A reference-set file **names** the code file when it
contains a candidate bounded on both sides by a non-identifier character (`[^A-Za-z0-9_]`, with
`.`, `/` and `-` counting as identifier characters for the left boundary so `ascripts/a.py` does
not match `scripts/a.py`).

A reference-set file **owns** the code file when an ownership rule matches it:

- **Ownership table** (Claude's call: the table lives in tracked text, not in config, because
  `.claude/orchestrator.config.json` is often gitignored, as in this repository, and ownership is
  project knowledge every engine and person should see). Any doc-set file may contain a section
  headed `## Doc ownership` with a markdown table whose rows are
  `` | `<glob>` | `AD` | `<doc>`, `<doc>` | `` with exactly one of `AD` or `M` in the second column. Globs use `fnmatch` semantics on the
  repo-relative path (`*` crosses `/`). `AD` fires when a matching file is added, deleted or
  renamed; `M` fires on any change. Rows that do not parse are reported once in the result as
  `"warnings"` and skipped.
- **`Written from` lines**: a line in a doc-set file starting with `Written from` followed by
  backticked paths makes that file own those paths with `M`. A path ending in `/` covers the
  directory.

A doc already in `docs_modified` counts as addressed and is not listed. Each listed entry keeps the
first reason found per doc and path; the list is sorted by doc.

### Dead paths

From each doc-set file, collect backticked tokens and markdown link targets. Keep a token only if
it is built from `[A-Za-z0-9_./-]`, contains a `/`, and ends in `/` or in an extension
(`\.[A-Za-z0-9]{1,8}$`). Skip tokens containing `*`, `<`, `>`, `{`, `}`, `...`, a space, `$`,
`http`, `#`, `(` or `@`, and tokens starting with `~` or `/` (absolute or home paths are
machine-specific). Strip a leading `./`. A token is fine when:

1. it exists relative to the project root, or relative to a `docs_sync.roots` directory, or
   relative to the citing doc's own directory (for nested `AI_CONTEXT.md`);
2. it is a path suffix of a tracked file (index built lazily, only when step 1 fails);
3. `git check-ignore -q` says the path is ignored (generated and runtime paths such as
   `.claude/orchestrator/` are fine on a fresh clone), batched into one `git check-ignore --stdin`
   call; or
4. it matches a `docs_sync.allow_missing` glob.

### Uncovered code

`uncovered`: changed code files with no "names" match and no ownership match (any rule whose glob
matches, whatever its status), minus `docs_sync.uncovered_ignore` globs (default: `tests/**`,
`test/**`, `**/test_*`, `**/*_test.*`, `**/*.spec.*`, `**/migrations/**`, `*.lock`,
`package-lock.json`). Information only.

### Config (`docs_sync` in `.claude/orchestrator.config.json`, defaults in the template)

| Key | Type | Default |
|---|---|---|
| `stop_hook` | `"block"`, `"report"`, `"off"` | `"block"` |
| `docs`, `ref_docs`, `roots`, `allow_missing`, `ignore`, `uncovered_ignore` | list of strings | as above (`docs`, `ref_docs`, `roots`, `allow_missing` empty) |
| `generic_basenames` | list of strings | as above |

Invalid types or values raise `ConfigError` (CLI exit 2; the hook degrades to a notice).

## The Stop hook

Registered in `hooks/hooks.json` under `Stop`, command
`python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/docs_sync_stop.py"`, timeout 10.

1. Read stdin JSON; take `session_id` (must match `^[A-Za-z0-9_-]{1,128}$`, else no state is kept
   and docs to review never block) and the project root (`CLAUDE_PROJECT_DIR`, else `cwd`).
2. `stop_hook == "off"`, the plugin's existing top-level master switch `automatic: false` (the dispatch guard already honors it), no git, not a repository, or an empty doc set:
   exit 0 with no output.
3. Run `check(root)`. Any exception or `ConfigError`: print a `systemMessage` notice
   (`[cost-aware-orchestrator] docs check skipped: <reason>`) and exit 0.
4. `report` mode: when there is anything to show, one `systemMessage` line with the counts; never
   blocks.
5. `block` mode, state file `.claude/orchestrator/docs-sync/<session_id>.json`
   (`{"seen_docs": [...], "dead": {"<doc>|<path>": count}, "dead_noticed": false}`):
   - **Which dead paths block** (settled with the owner): only change-related ones, where the citing
     doc is in the changed set, or the dead path matches a path this change deleted or renamed (the
     old side of a rename, or a `D`), compared by full path or path suffix. Other dead paths (old
     breaks in untouched docs, intentional external paths) never block: they are listed in
     `--report` and shown as one `systemMessage` line, once per session (`"dead_noticed": true` in
     the state). The `report` JSON marks each dead path with `"related": true|false`.
   - **Change-related dead paths first.** Entries with a count below 3 block: increment their counts and block
     with a message listing `  <doc>  <-  dead path <path>`. An entry that reaches 3 stays silent for
     the rest of the session; the message on the third block says the hook will stop blocking on
     those paths so the user can take over. A dead path that disappears is dropped from the state.
   - **Docs to review** only when nothing blocked on dead paths: docs not in `seen_docs` block once;
     they are added to `seen_docs`. Message:
     "Docs sync required: the changed code is described in these docs. Have the `doc-updater`
     agent update what the change made stale, then state which docs were updated and which were
     verified unchanged. This list blocks once." followed by `  <doc>  <-  names|owns <path>`.
   - At most 20 lines are listed, then `  (+N more)`.
   - State files older than 7 days are deleted when the state is written.
6. `stop_hook_active` is not used: the once-per-doc and three-strikes rules already stop loops.
7. Output shape: Stop takes `decision` and `reason` at the top level of the JSON (not inside
   `hookSpecificOutput`, which is for `PreToolUse` and `UserPromptSubmit`); `systemMessage` is the
   common field every hook may print. Nothing else is printed, so normal stops stay silent.
8. Throttling is only the once-per-doc rule and the three-strikes rule; an inherited dirty tree
   is nudged once per doc per session by design (approach 1).

Performance budget: under 1 second on a 10,000-file repository with a clean tree; git is called at
most four times (diff, untracked, ls-files, check-ignore), the suffix index is built only when a
token is not found directly.

## This repository

- Add a `## Doc ownership` table to `docs/AI_CONTEXT.md` with the rows the code supports today (for
  example `scripts/*.py` AD → `docs/AI_CONTEXT.md`; `hooks/**` M → `docs/AI_CONTEXT.md`,
  `README.md`; `agents/*.md` AD → `README.md`; `templates/orchestrator.config.json` M →
  `README.md`), derived from what those docs actually describe.
- `docs_check.py report` exits 0 on the branch before merge (fix any dead paths it finds).
- The hook runs here in the default `block` mode; AI_CONTEXT describes the check and the hook.
- Plugin version bump (user-visible: a new hook on by default).

## Constraints

- Standard library only; Python 3.8-compatible; `from __future__ import annotations`.
- Hooks: no network, no `claude`/`codex`, degrade to a notice, never fail the stop.
- Offline tests only, with real temporary git repositories; never Fable.
- Paths and ids validated before they reach a file name or a shell.

## Left to the builder

- The rows of this repository's ownership table, derived from what each doc describes.

- Function boundaries inside `docs_check.py`, test layout, the exact notice wording.
- How `--name-status -M` output is parsed and how globs are pre-compiled.
