from __future__ import annotations
import os
from dataclasses import dataclass
from .config import Config
from .chunker import Chunk, chunk_file

_CODE_EXTS = {".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".java", ".c", ".h",
              ".cpp", ".rs", ".rb", ".php", ".cs", ".swift", ".kt", ".scala", ".sh"}
_PROSE_EXTS = {".md", ".markdown", ".rst", ".txt"}

def content_type_for(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in _CODE_EXTS:
        return "code"
    if ext in _PROSE_EXTS:
        return "prose"
    return "generic"

@dataclass(frozen=True)
class MapTask:
    chunk_id: str
    prompt: str

@dataclass(frozen=True)
class Plan:
    question: str
    map_tasks: tuple
    reduce_prompt: str
    meta: dict

def chunk_corpus(files: list[tuple[str, str]], config: Config) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path, text in files:
        chunks.extend(chunk_file(
            path, text,
            content_type=content_type_for(path),
            budget_chars=config.chunk_budget_chars,
            overlap_lines=config.overlap_lines,
        ))
    return chunks

def _map_prompt(question: str, chunk: Chunk) -> str:
    return (
        "You are extracting only what is relevant to a question from ONE chunk of a larger corpus.\n"
        f"QUESTION: {question}\n"
        f"CHUNK ({chunk.path} lines {chunk.start_line}-{chunk.end_line}, id={chunk.chunk_id}):\n"
        "-----\n"
        f"{chunk.text}\n"
        "-----\n"
        'Reply ONLY with JSON: {"chunk_id": "%s", "relevant": <bool>, '
        '"findings": [{"claim": "<str>", "evidence_span": "<verbatim snippet>"}]}'
        % chunk.chunk_id
    )

def _reduce_prompt(question: str) -> str:
    return (
        "You are synthesizing a final answer from per-chunk findings over a large corpus.\n"
        f"QUESTION: {question}\n"
        "Use ONLY the findings provided. If coverage is incomplete, say so in coverage_note.\n"
        'Reply ONLY with JSON: {"answer": "<str>", '
        '"citations": [{"chunk_id": "<str>", "span": "<str>"}], "coverage_note": "<str>"}'
    )

def build_plan(chunks: list[Chunk], question: str, config: Config) -> Plan:
    tasks = tuple(MapTask(c.chunk_id, _map_prompt(question, c)) for c in chunks)
    return Plan(
        question=question,
        map_tasks=tasks,
        reduce_prompt=_reduce_prompt(question),
        meta={"chunk_count": len(chunks)},
    )
