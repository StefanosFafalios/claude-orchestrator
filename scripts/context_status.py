#!/usr/bin/env python3
"""Show the model, folder and a colored context usage bar in the Claude Code status line."""
from __future__ import annotations

import json
import os
import sys


def meter(used):
    """Ten blocks: green, then yellow from 50%, orange from 65%, blinking red from 80%."""
    used = max(0, min(100, round(used)))
    color, mark = (("32", "") if used < 50 else ("33", "") if used < 65 else
                   ("38;5;208", "") if used < 80 else ("5;31", "💀 "))
    filled = used // 10
    return f" \x1b[{color}m{mark}{'█' * filled}{'░' * (10 - filled)} {used}%\x1b[0m"


def text_at(data, key, field):
    """The printable text at data[key][field]: a folder name may hold terminal escape codes."""
    value = data.get(key)
    value = value.get(field) if isinstance(value, dict) else None
    return "".join(c for c in value if c.isprintable()) if isinstance(value, str) else ""


def segment(data):
    names = [text_at(data, "model", "display_name"), os.path.basename(text_at(data, "workspace", "current_dir"))]
    text = " │ ".join(f"\x1b[2m{name}\x1b[0m" for name in names if name)
    try:
        # used_percentage as supplied: dividing tokens by context_window_size gives a different number.
        return (text + meter(data["context_window"]["used_percentage"])).strip()
    except (KeyError, TypeError, ValueError, OverflowError):  # not reported yet
        return text


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # other encodings cannot print the bar
        print(segment(json.load(sys.stdin.buffer)))
    except Exception:  # a status line never shows an error
        pass
