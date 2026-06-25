# recursive-context

A portable RLM (Recursive Language Model) capability for the Superpowers agent framework. It lets a coding agent
read and reason over corpora larger than is healthy for its context window — by querying them through a fixed,
deterministic map-reduce executed via `claude -p` (your subscription), instead of ingesting them.

See [`docs/superpowers/specs/2026-06-25-recursive-context-design.md`](docs/superpowers/specs/2026-06-25-recursive-context-design.md)
for the design and [`docs/DECISIONS.md`](docs/DECISIONS.md) for the rationale.

## Requirements
- Python 3.11+ (standard library only — zero third-party dependencies)
- The `claude` CLI on PATH, logged in on a Pro/Max subscription (no API key needed)

## Install (into a Superpowers project)
recursive-context ships as its own plugin in the `PartlyWhole/superpowers` marketplace fork. Add the marketplace and
install the `recursive-context` plugin (project-local; no global-settings edit).

## Worked example
```bash
PYTHONPATH=skill/skills/recursive-context/scripts python3 -m rlm_query measure "tests/fixtures/corpus_large/*.py" --threshold-tokens 50000
# → {"fired": true, ...}  (the fixture exceeds the threshold)

PYTHONPATH=skill/skills/recursive-context/scripts python3 bench/bench_token_intake.py
# → a small answer + tokens_saved_est, with the corpus never entering the orchestrator's context
```

## How it works
corpus → measure-gate → chunk (block-respecting) → keyword pre-pass → map (parallel `claude -p`) → reduce → small
answer. Determinism lives in the pure planner; calibration data is journaled to a git-ignored path.
