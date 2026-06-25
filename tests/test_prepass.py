from rlm_query.config import Config
from rlm_query.chunker import Chunk
from rlm_query.prepass import keywords, select

def _chunk(cid, text):
    return Chunk(cid, "a.py", 1, 1, text, "code")

def test_keywords_strips_stopwords_and_short_tokens():
    assert keywords("How does the login flow work?") == {"login", "flow", "work"}

def test_select_keeps_matching_chunks_only():
    chunks = [_chunk("a#0", "the login handler validates tokens"),
              _chunk("a#1", "unrelated math utilities")]
    out = select(chunks, "login flow", Config())
    assert [c.chunk_id for c in out] == ["a#0"]

def test_select_disabled_returns_all():
    chunks = [_chunk("a#0", "x"), _chunk("a#1", "y")]
    out = select(chunks, "login", Config(prepass_enabled=False))
    assert [c.chunk_id for c in out] == ["a#0", "a#1"]

def test_select_no_match_falls_back_to_all():
    # never starve the map stage: if nothing matches, keep all chunks
    chunks = [_chunk("a#0", "x"), _chunk("a#1", "y")]
    out = select(chunks, "login", Config())
    assert [c.chunk_id for c in out] == ["a#0", "a#1"]
