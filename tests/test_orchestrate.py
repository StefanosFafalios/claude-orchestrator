"""orchestrate.py: one call per routed step, compact JSON back (fake Codex, fake OpenRouter)."""

import contextlib
import io
import json
import threading
from pathlib import Path

import orchestrate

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
