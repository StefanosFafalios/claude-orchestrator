"""Text checks for the docs-sync command, the session docs step, setup and the shipped doc rules."""

import re

from conftest import ROOT

COMMAND = ROOT / "commands" / "docs-sync.md"
SKILL = ROOT / "skills" / "cost-aware-orchestration" / "SKILL.md"


def test_command_runs_the_report_then_the_docs_step():
    text = COMMAND.read_text()
    front = text.split("---\n", 2)[1]
    assert "description:" in front and "allowed-tools:" in front
    for needle in ('scripts/docs_check.py" report', "--since", ".claude/orchestrator/docs-sync/report.json",
                   "--role docs", "verified unchanged", "needs a human"):
        assert needle in text, needle


def test_session_docs_step_passes_the_report_path():
    step = re.search(r"^16\. .*?(?=^\S|\Z)", SKILL.read_text(), re.M | re.S).group(0)
    assert 'docs_check.py" report >' in step and "docs-report.json" in step


def test_setup_offers_the_docs_sync_config():
    text = (ROOT / "commands" / "setup.md").read_text()
    for needle in ("docs_sync", "stop_hook", '"report"', '"off"', "allow_missing", 'docs_check.py" report'):
        assert needle in text, needle


def doc_rules(path):
    section = re.search(r"^## Keeping docs current\n(.*?)(?=^## |\Z)", path.read_text(), re.M | re.S)
    assert section, path
    return [line for line in section.group(1).splitlines() if line.startswith("- ") or line.startswith("  ")]


def test_doc_rules_match():
    shipped = doc_rules(ROOT / "skills" / "cost-aware-orchestration" / "references" / "coding-standards.md")
    assert shipped and shipped == doc_rules(ROOT / "docs" / "AI_CONTEXT.md")
    assert doc_rules(ROOT / "templates" / "AI_CONTEXT.md.template") == shipped


def test_command_and_session_handle_every_step_status():
    text = COMMAND.read_text()
    assert "blocked" in text and "out of scope" in text and "$(" not in text
    step = re.search(r"^16\. .*?(?=^\S|\Z)", SKILL.read_text(), re.M | re.S).group(0)
    assert "mkdir -p" in step


def test_readme_doc_updates_mention_docs_agents():
    assert "docs/agents/" in (ROOT / "README.md").read_text().split("**Doc updates.**", 1)[1].split("\n\n", 1)[0]


def test_review_round_two_wording():
    step = re.search(r"^16\. .*?(?=^\S|\Z)", SKILL.read_text(), re.M | re.S).group(0)
    assert "never paste" in step and "rm -f" in step
    rules = (ROOT / "agents" / "doc-updater.md").read_text()
    assert "a dead path in any other doc" in rules
    text = COMMAND.read_text()
    assert "`failed`" in text and "date -u +%Y%m%d%H%M%S" in text and "starts with a letter or digit" in text


def test_scout_lists_matching_rules():
    text = (ROOT / "agents" / "scout.md").read_text().split("## Reporting")[0]
    for needle in ("docs/agents/rules/", "paths:", "AI_CONTEXT.md"):
        assert needle in text, needle


def test_setup_runs_agent_files():
    text = (ROOT / "commands" / "setup.md").read_text()
    for needle in ('scripts/agent_files.py"', "--apply", ".agents/skills", ".codex/agents"):
        assert needle in text, needle


def test_setup_offers_the_router_split():
    text = (ROOT / "commands" / "setup.md").read_text()
    for needle in ("150 lines", "uncommitted", "docs/agents/rules/", "paths:", "without rewording",
                   'agent_files.py"', 'docs_check.py" report', "## Working routine"):
        assert needle in text, needle


def test_scout_returns_the_recipe_and_doc_updater_keeps_read_lines():
    scout = (ROOT / "agents" / "scout.md").read_text()
    assert "docs/agents/change-recipes.md" in scout and "checklist" in scout
    assert "`Read:`" in (ROOT / "agents" / "doc-updater.md").read_text()


def test_setup_split_is_undoable_and_says_to_rerun():
    text = (ROOT / "commands" / "setup.md").read_text()
    for needle in ("git status --porcelain", "git clean -fd docs/agents .claude/rules", "rerun"):
        assert needle in text, needle


def test_setup_scope_and_undo_cover_the_split():
    text = (ROOT / "commands" / "setup.md").read_text()
    scope = text.split("---\n", 2)[2].strip().split("\n\n", 1)[0]
    for folder in ("`docs/agents/`", "`.agents/`", "`.codex/`"):
        assert folder in scope, folder
    assert "git checkout -- <file> docs/agents .claude/rules && git clean -fd docs/agents .claude/rules" in text


COVERAGE = ROOT / "commands" / "docs-coverage.md"


def test_coverage_command_keeps_its_steps():
    text = COVERAGE.read_text()
    front = text.split("---\n", 2)[1]
    assert "description:" in front and "allowed-tools:" in front and "argument-hint:" in front
    for needle in ('scripts/docs_check.py" coverage', ".claude/orchestrator/docs-sync/coverage.json",
                   "--role scout", "3 or more", "change-recipes.md", "candidates", "Nothing is written",
                   "a row in an existing table", "Read when", "nested `AI_CONTEXT.md`", "--role docs",
                   "--role implementation", "Written from", "## Doc ownership", "allow_missing", "Read:",
                   "dead paths", "revert", "rejected", "/smart-task"):
        assert needle in text, needle


def test_smart_task_never_runs_the_audit():
    assert "docs-coverage" not in (ROOT / "workflows" / "smart-task.js").read_text()


def test_routines_and_release_recipe_suggest_the_audit():
    for path in ("docs/AI_CONTEXT.md", "templates/AI_CONTEXT.md.template", "docs/agents/change-recipes.md",
                 "README.md"):
        assert "/cost-aware-orchestrator:docs-coverage" in (ROOT / path).read_text(), path
    assert "coverage_hint" in (ROOT / "commands" / "setup.md").read_text()
    assert "coverage_hint" in (ROOT / "README.md").read_text()


def test_coverage_command_has_a_baseline_mode():
    text = COVERAGE.read_text()
    assert "--baseline" in text.split("---\n", 2)[1]
    for needle in ("coverage --baseline", "structure summary", ".env", "run `/cost-aware-orchestrator:setup` first",
                   "router_placeholders", "two or more components", "3 or more", "enforced by tooling",
                   "only what differs", "Enhance", "150 lines", "repeated", "never drops a fact",
                   "git status --porcelain", "Outside git", "steps 4 to 8"):
        assert needle in text, needle


def test_setup_offers_the_baseline():
    text = (ROOT / "commands" / "setup.md").read_text()
    assert "docs-coverage --baseline" in text and "placeholders" in text and "git status --porcelain" in text


def test_template_routine_names_the_baseline():
    assert "docs-coverage --baseline" in (ROOT / "templates" / "AI_CONTEXT.md.template").read_text()


def test_baseline_steps_are_safe_to_copy():
    mode = COVERAGE.read_text().split("## Baseline mode", 1)[1]
    assert 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/docs_check.py" coverage --baseline' in mode
    addition = mode.split("appended inside its quotes:", 1)[1].split("\n3.", 1)[0]
    assert "`" not in addition and '"' not in addition  # it goes inside --brief "..."
    assert "before the first write" in mode


def test_baseline_text_covers_its_limits():
    mode = COVERAGE.read_text().split("## Baseline mode", 1)[1]
    assert "instead of step 4's rule for a new doc" in mode and "standalone prompt" in mode
    setup = (ROOT / "commands" / "setup.md").read_text()
    assert "just created or changed the router" in setup
    for path in ("README.md", "docs/agents/architecture.md"):
        assert ".env.example" in (ROOT / path).read_text(), path


def test_setup_applies_upgrade_actions():
    text = (ROOT / "commands" / "setup.md").read_text()
    assert "explicit_only" in text and "rerun on a project set up by an earlier release" in text


def test_router_maps_the_shared_agent_files():
    template = (ROOT / "templates" / "AI_CONTEXT.md.template").read_text()
    section = template.split("## Agent files", 1)[1].split("\n## ", 1)[0]
    for where in ("docs/agents/rules/", ".agents/skills/", ".claude/agents/", ".codex/agents/"):
        assert where in section, where
    setup = (ROOT / "commands" / "setup.md").read_text()
    assert "`## Agent files`" in setup
