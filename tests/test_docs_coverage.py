"""docs_check.py coverage: the evidence for the coverage audit."""

import json
import os
import subprocess

import docs_check
import docs_coverage
import pytest
from test_docs_check import commit, git, git_repo, write  # noqa: F401 - git_repo is a fixture


def commit_at(root, files, date):
    write(root, files)
    git(root, "add", "-A")
    env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    subprocess.run(["git", "commit", "-q", "-m", "c"], cwd=root, check=True, capture_output=True, env=env)


def head(root):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True,
                          text=True).stdout.strip()


def test_base_is_the_last_commit_before_the_window(git_repo):  # noqa: F811
    commit_at(git_repo, {"a/x.py": "1"}, "2020-01-01T00:00:00")
    old = head(git_repo)
    commit(git_repo, {"a/y.py": "2"})
    assert docs_coverage.coverage_base(git_repo, 6) == (old, "before")
    result = docs_coverage.collect(git_repo, 6, config={})
    assert result["commits"] == 1 and "a/y.py" in result["uncovered"] and "a/x.py" not in result["uncovered"]


def test_young_repository_covers_all_history(git_repo):  # noqa: F811
    commit(git_repo, {"a/x.py": "1"})
    assert docs_coverage.coverage_base(git_repo, 6) == (docs_check.EMPTY_TREE, "all")
    assert "a/x.py" in docs_coverage.collect(git_repo, 6, config={})["uncovered"]


def test_repository_without_commits(git_repo):  # noqa: F811
    write(git_repo, {"a/x.py": "1"})
    result = docs_coverage.collect(git_repo, 6, config={})
    assert result["base_kind"] == "empty" and result["commits"] == 0 and "a/x.py" in result["uncovered"]


def test_churn_counts_commits_per_directory_and_subjects(git_repo):  # noqa: F811
    commit(git_repo, {"a/x.py": "1", "b/y.py": "1"})
    commit(git_repo, {"a/x.py": "2"})
    result = docs_coverage.collect(git_repo, 6, config={})
    assert result["churn"][0] == {"dir": "a", "commits": 2}
    assert {"dir": "b", "commits": 1} in result["churn"] and result["subjects"] == ["c", "c"]


def test_documented_code_is_not_uncovered(git_repo):  # noqa: F811
    commit(git_repo, {"a/x_tool.py": "1", "AGENTS.md": "Uses `a/x_tool.py`.\n"})
    assert "a/x_tool.py" not in docs_coverage.collect(git_repo, 6, config={})["uncovered"]


def test_cli_writes_the_file_and_prints_a_summary(git_repo, monkeypatch, capsys):  # noqa: F811
    commit(git_repo, {"a/x.py": "1"})
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(git_repo))
    assert docs_check.main(["coverage", "--months", "3"]) == 0
    out = capsys.readouterr().out
    path = git_repo / ".claude/orchestrator/docs-sync/coverage.json"
    assert json.loads(path.read_text())["months"] == 3
    assert (path.parent / ".gitignore").read_text() == "*\n"
    assert "uncovered: 1" in out and ".claude/orchestrator/docs-sync/coverage.json" in out


@pytest.mark.parametrize("months", ["0", "-2"])
def test_cli_rejects_a_bad_window(git_repo, monkeypatch, capsys, months):  # noqa: F811
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(git_repo))
    assert docs_check.main(["coverage", "--months", months]) == 2
    assert "--months" in capsys.readouterr().err


def test_cli_outside_git_is_skipped(project, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    assert docs_check.main(["coverage"]) == 0
    assert "skipped" in capsys.readouterr().out
    assert not (project / ".claude/orchestrator/docs-sync/coverage.json").exists()
