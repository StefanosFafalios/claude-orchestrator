"""agent_files.py: share rules, skills, commands and agents between Claude and Codex."""

import os

import agent_files


def _write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _actions(root):
    return [(a["kind"], a["action"], a["target"]) for a in agent_files.plan(root)]


def _apply(root):
    return agent_files.apply(root, agent_files.plan(root))


def test_rule_link_and_move(tmp_path):
    _write(tmp_path, "docs/agents/rules/a.md", "A\n")
    _write(tmp_path, ".claude/rules/b.md", "B\n")
    assert _actions(tmp_path) == [("rule", "link", ".claude/rules/a.md"), ("rule", "move", "docs/agents/rules/b.md")]
    assert all(r["ok"] for r in _apply(tmp_path))
    for name in ("a.md", "b.md"):
        link = tmp_path / ".claude/rules" / name
        assert link.is_symlink() and os.readlink(link) == f"../../docs/agents/rules/{name}"
    assert (tmp_path / ".claude/rules/b.md").read_text() == "B\n"
    assert agent_files.plan(tmp_path) == []


def test_skill_move_adds_name(tmp_path):
    _write(tmp_path, ".claude/skills/s/SKILL.md", "---\ndescription: does s\n---\nbody\n")
    _apply(tmp_path)
    text = (tmp_path / ".agents/skills/s/SKILL.md").read_text()
    assert text.startswith("---\nname: s\ndescription: does s\n---\n") and text.endswith("body\n")
    assert os.readlink(tmp_path / ".claude/skills/s") == "../../.agents/skills/s"
    assert agent_files.plan(tmp_path) == []


def test_existing_shared_skill_is_linked_and_named(tmp_path):
    _write(tmp_path, ".agents/skills/k/SKILL.md", "---\ndescription: k\n---\nbody\n")
    assert {a[1] for a in _actions(tmp_path)} == {"link", "add_name"}
    _apply(tmp_path)
    assert "name: k" in (tmp_path / ".agents/skills/k/SKILL.md").read_text()
    assert agent_files.plan(tmp_path) == []


def test_command_converts_to_skill(tmp_path):
    _write(tmp_path, ".claude/commands/c.md", "---\ndescription: run c\n---\nRun $ARGUMENTS\n")
    plan = agent_files.plan(tmp_path)
    assert [a["action"] for a in plan if a["kind"] == "command"] == ["convert", "warn"]
    assert "$ARGUMENTS" in [a for a in plan if a["action"] == "warn"][0]["reason"]
    assert all(r["ok"] for r in agent_files.apply(tmp_path, plan))
    assert not (tmp_path / ".claude/commands/c.md").exists()
    text = (tmp_path / ".agents/skills/c/SKILL.md").read_text()
    assert "name: c" in text and "Run $ARGUMENTS" in text
    assert (tmp_path / ".claude/skills/c").is_symlink()
    assert agent_files.plan(tmp_path) == []


def test_interrupted_convert_resumes(tmp_path):
    command = _write(tmp_path, ".claude/commands/c.md", "---\ndescription: run c\n---\nRun it\n")
    _write(tmp_path, ".agents/skills/c/SKILL.md", agent_files.as_skill("c", command.read_text()))
    assert ("command", "convert", ".agents/skills/c/SKILL.md") in _actions(tmp_path)
    _apply(tmp_path)
    assert not command.exists() and (tmp_path / ".claude/skills/c").is_symlink()
    assert agent_files.plan(tmp_path) == []


def test_conflicts_are_untouched(tmp_path):
    _write(tmp_path, "docs/agents/rules/same.md", "shared\n")
    _write(tmp_path, ".claude/rules/same.md", "claude\n")
    (tmp_path / ".claude/rules/foreign.md").symlink_to("/etc/hostname")
    _write(tmp_path, ".claude/commands/sub/x.md", "nested\n")
    _write(tmp_path, ".claude/commands/k.md", "cmd\n")
    _write(tmp_path, ".claude/skills/k/SKILL.md", "---\nname: k\ndescription: k\n---\n")
    before = {p: p.read_text() for p in tmp_path.rglob("*") if p.is_file() and not p.is_symlink()}
    plan = agent_files.plan(tmp_path)
    conflicts = {a["source"] for a in plan if a["action"] == "conflict"}
    assert {".claude/rules/same.md", ".claude/rules/foreign.md", ".claude/commands/sub/x.md",
            ".claude/commands/k.md"} <= conflicts
    agent_files.apply(tmp_path, [a for a in plan if a["action"] == "conflict"])
    assert {p: p.read_text() for p in before} == before
    assert os.readlink(tmp_path / ".claude/rules/foreign.md") == "/etc/hostname"


def test_stale_link_removed(tmp_path):
    (tmp_path / ".claude/rules").mkdir(parents=True)
    (tmp_path / ".claude/rules/gone.md").symlink_to("../../docs/agents/rules/gone.md")
    assert _actions(tmp_path) == [("rule", "remove", ".claude/rules/gone.md")]
    _apply(tmp_path)
    assert not os.path.lexists(tmp_path / ".claude/rules/gone.md")


def test_symlink_failure_continues(tmp_path, monkeypatch):
    _write(tmp_path, "docs/agents/rules/a.md", "A\n")
    _write(tmp_path, ".claude/skills/s/SKILL.md", "---\nname: s\ndescription: s\n---\n")

    def refuse(*_args, **_kw):
        raise OSError("symlinks not supported")

    monkeypatch.setattr(os, "symlink", refuse)
    results = _apply(tmp_path)
    assert [r["ok"] for r in results if r["action"] == "link"] == [False]
    assert "symlinks not supported" in [r for r in results if r["action"] == "link"][0]["error"]
    assert (tmp_path / ".agents/skills/s/SKILL.md").exists()


def test_cli_dry_run_changes_nothing(tmp_path, capsys):
    _write(tmp_path, "docs/agents/rules/a.md", "A\n")
    assert agent_files.main(["--root", str(tmp_path)]) == 0
    assert "link rule docs/agents/rules/a.md -> .claude/rules/a.md" in capsys.readouterr().out
    assert not os.path.lexists(tmp_path / ".claude/rules/a.md")
    assert agent_files.main(["--root", str(tmp_path / "missing")]) == 2


AGENT = "---\nname: r\ndescription: Reviews\neffort: high\nmodel: sonnet\n---\nBe terse.\n"


def _toml(text):
    try:
        import tomllib
    except ImportError:  # Python before 3.11
        tomllib = __import__("pytest").importorskip("tomli")
    return tomllib.loads(text)


def test_agent_toml_generated(tmp_path):
    _write(tmp_path, ".claude/agents/r.md", AGENT)
    assert ("agent", "generate", ".codex/agents/r.toml") in _actions(tmp_path)
    _apply(tmp_path)
    text = (tmp_path / ".codex/agents/r.toml").read_text()
    assert text.split("\n")[0] == "# Generated from .claude/agents/r.md by agent_files.py; edit that file."
    assert _toml(text) == {"name": "r", "description": "Reviews", "model_reasoning_effort": "high",
                           "developer_instructions": "Be terse.\n"}
    assert agent_files.plan(tmp_path) == []


def test_generated_toml_parses():
    text = agent_files.codex_agent(".claude/agents/q.md",
                                   '---\nname: q\ndescription: a "q" \\ b\n---\nsay """ and\ttab\n')
    assert _toml(text)["description"] == 'a "q" \\ b'
    assert _toml(text)["developer_instructions"] == 'say """ and\ttab\n'
    assert agent_files.codex_agent(".claude/agents/q.md", "---\nname: q\n---\nbody\n") is None


def test_hand_written_toml_is_a_conflict(tmp_path):
    _write(tmp_path, ".claude/agents/r.md", AGENT)
    _write(tmp_path, ".codex/agents/r.toml", 'name = "mine"\n')
    assert ("agent", "conflict", ".codex/agents/r.toml") in _actions(tmp_path)
    _apply(tmp_path)
    assert (tmp_path / ".codex/agents/r.toml").read_text() == 'name = "mine"\n'


def test_orphan_toml_removed(tmp_path):
    _write(tmp_path, ".claude/agents/r.md", AGENT)
    _apply(tmp_path)
    (tmp_path / ".claude/agents/r.md").unlink()
    assert _actions(tmp_path) == [("agent", "remove", ".codex/agents/r.toml")]
    _apply(tmp_path)
    assert not (tmp_path / ".codex/agents/r.toml").exists()


def test_stale_mirrors(tmp_path):
    assert agent_files.stale_mirrors(tmp_path) == []
    _write(tmp_path, ".claude/agents/r.md", AGENT)
    assert agent_files.stale_mirrors(tmp_path) == []  # nothing generated yet: the project has not opted in
    _apply(tmp_path)
    assert agent_files.stale_mirrors(tmp_path) == []
    _write(tmp_path, ".claude/agents/r.md", AGENT.replace("Be terse.", "Be brief."))
    _write(tmp_path, ".claude/agents/n.md", "---\nname: n\ndescription: N\n---\nx\n")
    assert agent_files.stale_mirrors(tmp_path) == [
        {"source": ".claude/agents/n.md", "target": ".codex/agents/n.toml"},
        {"source": ".claude/agents/r.md", "target": ".codex/agents/r.toml"}]


def test_symlinked_managed_dir_is_a_conflict(tmp_path):
    shared = tmp_path / "shared"
    _write(shared, "s/SKILL.md", "---\nname: s\ndescription: s\n---\n")
    root = tmp_path / "root"
    (root / ".claude").mkdir(parents=True)
    (root / ".claude/skills").symlink_to(shared)
    plan = agent_files.plan(root)
    assert [(a["action"], a["source"]) for a in plan] == [("conflict", ".claude/skills")]
    agent_files.apply(root, plan)
    assert (shared / "s/SKILL.md").is_file() and not (shared / "s").is_symlink()


def test_unreadable_files_warn_instead_of_crashing(tmp_path):
    (tmp_path / ".claude/agents").mkdir(parents=True)
    (tmp_path / ".claude/agents/bad.md").write_bytes(b"\xff\xfe bad")
    (tmp_path / ".claude/commands").mkdir(parents=True)
    (tmp_path / ".claude/commands/bad.md").write_bytes(b"\xff\xfe bad")
    warned = {a["source"] for a in agent_files.plan(tmp_path) if a["action"] == "warn"}
    assert warned == {".claude/agents/bad.md", ".claude/commands/bad.md"}
    assert agent_files.stale_mirrors(tmp_path) == []


def test_mkdir_failure_continues(tmp_path):
    _write(tmp_path, "docs/agents/rules/a.md", "A\n")
    _write(tmp_path, ".claude/skills/s/SKILL.md", "---\nname: s\ndescription: s\n---\n")
    (tmp_path / ".claude/rules").write_text("a file where the folder should be\n")
    results = _apply(tmp_path)
    assert [r["ok"] for r in results if r["action"] == "link"] == [False]
    assert (tmp_path / ".agents/skills/s/SKILL.md").is_file()


def test_kind_filter_limits_the_plan(tmp_path, capsys):
    _write(tmp_path, "docs/agents/rules/a.md", "A\n")
    _write(tmp_path, ".claude/agents/r.md", AGENT)
    assert [a["kind"] for a in agent_files.plan(tmp_path, kinds={"agent"})] == ["agent"]
    assert agent_files.main(["--root", str(tmp_path), "--apply", "--kind", "agent"]) == 0
    assert (tmp_path / ".codex/agents/r.toml").exists() and not os.path.lexists(tmp_path / ".claude/rules/a.md")


def test_linked_parent_folder_is_a_conflict(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    root = tmp_path / "root"
    _write(root, "docs/agents/rules/a.md", "A\n")
    (root / ".claude").symlink_to(shared)
    plan = agent_files.plan(root)
    assert ("conflict", ".claude/rules") in [(a["action"], a["source"]) for a in plan]
    agent_files.apply(root, plan)
    assert list(shared.iterdir()) == []


def test_block_scalar_descriptions():
    folded = agent_files.codex_agent(".claude/agents/q.md", "---\nname: q\ndescription: >-\n  one\n  two\neffort: low\n---\nb\n")
    literal = agent_files.codex_agent(".claude/agents/q.md", "---\nname: q\ndescription: |\n  one\n  two\n---\nb\n")
    assert _toml(folded)["description"] == "one two" and _toml(folded)["model_reasoning_effort"] == "low"
    assert _toml(literal)["description"] == "one\ntwo"
    assert agent_files.codex_agent(".claude/agents/q.md", "---\nname: q\ndescription: |\n---\nb\n") is None


def test_tools_limits_carry_over():
    def agent(tools):
        return _toml(agent_files.codex_agent(".claude/agents/q.md", f"---\nname: q\ndescription: d\n{tools}---\nBody.\n"))
    for read_only in ("tools: Read, Grep, Glob\n", "tools:\n  - Read\n  - Bash\n", "tools:\n- Read\n- Grep\n",
                      "tools: [Read, \"Bash(git log:*)\"]\n"):
        out = agent(read_only)
        assert "features" not in out, read_only  # Codex reads files through its shell: never turn it off
        assert out["developer_instructions"].startswith("Body.\n") and "Read-only" in out["developer_instructions"], read_only
    for full in (agent(""), agent("tools: Read, Edit, Bash\n"), agent("tools: Read, Write(src/**)\n")):
        assert full["developer_instructions"] == "Body.\n"


def test_stale_mirrors_skips_targets_newer_than_their_source(tmp_path, monkeypatch):
    _write(tmp_path, ".claude/agents/r.md", AGENT)
    _apply(tmp_path)
    source, target = tmp_path / ".claude/agents/r.md", tmp_path / ".codex/agents/r.toml"
    os.utime(source, ns=(1, 1))
    calls = []
    real = agent_files.codex_agent
    monkeypatch.setattr(agent_files, "codex_agent", lambda *a: calls.append(a) or real(*a))
    assert agent_files.stale_mirrors(tmp_path) == [] and calls == []
    source.write_text(AGENT.replace("Be terse.", "Be brief."))
    os.utime(target, ns=(1, 1))
    assert len(agent_files.stale_mirrors(tmp_path)) == 1 and len(calls) == 1


def test_converted_command_is_explicit_only(tmp_path):
    _write(tmp_path, ".claude/commands/c.md", "---\ndescription: run c\n---\nRun it\n")
    _apply(tmp_path)
    policy = (tmp_path / ".agents/skills/c/agents/openai.yaml").read_text()
    assert "policy:\n  allow_implicit_invocation: false\n" in policy
    assert agent_files.plan(tmp_path) == []


def test_lost_description_removes_generated_toml(tmp_path):
    _write(tmp_path, ".claude/agents/r.md", AGENT)
    _apply(tmp_path)
    _write(tmp_path, ".claude/agents/r.md", "---\nname: r\n---\nBe terse.\n")
    assert ("agent", "remove", ".codex/agents/r.toml") in _actions(tmp_path)
    assert agent_files.stale_mirrors(tmp_path) == [{"source": ".claude/agents/r.md", "target": ".codex/agents/r.toml"}]
    _apply(tmp_path)
    assert not (tmp_path / ".codex/agents/r.toml").exists()


def test_del_is_escaped_in_toml():
    text = agent_files.codex_agent(".claude/agents/q.md", "---\nname: q\ndescription: a\x7fb\n---\nc\x7fd\n")
    assert "\x7f" not in text
    assert _toml(text)["description"] == "a\x7fb" and _toml(text)["developer_instructions"] == "c\x7fd\n"


def test_stale_mirrors_reads_no_source_before_anything_is_generated(tmp_path, monkeypatch):
    _write(tmp_path, ".claude/agents/r.md", AGENT)
    monkeypatch.setattr(agent_files, "codex_agent", lambda *a: (_ for _ in ()).throw(AssertionError("read")))
    assert agent_files.stale_mirrors(tmp_path) == []


def test_agent_kind_plans_only_agents(tmp_path, monkeypatch):
    _write(tmp_path, ".claude/agents/r.md", AGENT)
    _write(tmp_path, ".claude/commands/c.md", "---\ndescription: c\n---\nc\n")
    monkeypatch.setattr(agent_files, "_linked", lambda *a: (_ for _ in ()).throw(AssertionError("planned")))
    monkeypatch.setattr(agent_files, "_read", lambda p: AGENT if p.suffix == ".md" and "agents" in p.parts else
                        (_ for _ in ()).throw(AssertionError(f"read {p}")))
    assert [a["action"] for a in agent_files.plan(tmp_path, kinds={"agent"})] == ["generate"]


def test_hidden_files_are_not_conflicts(tmp_path):
    for rel in (".claude/rules/.DS_Store", ".claude/skills/.DS_Store", ".agents/skills/.DS_Store",
                "docs/agents/rules/.DS_Store", ".claude/rules/a.md.tmp", ".codex/agents/r.toml.tmp"):
        _write(tmp_path, rel, "x")
    assert agent_files.plan(tmp_path) == []


def test_prices_are_not_claude_only_syntax(tmp_path):
    _write(tmp_path, ".claude/commands/c.md", "---\ndescription: c\n---\nCosts $1.19 or $2,000; pass $1.\n")
    warns = [a["reason"] for a in agent_files.plan(tmp_path) if a["action"] == "warn"]
    assert warns == ["uses Claude-only syntax ($1); check it under Codex"]


def test_block_scalars_keep_indentation_and_paragraphs():
    def desc(block):
        return _toml(agent_files.codex_agent(".claude/agents/q.md", f"---\nname: q\ndescription: {block}\nmodel: x\n---\nb\n"))["description"]
    assert desc("|\n  a\n    b\n\n  c") == "a\n  b\n\nc"
    assert desc(">-\n  a\n  b\n\n  c") == "a b\nc"


def test_empty_tools_list_is_read_only():
    out = agent_files.codex_agent(".claude/agents/q.md", "---\nname: q\ndescription: d\ntools: []\n---\nBody.\n")
    assert "Read-only" in _toml(out)["developer_instructions"]


def test_convert_keeps_a_hand_written_codex_policy(tmp_path):
    command = _write(tmp_path, ".claude/commands/c.md", "---\ndescription: run c\n---\nRun it\n")
    _write(tmp_path, ".agents/skills/c/SKILL.md", agent_files.as_skill("c", command.read_text()))
    _write(tmp_path, ".agents/skills/c/agents/openai.yaml", "interface:\n  display_name: C\n")
    _apply(tmp_path)
    assert (tmp_path / ".agents/skills/c/agents/openai.yaml").read_text() == "interface:\n  display_name: C\n"


def _git(root, *args):
    import subprocess
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t"})


def _old_conversion(root):
    """A command converted by a release before 0.24.2: its skill exists, the command was deleted, no policy."""
    _git(root, "init", "-q")
    _write(root, ".claude/commands/c.md", "---\ndescription: run c\n---\nRun it\n")
    _write(root, ".agents/skills/own/SKILL.md", "---\nname: own\ndescription: mine\n---\nx\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "a")
    _write(root, ".agents/skills/c/SKILL.md", "---\nname: c\ndescription: run c\n---\nRun it\n")
    (root / ".claude/commands/c.md").unlink()
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "b")


def test_old_conversions_get_the_explicit_only_policy(tmp_path):
    _old_conversion(tmp_path)
    assert [a for a in _actions(tmp_path) if a[1] == "explicit_only"] == [
        ("command", "explicit_only", ".agents/skills/c/agents/openai.yaml")]
    _apply(tmp_path)
    assert (tmp_path / ".agents/skills/c/agents/openai.yaml").read_text() == agent_files.EXPLICIT_ONLY
    assert not (tmp_path / ".agents/skills/own/agents").exists()
    assert not [a for a in _actions(tmp_path) if a[1] == "explicit_only"]


def test_old_conversion_keeps_a_hand_written_policy_and_needs_git(tmp_path):
    _old_conversion(tmp_path)
    _write(tmp_path, ".agents/skills/c/agents/openai.yaml", "interface:\n  display_name: C\n")
    assert not [a for a in _actions(tmp_path) if a[1] == "explicit_only"]
    plain = tmp_path / "plain"
    _write(plain, ".agents/skills/c/SKILL.md", "---\nname: c\ndescription: run c\n---\nRun it\n")
    assert not [a for a in _actions(plain) if a[1] == "explicit_only"]


def test_hand_deleted_command_and_later_skill_is_no_conversion(tmp_path):
    _git(tmp_path, "init", "-q")
    _write(tmp_path, ".claude/commands/d.md", "---\ndescription: d\n---\nd\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "a")
    (tmp_path / ".claude/commands/d.md").unlink()
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "b")
    _write(tmp_path, ".agents/skills/d/SKILL.md", "---\nname: d\ndescription: mine\n---\nx\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "c")
    assert not [a for a in _actions(tmp_path) if a[1] == "explicit_only"]


def test_linked_or_non_ascii_old_conversions(tmp_path):
    _old_conversion(tmp_path)
    shared = tmp_path.parent / (tmp_path.name + "-shared")
    (tmp_path / ".agents/skills/c").rename(shared)
    (tmp_path / ".agents/skills/c").symlink_to(shared)
    assert not [a for a in _actions(tmp_path) if a[1] == "explicit_only"]
    (tmp_path / ".agents/skills/c").unlink()
    _write(tmp_path, ".claude/commands/café.md", "---\ndescription: c\n---\nc\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "c")
    _write(tmp_path, ".agents/skills/café/SKILL.md", "---\nname: café\ndescription: c\n---\nc\n")
    (tmp_path / ".claude/commands/café.md").unlink()
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "d")
    assert ("command", "explicit_only", ".agents/skills/café/agents/openai.yaml") in _actions(tmp_path)
