"""Offline tests for the context status line segment and the command setup builds around it."""
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "context_status.py"
USED = {"model": {"display_name": "Opus 5.6"}, "context_window": {"used_percentage": 14}}


@pytest.mark.parametrize("data, expected", [
    (USED, "Opus 5.6 | context 14% used\n"),
    ({**USED, "context_window": {"used_percentage": 0}}, "Opus 5.6 | context 0% used\n"),
    ({**USED, "context_window": {"used_percentage": 13.6}}, "Opus 5.6 | context 14% used\n"),
    ({"context_window": {"used_percentage": 14}}, "context 14% used\n"),
    ({**USED, "model": None}, "context 14% used\n"),
    ({**USED, "context_window": {"used_percentage": None}}, ""),
    ({**USED, "context_window": {"used_percentage": "14"}}, ""),
    ({**USED, "context_window": None}, ""),
    ({"model": {"display_name": "Opus 5.6"}}, ""),
    ([], ""),
    ("not json", ""),
])
def test_segment(data, expected):
    text = data if isinstance(data, str) else json.dumps(data)
    result = subprocess.run([sys.executable, str(SCRIPT)], input=text, text=True, capture_output=True)
    assert (result.returncode, result.stdout, result.stderr) == (0, expected, "")


def status_line(tmp_path, existing, data=USED, installed=("0.9.0", "0.28.0")):
    """Run the command from commands/setup.md; only the newest installed version has the scripts."""
    command = re.search(r"^ *`(input=.*context_status\.py.*)`$", (ROOT / "commands" / "setup.md").read_text(), re.M).group(1)
    cache = tmp_path / "plugin cache"
    for version in installed:
        (cache / version / "scripts").mkdir(parents=True)
    if installed:
        for name in ("context_status.py", "codex_status.py"):
            shutil.copy(ROOT / "scripts" / name, cache / installed[-1] / "scripts")
    command = command.replace("<absolute plugin cache directory>", str(cache))
    if existing:
        command = command.replace("<existing command>", existing)
    else:
        command = command.replace("output=$(printf '%s' \"$input\" | <existing command>)", "output=''")
    assert "<" not in command.replace("2>", "")
    (tmp_path / ".claude").mkdir()
    text = json.dumps({**data, "cwd": str(tmp_path)})
    result = subprocess.run(["sh", "-c", command], input=text, text=True, capture_output=True, cwd=tmp_path,
                            env={**os.environ, "HOME": str(tmp_path)})
    assert (result.returncode, result.stderr) == (0, "")
    assert (tmp_path / ".claude" / "statusline-input.json").read_text() == text
    return result.stdout


def codex_running(home):
    directory = home / ".codex" / "sessions" / datetime.date.today().strftime("%Y/%m/%d")
    directory.mkdir(parents=True)
    lines = [{"type": "turn_context", "payload": {"cwd": str(home)}},
             {"type": "event_msg", "payload": {"type": "task_started"}}]
    (directory / "rollout-test.jsonl").write_text("\n".join(json.dumps(line) for line in lines) + "\n")


def test_setup_command_alone_and_after_an_existing_command(tmp_path):
    (tmp_path / "a").mkdir()
    assert status_line(tmp_path / "a", None) == "Opus 5.6 | context 14% used"
    (tmp_path / "b").mkdir()
    assert status_line(tmp_path / "b", "echo mine") == "mine | Opus 5.6 | context 14% used"


def test_setup_command_takes_an_existing_command_that_ends_in_a_comment(tmp_path):
    assert status_line(tmp_path, "echo mine # note\n") == "mine | Opus 5.6 | context 14% used"


def test_setup_command_joins_codex_activity(tmp_path):
    codex_running(tmp_path)
    assert status_line(tmp_path, "echo mine") == "mine | Opus 5.6 | context 14% used | Codex ▸ thinking"


def test_setup_command_keeps_the_rest_without_context_data(tmp_path):
    assert status_line(tmp_path, "echo mine", {"context_window": None}) == "mine"


def test_setup_command_prints_only_the_existing_output_without_the_plugin(tmp_path):
    # A project file at the same relative path must not run in the plugin's place.
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "context_status.py").write_text("print('project file')")
    assert status_line(tmp_path, "echo mine", installed=()) == "mine"


def test_setup_never_duplicates_the_segment():
    text = " ".join((ROOT / "commands" / "setup.md").read_text().split())
    assert "do not ask about it again, and keep it in the rebuilt command, once" in text
    assert "neither installed nor accepted now" in text and "do not add the save step again" in text
    assert "already shows context usage" in text and "in every engine setup" in text
