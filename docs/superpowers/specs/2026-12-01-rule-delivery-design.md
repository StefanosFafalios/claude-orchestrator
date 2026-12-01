# Rules, skills, commands and agents reach every engine (issue #16, piece 3a) design

Short design. Piece 3 ships as two PRs: 3a (this one) shares rules, skills, commands and agents with every
engine; 3b makes `AI_CONTEXT.md` a router and trims this repository's docs.

## Intent

Project knowledge written once should reach whichever engine works on the code: Claude, Codex or OpenRouter
(which runs through Codex). Today a project's rules, skills, commands and agents live under `.claude/`,
where only Claude sees them. Each kind gets one source in an agent-agnostic or shared place, and every
engine reads it natively where it can and through its brief where it cannot.

## Goals

- **Rules** (`docs/agents/rules/<name>.md`, `paths:` frontmatter): Claude loads a matching rule natively;
  Codex and OpenRouter briefs and handoffs carry the matching rules and nested `AI_CONTEXT.md` files; the
  scout names them in its triage.
- **Skills** (`.agents/skills/<name>/SKILL.md`): both engines load them natively.
- **Commands**: a project's `.claude/commands/<name>.md` becomes the skill `.agents/skills/<name>/`, so
  Claude keeps `/<name>` and Codex runs it as `$<name>`.
- **Agents**: `.claude/agents/<name>.md` stays the source; `.codex/agents/<name>.toml` is generated from it
  and the docs check flags a generated file that no longer matches its source.

## Non-goals

- A `PreToolUse` hook for rules (rejected below).
- Rewriting Claude-only syntax inside moved commands or skills (reported, not changed).
- Mapping Claude model names to Codex models.
- Nested `.claude/` folders below the project root; a fallback for checkouts without symlinks.
- The plugin's own `agents/` and `commands/` (they already reach Codex and OpenRouter through
  `orchestrate.py`); the router layout and this repository's trim (3b); the coverage audit (piece 4).

## Approaches

1. **One shared source plus links or generated mirrors** (chosen). Facts the design relies on, from the
   current docs: Claude Code loads `.claude/rules/*.md` with `paths:` frontmatter when Claude reads, writes
   or edits a matching file, and supports symlinks there; both Claude Code and Codex follow symlinked
   skill folders; Codex reads skills from `.agents/skills/` (each directory from the working directory up
   to the repository root) and requires `name` and `description`; Claude Code has merged commands into
   skills; Codex custom prompts are deprecated in favour of skills and live only in `~/.codex/prompts/`;
   Codex custom agents are TOML files in `.codex/agents/` with `name`, `description`,
   `developer_instructions`, and optional `model` and `model_reasoning_effort`. Cost: where git checks out
   symlinks as plain files (Windows without symlink support), Claude gets no shared rules or skills.
2. Two hand-written agent files per agent, kept in line by a doc rule (rejected: drift is caught only by
   reading; a generated mirror plus a check cannot drift silently).
3. A `PreToolUse` hook adding rules on the first matching Read/Edit/Write (rejected: Python on every file
   tool call, per-session state, and the docs confirm `additionalContext` only for `PostToolUse`).

## Design

1. **Rule format**: Claude Code's own. Frontmatter `paths:` as a YAML list, an inline `[a, b]` list or a
   comma-separated string; globs use `**` (any depth, including none), `*` (within one path segment), `?`
   and `{a,b}`. A rule without `paths`, or whose frontmatter does not parse, applies to every file, as in
   Claude Code.
2. **`scripts/doc_rules.py`** (new): `rule_globs(path) -> list | None`, `glob_match(glob, path) -> bool`,
   `matching(root, files) -> {"rules": [...], "contexts": [...]}` (`contexts`: nested `AI_CONTEXT.md` files
   in the directories from the root down to each file, the root common file excluded),
   `section(root, files) -> str` (bodies without frontmatter, at most 12,000 characters; files past the cap
   listed by path to read) and a CLI `doc_rules.py match FILE...` printing the `matching` JSON.
3. **`scripts/agent_files.py`** (new): `plan(root) -> list` and `apply(root, plan)`, CLI dry run by default,
   `--apply` to act, `--json`. Actions:
   - **rules**: `link` `.claude/rules/x.md` -> `../../docs/agents/rules/x.md`; `move` a regular
     `.claude/rules/x.md` to `docs/agents/rules/x.md`, then link it;
   - **skills**: `link` `.claude/skills/x` -> `../../.agents/skills/x`; `move` a real `.claude/skills/x/` to
     `.agents/skills/x/`, then link it; add `name: x` to its frontmatter when missing;
   - **commands**: `convert` a top-level `.claude/commands/x.md` to `.agents/skills/x/SKILL.md` (frontmatter
     kept, `name: x` added), link `.claude/skills/x`, then delete the command file;
   - **agents**: `generate` `.codex/agents/x.toml` from `.claude/agents/x.md`: `name`, `description`,
     `developer_instructions` (the body), `model_reasoning_effort` from `effort` when it is
     `low`/`medium`/`high`; first line `# Generated from .claude/agents/x.md by agent_files.py; edit that file.`;
   - `remove` a link of ours whose target is gone, and a generated TOML whose source is gone;
   - `conflict`: anything else (same name on both sides, a foreign link, a TOML without the header, a nested
     command, a command whose name a skill already has); reported, never touched;
   - `warn`: a moved command or skill using Claude-only syntax (`$ARGUMENTS`, `$1`..`$9`, a `!` shell line,
     an `@path` reference), for the user to check under Codex.
   Every action is idempotent: a move is `os.replace` then the link, so an interrupted run is finished by
   the next `--apply`. A failed `symlink` is reported and the run continues.
4. **Briefs** (`orchestrate.py`, `write_handoff.py`): the handoff template gains `## Project rules`, filled
   from `doc_rules.section` over the relevant files plus the files in the current diff. Review requests and
   plain external prompts (architect, scout) append the same section for their relevant files; docs and
   research prompts do not. Claude agent calls get nothing extra. The template's constraints add: before
   editing a file, read any `docs/agents/rules/*.md` whose `paths:` match it.
5. **Scout**: its triage lists the rules whose `paths:` match the files it returns, and the nested
   `AI_CONTEXT.md` files on their paths.
6. **Docs check**: `DOC_GLOBS` adds `.agents/skills/*/SKILL.md`; the default `ignore` adds `.claude/rules/*`,
   `.claude/skills/*` and `.codex/agents/*`. A new `stale_mirrors` list (`[{"source", "target"}]`) holds every
   generated TOML that differs from what `agent_files` would write now (including a deleted source). The
   Stop hook blocks on it once per session, naming `agent_files.py --apply` as the fix; the exit code is
   unchanged.
7. **Setup and docs**: `/setup` step 5 also runs `agent_files.py` (dry run), shows its plan with the
   instruction plan, and applies both on one yes. README and `docs/AI_CONTEXT.md` describe the layout,
   `doc_rules.py` and `agent_files.py`. Version 0.22.0.

## Constraints

Standard library, Python 3.8-compatible, offline tests on tmp repos (a matching rule is included and a
non-matching one is not; each action and conflict; idempotent re-apply; mirror drift), never Fable.

## Left to the builder

Plan JSON field names; how the dry-run text prints them; TOML string quoting (basic strings with escapes, or
literal multi-line strings when the body has no `'''`).
