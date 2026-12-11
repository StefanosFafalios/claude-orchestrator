"""The docs sync Stop hook: what blocks, how often, and when it stays silent."""

import json
import os
import subprocess
import sys
import time

import docs_sync_stop
from conftest import ROOT
from test_docs_check import commit, git_repo, write  # noqa: F401 - git_repo is a fixture
from test_hooks import FORWARDED

FRESH = {"seen_docs": [], "dead": {}, "dead_noticed": False}


def result(dead=(), docs=()):
    return {"dead_paths": [{"doc": d, "path": p, "related": r} for d, p, r in dead],
            "docs_to_review": [{"doc": d, "path": p, "why": "names"} for d, p in docs]}


def test_related_dead_path_blocks_three_times_then_stays_silent():
    r, state, outs = result(dead=[("AGENTS.md", "a/b.py", True)]), FRESH, []
    for _ in range(4):
        out, state = docs_sync_stop.decide(r, state, "block")
        outs.append(out)
    assert [o and o.get("decision") for o in outs] == ["block", "block", "block", None]
    assert "stop blocking" in outs[2]["reason"] and "stop blocking" not in outs[1]["reason"]
    assert "  AGENTS.md  <-  dead path a/b.py" in outs[0]["reason"]


def test_fixed_dead_path_is_dropped_from_state():
    _, state = docs_sync_stop.decide(result(dead=[("AGENTS.md", "a/b.py", True)]), FRESH, "block")
    _, state = docs_sync_stop.decide(result(), state, "block")
    assert state["dead"] == {}


def test_unrelated_dead_paths_notice_once():
    r = result(dead=[("AGENTS.md", "a/b.py", False), ("AGENTS.md", "c/d.py", False)])
    out, state = docs_sync_stop.decide(r, FRESH, "block")
    assert set(out) == {"systemMessage"} and "2" in out["systemMessage"]
    assert docs_sync_stop.decide(r, state, "block")[0] is None


def test_docs_to_review_block_once_per_doc():
    r = result(docs=[("docs/AI_CONTEXT.md", "scripts/a.py")])
    out, state = docs_sync_stop.decide(r, FRESH, "block")
    assert out["decision"] == "block" and out["reason"].startswith("Docs sync required:")
    assert "  docs/AI_CONTEXT.md  <-  names scripts/a.py" in out["reason"]
    assert docs_sync_stop.decide(r, state, "block")[0] is None
    r2 = result(docs=[("docs/AI_CONTEXT.md", "scripts/a.py"), ("AGENTS.md", "scripts/a.py")])
    out, _ = docs_sync_stop.decide(r2, state, "block")
    assert out["decision"] == "block" and "AGENTS.md" in out["reason"] and "AI_CONTEXT" not in out["reason"]


def test_dead_paths_take_priority():
    r = result(dead=[("AGENTS.md", "a/b.py", True)], docs=[("README.md", "x.py")])
    out, state = docs_sync_stop.decide(r, FRESH, "block")
    assert "dead path" in out["reason"] and "README.md" not in out["reason"] and state["seen_docs"] == []


def test_long_lists_are_capped():
    out, _ = docs_sync_stop.decide(result(docs=[(f"d{i}.md", "x.py") for i in range(25)]), FRESH, "block")
    lines = [line for line in out["reason"].splitlines() if line.startswith("  ")]
    assert len(lines) == 21 and lines[-1] == "  (+5 more)"


def test_report_mode_never_blocks():
    out, _ = docs_sync_stop.decide(result(dead=[("A.md", "a/b.py", True)], docs=[("B.md", "x.py")]), FRESH, "report")
    assert set(out) == {"systemMessage"}


def hook(project, payload, path="/usr/bin:/bin"):
    env = {"CLAUDE_PROJECT_DIR": str(project), "PATH": path, **{k: os.environ[k] for k in FORWARDED if k in os.environ}}
    out = subprocess.run([sys.executable, str(ROOT / "hooks" / "scripts" / "docs_sync_stop.py")], input=json.dumps(payload),
                         capture_output=True, text=True, check=True, timeout=10, env=env)
    return json.loads(out.stdout) if out.stdout.strip() else None


def stale(project):
    commit(project, {"scripts/a.py": "x = 1\n", "AGENTS.md": "See `scripts/a.py`.\n"})
    write(project, {"scripts/a.py": "x = 2\n"})


def test_hook_blocks_in_a_project(git_repo):  # noqa: F811
    stale(git_repo)
    out = hook(git_repo, {"session_id": "s1"})
    assert out["decision"] == "block" and "AGENTS.md" in out["reason"]
    assert (git_repo / ".claude/orchestrator/docs-sync/s1.json").is_file()
    assert hook(git_repo, {"session_id": "s1"}) is None


def test_hook_off_and_automatic_false_are_silent(git_repo):  # noqa: F811
    stale(git_repo)
    config = git_repo / ".claude" / "orchestrator.config.json"
    for body in ({"docs_sync": {"stop_hook": "off"}}, {"automatic": False}):
        config.write_text(json.dumps(body))
        assert hook(git_repo, {"session_id": "s1"}) is None


def test_unsafe_session_id_keeps_no_state(git_repo):  # noqa: F811
    stale(git_repo)
    out = hook(git_repo, {"session_id": "../x"})
    assert out is None or "decision" not in out
    assert not (git_repo / ".claude/orchestrator/x.json").exists()
    assert not (git_repo / ".claude/orchestrator/docs-sync").exists()


def test_hook_without_git_is_silent(git_repo, tmp_path_factory):  # noqa: F811
    stale(git_repo)
    assert hook(git_repo, {"session_id": "s1"}, path=str(tmp_path_factory.mktemp("nobin"))) is None


def test_clean_stop_writes_no_state(git_repo):  # noqa: F811
    commit(git_repo, {"AGENTS.md": "Hi\n"})
    assert hook(git_repo, {"session_id": "s1"}) is None
    assert not (git_repo / ".claude/orchestrator/docs-sync").exists()


def test_session_id_with_a_newline_keeps_no_state(git_repo):  # noqa: F811
    stale(git_repo)
    out = hook(git_repo, {"session_id": "s1\n"})
    assert out is None or "decision" not in out
    assert not (git_repo / ".claude/orchestrator/docs-sync").exists()


def test_project_without_docs_is_silent(git_repo):  # noqa: F811
    commit(git_repo, {"a.py": "x = 1\n", "README.md": "Run `a.py`.\n"})
    write(git_repo, {"a.py": "x = 2\n"})
    assert hook(git_repo, {"session_id": "s1"}) is None
    assert not (git_repo / ".claude/orchestrator/docs-sync").exists()


def test_config_error_degrades_to_notice(git_repo):  # noqa: F811
    stale(git_repo)
    (git_repo / ".claude" / "orchestrator.config.json").write_text("{not json")
    out = hook(git_repo, {"session_id": "s1"})
    assert set(out) == {"systemMessage"}
    assert out["systemMessage"].startswith("[cost-aware-orchestrator] docs check skipped: ")


def test_old_state_files_are_pruned(git_repo):  # noqa: F811
    stale(git_repo)
    old = git_repo / ".claude/orchestrator/docs-sync/old.json"
    old.parent.mkdir(parents=True)
    old.write_text("{}")
    week_ago = time.time() - 8 * 86400
    os.utime(old, (week_ago, week_ago))
    hook(git_repo, {"session_id": "s1"})
    assert not old.exists()


def test_hooks_json_registers_stop():
    stop = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]["Stop"]
    [entry] = [h for group in stop for h in group["hooks"]]
    assert entry == {"type": "command", "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/docs_sync_stop.py"',
                     "timeout": 10}


def test_state_directory_ignores_itself(git_repo):  # noqa: F811
    stale(git_repo)
    hook(git_repo, {"session_id": "s1"})
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=git_repo,
                            capture_output=True, text=True, check=True).stdout
    assert "docs-sync" not in status


def test_block_message_names_the_command():
    assert "/cost-aware-orchestrator:docs-sync" in docs_sync_stop.DOCS_MESSAGE
    assert docs_sync_stop.DOCS_MESSAGE.endswith("This list blocks once.")


def test_block_message_routes_doc_work_by_size():
    message = docs_sync_stop.DOCS_MESSAGE
    assert "doc-updater" in message and "more than one doc" in message
    assert "fix inline only a one-line change you already have in context" in message


def test_stale_mirrors_block_once():
    res = dict(result(), stale_mirrors=[{"source": ".claude/agents/r.md", "target": ".codex/agents/r.toml"}])
    out, state = docs_sync_stop.decide(res, FRESH, "block")
    assert out["decision"] == "block" and "agent_files.py\" --apply" in out["reason"]
    assert ".codex/agents/r.toml" in out["reason"] and out["reason"].endswith("This list blocks once.")
    assert docs_sync_stop.decide(res, state, "block")[0] is None
    out, _ = docs_sync_stop.decide(res, FRESH, "report")
    assert set(out) == {"systemMessage"} and "mirror" in out["systemMessage"]


def test_missing_stale_mirrors_key_is_empty():
    out, _ = docs_sync_stop.decide(result(docs=[("B.md", "x.py")]), FRESH, "block")
    assert out["decision"] == "block" and "agent_files" not in out["reason"]


def test_mirror_fix_only_regenerates_agents():
    res = dict(result(), stale_mirrors=[{"source": ".claude/agents/r.md", "target": ".codex/agents/r.toml"}])
    assert "--apply --kind agent" in docs_sync_stop.decide(res, FRESH, "block")[0]["reason"]


NOTICE = "consider /cost-aware-orchestrator:docs-coverage"


def uncovered(n, **kw):
    r = result(**kw)
    r["uncovered"] = [f"a/f{i}.py" for i in range(n)]
    return r


def test_coverage_notice_over_the_hint_once_per_session():
    out, state = docs_sync_stop.decide(uncovered(11), FRESH, "block")
    assert out == {"systemMessage": f"[cost-aware-orchestrator] 11 changed files no doc covers; {NOTICE}."}
    assert state["coverage_noticed"] is True
    assert docs_sync_stop.decide(uncovered(11), state, "block")[0] is None


def test_coverage_notice_at_or_under_the_hint_or_off():
    assert docs_sync_stop.decide(uncovered(10), FRESH, "report")[0] is None
    assert docs_sync_stop.decide(uncovered(50), FRESH, "report", coverage_hint=0)[0] is None
    assert NOTICE in docs_sync_stop.decide(uncovered(4), FRESH, "report", coverage_hint=3)[0]["systemMessage"]


def test_coverage_notice_rides_on_a_block_once():
    r = uncovered(12, docs=[("AGENTS.md", "a/b.py")])
    out, state = docs_sync_stop.decide(r, FRESH, "block")
    assert out["decision"] == "block" and NOTICE in out["systemMessage"]
    out, _ = docs_sync_stop.decide(r, state, "block")
    assert out is None


def test_hook_uses_the_configured_coverage_hint(git_repo):  # noqa: F811
    commit(git_repo, {"AGENTS.md": "Nothing here.\n"})
    write(git_repo, {f"lib/m{i}.py": "x = 1\n" for i in range(12)})
    assert NOTICE in hook(git_repo, {"session_id": "s1"})["systemMessage"]
    (git_repo / ".claude" / "orchestrator.config.json").write_text(json.dumps({"docs_sync": {"coverage_hint": 0}}))
    assert hook(git_repo, {"session_id": "s2"}) is None


def test_coverage_notice_needs_session_state(git_repo):  # noqa: F811
    commit(git_repo, {"AGENTS.md": "Nothing here.\n"})
    write(git_repo, {f"lib/m{i}.py": "x = 1\n" for i in range(12)})
    assert hook(git_repo, {}) is None  # no session to remember the notice in: it would repeat every stop


def test_fixed_mirror_blocks_again_when_it_drifts_again():
    res = dict(result(), stale_mirrors=[{"source": ".claude/agents/r.md", "target": ".codex/agents/r.toml"}])
    _, state = docs_sync_stop.decide(res, FRESH, "block")
    _, state = docs_sync_stop.decide(result(), state, "block")
    assert state["mirrors_seen"] == []
    assert docs_sync_stop.decide(res, state, "block")[0]["decision"] == "block"


def test_older_dead_paths_notice_needs_a_session(git_repo):  # noqa: F811
    commit(git_repo, {"AGENTS.md": "See `scripts/gone.py`.\n"})
    assert "older dead path" in (hook(git_repo, {"session_id": "s1"}) or {}).get("systemMessage", "")
    assert hook(git_repo, {}) is None


def prompt(project, session="s1"):
    out = subprocess.run([sys.executable, str(ROOT / "hooks" / "scripts" / "inject_orchestration_context.py")],
                   input=json.dumps({"session_id": session, "prompt": "hi"}), capture_output=True, text=True, check=True,
                   timeout=20, env={"CLAUDE_PROJECT_DIR": str(project), "PATH": "/usr/bin:/bin",
                                    **{k: os.environ[k] for k in FORWARDED if k in os.environ}})
    return out.stdout


def test_commit_during_the_turn_blocks_once(git_repo):  # noqa: F811
    commit(git_repo, {"scripts/a.py": "x = 1\n", "AGENTS.md": "See `scripts/a.py`.\n"})
    prompt(git_repo)
    commit(git_repo, {"scripts/a.py": "x = 2\n"})  # clean tree: HEAD alone would see nothing
    out = hook(git_repo, {"session_id": "s1"})
    assert out["decision"] == "block" and "AGENTS.md" in out["reason"]
    assert hook(git_repo, {"session_id": "s1"}) is None


def test_commits_past_coverage_hint_get_the_notice(git_repo):  # noqa: F811
    commit(git_repo, {"AGENTS.md": "docs\n", "scripts/a.py": "x = 1\n"})
    write(git_repo, {".claude/orchestrator.config.json": json.dumps({"docs_sync": {"coverage_hint": 2}})})
    prompt(git_repo)
    commit(git_repo, {f"pkg/m{i}.py": "x = 1\n" for i in range(3)})
    out = hook(git_repo, {"session_id": "s1"})
    assert "3 changed files no doc covers" in out["systemMessage"]


def test_no_new_commits_behaves_as_today(git_repo):  # noqa: F811
    stale(git_repo)
    prompt(git_repo)
    assert hook(git_repo, {"session_id": "s1"})["decision"] == "block"


def test_rewritten_ref_falls_back_to_the_working_tree(git_repo):  # noqa: F811
    stale(git_repo)
    state = git_repo / ".claude/orchestrator/docs-sync"
    state.mkdir(parents=True)
    (state / "s1.json").write_text(json.dumps({"turn_start": "0" * 40}), encoding="utf-8")
    assert hook(git_repo, {"session_id": "s1"})["decision"] == "block"


def test_second_prompt_keeps_session_state(git_repo):  # noqa: F811
    stale(git_repo)
    prompt(git_repo)
    assert hook(git_repo, {"session_id": "s1"})["decision"] == "block"
    prompt(git_repo)
    state = json.loads((git_repo / ".claude/orchestrator/docs-sync/s1.json").read_text(encoding="utf-8"))
    assert state["seen_docs"] == ["AGENTS.md"] and state["turn_start"]
    assert hook(git_repo, {"session_id": "s1"}) is None


def test_merge_during_the_turn_is_checked(git_repo):  # noqa: F811
    commit(git_repo, {"scripts/a.py": "x = 1\n", "AGENTS.md": "See `scripts/a.py`.\n"})
    branch = subprocess.run(["git", "branch", "--show-current"], cwd=git_repo, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "checkout", "-q", "-b", "side"], cwd=git_repo, check=True)
    commit(git_repo, {"scripts/a.py": "x = 2\n"})
    subprocess.run(["git", "checkout", "-q", branch], cwd=git_repo, check=True)
    commit(git_repo, {"other.txt": "o\n"})
    prompt(git_repo)
    subprocess.run(["git", "merge", "-q", "--no-ff", "-m", "m", "side"], cwd=git_repo, check=True)
    assert hook(git_repo, {"session_id": "s1"})["decision"] == "block"


def test_invalid_ref_falls_back(git_repo):  # noqa: F811
    stale(git_repo)
    state = git_repo / ".claude/orchestrator/docs-sync"
    state.mkdir(parents=True)
    (state / "s1.json").write_text(json.dumps({"turn_start": "--bogus"}), encoding="utf-8")
    assert hook(git_repo, {"session_id": "s1"})["decision"] == "block"


def test_no_recorded_ref_and_no_git_do_not_error(git_repo, tmp_path_factory):  # noqa: F811
    commit(git_repo, {"scripts/a.py": "x = 1\n", "AGENTS.md": "See `scripts/a.py`.\n"})
    commit(git_repo, {"scripts/a.py": "x = 2\n"})
    assert hook(git_repo, {"session_id": "s1"}) is None
    bare = tmp_path_factory.mktemp("nogit")
    assert "ORCHESTRATION POLICY" in prompt(bare)
    assert not (bare / ".claude/orchestrator/docs-sync").exists()
