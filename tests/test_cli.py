import json
from rlm_query.cli import main

def test_measure_under_threshold_prints_read_directly(tmp_path, capsys):
    (tmp_path / "a.py").write_text("x" * 10)
    rc = main(["measure", "*.py", "--root", str(tmp_path), "--threshold-tokens", "100"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is False and out["corpus_bytes"] == 10

def test_run_under_threshold_short_circuits_without_calling_executor(tmp_path, capsys):
    (tmp_path / "a.py").write_text("x" * 10)
    called = {"executor": False}

    def boom_factory(cfg):
        called["executor"] = True
        raise AssertionError("executor must not run under threshold")

    rc = main(["run", "*.py", "--question", "q", "--root", str(tmp_path),
               "--threshold-tokens", "100", "--journal", str(tmp_path / "j")],
              _executor_factory=boom_factory)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is False and called["executor"] is False

def test_run_over_threshold_invokes_executor_and_prints_answer(tmp_path, capsys):
    (tmp_path / "a.py").write_text("login handler\n" * 50)   # > threshold below

    class FakeExec:
        def __init__(self, cfg): pass
        def execute(self, plan):
            from rlm_query.executor import ReduceResult
            return ReduceResult("the answer", [{"chunk_id": "a.py#0000", "span": "login"}],
                                "full", {"output_tokens": 7})

    rc = main(["run", "*.py", "--question", "login", "--root", str(tmp_path),
               "--threshold-tokens", "1", "--journal", str(tmp_path / "j")],
              _executor_factory=lambda cfg: FakeExec(cfg))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is True and out["answer"] == "the answer"
    assert out["tokens_saved_est"] > 0
