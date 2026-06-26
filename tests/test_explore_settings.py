import json
import os
from rlm_query import explore_settings

def test_guard_script_path_points_at_bash_guard():
    p = explore_settings.guard_script_path()
    assert p.endswith(os.path.join("rlm_query", "bash_guard.py"))
    assert os.path.isabs(p) and os.path.exists(p)

def test_write_settings_file_wires_pretooluse_bash_hook(tmp_path):
    path = explore_settings.write_settings_file(
        corpus_root=str(tmp_path), allowlist=("git log", "rg"))
    try:
        data = json.loads((open(path).read()))
        hook = data["hooks"]["PreToolUse"][0]
        assert hook["matcher"] == "Bash"
        cmd = hook["hooks"][0]["command"]
        assert hook["hooks"][0]["type"] == "command"
        assert "bash_guard.py" in cmd
        assert "--corpus-root" in cmd
        assert "--allow" in cmd
        # absolute corpus root present (quoted)
        assert os.path.realpath(str(tmp_path)) in cmd
    finally:
        os.unlink(path)

def test_write_settings_file_default_allowlist(tmp_path):
    path = explore_settings.write_settings_file(corpus_root=str(tmp_path))
    try:
        cmd = json.loads(open(path).read())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        assert "git log" in cmd      # default allowlist threaded through
    finally:
        os.unlink(path)

import json as _json
import shlex as _shlex
import subprocess

def test_shell_metacharacters_are_neutralized(tmp_path):
    # A corpus_root containing shell metacharacters must be quoted, not executed.
    nasty = str(tmp_path / "a b; touch PWNED")
    path = explore_settings.write_settings_file(corpus_root=nasty, allowlist=("git log",))
    try:
        cmd = _json.loads(open(path).read())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        # the dangerous fragment must appear only inside a single-quoted span, never bare;
        # strip the legitimately-quoted realpath token and confirm no bare fragment remains
        quoted_nasty = _shlex.quote(os.path.realpath(nasty))
        assert "touch PWNED" not in cmd.replace(quoted_nasty, "")
        # and the command still functions as a guard: a write is denied (exit 2)
        r = subprocess.run(cmd, shell=True,
                           input=_json.dumps({"tool_input": {"command": "rm -rf /"}}),
                           capture_output=True, text=True, cwd=str(tmp_path))
        assert r.returncode == 2
    finally:
        os.unlink(path)
    # the injected `touch PWNED` must NOT have run
    assert not (tmp_path / "PWNED").exists()
