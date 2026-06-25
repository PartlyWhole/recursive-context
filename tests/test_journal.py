import json
from pathlib import Path
from rlm_query.journal import append

def test_append_creates_dir_and_writes_jsonl(tmp_path):
    jpath = str(tmp_path / "journal")
    append({"corpus_bytes": 10, "fired": True}, jpath)
    append({"corpus_bytes": 20, "fired": False}, jpath)
    files = list(Path(jpath).glob("*.jsonl"))
    assert len(files) == 1
    rows = [json.loads(l) for l in files[0].read_text().splitlines()]
    assert rows[0]["corpus_bytes"] == 10 and rows[1]["fired"] is False
