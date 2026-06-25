from __future__ import annotations
import re
from .config import Config
from .chunker import Chunk

_STOP = {"the", "a", "an", "of", "to", "and", "or", "is", "are", "do", "does",
         "how", "what", "why", "in", "on", "for", "with", "this", "that"}

def keywords(question: str) -> set[str]:
    # Tokenization is ASCII-only ([a-z0-9_]); non-ASCII queries produce no tokens
    # and fall back to map-all (the `if not kws` guard in select()).
    toks = re.findall(r"[a-z0-9_]+", question.lower())
    return {t for t in toks if len(t) > 3 and t not in _STOP}

def select(chunks: list[Chunk], question: str, config: Config) -> list[Chunk]:
    if not config.prepass_enabled:
        return list(chunks)
    kws = keywords(question)
    if not kws:
        return list(chunks)
    hits = [c for c in chunks if any(k in c.text.lower() for k in kws)]
    return hits if hits else list(chunks)   # never return an empty map stage
