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
               "--mode", "fixed",
               "--threshold-tokens", "1", "--journal", str(journal_dir)],
              _executor_factory=lambda cfg: FakeExec(cfg))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is True and out["answer"] == "the answer"
    assert out["mode"] == "fixed"            # NEW: mode is journaled/printed
    assert out["tokens_saved_est"] > 0
    # Fix 4: coverage_note must appear in the journaled record
    record = json.loads((journal_dir / "runs.jsonl").read_text().strip())
    assert "coverage_note" in record and record["mode"] == "fixed"

# Fix 1: run_cli catches RlmError and returns 1 with a clean stderr message
def test_run_cli_catches_auth_error(tmp_path, capsys):
    (tmp_path / "a.py").write_text("x" * 1000)

    from rlm_query.errors import AuthError

    class ErrorExec:
        def __init__(self, cfg): pass
        def execute(self, plan):
            raise AuthError("subscription expired")

    rc = run_cli(["run", "*.py", "--question", "q", "--root", str(tmp_path),
                  "--threshold-tokens", "1", "--mode", "fixed"],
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

def test_run_default_mode_routes_to_explore(tmp_path, capsys):
    (tmp_path / "a.py").write_text("login handler\n" * 50)
    seen = {}

    class FakeExplore:
        def __init__(self, cfg): pass
        def explore(self, question, *, root, globs):
            from rlm_query.executor import ReduceResult
            seen["question"], seen["root"], seen["globs"] = question, root, globs
            return ReduceResult("explored answer", [{"file": "a.py", "span": "L1"}],
                                "covered", {"num_turns": 4, "total_cost_usd": 0.06,
                                            "output_tokens": 8})

    def _no_fixed(cfg):
        raise AssertionError("fixed executor must not run in explore mode")

    journal_dir = tmp_path / "j"
    rc = main(["run", "*.py", "--question", "login", "--root", str(tmp_path),
               "--threshold-tokens", "1", "--journal", str(journal_dir)],
              _explore_factory=lambda cfg: FakeExplore(cfg),
              _executor_factory=_no_fixed)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["mode"] == "explore"
    assert out["answer"] == "explored answer"
    assert out["citations"] == [{"file": "a.py", "span": "L1"}]
    assert seen["question"] == "login" and seen["globs"] == ["*.py"]
    record = json.loads((journal_dir / "runs.jsonl").read_text().strip())
    assert record["mode"] == "explore" and record["num_turns"] == 4
    assert record["total_cost_usd"] == 0.06 and record["tokens_saved_est"] > 0

def test_run_explore_under_threshold_still_short_circuits(tmp_path, capsys):
    (tmp_path / "a.py").write_text("x" * 10)

    def boom(cfg):
        raise AssertionError("explore must not run under threshold")

    rc = main(["run", "*.py", "--question", "q", "--root", str(tmp_path),
               "--threshold-tokens", "100"], _explore_factory=boom)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is False

def test_run_explore_fail_loud_via_run_cli(tmp_path, capsys):
    (tmp_path / "a.py").write_text("y" * 1000)
    from rlm_query.errors import BadModelOutput

    class FailExplore:
        def __init__(self, cfg): pass
        def explore(self, question, *, root, globs):
            raise BadModelOutput("explore failed after 2 attempt(s)")

    rc = run_cli(["run", "*.py", "--question", "q", "--root", str(tmp_path),
                  "--threshold-tokens", "1"],
                 _explore_factory=lambda cfg: FailExplore(cfg))
    captured = capsys.readouterr()
    assert rc == 1 and "recursive-context:" in captured.err  # no silent fallback
