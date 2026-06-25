from rlm_query.config import Config
from rlm_query.planner import chunk_corpus, build_plan
from rlm_query.prepass import select

CORPUS = [("a.py", "def f():\n    return 1\n\ndef g():\n    return 2\n"),
          ("b.md", "# Title\n\nbody paragraph one\n\nbody paragraph two\n")]

def _scaffold(question, config):
    chunks = chunk_corpus(CORPUS, config)
    selected = select(chunks, question, config)
    plan = build_plan(selected, question, config)
    return ([(c.chunk_id, c.start_line, c.end_line) for c in chunks],
            [c.chunk_id for c in selected],
            [t.chunk_id for t in plan.map_tasks])

def test_scaffold_is_identical_across_runs():
    cfg = Config(chunk_budget_tokens=5)        # force multiple chunks
    a = _scaffold("what do the functions return?", cfg)
    b = _scaffold("what do the functions return?", cfg)
    assert a == b                              # identical chunking + fan-out plan
