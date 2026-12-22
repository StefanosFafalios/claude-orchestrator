#!/usr/bin/env python3
"""OpenRouter spend pacing and the account-level key/model caches.

The key snapshot (``GET /key``), the model list (``GET /models``) and, when a management key
file is configured, the account credits (``GET /credits``) are cached under
``~/.cache/cost-aware-orchestrator`` and shared by all projects. Hooks read only the
caches; ``verify`` and ``refresh`` are the only network entry points. Windows are UTC.
"""

from __future__ import annotations

import argparse
import calendar
import http.client
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

CACHE_DIR = Path.home() / ".cache" / "cost-aware-orchestrator"
CREDITS_FILE_NAME = "openrouter-credits.json"
MODELS_STALE_DAYS = 7
SNAPSHOT_FIELDS = ("usage_daily", "usage_weekly", "usage_monthly", "limit", "limit_remaining", "limit_reset")


def caps(yearly_usd: float) -> dict:
    """Monthly is an even twelfth; weekly and daily allow 2x and 3x their even share."""
    return {
        "yearly_usd": yearly_usd,
        "monthly_usd": round(yearly_usd / 12, 2),
        "weekly_usd": round(yearly_usd / 52 * 2, 2),
        "daily_usd": round(yearly_usd / 365 * 3, 2),
    }


def api_base() -> str:
    return (os.environ.get("OPENROUTER_API_BASE") or "https://openrouter.ai/api/v1").rstrip("/")


def usage_file() -> Path:
    return Path(os.environ.get("ORCHESTRATOR_OPENROUTER_USAGE_FILE") or CACHE_DIR / "openrouter-key.json")


def models_file() -> Path:
    return Path(os.environ.get("ORCHESTRATOR_OPENROUTER_MODELS_FILE") or CACHE_DIR / "openrouter-models.json")


def credits_file() -> Path:
    return usage_file().with_name(CREDITS_FILE_NAME)  # next to the key snapshot, so tests isolate both


def management_key_file(config: dict) -> Path | None:
    """Where the read-only management key lives; the env var overrides the config key."""
    raw = os.environ.get("OPENROUTER_MANAGEMENT_KEY_FILE") or config.get("openrouter", {}).get("management_key_file")
    return Path(raw).expanduser() if raw else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would resend the Authorization header to another host, so key calls refuse it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # urllib then raises HTTPError with the 3xx code


def _get(path: str, timeout: float, key: str | None = None):
    request = urllib.request.Request(api_base() + path)
    if key:
        request.add_header("Authorization", f"Bearer {key}")
        opener = urllib.request.build_opener(_NoRedirect).open
    else:
        opener = urllib.request.urlopen
    with opener(request, timeout=timeout) as response:
        body = json.loads(response.read().decode("utf-8"))
    data = body.get("data") if isinstance(body, dict) else None
    if data is None:
        raise ValueError(f"unexpected response from {path}")
    return data


def fetch_key(key: str, timeout: float = 10) -> dict:
    data = _get("/key", timeout, key)
    if not isinstance(data, dict):
        raise ValueError("unexpected /key response")
    return data


def fetch_models(timeout: float = 30) -> list:
    # Plain /models lists only text models, which would hide the decider's decisions model (Jev).
    data = _get("/models?output_modalities=text,decisions", timeout)
    if not isinstance(data, list):
        raise ValueError("unexpected /models response")
    return data


def fetch_credits(management_key: str, timeout: float = 10) -> dict:
    """``GET /credits`` takes only a management key; an inference key gets 403."""
    data = _get("/credits", timeout, management_key)
    if not isinstance(data, dict) or not all(isinstance(data.get(f), (int, float)) for f in ("total_credits", "total_usage")):
        raise ValueError("unexpected /credits response")
    return data


def read_management_key(path: Path) -> str | None:
    """First line that is neither blank nor a ``#`` comment. Warns, but still reads, when others can read it."""
    try:
        mode = path.stat().st_mode
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return None
    if mode & 0o077:
        print(f"warning: {path} is readable by other users; run chmod 600 on it", file=sys.stderr)
    return next((line.strip() for line in lines if line.strip() and not line.strip().startswith("#")), None)


def _write_json(path: Path, payload) -> None:
    """Atomic write: temporary file in the same directory, then rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".openrouter.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_snapshot(data: dict, now: float) -> None:
    """Keep only the spend fields; the key and its label are never stored."""
    snapshot = {name: data.get(name) for name in SNAPSHOT_FIELDS}
    snapshot["observed_at"] = now
    _write_json(usage_file(), snapshot)


def read_snapshot() -> dict | None:
    try:
        data = json.loads(usage_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("observed_at"), (int, float)) else None


def write_credits(data: dict, now: float) -> dict:
    """Keep only the account totals and what is left; the management key is never stored."""
    cached = {"total_credits": float(data["total_credits"]), "total_usage": float(data["total_usage"]),
              "observed_at": now}
    cached["left"] = cached["total_credits"] - cached["total_usage"]
    _write_json(credits_file(), cached)
    return cached


def read_credits() -> dict | None:
    try:
        data = json.loads(credits_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ok = isinstance(data, dict) and all(isinstance(data.get(f), (int, float))
                                        for f in ("total_credits", "left", "observed_at"))
    return data if ok else None


def refresh_credits(config: dict, now: float) -> str | None:
    """Cache the account credits when a management key file is configured and present.

    Returns an error message on failure and keeps the last cached credits. Only ``verify`` and
    ``refresh`` call this; a failure never blocks a run.
    """
    path = management_key_file(config)
    if path is None or not path.is_file():
        return None
    key = read_management_key(path)
    if key is None:
        return "management key file has no key"
    try:
        write_credits(fetch_credits(key), now)
    except urllib.error.HTTPError as exc:  # before OSError: HTTPError is one
        if exc.code in (401, 403):
            return "management key rejected (expired or revoked)"
        return f"credits check failed: HTTP {exc.code}"
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return f"credits check failed: {type(exc).__name__}"  # never str(exc): keep the key out of messages
    return None


def credits_status(config: dict) -> dict | None:
    """Limited or near limit from the cached credits; ``None`` without a management key file or a cache."""
    path, cached = management_key_file(config), read_credits()
    if path is None or not path.is_file() or cached is None:
        return None
    left = float(cached["left"])
    per_run = _num(config["openrouter"]["budget"].get("per_run_usd"))
    if left <= 0 or left < per_run:
        status, reason = "limited", f"out of credits (${left:.2f} left)"
    elif left < config["thresholds"]["openrouter_low_credits_usd"]:
        status, reason = "near_limit", None
    else:
        status, reason = "healthy", None
    return {"status": status, "reason": reason, "observed_at": float(cached["observed_at"])}


def credits_line(config: dict) -> str | None:
    """Human status line for the cached credits, e.g. ``credits $76.62 left of $100.00 (checked 14:05)``."""
    path, cached = management_key_file(config), read_credits()
    if path is None or not path.is_file() or cached is None:
        return None
    checked = time.strftime("%H:%M", time.localtime(cached["observed_at"]))
    return f"credits ${cached['left']:.2f} left of ${cached['total_credits']:.2f} (checked {checked})"


def model_list_lines(config: dict) -> list[str]:
    """Status warnings: routed models the cached list lacks (the router skips them on OpenRouter) and an old list."""
    import model_map
    from usage_sources import openrouter_models
    available = openrouter_models()
    if available is None:  # no cache: the router skips nothing
        return []
    days = int((time.time() - models_file().stat().st_mtime) // 86400)
    skipped: dict = {}
    for role in model_map.ROLES:
        for route, entry in config["routing"].get(role, {}).items():
            if (role, route) in model_map.UNUSED:
                continue
            for model in sorted(model_map._named_models(entry)):  # type rows included
                slug = config["models"].get(model, {}).get("engines", {}).get("openrouter")
                if slug and slug not in available:
                    skipped.setdefault(f"{model} ({slug})", []).append(f"{role}.{route}")
    lines = [f"OpenRouter model list lacks {name}: not used through OpenRouter in {', '.join(rows)}" for name, rows in skipped.items()]
    if skipped or days >= MODELS_STALE_DAYS:
        lines.append(f"OpenRouter model list is {days} day(s) old: run openrouter_budget.py refresh"
                     + ("; a model still missing after that was renamed or removed" if skipped else ""))
    return lines


def _num(value) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def window_starts(now: float) -> tuple:
    """UTC start of the current day, week (Monday) and month."""
    day = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return day, day - timedelta(days=day.weekday()), day.replace(day=1)


def windows(snapshot: dict, budget: dict, now: float, near_limit_pct: float = 25) -> list:
    """``(used_pct, resets_at)`` for day, week and month, then the monthly pace window.

    Spending at an even pace lands on the ``near_limit_pct`` line, so it still reads healthy.
    """
    t = datetime.fromtimestamp(now, timezone.utc)
    day, week, month = window_starts(now)
    days_in_month = calendar.monthrange(t.year, t.month)[1]
    observed = snapshot["observed_at"]
    out = []
    for field, cap_name, start, end in (
        ("usage_daily", "daily_usd", day, day + timedelta(days=1)),
        ("usage_weekly", "weekly_usd", week, week + timedelta(days=7)),
        ("usage_monthly", "monthly_usd", month, month + timedelta(days=days_in_month)),
    ):
        cap = _num(budget.get(cap_name))
        if cap > 0:
            # Spend observed before this window began belongs to the previous one.
            spent = _num(snapshot.get(field)) if observed >= start.timestamp() else 0.0
            out.append((100 * spent / cap, end.timestamp()))
    monthly = _num(budget.get("monthly_usd"))
    if monthly > 0:
        # Spending ahead of the calendar reads as near limit before the hard cap bites; a day of
        # grace keeps the first hours of a month from reading as far ahead.
        elapsed = (now - month.timestamp()) / (days_in_month * 86400)
        allowance = monthly * min(1.0, elapsed + 1 / days_in_month)
        spent = _num(snapshot.get("usage_monthly")) if observed >= month.timestamp() else 0.0
        out.append((min(99.0, (100 - near_limit_pct) * spent / allowance), None))
    return out


def over_soft_cap(snapshot: dict, budget: dict) -> str | None:
    for name, field in (("daily", "usage_daily"), ("weekly", "usage_weekly")):
        cap = _num(budget.get(f"{name}_usd"))
        if cap > 0 and _num(snapshot.get(field)) >= cap:
            return name
    return None


def cap_spent(snapshot: dict, budget: dict, now: float) -> bool:
    """A day/week/month window is used up, or the key's own limit is exhausted."""
    remaining = snapshot.get("limit_remaining")
    # A key limit observed before its own reset no longer applies.
    reset = dict(zip(("daily", "weekly", "monthly"), window_starts(now))).get(snapshot.get("limit_reset"))
    if isinstance(remaining, (int, float)) and remaining <= 0 and not (
            reset and snapshot["observed_at"] < reset.timestamp()):
        return True
    # The pace window has no reset time and is capped at 99, so it never counts as spent.
    return any(used >= 100 for used, reset in windows(snapshot, budget, now) if reset is not None)


def _key(config: dict) -> str:
    return os.environ.get(config["openrouter"]["key_env"], "")


def _cmd_verify(config: dict) -> int:
    key = _key(config)
    if not key:
        print(json.dumps({"key_valid": False, "error": "API key environment variable is not set"}))
        return 1
    try:
        data = fetch_key(key)
    except (OSError, ValueError) as exc:  # HTTPError and URLError are OSErrors
        print(json.dumps({"key_valid": False, "error": str(exc)}))
        return 1
    write_snapshot(data, time.time())
    monthly = config["openrouter"]["budget"].get("monthly_usd")
    out = {
        "key_valid": True,
        "limit": data.get("limit"),
        "limit_reset": data.get("limit_reset"),
        "monthly_cap": monthly,
        "matches": data.get("limit") == monthly and data.get("limit_reset") == "monthly",
        "guardrail_budgets": data.get("budgets"),
    }
    credits_error = refresh_credits(config, time.time())
    if credits_error:
        out["credits_error"] = credits_error
    if management_key_file(config):
        out["credits"] = read_credits()
    print(json.dumps(out))
    return 0


def _cmd_refresh(config: dict) -> int:
    key = _key(config)
    try:
        if key:
            write_snapshot(fetch_key(key), time.time())
        models = [m for m in fetch_models() if isinstance(m, dict) and isinstance(m.get("id"), str)]
        _write_json(models_file(), {
            "models": [m["id"] for m in models],
            "reasoning": [m["id"] for m in models if "reasoning" in (m.get("supported_parameters") or [])]})
    except (OSError, ValueError) as exc:
        print(f"refresh failed: {exc}", file=sys.stderr)
        return 1
    credits_error = refresh_credits(config, time.time())
    if credits_error:  # a warning only: the inference key and models still refreshed
        print(f"credits: {credits_error}", file=sys.stderr)
    return 0


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    caps_parser = sub.add_parser("caps", help="print the monthly/weekly/daily caps for a yearly budget")
    caps_parser.add_argument("--yearly-usd", type=float, required=True)
    sub.add_parser("verify", help="check the API key and cache its spend")
    sub.add_parser("refresh", help="refresh the key and model caches")
    args = parser.parse_args(argv)
    if args.command == "caps":
        print(json.dumps(caps(args.yearly_usd)))
        return 0
    from engine_state import ConfigError, load_config
    try:
        config = load_config()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    return _cmd_verify(config) if args.command == "verify" else _cmd_refresh(config)


if __name__ == "__main__":
    sys.exit(main())
