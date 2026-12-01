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
