from rlm_query.reduce import MapResult, assemble_reduce_input

def test_assembly_is_ordered_by_chunk_id_and_includes_findings():
    results = [
        MapResult("a#0001", True, {"chunk_id": "a#0001", "relevant": True,
                                   "findings": [{"claim": "second", "evidence_span": "s2"}]}, None),
        MapResult("a#0000", True, {"chunk_id": "a#0000", "relevant": True,
                                   "findings": [{"claim": "first", "evidence_span": "s1"}]}, None),
    ]
    text = assemble_reduce_input(results)
    assert text.index("a#0000") < text.index("a#0001")     # sorted by chunk_id
    assert "first" in text and "second" in text

def test_assembly_notes_errored_chunks_and_skips_irrelevant():
    results = [
        MapResult("a#0000", False, None, "timeout"),
        MapResult("a#0001", True, {"chunk_id": "a#0001", "relevant": False, "findings": []}, None),
    ]
    text = assemble_reduce_input(results)
    assert "a#0000" in text and "ERROR" in text
    assert "no relevant findings" in text.lower() or "a#0001" not in text
