import subprocess

from write_handoff import main


def git(project, *args):
    subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)


def test_handoff_contains_contract_and_diff(project, write_config, capsys):
    write_config({"commands": {"test": "pytest -q", "lint": "ruff check ."}})
    git(project, "init", "-q")
    git(project, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")
    (project / "app.py").write_text("print('hi')\n")
    git(project, "add", "app.py")
    notes = project / "done.txt"
    notes.write_text("Added retry decorator to webhook client")

    rc = main([
        "--task-id", "retry-1", "--objective", "Implement webhook retries", "--task-route", "standard",
        "--source-engine", "claude", "--target-engine", "codex",
        "--completed-work", f"@{notes}", "--remaining-work", "Add tests for retry backoff",
        "--relevant-file", "app.py", "--test-output", "FAILED test_retry - token=abc123",
    ])
    assert rc == 0
    path = project / ".claude" / "orchestrator" / "handoffs" / "retry-1.md"
    assert capsys.readouterr().out.strip() == str(path)
    text = path.read_text()
    for needle in (
        "## Original objective\nImplement webhook retries",
        "## Task route\nstandard",
        "## Implementing engine\nclaude",
        "## Remaining work\nAdd tests for retry backoff",
        "- `app.py`",
        "+print('hi')",
        "- Test: pytest -q",
        "- Typecheck: (not configured)",
        "## Output contract",
        'End with an "Approach and decisions" section',
        "STATUS: done | partial | blocked | failed",
        "## Do not redo\nAdded retry decorator to webhook client",
        "Co-Authored-By",
    ):
        assert needle in text
    assert "abc123" not in text
    assert "{{" not in text


def test_handoff_outside_git_and_bad_task_id(project):
    rc = main(["--task-id", "t", "--objective", "x", "--task-route", "supercritical", "--source-engine", "codex",
               "--target-engine", "openrouter"])
    assert rc == 0
    text = (project / ".claude" / "orchestrator" / "handoffs" / "t.md").read_text()
    assert "(not a git repository)" in text and "## Replacement engine\nopenrouter" in text
    assert "## Do not redo\n(none recorded)" in text
    assert main(["--task-id", "../escape", "--objective", "x", "--task-route", "trivial",
                 "--source-engine", "codex", "--target-engine", "claude"]) == 2


def _rules(project):
    rules = project / "docs" / "agents" / "rules"
    rules.mkdir(parents=True)
    (rules / "py.md").write_text('---\npaths:\n  - "**/*.py"\n---\nPY RULE\n')
    (rules / "js.md").write_text('---\npaths:\n  - "**/*.js"\n---\nJS RULE\n')


def _handoff(project, *extra):
    git(project, "init", "-q")
    assert main(["--task-id", "r1", "--objective", "x", "--task-route", "standard", "--source-engine", "claude",
                 "--target-engine", "codex", *extra]) == 0
    return (project / ".claude" / "orchestrator" / "handoffs" / "r1.md").read_text()


def test_handoff_carries_matching_rules(project):
    _rules(project)
    text = _handoff(project, "--relevant-file", "app.py")
    assert "## Project rules" in text and "PY RULE" in text and "JS RULE" not in text
    constraints = text.split("## Constraints")[1].split("## Output contract")[0]
    assert "docs/agents/rules/" in constraints


def test_handoff_rules_follow_the_diff(project):
    _rules(project)
    (project / "lib.js").write_text("x\n")
    assert "JS RULE" in _handoff(project)


def test_handoff_without_rules_says_none(project):
    assert "## Project rules\n(none)" in _handoff(project)
