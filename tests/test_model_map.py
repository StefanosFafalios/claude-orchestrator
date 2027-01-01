import json

import pytest
from conftest import TEMPLATE

from engine_state import ConfigError, load_config, main
from model_map import UNUSED, canonical, engine_name, pinned_rows, row, validate
from test_route_engine import write_models


@pytest.fixture
def config(project):
    return load_config()


def test_supercritical_implementation_uses_critical_row(config):
    assert row(config, "implementation", "supercritical") == row(config, "implementation", "critical")


def test_canonical_reverse_lookup(config):
    assert canonical(config, "claude", "sonnet") == "sonnet"
    assert canonical(config, "codex", "gpt-6-luna") == "gpt-6-luna"
    assert canonical(config, "claude", "claude-fable-5-2") == "fable"
    assert canonical(config, "codex", "nope") is None


def test_codex_name_respects_models_cache(config, usage_files):
    write_models(usage_files, "gpt-6-luna")
    assert engine_name(config, "gpt-6-luna", "codex") == "gpt-6-luna"
    assert engine_name(config, "gpt-6.1-sol", "codex") == ""
    assert engine_name(config, "sonnet", "codex") == ""


def test_unsupported_model_is_skipped_until_the_cache_is_refetched(config, usage_files):
    cache = usage_files / "codex" / "models_cache.json"

    def fetch(stamp):
        cache.parent.mkdir(exist_ok=True)
        cache.write_text(json.dumps({"fetched_at": stamp, "models": [{"slug": "gpt-6-luna"}, {"slug": "gpt-6.1-sol"}]}))

    fetch("t1")
    main(["mark-model-unsupported", "--engine", "codex", "--model", "gpt-6-luna"])
    assert engine_name(config, "gpt-6-luna", "codex") == ""
    assert engine_name(config, "gpt-6.1-sol", "codex") == "gpt-6.1-sol"
    fetch("t2")
    assert engine_name(config, "gpt-6-luna", "codex") == "gpt-6-luna"


def test_unknown_model_in_routing_is_config_error(write_config):
    write_config({"routing": {"review": {"standard": {"models": ["ghost"], "effort": "low"}}}})
    with pytest.raises(ConfigError, match="ghost"):
        load_config()


@pytest.mark.parametrize("route", [
    {"models": [["haiku"]]},
    {"models": [{"name": "haiku"}]},
    {"types": {"frontend": {"models": [["haiku"]], "effort": "low"}}},
])
def test_non_string_model_entry_is_config_error(write_config, route):
    write_config({"routing": {"scout": {"standard": route}}})
    with pytest.raises(ConfigError, match="unknown model"):
        load_config()


def test_shipped_template_validates_without_unused_rows():
    template = json.loads(TEMPLATE.read_text())
    assert template["map_meta"]["log"] == ".claude/skills/review-models/decision-log.md"
    for role, route in UNUSED:
        assert route not in template["routing"][role]
    validate(template)


def test_docs_rows_match_style_review_and_are_optional():
    template = json.loads(TEMPLATE.read_text())
    routing = template["routing"]
    assert set(routing["docs"]) == {"standard", "complex", "critical", "supercritical"}
    assert all(routing["docs"][r] == routing["style_review"][r] for r in routing["docs"])
    # Configs from before the docs role still load: docs routes on the style_review row.
    del routing["docs"]
    validate(template)
    assert row(template, "docs", "complex") == routing["style_review"]["complex"]


def test_unused_rows_are_ignored(write_config):
    # Configs copied from older templates still carry these rows; they never route.
    write_config({"routing": {role: {route: {"models": ["ghost"], "effort": "low"}} for role, route in UNUSED}})
    load_config()


def test_ask_effort_only_for_supercritical_review_or_architecture(write_config):
    write_config({"routing": {"implementation": {"trivial": {"models": ["haiku"], "effort": "ask"}}}})
    with pytest.raises(ConfigError, match="ask"):
        load_config()


def test_implementation_supercritical_row_is_rejected(write_config):
    write_config({"routing": {"implementation": {"supercritical": {"models": ["opus"], "effort": "high"}}}})
    with pytest.raises(ConfigError, match="supercritical"):
        load_config()


def test_legacy_project_keys_are_reported_not_fatal(write_config):
    write_config({"defaults": {"scout_model": "haiku"}, "codex": {"tiers": {}, "max_files_per_fallback": 3}})
    config = load_config()
    assert config["legacy_keys"] == ["defaults", "codex.tiers"]
    assert config["codex"]["max_files_per_fallback"] == 3
    assert "defaults" not in config and "tiers" not in config["codex"]


def test_pinned_rows_lists_rows_whose_models_differ_from_the_default():
    defaults = {"review": {"standard": {"models": ["a", "b"], "effort": "low"},
                           "complex": {"models": ["a"], "effort": "low",
                                       "types": {"frontend": {"models": ["a"], "effort": "low"}}}},
                "scout": {"standard": {"models": ["a"], "effort": "low"}}}
    override = {"review": {"standard": {"models": ["b", "a"]},  # order is the preference order
                           # A sub-row the default lacks is compared with the tier row it takes over from.
                           "complex": {"models": ["a"], "types": {"frontend": {"models": ["b"]}, "docs": {"models": ["b"]},
                                                                  "tests": {"models": ["a"]}, "debug": "broken"}}},
                "scout": {"standard": {"effort": "high"}, "critical": {"models": ["b"]}},
                "docs": "broken"}
    assert pinned_rows(defaults, override) == ["review.standard", "review.complex.types.frontend",
                                                  "review.complex.types.docs"]
    assert pinned_rows(defaults, {"review": {"complex": {"types": "broken"}}}) == []
    assert pinned_rows(defaults, None) == []


def test_load_config_reports_pinned_rows(write_config):
    assert load_config()["pinned_rows"] == []
    write_config({"routing": {"research": {"supercritical": {"models": ["haiku"]}}}})
    assert load_config()["pinned_rows"] == ["research.supercritical"]


def test_load_config_reports_type_rows_the_template_lacks(write_config, monkeypatch):
    monkeypatch.delenv("ORCHESTRATOR_DEFAULT_CONFIG")  # the shipped template has no types rows
    tier = json.loads(TEMPLATE.read_text())["routing"]["implementation"]["standard"]
    write_config({"routing": {"implementation": {
        "complex": {"types": {"frontend": {"models": ["opus"], "effort": "high"}}},
        "standard": {"types": {"frontend": {"models": tier["models"], "effort": "high"}}}}}})
    assert load_config()["pinned_rows"] == ["implementation.complex.types.frontend"]


def test_cheap_rows_run_cheapest_first():
    routing = json.loads(TEMPLATE.read_text())["routing"]
    style = ["deepseek-v4.1-flash", "muse-ember-1.1", "haiku", "mistral-5-flash", "gpt-6.1-terra", "gpt-6-luna"]
    cheap = [style[0], "mistral-5-nano", *style[1:]]  # nano is placed only in trivial and scout
    assert routing["implementation"]["trivial"]["models"] == cheap
    assert all(r["models"] == cheap for r in routing["scout"].values())
    assert all(r["models"] == style for role in ("style_review", "docs") for r in routing[role].values())


def test_decider_row_is_optional_and_single():
    template = json.loads(TEMPLATE.read_text())
    assert template["routing"]["decider"] == {"standard": {"models": ["jev", "glm-5.3-flash"], "effort": "low"}}
    assert row(template, "decider", "critical") == template["routing"]["decider"]["standard"]
    del template["routing"]["decider"]
    validate(template)  # configs from before the decider simply have none


def test_research_rows_are_optional_and_trivial_is_unused(write_config):
    template = json.loads(TEMPLATE.read_text())
    assert ("research", "trivial") in UNUSED and "trivial" not in template["routing"]["research"]
    assert template["routing"]["research"]["standard"] == {"models": ["haiku", "gpt-6.1-terra", "sonar"], "effort": "low"}
    assert all("fable" not in r["models"] for r in template["routing"]["research"].values())
    assert engine_name(template, "sonar-deep-research", "openrouter") == "perplexity/sonar-deep-research"
    del template["routing"]["research"]
    validate(template)  # configs from before research simply never research


def test_decisions_model_only_in_the_decider_row(config):
    config = json.loads(json.dumps(config))
    config["models"]["haiku"]["api"] = "decisions"
    with pytest.raises(ConfigError, match="only routing.decider"):
        validate(config)


def test_unknown_api_kind_is_rejected(config):
    config = json.loads(json.dumps(config))
    config["models"]["haiku"]["api"] = "batch"
    with pytest.raises(ConfigError, match="api must be one of"):
        validate(config)
