from __future__ import annotations
from dataclasses import dataclass, fields, replace
from .bash_guard import DEFAULT_ALLOWLIST

@dataclass(frozen=True)
class Config:
    threshold_tokens: int = 50000        # corpus-size gate (D3, provisional)
    chars_per_token: int = 4             # cheap token estimate
    chunk_budget_tokens: int = 8000      # per-chunk budget (D2, provisional)
    overlap_lines: int = 3               # window-fallback overlap
    prepass_enabled: bool = True
    max_parallel: int = 5                # shared-rate-pool aware
    max_attempts: int = 2                # bounded retry for transient map failures
    model: str = "opus"
    effort_map: str = "medium"
    effort_reduce: str = "high"
    journal_path: str = ".recursive-context/journal"
    mode: str = "explore"                # "explore" (default) | "fixed"
    explore_budget_usd: float = 1.0      # --max-budget-usd cap for the explore agent
    effort_explore: str = "high"         # the agent IS the reasoning (constraint #5)
    explore_timeout: int = 300           # seconds; explore is multi-turn
    bash_allowlist: tuple = DEFAULT_ALLOWLIST

    @property
    def threshold_bytes(self) -> int:
        return self.threshold_tokens * self.chars_per_token

    @property
    def chunk_budget_chars(self) -> int:
        return self.chunk_budget_tokens * self.chars_per_token

    @classmethod
    def from_overrides(cls, overrides: dict) -> "Config":
        known = {f.name for f in fields(cls)}
        unknown = set(overrides) - known
        if unknown:
            raise ValueError(f"unknown config keys: {sorted(unknown)}")
        return replace(cls(), **overrides)
