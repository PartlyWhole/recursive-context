from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class MapResult:
    chunk_id: str
    ok: bool
    data: dict | None       # validated MAP_SCHEMA object, or None on failure
    error: str | None

def assemble_reduce_input(results: list[MapResult]) -> str:
    lines = ["PER-CHUNK FINDINGS (use only these):"]
    for r in sorted(results, key=lambda r: r.chunk_id):
        if not r.ok:
            lines.append(f"- [{r.chunk_id}] ERROR: {r.error}")
            continue
        findings = r.data.get("findings", []) if r.data else []
        if not r.data or not r.data.get("relevant") or not findings:
            continue
        for f in findings:
            lines.append(f"- [{r.chunk_id}] {f.get('claim','')} (evidence: {f.get('evidence_span','')})")
    # Fix E: if nothing was appended beyond the header, add an explicit sentinel
    # so the reduce model and any downstream journal see an unambiguous empty marker.
    if len(lines) == 1:
        lines.append("(none)")
    return "\n".join(lines)
