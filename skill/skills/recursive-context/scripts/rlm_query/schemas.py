from __future__ import annotations

# Minimal schema language: {"field": type | ("list", item_type | {...})}
MAP_SCHEMA = {
    "chunk_id": str,
    "relevant": bool,
    "findings": ("list", {"claim": str, "evidence_span": str}),
}
REDUCE_SCHEMA = {
    "answer": str,
    "citations": ("list", {"chunk_id": str, "span": str}),
    "coverage_note": str,
}
EXPLORE_SCHEMA = {
    "answer": str,
    "citations": ("list", {"file": str, "span": str}),
    "coverage_note": str,
}

def _check(obj, schema, path=""):
    if not isinstance(obj, dict):
        return f"{path or 'root'}: expected object"
    for key, spec in schema.items():
        if key not in obj:
            return f"missing required key: {path}{key}"
        val = obj[key]
        if isinstance(spec, tuple):                 # ("list", item_spec)
            if not isinstance(val, list):
                return f"{path}{key}: expected list"
            item_spec = spec[1]
            for idx, item in enumerate(val):
                if isinstance(item_spec, dict):
                    err = _check(item, item_spec, f"{path}{key}[{idx}].")
                    if err:
                        return err
                elif not isinstance(item, item_spec):
                    return f"{path}{key}[{idx}]: wrong type"
        else:                                       # scalar type
            # bool is a subclass of int; guard against accepting bool for int etc.
            if spec is bool and not isinstance(val, bool):
                return f"{path}{key}: expected bool"
            if not isinstance(val, spec) or (spec is not bool and isinstance(val, bool)):
                return f"{path}{key}: expected {spec.__name__}"
    return None

def validate(obj, schema) -> tuple[bool, str | None]:
    err = _check(obj, schema)
    return (err is None, err)
