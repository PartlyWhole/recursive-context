from __future__ import annotations
from .config import Config

def gate(total_bytes: int, config: Config) -> dict:
    """Mechanical gate: fire only when corpus strictly exceeds the threshold."""
    return {
        "fired": total_bytes > config.threshold_bytes,
        "corpus_bytes": total_bytes,
        "corpus_tokens_est": total_bytes // config.chars_per_token,
        "threshold_in_effect": config.threshold_bytes,
    }
