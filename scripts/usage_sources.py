#!/usr/bin/env python3
"""Observed quota usage from local Claude Code and Codex files. No network access.

- Claude: the status line input JSON (``rate_limits.five_hour`` / ``seven_day``),
  saved by the user's status line command to ``~/.claude/statusline-input.json``
  (override with ``ORCHESTRATOR_CLAUDE_USAGE_FILE``).
- Codex: the newest session log under ``$CODEX_HOME/sessions`` (default ``~/.codex``) that
  carries ``rate_limits.primary`` / ``secondary`` windows.

Each reader returns ``None`` or an observation:
``{"remaining_pct", "observed_at", "resets_at", "windows_reset", "source"}``.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

TAIL_BYTES = 256 * 1024


def claude_usage_file() -> Path:
    return Path(os.environ.get("ORCHESTRATOR_CLAUDE_USAGE_FILE") or Path.home() / ".claude" / "statusline-input.json")


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def codex_models() -> set[str] | None:
    """Return models in Codex's local account cache, or ``None`` when unavailable."""
    try:
        data = json.loads((codex_home() / "models_cache.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return None
    return {model["slug"] for model in models
            if isinstance(model, dict) and isinstance(model.get("slug"), str)}


def codex_models_fetched_at() -> str | None:
    """``fetched_at`` of Codex's local model cache, or ``None`` when absent."""
    try:
        data = json.loads((codex_home() / "models_cache.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("fetched_at") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def openrouter_models(field: str = "models") -> set[str] | None:
    """Model ids from the OpenRouter models cache, or ``None`` when absent.

    ``field="reasoning"`` gives only the ids that accept a reasoning effort (absent in older caches).
    """
    import openrouter_budget
    try:
        data = json.loads(openrouter_budget.models_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    models = data.get(field) if isinstance(data, dict) else None
    if not isinstance(models, list):
        return None
    return {model for model in models if isinstance(model, str)}


def _seconds(value) -> float | None:
    if not isinstance(value, (int, float)):
        return None
    return value / 1000 if value > 1e12 else float(value)  # Accept epoch milliseconds too.


def observation(windows: list, observed_at: float, source: str, now: float) -> dict | None:
    """Combine (used_pct, resets_at) windows; a window past its reset counts as unused."""
    known = [(float(used), _seconds(reset)) for used, reset in windows if isinstance(used, (int, float))]
    if not known:
        return None
    active = [(used, reset) for used, reset in known if reset is None or reset > now]
    # The most-used window binds: its reset, not the soonest one, is when quota returns.
    used, resets_at = max(active, default=(0.0, None), key=lambda window: window[0])
    return {
        "remaining_pct": round(max(0.0, 100.0 - used), 1),
        "observed_at": observed_at,
        "resets_at": resets_at,
        "windows_reset": not active,
        "source": source,
    }


def claude_usage(now: float | None = None) -> dict | None:
    path = claude_usage_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        mtime = path.stat().st_mtime
    except (OSError, ValueError):
        return None
    limits = data.get("rate_limits") if isinstance(data, dict) else None
    if not isinstance(limits, dict):
        return None
    windows = [(w.get("used_percentage"), w.get("resets_at"))
               for w in (limits.get("five_hour"), limits.get("seven_day")) if isinstance(w, dict)]
    return observation(windows, mtime, "claude-statusline", time.time() if now is None else now)


def _codex_logs(home: Path, limit: int = 50) -> list[Path]:
    # Newest first. A new session can log rate limits with no windows, so older logs are needed too.
    # Walk day directories newest first so only the recent logs are stat'ed on every hook call.
    logs: list[Path] = []
    for day in sorted((home / "sessions").glob("*/*/*"), reverse=True):  # sessions/YYYY/MM/DD
        logs.extend(day.glob("*.jsonl"))
        if len(logs) >= limit:
            break
    return sorted(logs, key=_mtime, reverse=True)[:limit]


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:  # Removed since the glob: sorts last, and codex_usage skips it.
        return 0.0


def _find_key(obj, key: str):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for value in obj.values():
            found = _find_key(value, key)
            if found is not None:
                return found
    return None


def codex_usage(now: float | None = None) -> dict | None:
    now = time.time() if now is None else now
    for log in _codex_logs(codex_home()):
        try:
            with log.open("rb") as handle:
                handle.seek(max(0, log.stat().st_size - TAIL_BYTES))
                lines = handle.read().decode("utf-8", errors="replace").splitlines()
            mtime = log.stat().st_mtime
        except OSError:
            continue
        for line in reversed(lines):
            if '"rate_limits"' not in line:
                continue
            try:
                limits = _find_key(json.loads(line), "rate_limits")
            except ValueError:
                continue  # The first line of the tail may be cut mid-record.
            if isinstance(limits, dict):
                windows = [(w.get("used_percent"), w.get("resets_at"))
                           for w in (limits.get("primary"), limits.get("secondary")) if isinstance(w, dict)]
                obs = observation(windows, mtime, "codex-session-log", now)
                if obs is not None:  # Sessions with no windows (null primary/secondary) are skipped.
                    return obs
    return None


def openrouter_usage(config: dict, now: float | None = None) -> dict | None:
    """Spend pace from the cached key snapshot; ``None`` unless OpenRouter is enabled."""
    import openrouter_budget
    from engine_state import engine_enabled
    if not engine_enabled(config, "openrouter"):
        return None
    snapshot = openrouter_budget.read_snapshot()
    now = time.time() if now is None else now
    budget = config["openrouter"]["budget"]
    obs = None
    if snapshot is not None:
        wins = openrouter_budget.windows(snapshot, budget, now, config["thresholds"]["near_limit_pct"])
        obs = observation(wins, snapshot["observed_at"], "openrouter-key-cache", now)
    if obs is not None:
        # The pace window never resets, so a limited OpenRouter would stay limited until a run
        # refreshed the cache, and nothing routes to a limited engine. A snapshot from before
        # today's UTC window with no cap still spent counts as a reset.
        day_start = openrouter_budget.window_starts(now)[0].timestamp()
        obs["windows_reset"] = snapshot["observed_at"] < day_start and not openrouter_budget.cap_spent(snapshot, budget, now)
    credits = openrouter_budget.credits_status(config)
    if credits is None or (credits["status"] == "healthy" and obs is not None):
        return obs
    # Credits are a hard limit on top of the pace windows. The newest of the two observations
    # dates it, so a later refresh (or a cache that stays limited) is applied, not dropped. Healthy
    # credits with no pace observation (no caps, or no snapshot) still report, so a limited state
    # recovers after a top-up instead of staying stale.
    observed = max(snapshot["observed_at"] if snapshot is not None else 0.0, credits["observed_at"])
    if credits["status"] == "limited":
        return {"remaining_pct": 0.0, "observed_at": observed, "resets_at": None, "windows_reset": False,
                "source": "openrouter-credits-cache", "reason": credits["reason"]}
    base = obs or {"remaining_pct": 100.0, "resets_at": None, "windows_reset": False, "source": "openrouter-credits-cache"}
    return dict(base, observed_at=observed, low_credits=credits["status"] == "near_limit")


def observe(config: dict | None = None) -> dict:
    found = {"claude": claude_usage(), "codex": codex_usage()}
    if config is not None:
        found["openrouter"] = openrouter_usage(config)
    return found


if __name__ == "__main__":
    print(json.dumps(observe(), indent=2))
    sys.exit(0)
