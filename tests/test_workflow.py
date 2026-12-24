"""End-to-end workflow scenarios with mocked agents and a fake Codex CLI."""

import json
import shutil
import subprocess
import sys
import threading
import time

import pytest
from engine_state import now_iso
from conftest import ROOT

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

DONE = {"status": "done", "summary": "implemented", "files_changed": ["app.py"], "completed_work": "all",
        "remaining_work": "", "usage_limited": False}
NO_FINDINGS = {"findings": []}


def run(project, scenario):
    out = subprocess.run(["node", str(ROOT / "tests" / "workflow_harness.mjs"), str(project), json.dumps(scenario)],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def run_approved(project, scenario, review=False):
    """``run`` with the owner's OpenRouter yes stored for the task (OpenRouter never runs without one);
    ``review`` adds the reviewer's own yes."""
    scenario.setdefault("args", {}).setdefault("task_id", "or-task")
    path = project / ".claude" / "engine-state.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    task_id = scenario["args"]["task_id"]
    data.setdefault("openrouter_approvals", {})[task_id] = now_iso()
    if review:
        data["openrouter_approvals"][f"{task_id}:review"] = now_iso()
    path.write_text(json.dumps(data))
    return run(project, scenario)


def labels(calls):
    return [c["label"] for c in calls]


def set_state(project, **engines):
    data = {name: {"status": status, "remaining_pct": 0 if status == "limited" else 100} for name, status in engines.items()}
    (project / ".claude" / "engine-state.json").write_text(json.dumps(data))


def state(project):
    return json.loads((project / ".claude" / "engine-state.json").read_text())


def route_commands(out):
    return [line for call in out["calls"] if call["kind"] == "bash"
            for line in call["command"].splitlines() if "route_engine.py" in line]


@pytest.mark.parametrize("task_type, flag", [
    ("frontend", "--task-type 'frontend'"),
    (None, None),
    ("front'end; $(touch injected)", "--task-type 'front'\\''end; $(touch injected)'"),
])
def test_classification_type_passed_to_every_route(repo, write_config, task_type, flag):
    write_config({"balance": {"mode": "off"}})
    classification = {"route": "complex", "reason": "test"}
    if task_type is not None:
        classification["type"] = task_type
    agents = dict(SCOUT_AGENTS, plan=PLAN)
    out = run(repo, {"task": "add unit tests for parser", "args": {"classification": classification}, "agents": agents})
    commands = route_commands(out)
    assert len(commands) >= 5
    assert all((flag in command if flag else "--task-type" not in command) for command in commands)
    assert not (repo / "injected").exists()


def test_decider_type_passed_to_routes(repo, write_config, monkeypatch, fake_openrouter):
    from test_decide_route import enable_decider
    enable_decider(write_config, monkeypatch, balance={"mode": "off"})
    fake_openrouter.chat_body = fake_openrouter.answer(
        '{"route": "standard", "type": "tests", "confidence": 0.95, "reason": "tests"}')
    out = run(repo, {"task": "add unit tests for parser", "agents": SCOUT_AGENTS})
    commands = route_commands(out)
    assert len(commands) >= 5 and all("--task-type 'tests'" in command for command in commands)


def test_classification_type_selects_workflow_row(repo, write_config):
    write_config({"balance": {"mode": "off"}, "routing": {"implementation": {"complex": {
        "types": {"frontend": {"models": ["haiku"], "effort": "low"}}}}}})
    out = run(repo, {"task": "update a screen", "args": {"classification": {
        "route": "complex", "type": "frontend", "reason": "test"}}, "agents": dict(SCOUT_AGENTS, plan=PLAN)})
    assert out["result"]["implementation_model"] == "haiku"


def test_review_uses_capability_not_engine(repo, write_config):
    write_config({"balance": {"mode": "off"}})
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "small"}, "implement:claude": DONE}})
    result, calls = out["result"], out["calls"]
    assert (result["route"], result["implementation_engine"], result["implementation_model"]) == ("standard", "claude", "sonnet")
    assert result["review_engine"] == "codex", "gpt-6.1-terra is the first reviewer at least as capable as sonnet"
    review = next(c for c in calls if c["label"] == "step:review")
    assert "orchestrate.py" in review["command"] and "--implementation-model 'sonnet'" in review["command"]
    assert "review:codex" not in labels(calls) and "review:claude" not in labels(calls)
    assert result["fallback_events"] == []
    assert "plan" not in labels(calls)
    impl = next(c for c in calls if c["label"] == "implement:claude")
    assert impl["agentType"] == "cost-aware-orchestrator:implementer" and impl["effort"] == "medium"


STYLE_FINDING = {"findings": [{"severity": "low", "category": "reduction", "title": "dead helper"}]}


def test_style_review_runs_in_parallel_and_merges(repo, write_config, monkeypatch):
    write_config({"commands": {"lint": "echo lint-ok"}, "balance": {"mode": "off"}})
    monkeypatch.setenv("FAKE_REVIEW_OUT", json.dumps({"findings": [{"severity": "medium", "category": "correctness", "title": "bug"}]}))
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "small"}, "implement:claude": DONE, "review:style": STYLE_FINDING}})
    style = next(c for c in out["calls"] if c["label"] == "review:style")
    assert (style["agentType"], style["model"], style["effort"]) == ("cost-aware-orchestrator:style-reviewer", "haiku", "low")
    assert "lint-ok" in style["prompt"]
    lint = out["result"]["lint"]
    assert (lint["command"], lint["exit_code"], lint["passed"]) == ("echo lint-ok", 0, True) and "lint-ok" in lint["output_tail"]
    assert [f["severity"] for f in out["result"]["review_findings"]] == ["medium", "low"]
    assert [f["title"] for f in out["result"]["review_findings"]] == ["bug", "dead helper"]
    main = next(c for c in out["calls"] if c["label"] == "step:review")
    assert "--style-skipped" not in main["command"]


SCOUT_AGENTS = {"scout": {"files": ["parser.py"], "impact": "small"}, "implement:claude": DONE,
                "review:claude": NO_FINDINGS, "review:style": NO_FINDINGS}


def or_first_scout_and_style(write_config, monkeypatch, task_route):
    """OpenRouter on, with OpenRouter-only scout and style rows (no subscription serves them)."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("OPENROUTER_POLL_SECONDS", "0.2")
    cheap = {"models": ["or-cheap"], "effort": "low"}
    write_config({"engines": {"openrouter": True}, "balance": {"mode": "off"},
                  "models": {"or-cheap": {"score": 60, "engines": {"openrouter": "vendor/cheap"}}},
                  "routing": {"scout": {task_route: cheap}, "style_review": {task_route: cheap}}})
    return {"route": task_route, "reason": "test"}


@pytest.mark.parametrize("task_route", ["standard", "complex"])
def test_scout_and_style_review_run_on_openrouter(repo, write_config, monkeypatch, fake_openrouter, task_route):
    classification = or_first_scout_and_style(write_config, monkeypatch, task_route)
    fake_openrouter.chat_body = fake_openrouter.answer('{"findings": []}')
    out = run_approved(repo, {"task": "add unit tests for parser", "args": {"classification": classification}, "agents": SCOUT_AGENTS}, review=True)
    calls = {c["label"]: c for c in out["calls"]}
    assert out["result"]["route"] == task_route
    assert "scout" not in calls and calls["step:scout"]["exit_code"] == 0
    assert list(repo.joinpath(*RUNS).iterdir()), "the scout ran through openrouter_run.py"
    assert "Scout findings (vendor/cheap):" in calls["implement:claude"]["prompt"]
    assert calls["step:style_review"]["exit_code"] == 0 and "review:style" not in calls
    # Reviews take one OpenRouter call (review_run.py), never the agentic runner.
    [request] = [r for r in fake_openrouter.chat_requests if r["path"] == "/chat/completions"]
    body = json.loads(request["body"])
    assert body["model"] == "vendor/cheap"
    assert "- standards:" in body["messages"][1]["content"] and "- correctness:" not in body["messages"][1]["content"]


def test_scout_usage_limit_on_openrouter_marks_it_and_the_task_continues(repo, write_config, monkeypatch, fake_openrouter):
    fake_openrouter.key_data["limit_remaining"] = 0  # the runner refuses with exit 42
    classification = or_first_scout_and_style(write_config, monkeypatch, "standard")
    out = run_approved(repo, {"task": "add unit tests for parser", "args": {"classification": classification}, "agents": SCOUT_AGENTS})
    calls = out["calls"]
    assert labels(calls).count("step:scout") == 1, "never retried on OpenRouter"
    assert state(repo)["openrouter"]["status"] == "limited"
    assert {"phase": "scout", "from": "openrouter", "to": None, "reason": "openrouter usage limit",
            "model": "vendor/cheap"} in out["result"]["fallback_events"]
    assert "implement:claude" in labels(calls)


def test_claude_only_scout_and_style_use_agents(repo, write_config):
    write_config({"engines": {"codex": False}})
    out = run(repo, {"task": "add unit tests for parser", "agents": SCOUT_AGENTS})
    calls = {c["label"]: c for c in out["calls"]}
    assert (calls["scout"]["agentType"], calls["scout"]["model"]) == ("cost-aware-orchestrator:scout", "haiku")
    assert (calls["review:style"]["agentType"], calls["review:style"]["model"]) == ("cost-aware-orchestrator:style-reviewer", "haiku")


DOCS = {"changed": True, "files": ["CLAUDE.md"], "reason": "new command"}
NO_DOCS = {"engine": "none", "changed": False, "files": []}


def test_standard_task_ends_with_doc_updater(repo, write_config):
    write_config({"engines": {"codex": False}})
    out = run(repo, {"task": "add unit tests for parser", "agents": dict(SCOUT_AGENTS, docs=DOCS)})
    docs = out["calls"][-1]
    assert (docs["label"], docs["agentType"], docs["model"], docs["effort"]) == (
        "docs", "cost-aware-orchestrator:doc-updater", "haiku", "low")
    assert "add unit tests for parser" in docs["prompt"] and "app.py" in docs["prompt"]
    assert out["result"]["docs"] == {"engine": "claude", "changed": True, "files": ["CLAUDE.md"]}


def test_doc_updater_off_skips_the_docs_pass(repo, write_config):
    write_config({"engines": {"codex": False}, "docs_sync": {"doc_updater": False}})
    out = run(repo, {"task": "add unit tests for parser", "agents": dict(SCOUT_AGENTS, docs=DOCS)})
    assert "docs" not in [c["label"] for c in out["calls"]]
    assert out["result"]["docs"]["engine"] == "none"  # the pass never ran: its default result


def test_doc_updater_mistyped_value_turns_the_pass_off(repo, write_config):
    write_config({"engines": {"codex": False}, "docs_sync": {"doc_updater": "no"}})
    out = run(repo, {"task": "add unit tests for parser", "agents": dict(SCOUT_AGENTS, docs=DOCS)})
    assert "docs" not in [c["label"] for c in out["calls"]]


def openrouter_docs(write_config, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("OPENROUTER_POLL_SECONDS", "0.2")
    write_config({"engines": {"openrouter": True}, "balance": {"mode": "off"},
                  "models": {"or-cheap": {"score": 60, "engines": {"openrouter": "vendor/cheap"}}},
                  "routing": {"docs": {"standard": {"models": ["or-cheap"], "effort": "low"}}}})



def test_doc_updater_runs_on_openrouter_with_agent_rules(repo, write_config, monkeypatch, fake_openrouter):
    openrouter_docs(write_config, monkeypatch)
    (repo / "app.py").write_text("changed app.py\n")  # what the fake engine writes: the docs pass changes nothing
    out = run_approved(repo, {"task": "add unit tests for parser", "agents": dict(SCOUT_AGENTS, docs=DOCS)})
    calls = {c["label"]: c for c in out["calls"]}
    assert "docs" not in calls and calls["step:docs"]["exit_code"] == 0
    assert "--role docs" in calls["step:docs"]["command"]
    # The shared ## Reporting block stays out: external engines answer with the JSON contract instead.
    rules = (ROOT / "agents" / "doc-updater.md").read_text().split("---\n", 2)[2].split("\n## Reporting")[0].strip()
    [prompt_file] = (repo / ".claude" / "orchestrator" / "runs" / out["result"]["task_id"]).glob("*-docs/prompt.md")
    prompt = prompt_file.read_text()
    assert rules in prompt, "external engines get the doc-updater rules verbatim"
    assert "add unit tests for parser" in prompt
    # The fake engine prints no JSON and changes no file beyond the implementation's.
    assert out["result"]["docs"] == {"engine": "openrouter", "changed": False, "files": []}


def test_out_of_scope_docs_edit_needs_human_review(repo, write_config, monkeypatch, fake_openrouter):
    """The docs pass runs after review: an edit outside the AI-doc scope would otherwise land unreviewed."""
    openrouter_docs(write_config, monkeypatch)
    agents = dict(SCOUT_AGENTS, **{"implement:claude": dict(DONE, files_changed=["parser.py"])})
    out = run_approved(repo, {"task": "add unit tests for parser", "agents": agents})
    result = out["result"]
    assert result["docs"]["out_of_scope"] == ["app.py"], "the fake engine wrote app.py, which is code"
    assert result["requires_human_review"] is True


def doc_updater_rules():
    return (ROOT / "agents" / "doc-updater.md").read_text().split("---\n", 2)[2].split("\n## Reporting")[0].strip()


def test_doc_updater_works_from_the_report():
    rules = doc_updater_rules()
    for text in ("docs-sync report", "docs_to_review", "dead_paths", '"verified"', '"user_docs"', "docs/agents/"):
        assert text in rules, text


def test_docs_agents_edit_is_in_scope():
    import re
    source = (ROOT / "workflows" / "smart-task.js").read_text()
    scope = re.compile(re.search(r"^const DOC_SCOPE = /(.*)/$", source, re.M).group(1))
    assert scope.search("docs/agents/rules/sql.md") and scope.search("pkg/AI_CONTEXT.md")
    assert not scope.search("app.py") and not scope.search("docs/guide.md")


def test_doc_updater_usage_limit_on_openrouter_marks_it_and_the_task_continues(repo, write_config, monkeypatch, fake_openrouter):
    fake_openrouter.key_data["limit_remaining"] = 0  # the runner refuses with exit 42
    openrouter_docs(write_config, monkeypatch)
    out = run_approved(repo, {"task": "add unit tests for parser", "agents": dict(SCOUT_AGENTS, docs=DOCS)})
    assert labels(out["calls"]).count("step:docs") == 1, "never retried on OpenRouter"
    assert state(repo)["openrouter"]["status"] == "limited"
    assert out["result"]["docs"]["engine"] != "openrouter"


def test_failed_tests_skip_doc_updater(repo, write_config):
    write_config({"engines": {"codex": False}, "commands": {"test": "echo FAIL; exit 1"}})
    agents = dict(SCOUT_AGENTS, docs=DOCS, **{"implement:claude": [DONE, DONE, DONE]})
    out = run(repo, {"task": "add unit tests for parser", "agents": agents})
    assert out["result"]["tests"]["passed"] is False
    assert "docs" not in labels(out["calls"]) and out["result"]["docs"] == NO_DOCS


def test_constrained_scout_is_not_run(repo, write_config):
    # Near the limit the router asks for one atomic task and a human: not worth a scout.
    write_config({"engines": {"codex": False}})
    (repo / ".claude" / "engine-state.json").write_text(json.dumps({"claude": {"status": "near_limit", "remaining_pct": 20}}))
    out = run(repo, {"task": "add unit tests for parser", "agents": SCOUT_AGENTS})
    assert "scout" not in labels(out["calls"]) and "implement:claude" in labels(out["calls"])


def test_unsplit_review_skips_style_agent(repo, write_config):
    write_config({"review": {"split": False}, "balance": {"mode": "off"}})
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "small"}, "implement:claude": DONE}})
    assert "review:style" not in labels(out["calls"]) and "step:style_review" not in labels(out["calls"])
    main = next(c for c in out["calls"] if c["label"] == "step:review")
    assert "--style-skipped" in main["command"]
    [request] = (repo / ".claude" / "orchestrator" / "runs" / out["result"]["task_id"]).glob("*-review/request.md")
    assert "- standards:" in request.read_text() and "- correctness:" in request.read_text()


def test_failed_style_agent_is_not_a_failure(repo):
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "small"}, "implement:claude": DONE, "review:codex": NO_FINDINGS}})
    assert "review:style" in labels(out["calls"])
    assert out["result"]["review_findings"] == [] and out["result"]["requires_human_review"] is True
    assert out["result"]["lint"] == {"skipped": True}


def test_trivial_task_skips_scout_plan_and_review(repo, write_config):
    write_config({"commands": {"lint": "echo lint-bad; exit 1"}})
    out = run(repo, {"task": "fix typo in README", "agents": {"implement:claude": DONE, "review:claude": NO_FINDINGS}})
    result = out["result"]
    assert result["implementation_model"] == "haiku"
    assert not [c for c in labels(out["calls"]) if c in ("scout", "plan", "docs") or c.startswith(("review:", "route:docs"))]
    assert result["docs"] == NO_DOCS
    assert result["review_engine"] == "none"
    assert result["lint"]["passed"] is False and result["requires_human_review"] is True, "lint gates trivial work"
    write_config({"commands": {"lint": "echo lint-ok"}})
    clean = run(repo, {"task": "fix typo in README", "agents": {"implement:claude": DONE}})["result"]
    assert clean["lint"]["passed"] is True and clean["requires_human_review"] is False


def test_critical_task_plans_and_reviews_on_codex(repo, monkeypatch):
    monkeypatch.setenv("FAKE_REVIEW_OUT", '{"findings": [{"severity": "medium", "title": "missing test"}]}')
    out = run(repo, {"task": "Refactor the authentication service and add tests", "agents": {
        "scout": {"files": ["auth.py"], "impact": "auth"},
        "plan": {"assessment": "a", "steps": ["s1"], "risks": ["r"], "test_strategy": "t"},
        "implement:claude": DONE, "review:style": NO_FINDINGS}})
    result = out["result"]
    assert result["route"] == "critical" and result["implementation_model"] == "opus"
    assert result["review_engine"] == "codex"
    assert result["review_findings"][0]["title"] == "missing test"
    # The Claude review agents keep the findings schema (category optional, six values).
    style = next(c for c in out["calls"] if c["label"] == "review:style")
    finding = style["schema"]["properties"]["findings"]["items"]
    assert "category" not in finding["required"]
    assert finding["properties"]["category"] == {
        "type": "string", "enum": ["correctness", "efficiency", "best-practice", "security", "standards", "reduction"]}
    assert "plan" in labels(out["calls"])


def test_claude_limited_routes_implementation_to_codex(repo):
    set_state(repo, claude="limited")
    out = run(repo, {"task": "add unit tests for parser", "agents": {"review:codex": NO_FINDINGS}})
    result = out["result"]
    assert result["implementation_engine"] == "codex"
    assert result["files_changed"] == ["app.py"]
    assert result["review_engine"] == "codex"
    handoff = (repo / result["handoffs"][0]).read_text()
    assert "## Replacement engine\ncodex" in handoff


def test_claude_usage_limit_mid_task_hands_remaining_work_to_codex(repo, write_config):
    write_config({"balance": {"mode": "off"}})
    limited = dict(DONE, status="partial", completed_work="Wrote parser tests for dates",
                   remaining_work="Write parser tests for numbers", usage_limited=True)
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "small"}, "implement:claude": limited, "review:codex": NO_FINDINGS}})
    result = out["result"]
    assert result["implementation_engine"] == "codex"
    assert result["fallback_events"][0]["from"] == "claude" and result["fallback_events"][0]["to"] == "codex"
    assert state(repo)["claude"]["status"] == "limited"
    handoff = (repo / result["fallback_events"][0]["handoff"]).read_text()
    assert "## Remaining work\nWrite parser tests for numbers" in handoff
    assert "## Do not redo\nWrote parser tests for dates" in handoff


def test_codex_usage_limit_hands_off_to_claude(repo, monkeypatch, write_config):
    monkeypatch.setenv("FAKE_CODEX", "limit")
    write_config({"routing": {"scout": {"standard": {"models": ["haiku"], "effort": "low"}}}})  # the limit hits implementation
    set_state(repo, claude="near_limit")
    out = run(repo, {"task": "add unit tests for parser", "agents": {"implement:claude": DONE, "review:claude": NO_FINDINGS}})
    result, calls = out["result"], out["calls"]
    assert result["fallback_events"][0]["from"] == "codex" and result["fallback_events"][0]["to"] == "claude"
    assert result["implementation_engine"] == "claude"
    assert state(repo)["codex"]["status"] == "limited"
    impl = next(c for c in calls if c["label"] == "implement:claude")
    assert "handoff-codex.md" in impl["prompt"] and "Do not redo" in impl["prompt"]
    assert "add unit tests for parser" not in impl["prompt"], "fallback engine must get the handoff, not the broad prompt"


def test_both_engines_limited_stops(repo):
    set_state(repo, claude="limited", codex="limited")
    out = run(repo, {"task": "add unit tests for parser", "agents": {}})
    assert out["result"]["implementation_engine"] == "none"
    assert out["result"]["requires_human_review"] is True
    assert all(c["kind"] == "bash" for c in out["calls"])


def test_codex_review_limit_falls_back_to_claude_review(repo, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX", "limit")
    out = run(repo, {"task": "rotate production credentials", "agents": {
        "scout": {"files": [], "impact": "x"},
        "plan": {"assessment": "a", "steps": ["s"], "risks": [], "test_strategy": "t"},
        "implement:claude": DONE,
        "review:claude": {"findings": [{"severity": "blocker", "title": "no rollback"}]}}})
    result = out["result"]
    assert result["review_engine"] == "claude"
    assert result["fallback_events"][-1]["phase"] == "review"
    assert result["requires_human_review"] is True


def test_configured_tests_run(repo, write_config):
    write_config({"commands": {"test": "echo tests-ran; exit 3"}})
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": [], "impact": "x"}, "implement:claude": DONE, "review:claude": NO_FINDINGS}})
    tests = out["result"]["tests"]
    assert tests["exit_code"] == 3 and tests["passed"] is False and "tests-ran" in tests["output_tail"]


def test_adaptive_split_sends_some_tasks_to_codex(repo):
    engines = set()
    for i in range(8):
        out = run(repo, {"task": f"add unit tests for module {i}", "agents": {
            "scout": {"files": [], "impact": "x"}, "implement:claude": DONE,
            "review:claude": NO_FINDINGS, "review:codex": NO_FINDINGS}})
        result = out["result"]
        engines.add(result["implementation_engine"])
        assert result["review_engine"] != result["implementation_engine"]
        if result["implementation_engine"] == "codex":
            assert result["implementation_model"] == "gpt-6.1-terra"
    assert engines == {"claude", "codex"}


def test_failing_tests_get_one_fix_pass(repo, write_config):
    write_config({"commands": {"test": "test -f .fixed || { touch .fixed; echo FAIL; exit 1; }"}, "balance": {"mode": "off"}})
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "x"}, "implement:claude": [DONE, DONE], "review:codex": NO_FINDINGS, "review:style": NO_FINDINGS}})
    result = out["result"]
    assert result["tests"]["passed"] is True
    assert [e["why"] for e in result["fix_events"]] == ["fix pass on the same engine"]
    fix_prompt = [c for c in out["calls"] if c["label"] == "implement:claude"][1]["prompt"]
    assert "handoffs/" in fix_prompt
    assert result["requires_human_review"] is False


def test_scout_upgrade_runs_plan_at_new_tier(repo, write_config):
    write_config({"balance": {"mode": "off"}})
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "broad", "route": "complex", "route_reason": "multiple modules"},
        "plan": {"assessment": "a", "steps": ["s"], "risks": [], "test_strategy": "t"},
        "implement:claude": DONE, "review:codex": NO_FINDINGS}})
    assert out["result"]["route"] == "complex"
    assert out["result"]["implementation_effort"] == "high"
    assert "plan" in labels(out["calls"])
    assert "step:review" in labels(out["calls"])
    assert out["result"]["reroute_events"] == [
        {"source": "scout", "from": "standard", "to": "complex", "reason": "multiple modules"}]


def test_scout_cannot_downgrade_critical(repo, write_config):
    write_config({"balance": {"mode": "off"}})
    out = run(repo, {"task": "Refactor the authentication service and add tests", "agents": {
        "scout": {"files": [], "impact": "small", "route": "standard", "route_reason": "small"},
        "plan": {"assessment": "a", "steps": ["s"], "risks": [], "test_strategy": "t"},
        "implement:claude": DONE, "review:codex": NO_FINDINGS}})
    assert out["result"]["route"] == "critical"
    assert out["result"]["reroute_events"] == []


def test_review_after_escalated_fix_excludes_every_writer(repo, write_config):
    """Sonnet implements, Codex terra fixes: neither reviews; opus is at least as capable as both."""
    write_config({"commands": {"test": "grep -q changed app.py 2>/dev/null || { echo FAIL; exit 1; }"},
                  "balance": {"mode": "off"}})
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "x"}, "implement:claude": [DONE, DONE],
        "review:claude": NO_FINDINGS, "review:codex": NO_FINDINGS, "review:style": NO_FINDINGS}})
    result = out["result"]
    assert [(e["engine"], e["why"]) for e in result["fix_events"]] == [
        ("claude", "fix pass on the same engine"), ("codex", "escalation to another engine")]
    assert result["writers"] == ["sonnet", "gpt-6.1-terra"]
    assert result["tests"]["passed"] is True
    assert result["review_engine"] == "claude" and "review:codex" not in labels(out["calls"])
    assert next(c for c in out["calls"] if c["label"] == "review:claude")["model"] == "opus"
    route = next(c for c in out["calls"] if c["label"] == "route" and "'gpt-6.1-terra'" in c["command"])
    assert "--implementation-model 'sonnet' --implementation-model 'gpt-6.1-terra'" in route["command"]


def test_implementer_reroutes_with_handoff(repo, write_config):
    write_config({"balance": {"mode": "off"}})
    partial = dict(DONE, status="partial", completed_work="investigated", remaining_work="finish change",
                   reroute="up", reroute_reason="multiple modules")
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": [], "impact": "x"}, "implement:claude": [partial, DONE], "review:codex": NO_FINDINGS,
        "plan": {"assessment": "a", "steps": ["split parser"], "risks": [], "test_strategy": "t"}}})
    assert labels(out["calls"]).index("plan") > labels(out["calls"]).index("implement:claude"), "upgrade gets a plan"
    calls = [c for c in out["calls"] if c["label"] == "implement:claude"]
    assert len(calls) == 2 and calls[1]["effort"] == "high" and "handoffs/" in calls[1]["prompt"]
    handoff = (repo / out["result"]["handoffs"][0]).read_text()
    assert "investigated" in handoff and "finish change" in handoff and "split parser" in handoff
    assert out["result"]["reroute_events"] == [
        {"source": "implementer", "from": "standard", "to": "complex", "reason": "multiple modules"}]
    assert out["result"]["fallback_events"] == []


def test_only_one_reroute(repo, write_config):
    write_config({"balance": {"mode": "off"}})
    partial = dict(DONE, status="partial", remaining_work="finish", reroute="up", reroute_reason="harder")
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": [], "impact": "broad", "route": "complex", "route_reason": "broad"},
        "plan": {"assessment": "a", "steps": ["s"], "risks": [], "test_strategy": "t"},
        "implement:claude": partial, "review:codex": NO_FINDINGS}})
    assert out["result"]["route"] == "complex"
    assert len(out["result"]["reroute_events"]) == 1
    assert labels(out["calls"]).count("implement:claude") == 1


def test_reroute_does_not_consume_fallback_attempt(repo, write_config, monkeypatch):
    write_config({"balance": {"mode": "off"}})
    monkeypatch.setenv("FAKE_CODEX", "limit")
    partial = dict(DONE, status="partial", remaining_work="finish", reroute="down", reroute_reason="simple")
    # A one-step downgrade to trivial still routes to Claude; its later limit can use Codex.
    limited = dict(DONE, status="partial", remaining_work="finish", usage_limited=True)
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": [], "impact": "x"}, "implement:claude": [partial, limited], "review:claude": NO_FINDINGS}})
    assert out["result"]["reroute_events"][0]["to"] == "trivial"
    assert out["result"]["fallback_events"][0]["to"] == "codex"


def test_resumed_handoff_skips_scout_and_plan(repo, write_config):
    write_config({"balance": {"mode": "off"}})
    handoff = repo / ".claude" / "orchestrator" / "handoffs" / "t.md"
    handoff.parent.mkdir(parents=True)
    handoff.write_text("## Remaining work\nfinish")
    out = run(repo, {"task": "debug the flaky parser", "args": {"handoff": ".claude/orchestrator/handoffs/t.md"},
                     "agents": {"implement:claude": DONE, "review:codex": NO_FINDINGS}})
    assert "scout" not in labels(out["calls"]) and "plan" not in labels(out["calls"])


OR_MODEL = "openai/gpt-6.1-terra"
RUNS = (".claude", "orchestrator", "openrouter-runs")


@pytest.fixture
def openrouter(repo, write_config, fake_openrouter, monkeypatch):
    """Enable OpenRouter with gpt-6.1-terra on it; the runner reaches the fake key server."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("OPENROUTER_POLL_SECONDS", "0.2")

    def configure(**extra):
        write_config({"engines": {"openrouter": True}, "balance": {"mode": "off"},
                      "models": {"gpt-6.1-terra": {"engines": {"openrouter": OR_MODEL}}}, **extra})
    return configure


def test_fallback_claude_to_openrouter_when_codex_limited(repo, openrouter):
    openrouter()
    set_state(repo, codex="limited")
    limited = dict(DONE, status="partial", completed_work="Wrote parser tests for dates",
                   remaining_work="Write parser tests for numbers", usage_limited=True)
    out = run_approved(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "small"}, "implement:claude": limited}})
    result = out["result"]
    assert result["fallback_events"][0]["from"] == "claude" and result["fallback_events"][0]["to"] == "openrouter"
    assert (result["implementation_engine"], result["implementation_model"]) == ("openrouter", OR_MODEL)
    assert result["files_changed"] == ["app.py"]
    assert state(repo)["claude"]["status"] == "limited"
    handoff = (repo / result["fallback_events"][0]["handoff"]).read_text()
    assert "## Replacement engine\nopenrouter" in handoff and "## Remaining work\nWrite parser tests for numbers" in handoff


def test_headless_workflow_never_uses_openrouter_without_approval(repo, openrouter):
    openrouter()
    set_state(repo, codex="limited")
    limited = dict(DONE, status="partial", completed_work="Wrote parser tests for dates",
                   remaining_work="Write parser tests for numbers", usage_limited=True)
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "small"}, "implement:claude": limited}})
    commands = " ".join(c.get("command", "") + c.get("prompt", "") for c in out["calls"])
    assert "openrouter_run.py" not in commands and "review_run.py" not in commands
    assert out["result"]["implementation_engine"] != "openrouter"
    assert not any(e["to"] == "openrouter" for e in out["result"].get("fallback_events", []))


def test_openrouter_pause_stops_for_human(repo, openrouter, fake_openrouter, monkeypatch):
    openrouter(openrouter={"budget": {"daily_usd": 1}})
    set_state(repo, claude="limited", codex="limited")
    monkeypatch.setenv("FAKE_SLEEP", "5")
    runs = repo.joinpath(*RUNS)

    def overspend():  # once Codex runs, the next spend poll crosses the daily cap
        deadline = time.monotonic() + 30
        while not list(runs.glob("*/pid")) and time.monotonic() < deadline:
            time.sleep(0.05)
        fake_openrouter.key_data["usage_daily"] = 5

    threading.Thread(target=overspend, daemon=True).start()
    out = run_approved(repo, {"task": "add unit tests for parser", "agents": {}})
    run_id = next(runs.iterdir()).name
    subprocess.run([sys.executable, str(ROOT / "scripts" / "openrouter_run.py"), "--stop", run_id], capture_output=True)
    result = out["result"]
    assert result["requires_human_review"] is True
    assert result["summary"] == (f"OpenRouter paused over its daily budget: run openrouter_run.py --resume {run_id}"
                                 f" or --stop {run_id}.")
    assert not [c for c in out["calls"] if c["kind"] == "agent"]


SUPERCRITICAL = {"route": "supercritical", "reason": "test"}
PLAN = {"assessment": "a", "steps": ["s"], "risks": [], "test_strategy": "t"}


def test_supercritical_headless_auto_uses_medium(repo):
    out = run(repo, {"task": "migrate the billing ledger", "args": {"classification": SUPERCRITICAL, "permission_mode": "auto"},
                     "agents": {"scout": {"files": [], "impact": "x"}, "plan": PLAN, "implement:claude": DONE,
                                "review:claude": NO_FINDINGS, "review:style": NO_FINDINGS}})
    calls = out["calls"]
    plan = next(c for c in calls if c["label"] == "plan")
    assert (plan["model"], plan["effort"]) == ("claude-fable-5-2", "medium")
    assert next(c for c in calls if c["label"] == "implement:claude")["model"] == "opus"
    review = next(c for c in calls if c["label"] == "review:claude")
    assert (review["model"], review["effort"]) == ("claude-fable-5-2", "medium")
    assert out["result"]["route"] == "supercritical"


def test_supercritical_auto_inherits_parent_effort(repo):
    subprocess.run([sys.executable, str(ROOT / "scripts" / "engine_state.py"), "set-effort", "--task-id", "parent-1",
                    "--effort", "high"], check=True, capture_output=True)
    out = run(repo, {"task": "migrate the billing ledger", "args": {
        "classification": SUPERCRITICAL, "permission_mode": "auto", "parent_task_id": "parent-1"},
        "agents": {"scout": {"files": [], "impact": "x"}, "plan": PLAN, "implement:claude": DONE, "review:claude": NO_FINDINGS}})
    assert next(c for c in out["calls"] if c["label"] == "plan")["effort"] == "high"


def test_supercritical_default_runs_at_medium_without_permission_mode(repo):
    out = run(repo, {"task": "migrate the billing ledger", "args": {"classification": SUPERCRITICAL},
                     "agents": {"scout": {"files": [], "impact": "x"}, "plan": PLAN,
                                "implement:claude": DONE, "review:claude": NO_FINDINGS,
                                "review:style": NO_FINDINGS}})
    plan = next(c for c in out["calls"] if c["label"] == "plan")
    assert (plan["model"], plan["effort"]) == ("claude-fable-5-2", "medium")


def test_supercritical_fix_escalation_never_uses_top_model(repo, write_config):
    write_config({"commands": {"test": "echo FAIL; exit 1"}})
    out = run(repo, {"task": "migrate the billing ledger", "args": {"classification": SUPERCRITICAL, "permission_mode": "auto"},
                     "agents": {"scout": {"files": [], "impact": "x"}, "plan": PLAN, "implement:claude": [DONE, DONE],
                                "review:claude": NO_FINDINGS, "review:style": NO_FINDINGS}})
    impls = [c for c in out["calls"] if c["label"] == "implement:claude"]
    assert len(impls) == 2 and all(c["model"] == "opus" for c in impls), "the top model never implements"
    assert [e["why"] for e in out["result"]["fix_events"]] == ["fix pass on the same engine"]


def test_unavailable_architecture_skips_plan(repo, write_config):
    write_config({"balance": {"mode": "off"},
                  "routing": {"architecture": {"complex": {"models": ["gpt-6-astra"], "effort": "high"}}}})
    set_state(repo, codex="limited")
    out = run(repo, {"task": "add unit tests for parser", "args": {"classification": {"route": "complex", "reason": "test"}},
                     "agents": {"scout": {"files": [], "impact": "x"}, "implement:claude": DONE, "review:claude": NO_FINDINGS}})
    assert "plan" not in labels(out["calls"]) and "implement:claude" in labels(out["calls"])
    assert out["result"]["implementation_engine"] == "claude"


def test_workflow_takes_the_higher_tier_when_the_decider_is_unsure(repo, write_config, monkeypatch, fake_openrouter):
    from test_decide_route import enable_decider
    enable_decider(write_config, monkeypatch, balance={"mode": "off"})
    fake_openrouter.chat_body = fake_openrouter.answer(
        '{"route": "standard", "confidence": 0.5, "alternative": "complex", "reason": "unclear"}')
    out = run(repo, {"task": "add unit tests for parser", "agents": SCOUT_AGENTS})
    assert out["result"]["route"] == "complex"
    assert "decider unsure (0.5): took complex" in out["logs"]


def test_long_task_id_is_replaced(repo):
    out = run(repo, {"task": "fix typo in README", "args": {"task_id": "a" * 65},
                     "agents": {"implement:claude": DONE, "review:claude": NO_FINDINGS}})
    assert out["result"]["task_id"].startswith("fix-typo-in-readme-")


def test_workflow_uses_decider_route_and_falls_back_to_keywords(repo, write_config, monkeypatch, fake_openrouter):
    from test_decide_route import enable_decider
    enable_decider(write_config, monkeypatch, balance={"mode": "off"})
    fake_openrouter.chat_body = fake_openrouter.answer('{"route": "trivial", "confidence": 0.95, "reason": "tiny"}')
    out = run(repo, {"task": "add unit tests for parser", "agents": {"implement:claude": DONE}})
    assert out["result"]["route"] == "trivial", "the decider's route wins over the keyword standard"
    assert "decide_route.py" in next(c for c in out["calls"] if c["label"] == "classify")["command"]
    fake_openrouter.chat_status = 500
    out = run(repo, {"task": "add unit tests for parser", "agents": SCOUT_AGENTS})
    assert out["result"]["route"] == "standard", "exit 3 falls back to the keyword classifier"
    calls = len(fake_openrouter.chat_requests)
    out = run(repo, {"task": "add unit tests for parser", "args": {"decider": False}, "agents": SCOUT_AGENTS})
    assert out["result"]["route"] == "standard" and len(fake_openrouter.chat_requests) == calls


RESEARCH = {"report": "Library 2.0 renamed connect() to open() (docs, 2026-05)."}
QUERY = "What changed in library 2.0?"
FLAGGED = {"route": "standard", "reason": "test", "needs_research": True}


def research_run_calls(out):
    """Research steps that went through orchestrate.py (Codex or OpenRouter)."""
    return [c for c in out["calls"] if c["label"] == "step:research"]


def runner_file(repo, role, name):
    return next((repo / ".claude" / "orchestrator" / "runs").glob(f"*/*-{role}/{name}"))


def test_unflagged_or_nonboolean_flag_does_not_research(repo, write_config):
    write_config({"engines": {"codex": False}})
    for flag in ({}, {"needs_research": "yes"}):
        out = run(repo, {"task": "add unit tests for parser", "args": {"classification": {
            "route": "standard", "reason": "test", **flag}}, "agents": dict(SCOUT_AGENTS, research=RESEARCH)})
        assert not [label for label in labels(out["calls"]) if "research" in label]


def test_trivial_flagged_task_skips_research(repo, write_config):
    write_config({"engines": {"codex": False}})
    out = run(repo, {"task": "fix typo in README", "args": {"classification": dict(FLAGGED, route="trivial")},
                     "agents": {"implement:claude": DONE, "research": RESEARCH}})
    assert not [label for label in labels(out["calls"]) if "research" in label]


def test_flagged_task_researches_before_plan_and_feeds_both_prompts(repo, write_config):
    write_config({"balance": {"mode": "off"}})
    out = run(repo, {"task": "update the parser", "args": {"classification": dict(FLAGGED, route="complex", research_query=QUERY)},
                     "agents": dict(SCOUT_AGENTS, plan=PLAN, research=RESEARCH)})
    order = labels(out["calls"])
    assert order.index("research") < order.index("plan")
    research = next(c for c in out["calls"] if c["label"] == "research")
    assert research["agentType"] == "cost-aware-orchestrator:researcher" and QUERY in research["prompt"]
    calls = {c["label"]: c for c in out["calls"]}
    assert RESEARCH["report"] in calls["plan"]["prompt"] and RESEARCH["report"] in calls["implement:claude"]["prompt"]
    saved = next((repo / ".claude" / "orchestrator" / "runs").glob("*/research.md")).read_text()
    assert saved.startswith("Research report (") and RESEARCH["report"] in saved


def test_research_runs_on_openrouter_with_the_generic_query_only(repo, openrouter, fake_openrouter):
    openrouter(routing={"research": {"standard": {"models": ["sonar", "haiku"], "effort": "low"}}})
    set_state(repo, claude="limited", codex="limited")
    fake_openrouter.chat_body = fake_openrouter.answer("Library 2.0 renamed connect().")
    task = "update the parser"
    out = run_approved(repo, {"task": task, "args": {"classification": dict(FLAGGED, research_query=QUERY)}, "agents": {}})
    assert research_run_calls(out)
    assert runner_file(repo, "research", "query.txt").read_text().strip() == QUERY
    sent = [json.loads(r["body"]) for r in fake_openrouter.chat_requests if "perplexity" in r["body"]]
    assert sent and sent[0]["model"] == "perplexity/sonar" and task not in json.dumps(sent)


def test_openrouter_research_without_a_generic_query_is_skipped(repo, openrouter, fake_openrouter):
    openrouter()
    set_state(repo, claude="limited", codex="limited")
    out = run(repo, {"task": "update the parser", "args": {"classification": FLAGGED}, "agents": {}})
    assert not research_run_calls(out)
    assert not [r for r in fake_openrouter.chat_requests if "perplexity" in r["body"]]


def test_openrouter_research_limit_marks_it_and_the_task_continues(repo, write_config, monkeypatch, fake_openrouter):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    write_config({"engines": {"openrouter": True}, "balance": {"mode": "off"},
                  "routing": {"research": {"standard": {"models": ["sonar"], "effort": "low"}}}})
    fake_openrouter.chat_status = 402
    out = run_approved(repo, {"task": "update the parser", "args": {"classification": dict(FLAGGED, research_query=QUERY)},
                     "agents": dict(SCOUT_AGENTS, research=RESEARCH)})
    assert len(research_run_calls(out)) == 1, "never retried on OpenRouter"
    assert state(repo)["openrouter"]["status"] == "limited"
    assert "implement:claude" in labels(out["calls"])


def test_research_failing_on_every_engine_still_implements(repo, write_config):
    write_config({"engines": {"codex": False}})
    out = run(repo, {"task": "update the parser", "args": {"classification": dict(FLAGGED, research_query=QUERY)},
                     "agents": SCOUT_AGENTS})
    assert "research" in labels(out["calls"]) and out["result"]["implementation_engine"] == "claude"
    assert any("research failed" in line for line in out["logs"])


def test_codex_research_uses_search_and_read_only_sandbox(repo, write_config):
    write_config({"balance": {"mode": "off"}, "routing": {"research": {"standard": {"models": ["gpt-6.1-terra", "haiku"], "effort": "low"}}}})
    out = run(repo, {"task": "update the parser", "args": {"classification": dict(FLAGGED, research_query=QUERY)},
                     "agents": SCOUT_AGENTS})
    # CODEX_SEARCH=1 and the read-only sandbox are set by orchestrate.py (tests/test_orchestrate.py).
    assert "--role research" in research_run_calls(out)[0]["command"]
    assert QUERY in runner_file(repo, "research", "prompt.md").read_text()


def long_codex(write_config, monkeypatch, tmp_path, body, route, role):
    """Fake Codex that writes `body` to its -o file and a long stdout, so only the file keeps the start."""
    codex = tmp_path / "codex-long"
    codex.write_text('#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && printf "%s" "$BODY" > "$2"; shift; done\n'
                     'echo "START-OF-STDOUT"; head -c 5000 /dev/zero | tr "\\0" x; echo\n')
    codex.chmod(0o755)
    monkeypatch.setenv("CODEX_BIN", str(codex))
    monkeypatch.setenv("BODY", body)
    write_config({"balance": {"mode": "off"}, "routing": {role: {route: {"models": ["gpt-6.1-terra", "haiku"], "effort": "low"}}}})


CODEX_ROLES = [("research", "standard", "Research report"), ("scout", "standard", "Scout findings"),
               ("architecture", "complex", "Architect plan")]


@pytest.mark.parametrize("role, route, heading", CODEX_ROLES)
@pytest.mark.parametrize("body, kept", [("FINDINGS-FIRST " + "y" * 5000, "FINDINGS-FIRST"), ("", "x" * 100)])
def test_long_codex_answer_keeps_its_start(repo, write_config, monkeypatch, tmp_path, role, route, heading, body, kept):
    long_codex(write_config, monkeypatch, tmp_path, body, route, role)
    classification = dict(FLAGGED, route=route, research_query=QUERY if role == "research" else "")
    out = run(repo, {"task": "update the parser", "args": {"classification": classification},
                     "agents": dict(SCOUT_AGENTS, plan=PLAN, research=RESEARCH)})
    prompt = next(c for c in out["calls"] if c["label"] == "implement:claude")["prompt"]
    section = prompt[prompt.index(heading):]
    assert kept in section
    assert "START-OF-STDOUT" not in section


def test_architect_research_query_runs_one_research_after_plan(repo, write_config):
    write_config({"balance": {"mode": "off"}})
    out = run(repo, {"task": "update the parser", "args": {"classification": {"route": "complex", "reason": "test"}},
                     "agents": dict(SCOUT_AGENTS, plan=dict(PLAN, research_query=QUERY), research=RESEARCH)})
    order = labels(out["calls"])
    assert order.count("research") == 1 and order.index("plan") < order.index("research")
    calls = {c["label"]: c for c in out["calls"]}
    assert RESEARCH["report"] not in calls["plan"]["prompt"] and RESEARCH["report"] in calls["implement:claude"]["prompt"]


def test_long_research_report_keeps_its_first_characters(repo, openrouter, fake_openrouter):
    openrouter(routing={"research": {"standard": {"models": ["sonar", "haiku"], "effort": "low"}}})
    set_state(repo, claude="limited", codex="limited")
    fake_openrouter.chat_body = fake_openrouter.answer("FINDINGS-FIRST " + "x" * 4000 + " LAST-WORDS")
    out = run_approved(repo, {"task": "update the parser", "args": {"classification": dict(FLAGGED, research_query=QUERY)}, "agents": {}})
    text = "".join((repo / h).read_text() for h in out["result"]["handoffs"])
    assert "FINDINGS-FIRST" in text and "LAST-WORDS" not in text


def test_skipped_research_does_not_block_the_architect_query(repo, openrouter, fake_openrouter):
    openrouter(routing={"research": {"complex": {"models": ["sonar"], "effort": "low"}}})
    fake_openrouter.chat_body = fake_openrouter.answer("Library 2.0 renamed connect().")
    out = run_approved(repo, {"task": "update the parser", "args": {"classification": dict(FLAGGED, route="complex")},
                     "agents": dict(SCOUT_AGENTS, plan=dict(PLAN, research_query=QUERY))})
    assert any("research skipped" in line for line in out["logs"])
    assert len(research_run_calls(out)) == 1
    assert [json.loads(r["body"])["model"] for r in fake_openrouter.chat_requests if "perplexity" in r["body"]] == ["perplexity/sonar"]
    order = labels(out["calls"])
    assert order.index("plan") < order.index("step:research")


def test_main_review_on_openrouter_is_one_call(repo, write_config, monkeypatch, fake_openrouter):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    write_config({"engines": {"openrouter": True}, "balance": {"mode": "off"}, "review": {"split": False},
                  "models": {"or-strong": {"score": 99, "engines": {"openrouter": "vendor/strong"}}},
                  "routing": {"review": {"standard": {"models": ["or-strong"], "effort": "medium"}}}})
    fake_openrouter.chat_body = fake_openrouter.answer('{"findings": []}')
    out = run_approved(repo, {"task": "add unit tests for parser", "args": {"classification": {"route": "standard", "reason": "t"}},
                     "agents": {"implement:claude": DONE}}, review=True)
    assert out["result"]["review_engine"] == "openrouter" and labels(out["calls"]).count("step:review") == 1
    # One chat call through review_run.py; the agentic runner (openrouter_run.py) never starts.
    chats = [json.loads(r["body"]) for r in fake_openrouter.chat_requests if r["path"] == "/chat/completions"]
    assert [c["model"] for c in chats] == ["vendor/strong"] and not repo.joinpath(*RUNS).exists()


def test_unsupported_codex_model_marks_only_the_model_and_hands_off(repo, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX", "unsupported")
    set_state(repo, claude="near_limit")
    out = run(repo, {"task": "add unit tests for parser", "agents": {"implement:claude": DONE, "review:claude": NO_FINDINGS}})
    result = out["result"]
    event = result["fallback_events"][0]
    assert (event["from"], event["to"]) == ("codex", "claude")
    assert event["reason"].startswith("codex model ") and event["reason"].endswith(" unsupported")
    assert result["implementation_engine"] == "claude"
    codex = state(repo)["codex"]
    assert codex["status"] != "unavailable" and codex["unsupported_models"]


def test_unavailable_codex_review_falls_back_and_is_marked(repo, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX", "logged_out")
    out = run(repo, {"task": "rotate production credentials", "agents": {
        "scout": {"files": [], "impact": "x"},
        "plan": {"assessment": "a", "steps": ["s"], "risks": [], "test_strategy": "t"},
        "implement:claude": DONE, "review:claude": NO_FINDINGS}})
    result = out["result"]
    assert result["review_engine"] == "claude"
    assert result["fallback_events"][-1]["reason"] == "codex unavailable (logged_out)"
    codex = state(repo)["codex"]
    assert codex["status"] == "unavailable" and "logged_out" in codex["last_error"]


def test_runner_crash_after_implementation_degrades_to_human_review(repo, write_config):
    """A crash in a later step (here the review request builder) must not abort the task after code changed."""
    write_config({"balance": {"mode": "off"}, "paths": {"exclude": 5}})
    out = run(repo, {"task": "add unit tests for parser", "agents": {
        "scout": {"files": ["parser.py"], "impact": "small"}, "implement:claude": DONE, "review:style": NO_FINDINGS}})
    result = out["result"]
    assert result["implementation_engine"] == "claude" and result["review_engine"] == "none"
    assert result["requires_human_review"] is True and result["review_findings"] == []


SPLIT = dict(PLAN, tasks=[
    {"id": "t1", "goal": "rename the helper", "tier": "standard", "files": ["app.py"], "depends_on": [], "acceptance": "tests pass"},
    {"id": "t2", "goal": "rework the scheduler", "tier": "complex", "files": ["app.py"], "depends_on": ["t1"], "acceptance": "tests pass"}])


def split_scenario(**agents):
    return {"task": "rework the scheduler and rename the helper",
            "args": {"classification": {"route": "complex", "reason": "test"}},
            "agents": dict({"scout": {"files": [], "impact": "x"}, "plan": SPLIT,
                            "implement:claude": [DONE, DONE], "review:claude": NO_FINDINGS}, **agents)}


def test_split_plan_runs_each_task_at_its_tier_then_one_review(repo, write_config):
    write_config({"engines": {"codex": False}})
    out = run(repo, split_scenario())
    impl = [c for c in out["calls"] if c["label"] == "implement:claude"]
    assert [c["effort"] for c in impl] == ["medium", "high"]  # standard row, then complex row
    assert ".t1/" in impl[0]["prompt"] and ".t2/" in impl[1]["prompt"]  # each points at its own step's brief.md
    brief = next((repo / ".claude/orchestrator/runs").glob("*.t1/*-implementation/brief.md")).read_text()
    assert "rename the helper" in brief and "Not yours: t2" in brief
    assert labels(out["calls"]).count("review:claude") == 1
    assert [(t["id"], t["tier"]) for t in out["result"]["tasks"]] == [("t1", "standard"), ("t2", "complex")]
    saved = json.loads((repo / ".claude/orchestrator/runs" / out["result"]["task_id"] / "plan.json").read_text())
    assert [t["status"] for t in saved["tasks"]] == ["done", "done"]
    assert any("--task-id" in c["command"] and ".t1" in c["command"] for c in out["calls"] if c["kind"] == "bash")


def test_split_task_with_red_tests_stops_before_the_next(repo, write_config):
    write_config({"engines": {"codex": False}, "commands": {"test": "false"}})
    out = run(repo, split_scenario(**{"implement:claude": [DONE, DONE, DONE]}))
    impl = [c for c in out["calls"] if c["label"] == "implement:claude"]
    assert impl and not any(".t2/" in c["prompt"] for c in impl)  # t2 never ran
    assert "review:claude" not in labels(out["calls"]) and out["result"]["requires_human_review"]
    saved = json.loads(next((repo / ".claude/orchestrator/runs").glob("*/plan.json")).read_text())
    assert saved["tasks"][0]["status"] == "pending"


def test_one_task_plan_runs_as_today(repo, write_config):
    write_config({"engines": {"codex": False}})
    out = run(repo, split_scenario(plan=dict(PLAN, tasks=SPLIT["tasks"][:1]), **{"implement:claude": [DONE]}))
    assert labels(out["calls"]).count("implement:claude") == 1 and out["result"]["tasks"] == []


def test_split_tasks_keep_the_workflow_parent(repo, write_config):
    write_config({"engines": {"codex": False}})
    scenario = split_scenario()
    scenario["args"]["parent_task_id"] = "gp"
    out = run(repo, scenario)
    steps = [c["command"] for c in out["calls"] if c["kind"] == "bash" and "--task-id" in c["command"] and ".t1'" in c["command"]]
    assert steps and all("--parent-task-id 'gp'" in c and "--parent-task-id '" + out["result"]["task_id"] + "'" in c for c in steps
                         if "orchestrate.py' step" in c or "route_engine.py" in c)


def test_rerun_with_the_same_task_id_resumes_the_split_plan(repo, write_config):
    write_config({"engines": {"codex": False}, "commands": {"test": "false"}})
    first = split_scenario(**{"implement:claude": [DONE, DONE]})
    first["args"]["task_id"] = "resume-me"
    run(repo, first)  # t1 stays red: stops, t1 pending
    write_config({"engines": {"codex": False}, "commands": {"test": "true"}})
    second = split_scenario()
    second["args"]["task_id"] = "resume-me"
    out = run(repo, second)
    impl = [c for c in out["calls"] if c["label"] == "implement:claude"]
    assert "plan" not in labels(out["calls"])  # no second architect call
    assert ".t1/" in impl[0]["prompt"] and ".t2/" in impl[1]["prompt"]
    assert labels(out["calls"]).count("review:claude") == 1
    saved = json.loads((repo / ".claude/orchestrator/runs/resume-me/plan.json").read_text())
    assert [t["status"] for t in saved["tasks"]] == ["done", "done"]


def test_a_resumed_run_that_stops_again_keeps_earlier_writers(repo, write_config):
    write_config({"engines": {"codex": False}, "commands": {"test": "true"}})
    first = split_scenario(**{"implement:claude": [DONE, dict(DONE, ok=False)]})
    first["args"]["task_id"] = "writers"
    run(repo, first)  # t1 done, t2 stops
    path = repo / ".claude/orchestrator/runs/writers/plan.json"
    saved = json.loads(path.read_text())
    assert [t["status"] for t in saved["tasks"]] == ["done", "pending"]
    saved["tasks"][0]["models"] = ["gpt-6.1-terra"]  # a model the second run never calls
    path.write_text(json.dumps(saved))
    second = split_scenario(**{"implement:claude": [dict(DONE, ok=False)]})
    second["args"]["task_id"] = "writers"
    assert "gpt-6.1-terra" in run(repo, second)["result"]["writers"]


def test_a_tampered_plan_task_stops_before_any_command(repo, write_config):
    write_config({"engines": {"codex": False}})
    root = repo / ".claude/orchestrator/runs/tamper"
    (root / "tasks").mkdir(parents=True)
    (root / "tasks/t1.md").write_text("x")
    task = {"id": "t1", "sub_task_id": "tamper.t1", "goal": "g", "tier": "standard; touch injected", "type": None,
            "files": [], "depends_on": [], "acceptance": "", "status": "pending", "models": []}
    (root / "plan.json").write_text(json.dumps({"parent": "tamper", "route": "complex", "objective": "", "notes": [],
                                                "tasks": [task]}))
    scenario = split_scenario()
    scenario["args"]["task_id"] = "tamper"
    out = run(repo, scenario)
    assert "implement:claude" not in labels(out["calls"]) and out["result"]["requires_human_review"]
    assert not (repo / "injected").exists()


def test_split_objective_is_built_on_disk_not_resent(repo, write_config):
    write_config({"engines": {"codex": False}})
    out = run(repo, split_scenario(scout={"files": [], "impact": "SCOUTMARK"}))
    [split] = [c for c in out["calls"] if c["label"] == "plan:split"]
    assert "SCOUTMARK" not in split["command"]
    brief = next((repo / ".claude/orchestrator/runs").glob("*/tasks/t1.md")).read_text()
    assert "rework the scheduler and rename the helper" in brief


def test_review_runs_at_a_floored_task_tier_above_the_route(repo, write_config):
    write_config({"engines": {"codex": False}})
    tasks = [dict(SPLIT["tasks"][0], goal="store the password hash"), SPLIT["tasks"][1]]
    out = run(repo, split_scenario(plan=dict(PLAN, tasks=tasks)))
    reviews = [line for line in route_commands(out) if "--role review" in line]
    assert out["result"]["route"] == "critical" and "--task-route critical" in reviews[-1]


def test_rerun_resumes_even_when_reclassified_lower(repo, write_config):
    write_config({"engines": {"codex": False}, "commands": {"test": "false"}})
    first = split_scenario(**{"implement:claude": [DONE, DONE]})
    first["args"]["task_id"] = "resume-low"
    stopped = run(repo, first)
    assert "task_id: resume-low" in stopped["result"]["summary"]
    saved = json.loads((repo / ".claude/orchestrator/runs/resume-low/plan.json").read_text())
    assert saved["tasks"][0]["status"] == "pending" and saved["tasks"][0]["models"]  # the stopped task's writer is kept
    write_config({"engines": {"codex": False}, "commands": {"test": "true"}})
    second = split_scenario()
    second["args"].update(task_id="resume-low", classification={"route": "standard", "reason": "test"})
    out = run(repo, second)
    calls = labels(out["calls"])
    assert "plan" not in calls and "scout" not in calls
    impl = [c for c in out["calls"] if c["label"] == "implement:claude"]
    assert ".t1/" in impl[0]["prompt"] and ".t2/" in impl[1]["prompt"]
    assert out["result"]["route"] == "complex"  # the plan's route, not the lower rerun classification


def test_rerun_of_a_finished_unreviewed_plan_goes_straight_to_review(repo, write_config):
    write_config({"engines": {"codex": False}})
    first = split_scenario(**{"review:claude": None})  # the review fails: the plan is complete but unreviewed
    first["args"]["task_id"] = "review-me"
    run(repo, first)
    saved = json.loads((repo / ".claude/orchestrator/runs/review-me/plan.json").read_text())
    assert [t["status"] for t in saved["tasks"]] == ["done", "done"] and not saved.get("reviewed")
    (repo / "earlier.py").write_text("x = 1\n")  # an earlier task's edit, still uncommitted
    (repo / "café.py").write_text("x = 1\n")  # git quotes non-ASCII names unless told not to
    (repo / "staged.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "staged.py"], cwd=repo, check=True)  # staged in a repo with no commits yet
    second = split_scenario(**{"review:style": NO_FINDINGS})
    second["args"]["task_id"] = "review-me"
    out = run(repo, second)
    calls = labels(out["calls"])
    assert "implement:claude" not in calls and "plan" not in calls and calls.count("review:claude") == 1
    assert {"earlier.py", "café.py", "staged.py"} <= set(out["result"]["files_changed"])
    assert out["result"]["summary"] == "Tasks t1, t2 done"
    assert [t["id"] for t in out["result"]["tasks"]] == ["t1", "t2"]
    saved = json.loads((repo / ".claude/orchestrator/runs/review-me/plan.json").read_text())
    assert saved["reviewed"] is True


def test_a_reviewed_plan_is_planned_again_on_a_rerun(repo, write_config):
    write_config({"engines": {"codex": False}})
    first = split_scenario(**{"review:style": NO_FINDINGS})
    first["args"]["task_id"] = "again"
    run(repo, first)
    second = split_scenario()
    second["args"]["task_id"] = "again"
    out = run(repo, second)
    assert "plan" in labels(out["calls"]) and labels(out["calls"]).count("implement:claude") == 2


def test_an_earlier_runs_research_is_not_added_to_the_briefs(repo, write_config):
    write_config({"engines": {"codex": False}})
    run_dir = repo / ".claude/orchestrator/runs/stale"
    run_dir.mkdir(parents=True)
    (run_dir / "research.md").write_text("STALEMARK")
    scenario = split_scenario()
    scenario["args"]["task_id"] = "stale"
    run(repo, scenario)
    assert "STALEMARK" not in (run_dir / "tasks/t1.md").read_text()


def stale_agents_doc(repo, monkeypatch):
    for key, value in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}.items():
        monkeypatch.setenv(key, value)
    (repo / "AGENTS.md").write_text("The parser lives in `app.py`.\n")
    (repo / "app.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "AGENTS.md", "app.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "c"], cwd=repo, check=True)
    (repo / "app.py").write_text("x = 2\n")


VERIFIED = {"changed": False, "files": [], "verified": ["AGENTS.md"], "user_docs": ["README.md"], "reason": "x"}


def test_docs_pass_starts_from_the_docs_check_report(repo, write_config, monkeypatch):
    write_config({"engines": {"codex": False}})
    stale_agents_doc(repo, monkeypatch)
    out = run(repo, {"task": "add unit tests for parser", "agents": dict(SCOUT_AGENTS, docs=VERIFIED)})
    [docs] = [c for c in out["calls"] if c["label"] == "docs"]
    assert "docs-report.json" in docs["prompt"]
    report = json.loads((repo / ".claude/orchestrator/runs" / out["result"]["task_id"] / "docs-report.json").read_text())
    assert {"doc": "AGENTS.md", "path": "app.py", "why": "names"} in report["docs_to_review"]
    assert out["result"]["docs"] == {"engine": "claude", "changed": False, "files": [],
                                     "verified": ["AGENTS.md"], "user_docs": ["README.md"]}


def test_docs_pass_without_a_report_still_runs(repo, write_config, monkeypatch):
    write_config({"engines": {"codex": False}, "docs_sync": {"stop_hook": "loud"}})
    stale_agents_doc(repo, monkeypatch)
    out = run(repo, {"task": "add unit tests for parser", "agents": dict(SCOUT_AGENTS, docs=DOCS)})
    [docs] = [c for c in out["calls"] if c["label"] == "docs"]
    assert "docs-report.json" not in docs["prompt"]
    assert any("docs report unavailable" in line for line in out["logs"])


def test_docs_report_helper_failure_does_not_lose_the_task(repo, write_config, monkeypatch):
    write_config({"engines": {"codex": False}})
    stale_agents_doc(repo, monkeypatch)
    out = run(repo, {"task": "add unit tests for parser", "fail_bash": ["docs:report"],
                     "agents": dict(SCOUT_AGENTS, docs=DOCS)})
    assert out["result"]["docs"]["engine"] == "claude"
    assert any("docs report unavailable" in line for line in out["logs"])
