from __future__ import annotations
import json, os

def append(record: dict, journal_path: str) -> None:
    # Single-writer assumption: append is called once post-reduce; concurrent callers would need a lock.
    os.makedirs(journal_path, exist_ok=True)
    target = os.path.join(journal_path, "runs.jsonl")
    with open(target, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
