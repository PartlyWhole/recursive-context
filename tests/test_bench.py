import json
from rlm_query.cli import main
from rlm_query.executor import ReduceResult

class FakeExec:
    def __init__(self, cfg): pass
    def execute(self, plan):
        return ReduceResult("feature_3_7 adds 7 to its input",
                            [{"chunk_id": plan.map_tasks[0].chunk_id, "span": "return x + 7"}],
                            "full", {"output_tokens": 9})

def test_worked_example_reduces_orchestrator_intake(capsys):
    rc = main(["run", "module_*.py", "--root", "tests/fixtures/corpus_large",
               "--question", "what does feature_3_7 return?", "--mode", "fixed",
               "--threshold-tokens", "50000",
               "--journal", ".recursive-context/journal"],
              _executor_factory=lambda cfg: FakeExec(cfg))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is True
    # the orchestrator would have ingested the whole corpus; instead it gets a tiny answer
    assert out["orchestrator_tokens_in"] < out["corpus_tokens_est"] / 20
    assert out["tokens_saved_est"] > 10000
