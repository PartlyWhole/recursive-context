import json
from pathlib import Path
from rlm_query.cli import main, run_cli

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

    journal_dir = tmp_path / "j"
    rc = main(["run", "*.py", "--question", "login", "--root", str(tmp_path),
               "--threshold-tokens", "1", "--journal", str(journal_dir)],
              _executor_factory=lambda cfg: FakeExec(cfg))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is True and out["answer"] == "the answer"
    assert out["tokens_saved_est"] > 0
    # Fix 4: coverage_note must appear in the journaled record
    record = json.loads((journal_dir / "runs.jsonl").read_text().strip())
    assert "coverage_note" in record

# Fix 1: run_cli catches RlmError and returns 1 with a clean stderr message
def test_run_cli_catches_auth_error(tmp_path, capsys):
    (tmp_path / "a.py").write_text("x" * 1000)

    from rlm_query.errors import AuthError

    class ErrorExec:
        def __init__(self, cfg): pass
        def execute(self, plan):
            raise AuthError("subscription expired")

    rc = run_cli(["run", "*.py", "--question", "q", "--root", str(tmp_path),
                  "--threshold-tokens", "1"],
                 _executor_factory=lambda cfg: ErrorExec(cfg))
    captured = capsys.readouterr()
    assert rc == 1
    assert "recursive-context:" in captured.err

# Fix 7: run under threshold with --journal writes a record with fired=false
def test_run_under_threshold_journals_no_fire_decision(tmp_path, capsys):
    (tmp_path / "a.py").write_text("x" * 10)
    journal_dir = tmp_path / "j"

    def no_exec_factory(cfg):
        raise AssertionError("executor must not be called under threshold")

    rc = main(["run", "*.py", "--question", "q", "--root", str(tmp_path),
               "--threshold-tokens", "100", "--journal", str(journal_dir)],
              _executor_factory=no_exec_factory)
    assert rc == 0
    record = json.loads((journal_dir / "runs.jsonl").read_text().strip())
    assert record["fired"] is False
