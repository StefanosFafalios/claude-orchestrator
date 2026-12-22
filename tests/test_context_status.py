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
USED = {"model": {"display_name": "Opus 5.6"}, "workspace": {"current_dir": "/work/my-project"},
        "context_window": {"used_percentage": 14}}
NAMES = "\x1b[2mOpus 5.6\x1b[0m │ \x1b[2mmy-project\x1b[0m"
BAR = "\x1b[32m█░░░░░░░░░ 14%\x1b[0m"
SEGMENT = f"{NAMES} {BAR}"


def used(value):
    return {**USED, "context_window": {"used_percentage": value}}


@pytest.mark.parametrize("data, expected", [
    (USED, SEGMENT),
    (used(0), f"{NAMES} \x1b[32m░░░░░░░░░░ 0%\x1b[0m"),
    (used(49.4), f"{NAMES} \x1b[32m████░░░░░░ 49%\x1b[0m"),
    (used(50), f"{NAMES} \x1b[33m█████░░░░░ 50%\x1b[0m"),
    (used(65), f"{NAMES} \x1b[38;5;208m██████░░░░ 65%\x1b[0m"),
    (used(80), f"{NAMES} \x1b[5;31m💀 ████████░░ 80%\x1b[0m"),
    (used(120), f"{NAMES} \x1b[5;31m💀 ██████████ 100%\x1b[0m"),
    ({"context_window": {"used_percentage": 14}}, BAR),
    ({**USED, "model": None, "workspace": None}, BAR),
    ({**USED, "model": "Opus 5.6", "workspace": {"current_dir": 5}}, BAR),
    ({**USED, "workspace": {"current_dir": "/work/my-\x1b\nproject"}}, SEGMENT),
    (used(float("inf")), NAMES),
    (used(None), NAMES),
    (used("14"), NAMES),
    ({**USED, "context_window": None}, NAMES),
    ({}, ""),
    ([], ""),
    ("not json", ""),
])
def test_segment(data, expected):
    text = data if isinstance(data, str) else json.dumps(data)
    result = subprocess.run([sys.executable, str(SCRIPT)], input=text, text=True, capture_output=True)
    assert (result.returncode, result.stdout.strip("\n"), result.stderr) == (0, expected, "")


def test_segment_prints_the_bar_on_a_terminal_that_is_not_utf8():
    result = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(USED).encode(), capture_output=True,
                            env={**os.environ, "PYTHONIOENCODING": "cp1252"})
    assert result.stdout.decode("utf-8").strip() == SEGMENT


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
    text = json.dumps({**data, "workspace": {"current_dir": str(tmp_path / "my-project")}})
    result = subprocess.run(["sh", "-c", command], input=text, text=True, capture_output=True, cwd=tmp_path,
                            env={**os.environ, "HOME": str(tmp_path)})
    assert (result.returncode, result.stderr) == (0, "")
    assert (tmp_path / ".claude" / "statusline-input.json").read_text() == text
    return result.stdout


def codex_running(home):
    directory = home / ".codex" / "sessions" / datetime.date.today().strftime("%Y/%m/%d")
    directory.mkdir(parents=True)
    lines = [{"type": "turn_context", "payload": {"cwd": str(home / "my-project")}},
             {"type": "event_msg", "payload": {"type": "task_started"}}]
    (directory / "rollout-test.jsonl").write_text("\n".join(json.dumps(line) for line in lines) + "\n")


def test_setup_command_alone_and_after_an_existing_command(tmp_path):
    (tmp_path / "a").mkdir()
    assert status_line(tmp_path / "a", None) == SEGMENT
    (tmp_path / "b").mkdir()
    assert status_line(tmp_path / "b", "echo mine") == f"mine | {SEGMENT}"


def test_setup_command_takes_an_existing_command_that_ends_in_a_comment(tmp_path):
    assert status_line(tmp_path, "echo mine # note\n") == f"mine | {SEGMENT}"


def test_setup_command_joins_codex_activity(tmp_path):
    codex_running(tmp_path)
    assert status_line(tmp_path, "echo mine") == f"mine | {SEGMENT} | Codex ▸ thinking"


def test_setup_command_keeps_the_rest_without_context_data(tmp_path):
    assert status_line(tmp_path, "echo mine", {"context_window": None}) == "mine | \x1b[2mmy-project\x1b[0m"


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
