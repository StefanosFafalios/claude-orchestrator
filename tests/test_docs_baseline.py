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
