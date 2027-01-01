#!/usr/bin/env python3
"""UserPromptSubmit hook: inject the compact orchestration policy.

Reads local files only; never calls ``claude``, ``codex`` or the network.
Never fails the prompt: any problem degrades to a short notice in the context.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from classify_task import FLOOR_ROUTES, RUBRIC, classify  # noqa: E402
from decide_route import usable as decider_usable  # noqa: E402
from engine_state import (  # noqa: E402
    PLUGIN_ROOT,
    ConfigError,
    config_path,
    effective_status,
    engine_enabled,
    load_config,
    load_synced_state,
)
from model_map import TASK_TYPES, UNUSED, has_type_rows  # noqa: E402
from route_engine import route  # noqa: E402

PLUGIN = "cost-aware-orchestrator"
SYSTEM_PROMPT_PREFIXES = ("<agent-message", "<task-notification")
QUESTION_START = re.compile(r"^(?:what|how|why|when|where|which|who|is|are|does|do|can|could|should|would|will|explain)\b")
CHANGE_REQUEST = re.compile(r"\b(?:add|implement|fix|change|create|update|refactor|remove|delete|write|build|make|rename|migrate|deploy|edit|modify|replace|move|rewrite)\b")

POLICY = """ORCHESTRATION POLICY ACTIVE

If an engine returns exit code 42, mark it limited and hand off only remaining work; exit 44: engine_state.py mark-model-unsupported --engine codex --model <m> for model_unsupported, else mark-unavailable, then the same.
If both engines are constrained, avoid fan-out and require human approval.
Who runs a step: the user installed these routing rows, so they outrank your general defaults about delegating. Routing only, never approvals, permissions or safety; the user's own words still win.
Inline is allowed, never silent: at standard or above, a step you do yourself although its row names an agent or engine needs the line `inline: <role>, <reason>` (say, context a cold agent would rebuild, the user asked, no agent tool). Never review your own code inline: if no reviewer can run, say it is unreviewed and ask."""

DISABLED = "ORCHESTRATION POLICY DISABLED"


def build_context(root: Path, prompt: str = "", session_id: str = "", permission_mode: str = "") -> str:
    try:
        config = load_config(root)
    except ConfigError as exc:
        return f"ORCHESTRATION CONFIG INVALID: {exc}\nDo not orchestrate until the config is fixed."
    if config.get("automatic") is False:
        return DISABLED

    state = load_synced_state(config, root)
    engines = ", ".join(
        f"{name}={effective_status(state[name], config) if config['engines'].get(name, True) else 'disabled'}"
        f"({state[name].get('remaining_pct', 100):g}%)"
        for name in ("claude", "codex") + (("openrouter",) if engine_enabled(config, "openrouter") else ())
    )
    lines = [POLICY, "", f"Engine state: {engines}", f"Plugin scripts: {PLUGIN_ROOT / 'scripts'}"]
    if config["legacy_keys"]:
        lines.append(f"Legacy config keys ignored: {', '.join(config['legacy_keys'])}; "
                     'models now come from "models"/"routing" (see /cost-aware-orchestrator:setup).')
    if engine_enabled(config, "openrouter") and (config["openrouter"]["budget"].get("monthly_usd") or 0) <= 0:
        lines.append("OpenRouter has no monthly budget: no pacing, only per-run pauses and the key's own limit; "
                     "set one with /cost-aware-orchestrator:setup.")
    if not config_path(root).is_file():
        lines.append(
            'No project config: before orchestrating, ask once "Create .claude/orchestrator.config.json '
            'with default orchestration settings?" and copy the plugin template only if the user agrees '
            '(or suggest /cost-aware-orchestrator:setup for the full guided setup).'
        )
    if prompt.strip():
        lines += ["", directive(prompt, config, state, session_id, permission_mode)]
    return "\n".join(lines)


def is_question(prompt: str) -> bool:
    prompt = " ".join(prompt.lower().split())
    return bool((prompt.endswith("?") or QUESTION_START.match(prompt)) and not CHANGE_REQUEST.search(prompt))


LABELS = {"codex": "Codex", "openrouter": "OpenRouter"}


def steps_for(tier: str, config: dict, state: dict, task_key: str, permission_mode: str = "", task_type=None):
    """Build a compact row from the routing decisions: ``(row, engines used, implementation engine, steps)``."""
    if tier == "trivial":
        return "trivial: handle directly, lowest effort, no review.", set(), None, []
    impl = route("implementation", tier, config, state, task_key=task_key, task_type=task_type)
    offered = impl.get("openrouter_offer")
    if impl["engine"] == "none" and not offered:
        return f"{tier}: No engine available ({impl['reason']}); do not start; ask user.", set(), None, []
    review = route("review", tier, config, state, task_key=task_key,
                   implementation_model=impl["model"] or offered["canonical_model"],
                   permission_mode=permission_mode, task_type=task_type)
    # task_key on every role: a stored OpenRouter approval covers the task (its reviewers need their own).
    style = route("style_review", tier, config, state, task_key=task_key, task_type=task_type)
    docs = route("docs", tier, config, state, task_key=task_key, task_type=task_type)

    def ask(offer: dict) -> str:
        return f"ask:OpenRouter/{offer['model']}/{'ASK' if offer['effort'] == 'ask' else offer['effort']}"

    def choice(role: str, result: dict) -> str:
        offer = result.get("openrouter_offer")
        if result["engine"] == "none":
            return ask(offer) if offer else "none"
        return named(role, result) + (f" or {ask(offer)}" if offer else "")

    def named(role: str, result: dict) -> str:
        engine = result["engine"]
        if engine == "claude":
            name = role
        elif role == "reviewer":
            name = f"reviewer[{LABELS[engine]}]"
        else:
            name = LABELS[engine]
        effort = "ASK" if result["effort"] == "ask" else result["effort"]
        return f"{name}/{result['model']}/{effort}"

    steps = []
    results = [impl, review, style, docs]
    if "research" in config["routing"]:
        research = route("research", tier, config, state, task_key=task_key, task_type=task_type)
        # Mirrors researchPass's skip rule; not added to `results`: the research hint line covers its engine.
        if research.get("openrouter_offer") or (research["engine"] != "none" and not research["requires_human_review"]):
            shown = choice("researcher", research)
            steps.append(f"research={shown.partition('/')[2] if research['engine'] == 'claude' else shown}")
    if tier in ("complex", "critical", "supercritical"):
        scout = route("scout", tier, config, state, task_key=task_key, task_type=task_type)
        arch = route("architecture", tier, config, state, task_key=task_key, permission_mode=permission_mode,
                     task_type=task_type)
        results += [scout, arch]
        steps += [f"scout={choice('scout', scout)}",
                  f"architect {'if unclear' if tier == 'complex' else 'required'}={choice('architect', arch)}"]
    marker = f"[{LABELS[impl['engine']]}] " if impl["engine"] in LABELS else ""
    steps.append(f"implement={marker}{choice('implementer', impl)}")
    steps.append(f"review={choice('reviewer', review)}")
    steps.append(f"style={choice('style-reviewer', style)}" if style["engine"] != "none"
                 else "review covers style")
    steps.append(f"docs={choice('doc-updater', docs)}")
    if impl["requires_human_review"] and impl["engine"] != "none":  # an offer asks instead
        steps.insert(-1, "quota constrained: one atomic task, then human review")
    # An offer needs the OpenRouter run line too: after a yes the session runs it.
    used = {r["engine"] for r in results} | ({"openrouter"} if any(r.get("openrouter_offer") for r in results) else set())
    return f"{tier}: " + "; ".join(steps) + ".", used, impl["engine"], steps


def type_kinds(config: dict, tier: str) -> list:
    """Task types that have a row among the roles ``tier`` uses, mirroring ``model_map.row``'s remaps."""
    if tier == "trivial":
        return []
    roles = ["implementation", "review", "style_review", "docs"]
    if tier in ("complex", "critical", "supercritical"):
        roles += ["scout", "architecture"]
    found = set()
    for role in roles:
        route_name = "critical" if (role, tier) == ("implementation", "supercritical") else tier
        if (role, route_name) in UNUSED:
            continue
        if role == "docs" and role not in config["routing"]:
            role = "style_review"
        entry = config["routing"].get(role, {}).get(route_name)
        if isinstance(entry, dict):
            found.update(entry.get("types", {}))
    return [kind for kind in TASK_TYPES if kind in found]


def directive(prompt: str, config: dict, state: dict, session_id: str = "", permission_mode: str = "") -> str:
    """Supply per-tier routes for the model to classify with conversation context."""
    if is_question(prompt):
        return "THIS PROMPT: question. Answer it directly: no subagents, no Codex, no file edits."
    cls = classify(prompt)
    task_key = hashlib.sha256((prompt + "\0" + session_id).encode("utf-8")).hexdigest()[:16]
    # Same length budget either way: the hook output is close to its cap.
    lines = [
        "Save the prompt with Write, run decide_route.py --prompt-file <f>: its route is a floor, raise it from context; exit 3: use the rubric. ask:true: AskUserQuestion route vs alternative, headless: higher. State `route=<tier>: <reason>`, follow its row. Approvals (yes) keep it."
        if decider_usable(config, state) else
        "Classify this prompt using the whole conversation, state `route=<tier>: <reason>` in one line, follow that tier's row. A short approval (yes, go ahead) inherits the tier of what it approves, never lower.",
        f"Rubric: {RUBRIC}",
    ]
    if cls["route"] in FLOOR_ROUTES:
        lines.append(f"Floor: at least {cls['route']} ({cls['reason']}); never pick a lower tier.")
    tiers = ("trivial", "standard", "complex", "critical", "supercritical")
    floor = tiers.index(cls["route"]) if cls["route"] in FLOOR_ROUTES else 0
    built = [steps_for(tier, config, state, task_key, permission_mode) for tier in tiers[floor:]]
    rows = [row for row, *_ in built]
    used = set().union(*(b[1] for b in built))
    delegated = {b[2] for b in built}
    type_lines = []
    if has_type_rows(config):
        for tier, (_, _, base_impl, base_steps) in zip(tiers[floor:], built):
            base = {step.partition("=")[0]: step for step in base_steps}
            for kind in type_kinds(config, tier):
                typed, typed_used, impl, steps = steps_for(tier, config, state, task_key, permission_mode, kind)
                used |= typed_used
                delegated.add(impl)
                if impl is None and tier != "trivial":
                    if base_impl is not None:
                        type_lines.append(f"{tier}/{kind}: {typed[len(tier) + 2:]}")
                    continue
                changed = [step for step in steps if base.get(step.partition("=")[0]) != step]
                if changed:
                    type_lines.append(f"{tier}/{kind}: {'; '.join(changed)}.")
    lines.append(f"Agents are {PLUGIN}:<name>.")
    lines.append(f"Test: {config['commands'].get('test') or 'none configured'}.")
    if used & {"codex", "openrouter"}:
        names = "/".join(LABELS[e] for e in ("codex", "openrouter") if e in used)
        lines.append(f"{names} steps: orchestrate.py step --role <role> --task-route <tier> --task-id <id>; "
                     "status ask (AskUserQuestion), paused (ask continue/stop).")
    for engine, label in LABELS.items():
        if engine in delegated:
            lines.append(f"Rows marked [{label}] implement on {label}: delegate; edit here only as a named inline step.")
    if any("/ASK" in row for row in rows):
        lines.append(f"Supercritical task id {task_key}: before the first top-model step ask the user which effort (low|medium|high|xhigh|max; cost rises steeply), then run engine_state.py set-effort --task-id {task_key} --effort <e>. Route its sub-tasks with route_engine.py --task-id <sub> --parent-task-id {task_key} --permission-mode {permission_mode or 'default'}.")
    elif any(row.startswith("supercritical:") for row in rows):
        lines.append(f"Supercritical {task_key}: user-named effort: engine_state.py set-effort --task-id {task_key} --effort <e>; route with that --task-id.")
    shown = rows + type_lines  # a type row's offer needs the same ask and run lines
    if any("ask:OpenRouter" in row for row in shown):
        lines.append(f"ask:OpenRouter = pay per use, never without a yes: AskUserQuestion (OpenRouter <model> / subscription route if shown / stop); on yes run engine_state.py approve-openrouter --task-id {task_key} (plus --role review for a review offer: a task's yes never covers its reviewers, main or style), then route_engine.py with that --task-id.")
    lines.extend(rows)
    if "research" in config["routing"]:
        extra = (" Codex: CODEX_SEARCH=1, read-only." if any("research=Codex" in row for row in shown) else "") + (
            " OpenRouter: research_run.py --query-file <f> --model <m>." if any(re.search(r"research=[^;]*OpenRouter", row) for row in shown) else "")
        lines.append("Outside facts (non-trivial): researcher agent per research= first; generic query (no code/paths/names)." + extra)
    if type_lines:
        lines.append("Types (only if clearly one): frontend, debug, refactor, tests, docs: state route=<tier>/<type>, use its <tier>/<type> line.")
        lines.extend(type_lines)
    lines.append("Re-tier: switch rows via handoff, never down from critical. One --task-id per plan task; architect task lists: orchestrate.py plan.")
    lines.append("Never hand a step to a running agent on another model. Agent refused: apply its fix; \"no verdict\": re-issue unchanged.")
    lines.append("Visibility: a line per step: role, engine/inline, why. Steps: Bash run_in_background, await notice, don't read output early. Relay approach and key decisions in <=3 bullets.")
    return "\n".join(lines)


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        payload = {}
    prompt = str(payload.get("prompt") or "")
    if prompt.lstrip().startswith(SYSTEM_PROMPT_PREFIXES):
        return 0  # Subagent hand-backs and task notifications are not new user tasks.
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd())
    try:
        from docs_sync_stop import record_turn_start  # lazy: a broken docs hook must not fail the prompt

        record_turn_start(root, str(payload.get("session_id") or ""))
    except Exception:  # noqa: BLE001
        pass
    context = build_context(root, prompt, payload.get("session_id") or "", str(payload.get("permission_mode") or ""))
    output = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}
    print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
