from rlm_query.chunker import Chunk, chunk_file, _window_split_indices

def test_empty_file_yields_no_chunks():
    assert chunk_file("a.py", "", content_type="code", budget_chars=100, overlap_lines=1) == []

def test_small_file_is_one_chunk_with_line_range():
    text = "line1\nline2\nline3"
    chunks = chunk_file("a.py", text, content_type="code", budget_chars=1000, overlap_lines=1)
    assert len(chunks) == 1
    c = chunks[0]
    assert c.chunk_id == "a.py#0000"
    assert (c.start_line, c.end_line) == (1, 3)
    assert c.text == text

def test_blank_line_units_pack_to_budget():
    # two ~6-char units separated by a blank; budget fits only one unit per chunk
    text = "aaaaa\n\nbbbbb"
    chunks = chunk_file("a.py", text, content_type="code", budget_chars=6, overlap_lines=0)
    assert [c.text for c in chunks] == ["aaaaa\n", "bbbbb"]
    assert [(c.start_line, c.end_line) for c in chunks] == [(1, 2), (3, 3)]

def test_oversized_unit_falls_back_to_window_split():
    text = "\n".join(["x" * 10 for _ in range(5)])   # one 5-line unit, 54 chars
    chunks = chunk_file("a.py", text, content_type="code", budget_chars=25, overlap_lines=0)
    # each window holds 2 lines (10 + 1 + 10 = 21 <= 25; adding a third exceeds)
    assert len(chunks) == 3
    assert chunks[0].text == "xxxxxxxxxx\nxxxxxxxxxx"

def test_never_splits_inside_a_fenced_block():
    text = "intro\n\n```\na\n\nb\n```\n\ntail"   # blank INSIDE the fence must not start a unit
    chunks = chunk_file("a.md", text, content_type="prose", budget_chars=1000, overlap_lines=0)
    joined = "\n".join(c.text for c in chunks)
    assert "```\na\n\nb\n```" in joined            # fence body kept intact

def test_window_split_indices_overlap_and_progress():
    lines = ["x" * 10 for _ in range(4)]           # 4 lines
    wins = _window_split_indices(lines, 0, 4, budget_chars=25, overlap_lines=1)
    # windows of 2 lines, overlapping by 1: [0,2), [1,3), [2,4)
    assert wins == [(0, 2), (1, 3), (2, 4)]
