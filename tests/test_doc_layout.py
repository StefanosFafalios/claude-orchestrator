"""This repository's docs follow the router layout."""

import os
import re

import doc_rules
from conftest import ROOT

ROUTER = ROOT / "docs" / "AI_CONTEXT.md"
RECIPES = ROOT / "docs" / "agents" / "change-recipes.md"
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


def test_recipes_cite_existing_sections_and_end_the_same_way():
    recipes = re.split(r"^## \d+\. ", RECIPES.read_text(), flags=re.M)[1:]
    assert len(recipes) == 8
    tails = set()
    for recipe in recipes:
        read = re.search(r"^Read: (.*)$", recipe, re.M).group(1)
        for path, headings in re.findall(r"`([^`]+)` \(([^)]*)\)", read):
            text = (ROOT / path).read_text()
            for heading in headings.split(", "):
                assert re.search(rf"^#+ {re.escape(heading)}$", text, re.M), (path, heading)
        steps = [line for line in recipe.strip().splitlines() if re.match(r"\d+\. ", line)]
        lint, tests, docs, commit = (re.sub(r"^\d+\. ", "", s) for s in steps[-4:])
        assert tests.startswith("Tests: ") and "`python3 -m pytest -q`" in recipe  # its own tests, then the suite
        tails.add((lint, docs, commit))
    assert len(tails) == 1


def test_rules_and_skills_are_linked_for_claude():
    for rule in (ROOT / "docs/agents/rules").glob("*.md"):
        link = ROOT / ".claude/rules" / rule.name
        assert link.is_symlink() and link.resolve() == rule.resolve()
    assert os.path.islink(ROOT / ".claude/skills/review-models")
    assert "`docs/agents/change-recipes.md`" in ROUTER.read_text()


def test_exit_code_rule_reaches_every_script_that_uses_the_codes():
    for path in ("hooks/scripts/inject_orchestration_context.py", "scripts/research_run.py", "scripts/review_run.py", "scripts/decide_route.py",
                 "scripts/engine_state.py", "scripts/claude_with_fallback.sh"):
        assert "docs/agents/rules/wrappers.md" in doc_rules.matching(ROOT, [path])["rules"], path


def test_agent_recipe_names_every_agent_list_and_hook_timeouts_come_from_hooks_json():
    recipe = re.search(r"^## 3\. .*?(?=^## 4\.)", RECIPES.read_text(), re.M | re.S).group(0)
    assert "hooks/scripts/validate_agent_dispatch.py" in recipe and "scripts/model_map.py" in recipe
    assert "5 s" not in (ROOT / "docs/agents/rules/hooks.md").read_text()
    assert "(5)" not in RECIPES.read_text()


def test_routing_recipe_runs_the_model_review_and_skill_names_its_home():
    recipe = re.search(r"^## 5\. .*?(?=^## 6\.)", RECIPES.read_text(), re.M | re.S).group(0)
    assert "map_meta.reviewed" in recipe and "review-models" in recipe
    assert "`.agents/skills/`" in (ROOT / ".agents/skills/review-models/SKILL.md").read_text()


def test_rules_carry_their_home_facts():
    rules = ROOT / "docs/agents/rules"
    assert "hard-coded" in (rules / "plugin-files.md").read_text()
    assert "`docs/agents/architecture.md` (Hooks)" in (rules / "hooks.md").read_text()
    assert "origin/main" not in RECIPES.read_text()
