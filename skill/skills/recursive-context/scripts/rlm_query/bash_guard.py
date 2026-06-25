"""Read-only Bash command guard for the explore agent.

Pure standard-library module exposing `is_allowed()` and `DEFAULT_ALLOWLIST`.
Imports only the standard library and no other rlm_query module so it can later
also run as a bare script.
"""
from __future__ import annotations
import os
import shlex

# Read-only allowlist (spec §6). git write subcommands, find, sed, awk are
# deliberately excluded. Entries are "program" or "git <subcommand>".
DEFAULT_ALLOWLIST = (
    "git log", "git grep", "git show", "git diff", "git blame",
    "git status", "git ls-files",
    "rg", "grep", "ls", "wc", "head", "tail", "cat",
)

_REJECT_SUBSTRINGS = ("$(", "`", ">", "<", "\n", "\r")  # substitution / redirection / newline-injection
_SEPARATORS = {";", "|", "||", "&", "&&"}


def is_allowed(command, *, corpus_root, allowlist=DEFAULT_ALLOWLIST):
    """Return (allowed: bool, reason: str). Conservative: when in doubt, deny."""
    if not command or not command.strip():
        return (False, "empty command")
    for bad in _REJECT_SUBSTRINGS:
        if bad in command:
            return (False, f"forbidden substitution/redirection: {bad!r}")
    lex = shlex.shlex(command, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        tokens = list(lex)
    except ValueError as exc:
        return (False, f"unparsable command: {exc}")
    segments, cur = [], []
    for tok in tokens:
        if tok in _SEPARATORS:
            segments.append(cur)
            cur = []
        elif tok in ("(", ")"):
            return (False, "subshell grouping not allowed")
        else:
            cur.append(tok)
    segments.append(cur)
    for seg in segments:
        ok, reason = _check_segment(seg, corpus_root, allowlist)
        if not ok:
            return (False, reason)
    return (True, "ok")


def _check_segment(seg, corpus_root, allowlist):
    if not seg:
        return (False, "empty segment (dangling operator)")
    if seg[0] == "cd":
        if len(seg) != 2:
            return (False, "unsupported cd form")
        return _check_cd(seg[1], corpus_root)
    prog = seg[0]
    if prog == "git":
        if len(seg) < 2:
            return (False, "bare git not allowed")
        key = f"git {seg[1]}"
    else:
        key = prog
    if key not in allowlist:
        return (False, f"program not allowed: {key}")
    return (True, "ok")


def _check_cd(path, corpus_root):
    if path.startswith("~"):
        return (False, f"cd with tilde (unpredictable shell expansion) not allowed: {path}")
    root_real = os.path.realpath(corpus_root)
    target = path if os.path.isabs(path) else os.path.join(root_real, path)
    target_real = os.path.realpath(target)
    if target_real == root_real or target_real.startswith(root_real + os.sep):
        return (True, "ok")
    return (False, f"cd escapes corpus root: {path}")
