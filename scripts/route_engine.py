#!/usr/bin/env python3
"""Choose engine, model and effort for one orchestration role.

Reads the merged configuration and ``.claude/engine-state.json`` and prints JSON:
``{"engine", "model", "effort", "canonical_model", "reason", "requires_human_review",
"scope"}``. ``engine`` is ``claude``, ``codex``, ``openrouter`` or ``none``.

Each role and task route has a routing row of canonical model ids in preference order
(``model_map``); an engine serves a model when the model's ``engines`` map names it.
Reviews take a model other than the implementer's that scores at least as high. With
``balance.mode`` ``adaptive`` and a ``--task-id``, healthy Claude and Codex share balanced
routes in proportion to their distance from the near-limit line.

Subscriptions (Claude, Codex) are prepaid; OpenRouter bills per token and is never picked
without the owner's yes (``engine_state.py approve-openrouter --task-id``). When no
subscription engine above ``thresholds.openrouter_ask_pct`` serves the row, the result
carries ``openrouter_offer`` for the session to ask about.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime

import model_map
from engine_state import (ENGINES, ConfigError, effective_status, engine_enabled, load_config, load_synced_state,
                          project_dir)

DEFAULT_BALANCED = ("standard", "complex")


SUBSCRIPTIONS = ("claude", "codex")
APPROVAL_HOURS = 12  # one working stretch of a task; a reused task id never inherits an old yes
SIMILAR_POINTS = 3  # a reviewer this close to the implementer counts as similar


class Engines:
    """Per-engine availability derived from config and state."""

    def __init__(self, config: dict, state: dict):
        self.config = config
        self.state = state
        # An unavailable engine (logged out, no supported model) routes like a disabled one.
        self.enabled = {e: engine_enabled(config, e) and effective_status(state[e], config) != "unavailable" for e in ENGINES}
        self.status = {e: effective_status(state[e], config) for e in ENGINES if self.enabled[e]}

    def remaining(self, engine: str) -> float:
        return float(self.state[engine].get("remaining_pct", 0))

    def headroom(self, engine: str) -> float:
        """Percentage points above the near-limit line."""
        return max(0.0, self.remaining(engine) - self.config["thresholds"]["near_limit_pct"])

    def fallback_allowed(self, src: str, dst: str) -> bool:
        return bool(self.config.get("fallback", {}).get(f"{src}_to_{dst}", True))


def _none(reason: str, human: bool = True) -> dict:
    return {"engine": "none", "model": "", "effort": "", "canonical_model": "", "reason": reason,
            "requires_human_review": human, "scope": "none"}


def _bucket(task_key: str) -> float:
    """Deterministic position in [0, 1) for a task, so the same task always routes the same way."""
    return int(hashlib.sha256(task_key.encode("utf-8")).hexdigest()[:8], 16) / 2**32


def _pick_weighted(engines: Engines, healthy: list[str], task_key: str) -> tuple[str, str]:
    """Deterministic headroom-weighted choice among healthy engines."""
    rooms = [engines.headroom(e) for e in healthy]
    weights = rooms if sum(rooms) else [1.0] * len(healthy)
    point = _bucket(task_key) * sum(weights)
    for engine, weight in zip(healthy, weights):
        point -= weight
        if point < 0:
            break
    detail = ", ".join(f"{e} {r:g} pts" for e, r in zip(healthy, rooms))
    return engine, f"adaptive split (headroom {detail})"


def _fresh(stamp: str | None) -> bool:
    """An OpenRouter approval holds for ``APPROVAL_HOURS``; an unreadable one never does."""
    try:
        return time.time() - datetime.fromisoformat(stamp).timestamp() < APPROVAL_HOURS * 3600
    except (TypeError, ValueError):
        return False


def _offer(engines: Engines, model_ids: list[str], exclude: tuple) -> tuple[str | None, str]:
    """The row model to offer on OpenRouter and why, or ``(None, "")``."""
    config = engines.config
    if not engines.enabled["openrouter"] or "openrouter" in exclude or engines.status["openrouter"] == "limited":
        return None, ""
    # A run paused over budget awaits the owner's continue/stop (openrouter_run.py): no new spend on top.
    if any((project_dir() / ".claude" / "orchestrator" / "openrouter-runs").glob("*/paused.json")):
        return None, ""
    model = next((m for m in model_ids if model_map.engine_name(config, m, "openrouter")), None)
    if not model:
        return None, ""
    ask = config["thresholds"]["openrouter_ask_pct"]
    subs = [e for e in SUBSCRIPTIONS if engines.enabled[e] and e not in exclude and engines.status[e] != "limited"
            and any(model_map.engine_name(config, m, e) for m in model_ids)]
    if any(engines.remaining(e) > ask for e in subs):
        return None, ""
    # Offering OpenRouter for a row a subscription serves is a fallback: honour fallback.<engine>_to_openrouter.
    serving = [e for e in SUBSCRIPTIONS if engines.enabled[e] and any(model_map.engine_name(config, m, e) for m in model_ids)]
    if serving and not any(engines.fallback_allowed(e, "openrouter") for e in serving):
        return None, ""
    why = f"subscriptions at or below {ask:g}% remaining" if subs else "no subscription engine serves this row"
    if engines.status["openrouter"] == "near_limit":
        why += "; OpenRouter credits near limit"
    return model, why


def _select(engines: Engines, model_ids: list[str], task_key: str | None = None, split: bool = False,
            exclude: tuple = (), route_name: str = "", allow_openrouter: bool = False) -> dict | None:
    """Pick the engine and model for a preference-ordered model list, or None (an offer may remain)."""
    offer, why = _offer(engines, model_ids, exclude)
    if offer and allow_openrouter:
        return {"engine": "openrouter", "model_id": offer, "reason": f"approved OpenRouter ({why})"}
    picked = _pick(engines, model_ids, task_key, split, exclude, route_name)
    return dict(picked or {}, offer=offer, offer_reason=why) if offer else picked


def _pick(engines: Engines, model_ids: list[str], task_key: str | None, split: bool, exclude: tuple,
          route_name: str) -> dict | None:
    """The best subscription engine and model for the row, or None."""
    config = engines.config
    serving = {}
    for engine in SUBSCRIPTIONS:
        model = next((m for m in model_ids if engines.enabled[engine] and model_map.engine_name(config, m, engine)), None)
        if model:
            serving[engine] = model
    if not serving:
        return None
    # The engine the work belongs to when everything is healthy.
    home = min(serving, key=lambda e: (model_ids.index(serving[e]), ENGINES.index(e)))
    away = home in exclude or engines.status[home] != "healthy"
    candidates = {e: m for e, m in serving.items()
                  if engines.status[e] != "limited" and e not in exclude
                  and not (away and e != home and not engines.fallback_allowed(home, e))}
    if not candidates:
        return None
    healthy = [e for e in candidates if engines.status[e] == "healthy"]
    balance = config.get("balance", {})
    if healthy:
        if (split and task_key and balance.get("mode", "adaptive") == "adaptive" and len(healthy) >= 2
                and route_name in balance.get("routes", DEFAULT_BALANCED)):
            engine, reason = _pick_weighted(engines, healthy, task_key)
        else:
            engine = min(healthy, key=lambda e: model_ids.index(candidates[e]))
            reason = f"{engine} serves {candidates[engine]}" if engine == home else (
                f"{home} is {engines.status[home] if home not in exclude else 'excluded'}; using {engine}")
        return {"engine": engine, "model_id": candidates[engine], "reason": reason}
    engine = max(candidates, key=engines.remaining)
    return {"engine": engine, "model_id": candidates[engine], "scope": "single_atomic_task",
            "reason": f"no healthy engine; {engine} has the most remaining quota ({engines.status[engine]})",
            "requires_human_review": bool(
                config.get("fallback", {}).get("require_human_review_when_both_limited", True))}


def _result(config: dict, picked: dict | None, effort: str, per_model: dict | None = None) -> dict:
    picked = picked or {}
    offer = picked.get("offer")
    if "engine" not in picked:
        result = _none("no engine available (limited, disabled, excluded or fallback not allowed)")
    else:
        result = _engine_result(config, picked, (per_model or {}).get(picked["model_id"], effort))
    if offer:
        result["openrouter_offer"] = {"model": model_map.engine_name(config, offer, "openrouter"), "canonical_model": offer,
                                      "effort": (per_model or {}).get(offer, effort), "reason": picked["offer_reason"]}
    return result


def _engine_result(config: dict, picked: dict, effort: str) -> dict:
    model_id = picked["model_id"]
    return {"engine": picked["engine"], "model": model_map.engine_name(config, model_id, picked["engine"]),
            "effort": effort, "canonical_model": model_id, "reason": picked["reason"],
            "requires_human_review": picked.get("requires_human_review", False),
            "scope": picked.get("scope", "full_task")}


def _implementer(config: dict, name: str) -> str | None:
    """Canonical id for an engine-specific or canonical model name."""
    return next((m for m in (model_map.canonical(config, e, name) for e in ENGINES) if m), None)


def _parents(parent_task_id: str | list | tuple | None) -> list:
    """One parent id or several (a split task: its plan's task, then that task's own parent)."""
    return [parent_task_id] if isinstance(parent_task_id, str) else [p for p in (parent_task_id or ()) if p]


def supercritical_effort(state: dict, task_key: str | None, parent_task_id: str | list | tuple | None,
                         permission_mode: str | None, headless: bool) -> tuple[str, bool]:
    """Effort for an ``ask`` row as ``(effort, requires_human_review)``."""
    efforts = state.get("supercritical_efforts", {})
    if task_key and task_key in efforts:
        return efforts[task_key], False
    auto = permission_mode == "auto"
    inherited = next((p for p in _parents(parent_task_id) if p in efforts), None)
    if auto and inherited:
        return efforts[inherited], False
    if headless:
        return ("medium", False) if auto else ("", True)
    return "ask", False


def _need_human(result: dict, human: bool) -> dict:
    if human and result["engine"] != "none":
        result["requires_human_review"] = True
        result["reason"] += "; a human must choose the supercritical effort"
    return result


def _route(role: str, task_route: str, config: dict, state: dict, task_key: str | None = None,
          implementation_model: str | list | None = None, exclude: tuple = (), parent_task_id: str | None = None,
          permission_mode: str | None = None, headless: bool = False, task_type: str | None = None,
          allow_openrouter: bool = False) -> dict:
    """``implementation_model`` is one model or every model that wrote code (a fix escalation adds
    one); ``"auto"`` derives the implementer from ``task_key``."""
    if (role, task_route) in model_map.UNUSED:
        return _none(f"trivial tasks get no {role.replace('_', ' ')}", human=False)
    if role == "research" and role not in config["routing"]:
        return _none("the config has no routing.research row", human=False)
    engines = Engines(config, state)
    approvals = state.get("openrouter_approvals", {})
    keys = [k for k in (task_key, *_parents(parent_task_id)) if k]  # parent_task_id: one id or several
    allow = allow_openrouter or any(_fresh(approvals.get(k)) for k in keys)
    # The reviewer needs its own yes (``--role review``); ':' never appears in a task id.
    review_allow = any(_fresh(approvals.get(f"{k}:review")) for k in keys)
    entry = dict(model_map.row(config, role, task_route, task_type))
    human = False
    per_model = entry.get("model_effort", {})
    if entry["effort"] == "ask":
        entry["effort"], human = supercritical_effort(state, task_key, parent_task_id, permission_mode, headless)
        per_model = {}
    elif (role, task_route) in model_map.ASK_ALLOWED:  # user-named effort: top-model rows only
        efforts = state.get("supercritical_efforts", {})
        named = next((k for k in keys if k in efforts), None)
        if named:
            per_model = {}
            entry["effort"] = efforts[named]
    models = list(entry["models"])
    if role == "implementation":
        return _result(config, _select(engines, models, task_key, True, tuple(exclude), task_route, allow),
                       entry["effort"], per_model)
    if role == "review":
        writers = [implementation_model] if isinstance(implementation_model, str) else list(implementation_model or [])
        writers = [route("implementation", task_route, config, state, task_key, task_type=task_type,
                         allow_openrouter=allow)["canonical_model"] if w == "auto" else w for w in writers]
        impl_ids = {m for m in (_implementer(config, w) for w in writers if w) if m}
        others = [m for m in models if m not in impl_ids]
        bar = max((model_map.score(config, m) for m in impl_ids), default=None)
        # Stronger first, then a near-equal (top models are kept for supercritical work, so Opus
        # below it gets one), then a weaker, different model flagged for a human: beats no review.
        tiers = [others] if bar is None else [
            [m for m in others if model_map.score(config, m) >= bar],
            [m for m in others if bar - SIMILAR_POINTS <= model_map.score(config, m) < bar], others]
        offer = None
        for i, candidates in enumerate(tiers):
            result = _result(config, _select(engines, candidates, exclude=tuple(exclude), allow_openrouter=review_allow),
                             entry["effort"], per_model)
            offer = offer or result.get("openrouter_offer")
            if result["engine"] != "none":
                if i == 2:
                    result["requires_human_review"] = True
                    result["reason"] += "; no reviewer at least as capable as the implementer"
                break
        # A stronger reviewer offered on OpenRouter beats a silent fall to a weaker one: ask.
        if offer and (result["engine"] == "none" or i == 2):
            result["openrouter_offer"] = offer
        return _need_human(result, human)
    # The style reviewer is a reviewer too: it rides the review yes, never the task's.
    result = _result(config, _select(engines, models, exclude=tuple(exclude),
                                     allow_openrouter=review_allow if role == "style_review" else allow),
                     entry["effort"], per_model)
    if role == "style_review":
        # Skipping style review never needs a human: the main review covers it.
        if not config.get("review", {}).get("split", True):
            return _none("covered by the main review", human=False)
        if result["engine"] == "none" or engines.status[result["engine"]] != "healthy":
            return _none("both engines constrained; main review covers style", human=False)
    return _need_human(result, human)


def route(role: str, task_route: str, config: dict, state: dict, task_key: str | None = None,
          implementation_model: str | list | None = None, exclude: tuple = (), parent_task_id: str | None = None,
          permission_mode: str | None = None, headless: bool = False, task_type: str | None = None,
          allow_openrouter: bool = False) -> dict:
    """Route a role; when an unavailable engine would have served the row, say so in the reason."""
    result = _route(role, task_route, config, state, task_key, implementation_model, exclude, parent_task_id,
                    permission_mode, headless, task_type, allow_openrouter)
    if headless:
        result.pop("openrouter_offer", None)  # nobody to ask
    if result["engine"] == "none":
        return result
    models = model_map.row(config, role, task_route, task_type)["models"]
    gone = [e for e in ENGINES if engine_enabled(config, e) and effective_status(state[e], config) == "unavailable"
            and any(model_map.engine_name(config, m, e) for m in models)]
    return dict(result, reason=result["reason"] + "".join(f"; {e} is unavailable" for e in gone)) if gone else result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--role", choices=model_map.ROLES, required=True)
    parser.add_argument("--task-route", choices=model_map.ROUTES, default="standard")
    parser.add_argument("--task-id", help="stable task key; enables the adaptive split")
    parser.add_argument("--implementation-model", action="append",
                        help="review only: a model that wrote code (engine or canonical name, or 'auto' to derive it "
                             "from --task-id); repeat for each, e.g. after a fix escalation")
    parser.add_argument("--exclude-engine", action="append", default=[], choices=ENGINES,
                        help="never pick this engine (repeatable)")
    parser.add_argument("--parent-task-id", action="append", help="parent task id (approvals, supercritical effort); repeatable")
    parser.add_argument("--permission-mode", help="permission mode of the session (supercritical effort)")
    parser.add_argument("--headless", action="store_true", help="no human available to answer questions")
    parser.add_argument("--task-type", help="optional type (frontend, debug, refactor, tests, docs); others are ignored")
    args = parser.parse_args(argv)
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    result = route(args.role, args.task_route, config, load_synced_state(config), args.task_id,
                   args.implementation_model, tuple(args.exclude_engine), args.parent_task_id,
                   args.permission_mode, args.headless, model_map.task_type(args.task_type))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
