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
