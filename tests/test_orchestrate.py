"""orchestrate.py: one call per routed step, compact JSON back (fake Codex, fake OpenRouter)."""

import contextlib
import io
import json
import threading
from pathlib import Path

import orchestrate
from conftest import ROOT
from engine_state import load_state, now_iso

CODEX_ROW = {"routing": {"implementation": {"standard": {"models": ["gpt-6.1-terra"], "effort": "medium"}}}}


def call(*argv):
    """Run ``orchestrate.main`` and return ``(exit code, raw stdout)``."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = orchestrate.main(list(argv))
    return code, buf.getvalue()


def step(repo, *argv, role="implementation", task_route="standard", task_id="t1"):
    brief = repo / "brief.txt"
    if not brief.exists():
        brief.write_text("add a parser")
    code, raw = call("step", "--role", role, "--task-route", task_route, "--task-id", task_id,
                     "--brief", f"@{brief}", *argv)
    assert code == 0, raw
    return json.loads(raw)


def test_claude_route_returns_agent_call(repo, write_config):
    out = step(repo)
    assert out["status"] == "agent" and out["agent"] == "cost-aware-orchestrator:implementer"
    assert out["model"] and out["effort"] and "brief" in out["prompt"]
    assert Path(out["log_dir"], "brief.md").read_text() == "add a parser"


def test_codex_implementation_runs_and_reports_changed_files(repo, write_config):
    write_config(CODEX_ROW)
    out = step(repo, "--no-tests")
    assert (out["status"], out["engine"], out["files_changed"]) == ("done", "codex", ["app.py"])
    assert Path(out["log_dir"], "out").exists() and "codex done" in out["answer"]
    assert out["handoff"] == str(Path(out["log_dir"], "handoff.md"))


def test_preexisting_changes_are_not_reported(repo, write_config):
    write_config(CODEX_ROW)
    (repo / "app2.py").write_text("mine")
    assert step(repo, "--no-tests")["files_changed"] == ["app.py"]


def test_offer_only_gives_ask(repo, write_config, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config({"engines": {"openrouter": True},
                  "models": {"or-model": {"score": 99, "engines": {"openrouter": "vendor/model"}}},
                  "routing": {"implementation": {"standard": {"models": ["or-model"], "effort": "medium"}}}})
    out = step(repo)
    assert out["status"] == "ask" and out["openrouter_offer"]["model"] == "vendor/model"


def test_no_engine_gives_blocked(repo, write_config):
    write_config(dict(CODEX_ROW, engines={"codex": False}))
    out = step(repo)
    assert out["status"] == "blocked" and out["reason"]


def test_stdout_is_capped_and_valid_json(repo, write_config, monkeypatch):
    write_config(CODEX_ROW)
    monkeypatch.setenv("FAKE_CODEX", "big")
    code, raw = call("step", "--role", "implementation", "--task-route", "standard", "--task-id", "t1",
                     "--brief", "add a parser", "--no-tests")
    assert code == 0 and len(raw.strip()) <= 2000 and json.loads(raw)["status"] == "done"


def test_parallel_steps_get_distinct_dirs(repo):
    dirs = []
    threads = [threading.Thread(target=lambda: dirs.append(orchestrate.step_dir("t1", "review"))) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(dirs)) == 8


def test_bad_task_id_exits_2(repo):
    assert call("step", "--role", "implementation", "--task-route", "standard", "--task-id", "a b", "--brief", "x")[0] == 2


CODEX_THEN_CLAUDE = {"balance": {"mode": "off"}, "routing": {"implementation": {"standard": {"models": ["gpt-6.1-terra", "sonnet"], "effort": "medium"}}}}


def openrouter_row(monkeypatch, models):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    return {"engines": {"openrouter": True},
            "models": {"or-model": {"score": 99, "engines": {"openrouter": "vendor/model"}}},
            "routing": {"implementation": {"standard": {"models": models, "effort": "medium"}}}}


def test_codex_limit_marks_it_and_hands_to_claude(repo, write_config, monkeypatch):
    write_config(CODEX_THEN_CLAUDE)
    monkeypatch.setenv("FAKE_CODEX", "limit")
    out = step(repo, "--no-tests")
    assert out["status"] == "agent" and out["engine"] == "claude"
    assert out["fallback_events"] == [{"from": "codex", "to": "claude", "reason": "codex usage limit", "model": "gpt-6.1-terra"}]
    assert load_state()["codex"]["status"] == "limited" and out["handoff"] in out["prompt"]


def test_codex_unsupported_marks_only_the_model(repo, write_config, monkeypatch):
    write_config(CODEX_THEN_CLAUDE)
    monkeypatch.setenv("FAKE_CODEX", "unsupported")
    out = step(repo, "--no-tests")
    assert out["status"] == "agent" and out["fallback_events"][0]["reason"] == "codex model gpt-6.1-terra unsupported"
    codex = load_state()["codex"]
    assert codex["status"] != "unavailable" and "gpt-6.1-terra" in codex["unsupported_models"]


def test_codex_logged_out_marks_unavailable(repo, write_config, monkeypatch):
    write_config(CODEX_THEN_CLAUDE)
    monkeypatch.setenv("FAKE_CODEX", "logged_out")
    out = step(repo, "--no-tests")
    assert out["fallback_events"][0]["reason"] == "codex unavailable (logged_out)"
    assert load_state()["codex"]["status"] == "unavailable"


def test_headless_fallback_never_reaches_openrouter(repo, write_config, monkeypatch):
    write_config(openrouter_row(monkeypatch, ["gpt-6.1-terra", "or-model"]))
    monkeypatch.setenv("FAKE_CODEX", "limit")
    assert step(repo, "--no-tests")["status"] == "ask"
    assert step(repo, "--no-tests", "--headless", task_id="t2")["status"] == "blocked"


def test_openrouter_pause_is_returned_not_retried(repo, write_config, monkeypatch, tmp_path):
    write_config(openrouter_row(monkeypatch, ["or-model"]))
    state_file = repo / ".claude" / "engine-state.json"
    state_file.write_text(json.dumps({"openrouter_approvals": {"t1": now_iso()}}))
    fake = tmp_path / "paused.sh"
    run = repo / ".claude" / "orchestrator" / "openrouter-runs" / "20261129T100000-abcdef"
    fake.write_text(f"#!/bin/sh\nmkdir -p '{run}'\necho '{{\"window\": \"daily\"}}' > '{run}/paused.json'\n"
                    "echo 'OPENROUTER_PAUSED 20261129T100000-abcdef'\nexit 43\n")
    fake.chmod(0o755)
    monkeypatch.setitem(orchestrate.WRAPPERS, "openrouter", [str(fake)])
    out = step(repo, "--no-tests")
    assert (out["status"], out["run_id"], out["window"]) == ("paused", "20261129T100000-abcdef", "daily")
    assert "--resume 20261129T100000-abcdef" in out["resume"] and "--stop" in out["stop"]
    assert out["fallback_events"] == [] and load_state()["openrouter"]["status"] != "limited"


def test_marker_text_in_answer_does_not_change_status(repo, write_config, monkeypatch):
    write_config(CODEX_ROW)
    monkeypatch.setenv("FAKE_CODEX", "say")
    monkeypatch.setenv("FAKE_CODEX_OUT", "OPENROUTER_PAUSED x\nCODEX_UNAVAILABLE logged_out")
    assert step(repo, "--no-tests")["status"] == "done"


def test_limited_claude_is_marked_and_rerouted(repo, write_config):
    (repo / "c.txt").write_text("parser skeleton")
    (repo / "r.txt").write_text("finish the parser")
    out = step(repo, "--no-tests", "--limited-engine", "claude", "--completed", f"@{repo / 'c.txt'}",
               "--remaining", f"@{repo / 'r.txt'}")
    assert (out["status"], out["engine"]) == ("done", "codex")
    assert out["fallback_events"][0]["from"] == "claude" and load_state()["claude"]["status"] == "limited"
    assert "finish the parser" in Path(out["log_dir"], "handoff-claude.md").read_text()
    assert out["handoff"] == str(Path(out["log_dir"], "handoff-claude.md"))


def test_limited_engine_needs_work_notes(repo):
    code, _ = call("step", "--role", "implementation", "--task-route", "standard", "--task-id", "t1",
                   "--brief", "x", "--limited-engine", "claude")
    assert code == 2


def test_success_records_result(repo, write_config):
    write_config(CODEX_ROW)
    step(repo, "--no-tests")
    assert load_state()["codex"]["last_result"]["status"] == "success"


def test_ordinary_error_is_failed_without_fallback(repo, write_config, monkeypatch, tmp_path):
    write_config(CODEX_THEN_CLAUDE)
    fake = tmp_path / "broken.sh"
    fake.write_text("#!/bin/sh\necho 'boom' >&2\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setitem(orchestrate.WRAPPERS, "codex", [str(fake)])
    out = step(repo, "--no-tests")
    assert (out["status"], out["fallback_events"]) == ("failed", []) and "boom" in out["error"]
    assert load_state()["codex"]["last_result"]["status"] == "failed"


def with_test_command(command):
    return dict(CODEX_ROW, commands={"test": command})


def test_no_test_command_reports_skipped(repo, write_config):
    write_config(CODEX_ROW)
    assert step(repo)["tests"] == {"skipped": True}


def test_failing_tests_get_one_fix_pass_then_flag_human(repo, write_config):
    write_config(with_test_command("test -f fixed"))
    out = step(repo)
    assert out["status"] == "done" and out["tests"]["passed"] is False and out["requires_human_review"] is True
    assert Path(out["log_dir"], "fix", "out").exists()
    assert sum(1 for _ in Path(out["log_dir"]).parent.iterdir()) == 1  # the fix pass logs inside the same step dir


def test_fix_pass_that_passes(repo, write_config, monkeypatch, tmp_path):
    write_config(with_test_command("test -f fixed"))
    fake = tmp_path / "codex.sh"
    fake.write_text("#!/bin/sh\nif [ -f first ]; then touch fixed; else touch first; fi\n")
    fake.chmod(0o755)
    monkeypatch.setitem(orchestrate.WRAPPERS, "codex", [str(fake)])
    out = step(repo)
    assert out["tests"]["passed"] is True and out["requires_human_review"] is False
    assert out["files_changed"] == ["first", "fixed"]


def test_tests_subcommand(repo, write_config):
    write_config(with_test_command("echo ok-run"))
    code, raw = call("tests", "--task-id", "t1")
    out = json.loads(raw)
    assert code == 0 and out["status"] == "done" and out["tests"]["passed"] is True and "ok-run" in out["tests"]["tail"]


FINDINGS = '{"findings": [{"severity": "low", "category": "efficiency", "title": "loop"}, ' \
           '{"severity": "high", "category": "correctness", "title": "off by one"}]}'


def review_row(row, role="review", **extra):
    return dict({"balance": {"mode": "off"}, "routing": {role: {"standard": {"models": row, "effort": "medium"}}}}, **extra)


def review(repo, *argv, role="review", task_id="t1"):
    return step(repo, "--implementation-model", "haiku", *argv, role=role, task_id=task_id)


def test_codex_review_returns_findings(repo, write_config, monkeypatch):
    write_config(review_row(["gpt-6.1-terra"]))
    monkeypatch.setenv("FAKE_REVIEW_OUT", f"thinking...\n{FINDINGS}")
    out = review(repo)
    assert (out["status"], out["engine"]) == ("done", "codex")
    assert [f["severity"] for f in out["findings"]] == ["high", "low"]


def test_openrouter_review_is_one_call(repo, write_config, monkeypatch, fake_openrouter):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config(review_row(["or-model"], engines={"openrouter": True},
                            models={"or-model": {"score": 99, "engines": {"openrouter": "vendor/model"}}}))
    (repo / ".claude" / "engine-state.json").write_text(json.dumps({"openrouter_approvals": {"t1:review": now_iso()}}))
    fake_openrouter.chat_body = fake_openrouter.answer(FINDINGS)
    (repo / "app.py").write_text("x = 1\n")
    out = review(repo)
    assert (out["status"], out["engine"], len(out["findings"])) == ("done", "openrouter", 2)
    assert len(fake_openrouter.chat_requests) == 1 and "app.py" in fake_openrouter.chat_requests[0]["body"]


def test_review_never_uses_task_yes_for_openrouter(repo, write_config, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config(review_row(["or-model"], engines={"openrouter": True},
                            models={"or-model": {"score": 99, "engines": {"openrouter": "vendor/model"}}}))
    (repo / ".claude" / "engine-state.json").write_text(json.dumps({"openrouter_approvals": {"t1": now_iso()}}))
    assert review(repo)["status"] == "ask"


def test_malformed_review_is_failed_and_needs_human(repo, write_config, monkeypatch):
    write_config(review_row(["gpt-6.1-terra"]))
    monkeypatch.setenv("FAKE_REVIEW_OUT", "looks fine to me")
    out = review(repo)
    assert out["status"] == "failed" and out["requires_human_review"] is True
    assert Path(out["log_dir"], "out").read_text().strip() == "looks fine to me"


def test_review_request_excludes_paths_and_includes_untracked(repo, write_config):
    import engine_state
    write_config({"paths": {"exclude": ["vendor"]}})
    (repo / "vendor").mkdir()
    (repo / "vendor" / "lib.py").write_text("SECRET_VENDOR = 1\n")
    (repo / "new.py").write_text("NEW_FILE = 1\n")
    text = orchestrate.review_request("add x", "review", ["new.py"], "1 passed", False, engine_state.load_config(), repo)
    assert "NEW_FILE = 1" in text and "SECRET_VENDOR" not in text
    assert "correctness" in text and "standards" not in text and '{"findings"' in text



def test_review_request_inlines_only_reported_untracked_files(repo, write_config):
    import engine_state
    (repo / "a_scratch.py").write_text("SCRATCH_CONTENT = 1\n")
    (repo / "z_new.py").write_text("NEW_CONTENT = 1\n")
    text = orchestrate.review_request("add x", "review", ["./z_new.py"], "", False, engine_state.load_config(), repo)
    assert "NEW_CONTENT" in text and "SCRATCH_CONTENT" not in text
    assert 'Untracked files not shown (not reported changed, or over the size budget): "a_scratch.py"' in text
    assert text.index("a_scratch.py") > text.index("</diff>")
    alone = orchestrate.review_request("style", "style_review", [], "", False, engine_state.load_config(), repo)
    assert "<diff>\n(no changes)\n</diff>" in alone and "NEW_CONTENT" not in alone


def test_review_request_lists_reported_untracked_files_over_the_budget(repo, write_config, monkeypatch):
    import engine_state
    monkeypatch.setattr(orchestrate, "UNTRACKED_BUDGET", 20)
    (repo / "a.py").write_text("A_CONTENT = 1\n")
    (repo / "b.py").write_text("B_CONTENT = 1\n")
    text = orchestrate.review_request("add x", "review", ["a.py", "b.py"], "", False, engine_state.load_config(), repo)
    assert "A_CONTENT" in text and "B_CONTENT" not in text  # git lists names sorted; a.py spends the budget
    assert text.index('"b.py"') > text.index("</diff>")


def test_review_request_matches_absolute_reported_paths_in_subdirectories(repo, write_config):
    import engine_state
    (repo / "sub").mkdir()
    (repo / "sub" / "n.py").write_text("SUB_CONTENT = 1\n")
    text = orchestrate.review_request("add x", "review", [str(repo / "sub" / "n.py")], "", False,
                                      engine_state.load_config(), repo)
    assert "SUB_CONTENT" in text


def test_review_request_caps_the_list_of_unshown_files(repo, write_config, monkeypatch):
    import engine_state
    monkeypatch.setattr(orchestrate, "UNTRACKED_BUDGET", 0)
    for i in range(55):
        (repo / f"cache{i:02}.txt").write_text("x\n")
    text = orchestrate.review_request("add x", "review", [], "", False, engine_state.load_config(), repo)
    assert '"cache49.txt"' in text and "cache50" not in text and "and 5 more" in text


def test_codex_launch_failure_cause_is_kept(repo, write_config, monkeypatch, tmp_path):
    write_config(CODEX_THEN_CLAUDE)
    fake = tmp_path / "codex44.sh"
    fake.write_text("#!/bin/sh\necho 'CODEX_UNAVAILABLE launch_failed'\nexit 44\n")
    fake.chmod(0o755)
    monkeypatch.setitem(orchestrate.WRAPPERS, "codex", [str(fake)])
    out = step(repo, "--no-tests")
    assert out["fallback_events"][0]["reason"] == "codex unavailable (launch_failed)"

def test_style_review_asks_only_style_categories(repo, write_config):
    import engine_state
    text = orchestrate.review_request("add x", "style_review", [], "", False, engine_state.load_config(), repo)
    assert "standards" in text and "correctness" not in text
    skipped = orchestrate.review_request("add x", "review", [], "", True, engine_state.load_config(), repo)
    assert "correctness" in skipped and "standards" in skipped


def test_parse_findings_flags_truncation():
    found = orchestrate.parse_findings('{"findings": []}\n- high review_run: TRUNCATED at max_tokens; later findings are missing.')
    assert found == [{"severity": "high", "category": "correctness", "title": "review truncated",
                      "detail": "The reviewer hit its output limit; later findings are missing."}]
    assert orchestrate.parse_findings("no json") is None


def test_research_on_openrouter_sends_only_the_query(repo, write_config, monkeypatch, fake_openrouter):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config(review_row(["sonar"], role="research", engines={"openrouter": True}))
    (repo / ".claude" / "engine-state.json").write_text(json.dumps({"openrouter_approvals": {"t1": now_iso()}}))
    fake_openrouter.chat_body = fake_openrouter.answer("Use v2 of the API. [1]")
    (repo / "q.txt").write_text("what changed in the v2 API")
    out = step(repo, "--query", f"@{repo / 'q.txt'}", role="research")
    assert (out["status"], out["engine"]) == ("done", "openrouter") and "Use v2" in out["answer"]
    body = fake_openrouter.chat_requests[0]["body"]
    assert "what changed in the v2 API" in body and "add a parser" not in body


def test_research_without_query_never_goes_to_openrouter(repo, write_config, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config(review_row(["sonar"], role="research", engines={"openrouter": True}))
    (repo / ".claude" / "engine-state.json").write_text(json.dumps({"openrouter_approvals": {"t1": now_iso()}}))
    assert step(repo, role="research")["status"] == "blocked"
    assert step(repo, "--query", " \n", role="research")["status"] == "blocked"


def test_research_on_codex_sets_search(repo, write_config, monkeypatch, tmp_path):
    write_config(review_row(["gpt-6.1-terra"], role="research"))
    fake = tmp_path / "codex.sh"
    fake.write_text('#!/bin/sh\necho "search=$CODEX_SEARCH sandbox=$CODEX_SANDBOX"\n')
    fake.chmod(0o755)
    monkeypatch.setitem(orchestrate.WRAPPERS, "codex", [str(fake)])
    assert "search=1 sandbox=read-only" in step(repo, role="research")["answer"]


def research(*argv):
    return call("step", "--role", "research", "--task-route", "standard", "--task-id", "t1", *argv)


def test_claude_research_brief_holds_the_query(repo, write_config):
    code, raw = research("--query", "what changed in v2")
    out = json.loads(raw)
    assert (code, out["status"], out["engine"]) == (0, "agent", "claude")
    assert Path(out["log_dir"], "brief.md").read_text() == "Research question: what changed in v2\n"
    out = step(repo, "--query", "what changed in v2", role="research")
    assert Path(out["log_dir"], "brief.md").read_text() == "add a parser\nResearch question: what changed in v2\n"


def test_research_without_brief_or_query_exits_2(repo, write_config):
    assert research()[0] == 2
    assert research("--query", "  \n ", "--brief", " ")[0] == 2


def test_research_handoff_needs_no_brief_or_query(repo, write_config):
    (repo / "handoff.md").write_text("notes")
    code, raw = research("--handoff", str(repo / "handoff.md"))
    assert code == 0 and json.loads(raw)["status"] == "agent"
    code, raw = research("--limited-engine", "codex", "--completed", "read the docs", "--remaining", "check v2")
    assert code == 0 and json.loads(raw)["status"] == "agent"


def handoff_research(repo, write_config, monkeypatch, models):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config(review_row(models, role="research", engines={"openrouter": True}))
    (repo / ".claude" / "engine-state.json").write_text(json.dumps({"openrouter_approvals": {"t1": now_iso()}}))
    (repo / "handoff.md").write_text("HANDOFF-NOTES")
    (repo / "r.txt").write_text("REMAINING-WORK")


def fake_search_codex(monkeypatch, tmp_path):
    fake = tmp_path / "codex.sh"
    fake.write_text('#!/bin/sh\necho "search=$CODEX_SEARCH"\n')
    fake.chmod(0o755)
    monkeypatch.setitem(orchestrate.WRAPPERS, "codex", [str(fake)])


def limited(repo, engine, *argv):
    code, raw = research("--limited-engine", engine, "--completed", "read docs", "--remaining", f"@{repo / 'r.txt'}", *argv)
    assert code == 0, raw
    return json.loads(raw)


def test_claude_research_takeover_is_pointed_at_the_query(repo, write_config, monkeypatch):
    handoff_research(repo, write_config, monkeypatch, ["sonnet"])
    out = limited(repo, "codex", "--query", "what changed in v2")
    query_file = Path(out["log_dir"], "query.txt")
    assert out["engine"] == "claude" and str(query_file) in out["prompt"] and out["handoff"] in out["prompt"]
    assert query_file.read_text() == "what changed in v2"
    assert "REMAINING-WORK" in Path(out["handoff"]).read_text()


def test_codex_research_handoff_keeps_search_and_query(repo, write_config, monkeypatch, tmp_path):
    handoff_research(repo, write_config, monkeypatch, ["gpt-6.1-terra"])
    fake_search_codex(monkeypatch, tmp_path)
    code, raw = research("--handoff", "handoff.md", "--query", "what changed in v2")
    out = json.loads(raw)
    assert code == 0 and "search=1" in out["answer"]
    prompt = Path(out["log_dir"], "prompt.md").read_text()
    assert "HANDOFF-NOTES" in prompt and "what changed in v2" in prompt
    assert (repo / "handoff.md").read_text() == "HANDOFF-NOTES"


def test_codex_research_takeover_gets_query_and_remaining_work(repo, write_config, monkeypatch, tmp_path):
    handoff_research(repo, write_config, monkeypatch, ["gpt-6.1-terra"])
    fake_search_codex(monkeypatch, tmp_path)
    out = limited(repo, "claude", "--query", "what changed in v2")
    assert out["engine"] == "codex" and "search=1" in out["answer"]
    prompt = Path(out["log_dir"], "prompt.md").read_text()
    assert "REMAINING-WORK" in prompt and "what changed in v2" in prompt


def test_openrouter_research_handoff_sends_only_the_query(repo, write_config, monkeypatch, fake_openrouter):
    handoff_research(repo, write_config, monkeypatch, ["sonar"])
    fake_openrouter.chat_body = fake_openrouter.answer("ok")
    code, raw = research("--handoff", str(repo / "handoff.md"), "--query", "what changed in v2")
    assert code == 0 and json.loads(raw)["status"] == "done", raw
    body = fake_openrouter.chat_requests[0]["body"]
    assert "what changed in v2" in body and "HANDOFF-NOTES" not in body


def test_research_handoff_falling_back_to_openrouter_sends_only_the_query(repo, write_config, monkeypatch,
                                                                          fake_openrouter):
    handoff_research(repo, write_config, monkeypatch, ["gpt-6.1-terra", "sonar"])
    monkeypatch.setenv("FAKE_CODEX", "limit")
    fake_openrouter.chat_body = fake_openrouter.answer("ok")
    code, raw = research("--handoff", "handoff.md", "--query", "what changed in v2")
    out = json.loads(raw)
    assert code == 0 and (out["status"], out["engine"]) == ("done", "openrouter"), raw
    body = fake_openrouter.chat_requests[0]["body"]
    assert "what changed in v2" in body and "HANDOFF-NOTES" not in body


def test_codex_answer_without_last_message_keeps_the_end(repo, write_config, monkeypatch):
    write_config(CODEX_ROW)
    monkeypatch.setenv("FAKE_CODEX", "say")
    monkeypatch.setenv("FAKE_CODEX_OUT", "START-OF-STDOUT " + "x" * 5000 + " FINAL-ANSWER")
    answer = step(repo, "--no-tests")["answer"]
    assert "START-OF-STDOUT" not in answer and "FINAL-ANSWER" in answer


def test_single_call_research_keeps_the_start(repo, write_config, monkeypatch, fake_openrouter):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    write_config(review_row(["sonar"], role="research", engines={"openrouter": True}))
    (repo / ".claude" / "engine-state.json").write_text(json.dumps({"openrouter_approvals": {"t1": now_iso()}}))
    fake_openrouter.chat_body = fake_openrouter.answer("FINDINGS-FIRST " + "x" * 4000 + " LAST-WORDS")
    (repo / "q.txt").write_text("what changed in the v2 API")
    answer = step(repo, "--query", f"@{repo / 'q.txt'}", role="research")["answer"]
    assert answer.startswith("FINDINGS-FIRST") and "LAST-WORDS" not in answer


def test_limited_claude_handoff_names_the_engine_that_takes_over(repo, write_config, monkeypatch):
    write_config(openrouter_row(monkeypatch, ["sonnet", "or-model"]))
    (repo / ".claude" / "engine-state.json").write_text(json.dumps({"openrouter_approvals": {"t1": now_iso()},
                                                                    "codex": {"status": "limited"}}))
    monkeypatch.setitem(orchestrate.WRAPPERS, "openrouter", ["true"])
    (repo / "c.txt").write_text("half")
    out = step(repo, "--no-tests", "--limited-engine", "claude", "--completed", f"@{repo / 'c.txt'}",
               "--remaining", f"@{repo / 'c.txt'}")
    assert out["engine"] == "openrouter" and "## Replacement engine\nopenrouter" in Path(out["handoff"]).read_text()


def test_compact_terminates_with_many_findings():
    findings = [{"severity": "low", "title": f"t{i}", "detail": "d" * 100, "suggestion": "s" * 100} for i in range(30)]
    box = []
    worker = threading.Thread(target=lambda: box.append(orchestrate.compact({"status": "done", "findings": findings})), daemon=True)
    worker.start()
    worker.join(5)
    assert box, "compact never returned"
    assert len(box[0]) <= 2000 and json.loads(box[0])["status"] == "done"


def test_compact_last_resort_stays_valid_json():
    text = orchestrate.compact({"status": "failed", "role": "review", "log_dir": "/x" * 1500, "model": "m" * 600})
    assert len(text) <= 2000 and json.loads(text)["status"] == "failed"


def test_unavailable_cause_outside_the_wrapper_contract_is_not_stored(repo, write_config, monkeypatch, tmp_path):
    write_config(CODEX_THEN_CLAUDE)
    fake = tmp_path / "codex44.sh"
    fake.write_text("#!/bin/sh\necho 'CODEX_UNAVAILABLE sk-or-v1-forgedsecret'\nexit 44\n")
    fake.chmod(0o755)
    monkeypatch.setitem(orchestrate.WRAPPERS, "codex", [str(fake)])
    out = step(repo, "--no-tests")
    assert out["fallback_events"][0]["reason"] == "codex unavailable (unavailable)"
    assert "forged" not in json.dumps(load_state())


def doc_updater_rules():
    return (ROOT / "agents" / "doc-updater.md").read_text().split("---\n", 2)[2].split("\n## Reporting")[0].strip()


def test_external_docs_step_gets_the_doc_updater_rules(repo, write_config):
    write_config({"routing": {"docs": {"standard": {"models": ["gpt-6.1-terra"], "effort": "low"}}}})
    out = step(repo, role="docs")
    prompt = Path(out["log_dir"], "prompt.md").read_text()
    assert out["engine"] == "codex" and doc_updater_rules() in prompt and "add a parser" in prompt
    assert prompt.count("Check whether the finished task changed behavior") == 1


def test_docs_rules_are_not_added_twice(repo, write_config):
    write_config({"routing": {"docs": {"standard": {"models": ["gpt-6.1-terra"], "effort": "low"}}}})
    (repo / "brief.txt").write_text(doc_updater_rules() + "\n\nadd a parser")
    out = step(repo, role="docs")
    assert Path(out["log_dir"], "prompt.md").read_text().count("Check whether the finished task changed behavior") == 1


def _py_rule(repo):
    rules = repo / "docs" / "agents" / "rules"
    rules.mkdir(parents=True)
    (rules / "py.md").write_text('---\npaths:\n  - "**/*.py"\n---\nPY RULE\n')


def test_codex_review_request_carries_rules(repo, write_config):
    _py_rule(repo)
    write_config(review_row(["gpt-6.1-terra"]))
    out = review(repo, "--relevant-file", "app.py")
    assert "### docs/agents/rules/py.md\nPY RULE" in Path(out["log_dir"], "request.md").read_text()


def test_codex_architect_prompt_carries_rules(repo, write_config):
    _py_rule(repo)
    write_config({"routing": {"architecture": {"standard": {"models": ["gpt-6.1-terra"], "effort": "high"}}}})
    out = step(repo, "--relevant-file", "app.py", role="architecture")
    assert "### docs/agents/rules/py.md\nPY RULE" in Path(out["log_dir"], "prompt.md").read_text()


def test_docs_prompt_has_no_rules(repo, write_config):
    _py_rule(repo)
    write_config({"routing": {"docs": {"standard": {"models": ["gpt-6.1-terra"], "effort": "low"}}}})
    out = step(repo, "--relevant-file", "app.py", role="docs")
    assert "## Project rules" not in Path(out["log_dir"], "prompt.md").read_text()


def test_plain_prompt_rules_follow_the_diff(repo, write_config):
    _py_rule(repo)
    (repo / "app.py").write_text("x = 1\n")
    write_config({"routing": {"architecture": {"standard": {"models": ["gpt-6.1-terra"], "effort": "high"}}}})
    out = step(repo, role="architecture")
    assert "### docs/agents/rules/py.md\nPY RULE" in Path(out["log_dir"], "prompt.md").read_text()
