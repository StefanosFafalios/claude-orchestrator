import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import ROOT
from engine_state import now_iso

HOOKS = ROOT / "hooks" / "scripts"


FORWARDED = ("ORCHESTRATOR_CLAUDE_USAGE_FILE", "CODEX_HOME", "OPENROUTER_API_KEY",
             "ORCHESTRATOR_OPENROUTER_USAGE_FILE", "ORCHESTRATOR_OPENROUTER_MODELS_FILE", "ORCHESTRATOR_DEFAULT_CONFIG")


def run_hook(name, payload, project):
    out = subprocess.run(
        [sys.executable, str(HOOKS / name)],
        input=json.dumps(payload), capture_output=True, text=True, check=True, timeout=5,
        env={"CLAUDE_PROJECT_DIR": str(project), "PATH": "/usr/bin:/bin",
             **{k: os.environ[k] for k in FORWARDED if k in os.environ}},
    )
    return json.loads(out.stdout) if out.stdout.strip() else None


def context(project, prompt="Refactor the authentication service and add tests", **extra):
    out = run_hook("inject_orchestration_context.py", {"prompt": prompt, "cwd": str(project), **extra}, project)
    assert set(out) == {"hookSpecificOutput"}
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    return out["hookSpecificOutput"]["additionalContext"]


def test_injects_policy_and_offers_config(project):
    text = context(project)
    assert text.startswith("ORCHESTRATION POLICY ACTIVE")
    assert "claude=healthy(100%)" in text
    assert "Create .claude/orchestrator.config.json with default orchestration settings?" in text


def test_injects_same_policy_for_trivial_prompts(project, write_config):
    write_config({})
    text = context(project, "What does this function do?")
    assert "THIS PROMPT: question." in text
    assert "Create .claude" not in text


def test_disabled(project, write_config):
    write_config({"engines": {"claude": False, "codex": False}, "automatic": False})
    assert context(project) == "ORCHESTRATION POLICY DISABLED"


def test_invalid_config_does_not_crash(project, write_config):
    write_config("{oops")
    assert context(project).startswith("ORCHESTRATION CONFIG INVALID")


def test_reports_engine_state(project):
    (project / ".claude" / "engine-state.json").write_text(json.dumps({"codex": {"status": "limited", "remaining_pct": 0}}))
    assert "codex=limited(0%)" in context(project)


def dispatch(project, agent, prompt, model=None):
    tool_input = {"subagent_type": agent, "prompt": prompt, "description": "x"}
    if model:
        tool_input["model"] = model
    payload = {"tool_name": "Agent", "cwd": str(project), "tool_input": tool_input}
    out = run_hook("validate_agent_dispatch.py", payload, project)
    if out is None:
        return "allow", ""
    hso = out["hookSpecificOutput"]
    return hso["permissionDecision"], hso["permissionDecisionReason"]


def test_architect_dispatch_uses_model_classification(project):
    assert dispatch(project, "architect", "fix typo in README")[0] == "allow"


def test_allows_complex_task_to_architect(project):
    assert dispatch(project, "cost-aware-orchestrator:architect", "debug intermittent failure across services")[0] == "allow"


def test_engine_limits_block_matching_agents(project):
    state = project / ".claude" / "engine-state.json"
    state.write_text(json.dumps({"claude": {"status": "limited"}}))
    decision, reason = dispatch(project, "cost-aware-orchestrator:implementer", "add tests")
    assert decision == "deny" and "another engine" in reason and "to Codex" not in reason
    state.write_text(json.dumps({"codex": {"status": "limited"}}))
    assert dispatch(project, "cost-aware-orchestrator:reviewer", "review diff")[0] == "allow"
    assert dispatch(project, "cost-aware-orchestrator:implementer", "add tests")[0] == "allow"


def test_denies_models_the_claude_subscription_cannot_run(project):
    # Claude would silently substitute another model, as for fable in the template.
    path = Path(os.environ["ORCHESTRATOR_DEFAULT_CONFIG"])
    config = json.loads(path.read_text())
    config["models"]["fable"]["engines"] = {"openrouter": "anthropic/claude-fable-5.2"}
    path.write_text(json.dumps(config))
    decision, reason = dispatch(project, "general-purpose", "add tests", model="fable")
    assert decision == "deny" and "OpenRouter" in reason
    # OpenRouter is pay per use: the guard never points at it without the user's yes.
    assert "approve-openrouter" in reason and "with openrouter_run.py" not in reason
    assert dispatch(project, "cost-aware-orchestrator:reviewer", "review", model="fable")[0] == "deny"
    assert dispatch(project, "general-purpose", "x", model="anthropic/claude-fable-5.2")[0] == "deny"
    assert dispatch(project, "general-purpose", "add tests", model="opus")[0] == "allow"
    assert dispatch(project, "general-purpose", "add tests", model="inherit")[0] == "allow"


def test_style_reviewer_is_allowed(project):
    assert dispatch(project, "cost-aware-orchestrator:style-reviewer", "review diff")[0] == "allow"
    assert dispatch(project, "style-reviewer", "review diff")[0] == "allow"


def test_ignores_other_agents_and_disabled_policy(project, write_config):
    assert dispatch(project, "other-plugin:architect", "fix typo")[0] == "allow"
    assert dispatch(project, "Explore", "fix typo")[0] == "allow"
    write_config({"automatic": False})
    assert dispatch(project, "architect", "fix typo")[0] == "allow"


def test_directive_rows_rubric_and_floor(project, write_config):
    write_config({"commands": {"test": "pytest -q"}, "balance": {"mode": "off"}})
    text = context(project, "add a button")
    for tier in ("trivial", "standard", "complex", "critical"):
        assert f"\n{tier}:" in text
    assert "Rubric: trivial =" in text and "irreversible actions" in text
    assert "whole conversation" in text and "`route=<tier>: <reason>`" in text
    assert "inherits the tier of what it approves, never lower" in text
    assert text.count("Agents are cost-aware-orchestrator:<name>.") == 1
    assert "Floor:" not in text
    assert "running agent on another model" in text and "re-issue unchanged" in text
    assert "Floor: at least critical" in context(project, "drop the users table")
    assert "Floor: at least complex" in context(project, "debug intermittent failure")
    critical = context(project, "drop the users table")
    assert "\ncritical:" in critical
    assert all(f"\n{tier}:" not in critical for tier in ("trivial", "standard", "complex"))
    complex_text = context(project, "debug intermittent failure")
    assert all(f"\n{tier}:" in complex_text for tier in ("complex", "critical"))
    assert all(f"\n{tier}:" not in complex_text for tier in ("trivial", "standard"))
    assert "review=reviewer[Codex]/" in next(line for line in text.splitlines() if line.startswith("complex:"))
    for tier in ("standard", "complex", "critical", "supercritical"):
        assert next(line for line in text.splitlines() if line.startswith(f"{tier}:")).endswith(
            "; docs=doc-updater/haiku/low."), tier
    assert "docs=" not in next(line for line in text.splitlines() if line.startswith("trivial:"))
    assert text.count("steps: orchestrate.py step") == 1
    for prompt in ("yes", "fix typo in README", "commit and push"):
        assert "Floor:" not in context(project, prompt)
    assert "pytest -q" in text and "Visibility:" in text


def test_policy_ranks_routing_rows_and_makes_inline_work_visible(project, write_config):
    write_config({})
    text = context(project, "add a button")
    precedence = next(line for line in text.splitlines() if line.startswith("Who runs a step:"))
    assert "outrank your general defaults about delegating" in precedence
    assert "never approvals, permissions or safety" in precedence and "user's own words still win" in precedence
    inline = next(line for line in text.splitlines() if line.startswith("Inline is allowed"))
    assert "at standard or above" in inline and "`inline: <role>, <reason>`" in inline
    assert "Never review your own code inline" in inline
    visibility = next(line for line in text.splitlines() if line.startswith("Visibility:"))
    assert "role, engine/inline, why" in visibility


def test_directive_shows_only_different_type_rows(project, write_config):
    default = context(project, "add a button")
    assert "Types (only if clearly one)" not in default and "/frontend:" not in default
    write_config({"routing": {"implementation": {"complex": {"types": {"frontend": {
        "models": ["sonnet"], "effort": "high"}}}}}})
    typed = context(project, "add a button")
    assert typed.count("Types (only if clearly one): frontend, debug, refactor, tests, docs:") == 1
    lines = typed.splitlines()
    tier = next(line for line in lines if line.startswith("complex:"))
    frontend = next(line for line in lines if line.startswith("complex/frontend:"))
    assert "implement=implementer/sonnet/high" in frontend
    # Only entries that differ from the tier row are listed (a new writer may change the reviewer).
    tier_entries = set(tier.split(": ", 1)[1].rstrip(".").split("; "))
    for entry in frontend.split(": ", 1)[1].rstrip(".").split("; "):
        assert entry not in tier_entries
    assert "style=" not in frontend and "docs=" not in frontend


def test_directive_omits_type_instruction_when_no_type_lines_are_shown(project, write_config):
    type_row = {"frontend": {"models": ["haiku"], "effort": "low"}}
    for tier, prompt in (("standard", "drop the users table"), ("trivial", "add a button")):
        write_config({"routing": {"implementation": {tier: {"types": type_row}}}})
        text = context(project, prompt)
        assert "Types (only if clearly one)" not in text
        assert "/frontend:" not in text


def test_questions_skip_routing(project):
    for prompt in ("Explain the architecture", "How does the router pick an engine?"):
        text = context(project, prompt)
        assert "THIS PROMPT: question. Answer it directly" in text
        assert "Rubric:" not in text


def test_directive_routes_to_codex_when_claude_limited(project):
    (project / ".claude" / "engine-state.json").write_text(json.dumps({"claude": {"status": "limited", "remaining_pct": 0}}))
    text = context(project, "add unit tests for parser")
    assert "Rows marked [Codex] implement on Codex: delegate" in text and "Codex steps: orchestrate.py step" in text
    assert "trivial: handle directly, lowest effort, no review." in text


def test_directive_shows_resolved_codex_model(project, usage_files):
    (usage_files / "codex").mkdir()
    (usage_files / "codex" / "models_cache.json").write_text(json.dumps({
        "models": [{"slug": "gpt-5.6-terra", "visibility": "list"}],
    }))
    (project / ".claude" / "engine-state.json").write_text(
        json.dumps({"claude": {"status": "limited", "remaining_pct": 0}})
    )
    text = context(project, "add unit tests for parser")
    assert "implement=[Codex] Codex/gpt-5.6-terra/medium" in text


def test_directive_no_engine_and_constrained_quota(project, write_config):
    write_config({"engines": {"claude": False, "codex": False}})
    text = context(project, "add a button")
    assert "No engine available" in text and "do not start; ask user" in text
    write_config({})
    (project / ".claude" / "engine-state.json").write_text(json.dumps({
        "claude": {"status": "near_limit", "remaining_pct": 10},
        "codex": {"status": "near_limit", "remaining_pct": 10},
    }))
    text = context(project, "add a button")
    assert "quota constrained: one atomic task, then human review" in text


def test_type_rows_without_engine_are_one_line_per_tier(project, write_config):
    write_config({"engines": {"codex": False}, "routing": {"implementation": {"complex": {"types": {"debug": {
        "models": ["gpt-6.1-terra"], "effort": "high"}}}}}})
    lines = context(project, "add a button").splitlines()
    typed = [line for line in lines if "/debug:" in line or "/frontend:" in line]
    assert len(typed) == 1 and typed[0].startswith("complex/debug: No engine available (")
    assert typed[0].endswith("); do not start; ask user.")


def test_type_rows_compare_by_step_key(project, write_config):
    write_config({"routing": {"implementation": {"standard": {"types": {"tests": {
        "models": ["haiku"], "effort": "low"}}}}}})
    (project / ".claude" / "engine-state.json").write_text(json.dumps({
        "claude": {"status": "near_limit", "remaining_pct": 10},
        "codex": {"status": "near_limit", "remaining_pct": 10},
    }))
    lines = context(project, "add a button").splitlines()
    base = next(line for line in lines if line.startswith("standard:"))
    typed = next(line for line in lines if line.startswith("standard/tests:"))
    # The base row is quota constrained and the type row is not: no misaligned docs= or quota entry.
    assert "quota constrained" in base
    assert typed == "standard/tests: implement=implementer/haiku/low; review=reviewer/sonnet/medium."
    assert not any(line.startswith(("complex/", "critical/", "standard/docs")) for line in lines)


def test_hook_is_fast(project):
    import time
    start = time.monotonic()
    context(project, "Refactor the authentication service and add tests")
    assert time.monotonic() - start < 2


def test_subagent_handback_is_ignored(project):
    handback = '<agent-message from="a1">\n[Subagent hand-back] Changed auth credentials handling; no secrets stored.'
    assert run_hook("inject_orchestration_context.py", {"prompt": handback}, project) is None


def test_observed_usage_changes_routing(project, usage_files):
    from test_usage_sync import write_claude
    write_claude(usage_files, five=85)
    text = context(project, "add unit tests for parser")
    assert "claude=near_limit(15%)" in text
    assert "implement=[Codex] Codex/" in text


def test_task_keys_include_prompt_and_session(monkeypatch, project):
    import importlib.util
    spec = importlib.util.spec_from_file_location("inject_context", HOOKS / "inject_orchestration_context.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    keys = []
    original_route = module.route

    def capture_route(*args, **kwargs):
        if args[0] == "implementation" and "task_key" in kwargs:
            keys.append(kwargs["task_key"])
        return original_route(*args, **kwargs)

    monkeypatch.setattr(module, "route", capture_route)
    config = module.load_config(project)
    state = module.load_synced_state(config, project)
    first = module.directive("add a button", config, state, session_id="one")
    assert len(first) < 2400
    module.directive("add a button", config, state, session_id="one")
    module.directive("add a button", config, state, session_id="two")
    module.directive("add a menu", config, state, session_id="one")
    assert len(set(keys[:4])) == 1 and keys[0] == keys[4] and keys[0] != keys[8] != keys[12]
    assert len(module.directive("drop the users table", config, state, session_id="one")) < 2100


def test_openrouter_hidden_when_disabled(project, write_config):
    write_config({})
    text = context(project, "add a button")
    assert "openrouter=" not in text and "OpenRouter" not in text


def test_openrouter_shown_when_enabled(project, write_config, monkeypatch):
    write_config({"engines": {"openrouter": True}})
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    text = context(project, "add a button")
    assert "openrouter=healthy(100%)" in text



def test_hook_names_the_plan_runner(project):
    assert "architect task lists: orchestrate.py plan" in context(project)

def test_openrouter_without_budget_gets_a_notice(project, write_config, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config({"engines": {"openrouter": True}})
    assert "OpenRouter has no monthly budget" in context(project, "add a button")
    write_config({"engines": {"openrouter": True}, "openrouter": {"budget": {"monthly_usd": 20}}})
    assert "OpenRouter has no monthly budget" not in context(project, "add a button")


def test_supercritical_row_and_effort_line(project, write_config, monkeypatch):
    write_config({"engines": {"openrouter": True}})
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    text = context(project, "add a button", permission_mode="auto")
    assert "supercritical = needs frontier reasoning" in text
    row = next(line for line in text.splitlines() if line.startswith("supercritical:"))
    assert "architect required=architect/" in row and "/medium" in row and "review=" in row
    assert "user-named effort: engine_state.py set-effort --task-id" in text
    floor = context(project, "drop the users table")
    assert "\nsupercritical:" in floor and "Floor: at least critical" in floor
    write_config({"routing": {role: {"supercritical": {"models": ["fable", "gpt-6-astra"], "effort": "ask"}}
                                   for role in ("review", "architecture")}})
    assert "/ASK" in next(line for line in context(project, "add a button").splitlines()
                          if line.startswith("supercritical:"))


def test_legacy_keys_notice(project, write_config):
    write_config({"defaults": {}})
    text = context(project, "add a button")
    assert 'Legacy config keys ignored: defaults; models now come from "models"/"routing"' in text


def openrouter_only(write_config, monkeypatch, role):
    """Config where the standard row for ``role`` can only run on OpenRouter."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config({
        "engines": {"codex": False, "openrouter": True},
        "balance": {"mode": "off"},
        "models": {"or-model": {"score": 99, "engines": {"openrouter": "vendor/model"}}},
        "routing": {role: {"standard": {"models": ["or-model"], "effort": "medium"}}},
    })


def approve(project, prompt, session_id="", role=None):
    """Store the owner's OpenRouter yes for the hook's task key of ``prompt`` (``role="review"``: the reviewer's)."""
    key = hashlib.sha256((prompt + "\0" + session_id).encode("utf-8")).hexdigest()[:16]
    key = f"{key}:{role}" if role else key
    (project / ".claude" / "engine-state.json").write_text(json.dumps({"openrouter_approvals": {key: now_iso()}}))


def test_openrouter_only_review_shows_ask(project, write_config, monkeypatch):
    openrouter_only(write_config, monkeypatch, "review")
    text = context(project, "add a button")
    assert "review=ask:OpenRouter/vendor/model/medium" in text
    assert "reviewer[OpenRouter]" not in text
    assert "approve-openrouter" in text and "--role review" in text


def test_type_row_offer_gets_ask_and_run_lines(project, write_config, monkeypatch):
    """Only a type row offers OpenRouter: the session still needs the ask and run lines."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config({"engines": {"codex": False, "openrouter": True}, "balance": {"mode": "off"},
                  "models": {"or-model": {"score": 99, "engines": {"openrouter": "vendor/model"}}},
                  "routing": {"implementation": {"standard": {"types": {"frontend": {"models": ["or-model"], "effort": "medium"}}}}}})
    text = context(project, "add a button")
    assert "standard/frontend: implement=ask:OpenRouter/vendor/model/medium" in text
    assert "approve-openrouter" in text and "orchestrate.py step" in text


def test_research_on_claude_with_offer_keeps_openrouter_hint(project, write_config, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config({"engines": {"codex": False, "openrouter": True}, "balance": {"mode": "off"},
                  "models": {"or-model": {"score": 99, "engines": {"openrouter": "vendor/model"}}},
                  "routing": {"research": {"standard": {"models": ["haiku", "or-model"], "effort": "low"}}}})
    (project / ".claude" / "engine-state.json").write_text(json.dumps({"claude": {"status": "near_limit", "remaining_pct": 4}}))
    text = context(project, "add a button")
    assert "research=haiku/low or ask:OpenRouter/vendor/model/low" in text
    assert "research_run.py --query-file" in text


def test_no_ask_line_without_offer(project, write_config, monkeypatch):
    write_config({"engines": {"openrouter": True}})
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    text = context(project, "add a button")
    assert "ask:OpenRouter" not in text and "approve-openrouter" not in text


def test_openrouter_review_row_and_run_line(project, write_config, monkeypatch):
    openrouter_only(write_config, monkeypatch, "review")
    approve(project, "add a button", role="review")
    text = context(project, "add a button")
    assert "review=reviewer[OpenRouter]/vendor/model/medium" in text
    run_line = next(line for line in text.splitlines() if line.startswith("OpenRouter steps: "))
    assert "orchestrate.py step --role <role> --task-route <tier> --task-id <id>" in run_line
    assert "paused (ask continue/stop)" in run_line and "ask (AskUserQuestion)" in run_line
    assert "write_handoff.py" not in text and "review_run.py" not in text and "Rows marked [OpenRouter]" not in text


def test_openrouter_implementation_row_delegates(project, write_config, monkeypatch):
    openrouter_only(write_config, monkeypatch, "implementation")
    approve(project, "add a button")
    text = context(project, "add a button")
    assert "implement=[OpenRouter] OpenRouter/vendor/model/medium" in text
    assert "Rows marked [OpenRouter] implement on OpenRouter: delegate; edit here only as a named inline step." in text
    assert "orchestrate.py step" in text and "openrouter_run.py <handoff>" not in text


def test_decider_line_replaces_classify_line_only_when_usable(project, write_config, monkeypatch):
    from test_decide_route import enable_decider
    enable_decider(write_config, monkeypatch)
    text = context(project, "add a button")
    assert "decide_route.py" in text and "Classify this prompt using" not in text
    assert "Rubric: trivial =" in text
    decider_line = next(line for line in text.splitlines() if "decide_route.py" in line)
    assert "its route is a floor, raise it from context" in decider_line and "Approvals (yes) keep" in decider_line
    assert "ask:true" in decider_line and "AskUserQuestion" in decider_line and "headless: higher" in decider_line
    assert "follow its row" in decider_line
    # The model never quotes user text into a shell: the prompt goes through a file.
    assert "with Write" in decider_line and "--prompt-file" in decider_line and "stdin" not in decider_line
    directive = "\n".join(text.splitlines()[text.splitlines().index(decider_line):])
    # Owner-set budget for decider mode (default mode keeps 2400); Claude Code's own limit is 10000.
    assert len(directive) < 5000, "the decider-mode hook output is over its budget"
    (project / ".claude" / "engine-state.json").write_text(json.dumps({"openrouter": {"status": "limited"}}))
    text = context(project, "add a button")
    assert "decide_route.py" not in text


def test_directive_research_only_when_configured(project):
    text = context(project, "add a button")
    assert text.count("researcher agent per research= first") == 1
    assert "research=haiku/low" in next(line for line in text.splitlines() if line.startswith("standard:"))
    assert text.count("researcher") == 1 and "CODEX_SEARCH" not in text
    assert "research=" not in next(line for line in text.splitlines() if line.startswith("trivial:"))
    path = Path(os.environ["ORCHESTRATOR_DEFAULT_CONFIG"])
    config = json.loads(path.read_text())
    del config["routing"]["research"]
    path.write_text(json.dumps(config))
    assert "research" not in context(project, "add a button").lower()


def test_directive_research_hints_follow_the_engine(project, write_config, monkeypatch):
    state = project / ".claude" / "engine-state.json"
    default = context(project, "add a button")
    assert "CODEX_SEARCH" not in default and "research_run.py" not in default
    state.write_text(json.dumps({"claude": {"status": "limited", "remaining_pct": 0}}))
    codex = context(project, "add a button")
    assert "research=Codex/" in codex
    assert codex.count("CODEX_SEARCH=1") == 1 and "research_run.py" not in codex
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    write_config({"engines": {"openrouter": True},
                  "models": {"or-cheap": {"score": 56, "engines": {"openrouter": "vendor/cheap"}}},
                  "routing": {"implementation": {"standard": {"models": ["or-cheap"], "effort": "low"}}}})
    state.write_text(json.dumps({"claude": {"status": "limited", "remaining_pct": 0},
                                 "codex": {"status": "limited", "remaining_pct": 0}}))
    router = context(project, "add a button")
    assert "research=ask:OpenRouter/" in router
    assert router.count("research_run.py --query-file") == 1 and "CODEX_SEARCH" not in router


def test_research_alone_adds_no_general_wrapper_engine(project, write_config, monkeypatch):
    sys.path.insert(0, str(HOOKS))
    from engine_state import load_config, load_synced_state
    from inject_orchestration_context import steps_for
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    row = lambda models: {"standard": {"models": models, "effort": "low"}}  # noqa: E731
    for models, label in ((["sonar"], "research=ask:OpenRouter/"), (["gpt-6.1-terra"], "research=Codex/")):
        write_config({"engines": {"openrouter": True}, "routing": {
            "implementation": row(["sonnet"]), "review": row(["opus"]), "style_review": row(["haiku"]),
            "docs": row(["haiku"]), "research": row(models)}})
        config = load_config(project)
        row_text, used, _, _ = steps_for("standard", config, load_synced_state(config, project), "k")
        assert label in row_text and used == {"claude"}, "the research hint line covers its engine"


def test_research_hidden_when_it_needs_human_review(project):
    (project / ".claude" / "engine-state.json").write_text(json.dumps({
        "claude": {"status": "near_limit", "remaining_pct": 10}, "codex": {"status": "near_limit", "remaining_pct": 10}}))
    text = context(project, "add a button")
    standard = next(line for line in text.splitlines() if line.startswith("standard:"))
    assert "implement=" in standard and "research=" not in standard


def test_every_agent_reports_tersely():
    # Subagent replies are resent as input on every later turn of the main session.
    for path in sorted((Path(__file__).parent.parent / "agents").glob("*.md")):
        text = path.read_text()
        assert text.count("## Reporting") == 1 and "STATUS: done | partial | blocked | failed" in text, path.name


def test_unavailable_engines_block_matching_agents(project):
    state = project / ".claude" / "engine-state.json"
    state.write_text(json.dumps({"claude": {"status": "unavailable"}}))
    decision, reason = dispatch(project, "cost-aware-orchestrator:implementer", "add tests")
    assert decision == "deny" and "unavailable" in reason


def test_openrouter_only_implementation_asks_instead_of_stopping(project, write_config, monkeypatch):
    openrouter_only(write_config, monkeypatch, "implementation")
    text = context(project, "add a button")
    assert "implement=ask:OpenRouter/vendor/model/medium" in text
    assert "No engine available" not in text and "quota constrained" not in text


def test_review_rows_use_reviewer_name(project):
    rows = [line for line in context(project, "Refactor the authentication service and add tests").splitlines()
            if line.split(":")[0] in ("standard", "complex", "critical", "supercritical")]
    assert rows and all("review=reviewer" in row for row in rows)
    assert not any("verifier" in row or "codex-reviewer" in row for row in rows)


def test_guard_allows_reviewer_and_drops_old_names(project):
    assert dispatch(project, "cost-aware-orchestrator:reviewer", "review diff")[0] == "allow"
    from validate_agent_dispatch import AGENTS
    assert "reviewer" in AGENTS and not {"verifier", "codex-reviewer"} & AGENTS


def test_policy_skill_defers_classification_to_the_injected_context():
    import re
    skill = (Path(__file__).resolve().parents[1] / "skills/cost-aware-orchestration/SKILL.md").read_text()
    step1, step2 = (re.search(rf"^{n}\. .*?(?=^\d+\. )", skill, re.M | re.S).group(0) for n in (1, 2))
    assert "injected context" in step1 and "Create .claude/orchestrator.config.json" not in step1
    assert "injected context" in step2 and "min_confidence" not in step2  # the hook's decider line says it
