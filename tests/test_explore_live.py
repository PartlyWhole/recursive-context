import os
import shutil
import pytest
from rlm_query.config import Config
from rlm_query.explore_executor import ExploreExecutor

pytestmark = pytest.mark.live

@pytest.mark.skipif(not os.environ.get("RLM_LIVE"),
                    reason="set RLM_LIVE=1 to run the real claude -p explore smoke test")
@pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not on PATH")
def test_live_explore_returns_cited_answer():
    root = "tests/fixtures/corpus_large"
    res = ExploreExecutor(Config()).explore(
        "What do these modules have in common?", root=root, globs=["*.py"])
    assert isinstance(res.answer, str) and res.answer.strip()
    assert isinstance(res.citations, list)
    assert res.usage.get("num_turns")
