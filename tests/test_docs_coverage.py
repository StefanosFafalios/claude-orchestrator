"""docs_check.py coverage: the evidence for the coverage audit."""

import json
import os
import subprocess

import docs_check
import docs_coverage
import pytest
from conftest import ROOT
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


def names(result, key):
    return {e["name"] for e in result["candidates"][key]}


def test_env_vars_from_python_js_and_go(git_repo):  # noqa: F811
    commit(git_repo, {
        "a/x.py": 'os.getenv("API_URL"); os.environ["TOKEN_DIR"]; os.environ.get("DOCUMENTED")\n',
        "web/y.js": "process.env.PORT; process.env['NODE_MODE']\n",
        "cmd/z.go": 'os.Getenv("GO_FLAG")\n',
        "AGENTS.md": "Set `DOCUMENTED` first.\n",
    })
    got = names(docs_coverage.collect(git_repo, 6, config={}), "env_vars")
    assert got == {"API_URL", "TOKEN_DIR", "PORT", "NODE_MODE", "GO_FLAG"}


def test_shell_locals_and_builtins_are_not_env_vars(git_repo):  # noqa: F811
    commit(git_repo, {"s/run.sh": 'local name=1\nOUT=x\necho "$name $OUT $HOME ${CONFIG_DIR:-/etc} $PATH"\n'
                                  "for ITEM in a; do echo $ITEM; done\n"})
    assert names(docs_coverage.collect(git_repo, 6, config={}), "env_vars") == {"CONFIG_DIR"}


def test_yaml_keys_one_level_under_the_parent(git_repo):  # noqa: F811
    commit(git_repo, {
        ".github/workflows/ci.yml": "on: push\njobs:\n  # comment\n  lint:\n    runs-on: x\n    steps:\n"
                                    "      - run: a\n\n  test:\n    runs-on: x\nenv:\n  FOO: 1\n",
        "deploy/docker-compose.yml": "services:\n  db:\n    image: x\n  web:\n    image: y\nvolumes:\n  data:\n",
        "AGENTS.md": "The `web` service.\n",
    })
    result = docs_coverage.collect(git_repo, 6, config={})
    assert names(result, "ci_jobs") == {"lint", "test"} and names(result, "compose_services") == {"db"}


def test_configured_lists_with_and_without_pattern(git_repo):  # noqa: F811
    commit(git_repo, {"agents/alpha.md": "x", "agents/beta.md": "x", "README.md": "Agents: alpha.\n",
                      "m/roles.py": 'ROLES = ("scout", "docs")\n', "AGENTS.md": "Roles: scout.\n"})
    config = {"docs_sync": {"lists": [{"files": "agents/*.md", "docs": ["README.md"]},
                                      {"files": "m/roles.py", "pattern": r'"(\w+)"'}]}}
    assert names(docs_coverage.collect(git_repo, 6, config=config), "lists") == {"beta", "docs"}


def test_missing_list_doc_makes_every_name_a_candidate(git_repo):  # noqa: F811
    commit(git_repo, {"agents/alpha.md": "x", "AGENTS.md": "alpha\n"})
    config = {"docs_sync": {"lists": [{"files": "agents/*.md", "docs": ["nope.md"]}]}}
    assert names(docs_coverage.collect(git_repo, 6, config=config), "lists") == {"alpha"}


def test_binary_and_large_files_are_skipped(git_repo):  # noqa: F811
    commit(git_repo, {"a/big.py": "os.getenv('BIG_VAR')\n" + "#" * 1_100_000, "AGENTS.md": "x\n"})
    (git_repo / "a/blob.py").write_bytes(b"\x00os.getenv('BIN_VAR')")
    assert names(docs_coverage.collect(git_repo, 6, config={}), "env_vars") == set()


def test_new_files_in_a_written_from_directory(git_repo):  # noqa: F811
    commit(git_repo, {"docs/agents/api.md": "# API\n\nWritten from `api/routes.py`\n\nSee `api/auth.py`.\n",
                      "api/routes.py": "1", "api/auth.py": "1"})
    commit(git_repo, {"api/billing.py": "1", "api/auth.py": "2"})
    result = docs_coverage.collect(git_repo, 6, config={})
    assert result["written_from"] == [{"doc": "docs/agents/api.md", "dir": "api", "added": ["api/billing.py"]}]


def test_churn_keeps_non_ascii_directory_names(git_repo):  # noqa: F811
    commit(git_repo, {"dé/café.py": "1"})
    assert {"dir": "dé", "commits": 1} in docs_coverage.collect(git_repo, 6, config={})["churn"]


def test_written_from_paths_outside_the_repository_are_ignored(git_repo):  # noqa: F811
    commit(git_repo, {"AGENTS.md": "Written from `../x/y.py`, `/etc/passwd`\n", "a/x.py": "1"})
    result = docs_coverage.collect(git_repo, 6, config={})
    assert "skipped" not in result and result["written_from"] == []


def test_shell_builtins_and_other_assignments_are_not_env_vars(git_repo):  # noqa: F811
    commit(git_repo, {"s/run.sh": 'echo "$_ $REPLY $OPTARG $UID $PPID ${PIPESTATUS[0]} ${BASH_REMATCH[1]} $FUNCNAME"\n'
                                  "read -r FIRST SECOND\ndeclare -a LIST_A\ntypeset T_VAR\nmapfile -t LINES\n"
                                  'while getopts "a" OPT; do :; done\nprintf -v FORMATTED "%s" x\n'
                                  'echo "$FIRST $SECOND $LIST_A $T_VAR $LINES $OPT $FORMATTED $REAL_ENV"\n'})
    assert names(docs_coverage.collect(git_repo, 6, config={}), "env_vars") == {"REAL_ENV"}


def test_each_file_is_read_once(git_repo, monkeypatch):  # noqa: F811
    commit(git_repo, {"agents/a.md": "x", "AGENTS.md": "x\n"})
    reads = []
    real = docs_coverage._text
    monkeypatch.setattr(docs_coverage, "_text", lambda root, rel: reads.append(rel) or real(root, rel))
    config = {"docs_sync": {"lists": [{"files": "agents/*.md"}, {"files": "agents/*.md"}]}}
    docs_coverage.collect(git_repo, 6, config=config)
    assert reads.count("agents/a.md") == 1


def test_shallow_clone_says_so(git_repo, tmp_path):  # noqa: F811
    commit_at(git_repo, {"a/x.py": "1"}, "2020-01-01T00:00:00")
    commit(git_repo, {"a/y.py": "2"})
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{git_repo}", str(clone)], check=True)
    result = docs_coverage.collect(clone, 6, config={})
    assert result["base_kind"] == "shallow"
    assert "shallow clone" in docs_coverage.summary(result, "x.json")


def test_shell_prose_option_arguments_and_bash_prefixes(git_repo):  # noqa: F811
    commit(git_repo, {"s/run.sh": '# local TOKEN is set by the caller\necho "please read CONFIG FILE"\n'
                                  'read -r X\necho "$X $REAL_ENV $TOKEN $CONFIG"\n'
                                  'mapfile -t -n 5 ARR\nreaddarray=1\nread -r -p "x: " ANS\n'
                                  'echo "$ARR $ANS $BASHPID $BASH_ARGV $COMP_WORDS $COLUMNS $LINES $OSTYPE $MAPFILE"\n'})
    assert names(docs_coverage.collect(git_repo, 6, config={}), "env_vars") == {"REAL_ENV", "TOKEN", "CONFIG"}


def baseline_repo(root):
    template = (ROOT / "templates/AI_CONTEXT.md.template").read_text()
    commit(root, {"CLAUDE.md": "@docs/AI_CONTEXT.md\n", "docs/AI_CONTEXT.md": template, "web/package.json": "{}"})


def test_baseline_evidence_in_the_file(git_repo, monkeypatch, capsys):  # noqa: F811
    baseline_repo(git_repo)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(git_repo))
    assert docs_check.main(["coverage", "--baseline"]) == 0
    data = json.loads((git_repo / ".claude/orchestrator/docs-sync/coverage.json").read_text())
    assert data["baseline"]["router"] == "docs/AI_CONTEXT.md" and data["baseline"]["packages"][0]["dir"] == "web"
    assert {"docs", "commands", "layout", "repeated", "router_placeholders"} <= set(data["baseline"])
    out = capsys.readouterr().out
    assert "baseline router: docs/AI_CONTEXT.md" in out and "packages without a nested AI_CONTEXT.md: 1" in out


def test_normal_run_suggests_the_baseline(git_repo, monkeypatch, capsys):  # noqa: F811
    baseline_repo(git_repo)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(git_repo))
    assert docs_check.main(["coverage"]) == 0
    assert "baseline" not in json.loads((git_repo / ".claude/orchestrator/docs-sync/coverage.json").read_text())
    assert "docs-coverage --baseline" in capsys.readouterr().out
    commit(git_repo, {"docs/AI_CONTEXT.md": "# Project\n\nA real router.\n"})
    assert docs_check.main(["coverage"]) == 0
    assert "--baseline" not in capsys.readouterr().out


def test_baseline_never_reads_env_files(git_repo, monkeypatch):  # noqa: F811
    commit(git_repo, {".env.example": "run: x\n", "a.py": "1\n"})
    asked = []
    real = docs_coverage._text
    monkeypatch.setattr(docs_coverage, "_text", lambda root, rel: asked.append(rel) or real(root, rel))
    docs_coverage.collect(git_repo, 6, config={}, baseline=True)
    assert ".env.example" not in asked


def test_baseline_rejects_bad_months(git_repo, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(git_repo))
    assert docs_check.main(["coverage", "--baseline", "--months", "0"]) == 2


def test_baseline_outside_git_is_skipped(project, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    assert docs_check.main(["coverage", "--baseline"]) == 0
    assert "skipped" in capsys.readouterr().out
