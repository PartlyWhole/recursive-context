import subprocess
import pytest
from rlm_query.errors import ClaudeNotFound, BadModelOutput, AuthError, TransientModelError, ModelCallError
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
    assert "--effort" in argv and "medium" in argv    # the only quality dial (verified vs claude 2.1.79)
    assert "--max-turns" not in argv           # not a valid CLI flag — must never be added
    assert "--bare" not in argv                # forbidden: would break subscription auth

def test_run_claude_parses_result_json():
    fake = lambda argv, env, timeout, **kwargs: type("R", (), {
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
    fake = lambda argv, env, timeout, **kwargs: type("R", (), {
        "returncode": 0, "stdout": "not json", "stderr": ""})()
    with pytest.raises(BadModelOutput):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=60, _runner=fake, _which=lambda _: "/usr/bin/claude")

# Fix 1: runner receives capture_output=True and text=True
def test_run_claude_passes_capture_output_and_text_to_runner():
    received = {}
    def spy_runner(argv, env, timeout, **kwargs):
        received.update(kwargs)
        return type("R", (), {
            "returncode": 0,
            "stdout": '{"result": "ok", "usage": {}}',
            "stderr": "",
        })()
    mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                  timeout=60, _runner=spy_runner, _which=lambda _: "/usr/bin/claude")
    assert received.get("capture_output") is True
    assert received.get("text") is True

# Fix 2a: non-zero exit with auth-shaped stderr → AuthError
def test_run_claude_non_zero_auth_stderr_raises_auth_error():
    fake = lambda argv, env, timeout, **kwargs: type("R", (), {
        "returncode": 1, "stdout": "", "stderr": "Error: unauthorized — log in first"})()
    with pytest.raises(AuthError):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=10, _runner=fake, _which=lambda _: "/usr/bin/claude")

# Fix 2b: non-zero exit with transient ("Overloaded") stderr → TransientModelError
def test_run_claude_non_zero_overloaded_stderr_raises_transient_error():
    fake = lambda argv, env, timeout, **kwargs: type("R", (), {
        "returncode": 1, "stdout": "", "stderr": "Overloaded: try again later"})()
    with pytest.raises(TransientModelError):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=10, _runner=fake, _which=lambda _: "/usr/bin/claude")

# Fix 2b: non-zero exit with "429" in stderr → TransientModelError
def test_run_claude_non_zero_429_stderr_raises_transient_error():
    fake = lambda argv, env, timeout, **kwargs: type("R", (), {
        "returncode": 1, "stdout": "", "stderr": "HTTP 429 rate limit exceeded"})()
    with pytest.raises(TransientModelError):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=10, _runner=fake, _which=lambda _: "/usr/bin/claude")

# Fix 2c: non-zero exit with other stderr → ModelCallError
def test_run_claude_non_zero_other_stderr_raises_model_call_error():
    fake = lambda argv, env, timeout, **kwargs: type("R", (), {
        "returncode": 2, "stdout": "", "stderr": "unexpected internal error"})()
    with pytest.raises(ModelCallError):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=10, _runner=fake, _which=lambda _: "/usr/bin/claude")

# Fix 3: subprocess.TimeoutExpired → TransientModelError
def test_run_claude_timeout_raises_transient_error():
    def timeout_runner(argv, env, timeout, **kwargs):
        raise subprocess.TimeoutExpired("claude", timeout)
    with pytest.raises(TransientModelError):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=1, _runner=timeout_runner, _which=lambda _: "/usr/bin/claude")

# Live-CLI verified: claude -p can exit 0 with an error envelope (is_error:true) → BadModelOutput
def test_run_claude_error_envelope_raises_bad_model_output():
    fake = lambda argv, env, timeout, **kwargs: type("R", (), {
        "returncode": 0,
        "stdout": '{"type":"result","subtype":"error_during_execution","is_error":true,"result":"boom"}',
        "stderr": "",
    })()
    with pytest.raises(BadModelOutput):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=10, _runner=fake, _which=lambda _: "/usr/bin/claude")


def test_parse_envelope_returns_turns_and_cost():
    out = mc._parse_envelope(
        '{"result":"hi","usage":{"output_tokens":3},"num_turns":4,"total_cost_usd":0.05}')
    assert out["result"] == "hi"
    assert out["usage"] == {"output_tokens": 3}
    assert out["num_turns"] == 4
    assert out["total_cost_usd"] == 0.05

def test_parse_envelope_error_result_raises():
    with pytest.raises(BadModelOutput):
        mc._parse_envelope('{"is_error": true, "subtype": "x", "result": "boom"}')

def test_raise_for_returncode_zero_is_noop():
    assert mc._raise_for_returncode(0, "") is None

def test_raise_for_returncode_auth():
    with pytest.raises(AuthError):
        mc._raise_for_returncode(1, "unauthorized — please log in")
