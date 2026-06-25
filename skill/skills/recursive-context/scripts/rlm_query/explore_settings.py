"""Generate the --settings JSON file that wires the PreToolUse Bash-guard hook
for the explore agent.

The generated file is a temporary JSON file suitable for passing to
``claude -p --settings <path>``.  Caller owns cleanup (os.unlink).
"""
from __future__ import annotations
import json
import os
import shlex
import tempfile
from .bash_guard import DEFAULT_ALLOWLIST


def guard_script_path() -> str:
    """Absolute path to bash_guard.py shipped next to this module."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "bash_guard.py")


def write_settings_file(*, corpus_root: str, allowlist=DEFAULT_ALLOWLIST) -> str:
    """Write a temp --settings JSON wiring the PreToolUse Bash guard. Returns the path.

    Caller owns cleanup (os.unlink). Self-contained — no global hook merge.
    """
    parts = ["python3", guard_script_path(),
             "--corpus-root", os.path.realpath(corpus_root)]
    for prog in allowlist:
        parts += ["--allow", prog]
    command = " ".join(shlex.quote(p) for p in parts)
    settings = {"hooks": {"PreToolUse": [
        {"matcher": "Bash",
         "hooks": [{"type": "command", "command": command}]}]}}
    fd, path = tempfile.mkstemp(prefix="rlm_explore_settings_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(settings, fh)
    return path
