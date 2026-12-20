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


@pytest.mark.parametrize("bad", [{"stop_hook": "loud"}, {"ignore": "x"}, {"roots": [1]}, {"doc_updater": "yes"}])
def test_bad_settings_raise(bad):
    with pytest.raises(ConfigError):
        docs_check.settings({"docs_sync": bad})


def test_doc_updater_defaults_on_and_can_be_turned_off():
    assert docs_check.settings(None)["doc_updater"] is True
    assert docs_check.settings({"docs_sync": {"doc_updater": False}})["doc_updater"] is False


OWNERSHIP = "# Context\n\n## Doc ownership\n\n| Change | On | Docs |\n|---|---|---|\n{rows}\n\n## Next\n"


def test_ownership_table_ad_fires_only_on_add_delete_rename(git_repo):
    rows = "| `scripts/*.py` | `AD` | `docs/AI_CONTEXT.md` |"
    commit(git_repo, {"scripts/old.py": "x = 1\n", "docs/AI_CONTEXT.md": OWNERSHIP.format(rows=rows)})
    write(git_repo, {"scripts/old.py": "x = 2\n"})
    assert run(git_repo)["docs_to_review"] == []
    write(git_repo, {"scripts/new.py": "y = 1\n"})
    assert review(run(git_repo)) == {("docs/AI_CONTEXT.md", "scripts/new.py", "owns")}


def test_ownership_table_m_fires_on_any_change(git_repo):
    rows = "| `hooks/*` | M | `README.md` |"
    commit(git_repo, {"hooks/x.py": "x = 1\n", "README.md": "Hi\n", "AGENTS.md": OWNERSHIP.format(rows=rows)})
    write(git_repo, {"hooks/x.py": "x = 2\n"})
    assert review(run(git_repo)) == {("README.md", "hooks/x.py", "owns")}


def test_written_from_line_owns_its_sources(git_repo):
    commit(git_repo, {"scripts/model_map/a.py": "x = 1\n",
                      "docs/agents/routing.md": "# Routing\n\nWritten from `scripts/route_engine.py`, `scripts/model_map/`\n"})
    write(git_repo, {"scripts/model_map/a.py": "x = 2\n"})
    assert review(run(git_repo)) == {("docs/agents/routing.md", "scripts/model_map/a.py", "owns")}


def test_bad_ownership_row_is_a_warning(git_repo):
    rows = "| `scripts/*.py` | X | `AGENTS.md` |"
    commit(git_repo, {"scripts/a.py": "x = 1\n", "AGENTS.md": OWNERSHIP.format(rows=rows)})
    write(git_repo, {"scripts/a.py": "x = 2\n"})
    result = run(git_repo)
    assert len(result["warnings"]) == 1 and result["docs_to_review"] == []


def test_uncovered_lists_code_no_doc_covers(git_repo):
    commit(git_repo, {"src/lonely.py": "x = 1\n", "tests/test_lonely.py": "x = 1\n", "AGENTS.md": "Hi\n"})
    write(git_repo, {"src/lonely.py": "x = 2\n", "tests/test_lonely.py": "x = 2\n"})
    assert run(git_repo)["uncovered"] == ["src/lonely.py"]


def test_license_files_are_never_uncovered(git_repo):
    write(git_repo, {"LICENSE": "MIT\n", "vendor/lib/LICENSE.txt": "MIT\n", "src/lonely.py": "x\n", "AGENTS.md": "Hi\n"})
    assert run(git_repo)["uncovered"] == ["src/lonely.py"]


def test_ownership_pattern_covers_regardless_of_status(git_repo):
    rows = "| `src/*.py` | AD | `AGENTS.md` |"
    commit(git_repo, {"src/lonely.py": "x = 1\n", "AGENTS.md": OWNERSHIP.format(rows=rows)})
    write(git_repo, {"src/lonely.py": "x = 2\n"})
    result = run(git_repo)
    assert result["uncovered"] == [] and result["docs_to_review"] == []


def test_path_tokens_filter():
    text = ("`scripts/a.py` `docs/agents/` `./x/y.md` [t](docs/b.md) `a.py` `scripts/*.py` `<dir>/x.py` "
            "`{a,b}/c.py` `a/.../b.py` `my dir/a.py` `$HOME/a.py` `https://x.io/a.py` `a/b.md#h` "
            "`f(a/b.py)` `@docs/AI_CONTEXT.md` `~/a/b.py` `/etc/a.conf`")
    assert docs_check.path_tokens(text) == ["scripts/a.py", "docs/agents/", "x/y.md", "docs/b.md"]


def dead(result):
    return {(e["doc"], e["path"], e["related"]) for e in result["dead_paths"]}


def test_dead_path_is_reported_and_related_when_the_doc_changed(git_repo):
    commit(git_repo, {"AGENTS.md": "Hi\n"})
    write(git_repo, {"AGENTS.md": "See `scripts/gone.py`.\n"})
    assert dead(run(git_repo)) == {("AGENTS.md", "scripts/gone.py", True)}


@pytest.mark.parametrize("how", ["rm", "mv"])
def test_dead_path_related_when_this_change_deleted_it(git_repo, how):
    commit(git_repo, {"scripts/old.py": "x = 1\n" * 20, "AGENTS.md": "See `scripts/old.py`.\n"})
    git(git_repo, *(["rm", "-q", "scripts/old.py"] if how == "rm" else ["mv", "scripts/old.py", "scripts/new.py"]))
    assert dead(run(git_repo)) == {("AGENTS.md", "scripts/old.py", True)}


def test_old_dead_path_in_untouched_doc_is_unrelated(git_repo):
    commit(git_repo, {"AGENTS.md": "See `scripts/nope.py`.\n"})
    assert dead(run(git_repo)) == {("AGENTS.md", "scripts/nope.py", False)}


def test_existing_paths_are_fine(git_repo):
    commit(git_repo, {"src/pkg/mod.py": "x = 1\n", "pkg/sub/x.py": "x = 1\n", "scripts/route_engine/x.py": "x = 1\n",
                      "AGENTS.md": "See `pkg/mod.py`, `route_engine/x.py` and `scripts/route_engine/`.\n",
                      "pkg/AI_CONTEXT.md": "See `sub/x.py`.\n"})
    assert run(git_repo, roots=["src"])["dead_paths"] == []


def test_gitignored_and_allowed_paths_are_fine(git_repo):
    commit(git_repo, {".gitignore": "build/\n", "AGENTS.md": "See `build/out.js` and `gen/a.py`.\n"})
    assert run(git_repo, allow_missing=["gen/*"])["dead_paths"] == []


def test_deleted_doc_is_not_read(git_repo):
    commit(git_repo, {"docs/agents/old.md": "See `scripts/x.py`.\n"})
    git(git_repo, "rm", "-q", "docs/agents/old.md")
    result = run(git_repo)
    assert result["docs_modified"] == ["docs/agents/old.md"] and result["dead_paths"] == []


def cli(*argv):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = docs_check.main(list(argv))
    return code, json.loads(buf.getvalue()) if buf.getvalue().strip() else None


def test_report_exit_codes(git_repo):
    commit(git_repo, {"AGENTS.md": "Hi\n"})
    assert cli("report")[0] == 0
    write(git_repo, {"AGENTS.md": "See `scripts/gone.py`.\n"})
    code, out = cli("report")
    assert code == 1 and out["dead_paths"]


def test_since_counts_committed_changes(git_repo):
    commit(git_repo, {"scripts/a.py": "x = 1\n"})
    commit(git_repo, {"scripts/a.py": "x = 2\n"})
    assert cli("report")[1]["changed_code"] == []
    assert cli("report", "--since", "HEAD~1")[1]["changed_code"] == ["scripts/a.py"]


def test_since_rejects_a_non_commit(git_repo):
    commit(git_repo, {"a.py": "x = 1\n"})
    assert cli("report", "--since", "nonsense")[0] == 2
    assert cli("report", "--since", "HEAD; touch x")[0] == 2
    assert not (git_repo / "x").exists()


def test_invalid_config_exits_2(git_repo, capsys):
    (git_repo / ".claude" / "orchestrator.config.json").write_text(json.dumps({"docs_sync": {"stop_hook": "loud"}}))
    assert cli("report")[0] == 2
    assert "stop_hook" in capsys.readouterr().err


def test_no_git_skips(git_repo, monkeypatch, tmp_path_factory):
    monkeypatch.setenv("PATH", str(tmp_path_factory.mktemp("nobin")))
    code, out = cli("report")
    assert code == 0 and out["skipped"]


def test_this_repository_has_no_dead_paths():
    import time
    from conftest import ROOT
    start = time.monotonic()
    result = docs_check.check(ROOT, config={"docs_sync": json.loads(TEMPLATE.read_text())["docs_sync"]})
    assert result["dead_paths"] == [] and result["warnings"] == []
    assert time.monotonic() - start < 1


def test_plain_mv_leaves_a_dead_path(git_repo):
    commit(git_repo, {"scripts/old.py": "x = 1\n", "AGENTS.md": "See `scripts/old.py`.\n"})
    (git_repo / "scripts/old.py").rename(git_repo / "scripts/new.py")
    assert dead(run(git_repo)) == {("AGENTS.md", "scripts/old.py", True)}


def test_parent_relative_token_does_not_break_the_ignore_check(git_repo):
    commit(git_repo, {".gitignore": "build/\n", "README.md": "x\n",
                      "AGENTS.md": "See `../nowhere/x.md` and `build/out.js`.\n",
                      "pkg/AI_CONTEXT.md": "See `../README.md`.\n"})
    assert run(git_repo)["dead_paths"] == []


def test_old_dead_line_in_an_edited_doc_is_unrelated(git_repo):
    commit(git_repo, {"AGENTS.md": "Specs go in `docs/specs/YYYY-topic.md`.\n"})
    write(git_repo, {"AGENTS.md": "Specs go in `docs/specs/YYYY-topic.md`.\nNew line.\n"})
    assert dead(run(git_repo)) == {("AGENTS.md", "docs/specs/YYYY-topic.md", False)}


def test_names_through_dot_slash_and_a_variable_prefix(git_repo):
    commit(git_repo, {"scripts/a.py": "x = 1\n", "scripts/b.py": "x = 1\n",
                      "AGENTS.md": "Run `./scripts/a.py` or `${CLAUDE_PLUGIN_ROOT}/scripts/b.py`.\n"})
    write(git_repo, {"scripts/a.py": "x = 2\n", "scripts/b.py": "x = 2\n"})
    assert review(run(git_repo)) == {("AGENTS.md", "scripts/a.py", "names"), ("AGENTS.md", "scripts/b.py", "names")}


def test_many_changed_files_stay_fast(git_repo):
    import time
    commit(git_repo, {"AGENTS.md": "Prose about `gen/f7.py` and other things. " * 2500})
    write(git_repo, {f"gen/f{i}.py": "x = 1\n" for i in range(2000)})
    start = time.monotonic()
    result = run(git_repo)
    assert time.monotonic() - start < 1.5
    assert ("AGENTS.md", "gen/f7.py", "names") in review(result)


def test_external_diff_does_not_hide_an_added_citation(git_repo, monkeypatch):
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "echo")
    commit(git_repo, {"AGENTS.md": "Hi\n"})
    write(git_repo, {"AGENTS.md": "Hi\nSee `scripts/gone.py`.\n"})
    assert dead(run(git_repo)) == {("AGENTS.md", "scripts/gone.py", True)}


def test_symlinked_token_does_not_break_the_ignore_check(git_repo):
    import os
    commit(git_repo, {".gitignore": "build/\n", "real/x.py": "x = 1\n",
                      "AGENTS.md": "See `build/out.js` and `alnk/missing.py`.\n"})
    os.symlink("real", git_repo / "alnk")
    commit(git_repo, {})
    assert {e["path"] for e in run(git_repo)["dead_paths"]} == {"alnk/missing.py"}


def test_orchestrator_state_files_are_not_code(git_repo):
    commit(git_repo, {"AGENTS.md": "Hi\n"})
    write(git_repo, {".claude/engine-state.json": "{}", ".claude/orchestrator.config.json": "{}"})
    assert run(git_repo)["changed_code"] == []


AGENT_MD = "---\nname: r\ndescription: Reviews\n---\nBe terse.\n"


def test_check_reports_stale_mirrors(git_repo):
    import agent_files
    commit(git_repo, {".claude/agents/r.md": AGENT_MD})
    agent_files.apply(git_repo, agent_files.plan(git_repo))
    write(git_repo, {".claude/agents/r.md": AGENT_MD.replace("terse", "brief")})
    result = run(git_repo)
    assert result["stale_mirrors"] == [{"source": ".claude/agents/r.md", "target": ".codex/agents/r.toml"}]
    assert docs_check.main(["report"]) == 0


def test_mirror_links_are_not_code(git_repo):
    import agent_files
    commit(git_repo, {"README.md": "x\n"})
    write(git_repo, {".agents/skills/s/SKILL.md": "---\nname: s\ndescription: s\n---\nSee `missing/file.py`.\n",
                     ".claude/agents/r.md": AGENT_MD})
    agent_files.apply(git_repo, agent_files.plan(git_repo))
    result = run(git_repo)
    assert not {".claude/skills/s", ".codex/agents/r.toml"} & set(result["changed_code"])
    assert {(d["doc"], d["path"]) for d in result["dead_paths"]} == {(".agents/skills/s/SKILL.md", "missing/file.py")}


def test_unreadable_agent_keeps_the_report(git_repo):
    commit(git_repo, {"AGENTS.md": "See `app.py`.\n", "app.py": "x\n"})
    (git_repo / ".claude/agents").mkdir(parents=True, exist_ok=True)
    (git_repo / ".claude/agents/bad.md").write_bytes(b"\xff\xfe")
    write(git_repo, {"app.py": "y\n"})
    result = run(git_repo)
    assert "skipped" not in result and review(result) == {("AGENTS.md", "app.py", "names")}


def test_rules_are_in_the_doc_set(git_repo):
    commit(git_repo, {"docs/agents/rules/r.md": "See `scripts/gone.py`.\n"})
    assert ("docs/agents/rules/r.md", "scripts/gone.py") in {d[:2] for d in dead(run(git_repo))}


def test_coverage_defaults():
    opts = docs_check.settings({})
    assert opts["coverage_hint"] == 10 and opts["lists"] == []


@pytest.mark.parametrize("value", [-1, True, "10", 1.5])
def test_invalid_coverage_hint(value):
    with pytest.raises(ConfigError, match="coverage_hint"):
        docs_check.settings({"docs_sync": {"coverage_hint": value}})


@pytest.mark.parametrize("entry", [
    "agents/*.md", {}, {"files": 3}, {"files": "a/*", "pattern": "("}, {"files": "a/*", "pattern": "x"},
    {"files": "a/*", "pattern": "(a)(b)"}, {"files": "a/*", "docs": "README.md"}, {"files": "a/*", "other": 1},
])
def test_invalid_lists_entry(entry):
    with pytest.raises(ConfigError, match="lists"):
        docs_check.settings({"docs_sync": {"lists": [entry]}})


def test_valid_lists_entry():
    entry = {"files": "agents/*.md", "pattern": r"^name: (\w+)", "docs": ["README.md"]}
    assert docs_check.settings({"docs_sync": {"lists": [entry]}})["lists"] == [entry]
