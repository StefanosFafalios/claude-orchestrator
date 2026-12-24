"""orchestrate.py plan: an architect task list becomes a stored plan with one brief per task."""

import contextlib
import io
import json
from pathlib import Path

import orchestrate
import pytest
from classify_task import classify

TWO = {"tasks": [
    {"id": "t1", "goal": "rename the helper", "tier": "standard", "files": ["a.py"], "depends_on": [], "acceptance": "tests pass"},
    {"id": "t2", "goal": "rework the scheduler", "tier": "complex", "files": ["b.py"], "depends_on": ["t1"], "acceptance": "tests pass"}]}


def call(*argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = orchestrate.main(list(argv))
    return code, buf.getvalue()


def plan(repo, body, *extra, route="complex", task_id="P1"):
    f = repo / "arch.md"
    f.write_text(body if isinstance(body, str) else json.dumps(body))
    code, raw = call("plan", "--task-id", task_id, "--task-route", route, "--plan", f"@{f}", *extra)
    assert code == 0, raw
    return json.loads(raw)


def test_split_writes_plan_and_briefs(repo):
    obj = repo / "obj.md"
    obj.write_text("build the scheduler")
    out = plan(repo, TWO, "--objective", f"@{obj}")
    assert out["status"] == "split" and [t["id"] for t in out["tasks"]] == ["t1", "t2"]
    assert out["next"]["sub_task_id"] == "P1.t1" and out["next"]["tier"] == "standard"
    brief = Path(out["next"]["brief"]).read_text()
    assert "build the scheduler" in brief and "rename the helper" in brief and "rework the scheduler" in brief
    saved = json.loads(Path(out["plan"]).read_text())
    assert [t["status"] for t in saved["tasks"]] == ["pending", "pending"]


def test_tasks_json_inside_prose_last_one_wins(repo):
    text = 'Example: {"tasks": [{"id": "t9", "goal": "x", "tier": "standard"}]}\nReal:\n```json\n' + json.dumps(TWO) + "\n```"
    assert [t["id"] for t in plan(repo, text)["tasks"]] == ["t1", "t2"]


@pytest.mark.parametrize("body, reason", [
    ("plain text plan", "no task list"),
    ({"tasks": [TWO["tasks"][0]]}, "one task"),
    ({"tasks": [dict(TWO["tasks"][0], depends_on=["t1"]), TWO["tasks"][1]]}, "depends_on"),
    ({"tasks": [TWO["tasks"][0], dict(TWO["tasks"][1], depends_on=["t3"])]}, "depends_on"),
    ({"tasks": [dict(TWO["tasks"][0], files=["../x.py"]), TWO["tasks"][1]]}, "file"),
    ({"tasks": [dict(TWO["tasks"][0], files=["/etc/passwd"]), TWO["tasks"][1]]}, "file"),
    ({"tasks": [dict(TWO["tasks"][0], files=["..\\x.py"]), TWO["tasks"][1]]}, "file"),
    ({"tasks": [dict(TWO["tasks"][0], files=["~/x.py"]), TWO["tasks"][1]]}, "file"),
    ({"tasks": [TWO["tasks"][0], dict(TWO["tasks"][1], id="t1")]}, "id"),
    ({"tasks": [dict(TWO["tasks"][0], tier="trivial"), TWO["tasks"][1]]}, "tier"),
    ({"tasks": [dict(TWO["tasks"][0], id=f"t{i}") for i in range(9)]}, "at most 8"),
])
def test_invalid_lists_do_not_split(repo, body, reason):
    out = plan(repo, body)
    assert out["status"] == "no_split" and reason in out["reason"]


def test_standard_route_never_splits(repo):
    assert plan(repo, TWO, route="standard")["status"] == "no_split"


def test_tier_above_overall_is_capped(repo):
    body = {"tasks": [TWO["tasks"][0], dict(TWO["tasks"][1], tier="critical")]}
    out = plan(repo, body)
    assert out["tasks"][1]["tier"] == "complex" and "t2: critical capped at complex" in out["notes"]


def test_supercritical_caps_at_critical(repo):
    body = {"tasks": [TWO["tasks"][0], dict(TWO["tasks"][1], tier="supercritical")]}
    assert plan(repo, body, route="supercritical")["status"] == "no_split"  # not an allowed task tier
    body = {"tasks": [TWO["tasks"][0], dict(TWO["tasks"][1], tier="critical")]}
    assert plan(repo, body, route="supercritical")["tasks"][1]["tier"] == "critical"


def test_keyword_floor_raises_a_task(repo):
    goal = "store the password hash"
    assert classify(goal)["route"] == "critical"  # precondition: a goal the classifier floors
    out = plan(repo, {"tasks": [dict(TWO["tasks"][0], goal=goal), TWO["tasks"][1]]})
    assert out["tasks"][0]["tier"] == "critical" and "raised to critical" in out["notes"][0]


def test_long_parent_id_does_not_split(repo):
    assert plan(repo, TWO, task_id="p" * 62)["status"] == "no_split"


def test_unfinished_plan_is_not_replaced(repo):
    plan(repo, TWO)
    out = plan(repo, TWO)
    assert out["status"] == "failed" and "unfinished plan" in out["reason"]


def test_unreadable_plan_file_does_not_split(repo):
    code, raw = call("plan", "--task-id", "P1", "--task-route", "complex", "--plan", f"@{repo / 'missing.md'}")
    assert code == 0 and json.loads(raw)["status"] == "no_split"


def nxt(*extra, task_id="P1"):
    code, raw = call("plan", "--task-id", task_id, "--next", *extra)
    assert code == 0, raw
    return json.loads(raw)


def test_next_walks_in_order_and_completes(repo):
    plan(repo, TWO)
    assert nxt()["task"]["id"] == "t1"
    out = nxt("--done", "t1", "--model", "sonnet")
    assert out["task"]["id"] == "t2" and out["implementation_models"] == ["sonnet"]  # a later run needs them
    out = nxt("--done", "t2", "--model", "gpt-6.1-terra", "--model", "sonnet")
    assert out["status"] == "complete" and sorted(out["implementation_models"]) == ["gpt-6.1-terra", "sonnet"]


def test_next_is_idempotent(repo):
    plan(repo, TWO)
    assert nxt()["task"]["id"] == nxt()["task"]["id"] == "t1"
    nxt("--done", "t1", "--model", "sonnet")
    assert nxt("--done", "t1", "--model", "opus")["task"]["id"] == "t2"
    saved = json.loads((repo / ".claude/orchestrator/runs/P1/plan.json").read_text())
    assert saved["tasks"][0]["models"] == ["sonnet", "opus"] and saved["tasks"][1]["status"] == "pending"


def test_finished_plan_can_be_replaced(repo):
    plan(repo, TWO)
    nxt("--done", "t1")
    nxt("--done", "t2")
    assert plan(repo, TWO)["status"] == "split"


def test_next_without_plan_or_with_unknown_task_fails(repo):
    assert nxt()["status"] == "failed"
    plan(repo, TWO)
    assert nxt("--done", "t7")["status"] == "failed"


def test_done_without_next_is_a_usage_error(repo):
    assert call("plan", "--task-id", "P1", "--done", "t1")[0] == 2


def test_largest_valid_plan_keeps_tasks_and_a_whole_brief_path(repo, monkeypatch):
    monkeypatch.setattr(orchestrate, "MAX_STDOUT", 1500)  # stands in for a deeper project path
    tasks = [{"id": f"t{i}", "goal": "store the password hash in the session module", "tier": "critical", "type": "refactor",
              "files": ["a.py"], "depends_on": [f"t{j}" for j in range(1, i)], "acceptance": "tests pass"} for i in range(1, 9)]
    out = plan(repo, {"tasks": tasks}, task_id="a-long-parent-task-id-for-the-scheduler-0123456789")
    assert out["status"] == "split" and len(out["tasks"]) == 8
    assert Path(out["next"]["brief"]).exists()


def test_done_before_its_dependencies_fails(repo):
    plan(repo, TWO)
    assert nxt("--done", "t2")["status"] == "failed"
    assert nxt()["task"]["id"] == "t1"


def test_files_and_models_are_redacted(repo):
    secret = "sk-or-v1-" + "a" * 40
    plan(repo, {"tasks": [dict(TWO["tasks"][0], files=[f"keys/{secret}.py"]), TWO["tasks"][1]]})
    nxt("--done", "t1", "--model", secret)
    root = repo / ".claude/orchestrator/runs/P1"
    assert secret not in (root / "plan.json").read_text() and secret not in (root / "tasks/t1.md").read_text()


def test_complete_names_the_highest_task_tier(repo):
    plan(repo, {"tasks": [dict(TWO["tasks"][0], goal="store the password hash"), TWO["tasks"][1]]})
    nxt("--done", "t1")
    assert nxt("--done", "t2")["top_tier"] == "critical"


def test_models_without_done_go_to_the_pending_task(repo):
    plan(repo, TWO)
    assert nxt("--model", "sonnet")["task"]["id"] == "t1"  # a stopped task's writer, still pending
    nxt("--done", "t1", "--model", "opus")
    saved = json.loads((repo / ".claude/orchestrator/runs/P1/plan.json").read_text())
    assert saved["tasks"][0]["models"] == ["sonnet", "opus"]


def test_reviewed_marks_only_a_complete_plan(repo):
    plan(repo, TWO)
    assert nxt("--reviewed")["status"] == "failed"  # t1 and t2 still pending
    nxt("--done", "t1")
    out = nxt("--done", "t2")
    assert out["status"] == "complete" and out["reviewed"] is False and out["route"] == "complex"
    assert nxt("--reviewed")["reviewed"] is True and nxt()["reviewed"] is True


def test_reviewed_without_next_is_a_usage_error(repo):
    assert call("plan", "--task-id", "P1", "--reviewed")[0] == 2


def test_task_id_with_a_trailing_newline_is_rejected(repo):
    assert call("plan", "--task-id", "P1\n", "--next")[0] == 2


def test_a_plan_finished_before_the_reviewed_mark_counts_as_reviewed(repo):
    plan(repo, TWO)
    nxt("--done", "t1")
    nxt("--done", "t2")
    path = repo / ".claude/orchestrator/runs/P1/plan.json"
    saved = json.loads(path.read_text())
    assert saved["reviewed"] is False  # set when the last task is done
    del saved["reviewed"]  # a plan written before the mark existed
    path.write_text(json.dumps(saved))
    assert nxt()["reviewed"] is True
