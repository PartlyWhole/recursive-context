import json
import os
import subprocess
import pytest
from rlm_query.config import Config
from rlm_query import explore_executor as ee
from rlm_query.errors import ClaudeNotFound, AuthError, TransientModelError

def _ok_proc(stdout):
    return type("R", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

def test_build_explore_argv_flags():
    argv = ee.build_explore_argv("PROMPT", model="opus", effort="high",
                                 budget_usd=1.0, settings_path="/tmp/s.json")
    assert argv[0] == "claude" and "-p" in argv and "PROMPT" in argv
    assert "--model" in argv and "opus" in argv
    assert "--output-format" in argv and "json" in argv
    assert "--allowedTools" in argv
    i = argv.index("--allowedTools")
    assert "Bash" in argv[i + 1] and "Read" in argv[i + 1]
    assert "--settings" in argv and "/tmp/s.json" in argv
    assert "--strict-mcp-config" in argv
    assert "--effort" in argv and "high" in argv
    assert "--max-budget-usd" in argv and "1.0" in argv
    assert "--max-turns" not in argv          # does not exist in 2.1.79
    assert "--bare" not in argv               # forbidden

def test_run_explore_agent_scrubs_env_and_runs_in_corpus_cwd(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "leak")
    captured = {}
    def spy(argv, env, cwd, timeout, **kw):
        captured["env"] = env
        captured["cwd"] = cwd
        captured["argv"] = argv
        return _ok_proc(json.dumps({"result": '{"answer":"a","citations":[],'
                                    '"coverage_note":"c"}', "usage": {},
                                    "num_turns": 2, "total_cost_usd": 0.04}))
    out = ee.run_explore_agent("P", root=str(tmp_path), config=Config(),
                               _runner=spy, _which=lambda _: "/usr/bin/claude")
    assert "ANTHROPIC_API_KEY" not in captured["env"]
    assert captured["env"]["CLAUDECODE"] == ""
    assert captured["cwd"] == str(tmp_path)
    assert out["num_turns"] == 2 and out["total_cost_usd"] == 0.04

def test_run_explore_agent_cleans_up_settings_file(tmp_path):
    seen = {}
    def spy(argv, env, cwd, timeout, **kw):
        i = argv.index("--settings")
        seen["settings_path"] = argv[i + 1]
        assert os.path.exists(seen["settings_path"])      # exists during the call
        return _ok_proc(json.dumps({"result": "{}", "usage": {}}))
    ee.run_explore_agent("P", root=str(tmp_path), config=Config(),
                         _runner=spy, _which=lambda _: "/usr/bin/claude")
    assert not os.path.exists(seen["settings_path"])      # removed afterward

def test_run_explore_agent_missing_cli_raises(tmp_path):
    with pytest.raises(ClaudeNotFound):
        ee.run_explore_agent("P", root=str(tmp_path), config=Config(),
                             _runner=None, _which=lambda _: None)

def test_run_explore_agent_cleans_up_on_timeout(tmp_path):
    seen = {}
    def boom(argv, env, cwd, timeout, **kw):
        seen["settings_path"] = argv[argv.index("--settings") + 1]
        raise subprocess.TimeoutExpired("claude", timeout)
    with pytest.raises(TransientModelError):
        ee.run_explore_agent("P", root=str(tmp_path), config=Config(),
                             _runner=boom, _which=lambda _: "/usr/bin/claude")
    assert not os.path.exists(seen["settings_path"])      # cleaned up even on error

def test_run_explore_agent_auth_failure_raises(tmp_path):
    seen = {}
    def fail(argv, env, cwd, timeout, **kw):
        seen["settings_path"] = argv[argv.index("--settings") + 1]
        return type("R", (), {"returncode": 1, "stdout": "",
                              "stderr": "unauthorized — log in"})()
    with pytest.raises(AuthError):
        ee.run_explore_agent("P", root=str(tmp_path), config=Config(),
                             _runner=fail, _which=lambda _: "/usr/bin/claude")
    assert not os.path.exists(seen["settings_path"])      # cleaned up even on auth failure
