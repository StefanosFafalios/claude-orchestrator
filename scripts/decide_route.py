#!/usr/bin/env python3
"""Cheap tier decider: one OpenRouter call classifies a prompt by the hook rubric.

Usage: decide_route.py [--prompt-file F]  (default: the prompt on stdin)
Exit 0 prints ``{"route", "reason", "model", "confidence", "alternative", "ask", "needs_research"[, "research_query"]}``; the route
never falls below the keyword safety floor, and a ``supercritical`` answer below
``decider.min_confidence`` (default 0.9) becomes ``critical``, with the suggestion in ``reason``.
``ask`` means confidence is below that value and a distinct ``alternative`` remains: the session asks the user.
Exit 3 means "fallback: the session model classifies": OpenRouter is off,
has no key, is constrained or over budget, has no decider row, or the call failed in any
way. A failure here never marks engine state: the decider is advisory and never blocks.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

import openrouter_budget as ob
from classify_task import FLOOR_ROUTES, RUBRIC, classify
from engine_state import effective_status, engine_enabled, load_config, load_synced_state, redact
from model_map import ROUTES, task_type
from route_engine import route

TIMEOUT = 8
MAX_PROMPT_CHARS = 8000
INSTRUCTIONS = (f"Classify the coding task in the user message into one tier. {RUBRIC} "
                'Reply with JSON only: {"route": "<tier>", "confidence": <0..1>, '
                '"alternative": "<next most likely tier>", "type": "<frontend|debug|refactor|tests|docs or general>", '
                '"needs_research": <true only if outside knowledge such as docs or recent facts is needed>, '
                '"research_query": "<generic question, no project names, code or paths; only if needs_research>", '
                '"reason": "<at most 20 words>"}.')


class Fallback(Exception):
    """The decider cannot answer; the session model classifies instead."""


class JevFailure(Fallback):
    """A decisions model call failed: the owner should report it on this project."""


# The plugin's own repository: the Jev fix belongs there, whatever project is being orchestrated.
ISSUE_HINT = ("The Jev decider failed: open a GitHub issue for the fix at "
              "https://github.com/StefanosFafalios/claude-orchestrator/issues")


def decider_route(config: dict, state: dict) -> dict:
    """The routed decider model on OpenRouter; raises ``Fallback`` when it cannot run."""
    if not engine_enabled(config, "openrouter"):
        raise Fallback("OpenRouter is not set up")
    status = effective_status(state["openrouter"], config)
    if status != "healthy":
        raise Fallback(f"OpenRouter is {status}")
    # Cached snapshot only: no /key call on this hot path. cap_spent is window-aware and
    # covers the daily/weekly soft caps too, so a stale snapshot never blocks forever.
    snapshot = ob.read_snapshot()
    if snapshot and ob.cap_spent(snapshot, config["openrouter"]["budget"], time.time()):
        raise Fallback("OpenRouter budget is spent")
    if "decider" not in config["routing"]:
        raise Fallback("the config has no routing.decider row")
    # The owner's standing yes for the decider (2026-11-28): no per-task OpenRouter approval needed.
    picked = route("decider", "standard", config, state, exclude=("claude", "codex"), allow_openrouter=True)
    if picked["engine"] != "openrouter":
        raise Fallback("no decider model is available on OpenRouter")
    return picked


def usable(config: dict, state: dict) -> bool:
    try:
        decider_route(config, state)
    except Fallback:
        return False
    return True


# The rubric as typed criteria for a decisions model (OpenRouter /api/v1/decisions).
DECISION_CRITERIA = {
    "trivial": "conversational, git/commit/push, one-line or config edits",
    "standard": "a well-defined change in a few files",
    "complex": "multi-component, unclear root cause, design work",
    "critical": "security, auth, data/schema, payments, production, irreversible actions",
    "supercritical": "needs frontier reasoning beyond known solutions (best model plans and reviews; never implements)",
}
DECISION_TYPES = {
    "frontend": "user interface or client-side code",
    "debug": "finding or fixing a bug",
    "refactor": "restructuring code without changing behaviour",
    "tests": "writing or fixing tests",
    "docs": "documentation",
    "general": "anything else",
}


def _post(config: dict, path: str, body: dict) -> dict:
    key = os.environ[config["openrouter"]["key_env"]]
    request = urllib.request.Request(ob.api_base() + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _chat_answer(picked: dict, prompt: str, config: dict) -> dict:
    body = {
        "model": picked["model"],
        "messages": [{"role": "system", "content": INSTRUCTIONS},
                     {"role": "user", "content": redact(prompt)[:MAX_PROMPT_CHARS]}],
        "max_tokens": 1000,  # reasoning tokens count too, and vary per call: 300 sometimes left no answer
        "temperature": 0,
        "reasoning": {"effort": picked["effort"]},
    }
    choice = _post(config, "/chat/completions", body)["choices"][0]
    content = choice["message"].get("content")
    if not isinstance(content, str) or "{" not in content:
        raise Fallback(f"the decider gave no answer (finish_reason {choice.get('finish_reason')})")
    return json.loads(content[content.index("{"):content.rindex("}") + 1])


def _decisions_answer(picked: dict, prompt: str, config: dict) -> dict:
    """The fields a chat answer gives, read from the typed answers of a decisions model."""
    body = {
        "model": picked["model"],
        "state": redact(prompt)[:MAX_PROMPT_CHARS],
        "questions": {
            "route": {"type": "choice", "criteria": DECISION_CRITERIA,
                      "instructions": f"Classify the coding task in the state into one tier. {RUBRIC}"},
            "type": {"type": "choice", "criteria": DECISION_TYPES,
                     "instructions": "Pick the kind of coding work the state asks for."},
            "needs_research": {"type": "noul",
                               "instructions": "True only if the task needs outside knowledge, such as docs or recent facts."},
        },
    }
    try:
        payload = _post(config, "/decisions", body)
    except urllib.error.HTTPError as exc:
        # 400 or 404 from the decisions endpoint: the alias or its contract changed. Other errors
        # (key, credits, network, outage) are not the alias's fault and keep the plain message.
        if exc.code in (400, 404):
            raise JevFailure(f"the decisions endpoint answered HTTP {exc.code}") from exc
        raise
    answers = payload.get("answers")
    answers = answers if isinstance(answers, dict) else {}
    route_answer = answers.get("route") if isinstance(answers.get("route"), dict) else {}
    if route_answer.get("type") != "choice" or not isinstance(route_answer.get("choice"), str):
        raise JevFailure(f"the decisions model gave no route answer ({route_answer.get('type', 'none')})")
    decided = route_answer["choice"]
    probabilities = route_answer.get("probabilities") if isinstance(route_answer.get("probabilities"), dict) else {}
    rivals = sorted(((p, k) for k, p in probabilities.items()
                     if k != decided and isinstance(p, (int, float)) and not isinstance(p, bool)), reverse=True)
    research = answers.get("needs_research") if isinstance(answers.get("needs_research"), dict) else {}
    value = research.get("noul")
    needs = research.get("type") == "noul" and isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0.5
    kind = answers.get("type") if isinstance(answers.get("type"), dict) else {}
    return {"route": decided, "confidence": route_answer.get("confidence"),
            "alternative": rivals[0][1] if rivals else None, "reason": "typed answer", "needs_research": needs,
            "type": kind.get("choice") if kind.get("type") == "choice" else None}


def decide(prompt: str, config: dict, state: dict) -> dict:
    picked = decider_route(config, state)
    decisions = config["models"].get(picked["canonical_model"], {}).get("api") == "decisions"
    answer = _decisions_answer(picked, prompt, config) if decisions else _chat_answer(picked, prompt, config)
    decided = answer.get("route")
    if decided not in ROUTES:
        raise (JevFailure if decisions else Fallback)(f"invalid route {decided!r}")
    raw_decided = decided
    reason = f"decider ({picked['model']}): {str(answer.get('reason', ''))[:200]}"
    confidence = answer.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or confidence != confidence:
        confidence = 0.0  # conservative: no usable confidence means ask
    confidence = min(max(float(confidence), 0.0), 1.0)  # off-scale: the nearest valid value
    alternative = answer.get("alternative")
    raw_alternative = alternative
    if alternative not in ROUTES or alternative == decided:
        alternative = ROUTES[ROUTES.index(decided) + 1] if decided != ROUTES[-1] else None
    min_confidence = config.get("decider", {}).get("min_confidence", 0.9)
    # The route is a binding floor: an unsure prompt-only guess must not force the top model.
    # The session may still raise to supercritical from context.
    if decided == "supercritical":
        # Either it stands, or critical sits between the model's candidates: nothing to ask.
        if confidence < min_confidence:
            decided = "critical"
        alternative = None
    elif alternative == "supercritical":  # also the synthesised default above a critical route
        alternative = "critical"
    # Only what the model actually said, and only when the route does not already say it.
    if decided != "supercritical" and "supercritical" in (raw_decided, raw_alternative):
        reason = f"{reason}; suggests supercritical"
    floor = classify(prompt)  # the raw prompt: redaction would hide credential keywords
    if floor["route"] in FLOOR_ROUTES and ROUTES.index(decided) < ROUTES.index(floor["route"]):
        decided, reason = floor["route"], f"{reason}; keyword floor over decider's {decided}: {floor['reason']}"
    if alternative is not None and (alternative == decided or (
            floor["route"] in FLOOR_ROUTES and ROUTES.index(alternative) < ROUTES.index(floor["route"]))):
        alternative = None
    ask = alternative is not None and confidence < min_confidence
    result = {"route": decided, "reason": reason, "model": picked["model"],
              "confidence": confidence, "alternative": alternative, "ask": ask}
    detected_type = task_type(answer.get("type"))
    if detected_type is not None:
        result["type"] = detected_type
    if answer.get("needs_research") is True:
        query = answer.get("research_query")
        result["needs_research"] = True
        if isinstance(query, str) and query.strip():
            result["research_query"] = redact(query.strip())[:300]
    else:
        result["needs_research"] = False
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prompt-file", help="file containing the prompt (default: stdin)")
    try:
        args = parser.parse_args(argv)
        if args.prompt_file:
            with open(args.prompt_file, encoding="utf-8") as handle:
                prompt = handle.read()
        else:
            prompt = sys.stdin.read()
        config = load_config()
        result = decide(prompt, config, load_synced_state(config))
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - advisory: every failure (even a bad flag) hands classification back
        note = f". {ISSUE_HINT}" if isinstance(exc, JevFailure) else ""
        print(f"fallback: session model classifies ({redact(str(exc))[:300]}){note}", file=sys.stderr)
        return 3
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
