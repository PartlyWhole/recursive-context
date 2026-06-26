import json
import os
import subprocess
import pytest
from rlm_query.config import Config
from rlm_query import explore_executor as ee
from rlm_query.errors import ClaudeNotFound, AuthError, TransientModelError
from rlm_query.errors import BadModelOutput, ModelCallError
from rlm_query.executor import ReduceResult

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


def _answer_envelope(answer="found it", citations=None, note="covered auth/",
                     num_turns=3, cost=0.05):
    payload = {"answer": answer,
               "citations": citations if citations is not None else [],
               "coverage_note": note}
    return {"result": json.dumps(payload), "usage": {"output_tokens": 9},
            "num_turns": num_turns, "total_cost_usd": cost}

def test_explore_returns_reduce_result_with_turns_and_cost(tmp_path):
    (tmp_path / "a.py").write_text("def f(): pass\n")
    fake = lambda prompt, **kw: _answer_envelope(
        citations=[{"file": "a.py", "span": "L1"}])
    res = ee.ExploreExecutor(Config(), run_agent=fake).explore(
        "what does f do", root=str(tmp_path), globs=["*.py"])
    assert isinstance(res, ReduceResult)
    assert res.answer == "found it"
    assert res.citations == [{"file": "a.py", "span": "L1"}]
    assert res.usage["num_turns"] == 3 and res.usage["total_cost_usd"] == 0.05
    assert res.errored_chunk_ids == []

def test_explore_extracts_trailing_json_line(tmp_path):
    # Agent emits prose then one JSON line — only the JSON line is parsed.
    payload = {"answer": "yes", "citations": [], "coverage_note": "n"}
    chatty = {"result": "Here is my reasoning...\nAnd more.\n" + json.dumps(payload),
              "usage": {}, "num_turns": 1, "total_cost_usd": 0.01}
    res = ee.ExploreExecutor(Config(), run_agent=lambda p, **kw: chatty).explore(
        "q", root=str(tmp_path), globs=["*.py"])
    assert res.answer == "yes"

def test_explore_retries_on_invalid_then_succeeds(tmp_path):
    calls = {"n": 0}
    def flaky(prompt, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"result": "not json at all", "usage": {}}
        return _answer_envelope(answer="ok")
    res = ee.ExploreExecutor(Config(max_attempts=2), run_agent=flaky).explore(
        "q", root=str(tmp_path), globs=["*.py"])
    assert calls["n"] == 2 and res.answer == "ok"

def test_explore_invalid_every_time_raises_bad_model_output(tmp_path):
    bad = lambda prompt, **kw: {"result": "never json", "usage": {}}
    with pytest.raises(BadModelOutput, match="explore failed"):
        ee.ExploreExecutor(Config(max_attempts=2), run_agent=bad).explore(
            "q", root=str(tmp_path), globs=["*.py"])

def test_explore_schema_violation_retries_then_fails(tmp_path):
    # valid JSON but missing "citations" → schema failure, never satisfied
    half = lambda prompt, **kw: {"result": json.dumps(
        {"answer": "x", "coverage_note": "y"}), "usage": {}}
    with pytest.raises(BadModelOutput):
        ee.ExploreExecutor(Config(max_attempts=2), run_agent=half).explore(
            "q", root=str(tmp_path), globs=["*.py"])

def test_explore_fatal_auth_error_fails_loud(tmp_path):
    def auth(prompt, **kw):
        raise AuthError("subscription expired")
    with pytest.raises(AuthError):
        ee.ExploreExecutor(Config(max_attempts=3), run_agent=auth).explore(
            "q", root=str(tmp_path), globs=["*.py"])

def test_explore_fatal_model_call_error_fails_loud(tmp_path):
    def boom(prompt, **kw):
        raise ModelCallError("exit 2")
    with pytest.raises(ModelCallError):
        ee.ExploreExecutor(Config(max_attempts=3), run_agent=boom).explore(
            "q", root=str(tmp_path), globs=["*.py"])

def test_explore_flags_unverified_citation_in_coverage_note(tmp_path):
    (tmp_path / "real.py").write_text("x\n")
    fake = lambda prompt, **kw: _answer_envelope(
        citations=[{"file": "real.py", "span": "L1"},
                   {"file": "ghost.py", "span": "L9"}], note="base")
    res = ee.ExploreExecutor(Config(), run_agent=fake).explore(
        "q", root=str(tmp_path), globs=["*.py"])
    assert "ghost.py" in res.coverage_note
    assert "unverified" in res.coverage_note.lower()

def test_explore_missing_result_key_retries_then_fails(tmp_path):
    no_result = lambda prompt, **kw: {"usage": {}}   # no "result" key at all
    with pytest.raises(BadModelOutput, match="explore failed"):
        ee.ExploreExecutor(Config(max_attempts=2), run_agent=no_result).explore(
            "q", root=str(tmp_path), globs=["*.py"])
