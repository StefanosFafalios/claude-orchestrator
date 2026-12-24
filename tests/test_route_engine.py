import json

import pytest
from conftest import TEMPLATE

from engine_state import load_config, now_iso
from model_map import engine_name, row, score
from route_engine import route


def state(claude="healthy", codex="healthy", claude_pct=100, codex_pct=100, openrouter="healthy", openrouter_pct=100):
    def entry(status, pct):
        return {"status": status, "remaining_pct": pct, "last_error": None, "last_checked": None}
    return {"claude": entry(claude, claude_pct), "codex": entry(codex, codex_pct),
            "openrouter": entry(openrouter, openrouter_pct)}


def write_models(usage_files, *slugs):
    home = usage_files / "codex"
    home.mkdir()
    (home / "models_cache.json").write_text(
        __import__("json").dumps({"models": [{"slug": slug, "visibility": "list"} for slug in slugs]})
    )


@pytest.fixture
def config(project):
    return load_config()


def enable_openrouter(config, monkeypatch):
    """Turn OpenRouter on with its own model on the standard implementation row."""
    config["models"]["or-model"] = {"score": 60, "engines": {"openrouter": "vendor/or-model"}}
    config["engines"]["openrouter"] = True
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    config["routing"]["implementation"]["standard"]["models"].append("or-model")


@pytest.mark.parametrize("task_route, model, effort", [
    ("trivial", "haiku", "low"),
    ("standard", "sonnet", "medium"),
    ("complex", "sonnet", "high"),
    ("critical", "opus", "high"),
    ("supercritical", "opus", "high"),
])
def test_healthy_implementation_tiers(config, task_route, model, effort):
    result = route("implementation", task_route, config, state())
    assert (result["engine"], result["model"], result["effort"]) == ("claude", model, effort)
    assert result["requires_human_review"] is False


def test_claude_limited(config):
    s = state(claude="limited", claude_pct=0)
    assert route("implementation", "standard", config, s)["engine"] == "codex"
    assert route("review", "standard", config, s)["engine"] == "codex"


def test_codex_limited(config):
    s = state(codex="limited", codex_pct=0)
    impl = route("implementation", "critical", config, s)
    assert (impl["engine"], impl["model"]) == ("claude", "opus")
    review = route("review", "critical", config, s)
    assert (review["engine"], review["model"], review["effort"]) == ("claude", "opus", "high")


def test_claude_near_limit(config):
    assert route("implementation", "standard", config, state(claude="near_limit", claude_pct=20))["engine"] == "codex"
    both = state(claude="near_limit", codex="near_limit", claude_pct=20, codex_pct=10)
    assert route("review", "standard", config, both)["engine"] == "claude"


def test_codex_near_limit(config):
    impl = route("implementation", "standard", config, state(codex="near_limit", codex_pct=15))
    assert (impl["engine"], impl["model"]) == ("claude", "sonnet")


@pytest.mark.parametrize("claude_pct, codex_pct, expected", [(20, 10, "claude"), (5, 22, "codex")])
def test_both_near_limit(config, claude_pct, codex_pct, expected):
    s = state(claude="near_limit", codex="near_limit", claude_pct=claude_pct, codex_pct=codex_pct)
    for role in ("implementation", "review"):
        result = route(role, "standard", config, s)
        assert result["engine"] == expected
        assert result["requires_human_review"] is True
    assert route("implementation", "standard", config, s)["scope"] == "single_atomic_task"


def test_both_limited_returns_none(config):
    result = route("implementation", "standard", config, state("limited", "limited", 0, 0))
    assert result["engine"] == "none"
    assert result["requires_human_review"] is True


def test_reviewer_never_same_model(config):
    r = route("review", "standard", config, state(), implementation_model="sonnet")
    assert r["canonical_model"] == "gpt-6.1-terra" and r["engine"] == "codex"


def test_reviewer_never_weaker_than_implementer(config):
    # complex row [sol 82, opus 85, sonnet 70, luna 55]: nothing >= 85 except the implementer itself,
    # so a near-equal (within SIMILAR_POINTS) different model reviews without a human
    r = route("review", "complex", config, state(), implementation_model="opus")
    assert r["canonical_model"] == "gpt-6.1-sol" and r["requires_human_review"] is False
    weaker = route("review", "complex", config, state(codex="limited"), implementation_model="opus")
    assert weaker["canonical_model"] == "sonnet" and weaker["requires_human_review"] is True
    assert "no reviewer at least as capable" in weaker["reason"]
    stronger = route("review", "complex", config, state(), implementation_model="gpt-6.1-sol")
    assert stronger["canonical_model"] == "opus" and stronger["requires_human_review"] is False


def test_review_excludes_every_model_that_wrote_code(project, capsys):
    """An escalated fix adds a second writer: the reviewer is neither, and at least as capable as both."""
    from route_engine import main
    assert main(["--role", "review", "--implementation-model", "gpt-6.1-terra", "--implementation-model", "sonnet"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert (r["canonical_model"], r["requires_human_review"]) == ("opus", False)


def test_trivial_tasks_get_no_review_or_scout(config):
    for role in ("review", "style_review", "scout"):
        r = route(role, "trivial", config, state(), implementation_model="haiku")
        assert (r["engine"], r["requires_human_review"]) == ("none", False), role


@pytest.mark.parametrize("only", ["claude", "codex"])
@pytest.mark.parametrize("task_route", ["standard", "complex", "critical", "supercritical"])
def test_shipped_review_rows_cover_every_implementer(write_config, monkeypatch, only, task_route):
    """Cheapest-first review rows hold a stronger or near-equal, different reviewer on a single engine.

    Sonnet writes and Opus reviews on Claude. Fable and Astra are reserved for supercritical
    work, so Codex alone has no reviewer for GPT-6.2-sol below it: a human checks.
    """
    from route_engine import SIMILAR_POINTS
    # Accepted gaps (owner rule: top models only in supercritical rows): no same-engine reviewer
    # within reach, so a human checks. Any other gap is a template regression.
    gaps = {("codex", "gpt-6.2-sol", "standard"), ("codex", "gpt-6.2-sol", "complex")}
    monkeypatch.setenv("ORCHESTRATOR_DEFAULT_CONFIG", str(TEMPLATE))
    write_config({"engines": {"claude": only == "claude", "codex": only == "codex"}})
    config = load_config()
    for model in row(config, "implementation", task_route)["models"]:
        if not engine_name(config, model, only):
            continue
        r = route("review", task_route, config, state(), implementation_model=model)
        if (only, model, task_route) in gaps:
            assert r["requires_human_review"] is True and r["canonical_model"] != model, (model, r)
            continue
        assert r["engine"] == only and r["canonical_model"] != model, (model, r)
        assert r["requires_human_review"] is False, (model, r)
        assert score(config, r["canonical_model"]) >= score(config, model) - SIMILAR_POINTS, (model, r)


def test_shipped_top_models_stay_below_supercritical_review():
    """Owner rule: no row below supercritical names Fable or Astra."""
    routing = json.loads(TEMPLATE.read_text())["routing"]
    for role, rows in routing.items():
        for task_route, entry in rows.items():
            if task_route != "supercritical":
                assert not {"fable", "gpt-6.3-astra"} & set(entry["models"]), (role, task_route)


def test_codex_model_missing_from_account_falls_to_subscription(write_config, monkeypatch, usage_files):
    monkeypatch.setenv("ORCHESTRATOR_DEFAULT_CONFIG", str(TEMPLATE))
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    write_models(usage_files, "gpt-6-luna")  # the Codex account lacks gpt-6.2-sol
    write_config({"engines": {"openrouter": True}, "balance": {"mode": "off"}})
    s = state()
    result = route("implementation", "standard", load_config(), s)
    assert (result["engine"], result["canonical_model"]) == ("claude", "sonnet")
    assert "openrouter_offer" not in result
    s["openrouter_approvals"] = {"t1": now_iso()}  # a yes changes nothing while a subscription has room
    assert route("implementation", "standard", load_config(), s, task_key="t1")["engine"] == "claude"


def test_shipped_top_models_run_at_medium():
    """Owner rule: a top model never runs above medium unless the user names an effort."""
    for role, rows in json.loads(TEMPLATE.read_text())["routing"].items():
        for task_route, tier in rows.items():
            for entry in (tier, *tier.get("types", {}).values()):
                for model in {"fable", "gpt-6.3-astra"} & set(entry["models"]):
                    effort = entry.get("model_effort", {}).get(model, entry["effort"])
                    assert effort == "medium", (role, task_route, model)


def test_shipped_top_models_only_in_supercritical_rows():
    routing = json.loads(TEMPLATE.read_text())["routing"]
    for role, rows in routing.items():
        for task_route, entry in rows.items():
            if role in ("review", "architecture") and task_route == "supercritical":
                assert entry["models"] == ["opus", "fable", "gpt-6.3-astra"]
                assert entry["model_effort"] == {"opus": "xhigh"}
            else:
                assert "fable" not in entry["models"], (role, task_route)


def test_review_defaults_by_route(config):
    complex_ = route("review", "complex", config, state(), implementation_model="sonnet")
    assert complex_["canonical_model"] == "gpt-6.1-sol" and complex_["requires_human_review"] is False
    critical = route("review", "critical", config, state(), implementation_model="opus")
    assert (critical["canonical_model"], critical["engine"], critical["requires_human_review"]) == (
        "gpt-6-astra", "codex", False)


def test_review_falls_back_to_weaker_model_with_human_review(config, write_config):
    write_config({"engines": {"codex": False}})
    cfg = load_config()
    critical = route("review", "critical", cfg, state(), implementation_model="opus")
    assert (critical["canonical_model"], critical["engine"], critical["requires_human_review"]) == (
        "sonnet", "claude", True)
    standard = route("review", "standard", cfg, state(), implementation_model="sonnet")
    assert (standard["canonical_model"], standard["engine"], standard["requires_human_review"]) == (
        "opus", "claude", False)


def test_low_remaining_pct_counts_as_near_limit(config):
    assert route("implementation", "standard", config, state(claude_pct=10))["engine"] == "codex"


def test_same_model_across_engines_is_skipped(config, monkeypatch):
    config["models"]["sonnet"]["engines"]["openrouter"] = "anthropic/claude-sonnet-x"
    config["engines"]["openrouter"] = True
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    r = route("review", "standard", config, state(), implementation_model="anthropic/claude-sonnet-x")
    assert r["canonical_model"] != "sonnet"


def test_review_auto_derives_implementer(config):
    for i in range(20):
        impl = route("implementation", "standard", config, state(), task_key=f"t{i}")
        r = route("review", "standard", config, state(), task_key=f"t{i}", implementation_model="auto")
        assert r["canonical_model"] != impl["canonical_model"]


def test_style_review_routing(config, write_config):
    style = route("style_review", "standard", config, state())
    assert (style["engine"], style["model"], style["effort"]) == ("claude", "haiku", "low")
    assert route("style_review", "trivial", config, state())["engine"] == "none"
    skipped = route("style_review", "standard", config, state(claude="limited"))
    assert (skipped["engine"], skipped["reason"]) == ("none", "both engines constrained; main review covers style")
    assert route("style_review", "standard", config, state(claude_pct=5))["engine"] == "none"
    assert skipped["requires_human_review"] is False
    write_config({"review": {"split": False}})
    unsplit = route("style_review", "standard", load_config(), state())
    assert (unsplit["engine"], unsplit["reason"]) == ("none", "covered by the main review")


def test_docs_role_cli(project, capsys):
    from route_engine import main
    assert main(["--role", "docs", "--task-route", "standard"]) == 0
    docs = json.loads(capsys.readouterr().out)
    assert (docs["engine"], docs["model"], docs["effort"]) == ("claude", "haiku", "low")
    assert main(["--role", "docs", "--task-route", "trivial"]) == 0
    assert json.loads(capsys.readouterr().out)["engine"] == "none"


def test_codex_disabled(write_config):
    write_config({"engines": {"codex": False}})
    config = load_config()
    assert route("review", "critical", config, state(), implementation_model="opus")["engine"] == "claude"
    assert route("implementation", "standard", config, state(claude="near_limit", claude_pct=20))["engine"] == "claude"


def test_claude_to_codex_fallback_disabled(write_config):
    write_config({"fallback": {"claude_to_codex": False}})
    assert route("implementation", "standard", load_config(), state(claude="limited", claude_pct=0))["engine"] == "none"


def test_scout_routing(config):
    assert route("scout", "standard", config, state())["model"] == "haiku"
    assert route("scout", "complex", config, state(claude="limited"))["engine"] == "codex"


def test_architecture_routing(config):
    assert route("architecture", "complex", config, state())["model"] == "opus"
    assert route("architecture", "complex", config, state(claude="limited"))["engine"] == "codex"
    constrained = route("architecture", "complex", config, state(claude="near_limit", codex="limited", claude_pct=20))
    assert (constrained["engine"], constrained["model"], constrained["requires_human_review"]) == ("claude", "opus", True)


@pytest.mark.parametrize("task_route, model, effort", [
    ("trivial", "gpt-6-luna", "low"),
    ("standard", "gpt-6.1-terra", "medium"),
    ("complex", "gpt-6.1-sol", "high"),
])
def test_codex_tier_equivalents_on_fallback(config, task_route, model, effort):
    result = route("implementation", task_route, config, state(claude="limited", claude_pct=0))
    assert (result["engine"], result["model"], result["effort"]) == ("codex", model, effort)


def test_codex_model_preferences_use_first_available(config, usage_files):
    write_models(usage_files, "gpt-6.1-terra", "gpt-5.6-terra")
    result = route("implementation", "standard", config, state(claude="limited", claude_pct=0))
    assert (result["engine"], result["model"]) == ("codex", "gpt-6.1-terra")


def test_codex_model_preferences_fall_back_for_plan(config, usage_files):
    write_models(usage_files, "gpt-5.6-terra")
    result = route("implementation", "standard", config, state(claude="limited", claude_pct=0))
    assert (result["engine"], result["model"]) == ("codex", "gpt-5.6-terra")


def test_unavailable_codex_model_routes_to_claude(config, usage_files):
    write_models(usage_files, "unrelated-model")
    result = route("review", "critical", config, state(), implementation_model="opus")
    assert (result["engine"], result["model"], result["requires_human_review"]) == ("claude", "sonnet", True)


def test_exclude_engine_moves_to_next(config):
    assert route("implementation", "standard", config, state(), exclude=("claude",))["engine"] == "codex"


def test_critical_waits_for_claude_when_no_other_engine_serves_opus(config):
    # The frozen map serves opus on Claude only; the shipped map also has it on OpenRouter (R30).
    assert route("implementation", "critical", config, state(claude="limited", claude_pct=0))["engine"] == "none"
    near = route("implementation", "critical", config, state(claude="near_limit", claude_pct=20))
    assert (near["engine"], near["model"]) == ("claude", "opus")


def shipped_config(write_config, monkeypatch, openrouter):
    monkeypatch.setenv("ORCHESTRATOR_DEFAULT_CONFIG", str(TEMPLATE))
    if openrouter:
        monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    write_config({"engines": {"openrouter": openrouter}})
    return load_config()


def test_shipped_critical_implementation_stays_on_near_limit_claude(write_config, monkeypatch):
    result = route("implementation", "critical", shipped_config(write_config, monkeypatch, True),
                   state(claude="near_limit", claude_pct=20))
    assert (result["engine"], result["canonical_model"]) == ("claude", "sonnet")
    assert "openrouter_offer" not in result


def test_shipped_critical_implementation_moves_to_sonnet_on_openrouter(write_config, monkeypatch):
    """Same model, other engine: critical work keeps Sonnet while Claude cannot serve it (R30), after a yes."""
    config = shipped_config(write_config, monkeypatch, True)
    s = state(claude="limited", claude_pct=0)
    offered = route("implementation", "critical", config, s, task_key="t1")
    assert offered["engine"] == "none"
    assert offered["openrouter_offer"]["model"] == "anthropic/claude-sonnet-5.6"
    s["openrouter_approvals"] = {"t1": now_iso()}
    result = route("implementation", "critical", config, s, task_key="t1")
    assert (result["engine"], result["model"], result["canonical_model"]) == ("openrouter", "anthropic/claude-sonnet-5.6", "sonnet")
    assert result["requires_human_review"] is False


def test_shipped_critical_implementation_stops_without_openrouter(write_config, monkeypatch):
    result = route("implementation", "critical", shipped_config(write_config, monkeypatch, False), state(claude="limited", claude_pct=0))
    assert (result["engine"], result["requires_human_review"]) == ("none", True)


@pytest.mark.parametrize("task_route, effort", [("complex", "high"), ("critical", "high"), ("supercritical", "xhigh")])
def test_shipped_opus_reviews_sonnet_without_a_human(write_config, monkeypatch, task_route, effort):
    r = route("review", task_route, shipped_config(write_config, monkeypatch, False), state(), implementation_model="sonnet")
    assert (r["engine"], r["canonical_model"], r["effort"]) == ("claude", "opus", effort)
    assert r["requires_human_review"] is False


@pytest.mark.parametrize("role", ["review", "architecture"])
def test_shipped_supercritical_offers_opus_first_when_claude_is_limited(write_config, monkeypatch, role):
    r = route(role, "supercritical", shipped_config(write_config, monkeypatch, True),
              state(claude="limited", claude_pct=0, codex="unavailable"), implementation_model="sonnet")
    assert (r["engine"], r["openrouter_offer"]["model"]) == ("none", "anthropic/claude-opus-5.6")
    assert r["openrouter_offer"]["effort"] == "xhigh"


def test_shipped_supercritical_review_offers_fable_only_without_opus(write_config, monkeypatch):
    config = shipped_config(write_config, monkeypatch, True)
    config["models"]["opus"]["engines"].pop("openrouter")
    r = route("review", "supercritical", config, state(claude="limited", claude_pct=0, codex="unavailable"),
              implementation_model="sonnet")
    assert r["engine"] == "none"
    assert r["openrouter_offer"]["model"] == "anthropic/claude-fable-5.2"


def test_shipped_opus_writer_flags_a_human(write_config, monkeypatch):
    r = route("review", "critical", shipped_config(write_config, monkeypatch, False), state(), implementation_model="opus")
    assert r["canonical_model"] == "sonnet" and r["requires_human_review"] is True


def test_shipped_supercritical_review_after_sonnet_and_opus_wrote(write_config, monkeypatch):
    """A failed critical run that escalated to Opus leaves no Claude reviewer: a human reviews."""
    r = route("review", "supercritical", shipped_config(write_config, monkeypatch, False), state(codex="unavailable"),
              implementation_model=["sonnet", "opus"])
    assert (r["engine"], r["requires_human_review"]) == ("none", True)


@pytest.mark.parametrize("slugs, model", [(("gpt-6-luna",), "gpt-6-luna"), (("gpt-6-luna", "gpt-6.1-terra"), "gpt-6.1-terra")])
def test_shipped_cheap_roles_prefer_terra_then_luna(write_config, monkeypatch, usage_files, slugs, model):
    write_models(usage_files, *slugs)
    config = shipped_config(write_config, monkeypatch, False)
    r = route("scout", "standard", config, state(claude="limited", claude_pct=0))
    assert (r["engine"], r["canonical_model"]) == ("codex", model)


def test_shipped_terra_goes_before_luna_everywhere():
    routing = json.loads(TEMPLATE.read_text())["routing"]
    rows = [e["models"] for role in routing.values() for e in role.values() if "gpt-6-luna" in e["models"]]
    assert len(rows) == 13  # trivial implementation; scout, style review and docs on four routes each
    assert all(m.index("gpt-6.1-terra") == m.index("gpt-6-luna") - 1 for m in rows)


def test_openrouter_enabled_without_key_is_ignored(config, monkeypatch):
    enable_openrouter(config, monkeypatch)
    monkeypatch.delenv("OPENROUTER_API_KEY")
    picks = {route("implementation", "standard", config, state(), task_key=f"t{i}")["engine"] for i in range(100)}
    assert "openrouter" not in picks


def test_split_uses_both_subscriptions_only(config, monkeypatch):
    enable_openrouter(config, monkeypatch)
    picks = {route("implementation", "standard", config, state(), task_key=f"task-{i}")["engine"] for i in range(200)}
    assert picks == {"claude", "codex"}


@pytest.mark.parametrize("home, model", [("codex", "gpt-6.1-terra"), ("claude", "sonnet")])
def test_split_prefers_healthy_home_for_same_model(config, monkeypatch, home, model):
    enable_openrouter(config, monkeypatch)
    config["models"][model]["engines"]["openrouter"] = "vendor/shared"
    models = config["routing"]["implementation"]["standard"]["models"]
    models.remove(model)
    models.insert(0, model)
    models.remove("or-model")
    picks = {route("implementation", "standard", config, state(), task_key=f"task-{i}")["engine"] for i in range(200)}
    assert home in picks and "openrouter" not in picks


def test_split_excludes_openrouter_models_served_later_by_healthy_engine(config, monkeypatch):
    enable_openrouter(config, monkeypatch)
    config["models"]["opus"]["engines"].pop("openrouter", None)
    config["models"]["sonnet"]["engines"]["openrouter"] = "vendor/sonnet"
    config["routing"]["implementation"]["standard"]["models"] = ["opus", "sonnet"]
    picks = {route("implementation", "standard", config, state(), task_key=f"task-{i}")["engine"] for i in range(200)}
    assert picks == {"claude"}


@pytest.mark.parametrize("codex_status", ["limited", "near_limit"])
def test_shared_model_uses_openrouter_when_codex_constrained(config, monkeypatch, codex_status):
    enable_openrouter(config, monkeypatch)
    config["models"]["gpt-6.1-terra"]["engines"]["openrouter"] = "vendor/shared"
    config["routing"]["implementation"]["standard"]["models"] = ["gpt-6.1-terra"]
    s = state(codex=codex_status, codex_pct=0)
    offered = route("implementation", "standard", config, s, task_key="task")
    assert offered["engine"] == ("none" if codex_status == "limited" else "codex")
    assert offered["openrouter_offer"]["canonical_model"] == "gpt-6.1-terra"
    s["openrouter_approvals"] = {"task": now_iso()}
    result = route("implementation", "standard", config, s, task_key="task")
    assert (result["engine"], result["canonical_model"]) == ("openrouter", "gpt-6.1-terra")


def test_shared_model_uses_openrouter_when_codex_excluded(config, monkeypatch):
    enable_openrouter(config, monkeypatch)
    config["models"]["gpt-6.1-terra"]["engines"]["openrouter"] = "vendor/shared"
    config["routing"]["implementation"]["standard"]["models"] = ["gpt-6.1-terra"]
    s = state()
    assert "openrouter_offer" in route("implementation", "standard", config, s, task_key="task", exclude=("codex",))
    s["openrouter_approvals"] = {"task": now_iso()}
    result = route("implementation", "standard", config, s, task_key="task", exclude=("codex",))
    assert (result["engine"], result["canonical_model"]) == ("openrouter", "gpt-6.1-terra")


def or_first(config, monkeypatch, role, task_route, score=60, only=False):
    """OpenRouter on, with an OpenRouter-only model first in a row (like the shipped DeepSeek rows)."""
    enable_openrouter(config, monkeypatch)
    config["models"]["or-model"]["score"] = score
    models = config["routing"][role][task_route]["models"]
    models[:] = ["or-model"] if only else ["or-model"] + [m for m in models if m != "or-model"]


def test_subscription_model_beats_cheaper_openrouter_model(config, monkeypatch):
    or_first(config, monkeypatch, "scout", "complex")
    result = route("scout", "complex", config, state())
    assert (result["engine"], result["model"]) == ("claude", "haiku")
    assert "openrouter_offer" not in result


def test_review_prefers_subscription_over_openrouter(config, monkeypatch):
    or_first(config, monkeypatch, "review", "complex", score=90)
    result = route("review", "complex", config, state(), implementation_model="sonnet")
    assert result["engine"] in ("claude", "codex")
    assert "openrouter_offer" not in result


def test_task_approval_never_covers_the_reviewer(config, monkeypatch):
    """The OpenRouter reviewer is always its own question, even after a yes for the task."""
    or_first(config, monkeypatch, "review", "complex", score=99, only=True)
    s = state()
    s["openrouter_approvals"] = {"t1": now_iso(), "p1": now_iso()}
    for ids in ({"task_key": "t1"}, {"task_key": "sub", "parent_task_id": "p1"}):
        result = route("review", "complex", config, s, implementation_model="sonnet", **ids)
        assert result["engine"] == "none" and result["openrouter_offer"]["model"] == "vendor/or-model"
    s["openrouter_approvals"]["p1:review"] = now_iso()
    result = route("review", "complex", config, s, task_key="sub", parent_task_id="p1", implementation_model="sonnet")
    assert (result["engine"], result["model"]) == ("openrouter", "vendor/or-model")


def test_fallback_to_openrouter_off_stops_offers_for_low_subscriptions(config, monkeypatch):
    or_first(config, monkeypatch, "scout", "complex")
    config["fallback"] = {"claude_to_openrouter": False, "codex_to_openrouter": False}
    s = state(claude="near_limit", claude_pct=4, codex="limited", codex_pct=0)
    assert "openrouter_offer" not in route("scout", "complex", config, s)
    config["fallback"]["claude_to_openrouter"] = True
    assert "openrouter_offer" in route("scout", "complex", config, s)


def test_fallback_switches_do_not_hide_openrouter_only_rows(config, monkeypatch):
    """Nothing falls back when no subscription serves the row: the offer stays."""
    or_first(config, monkeypatch, "scout", "complex", only=True)
    config["fallback"] = {"claude_to_openrouter": False, "codex_to_openrouter": False}
    assert "openrouter_offer" in route("scout", "complex", config, state())


def test_paused_openrouter_run_stops_new_offers(config, monkeypatch, project):
    """A run paused over budget awaits the owner's continue/stop: no new spend on top."""
    or_first(config, monkeypatch, "scout", "complex", only=True)
    run = project / ".claude" / "orchestrator" / "openrouter-runs" / "20261129T100000-abcdef"
    run.mkdir(parents=True)
    (run / "paused.json").write_text("{}")
    assert "openrouter_offer" not in route("scout", "complex", config, state())


def test_openrouter_only_row_returns_offer(config, monkeypatch):
    or_first(config, monkeypatch, "scout", "complex", only=True)
    result = route("scout", "complex", config, state())
    assert result["engine"] == "none"
    assert result["openrouter_offer"]["model"] == "vendor/or-model"


@pytest.mark.parametrize("claude_pct, offer", [(4, True), (5, True), (6, False)])
def test_low_subscription_quota_offers_openrouter(config, monkeypatch, claude_pct, offer):
    or_first(config, monkeypatch, "scout", "complex")
    result = route("scout", "complex", config, state(claude="near_limit", claude_pct=claude_pct, codex="limited", codex_pct=0))
    assert result["engine"] == "claude"
    assert ("openrouter_offer" in result) == offer


def test_approval_routes_to_openrouter(config, monkeypatch):
    or_first(config, monkeypatch, "scout", "complex")
    s = state(claude="near_limit", claude_pct=4, codex="limited", codex_pct=0)
    s["openrouter_approvals"] = {"t1": now_iso()}
    result = route("scout", "complex", config, s, task_key="t1")
    assert (result["engine"], result["model"]) == ("openrouter", "vendor/or-model")
    assert "openrouter_offer" not in result


def test_parent_approval_covers_subtask(config, monkeypatch):
    or_first(config, monkeypatch, "scout", "complex", only=True)
    s = state()
    s["openrouter_approvals"] = {"p1": now_iso()}
    assert route("scout", "complex", config, s, task_key="sub", parent_task_id="p1")["engine"] == "openrouter"


@pytest.mark.parametrize("stamp", ["2000-01-01T00:00:00+00:00", "x"])
def test_stale_or_unreadable_approval_is_ignored(config, monkeypatch, stamp):
    """A reused task id (plan task "task-1" weeks later) never inherits an old yes."""
    or_first(config, monkeypatch, "scout", "complex", only=True)
    s = state()
    s["openrouter_approvals"] = {"t1": stamp}
    result = route("scout", "complex", config, s, task_key="t1")
    assert result["engine"] == "none" and "openrouter_offer" in result


def test_headless_gets_no_offer(config, monkeypatch):
    or_first(config, monkeypatch, "scout", "complex", only=True)
    result = route("scout", "complex", config, state(), headless=True)
    assert result["engine"] == "none"
    assert "openrouter_offer" not in result


def test_no_offer_when_openrouter_limited(config, monkeypatch):
    or_first(config, monkeypatch, "scout", "complex")
    result = route("scout", "complex", config, state(claude="near_limit", claude_pct=4, codex="limited", codex_pct=0,
                                                     openrouter="limited", openrouter_pct=0))
    assert result["engine"] == "claude"
    assert "openrouter_offer" not in result


def test_excluded_claude_with_codex_limited_offers(config, monkeypatch):
    or_first(config, monkeypatch, "scout", "complex")
    result = route("scout", "complex", config, state(codex="limited", codex_pct=0), exclude=("claude",))
    assert result["engine"] == "none"
    assert result["openrouter_offer"]["model"] == "vendor/or-model"


def test_style_review_never_offers(config, monkeypatch):
    or_first(config, monkeypatch, "style_review", "complex", only=True)
    result = route("style_review", "complex", config, state())
    assert result["engine"] == "none"
    assert "openrouter_offer" not in result


def test_style_reviewer_rides_the_review_yes_not_the_task_yes(config, monkeypatch):
    or_first(config, monkeypatch, "style_review", "complex", only=True)
    s = state()
    s["openrouter_approvals"] = {"t1": now_iso()}
    assert route("style_review", "complex", config, s, task_key="t1")["engine"] == "none"
    s["openrouter_approvals"]["t1:review"] = now_iso()
    assert route("style_review", "complex", config, s, task_key="t1")["engine"] == "openrouter"


def test_adaptive_split_never_picks_openrouter(config, monkeypatch):
    or_first(config, monkeypatch, "implementation", "standard")
    picks = {route("implementation", "standard", config, state(), task_key=f"task-{i}")["engine"] for i in range(50)}
    assert "openrouter" not in picks


def split(config, s, task_route="standard", n=400):
    picks = [route("implementation", task_route, config, s, task_key=f"task-{i}")["engine"] for i in range(n)]
    return picks.count("codex") / n


def test_adaptive_split_follows_headroom(config):
    assert 0.4 < split(config, state(claude_pct=75, codex_pct=75)) < 0.6
    assert split(config, state(claude_pct=95, codex_pct=35)) < 0.25
    assert split(config, state(claude_pct=35, codex_pct=95)) > 0.75


def test_adaptive_split_is_deterministic_and_scoped(config):
    s = state(claude_pct=60, codex_pct=60)
    first = route("implementation", "standard", config, s, task_key="same")
    assert all(route("implementation", "standard", config, s, task_key="same") == first for _ in range(5))
    assert "adaptive split" in first["reason"]
    assert split(config, s, "trivial") == 0 and split(config, s, "critical") == 0
    assert route("implementation", "standard", config, s)["engine"] == "claude", "no task key: no split"


def test_adaptive_split_can_be_turned_off(write_config):
    write_config({"balance": {"mode": "off"}})
    assert split(load_config(), state(claude_pct=30, codex_pct=100)) == 0


@pytest.mark.parametrize("role", ["review", "architecture"])
@pytest.mark.parametrize("headless", [False, True])
def test_default_supercritical_uses_medium_without_human_review(config, role, headless):
    result = route(role, "supercritical", config, state(), "t1", headless=headless)
    assert (result["effort"], result["requires_human_review"]) == ("medium", False)


def test_recorded_effort_wins_for_default_row(config):
    s = {**state(), "supercritical_efforts": {"t1": "high"}}
    assert route("review", "supercritical", config, s, "t1")["effort"] == "high"
    # The override is for the top-model rows only; cheap helper roles keep their row effort.
    assert route("scout", "supercritical", config, s, "t1")["effort"] == "low"


def test_every_parent_approval_covers_a_split_subtask(config, monkeypatch):
    or_first(config, monkeypatch, "scout", "complex", only=True)
    s = state()
    s["openrouter_approvals"] = {"gp": now_iso()}  # the workflow's own parent, not the sub-task's direct parent
    assert route("scout", "complex", config, s, task_key="p1.t1", parent_task_id=["p1", "gp"])["engine"] == "openrouter"


def test_effort_comes_from_the_first_parent_that_has_one(config):
    s = {**state(), "supercritical_efforts": {"gp": "high"}}
    r = route("architecture", "supercritical", config, s, "p1.t1", parent_task_id=["p1", "gp"], permission_mode="default")
    assert r["effort"] == "high"

def test_default_row_inherits_parent_effort_in_any_permission_mode(config):
    s = {**state(), "supercritical_efforts": {"p": "xhigh"}}
    r = route("architecture", "supercritical", config, s, "t2", parent_task_id="p", permission_mode="default")
    assert r["effort"] == "xhigh"


def test_opt_in_ask_row_keeps_ask_flow(config):
    config["routing"]["review"]["supercritical"]["effort"] = "ask"
    config["routing"]["architecture"]["supercritical"]["effort"] = "ask"
    assert route("review", "supercritical", config, state(), "t1")["effort"] == "ask"
    s = {**state(), "supercritical_efforts": {"p": "xhigh"}}
    assert route("review", "supercritical", config, s, "t2", parent_task_id="p", permission_mode="auto")["effort"] == "xhigh"
    r = route("architecture", "supercritical", config, state(), "t2", headless=True)
    assert r["effort"] == "" and r["requires_human_review"] is True and r["engine"] != "none"
    assert "human must choose" in r["reason"]


def test_supercritical_architect_is_top_model(config):
    assert route("architecture", "supercritical", config, state(), "t1")["canonical_model"] == "fable"


def test_unavailable_engine_routes_like_a_disabled_one(config):
    st = state()
    st["codex"]["status"] = "unavailable"
    for role in ("implementation", "review", "scout"):
        assert route(role, "complex", config, st, implementation_model="sonnet")["engine"] != "codex", role
    assert "codex is unavailable" in route("review", "complex", config, st, implementation_model="sonnet")["reason"]


def test_openrouter_still_routes_with_codex_logged_out(config, monkeypatch):
    """OpenRouter needs the Codex CLI installed, not a Codex login: a logged-out Codex leaves it routable, after a yes."""
    enable_openrouter(config, monkeypatch)
    s = state(claude="limited", claude_pct=0, codex="unavailable")
    assert route("implementation", "standard", config, s, task_key="t1")["openrouter_offer"]
    s["openrouter_approvals"] = {"t1": now_iso()}
    assert route("implementation", "standard", config, s, task_key="t1")["engine"] == "openrouter"
