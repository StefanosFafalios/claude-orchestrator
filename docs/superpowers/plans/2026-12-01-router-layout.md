# `AI_CONTEXT.md` Router Layout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the shared instruction file a short router with change recipes, ship that layout to plugin users, and apply it to this repository.

**Architecture:** Text and template changes plus this repository's docs move; no new scripts. The template, `/setup`, the scout and `doc-updater` carry the layout to users; `docs/AI_CONTEXT.md` here is split into a router, `docs/agents/architecture.md`, six path-scoped rules and `docs/agents/change-recipes.md`, then `agent_files.py --apply` links the rules for Claude.

**Tech Stack:** Markdown, Python 3.8+ standard library tests (pytest).

**Spec:** `docs/superpowers/specs/2026-12-01-router-layout-design.md`

## Global Constraints

- Python stays 3.8-compatible, standard library only, no new dependencies.
- Tests are offline; run them with `~/anaconda3/bin/python3 -m pytest` (plain `python3` has no pytest).
- The router is at most 150 lines (target about 120).
- Moved text is moved verbatim; only sentences that were stale change.
- `sync_instructions.py` behavior and defaults are unchanged.
- No empty placeholder docs in consumer projects; the template backticks no path a fresh project lacks.
- Version `0.23.0` in `.claude-plugin/plugin.json`.
- Commits: imperative subject ≤72 characters, `Refs #16`, no AI attribution; work on branch `issue-16-router-layout`.

## Review Focus

1. A fresh project's first docs check flags a dead path from the template → Task 1 test runs `docs_check.check` on a freshly synced project.
2. A sentence of today's `AI_CONTEXT.md` lost or duplicated in the move → Task 3 verbatim check.
3. A rule's `paths:` miss the files it governs (for example `hooks/**` vs `hooks/scripts/x.py`) → Task 3 matching test.
4. `/setup` splits a file with uncommitted edits, so the user cannot undo → Task 2 text test needle `uncommitted`.
5. `review-models` moving behind a link breaks `map_meta.log` or the catalog test → Task 4 full suite.

---

### Task 1: Router-shaped template

**Files:**
- Modify: `templates/AI_CONTEXT.md.template`
- Test: `tests/test_sync_instructions.py`, `tests/test_docs_sync_command.py`

**Interfaces:**
- Produces: the template headings `## Working routine`, `## Docs`, `## Commands`, `## Keeping docs current`, used by Task 2's setup text.

- [ ] **Step 1: Write the failing tests**

In `tests/test_sync_instructions.py`:

```python
def test_template_is_a_router_without_dead_paths(tmp_path):
    import docs_check
    run(tmp_path, "--apply")
    text = (tmp_path / "docs/AI_CONTEXT.md").read_text()
    for heading in ("## Working routine", "## Docs", "## Commands", "## Keeping docs current"):
        assert heading in text, heading
    assert "{{" not in text and len(text.splitlines()) <= 60
    assert docs_check.check(tmp_path)["dead_paths"] == []
```

(Add a `git init` to `tmp_path` first if `docs_check.check` needs a repository; match what `tests/test_docs_check.py`'s `git_repo` fixture does.)

In `tests/test_docs_sync_command.py`, extend `test_doc_rules_match`:

```python
    assert doc_rules(ROOT / "templates" / "AI_CONTEXT.md.template") == shipped
```

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_sync_instructions.py::test_template_is_a_router_without_dead_paths tests/test_docs_sync_command.py::test_doc_rules_match`
Expected: 2 failed (missing headings; template has no `## Keeping docs current`).

- [ ] **Step 3: Rewrite the template**

Sections, in order: `# Project overview` with one placeholder line; `## Working routine` (numbered: name the scopes the task touches; if docs/agents/change-recipes.md has a recipe for this kind of change, follow it and read the sections it names; read the rules in docs/agents/rules/ whose `paths:` match; implement; lint and test with the commands below; run the plugin's docs check; commit code and docs together); `## Docs` (a table `| Doc | Read when | How |` with one row for this file and the line "Add a row for each doc you create in docs/agents/."); `## Commands` (the existing three `{{...}}` lines); `## Keeping docs current` (bullets copied exactly from `skills/cost-aware-orchestration/references/coding-standards.md`); `## Conventions` (existing placeholder). Write docs/agents paths **without backticks** where the file may not exist, so the dead-path check ignores them.

- [ ] **Step 4: Run the tests to verify they pass**

Run: the Step 2 command, then `~/anaconda3/bin/python3 -m pytest -q tests/test_sync_instructions.py tests/test_docs_sync_command.py`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add templates/AI_CONTEXT.md.template tests/test_sync_instructions.py tests/test_docs_sync_command.py
git commit -m "Shape the AI_CONTEXT template as a router" -m "Refs #16"
```

### Task 2: Setup split offer, scout recipes, doc-updater headings

**Files:**
- Modify: `commands/setup.md` (step 5, after the `agent_files.py` paragraph), `agents/scout.md`, `agents/doc-updater.md`, `README.md` (`### Shared rules, skills, commands and agents`: one sentence on the split offer and change recipes)
- Test: `tests/test_docs_sync_command.py`, `tests/test_docs_check.py`

**Interfaces:**
- Consumes: Task 1's router headings.
- Produces: the recipe format `## N. <change kind> (<scopes>)` + `Read:` line, which Task 4 writes.

- [ ] **Step 1: Write the failing tests**

In `tests/test_docs_sync_command.py`:

```python
def test_setup_offers_the_router_split():
    text = (ROOT / "commands" / "setup.md").read_text()
    for needle in ("150 lines", "uncommitted", "docs/agents/rules/", "paths:", "without rewording",
                   'agent_files.py"', 'docs_check.py" report', "## Working routine"):
        assert needle in text, needle


def test_scout_returns_the_recipe_and_doc_updater_keeps_read_lines():
    scout = (ROOT / "agents" / "scout.md").read_text()
    assert "docs/agents/change-recipes.md" in scout and "checklist" in scout
    assert "`Read:`" in (ROOT / "agents" / "doc-updater.md").read_text()
```

In `tests/test_docs_check.py`:

```python
def test_rules_are_in_the_doc_set(git_repo):
    commit(git_repo, {"docs/agents/rules/r.md": "See `scripts/gone.py`.\n"})
    assert ("docs/agents/rules/r.md", "scripts/gone.py") in {d[:2] for d in dead(run(git_repo))}
```

(Use the module's existing `commit`, `run` and `dead` helpers; adjust the tuple shape to what `dead` returns.)

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_docs_sync_command.py tests/test_docs_check.py::test_rules_are_in_the_doc_set`
Expected: the two text tests fail; `test_rules_are_in_the_doc_set` passes already (spec goal 6: it pins existing behavior; ledger that).

- [ ] **Step 3: Write the texts**

- `commands/setup.md` step 5, new paragraph after the `agent_files.py` one: when the root common file is over 150 lines, offer to split it into a router (`## Working routine`, `## Docs` table, rules for every change, `## Doc ownership`) plus `docs/agents/<doc>.md` sections and `docs/agents/rules/<name>.md` rules with `paths:`; only when the file has no uncommitted changes (else ask the user to commit first, so `git diff` shows the split and `git checkout` undoes it); show a table section → destination and write only on yes; move text without rewording it; create only docs that receive content; then rerun `agent_files.py"` with `--apply` for the new rules and run `docs_check.py" report`.
- `agents/scout.md`: a rule line: when `docs/agents/change-recipes.md` has a recipe for the task's kind of change, return its heading and file checklist.
- `agents/doc-updater.md`: a rule line: renaming a heading in `docs/agents/` means renaming it in every `Read:` line that cites it.

- [ ] **Step 4: Run the tests to verify they pass**

Run: the Step 2 command.
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add commands/setup.md agents/scout.md agents/doc-updater.md README.md tests/test_docs_sync_command.py tests/test_docs_check.py
git commit -m "Offer the router split in setup; scout returns change recipes" -m "Refs #16"
```

### Task 3: Split this repository's `AI_CONTEXT.md`

**Files:**
- Modify: `docs/AI_CONTEXT.md`
- Create: `docs/agents/architecture.md`, `docs/agents/rules/{plugin-files,hooks,workflows,wrappers,agents,tests}.md`
- Test: `tests/test_doc_layout.py` (new)

**Interfaces:**
- Consumes: `doc_rules.rule_globs(path) -> list | None`, `doc_rules.matching(root, files) -> {"rules", "contexts"}`.
- Produces: router section `## Docs` (Task 4 adds the recipes row) and `architecture.md` section headings (Task 4's `Read:` lines cite them).

Destination of today's content (spec goal 5):

| Today | Goes to |
|---|---|
| H1, intro, `## Purpose`, `## Coding standards` (minus the Bash bullet), `## Verification`, `## Commits and pull requests`, `## Keeping docs current`, `## Doc ownership`, `## Orchestrated-work standards`, both engine-specific sections | router (stays) |
| `## Repository map` table and every paragraph under it, the prompt-hook/keyword-floor bullet, the `sonar` note, `## Instruction synchroniser` | `architecture.md`, one `## ` section per topic (repository map, routing and engines, step runner and plans, docs sync, rules and shared agent files, OpenRouter runners, decider and research, usage sources, hooks, instruction synchroniser) |
| `${CLAUDE_PLUGIN_ROOT}` / nothing hard-coded | `rules/plugin-files.md` |
| hook timeout/network/notice, `additionalContext`, dispatch guard `deny`, `Stop` output bullets | `rules/hooks.md` |
| workflow-script bullet | `rules/workflows.md` |
| Bash-wrappers bullet, exit codes 42/43/44 bullet | `rules/wrappers.md` |
| "keep the `## Reporting` block identical" sentence | `rules/agents.md` |
| test isolation sentences (`usage_files` fixture, OpenRouter cache env vars, no network) and "Tests never invoke the real `claude` or `codex`" | `rules/tests.md` (the coding-standards bullet keeps its first sentence) |

Rule `paths:` (YAML list form): plugin-files `commands/**`, `agents/**`, `hooks/**`, `skills/**`, `workflows/**`; hooks `hooks/**`; workflows `workflows/**`; wrappers `scripts/*.sh`, `scripts/orchestrate.py`, `scripts/openrouter_run.py`, `workflows/**`; agents `agents/*.md`; tests `tests/**`. Each rule: frontmatter, an H1, the moved bullets.

New router sections: `## Working routine` (this repository's routine, with its real commands) and `## Docs` (`| Doc | Read when | How |`, rows: `docs/agents/architecture.md` by section; `docs/agents/rules/` loaded automatically for matching files; `README.md` when user-visible behavior, config keys or commands change, by heading; `skills/cost-aware-orchestration/references/routing-policy.md` when routing behavior changes, by section). `architecture.md` opens with `# Architecture` and `Read when: ...`.

Doc ownership rows become: `scripts/*.py` AD → `docs/agents/architecture.md`; `hooks/*` M → `docs/agents/architecture.md`, `README.md`; `workflows/smart-task.js` M → `docs/agents/architecture.md`, `commands/smart-task.md`; `templates/orchestrator.config.json` M → `README.md`.

- [ ] **Step 1: Write the failing tests** in `tests/test_doc_layout.py`

```python
"""This repository's docs follow the router layout."""

import doc_rules
from conftest import ROOT

ROUTER = ROOT / "docs" / "AI_CONTEXT.md"
RULES = {"plugin-files", "hooks", "workflows", "wrappers", "agents", "tests"}


def test_router_is_short_and_routes():
    text = ROUTER.read_text()
    assert len(text.splitlines()) <= 150
    for heading in ("## Working routine", "## Docs", "## Doc ownership", "## Keeping docs current"):
        assert heading in text, heading
    assert "`docs/agents/architecture.md`" in text


def test_rules_have_paths_and_match_their_files():
    names = {p.stem for p in (ROOT / "docs/agents/rules").glob("*.md")}
    assert names == RULES
    for name in names:
        assert doc_rules.rule_globs(ROOT / f"docs/agents/rules/{name}.md"), name
    found = doc_rules.matching(ROOT, ["hooks/scripts/docs_sync_stop.py"])["rules"]
    assert "docs/agents/rules/hooks.md" in found and "docs/agents/rules/plugin-files.md" in found
    assert "docs/agents/rules/tests.md" not in found
    assert "docs/agents/rules/wrappers.md" in doc_rules.matching(ROOT, ["scripts/codex_with_fallback.sh"])["rules"]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_doc_layout.py`
Expected: 2 failed.

- [ ] **Step 3: Save the old file and move the content** per the table above.

`git show HEAD:docs/AI_CONTEXT.md > <workspace>/old-ai-context.md` first.

- [ ] **Step 4: Verbatim check**

```bash
~/anaconda3/bin/python3 - <workspace>/old-ai-context.md <<'EOF'
import re, sys
from pathlib import Path
norm = lambda s: re.sub(r"\s+", " ", s).strip()
new = norm(" ".join(p.read_text() for p in [Path("docs/AI_CONTEXT.md"), *Path("docs/agents").rglob("*.md")]))
old = Path(sys.argv[1]).read_text()
for s in re.split(r"(?<=[.:])\s+|\n(?=[-|#])", old):
    s = norm(s.lstrip("-| "))
    if len(s) > 20 and s not in new:
        print("MISSING:", s[:100])
EOF
```

Expected: only the sentences changed on purpose (the ownership rows, any sentence edited because it was stale); ledger each one. Fix any other line.

- [ ] **Step 5: Run the tests and the repository checks**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_doc_layout.py tests/test_docs_check.py tests/test_docs_sync_command.py && ~/anaconda3/bin/python3 scripts/docs_check.py report`
Expected: all pass; report exit 0 with no dead paths.

- [ ] **Step 6: Commit**

```bash
git add docs/AI_CONTEXT.md docs/agents tests/test_doc_layout.py
git commit -m "Split AI_CONTEXT.md into a router, architecture doc and rules" -m "Refs #16"
```

### Task 4: Change recipes, links and version

**Files:**
- Create: `docs/agents/change-recipes.md`
- Modify: `docs/AI_CONTEXT.md` (docs table row; repository map row for `review-models` lives in `architecture.md`), `docs/agents/architecture.md`, `.claude-plugin/plugin.json`
- Links created by `agent_files.py --apply`: `.claude/rules/*.md`, `.agents/skills/review-models/` (moved) with `.claude/skills/review-models` link
- Test: `tests/test_doc_layout.py`

**Interfaces:**
- Consumes: Task 3's `architecture.md` headings and rule names.

Recipes (`## N. <change kind> (<scopes, in order>)`), each with a `Read:` line of `` `path` (Heading, Heading) `` items and an ordered checklist derived from the code: 1. Add or change a script; 2. Add or change a hook; 3. Add or change an agent; 4. Add or change a command; 5. Change routing rows or the capability map; 6. Add a config key; 7. Release. Every recipe ends with the same four steps: lint (`ruff check .`, `shellcheck scripts/*.sh`), the named tests, `python3 scripts/docs_check.py report`, a commit that includes the docs.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_doc_layout.py`)

```python
import os
import re

RECIPES = ROOT / "docs" / "agents" / "change-recipes.md"


def test_recipes_cite_existing_sections_and_end_the_same_way():
    recipes = re.split(r"^## \d+\. ", RECIPES.read_text(), flags=re.M)[1:]
    assert len(recipes) == 7
    tails = set()
    for recipe in recipes:
        read = re.search(r"^Read: (.*)$", recipe, re.M).group(1)
        for path, headings in re.findall(r"`([^`]+)` \(([^)]*)\)", read):
            text = (ROOT / path).read_text()
            for heading in headings.split(", "):
                assert re.search(rf"^#+ {re.escape(heading)}$", text, re.M), (path, heading)
        tails.add(tuple(l for l in recipe.strip().splitlines() if l[:1].isdigit())[-4:])
    assert len(tails) == 1


def test_rules_and_skills_are_linked_for_claude():
    for rule in (ROOT / "docs/agents/rules").glob("*.md"):
        link = ROOT / ".claude/rules" / rule.name
        assert link.is_symlink() and link.resolve() == rule.resolve()
    assert os.path.islink(ROOT / ".claude/skills/review-models")
    assert "`docs/agents/change-recipes.md`" in ROUTER.read_text()
```

(If the numbered tail lines don't start with digits in the format chosen, adjust the tail extraction to the format written, keeping the "same four last steps" assertion.)

- [ ] **Step 2: Run them to verify they fail**

Run: `~/anaconda3/bin/python3 -m pytest -q tests/test_doc_layout.py`
Expected: the two new tests fail.

- [ ] **Step 3: Write `docs/agents/change-recipes.md`** (H1, `Read when:` line, the seven recipes) and add its row to the router's `## Docs` table and the routine's recipe step.

- [ ] **Step 4: Link rules and skills**

Run: `~/anaconda3/bin/python3 scripts/agent_files.py` — Expected: `link rule` × 6, `move skill .claude/skills/review-models -> .agents/skills/review-models` (plus `add_name` if its `SKILL.md` lacks `name:`), no `conflict`. Then the same with `--apply`; every result ok. Update the repository map row in `architecture.md` to `.agents/skills/review-models/` (linked from `.claude/skills/`). Bump `.claude-plugin/plugin.json` to `0.23.0`.

- [ ] **Step 5: Full verification**

Run: `~/anaconda3/bin/python3 -m pytest -q > <workspace>/suite.log 2>&1; tail -2 <workspace>/suite.log; ruff check .; shellcheck scripts/*.sh; ~/anaconda3/bin/python3 scripts/docs_check.py report`
Expected: suite all pass, ruff and shellcheck clean, report exit 0.

- [ ] **Step 6: Commit**

```bash
git add docs/agents/change-recipes.md docs/AI_CONTEXT.md docs/agents/architecture.md .claude/rules .claude/skills .agents .claude-plugin/plugin.json tests/test_doc_layout.py
git commit -m "Add change recipes and link rules and skills for Claude" -m "Refs #16"
```
