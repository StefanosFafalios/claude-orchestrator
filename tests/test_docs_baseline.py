"""docs_baseline.py: the evidence for the coverage audit's baseline mode."""

import docs_baseline
from conftest import ROOT
from sync_instructions import AGENTS_POINTER
from test_docs_check import git_repo, write  # noqa: F401 - git_repo is a fixture

TEMPLATE = (ROOT / "templates" / "AI_CONTEXT.md.template").read_text()


def test_router_from_claude_pointer(git_repo):  # noqa: F811
    write(git_repo, {"CLAUDE.md": "@docs/AI_CONTEXT.md\n", "docs/AI_CONTEXT.md": "# R\nx\n"})
    state = docs_baseline.router_state(git_repo)
    assert state["router"] == "docs/AI_CONTEXT.md" and state["inline"] == [] and state["router_conflict"] == []
    assert state["router_lines"] == 2


def test_router_from_escaped_pointer(git_repo):  # noqa: F811
    write(git_repo, {"CLAUDE.md": "@docs/AI\\ CONTEXT.md\n", "docs/AI CONTEXT.md": "R\n"})
    assert docs_baseline.router_state(git_repo)["router"] == "docs/AI CONTEXT.md"


def test_router_from_agents_pointer_then_default(git_repo):  # noqa: F811
    write(git_repo, {"AGENTS.md": AGENTS_POINTER.format("x/C.md"), "x/C.md": "R\n"})
    assert docs_baseline.router_state(git_repo)["router"] == "x/C.md"
    (git_repo / "AGENTS.md").unlink()
    assert docs_baseline.router_state(git_repo)["router"] is None
    assert docs_baseline.router_state(git_repo)["router_lines"] == 0
    write(git_repo, {"docs/AI_CONTEXT.md": "R\n"})
    assert docs_baseline.router_state(git_repo)["router"] == "docs/AI_CONTEXT.md"


def test_pointer_outside_or_missing_is_no_router(git_repo):  # noqa: F811
    (git_repo.parent / "x.md").write_text("outside\n")
    write(git_repo, {"CLAUDE.md": "@../x.md\n"})
    assert docs_baseline.router_state(git_repo)["router"] is None
    write(git_repo, {"CLAUDE.md": "@docs/gone.md\n"})
    assert docs_baseline.router_state(git_repo)["router"] is None


def test_conflicting_pointers(git_repo):  # noqa: F811
    write(git_repo, {"CLAUDE.md": "@a.md\n", "AGENTS.md": AGENTS_POINTER.format("b.md"), "a.md": "A\n", "b.md": "B\n"})
    state = docs_baseline.router_state(git_repo)
    assert state["router"] == "a.md" and state["router_conflict"] == ["a.md", "b.md"]


def test_inline_instruction_files(git_repo):  # noqa: F811
    write(git_repo, {"CLAUDE.md": "# Rules\nUse tabs.\n", "AGENTS.md": AGENTS_POINTER.format("a.md"), "a.md": "A\n"})
    assert docs_baseline.router_state(git_repo)["inline"] == ["CLAUDE.md"]


def test_placeholders_listed(git_repo):  # noqa: F811
    text = TEMPLATE
    for name in ("test", "lint", "typecheck"):
        text = text.replace("{{" + name + "}}", "Not configured")
    write(git_repo, {"docs/AI_CONTEXT.md": text})
    assert docs_baseline.router_state(git_repo)["router_placeholders"] == [
        "Describe the project here.", "Not configured", "Describe project conventions here."]


def test_doc_state_counts_lines(git_repo):  # noqa: F811
    write(git_repo, {"b.md": "1\n2\n3\n4\n5\n", "a.md": "1\n2\n3\n", "sub/CLAUDE.md": "x\n"})
    assert docs_baseline.doc_state(git_repo, ["b.md", "a.md"], ["a.md", "b.md", "sub/CLAUDE.md", "x.py"]) == [
        {"path": "a.md", "lines": 3}, {"path": "b.md", "lines": 5}, {"path": "sub/CLAUDE.md", "lines": 1}]


PARA = "Every change ships with an offline test; never call the network from a test or a hook, ever."


def test_repeated_paragraphs(git_repo):  # noqa: F811
    fenced = f"```\n{PARA}\n```\n"
    write(git_repo, {
        "AGENTS.md": f"# A\n\n{PARA}\n\n{fenced}\nshort and repeated\n\n| {PARA} |\n\n@{PARA}\n",
        "docs/agents/a.md": f"intro\n\n{PARA.replace(' ', '  ', 3)}\r\n\r\n{fenced}\nshort and repeated\n\n| {PARA} |\n"
                            f"\n@{PARA}\n"})
    found = docs_baseline.repeated(git_repo, ["AGENTS.md", "docs/agents/a.md"])
    assert found == [{"text": PARA[:120], "docs": ["AGENTS.md", "docs/agents/a.md"]}]


def test_packages_and_nested_contexts():
    universe = ["package.json", "web/package.json", "api/pyproject.toml", "api/AI_CONTEXT.md", "svc/App.csproj",
                "node_modules/x/package.json", ".venv/y/setup.py"]
    assert docs_baseline.packages(docs_baseline.readable(universe, {"ignore": []})) == [
        {"dir": "api", "manifest": "pyproject.toml", "context": True},
        {"dir": "svc", "manifest": "App.csproj", "context": False},
        {"dir": "web", "manifest": "package.json", "context": False}]


def test_readable_drops_env_vendored_and_ignored():
    assert docs_baseline.readable([".env.example", "a/.env", "node_modules/x/a.js", ".venv/b.py",
                                   ".github/workflows/ci.yml", "gen/x.py", "src/a.py"], {"ignore": ["gen/*"]}) == [
        ".github/workflows/ci.yml", "src/a.py"]


def test_commands_from_each_source(git_repo):  # noqa: F811
    files = {"package.json": '{"scripts": {"test": "jest"}}', "Makefile": ".PHONY: lint\nlint:\n\truff .\n",
             "pyproject.toml": "[tool.pytest.ini_options]\nx = 1\n[tool.ruff]\n",
             ".github/workflows/ci.yml": "jobs:\n  t:\n    steps:\n      - run: npm test\n"}
    write(git_repo, files)
    found = docs_baseline.commands(git_repo, sorted(files))
    assert sorted((c["source"], c["name"], c["command"]) for c in found) == [
        (".github/workflows/ci.yml", "run", "npm test"), ("Makefile", "lint", "make lint"),
        ("package.json", "test", "jest"), ("pyproject.toml", "pytest", "pytest"),
        ("pyproject.toml", "ruff", "ruff check .")]


def test_bad_manifests_are_skipped(git_repo):  # noqa: F811
    write(git_repo, {"package.json": "{not json", "a/package.json": '{"scripts": []}', "b/package.json": "[1]"})
    assert docs_baseline.commands(git_repo, ["a/package.json", "b/package.json", "package.json"]) == []


def test_layout_counts():
    universe = ["src/a.py", "src/b.py", "src/c.js", "docs/x.md", "README", "setup.py"]
    assert docs_baseline.layout(universe) == {
        "dirs": [{"dir": "src", "files": 3}, {"dir": "docs", "files": 1}],
        "extensions": [{"ext": ".py", "files": 3}, {"ext": ".js", "files": 1}, {"ext": ".md", "files": 1}]}


def test_vendored_instruction_docs_are_not_docs(git_repo):  # noqa: F811
    write(git_repo, {"AGENTS.md": "x\n", "vendor/x/AGENTS.md": "y\n", "node_modules/p/CLAUDE.md": "z\n",
                     ".claude/agents/a.md": "a\n"})
    universe = ["AGENTS.md", "vendor/x/AGENTS.md", "node_modules/p/CLAUDE.md", ".claude/agents/a.md"]
    paths = [d["path"] for d in docs_baseline.baseline(git_repo, universe, list(universe), {"ignore": []})["docs"]]
    assert paths == [".claude/agents/a.md", "AGENTS.md"]


def test_generated_agents_pointers_are_not_repeated(git_repo):  # noqa: F811
    write(git_repo, {"a/AGENTS.md": AGENTS_POINTER.format("../docs/AI_CONTEXT.md"),
                     "b/AGENTS.md": AGENTS_POINTER.format("../docs/AI_CONTEXT.md")})
    assert docs_baseline.repeated(git_repo, ["a/AGENTS.md", "b/AGENTS.md"]) == []


def test_fenced_only_paragraphs_never_repeat(git_repo):  # noqa: F811
    fenced = f"```\n{PARA}\n```\n"
    write(git_repo, {"a.md": fenced, "b.md": f"x\n\n{fenced}"})
    assert docs_baseline.repeated(git_repo, ["a.md", "b.md"]) == []


def test_not_configured_alone_is_no_placeholder(git_repo):  # noqa: F811
    write(git_repo, {"docs/AI_CONTEXT.md": "# P\n\nReal.\n\n- Test: pytest\n- Typecheck: Not configured\n"})
    assert docs_baseline.router_state(git_repo)["router_placeholders"] == []


def test_claude_md_imports_comments_and_bom_are_pointers(git_repo):  # noqa: F811
    write(git_repo, {"CLAUDE.md": "﻿@docs/AI_CONTEXT.md\n@docs/extra.md\n<!-- managed -->\n",
                     "docs/AI_CONTEXT.md": "R\n", "docs/extra.md": "E\n"})
    state = docs_baseline.router_state(git_repo)
    assert state["router"] == "docs/AI_CONTEXT.md" and state["inline"] == [] and state["router_conflict"] == []


def test_deeply_nested_package_json_is_skipped(git_repo):  # noqa: F811
    write(git_repo, {"package.json": "[" * 100000 + "]" * 100000})
    assert docs_baseline.commands(git_repo, ["package.json"]) == []


def test_tilde_fences_multiline_runs_and_more_build_dirs(git_repo):  # noqa: F811
    write(git_repo, {"a.md": f"~~~\n{PARA}\n~~~\n", "b.md": f"~~~\n{PARA}\n~~~\n",
                     ".github/workflows/ci.yml": "steps:\n  - run: |\n      make lint\n      make test\n  - run: echo ok\n"})
    assert docs_baseline.repeated(git_repo, ["a.md", "b.md"]) == []
    found = [c["command"] for c in docs_baseline.commands(git_repo, [".github/workflows/ci.yml"])]
    assert found == ["make lint", "make test", "echo ok"]
    assert docs_baseline.readable(["venv/x.py", "target/a.rs", "lib/site-packages/m.py", "src/a.py"], {}) == ["src/a.py"]


def test_env_router_target_is_never_read(git_repo, monkeypatch):  # noqa: F811
    write(git_repo, {"CLAUDE.md": "@.env\n", ".env": "SECRET=1\n"})
    asked = []
    real = docs_baseline._text
    monkeypatch.setattr(docs_baseline, "_text", lambda root, rel: asked.append(rel) or real(root, rel))
    assert docs_baseline.router_state(git_repo)["router"] is None and ".env" not in asked


def test_baseline_reads_each_doc_once(git_repo, monkeypatch):  # noqa: F811
    write(git_repo, {"AGENTS.md": f"{PARA}\n", "docs/agents/a.md": f"{PARA}\n"})
    asked = []
    real = docs_baseline._text
    monkeypatch.setattr(docs_baseline, "_text", lambda root, rel: asked.append(rel) or real(root, rel))
    docs = ["AGENTS.md", "docs/agents/a.md"]
    docs_baseline.baseline(git_repo, docs, docs, {"ignore": []})
    assert asked.count("docs/agents/a.md") == 1


def test_old_agents_pointer_still_names_the_router(git_repo):  # noqa: F811
    old = "Read and follow `x/C.md`: it holds all project instructions for every agent.\n"
    write(git_repo, {"AGENTS.md": old, "x/C.md": "R\n", "a/AGENTS.md": old.replace("x/", "../x/"),
                     "b/AGENTS.md": old.replace("x/", "../x/")})
    state = docs_baseline.router_state(git_repo)
    assert state["router"] == "x/C.md" and state["inline"] == []


def test_old_crlf_agents_pointer_is_a_pointer(git_repo):  # noqa: F811
    write(git_repo, {"AGENTS.md": "Read and follow `x/C.md`: it holds all project instructions for every agent.\r\n",
                     "x/C.md": "R\n"})
    state = docs_baseline.router_state(git_repo)
    assert state["router"] == "x/C.md" and state["inline"] == []
