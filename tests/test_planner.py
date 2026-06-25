from rlm_query.config import Config
from rlm_query.chunker import Chunk
from rlm_query.planner import content_type_for, chunk_corpus, build_plan, MapTask, Plan

def test_content_type_by_extension():
    assert content_type_for("a.py") == "code"
    assert content_type_for("README.md") == "prose"
    assert content_type_for("data.bin") == "generic"

def test_chunk_corpus_assigns_global_order_and_ids():
    files = [("a.py", "aaa"), ("b.py", "bbb")]
    chunks = chunk_corpus(files, Config(chunk_budget_tokens=1000))
    assert [c.chunk_id for c in chunks] == ["a.py#0000", "b.py#0000"]
    assert [c.content_type for c in chunks] == ["code", "code"]

def test_build_plan_one_maptask_per_chunk_in_order():
    chunks = [Chunk("a.py#0000", "a.py", 1, 1, "code here", "code")]
    plan = build_plan(chunks, "what does this do?", Config())
    assert isinstance(plan, Plan)
    assert [t.chunk_id for t in plan.map_tasks] == ["a.py#0000"]
    assert "what does this do?" in plan.map_tasks[0].prompt
    assert "code here" in plan.map_tasks[0].prompt
    assert "what does this do?" in plan.reduce_prompt
    assert plan.meta["chunk_count"] == 1
