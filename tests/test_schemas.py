from rlm_query.schemas import MAP_SCHEMA, REDUCE_SCHEMA, validate

def test_valid_map_output():
    ok, err = validate({"chunk_id": "a#0", "relevant": True,
                        "findings": [{"claim": "c", "evidence_span": "e"}]}, MAP_SCHEMA)
    assert ok and err is None

def test_map_output_missing_required_key():
    ok, err = validate({"chunk_id": "a#0", "relevant": True}, MAP_SCHEMA)
    assert not ok and "findings" in err

def test_map_output_wrong_type():
    ok, err = validate({"chunk_id": "a#0", "relevant": "yes", "findings": []}, MAP_SCHEMA)
    assert not ok and "relevant" in err

def test_valid_reduce_output():
    ok, err = validate({"answer": "x", "citations": [], "coverage_note": ""}, REDUCE_SCHEMA)
    assert ok and err is None
