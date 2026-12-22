#!/usr/bin/env python3
"""Show the model and context usage in the Claude Code status line."""
from __future__ import annotations

import json
import sys


def segment(data):
    # used_percentage as supplied: dividing tokens by context_window_size gives a different number.
    used = f"context {round(data['context_window']['used_percentage'])}% used"
    model = data.get("model")
    name = model.get("display_name") if isinstance(model, dict) else None
    return f"{name} | {used}" if name else used


if __name__ == "__main__":
    try:
        print(segment(json.load(sys.stdin)))
    except Exception:  # a status line never shows an error; no usage data yet prints nothing
        pass
