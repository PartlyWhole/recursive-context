---
name: recursive-context
description: Use when about to read a corpus (file or glob) larger than the configured threshold during planning, review, or an orchestrator read — query it via a deterministic map-reduce instead of ingesting it, keeping the corpus out of your context.
---

# recursive-context

When you are about to read a body of content to answer a question — during **planning**, **review**, or any large
**orchestrator read** — do NOT read it directly if it is large. Measure it first; if it exceeds the threshold, query
it through the `rlm_query` helper and use the small answer it returns.

The helper resolves the corpus from disk, splits it deterministically, runs per-chunk model calls via `claude -p`
(your subscription), and returns only a small answer with citations. The corpus never enters your context.

## When to use
- Reading a multi-file subsystem or a large file to PLAN against it.
- Evaluating a large diff/codebase against standards during REVIEW.
- Any orchestrator read where the raw content would crowd your context.
Do NOT use inside a small, well-scoped execution task — those are already small.

## How to invoke
Let `H="$CLAUDE_PLUGIN_ROOT/skills/recursive-context/scripts"` (the helper package lives there).

1. **Gate (mechanical, always first):**
   ```bash
   PYTHONPATH="$H" python3 -m rlm_query measure <globs> --root <dir>
   ```
   If the JSON shows `"fired": false`, read the file(s) normally — the corpus is small enough.

2. **Query (only when `fired` is true):**
   ```bash
   PYTHONPATH="$H" python3 -m rlm_query run <globs> --root <dir> --question "<your question>" --journal .recursive-context/journal
   ```
   Use the returned `answer` + `citations`. Do not paste the corpus into your context.

   By default this runs **`--mode explore`**: one `claude -p` agent explores the corpus
   adaptively (read-only tools + a guarded, read-only `Bash`) and returns a small cited
   answer. Use **`--mode fixed`** for the deterministic chunk→map→reduce instead. Explore
   **fails loud** — on failure it returns a non-zero exit and a clear error, never a silent
   fixed-mode fallback.

## Notes
- This is a leaf capability the Superpowers loop *invokes*; it never takes over orchestration.
- Threshold and chunk size are configurable and journaled for calibration (see the project's DECISIONS.md).
- Requires `python3` and the `claude` CLI on PATH; runs on your subscription (no API key).
