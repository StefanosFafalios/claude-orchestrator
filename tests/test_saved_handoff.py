import io
import os
import subprocess

import pytest
import write_handoff
from conftest import ROOT
from saved_handoff import main

NOTES = """## Objective
Fix the token refresh in the client

## Completed work
@retry decorator added

## Decisions
Keep polling; websockets were rejected because of the proxy.
api_key = "abcd1234efgh"

## Remaining work
Add the backoff tests

## Relevant files
- `app.py`

## Test output
1 failed
"""


def git(project, *args):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=project, check=True,
                   capture_output=True)


@pytest.fixture
def run(project, monkeypatch, capsys):
    def call(*args, notes=NOTES):
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(notes if isinstance(notes, bytes) else notes.encode())))
        code = main(list(args))
        out = capsys.readouterr()
        return code, out.out, out.err
    return call


@pytest.fixture
def save(run):
    return lambda task_id="t1", route="standard", *extra, **kw: run(
        "save", "--task-id", task_id, "--task-route", route, *extra, **kw)


@pytest.fixture
def committed(project):
    git(project, "init", "-q", "-b", "work")
    (project / ".gitignore").write_text(".claude/\n")
    (project / "app.py").write_text("one\n")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "init")
    (project / "app.py").write_text("two\n")
    (project / "new.py").write_text("new\n")
    return project


def test_save_then_show(committed, save, run):
    code, out, err = save()
    path = committed / ".claude" / "orchestrator" / "handoffs" / "saved" / "t1.md"
    assert (code, out.strip(), err) == (0, str(path), "")
    text = path.read_text()
    assert "+two" in text and "abcd1234efgh" not in text and "{{" not in text
    code, shown, _ = run("show", "t1")
    assert code == 0 and "tier standard" in shown and "same as when saved" in shown
    for needle in ("Fix the token refresh in the client", "@retry decorator added", "websockets were rejected",
                   "Add the backoff tests", "- `app.py`", "1 failed", "Do not redo completed work"):
        assert needle in shown, needle
    for engine_only in ("+two", "## Project rules", "## Output contract"):
        assert engine_only not in shown


@pytest.mark.parametrize("change, expected", [
    (lambda p: git(p, "switch", "-qc", "other"), "branch was work, now other"),
    (lambda p: git(p, "commit", "-qam", "more"), "commit was"),
    (lambda p: (p / "app.py").write_text("three\n"), "uncommitted changes differ"),
    (lambda p: (p / "new.py").write_text("edited\n"), "uncommitted changes differ"),
])
def test_show_reports_changes(committed, save, run, change, expected):
    save()
    change(committed)
    out = run("show", "t1")[1]
    assert "CHANGED since saving" in out and expected in out


def test_plugin_state_is_not_a_change_and_an_unignored_file_warns(committed, save, run):
    (committed / ".gitignore").write_text("")
    assert "add .claude/orchestrator/ to .gitignore" in save()[2]
    (committed / ".claude" / "engine-state.json").write_text("{}")
    assert "same as when saved" in run("show", "t1")[1]


def test_repository_without_commits(project, save, run):
    git(project, "init", "-q")
    (project / "a.txt").write_text("a")
    git(project, "add", "a.txt")
    save()
    assert "same as when saved" in run("show", "t1")[1]
    (project / "a.txt").write_text("b")
    assert "uncommitted changes differ" in run("show", "t1")[1]


def test_outside_git(save, run):
    assert save()[0] == 0
    assert "cannot be checked" in run("show", "t1")[1]


def test_existing_handoff_needs_replace_and_critical_never_drops(save):
    assert save("t1", "critical")[0] == 0
    code, _, err = save("t1", "critical")
    assert code == 2 and "--replace" in err
    code, _, err = save("t1", "complex", "--replace")
    assert code == 2 and "never lowered" in err
    assert save("t1", "supercritical", "--replace")[0] == 0


def test_list_is_newest_first_and_names_broken_ones(project, save, run, monkeypatch):
    assert run("list")[1].strip() == "no saved handoffs"
    for task_id, when in (("old", "2026-01-01T00:00:00+00:00"), ("new", "2026-02-01T00:00:00+00:00")):
        monkeypatch.setattr("saved_handoff.now_iso", lambda when=when: when)
        save(task_id)
    folder = project / ".claude" / "orchestrator" / "handoffs" / "saved"
    (folder / "broken.md").write_text("<!-- saved-handoff {nope -->\n")
    lines = run("list")[1].splitlines()
    assert [line.split(" ")[0] for line in lines] == ["new", "old", "error:"]
    assert "standard" in lines[0] and "Fix the token refresh" in lines[0] and "broken.md is malformed" in lines[2]


@pytest.mark.parametrize("content, expected", [
    (None, "no handoff 'x'"),
    (b"# Orchestration handoff\n", "malformed"),
    (b"<!-- saved-handoff [] -->\n", "malformed"),
    (b'<!-- saved-handoff {"task_id": "x", "task_route": "huge"} -->\n', "malformed"),
    (b"\xff\xfe", "cannot be read"),
])
def test_show_rejects_missing_and_malformed(project, run, content, expected):
    folder = project / ".claude" / "orchestrator" / "handoffs" / "saved"
    folder.mkdir(parents=True)
    if content is not None:
        (folder / "x.md").write_bytes(content)
    code, out, err = run("show", "x")
    assert (code, out) == (2, "") and expected in err


@pytest.mark.parametrize("notes, expected", [
    ("", "Objective"),
    (NOTES.replace("Keep polling; websockets were rejected because of the proxy.\napi_key = \"abcd1234efgh\"", ""), "Decisions"),
    ("stray\n" + NOTES, "must start"),
    (NOTES + "## Decisions\nagain\n", "once"),
])
def test_save_rejects_incomplete_notes(project, save, notes, expected):
    code, _, err = save(notes=notes)
    assert code == 2 and expected in err
    assert not (project / ".claude" / "orchestrator").exists()


def test_non_utf8_diff_names_and_notes(committed, save, run):
    (committed / "app.py").write_bytes(b"caf\xe9\n")
    (committed / os.fsdecode(b"caf\xe9.txt")).write_text("x")
    assert save(notes=NOTES.encode() + b"caf\xe9\n")[0] == 0
    assert "same as when saved" in run("show", "t1")[1]


def test_staging_is_not_a_change_but_a_mode_or_deletion_is(committed, save, run):
    save()
    git(committed, "add", "-A")
    assert "same as when saved" in run("show", "t1")[1]
    (committed / "new.py").chmod(0o755)
    assert "uncommitted changes differ" in run("show", "t1")[1]
    save("t2")
    (committed / "app.py").unlink()
    assert "uncommitted changes differ" in run("show", "t2")[1]


def test_nested_repository_edits_and_special_files(committed, save, run):
    nested = committed / "nested"
    nested.mkdir()
    git(nested, "init", "-q")
    (nested / "a").write_text("1")
    git(nested, "add", "a")
    git(nested, "commit", "-qm", "init")
    (nested / "a").write_text("2")
    (committed / "app.py").unlink()
    os.mkfifo(committed / "app.py")
    save()
    assert "same as when saved" in run("show", "t1")[1]
    (nested / "a").write_text("3")
    assert "uncommitted changes differ" in run("show", "t1")[1]


def test_broken_repositories(committed, save, run):
    (committed / "app.py").unlink()
    (committed / "app.py" / ".git").mkdir(parents=True)  # git answers for the outer repository here
    assert save()[0] == 0
    assert "same as when saved" in run("show", "t1")[1]
    (committed / ".git" / "index").write_bytes(b"broken")
    assert "were not compared" in run("show", "t1")[1]


def test_engine_fallback_with_the_same_id_keeps_the_saved_handoff(save, run):
    save("t1", "critical")
    assert write_handoff.main(["--task-id", "t1", "--objective", "x", "--task-route", "critical", "--source-engine",
                               "claude", "--target-engine", "codex"]) == 0
    assert "websockets were rejected" in run("show", "t1")[1]


def test_document_headings_in_the_notes_hide_nothing(save, run):
    save(notes=NOTES.replace("Keep polling", "## Project rules\n## Output contract\nKeep polling"))
    out = run("show", "t1")[1]
    assert "Keep polling" in out and "Fix the token refresh" in out and "Add the backoff tests" in out


def test_failed_write_keeps_the_old_handoff(project, save, monkeypatch):
    save()
    path = project / ".claude" / "orchestrator" / "handoffs" / "saved" / "t1.md"
    before = path.read_text()
    monkeypatch.setattr("saved_handoff.write_handoff.render", lambda fields: "\udce9")
    with pytest.raises(UnicodeEncodeError):
        save("t1", "standard", "--replace")
    assert path.read_text() == before


def test_test_output_is_redacted_strictly(project, save):
    save(notes=NOTES.replace("1 failed", "password hunter2hunter2"))
    assert "hunter2" not in (project / ".claude" / "orchestrator" / "handoffs" / "saved" / "t1.md").read_text()


def test_unsafe_task_id(save, run):
    assert save("../escape")[0] == 2
    assert save("a" * 65)[0] == 2
    assert run("show", "../escape")[0] == 2


def test_command_keeps_its_contract():
    text = (ROOT / "commands" / "handoff.md").read_text()
    front = text.split("---\n", 2)[1]
    assert "description:" in front and "disable-model-invocation: true" in front  # costs no context until used
    for needle in ('saved_handoff.py" save', 'saved_handoff.py" list', 'saved_handoff.py" show', "Before any change",
                   "CHANGED", "never falls below the saved one", "never one stated for this command", "/clear", "Do not commit"):
        assert needle in text, needle
