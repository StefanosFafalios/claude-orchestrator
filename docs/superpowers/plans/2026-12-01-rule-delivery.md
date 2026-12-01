# Share Rules, Skills, Commands and Agents with Every Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A project's rules, skills, commands and agents are written once and reach Claude, Codex and OpenRouter: natively through links and generated mirrors, and through Codex/OpenRouter briefs for rules.

**Architecture:** `scripts/doc_rules.py` matches `docs/agents/rules/*.md` (`paths:` globs) and nested `AI_CONTEXT.md` files to a file list and renders a brief section; `orchestrate.py` and `write_handoff.py` append it. `scripts/agent_files.py` plans and applies links (`.claude/rules`, `.claude/skills`), moves, command-to-skill conversions and generated `.codex/agents/*.toml`; `docs_check.py` reports drifted mirrors and the Stop hook blocks on them once.

**Tech Stack:** Python 3.8-compatible standard library, pytest on tmp repos, Markdown agent/command text.

**Spec:** `docs/superpowers/specs/2026-12-01-rule-delivery-design.md`

## Global Constraints

- Rules: `docs/agents/rules/*.md` (top level only). Claude link: `.claude/rules/<f>.md` -> `../../docs/agents/rules/<f>.md`.
- Skills: `.agents/skills/<name>/`. Claude link: `.claude/skills/<name>` -> `../../.agents/skills/<name>`.
- Generated agent header, first line exactly: `# Generated from .claude/agents/<name>.md by agent_files.py; edit that file.`
- A rule without `paths`, or whose frontmatter does not parse, applies to every file (always included).
- Brief section cap: 12,000 characters of rule/context text; the rest listed by path.
- Never touch: a foreign link, a same-name item on both sides, a TOML without the header, a nested command.
- Every `agent_files` action is idempotent; a failed `symlink` is reported and the run continues.
- Docs and research prompts get no rules section; Claude agent calls get nothing extra.
- Version 0.22.0. Offline tests only; never Fable. `sync_instructions.py` unchanged.

## Review Focus

1. A file path with `..`, an absolute path or a backslash passed to `doc_rules.matching`: ignored, never read outside the root (Task 1 `test_unsafe_paths_are_ignored`).
2. A `--apply` interrupted after a command's `SKILL.md` was written but before the command was deleted: the next plan resumes the conversion, not a conflict (Task 3 `test_interrupted_convert_resumes`).
3. A real `.claude/skills/x/SKILL.md` (not yet moved) must stay a checked doc while the `.claude/skills/x` link itself is never treated as changed code (Task 4 `test_mirror_links_are_not_code`).
4. A description or body with quotes, backslashes, newlines or `"""` must give valid TOML (Task 4 `test_generated_toml_parses`).
5. The Stop hook must keep its dead-path and docs-to-review behaviour when `stale_mirrors` is absent from an older result dict (Task 4 `test_missing_stale_mirrors_key_is_empty`).

---

### Task 1: `doc_rules.py` matches rules and nested contexts

**Files:**
- Create: `scripts/doc_rules.py`
- Test: `tests/test_doc_rules.py`

**Interfaces:**
- Produces: `rule_globs(path: Path) -> list | None`; `glob_match(glob: str, path: str) -> bool`;
  `matching(root: Path, files: list) -> {"rules": [rel, ...], "contexts": [rel, ...]}` (sorted, deduplicated);
  `section(root: Path, files: list) -> str` (`""` when nothing matches); CLI `doc_rules.py match FILE...` prints
  `matching` as JSON for the current directory as root, exit 0.

- [ ] **Step 1: Write the failing tests**
  - `test_glob_semantics`: `glob_match` is true for (`src/**/*.ts`, `src/a.ts`), (`src/**/*.ts`, `src/x/y/a.ts`),
    (`*.md`, `README.md`), (`src/**/*.{ts,tsx}`, `src/a.tsx`), (`**`, `a/b/c`), (`a?.py`, `ab.py`); false for
    (`src/**/*.ts`, `lib/a.ts`), (`src/**/*.ts`, `src/a.tsx`), (`*.md`, `docs/a.md`), (`a?.py`, `a/b.py`).
  - `test_rule_globs_formats`: YAML list (`paths:` then `  - "src/**"` lines) -> `["src/**"]`; inline `paths: [a/*, "b/**"]`
    -> `["a/*", "b/**"]`; `paths: "a/*, b/*"` -> `["a/*", "b/*"]`; no frontmatter -> `None`; frontmatter without
    `paths` -> `None`; unterminated frontmatter -> `None`.
  - `test_matching_rules_and_contexts`: rules `py.md` (`**/*.py`), `js.md` (`**/*.js`), `all.md` (no frontmatter);
    `pkg/AI_CONTEXT.md` plus `pkg/AGENTS.md`, `docs/AI_CONTEXT.md` (no pointer), root `AI_CONTEXT.md`;
    `matching(root, ["pkg/a.py"])` == `{"rules": ["docs/agents/rules/all.md", "docs/agents/rules/py.md"],
    "contexts": ["pkg/AI_CONTEXT.md"]}` (a context counts only when its directory also has `AGENTS.md` or
    `CLAUDE.md`; the root directory never counts).
  - `test_section_strips_frontmatter_and_caps`: the section starts with `## Project rules`, holds `### docs/agents/rules/py.md`
    and the rule body without its `---` block; with a 13,000-character rule, the body is left out and the path
    appears under `Also read:`; `section(root, [])` with only path-scoped rules is `""`.
  - `test_unsafe_paths_are_ignored`: `matching(root, ["../x.py", "/etc/x.py", "a\\b.py"])` matches no
    path-scoped rule and no context.
  - `test_cli_match`: running the script with `match pkg/a.py` in the root prints the same JSON.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_doc_rules.py`
Expected: FAIL (module missing)

- [ ] **Step 3: Implement `scripts/doc_rules.py`.** Glob to regex, segment by segment: `**/` -> `(?:.*/)?`, a trailing
  `**` -> `.*`, `*` -> `[^/]*`, `?` -> `[^/]`, `{a,b}` -> `(?:a|b)`, everything else `re.escape`d; full match.
  Frontmatter: the first line is `---`, ends at the next `---` line; read `paths:` only. Section text:

  ```
  ## Project rules
  Rules and directory instructions for the files in this task; a rule wins over other docs.

  ### <rel path>
  <body>
  ```

  then `Also read: <rel>, <rel>` for files past the cap.

- [ ] **Step 4: Run them to verify they pass** (same command). Expected: all pass

- [ ] **Step 5: Commit** `git commit -m "Add doc_rules: match path-scoped rules and nested contexts"`

### Task 2: Codex and OpenRouter briefs carry the matching rules

**Files:**
- Modify: `templates/handoff.md` (the handoff template `write_handoff.TEMPLATE` reads), `scripts/write_handoff.py`, `scripts/orchestrate.py` (`review_request`, the plain-prompt branch of `step`)
- Test: `tests/test_write_handoff.py`, `tests/test_orchestrate.py`

**Interfaces:**
- Consumes: `doc_rules.section(root, files)`.
- Produces: handoff field `project_rules`; `write_handoff.changed_names(root: Path) -> list` (tracked changes vs `HEAD`
  plus untracked, `[]` outside git).

- [ ] **Step 1: Write the failing tests**
  - `test_handoff_carries_matching_rules` (test_write_handoff): with rules `py.md` (`**/*.py`, body `PY RULE`) and
    `js.md` (`**/*.js`, body `JS RULE`), a handoff with `--relevant-file app.py` contains `## Project rules` and
    `PY RULE`, not `JS RULE`, and its constraints contain `docs/agents/rules/`.
  - `test_handoff_rules_follow_the_diff`: no `--relevant-file`, an uncommitted change to `lib.js` -> `JS RULE` present.
  - `test_handoff_without_rules_says_none`: no rules dir -> the section reads `(none)`.
  - `test_codex_review_request_carries_rules` (test_orchestrate, `CODEX_ROW`-style review row): `request.md` contains
    `PY RULE` for `--relevant-file app.py`.
  - `test_docs_prompt_has_no_rules`: a docs step on Codex: `prompt.md` has no `## Project rules`.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_write_handoff.py tests/test_orchestrate.py -k "rules"`
Expected: FAIL

- [ ] **Step 3: Implement.** Template: a `## Project rules` section with `{{project_rules}}` after `## Relevant files`,
  and a constraint line `- Before editing a file, read any docs/agents/rules/*.md whose paths: match it.`
  `build_fields` fills `project_rules` from `section(root, relevant ∪ changed_names(root))` (the section's own heading
  dropped, `(none)` when empty). `review_request` appends `section(root, files)`; the plain-prompt branch (scout,
  architecture) appends `section(root, args.relevant_file or [])`.

- [ ] **Step 4: Run the handoff and orchestrate tests**

Run: `python3 -m pytest -q tests/test_write_handoff.py tests/test_orchestrate.py`
Expected: all pass

- [ ] **Step 5: Commit** `git commit -m "Carry matching rules in Codex and OpenRouter briefs"`

### Task 3: `agent_files.py` links rules and skills, converts commands

**Files:**
- Create: `scripts/agent_files.py`
- Test: `tests/test_agent_files.py`

**Interfaces:**
- Produces: `plan(root: Path) -> list` of `{"kind": "rule"|"skill"|"command"|"agent", "action": "link"|"move"|"convert"|"add_name"|"generate"|"remove"|"conflict"|"warn", "source": rel, "target": rel, "reason": str}` (`reason` only for conflict and warn);
  `apply(root: Path, actions: list) -> list` of `{"action", "target", "ok": bool, "error"?: str}` (conflict and warn are
  skipped); CLI `agent_files.py [--apply] [--json] [--root DIR]`, dry run by default, exit 0, exit 2 when the root is not
  a directory.

- [ ] **Step 1: Write the failing tests** (each builds a tmp project)
  - `test_rule_link_and_move`: `docs/agents/rules/a.md` -> `link` `.claude/rules/a.md`; a regular `.claude/rules/b.md` -> `move`
    then link; after `apply`, both are symlinks whose `os.readlink` is `../../docs/agents/rules/<f>.md`, `b.md`'s text is
    unchanged, and a second `plan` is `[]`.
  - `test_skill_move_adds_name`: `.claude/skills/s/SKILL.md` with `description` only -> after apply `.agents/skills/s/SKILL.md`
    has `name: s` in its frontmatter and `.claude/skills/s` links to `../../.agents/skills/s`.
  - `test_command_converts_to_skill`: `.claude/commands/c.md` (frontmatter `description`, body `Run $ARGUMENTS`) -> actions
    include `convert` and a `warn` naming `$ARGUMENTS`; after apply the command file is gone, `.agents/skills/c/SKILL.md`
    has `name: c` and the body, and `.claude/skills/c` is a link.
  - `test_interrupted_convert_resumes`: `.agents/skills/c/SKILL.md` already equals the conversion of the still-present
    command -> the plan has `convert`, not `conflict`; apply finishes it.
  - `test_conflicts_are_untouched`: same-name rule on both sides, a foreign link in `.claude/rules/`, a nested
    `.claude/commands/sub/x.md`, a command whose name an existing skill has -> each a `conflict`; apply changes no file.
  - `test_stale_link_removed`: `.claude/rules/gone.md` -> `../../docs/agents/rules/gone.md` with no target -> `remove`.
  - `test_symlink_failure_continues` (monkeypatch `os.symlink` to raise `OSError`): apply returns `ok: False` with an
    `error` for the link and still performs the other actions.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_agent_files.py`
Expected: FAIL (module missing)

- [ ] **Step 3: Implement** per spec Design 3 for rules, skills and commands. Moves use `os.replace`, then the link;
  a conversion writes `SKILL.md` (temp file + `os.replace`), links, then deletes the command. Warn regex covers
  `$ARGUMENTS`, `$1`..`$9`, a line starting `` !` `` and `@path` tokens. A skill with no `description` gets a `warn`
  (Codex skips it). The dry-run text prints one line per action: `<action> <kind> <source> -> <target>` plus the reason.

- [ ] **Step 4: Run them to verify they pass** (same command). Expected: all pass

- [ ] **Step 5: Commit** `git commit -m "Add agent_files: share rules, skills and commands with Codex"`

### Task 4: Generated Codex agents and drift detection

**Files:**
- Modify: `scripts/agent_files.py`, `scripts/docs_check.py`, `hooks/scripts/docs_sync_stop.py`
- Test: `tests/test_agent_files.py`, `tests/test_docs_check.py`, `tests/test_docs_sync_stop.py`

**Interfaces:**
- Consumes: Task 3's `plan`/`apply`.
- Produces: `agent_files.codex_agent(source_rel: str, text: str) -> str | None` (None when the frontmatter has no
  `description`); `agent_files.stale_mirrors(root: Path) -> list` of `{"source", "target"}`; `docs_check.check(...)`
  result key `stale_mirrors` (always present).

- [ ] **Step 1: Write the failing tests**
  - `test_agent_toml_generated`: `.claude/agents/r.md` (`name: r`, `description: Reviews`, `effort: high`, body `Be terse.`)
    -> `generate` `.codex/agents/r.toml`; its first line is the header, and `tomllib` (skip below 3.11) parses `name = "r"`,
    `description = "Reviews"`, `model_reasoning_effort = "high"`, `developer_instructions = "Be terse.\n"` (body as read),
    and no `model` key.
  - `test_generated_toml_parses`: description `a "q" \ b` and a body containing `"""` and a tab parse back unchanged.
  - `test_hand_written_toml_is_a_conflict`; `test_orphan_toml_removed` (header names a deleted source -> `remove`).
  - `test_stale_mirrors`: after apply, editing the source makes `stale_mirrors` return `[{"source": ".claude/agents/r.md",
    "target": ".codex/agents/r.toml"}]`; a new `.claude/agents/n.md` without a TOML is also listed (some generated file
    exists); with no generated file at all the list is `[]`.
  - `test_check_reports_stale_mirrors` (test_docs_check): `check(root)["stale_mirrors"]` equals the above and the CLI exit
    code stays 0.
  - `test_mirror_links_are_not_code` (test_docs_check): a new `.claude/skills/s` link and `.codex/agents/r.toml` are not in
    `changed_code`; a real `.agents/skills/k/SKILL.md` citing a missing path appears in `dead_paths`.
  - `test_stale_mirrors_block_once` (test_docs_sync_stop): `decide` with `stale_mirrors` blocks with a reason containing
    `agent_files.py --apply` and the target; a second stop with the same list returns no block; report mode gives a notice.
  - `test_missing_stale_mirrors_key_is_empty`: a result without the key behaves as before.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_agent_files.py tests/test_docs_check.py tests/test_docs_sync_stop.py -k "toml or mirror or agent"`
Expected: FAIL

- [ ] **Step 3: Implement.** TOML strings via `json.dumps(s, ensure_ascii=False)` (valid TOML basic strings). Key order:
  `name`, `description`, `model_reasoning_effort` (only for `low`/`medium`/`high`), `developer_instructions`. `plan` gains
  the agent actions. `docs_check`: `DOC_GLOBS` adds `.agents/skills/*/SKILL.md`; a constant
  `MIRRORS = re.compile(r"^\.claude/(rules/[^/]+\.md|skills/[^/]+)$|^\.codex/agents/[^/]+\.toml$")` drops those paths from
  `changed_code`; `stale_mirrors` from `agent_files.stale_mirrors` (also in `_empty`). Hook: state key `mirrors_seen`;
  after the docs-to-review block, new mirrors block once with `MIRROR_MESSAGE` naming
  `python3 "<plugin>/scripts/agent_files.py" --apply` (plugin path from `__file__`) and ending `This list blocks once.`

- [ ] **Step 4: Run the three test files** (`python3 -m pytest -q tests/test_agent_files.py tests/test_docs_check.py tests/test_docs_sync_stop.py`). Expected: all pass

- [ ] **Step 5: Commit** `git commit -m "Generate Codex agents from Claude agents and flag drift"`

### Task 5: Scout, setup, docs and version

**Files:**
- Modify: `agents/scout.md`, `commands/setup.md` (step 5), `README.md`, `docs/AI_CONTEXT.md`, `.claude-plugin/plugin.json`
- Test: `tests/test_docs_sync_command.py`

- [ ] **Step 1: Write the failing tests**
  - `test_scout_lists_matching_rules`: `agents/scout.md` mentions `docs/agents/rules/`, `paths:` and `AI_CONTEXT.md`, and its
    `## Reporting` block is unchanged (the existing identical-block test still passes).
  - `test_setup_runs_agent_files`: `commands/setup.md` contains `scripts/agent_files.py"` and `--apply`, `.agents/skills`,
    `.codex/agents`.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_docs_sync_command.py`
Expected: FAIL

- [ ] **Step 3: Write** the scout line (triage lists the matching rules and nested `AI_CONTEXT.md` files; it may run
  `doc_rules.py match` when given the plugin path), setup step 5 (run both dry runs, show both plans with conflicts and
  warnings, apply both on one yes), README (layout table: rules, skills, commands, agents; `doc_rules.py`,
  `agent_files.py`), `docs/AI_CONTEXT.md` (repository map and script paragraph), version `0.22.0`.

- [ ] **Step 4: Verify everything**

Run: `python3 -m pytest -q && ruff check . && shellcheck scripts/*.sh && python3 scripts/docs_check.py report; echo "exit=$?"`
Expected: all pass; `exit=0`

- [ ] **Step 5: Commit** `git commit -m "Document shared rules, skills and agents; offer them in setup" -m "Refs #16"` (with the spec and plan files)
