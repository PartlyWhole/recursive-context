from rlm_query.schemas import MAP_SCHEMA, REDUCE_SCHEMA, validate, EXPLORE_SCHEMA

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

def test_explore_schema_accepts_valid_answer():
    obj = {"answer": "it logs in via handler X",
           "citations": [{"file": "auth/login.py", "span": "L10-L24"}],
           "coverage_note": "searched auth/ and api/"}
    ok, err = validate(obj, EXPLORE_SCHEMA)
    assert ok is True and err is None

def test_explore_schema_rejects_missing_citations():
    obj = {"answer": "x", "coverage_note": "y"}
    ok, err = validate(obj, EXPLORE_SCHEMA)
    assert ok is False and "citations" in err

def test_explore_schema_rejects_bad_citation_item():
    obj = {"answer": "x", "citations": [{"file": "a.py"}], "coverage_note": "y"}
    ok, err = validate(obj, EXPLORE_SCHEMA)
    assert ok is False                       # missing "span"
