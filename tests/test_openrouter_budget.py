import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

import openrouter_budget as ob
import pytest
from conftest import TEMPLATE
from engine_state import ConfigError, load_config, load_state, sync_usage
from engine_state import main as engine_state_main
from usage_sources import observation, openrouter_models, openrouter_usage

MID_MONTH = datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp()
DAY = 86400


def snap(observed_at=MID_MONTH, **kw):
    return {"usage_daily": 0, "usage_weekly": 0, "usage_monthly": 0, "limit": None,
            "limit_remaining": None, "limit_reset": None, "observed_at": observed_at, **kw}


def budget():
    return ob.caps(240)


def enable(config, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret")
    config["engines"]["openrouter"] = True
    config["openrouter"]["budget"] = budget()
    return config


def test_caps_from_yearly():
    assert ob.caps(240) == {"yearly_usd": 240, "monthly_usd": 20.0, "weekly_usd": 9.23, "daily_usd": 1.97}


def test_pace_ahead_is_near_limit_not_limited():
    obs = observation(ob.windows(snap(usage_monthly=15), budget(), MID_MONTH, 25), MID_MONTH, "t", MID_MONTH)
    assert 0 < obs["remaining_pct"] < 25


def pace_remaining(spent):
    return observation(ob.windows(snap(usage_monthly=spent), budget(), MID_MONTH, 25), MID_MONTH, "t", MID_MONTH)["remaining_pct"]


def test_even_pace_reads_healthy():
    even = 20 * 14.5 / 30  # monthly cap x elapsed fraction of November at MID_MONTH
    assert pace_remaining(even) >= 25, "at or under an even pace is healthy"
    assert pace_remaining(even * 1.25) < 25, "well ahead of pace is near limit"


def test_spent_daily_cap_is_limited():
    assert ob.cap_spent(snap(usage_daily=2.0), budget(), MID_MONTH) is True
    assert ob.cap_spent(snap(usage_monthly=15), budget(), MID_MONTH) is False
    assert ob.cap_spent(snap(limit_remaining=0), budget(), MID_MONTH) is True


def test_stale_key_limit_ignored_after_its_reset():
    stale = MID_MONTH - 2 * DAY
    assert ob.cap_spent(snap(observed_at=stale, limit_remaining=0, limit_reset="daily"), budget(), MID_MONTH) is False
    assert ob.cap_spent(snap(observed_at=stale, limit_remaining=0, limit_reset="monthly"), budget(), MID_MONTH) is True
    assert ob.cap_spent(snap(observed_at=stale, limit_remaining=0), budget(), MID_MONTH) is True


def test_previous_day_spend_does_not_count_today():
    old = snap(observed_at=MID_MONTH - 2 * DAY, usage_daily=5)
    assert ob.windows(old, budget(), MID_MONTH)[0][0] == 0


def test_window_resets_are_utc_boundaries():
    _, week, month, _ = ob.windows(snap(), budget(), MID_MONTH)
    assert datetime.fromtimestamp(week[1], timezone.utc) == datetime(2026, 11, 16, tzinfo=timezone.utc)  # Monday
    assert datetime.fromtimestamp(month[1], timezone.utc) == datetime(2026, 12, 1, tzinfo=timezone.utc)


def test_zero_caps_are_skipped():
    assert ob.windows(snap(), {"daily_usd": 0, "weekly_usd": 0, "monthly_usd": 0}, MID_MONTH) == []


def test_over_soft_cap():
    assert ob.over_soft_cap(snap(usage_daily=2), budget()) == "daily"
    assert ob.over_soft_cap(snap(usage_weekly=10), budget()) == "weekly"
    assert ob.over_soft_cap(snap(), budget()) is None


def test_no_snapshot_means_no_observation(project, monkeypatch):
    assert openrouter_usage(enable(load_config(), monkeypatch)) is None


def test_disabled_openrouter_has_no_observation(project):
    ob.write_snapshot({"usage_daily": 1}, MID_MONTH)
    assert openrouter_usage(load_config(), MID_MONTH) is None


def test_snapshot_never_contains_key():
    ob.write_snapshot({"usage_daily": 1, "label": "sk-or-v1-abc", "key": "sk-or-v1-abc"}, MID_MONTH)
    text = ob.usage_file().read_text()
    assert "sk-or" not in text and json.loads(text)["observed_at"] == MID_MONTH


def test_sync_applies_openrouter_observation(project, monkeypatch):
    config = enable(load_config(), monkeypatch)
    ob.write_snapshot({"usage_daily": 5}, MID_MONTH)
    state = load_state()
    assert sync_usage(state, config, {"openrouter": openrouter_usage(config, MID_MONTH)})
    assert state["openrouter"]["status"] == "limited"


def test_models_cache():
    assert openrouter_models() is None
    ob.models_file().write_text(json.dumps({"models": ["a/b"]}))
    assert openrouter_models() == {"a/b"}


def test_status_names_routed_models_the_cached_list_lacks(project, monkeypatch, write_config, capsys):
    def status():
        assert engine_state_main(["status"]) == 0
        captured = capsys.readouterr()
        json.loads(captured.out)  # warnings never touch the JSON on stdout
        return captured.err

    monkeypatch.setenv("ORCHESTRATOR_DEFAULT_CONFIG", str(TEMPLATE))  # the shipped rows, Jev included
    write_config({"engines": {"openrouter": True}})
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret")
    assert "model list" not in status()  # no cache: nothing is skipped
    slugs = {m["engines"]["openrouter"] for m in load_config()["models"].values() if "openrouter" in m["engines"]}
    ob.models_file().write_text(json.dumps({"models": sorted(slugs)}))
    assert "model list" not in status()
    old = time.time() - 10 * DAY
    os.utime(ob.models_file(), (old, old))
    assert "10 day(s) old" in status()
    ob.models_file().write_text(json.dumps({"models": sorted(slugs - {"~typesafe/jev-latest"})}))
    err = status()
    assert "lacks jev (~typesafe/jev-latest): not used through OpenRouter in decider.standard" in err and err.count("lacks") == 1
    assert "0 day(s) old" in err and "renamed or removed" in err
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert "model list" not in status()  # OpenRouter is off: its list does not matter


def test_model_list_warning_covers_type_rows_and_odd_configs(project, monkeypatch, write_config, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret")
    monkeypatch.setenv("ORCHESTRATOR_DEFAULT_CONFIG", str(TEMPLATE))
    config = json.loads(TEMPLATE.read_text())
    models = {"typed": {"score": 50, "engines": {"openrouter": "v/typed"}}, "bare": {"score": 50}}
    scout = config["routing"]["scout"]["standard"]
    row = {**scout, "models": [*scout["models"], "bare"], "types": {"frontend": {"models": ["typed"], "effort": "low"}}}
    write_config({"engines": {"openrouter": True}, "models": models,
                  "routing": {"scout": {"standard": row}, "decider": {"complex": {"models": ["gone"], "effort": "low"}}}})
    ob.models_file().write_text(json.dumps({"models": []}))
    assert engine_state_main(["status"]) == 0  # no engines key, unknown model in an unused row: valid configs
    captured = capsys.readouterr()
    assert json.loads(captured.out)["openrouter"]
    assert "lacks typed (v/typed): not used through OpenRouter in scout.standard\n" in captured.err
    assert "bare" not in captured.err and "gone" not in captured.err


def test_refresh_and_verify_use_the_api(project, monkeypatch, fake_openrouter, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret")
    fake_openrouter.models = [{"id": "x/y"}]
    fake_openrouter.key_data.update(usage_daily=3, limit=20, limit_reset="monthly", label="sk-or-v1-secret")
    assert ob.main(["refresh"]) == 0
    assert openrouter_models() == {"x/y"}
    assert ob.read_snapshot()["usage_daily"] == 3
    assert "sk-or" not in ob.usage_file().read_text()
    capsys.readouterr()
    assert ob.main(["verify"]) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["key_valid"] is True and "sk-or" not in out


def test_verify_fails_without_key(project, fake_openrouter):
    assert ob.main(["verify"]) == 1


def test_fake_server_rejects_missing_bearer(fake_openrouter):
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(fake_openrouter.base + "/key")
    assert exc.value.code == 401


def limited_state():
    state = load_state()
    state["openrouter"].update(status="limited", remaining_pct=0, last_checked="2026-11-15T12:00:00+00:00")
    return state


def test_limited_openrouter_recovers_after_its_window_rolls_over(project, monkeypatch):
    config = enable(load_config(), monkeypatch)
    ob.write_snapshot({"usage_daily": 2.0, "usage_weekly": 2.0, "usage_monthly": 2.0}, MID_MONTH - DAY)  # yesterday's cap
    state = limited_state()
    assert sync_usage(state, config, {"openrouter": openrouter_usage(config, MID_MONTH)})
    assert state["openrouter"]["status"] == "healthy"


def test_limited_openrouter_stays_limited_while_a_cap_is_spent(project, monkeypatch):
    config = enable(load_config(), monkeypatch)
    ob.write_snapshot({"usage_weekly": 9.5}, MID_MONTH - DAY)  # the weekly cap still binds today
    state = limited_state()
    sync_usage(state, config, {"openrouter": openrouter_usage(config, MID_MONTH)})
    assert state["openrouter"]["status"] == "limited"
    ob.write_snapshot({"usage_daily": 0.5}, MID_MONTH - 3600)  # same day, before the limit was marked
    sync_usage(state, config, {"openrouter": openrouter_usage(config, MID_MONTH)})
    assert state["openrouter"]["status"] == "limited"


MGMT_KEY = "sk-or-v1-mgmt-secret"


def management_key(tmp_path, monkeypatch, key=MGMT_KEY):
    path = tmp_path / "openrouter.key"
    path.write_text(f"# management key\n\n{key}\n")
    path.chmod(0o600)
    monkeypatch.setenv("OPENROUTER_MANAGEMENT_KEY_FILE", str(path))
    return path


def test_refresh_caches_credits_and_status_shows_them(project, monkeypatch, fake_openrouter, tmp_path, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret")
    management_key(tmp_path, monkeypatch)
    assert ob.main(["refresh"]) == 0
    cached = ob.read_credits()
    assert round(cached["left"], 2) == 76.62 and cached["total_credits"] == 100.0
    capsys.readouterr()
    engine_state_main(["status"])
    assert "credits $76.62 left of $100.00 (checked " in capsys.readouterr().err


def test_without_management_file_there_is_no_credits_call(project, monkeypatch, fake_openrouter, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret")
    fake_openrouter.credits_status = 500  # would be reported if /credits were called
    assert ob.main(["refresh"]) == 0
    assert capsys.readouterr().err == "" and not ob.credits_file().exists()
    assert ob.main(["verify"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "credits" not in out and "credits_error" not in out


def test_low_credits_limit_or_near_limit_the_engine(project, monkeypatch, tmp_path):
    config = enable(load_config(), monkeypatch)
    config["openrouter"]["budget"]["per_run_usd"] = 1
    management_key(tmp_path, monkeypatch)
    ob.write_snapshot({"usage_daily": 0}, MID_MONTH)
    state = load_state()
    ob.write_credits({"total_credits": 100, "total_usage": 99.5}, MID_MONTH)  # $0.50 left, under the $1 run cap
    assert sync_usage(state, config, {"openrouter": openrouter_usage(config, MID_MONTH)})
    assert state["openrouter"]["status"] == "limited"
    assert state["openrouter"]["last_error"] == "out of credits ($0.50 left)"
    ob.write_credits({"total_credits": 100, "total_usage": 96}, MID_MONTH)  # $4 left: under the $5 threshold
    sync_usage(state, config, {"openrouter": openrouter_usage(config, MID_MONTH)})
    assert state["openrouter"]["status"] == "near_limit" and state["openrouter"]["last_error"] is None
    ob.write_credits({"total_credits": 100, "total_usage": 10}, MID_MONTH)
    sync_usage(state, config, {"openrouter": openrouter_usage(config, MID_MONTH)})
    assert state["openrouter"]["status"] == "healthy"


def test_rejected_management_key_is_reported_and_runs_continue(project, monkeypatch, fake_openrouter, tmp_path, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret")
    management_key(tmp_path, monkeypatch, key="sk-or-v1-revoked")
    assert ob.main(["verify"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["key_valid"] is True
    assert out["credits_error"] == "management key rejected (expired or revoked)"


def test_rate_limit_keeps_last_cached_credits(project, monkeypatch, fake_openrouter, tmp_path, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret")
    management_key(tmp_path, monkeypatch)
    ob.write_credits({"total_credits": 100, "total_usage": 20}, 1000.0)
    fake_openrouter.credits_status = 429
    assert ob.main(["refresh"]) == 0
    assert "credits check failed: HTTP 429" in capsys.readouterr().err
    assert ob.read_credits()["observed_at"] == 1000.0 and ob.read_credits()["left"] == 80


def test_management_key_is_never_printed_or_cached(project, monkeypatch, fake_openrouter, tmp_path, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secret")
    management_key(tmp_path, monkeypatch)
    ob.main(["refresh"])
    ob.main(["verify"])
    engine_state_main(["status"])
    fake_openrouter.credits_status = 429
    ob.main(["refresh"])
    output = capsys.readouterr()
    assert MGMT_KEY not in output.out + output.err
    for path in (ob.usage_file(), ob.credits_file(), ob.models_file(), project / ".claude" / "engine-state.json"):
        assert not path.exists() or MGMT_KEY not in path.read_text()


def test_management_key_reader_skips_comments_and_warns_when_shared(tmp_path, capsys):
    path = tmp_path / "openrouter.key"
    path.write_text("# comment\n\n  sk-or-v1-abc  \n")
    path.chmod(0o644)
    assert ob.read_management_key(path) == "sk-or-v1-abc"
    assert "readable by other users" in capsys.readouterr().err


def test_management_key_file_must_be_a_string(project):
    (project / ".claude" / "orchestrator.config.json").write_text(json.dumps({"openrouter": {"management_key_file": 5}}))
    with pytest.raises(ConfigError):
        load_config()


def test_credits_only_setup_recovers_after_a_top_up(project, monkeypatch, tmp_path):
    config = enable(load_config(), monkeypatch)
    config["openrouter"]["budget"] = {"per_run_usd": 1}  # no pace caps: only credits can constrain
    management_key(tmp_path, monkeypatch)
    state = load_state()
    ob.write_credits({"total_credits": 100, "total_usage": 99.8}, MID_MONTH - 3600)
    assert sync_usage(state, config, {"openrouter": openrouter_usage(config, MID_MONTH)})
    assert state["openrouter"]["status"] == "limited"
    ob.write_credits({"total_credits": 200, "total_usage": 99.8}, MID_MONTH)  # topped up later
    assert sync_usage(state, config, {"openrouter": openrouter_usage(config, MID_MONTH)})
    assert state["openrouter"]["status"] == "healthy" and state["openrouter"]["last_error"] is None


def test_key_call_refuses_redirects(fake_openrouter):
    with pytest.raises(urllib.error.HTTPError) as exc:
        ob._get("/redirect", 5, "sk-or-v1-mgmt")
    assert exc.value.code == 302


def test_http_level_errors_are_reported_without_a_traceback(project, monkeypatch, tmp_path, capsys):
    import http.client
    monkeypatch.setattr(ob, "fetch_credits", lambda key: (_ for _ in ()).throw(http.client.IncompleteRead(b"")))
    management_key(tmp_path, monkeypatch)
    assert ob.refresh_credits(load_config(), MID_MONTH) == "credits check failed: IncompleteRead"


def test_low_credits_threshold_must_be_a_number(project):
    (project / ".claude" / "orchestrator.config.json").write_text(
        json.dumps({"thresholds": {"openrouter_low_credits_usd": "5"}}))
    with pytest.raises(ConfigError):
        load_config()
