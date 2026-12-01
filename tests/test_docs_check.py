"""docs_check.py: which instruction docs a working-tree change made stale."""

import json
import subprocess

import docs_check
import pytest
from conftest import TEMPLATE
from engine_state import ConfigError

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


@pytest.fixture
def git_repo(project, monkeypatch):
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    return project


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def commit(root, files):
    write(root, files)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "c")


def run(root, **docs_sync):
    return docs_check.check(root, config={"docs_sync": docs_sync})


def review(result):
    return {(e["doc"], e["path"], e["why"]) for e in result["docs_to_review"]}


def test_template_defaults_match_the_module():
    assert json.loads(TEMPLATE.read_text())["docs_sync"] == docs_check.DEFAULTS


def test_doc_naming_a_changed_file_by_path_suffix_or_basename(git_repo):
    commit(git_repo, {"scripts/route_engine.py": "x = 1\n",
                      "docs/AI_CONTEXT.md": "See `scripts/route_engine.py`.\n",
                      "AGENTS.md": "The router lives in route_engine.py.\n",
                      "CLAUDE.md": "Module route_engine handles it.\n"})
    write(git_repo, {"scripts/route_engine.py": "x = 2\n"})
    assert review(run(git_repo)) == {("AGENTS.md", "scripts/route_engine.py", "names"),
                                     ("CLAUDE.md", "scripts/route_engine.py", "names"),
                                     ("docs/AI_CONTEXT.md", "scripts/route_engine.py", "names")}


def test_generic_basename_is_not_a_match(git_repo):
    commit(git_repo, {"pkg/utils.py": "x = 1\n", "pkg/plan.py": "x = 1\n",
                      "AGENTS.md": "Helpers are in utils.py; the plan step comes first.\n"})
    write(git_repo, {"pkg/utils.py": "x = 2\n", "pkg/plan.py": "x = 2\n"})
    assert run(git_repo)["docs_to_review"] == []


def test_identifier_boundaries(git_repo):
    commit(git_repo, {"scripts/a.py": "x = 1\n", "AGENTS.md": "See ascripts/a.py and scripts/ab.py.\n"})
    write(git_repo, {"scripts/a.py": "x = 2\n"})
    assert run(git_repo)["docs_to_review"] == []


def test_modified_doc_counts_as_addressed(git_repo):
    commit(git_repo, {"scripts/a.py": "x = 1\n", "AGENTS.md": "See `scripts/a.py`.\n"})
    write(git_repo, {"scripts/a.py": "x = 2\n", "AGENTS.md": "See `scripts/a.py` (updated).\n"})
    result = run(git_repo)
    assert result["docs_modified"] == ["AGENTS.md"] and result["docs_to_review"] == []


def test_untracked_and_renamed_files_count(git_repo):
    commit(git_repo, {"a.py": "x = 1\n" * 20, "AGENTS.md": "The entry point is `a.py`.\n"})
    write(git_repo, {"new.py": "y = 1\n"})
    git(git_repo, "mv", "a.py", "b.py")
    result = run(git_repo)
    assert {"a.py", "b.py", "new.py"} <= set(result["changed_code"])
    assert ("AGENTS.md", "a.py", "names") in review(result)


def test_readme_is_reference_only(git_repo):
    commit(git_repo, {"scripts/a.py": "x = 1\n", "README.md": "Run `scripts/a.py`.\n"})
    write(git_repo, {"scripts/a.py": "x = 2\n"})
    assert review(run(git_repo)) == {("README.md", "scripts/a.py", "names")}


def test_ignored_and_markdown_files_are_not_code(git_repo):
    commit(git_repo, {"x.lock": "1\n", "notes/plan.md": "a\n"})
    write(git_repo, {"x.lock": "2\n", "notes/plan.md": "b\n"})
    assert run(git_repo)["changed_code"] == []


def test_plugin_project_docs_join_the_doc_set(git_repo):
    commit(git_repo, {"scripts/a.py": "x = 1\n", "agents/scout.md": "Reads `scripts/a.py`.\n"})
    write(git_repo, {"scripts/a.py": "x = 2\n"})
    assert run(git_repo)["docs_to_review"] == []
    write(git_repo, {".claude-plugin/plugin.json": "{}\n"})
    assert ("agents/scout.md", "scripts/a.py", "names") in review(run(git_repo))


def test_unusual_file_names_are_real_paths(git_repo):
    commit(git_repo, {"keep.py": "x = 1\n"})
    write(git_repo, {"café.py": "x = 1\n", "my file.py": "x = 1\n"})
    assert {"café.py", "my file.py"} <= set(run(git_repo)["changed_code"])


def test_repo_without_commits(git_repo):
    write(git_repo, {"a.py": "x = 1\n", "b.py": "y = 1\n"})
    git(git_repo, "add", "a.py")
    assert {"a.py", "b.py"} <= set(run(git_repo)["changed_code"])


def test_project_in_a_repo_subdirectory(git_repo, monkeypatch):
    app = git_repo / "app"
    commit(git_repo, {"app/x.py": "x = 1\n", "app/AGENTS.md": "See `x.py` in `lib/x.py`.\n", "other.py": "z = 1\n"})
    write(git_repo, {"app/x.py": "x = 2\n", "other.py": "z = 2\n"})
    result = run(app)
    assert result["changed_code"] == ["x.py"]
    assert ("AGENTS.md", "x.py", "names") in review(result)


@pytest.mark.parametrize("bad", [{"stop_hook": "loud"}, {"ignore": "x"}, {"roots": [1]}])
def test_bad_settings_raise(bad):
    with pytest.raises(ConfigError):
        docs_check.settings({"docs_sync": bad})
