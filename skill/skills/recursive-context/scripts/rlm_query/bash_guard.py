"""Read-only Bash command guard for the explore agent.

Runs as an importable module (`is_allowed`, `DEFAULT_ALLOWLIST`) and as a
standalone PreToolUse hook (`python3 bash_guard.py --corpus-root <dir>`): reads
the hook JSON on stdin, exits 0 to allow or 2 (reason on stderr) to deny.
Imports only the standard library (and no other rlm_query module) so it runs as
a bare script via --settings.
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

# Flags that turn an allowlisted read-only program into an arbitrary-exec or
# file-write vector. The program allowlist alone is INSUFFICIENT (e.g.
# `rg --pre <prog>` runs an arbitrary program per matched file). Denied anywhere
# in the segment's arguments. Conservative: read-only exploration never needs these.
_DANGER_FLAGS = {
    "rg": ("--pre", "--pre-glob", "--hostname-bin", "--search-zip", "-z"),
    "git": ("--ext-diff", "--textconv", "--open-files-in-pager", "-O", "--output"),
    "tail": ("-f", "--follow"),
}


def _danger_flag(prog, args):
    """Return the first danger flag found in args for prog, else None."""
    for flag in _DANGER_FLAGS.get(prog, ()):
        for tok in args:
            if flag.startswith("--"):
                if tok == flag or tok.startswith(flag + "="):
                    return flag
            else:  # short flag: exact, glued value (-Oxxx), or bundled (-nO)
                if tok == flag or (tok.startswith("-") and not tok.startswith("--")
                                   and flag[1] in tok[1:]):
                    return flag
    return None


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
    bad = _danger_flag(prog, seg[1:])
    if bad is not None:
        return (False, f"forbidden flag for {prog}: {bad}")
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


def _main(argv=None, stdin=None, stderr=None):
    import argparse
    import json
    import sys
    stdin = stdin if stdin is not None else sys.stdin
    stderr = stderr if stderr is not None else sys.stderr
    parser = argparse.ArgumentParser(prog="bash_guard")
    parser.add_argument("--corpus-root", required=True)
    parser.add_argument("--allow", action="append", default=None)
    args = parser.parse_args(argv)
    # --allow completely REPLACES DEFAULT_ALLOWLIST (it is not additive).
    allowlist = tuple(args.allow) if args.allow else DEFAULT_ALLOWLIST
    try:
        payload = json.loads(stdin.read())
        command = payload["tool_input"]["command"]
        if not isinstance(command, str):
            raise TypeError("command is not a string")
    except (ValueError, TypeError, KeyError):
        stderr.write("bash_guard: could not read tool_input.command from hook input\n")
        return 2
    ok, reason = is_allowed(command, corpus_root=args.corpus_root, allowlist=allowlist)
    if ok:
        return 0
    stderr.write(f"bash_guard denied: {reason}\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(_main())
