import pytest
from rlm_query.errors import ClaudeNotFound, BadModelOutput
from rlm_query import model_call as mc

def test_clean_env_scrubs_billing_vars_and_clears_claudecode():
    src = {"ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t",
           "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDECODE": "1", "PATH": "/usr/bin"}
    env = mc._clean_env(src)
    assert "ANTHROPIC_API_KEY" not in env
    assert "ANTHROPIC_AUTH_TOKEN" not in env
    assert "CLAUDE_CODE_USE_BEDROCK" not in env
    assert env["CLAUDECODE"] == ""             # cleared, not removed (dodge nested-session abort)
    assert env["PATH"] == "/usr/bin"

def test_build_argv_minimal_and_never_bare():
    argv = mc.build_argv("PROMPT", model="opus", system_prompt="SYS", effort="medium")
    assert argv[0] == "claude" and "-p" in argv and "PROMPT" in argv
    assert "--output-format" in argv and "json" in argv
    assert "--model" in argv and "opus" in argv
    assert "--system-prompt" in argv and "SYS" in argv
    assert "--strict-mcp-config" in argv
    assert "--bare" not in argv                # forbidden: would break subscription auth

def test_run_claude_parses_result_json():
    fake = lambda argv, env, timeout: type("R", (), {
        "returncode": 0,
        "stdout": '{"result": "hello", "usage": {"output_tokens": 3}}',
        "stderr": "",
    })()
    out = mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                        timeout=60, _runner=fake, _which=lambda _: "/usr/bin/claude")
    assert out["result"] == "hello"
    assert out["usage"] == {"output_tokens": 3}

def test_run_claude_raises_when_cli_missing():
    with pytest.raises(ClaudeNotFound):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=60, _runner=None, _which=lambda _: None)

def test_run_claude_raises_on_bad_json():
    fake = lambda argv, env, timeout: type("R", (), {
        "returncode": 0, "stdout": "not json", "stderr": ""})()
    with pytest.raises(BadModelOutput):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=60, _runner=fake, _which=lambda _: "/usr/bin/claude")
