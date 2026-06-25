import json
import pytest
from rlm_query.config import Config
from rlm_query.planner import build_plan
from rlm_query.chunker import Chunk
from rlm_query.executor import SubprocessExecutor, ReduceResult
from rlm_query.errors import TransientModelError, AuthError, ModelCallError, BadModelOutput

def _plan(question, *chunks):
    return build_plan(list(chunks), question, Config(max_parallel=2))

def test_execute_maps_then_reduces_with_fake_model():
    chunks = [Chunk("a#0000", "a.py", 1, 1, "login handler", "code")]
    plan = _plan("login", *chunks)

    def fake_model(prompt, **kw):
        if "PER-CHUNK FINDINGS" in prompt:      # reduce call
            return {"result": json.dumps({"answer": "it logs in",
                    "citations": [{"chunk_id": "a#0000", "span": "login handler"}],
                    "coverage_note": "full"}), "usage": {"output_tokens": 5}}
        return {"result": json.dumps({"chunk_id": "a#0000", "relevant": True,
                "findings": [{"claim": "handles login", "evidence_span": "login handler"}]}),
                "usage": {"output_tokens": 4}}

    res = SubprocessExecutor(Config(), model_call=fake_model).execute(plan)
    assert isinstance(res, ReduceResult)
    assert res.answer == "it logs in"
    assert res.citations == [{"chunk_id": "a#0000", "span": "login handler"}]

def test_failing_map_is_recorded_not_dropped():
    chunks = [Chunk("a#0000", "a.py", 1, 1, "x", "code")]
    plan = _plan("q", *chunks)
    calls = {"n": 0}

    def flaky(prompt, **kw):
        if "PER-CHUNK FINDINGS" in prompt:
            return {"result": json.dumps({"answer": "partial", "citations": [],
                    "coverage_note": "1 chunk errored"}), "usage": {}}
        calls["n"] += 1
        raise TransientModelError("boom")       # transient → retried, then gives up

    res = SubprocessExecutor(Config(max_attempts=2), model_call=flaky).execute(plan)
    assert calls["n"] == 2                       # retried max_attempts times, then gave up
    assert "errored" in res.coverage_note.lower()
    assert res.errored_chunk_ids == ["a#0000"]   # Fix B: field carries the failed id

def test_fatal_auth_error_propagates_immediately():
    chunks = [Chunk("b#0000", "b.py", 1, 1, "y", "code")]
    plan = _plan("q", *chunks)

    def auth_fail(prompt, **kw):
        if "PER-CHUNK FINDINGS" in prompt:
            return {"result": json.dumps({"answer": "x", "citations": [],
                    "coverage_note": ""}), "usage": {}}
        raise AuthError("bad creds")            # fatal → must not be swallowed

    with pytest.raises(AuthError):
        SubprocessExecutor(Config(max_attempts=3), model_call=auth_fail).execute(plan)

def test_fatal_model_call_error_propagates_immediately():
    chunks = [Chunk("c#0000", "c.py", 1, 1, "z", "code")]
    plan = _plan("q", *chunks)

    def call_fail(prompt, **kw):
        if "PER-CHUNK FINDINGS" in prompt:
            return {"result": json.dumps({"answer": "x", "citations": [],
                    "coverage_note": ""}), "usage": {}}
        raise ModelCallError("exit 2")          # fatal → must not be swallowed

    with pytest.raises(ModelCallError):
        SubprocessExecutor(Config(max_attempts=3), model_call=call_fail).execute(plan)


def test_reduce_non_json_every_time_raises_bad_model_output():
    """Fix A: non-JSON from reduce → BadModelOutput, not bare JSONDecodeError."""
    chunks = [Chunk("d#0000", "d.py", 1, 1, "stuff", "code")]
    plan = _plan("q", *chunks)

    def bad_reduce(prompt, **kw):
        if "PER-CHUNK FINDINGS" in prompt:      # reduce call
            return {"result": "NOT JSON AT ALL", "usage": {}}
        # map call succeeds
        return {"result": json.dumps({"chunk_id": "d#0000", "relevant": True,
                "findings": [{"claim": "c", "evidence_span": "stuff"}]}), "usage": {}}

    with pytest.raises(BadModelOutput, match="reduce failed"):
        SubprocessExecutor(Config(max_attempts=2), model_call=bad_reduce).execute(plan)


def test_reduce_transient_then_success_retries():
    """Fix A: TransientModelError on first reduce attempt → retried, second succeeds."""
    chunks = [Chunk("e#0000", "e.py", 1, 1, "stuff", "code")]
    plan = _plan("q", *chunks)
    reduce_calls = {"n": 0}

    def flaky_reduce(prompt, **kw):
        if "PER-CHUNK FINDINGS" in prompt:      # reduce call
            reduce_calls["n"] += 1
            if reduce_calls["n"] == 1:
                raise TransientModelError("rate limited")
            return {"result": json.dumps({"answer": "ok", "citations": [],
                    "coverage_note": "all good"}), "usage": {"output_tokens": 3}}
        # map call succeeds
        return {"result": json.dumps({"chunk_id": "e#0000", "relevant": True,
                "findings": [{"claim": "c", "evidence_span": "stuff"}]}), "usage": {}}

    res = SubprocessExecutor(Config(max_attempts=3), model_call=flaky_reduce).execute(plan)
    assert reduce_calls["n"] == 2               # failed once, succeeded on retry
    assert res.answer == "ok"
    assert res.errored_chunk_ids == []
