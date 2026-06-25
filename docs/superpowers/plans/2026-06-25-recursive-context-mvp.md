# recursive-context MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the pure-Python `rlm_query` helper + Superpowers skill that answers a question over an over-threshold corpus via a fixed, deterministic map-reduce executed through `claude -p` (subscription), returning a small answer without the corpus entering the orchestrator's context.

**Architecture:** A pure, unit-testable core (config → corpus → measure-gate → chunk → plan → prepass → schemas → reduce-assembly) produces a deterministic `Plan`; a thin execution layer (`model_call` → `SubprocessExecutor`) runs the plan's map/reduce calls via `claude -p` with bounded concurrency, retry, and a scrubbed subscription-only env; a CLI + `SKILL.md` wire it into Superpowers, and a journal captures calibration data. All non-determinism is confined to the single mocked `model_call` seam.

**Tech Stack:** Python 3.11+ (standard library only — `pathlib`, `glob`, `os`, `re`, `json`, `shutil`, `subprocess`, `concurrent.futures`, `dataclasses`, `argparse`). Dev/test: `pytest` (only dev dependency). The shipped helper has **zero** third-party dependencies.

**Design reference:** [`docs/superpowers/specs/2026-06-25-recursive-context-design.md`](../specs/2026-06-25-recursive-context-design.md) · rationale: [`docs/DECISIONS.md`](../../DECISIONS.md).

**Conventions for every task:** work on branch `feat/mvp` (created in Task 0). Run tests with `python -m pytest`. Commit only after the step's test passes. Commit messages end with the `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>` trailer. Never `git push`.

---

## File structure

```
recursive-context/
├── pyproject.toml                         # T0: dev tooling + pytest pythonpath
├── skill/
│   ├── plugin.json                        # T15
│   ├── SKILL.md                           # T14
│   └── scripts/rlm_query/
│       ├── __init__.py                    # T0
│       ├── __main__.py                    # T13
│       ├── cli.py                         # T13
│       ├── config.py                      # T1
│       ├── corpus.py                      # T2
│       ├── measure.py                     # T3
│       ├── chunker.py                     # T4
│       ├── planner.py                     # T5
│       ├── prepass.py                     # T6
│       ├── schemas.py                     # T7
│       ├── reduce.py                      # T8
│       ├── errors.py                      # T9
│       ├── model_call.py                  # T9
│       ├── executor.py                    # T10
│       └── journal.py                     # T11
├── tests/
│   ├── test_config.py  test_corpus.py  test_measure.py  test_chunker.py
│   ├── test_planner.py test_prepass.py test_schemas.py  test_reduce.py
│   ├── test_model_call.py test_executor.py test_journal.py
│   ├── test_determinism.py  test_cli.py
│   └── fixtures/corpus_large/             # T15 worked-example corpus (>50k tokens)
└── bench/bench_token_intake.py            # T15
```

**Responsibility per module** — each has one job: `config` (knobs + defaults), `corpus` (resolve globs → files+sizes), `measure` (the gate), `chunker` (deterministic block-respecting split), `planner` (chunks → `Plan`), `prepass` (keyword filter), `schemas` (validate map/reduce output), `reduce` (deterministic reduce-input assembly), `errors`/`model_call` (the `claude -p` seam), `executor` (bounded fan-out + retry), `journal` (calibration JSONL), `cli` (subcommands).

---

## Phase 1 — Pure deterministic core

### Task 0: Scaffold + branch

**Files:**
- Create: `pyproject.toml`, `skill/scripts/rlm_query/__init__.py`, `tests/__init__.py`

- [ ] **Step 1: Create the branch**

Run:
```bash
cd /Users/alan/Desktop/recursive-context && git checkout -b feat/mvp
```

- [ ] **Step 2: Create `pyproject.toml`**

```toml
[project]
name = "recursive-context"
version = "0.1.0"
description = "Portable RLM map-reduce helper (pure-Python) — Superpowers companion"
requires-python = ">=3.11"

[tool.pytest.ini_options]
pythonpath = ["skill/scripts"]
testpaths = ["tests"]
```

- [ ] **Step 3: Create package + test init files**

`skill/scripts/rlm_query/__init__.py`:
```python
"""rlm_query — pure-Python fixed map-reduce helper for recursive-context."""
```

`tests/__init__.py`:
```python
```

- [ ] **Step 4: Verify the harness runs (zero tests is OK)**

Run: `python -m pytest -q`
Expected: exits 0 with "no tests ran" (collection works, pythonpath resolves).

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml skill/scripts/rlm_query/__init__.py tests/__init__.py
git commit -m "chore: scaffold rlm_query package + pytest config

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 1: `config.py` — knobs + defaults

**Files:**
- Create: `skill/scripts/rlm_query/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write the failing test**

```python
from rlm_query.config import Config

def test_defaults_and_derived():
    c = Config()
    assert c.threshold_tokens == 50000
    assert c.chars_per_token == 4
    assert c.threshold_bytes == 200000          # 50000 * 4
    assert c.chunk_budget_tokens == 8000
    assert c.chunk_budget_chars == 32000        # 8000 * 4
    assert c.max_parallel == 5
    assert c.prepass_enabled is True
    assert c.effort_map == "medium" and c.effort_reduce == "high"
    assert c.journal_path == ".recursive-context/journal"

def test_from_overrides_partial():
    c = Config.from_overrides({"threshold_tokens": 10000, "prepass_enabled": False})
    assert c.threshold_tokens == 10000 and c.threshold_bytes == 40000
    assert c.prepass_enabled is False
    assert c.chunk_budget_tokens == 8000        # untouched default

def test_from_overrides_rejects_unknown_key():
    import pytest
    with pytest.raises(ValueError):
        Config.from_overrides({"nope": 1})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_config.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'rlm_query.config'`.

- [ ] **Step 3: Write minimal implementation**

```python
from __future__ import annotations
from dataclasses import dataclass, fields, replace

@dataclass(frozen=True)
class Config:
    threshold_tokens: int = 50000        # corpus-size gate (D3, provisional)
    chars_per_token: int = 4             # cheap token estimate
    chunk_budget_tokens: int = 8000      # per-chunk budget (D2, provisional)
    overlap_lines: int = 3               # window-fallback overlap
    prepass_enabled: bool = True
    max_parallel: int = 5                # shared-rate-pool aware
    model: str = "opus"
    effort_map: str = "medium"
    effort_reduce: str = "high"
    journal_path: str = ".recursive-context/journal"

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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_config.py -q`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/config.py tests/test_config.py
git commit -m "feat(config): Config dataclass with defaults + derived byte budgets

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 2: `corpus.py` — resolve globs → files + sizes

**Files:**
- Create: `skill/scripts/rlm_query/corpus.py`
- Test: `tests/test_corpus.py`

- [ ] **Step 1: Write the failing test**

```python
from rlm_query.corpus import resolve, total_bytes, read_files

def test_resolve_sorts_and_sizes(tmp_path):
    (tmp_path / "b.py").write_text("xx")       # 2 bytes
    (tmp_path / "a.py").write_text("yyyy")     # 4 bytes
    (tmp_path / "skip.txt").write_text("z")
    files = resolve(["*.py"], root=str(tmp_path))
    assert [p for p, _ in files] == ["a.py", "b.py"]   # sorted, root-relative
    assert dict(files) == {"a.py": 4, "b.py": 2}
    assert total_bytes(files) == 6

def test_read_files_returns_text_in_path_order(tmp_path):
    (tmp_path / "a.py").write_text("hello")
    out = read_files(["*.py"], root=str(tmp_path))
    assert out == [("a.py", "hello")]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_corpus.py -q`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Write minimal implementation**

```python
from __future__ import annotations
import glob, os

def resolve(globs: list[str], root: str = ".") -> list[tuple[str, int]]:
    seen: dict[str, int] = {}
    for pattern in globs:
        for abs_path in glob.glob(os.path.join(root, pattern), recursive=True):
            if os.path.isfile(abs_path):
                rel = os.path.relpath(abs_path, root)
                seen[rel] = os.path.getsize(abs_path)
    return sorted(seen.items())

def total_bytes(files: list[tuple[str, int]]) -> int:
    return sum(size for _, size in files)

def read_files(globs: list[str], root: str = ".") -> list[tuple[str, str]]:
    out = []
    for rel, _ in resolve(globs, root):
        with open(os.path.join(root, rel), "r", encoding="utf-8", errors="replace") as fh:
            out.append((rel, fh.read()))
    return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_corpus.py -q`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/corpus.py tests/test_corpus.py
git commit -m "feat(corpus): resolve globs to sorted (path,size); total_bytes; read_files

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 3: `measure.py` — the threshold gate

**Files:**
- Create: `skill/scripts/rlm_query/measure.py`
- Test: `tests/test_measure.py`

- [ ] **Step 1: Write the failing test**

```python
from rlm_query.config import Config
from rlm_query.measure import gate

def test_gate_under_threshold_does_not_fire():
    c = Config(threshold_tokens=10)          # threshold_bytes == 40
    v = gate(total_bytes=39, config=c)
    assert v["fired"] is False
    assert v["corpus_bytes"] == 39
    assert v["corpus_tokens_est"] == 9       # 39 // 4
    assert v["threshold_in_effect"] == 40

def test_gate_at_threshold_does_not_fire_strict_gt():
    c = Config(threshold_tokens=10)          # threshold_bytes == 40
    assert gate(total_bytes=40, config=c)["fired"] is False

def test_gate_over_threshold_fires():
    c = Config(threshold_tokens=10)
    assert gate(total_bytes=41, config=c)["fired"] is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_measure.py -q`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Write minimal implementation**

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_measure.py -q`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/measure.py tests/test_measure.py
git commit -m "feat(measure): mechanical corpus-size gate (strict > threshold)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 4: `chunker.py` — block-respecting greedy-pack with window fallback

**Files:**
- Create: `skill/scripts/rlm_query/chunker.py`
- Test: `tests/test_chunker.py`

- [ ] **Step 1: Write the failing tests**

```python
from rlm_query.chunker import Chunk, chunk_file, _window_split_indices

def test_empty_file_yields_no_chunks():
    assert chunk_file("a.py", "", content_type="code", budget_chars=100, overlap_lines=1) == []

def test_small_file_is_one_chunk_with_line_range():
    text = "line1\nline2\nline3"
    chunks = chunk_file("a.py", text, content_type="code", budget_chars=1000, overlap_lines=1)
    assert len(chunks) == 1
    c = chunks[0]
    assert c.chunk_id == "a.py#0000"
    assert (c.start_line, c.end_line) == (1, 3)
    assert c.text == text

def test_blank_line_units_pack_to_budget():
    # two ~6-char units separated by a blank; budget fits only one unit per chunk
    text = "aaaaa\n\nbbbbb"
    chunks = chunk_file("a.py", text, content_type="code", budget_chars=6, overlap_lines=0)
    assert [c.text for c in chunks] == ["aaaaa\n", "bbbbb"]
    assert [(c.start_line, c.end_line) for c in chunks] == [(1, 2), (3, 3)]

def test_oversized_unit_falls_back_to_window_split():
    text = "\n".join(["x" * 10 for _ in range(5)])   # one 5-line unit, 54 chars
    chunks = chunk_file("a.py", text, content_type="code", budget_chars=25, overlap_lines=0)
    # each window holds 2 lines (10 + 1 + 10 = 21 <= 25; adding a third exceeds)
    assert len(chunks) == 3
    assert chunks[0].text == "xxxxxxxxxx\nxxxxxxxxxx"

def test_never_splits_inside_a_fenced_block():
    text = "intro\n\n```\na\n\nb\n```\n\ntail"   # blank INSIDE the fence must not start a unit
    chunks = chunk_file("a.md", text, content_type="prose", budget_chars=1000, overlap_lines=0)
    joined = "\n".join(c.text for c in chunks)
    assert "```\na\n\nb\n```" in joined            # fence body kept intact

def test_window_split_indices_overlap_and_progress():
    lines = ["x" * 10 for _ in range(4)]           # 4 lines
    wins = _window_split_indices(lines, 0, 4, budget_chars=25, overlap_lines=1)
    # windows of 2 lines, overlapping by 1: [0,2), [1,3), [2,4)
    assert wins == [(0, 2), (1, 3), (2, 4)]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_chunker.py -q`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Write minimal implementation**

```python
from __future__ import annotations
import re
from dataclasses import dataclass

# Boundary signals: markdown headings and common top-level definition keywords.
DEF_RE = re.compile(
    r"^\s{0,3}(#{1,6}\s|def\s|class\s|(export\s+)?(async\s+)?function\b|"
    r"func\s|fn\s|public\s|private\s|protected\s|interface\s|struct\s|type\s)"
)

@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    path: str
    start_line: int     # 1-indexed inclusive
    end_line: int       # 1-indexed inclusive
    text: str
    content_type: str

def _fence_mask(lines: list[str]) -> list[bool]:
    """Mark lines that are inside (or delimit) a ``` fenced block."""
    mask = [False] * len(lines)
    in_fence = False
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("```"):
            mask[i] = True
            in_fence = not in_fence
        else:
            mask[i] = in_fence
    return mask

def _unit_starts(lines: list[str], fence: list[bool]) -> list[int]:
    """0-indexed start of each unit: after a blank line, or at a def/heading line.
    Never inside a fence."""
    starts = [0]
    for i in range(1, len(lines)):
        if fence[i]:
            continue
        after_blank = lines[i - 1].strip() == "" and lines[i].strip() != ""
        if after_blank or DEF_RE.match(lines[i]):
            starts.append(i)
    return sorted(set(starts))

def _units(lines: list[str]) -> list[tuple[int, int]]:
    starts = _unit_starts(lines, _fence_mask(lines))
    return [(s, starts[k + 1] if k + 1 < len(starts) else len(lines))
            for k, s in enumerate(starts)]

def _window_split_indices(lines, s, e, budget_chars, overlap_lines):
    """Split line range [s, e) into windows <= budget_chars, overlapping by overlap_lines."""
    windows, i = [], s
    while i < e:
        j, cur = i, 0
        while j < e:
            add = len(lines[j]) + (1 if j > i else 0)
            if cur + add > budget_chars and j > i:
                break
            cur += add
            j += 1
        windows.append((i, j))
        if j >= e:
            break
        i = max(j - overlap_lines, i + 1)   # advance with overlap; guarantee progress
    return windows

def chunk_file(path, text, *, content_type, budget_chars, overlap_lines):
    if text == "":
        return []
    lines = text.split("\n")
    groups: list[tuple[int, int]] = []
    cur_s = cur_e = None
    cur_len = 0
    for (s, e) in _units(lines):
        ulen = len("\n".join(lines[s:e]))
        if ulen > budget_chars:
            if cur_s is not None:
                groups.append((cur_s, cur_e)); cur_s = cur_e = None; cur_len = 0
            groups.extend(_window_split_indices(lines, s, e, budget_chars, overlap_lines))
            continue
        if cur_s is None:
            cur_s, cur_e, cur_len = s, e, ulen
        elif cur_len + 1 + ulen <= budget_chars:
            cur_e, cur_len = e, cur_len + 1 + ulen
        else:
            groups.append((cur_s, cur_e))
            cur_s, cur_e, cur_len = s, e, ulen
    if cur_s is not None:
        groups.append((cur_s, cur_e))
    return [
        Chunk(chunk_id=f"{path}#{i:04d}", path=path,
              start_line=s + 1, end_line=e, text="\n".join(lines[s:e]),
              content_type=content_type)
        for i, (s, e) in enumerate(groups)
    ]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_chunker.py -q`
Expected: PASS (6 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/chunker.py tests/test_chunker.py
git commit -m "feat(chunker): block-respecting greedy-pack chunker with window fallback

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 5: `planner.py` — chunks → Plan

**Files:**
- Create: `skill/scripts/rlm_query/planner.py`
- Test: `tests/test_planner.py`

- [ ] **Step 1: Write the failing test**

```python
from rlm_query.config import Config
from rlm_query.chunker import Chunk
from rlm_query.planner import content_type_for, chunk_corpus, build_plan, MapTask, Plan

def test_content_type_by_extension():
    assert content_type_for("a.py") == "code"
    assert content_type_for("README.md") == "prose"
    assert content_type_for("data.bin") == "generic"

def test_chunk_corpus_assigns_global_order_and_ids():
    files = [("a.py", "aaa"), ("b.py", "bbb")]
    chunks = chunk_corpus(files, Config(chunk_budget_tokens=1000))
    assert [c.chunk_id for c in chunks] == ["a.py#0000", "b.py#0000"]
    assert [c.content_type for c in chunks] == ["code", "code"]

def test_build_plan_one_maptask_per_chunk_in_order():
    chunks = [Chunk("a.py#0000", "a.py", 1, 1, "code here", "code")]
    plan = build_plan(chunks, "what does this do?", Config())
    assert isinstance(plan, Plan)
    assert [t.chunk_id for t in plan.map_tasks] == ["a.py#0000"]
    assert "what does this do?" in plan.map_tasks[0].prompt
    assert "code here" in plan.map_tasks[0].prompt
    assert "what does this do?" in plan.reduce_prompt
    assert plan.meta["chunk_count"] == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_planner.py -q`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Write minimal implementation**

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_planner.py -q`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/planner.py tests/test_planner.py
git commit -m "feat(planner): content-type detection, chunk_corpus, build_plan with prompts

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 6: `prepass.py` — keyword relevance filter

**Files:**
- Create: `skill/scripts/rlm_query/prepass.py`
- Test: `tests/test_prepass.py`

- [ ] **Step 1: Write the failing test**

```python
from rlm_query.config import Config
from rlm_query.chunker import Chunk
from rlm_query.prepass import keywords, select

def _chunk(cid, text):
    return Chunk(cid, "a.py", 1, 1, text, "code")

def test_keywords_strips_stopwords_and_short_tokens():
    assert keywords("How does the login flow work?") == {"login", "flow", "work"}

def test_select_keeps_matching_chunks_only():
    chunks = [_chunk("a#0", "the login handler validates tokens"),
              _chunk("a#1", "unrelated math utilities")]
    out = select(chunks, "login flow", Config())
    assert [c.chunk_id for c in out] == ["a#0"]

def test_select_disabled_returns_all():
    chunks = [_chunk("a#0", "x"), _chunk("a#1", "y")]
    out = select(chunks, "login", Config(prepass_enabled=False))
    assert [c.chunk_id for c in out] == ["a#0", "a#1"]

def test_select_no_match_falls_back_to_all():
    # never starve the map stage: if nothing matches, keep all chunks
    chunks = [_chunk("a#0", "x"), _chunk("a#1", "y")]
    out = select(chunks, "login", Config())
    assert [c.chunk_id for c in out] == ["a#0", "a#1"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_prepass.py -q`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Write minimal implementation**

```python
from __future__ import annotations
import re
from .config import Config
from .chunker import Chunk

_STOP = {"the", "a", "an", "of", "to", "and", "or", "is", "are", "do", "does",
         "how", "what", "why", "in", "on", "for", "with", "this", "that"}

def keywords(question: str) -> set[str]:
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
```

> Note: `keywords("How does the login flow work?")` → `how` dropped (len ≤ 3), `does`/`the` dropped (stopwords), leaving `{login, flow, work}` (each len > 3, not a stopword).

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_prepass.py -q`
Expected: PASS (4 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/prepass.py tests/test_prepass.py
git commit -m "feat(prepass): deterministic keyword filter with map-all fallback

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 7: `schemas.py` — validate map/reduce output

**Files:**
- Create: `skill/scripts/rlm_query/schemas.py`
- Test: `tests/test_schemas.py`

- [ ] **Step 1: Write the failing test**

```python
from rlm_query.schemas import MAP_SCHEMA, REDUCE_SCHEMA, validate

def test_valid_map_output():
    ok, err = validate({"chunk_id": "a#0", "relevant": True,
                        "findings": [{"claim": "c", "evidence_span": "e"}]}, MAP_SCHEMA)
    assert ok and err is None

def test_map_output_missing_required_key():
    ok, err = validate({"chunk_id": "a#0", "relevant": True}, MAP_SCHEMA)
    assert not ok and "findings" in err

def test_map_output_wrong_type():
    ok, err = validate({"chunk_id": "a#0", "relevant": "yes", "findings": []}, MAP_SCHEMA)
    assert not ok and "relevant" in err

def test_valid_reduce_output():
    ok, err = validate({"answer": "x", "citations": [], "coverage_note": ""}, REDUCE_SCHEMA)
    assert ok and err is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_schemas.py -q`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Write minimal implementation**

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_schemas.py -q`
Expected: PASS (4 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/schemas.py tests/test_schemas.py
git commit -m "feat(schemas): zero-dep validator for map/reduce output

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 8: `reduce.py` — deterministic reduce-input assembly

**Files:**
- Create: `skill/scripts/rlm_query/reduce.py`
- Test: `tests/test_reduce.py`

> `MapResult` is defined here (used again by the executor in Task 10).

- [ ] **Step 1: Write the failing test**

```python
from rlm_query.reduce import MapResult, assemble_reduce_input

def test_assembly_is_ordered_by_chunk_id_and_includes_findings():
    results = [
        MapResult("a#0001", True, {"chunk_id": "a#0001", "relevant": True,
                                   "findings": [{"claim": "second", "evidence_span": "s2"}]}, None),
        MapResult("a#0000", True, {"chunk_id": "a#0000", "relevant": True,
                                   "findings": [{"claim": "first", "evidence_span": "s1"}]}, None),
    ]
    text = assemble_reduce_input(results)
    assert text.index("a#0000") < text.index("a#0001")     # sorted by chunk_id
    assert "first" in text and "second" in text

def test_assembly_notes_errored_chunks_and_skips_irrelevant():
    results = [
        MapResult("a#0000", False, None, "timeout"),
        MapResult("a#0001", True, {"chunk_id": "a#0001", "relevant": False, "findings": []}, None),
    ]
    text = assemble_reduce_input(results)
    assert "a#0000" in text and "ERROR" in text
    assert "no relevant findings" in text.lower() or "a#0001" not in text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_reduce.py -q`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Write minimal implementation**

```python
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
    return "\n".join(lines)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_reduce.py -q`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/reduce.py tests/test_reduce.py
git commit -m "feat(reduce): deterministic, chunk-id-ordered reduce-input assembly

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 9 (determinism gate): `tests/test_determinism.py`

**Files:**
- Test: `tests/test_determinism.py` (no new source — asserts the scaffold property across Tasks 4–6)

- [ ] **Step 1: Write the failing test**

```python
from rlm_query.config import Config
from rlm_query.planner import chunk_corpus, build_plan
from rlm_query.prepass import select

CORPUS = [("a.py", "def f():\n    return 1\n\ndef g():\n    return 2\n"),
          ("b.md", "# Title\n\nbody paragraph one\n\nbody paragraph two\n")]

def _scaffold(question, config):
    chunks = chunk_corpus(CORPUS, config)
    selected = select(chunks, question, config)
    plan = build_plan(selected, question, config)
    return ([(c.chunk_id, c.start_line, c.end_line) for c in chunks],
            [c.chunk_id for c in selected],
            [t.chunk_id for t in plan.map_tasks])

def test_scaffold_is_identical_across_runs():
    cfg = Config(chunk_budget_tokens=5)        # force multiple chunks
    a = _scaffold("what do the functions return?", cfg)
    b = _scaffold("what do the functions return?", cfg)
    assert a == b                              # identical chunking + fan-out plan
```

- [ ] **Step 2: Run test to verify it passes immediately** (the property should already hold)

Run: `python -m pytest tests/test_determinism.py -q`
Expected: PASS (1 passed). *If it fails, a pure module has hidden nondeterminism — fix before proceeding.*

- [ ] **Step 3: Commit**

```bash
git add tests/test_determinism.py
git commit -m "test(determinism): assert identical chunking + fan-out plan across runs

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

- [ ] **Step 4: Run the full suite (Phase 1 green checkpoint)**

Run: `python -m pytest -q`
Expected: PASS (all Phase-1 tests green).

---

## Phase 2 — Execution layer (`claude -p` seam)

### Task 10: `errors.py` + `model_call.py` — the subscription-safe `claude -p` seam

**Files:**
- Create: `skill/scripts/rlm_query/errors.py`, `skill/scripts/rlm_query/model_call.py`
- Test: `tests/test_model_call.py`

- [ ] **Step 1: Write the failing test**

```python
import pytest
from rlm_query.errors import ClaudeNotFound, BadModelOutput
from rlm_query import model_call as mc

def test_clean_env_scrubs_billing_vars_and_clears_claudecode():
    src = {"ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t",
           "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDECODE": "1", "PATH": "/usr/bin"}
    env = mc._clean_env(src)
    assert "ANTHROPIC_API_KEY" not in env
    assert "ANTHROPIC_AUTH_TOKEN" not in env
    assert "CLAUDE_CODE_USE_BEDROCK" not in env
    assert env["CLAUDECODE"] == ""             # cleared, not removed (dodge nested-session abort)
    assert env["PATH"] == "/usr/bin"

def test_build_argv_minimal_and_never_bare():
    argv = mc.build_argv("PROMPT", model="opus", system_prompt="SYS", effort="medium")
    assert argv[0] == "claude" and "-p" in argv and "PROMPT" in argv
    assert "--output-format" in argv and "json" in argv
    assert "--model" in argv and "opus" in argv
    assert "--system-prompt" in argv and "SYS" in argv
    assert "--strict-mcp-config" in argv
    assert "--bare" not in argv                # forbidden: would break subscription auth

def test_run_claude_parses_result_json():
    fake = lambda argv, env, timeout: type("R", (), {
        "returncode": 0,
        "stdout": '{"result": "hello", "usage": {"output_tokens": 3}}',
        "stderr": "",
    })()
    out = mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                        timeout=60, _runner=fake, _which=lambda _: "/usr/bin/claude")
    assert out["result"] == "hello"
    assert out["usage"] == {"output_tokens": 3}

def test_run_claude_raises_when_cli_missing():
    with pytest.raises(ClaudeNotFound):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=60, _runner=None, _which=lambda _: None)

def test_run_claude_raises_on_bad_json():
    fake = lambda argv, env, timeout: type("R", (), {
        "returncode": 0, "stdout": "not json", "stderr": ""})()
    with pytest.raises(BadModelOutput):
        mc.run_claude("hi", model="opus", system_prompt="s", effort="medium",
                      timeout=60, _runner=fake, _which=lambda _: "/usr/bin/claude")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_model_call.py -q`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Write minimal implementations**

`errors.py`:
```python
class RlmError(Exception):
    """Base error for rlm_query."""

class ClaudeNotFound(RlmError):
    """The `claude` CLI is not on PATH."""

class AuthError(RlmError):
    """Model call failed for an auth/credential reason."""

class BadModelOutput(RlmError):
    """The model returned output that could not be parsed/validated."""

class MapFailed(RlmError):
    """A map call failed after retries."""
```

`model_call.py`:
```python
from __future__ import annotations
import json, os, shutil, subprocess
from .errors import ClaudeNotFound, BadModelOutput

# Vars that route Claude Code to METERED API billing — scrubbed to force subscription auth.
_BILLING_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                 "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")

def _clean_env(src: dict | None = None) -> dict:
    env = dict(os.environ if src is None else src)
    for v in _BILLING_VARS:
        env.pop(v, None)
    env["CLAUDECODE"] = ""          # clear (not remove) to dodge the nested-session abort
    return env

def build_argv(prompt: str, *, model: str, system_prompt: str, effort: str) -> list[str]:
    # NOTE: --bare is intentionally NEVER used (it falls back to API-key auth).
    # `effort` is carried for the executor's accounting; exact CLI effort flag is pinned
    # during integration — see plan Task 10 note.
    return [
        "claude", "-p", prompt,
        "--model", model,
        "--output-format", "json",
        "--max-turns", "1",
        "--system-prompt", system_prompt,
        "--strict-mcp-config",
    ]

def run_claude(prompt: str, *, model: str, system_prompt: str, effort: str,
               timeout: int, _runner=subprocess.run, _which=shutil.which) -> dict:
    if _which("claude") is None:
        raise ClaudeNotFound("the `claude` CLI is not on PATH")
    argv = build_argv(prompt, model=model, system_prompt=system_prompt, effort=effort)
    proc = _runner(argv, env=_clean_env(), timeout=timeout)
    try:
        payload = json.loads(proc.stdout)
        return {"result": payload["result"], "usage": payload.get("usage", {})}
    except (ValueError, KeyError, TypeError) as exc:
        raise BadModelOutput(f"could not parse claude -p output: {exc}") from exc
```

> **Integration note (resolve when wiring real `claude`):** confirm the exact effort/thinking flag for `claude -p` and the real `--output-format json` envelope keys against `claude --help`; adjust `build_argv`/parsing if they differ. The dependency-injected `_runner`/`_which` keep this unit fully testable offline.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_model_call.py -q`
Expected: PASS (5 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/errors.py skill/scripts/rlm_query/model_call.py tests/test_model_call.py
git commit -m "feat(model_call): subscription-safe claude -p seam (env scrub, no --bare, injectable)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 11: `executor.py` — bounded fan-out + retry + reduce

**Files:**
- Create: `skill/scripts/rlm_query/executor.py`
- Test: `tests/test_executor.py`

- [ ] **Step 1: Write the failing test**

```python
import json
from rlm_query.config import Config
from rlm_query.planner import build_plan
from rlm_query.chunker import Chunk
from rlm_query.executor import SubprocessExecutor, ReduceResult

def _plan(question, *chunks):
    return build_plan(list(chunks), question, Config(max_parallel=2))

def test_execute_maps_then_reduces_with_fake_model():
    chunks = [Chunk("a#0000", "a.py", 1, 1, "login handler", "code")]
    plan = _plan("login", *chunks)

    def fake_model(prompt, **kw):
        if "PER-CHUNK FINDINGS" in prompt:      # reduce call
            return {"result": json.dumps({"answer": "it logs in",
                    "citations": [{"chunk_id": "a#0000", "span": "login handler"}],
                    "coverage_note": "full"}), "usage": {"output_tokens": 5}}
        return {"result": json.dumps({"chunk_id": "a#0000", "relevant": True,
                "findings": [{"claim": "handles login", "evidence_span": "login handler"}]}),
                "usage": {"output_tokens": 4}}

    res = SubprocessExecutor(Config(), model_call=fake_model).execute(plan)
    assert isinstance(res, ReduceResult)
    assert res.answer == "it logs in"
    assert res.citations == [{"chunk_id": "a#0000", "span": "login handler"}]

def test_failing_map_is_recorded_not_dropped():
    chunks = [Chunk("a#0000", "a.py", 1, 1, "x", "code")]
    plan = _plan("q", *chunks)
    calls = {"n": 0}

    def flaky(prompt, **kw):
        if "PER-CHUNK FINDINGS" in prompt:
            return {"result": json.dumps({"answer": "partial", "citations": [],
                    "coverage_note": "1 chunk errored"}), "usage": {}}
        calls["n"] += 1
        raise RuntimeError("boom")              # always fails → exhausts retries

    res = SubprocessExecutor(Config(max_retries=2), model_call=flaky).execute(plan)
    assert calls["n"] == 2                       # retried, then gave up
    assert "errored" in res.coverage_note.lower()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_executor.py -q`
Expected: FAIL — `ModuleNotFoundError`, and `Config` has no `max_retries`.

- [ ] **Step 3a: Add `max_retries` to Config**

Modify `skill/scripts/rlm_query/config.py` — add field after `max_parallel`:
```python
    max_retries: int = 2                 # bounded retry for transient map failures
```

- [ ] **Step 3b: Write the executor**

```python
from __future__ import annotations
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from .config import Config
from .planner import Plan
from .reduce import MapResult, assemble_reduce_input
from .schemas import MAP_SCHEMA, REDUCE_SCHEMA, validate
from .model_call import run_claude
from .errors import BadModelOutput

@dataclass(frozen=True)
class ReduceResult:
    answer: str
    citations: list
    coverage_note: str
    usage: dict

class SubprocessExecutor:
    def __init__(self, config: Config, model_call=run_claude):
        self.config = config
        self.model_call = model_call

    def _one_map(self, task) -> MapResult:
        last = "unknown"
        for _ in range(self.config.max_retries):
            try:
                out = self.model_call(task.prompt, model=self.config.model,
                                      system_prompt="Extract relevant findings as JSON.",
                                      effort=self.config.effort_map, timeout=120)
                data = json.loads(out["result"])
                ok, err = validate(data, MAP_SCHEMA)
                if not ok:
                    last = f"schema: {err}"; continue
                return MapResult(task.chunk_id, True, data, None)
            except Exception as exc:               # transient/parse/model error → retry
                last = str(exc)
        return MapResult(task.chunk_id, False, None, last)

    def execute(self, plan: Plan) -> ReduceResult:
        with ThreadPoolExecutor(max_workers=self.config.max_parallel) as pool:
            map_results = list(pool.map(self._one_map, plan.map_tasks))
        reduce_input = assemble_reduce_input(map_results)
        errored = [r.chunk_id for r in map_results if not r.ok]
        out = self.model_call(plan.reduce_prompt + "\n\n" + reduce_input,
                              model=self.config.model,
                              system_prompt="Synthesize a final answer as JSON.",
                              effort=self.config.effort_reduce, timeout=180)
        data = json.loads(out["result"])
        ok, err = validate(data, REDUCE_SCHEMA)
        if not ok:
            raise BadModelOutput(f"reduce output invalid: {err}")
        note = data["coverage_note"]
        if errored:
            note = (note + f" [{len(errored)} chunk(s) errored: {','.join(errored)}]").strip()
        return ReduceResult(answer=data["answer"], citations=data["citations"],
                            coverage_note=note, usage=out.get("usage", {}))
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_executor.py tests/test_config.py -q`
Expected: PASS (executor 2 + config 3).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/executor.py skill/scripts/rlm_query/config.py tests/test_executor.py
git commit -m "feat(executor): bounded ThreadPool fan-out, retry, schema-validate, coverage_note

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 12: `journal.py` — calibration JSONL (git-ignored)

**Files:**
- Create: `skill/scripts/rlm_query/journal.py`
- Test: `tests/test_journal.py`

- [ ] **Step 1: Write the failing test**

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_journal.py -q`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Write minimal implementation**

```python
from __future__ import annotations
import json, os

def append(record: dict, journal_path: str) -> None:
    os.makedirs(journal_path, exist_ok=True)
    target = os.path.join(journal_path, "runs.jsonl")
    with open(target, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_journal.py -q`
Expected: PASS (1 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/journal.py tests/test_journal.py
git commit -m "feat(journal): append calibration records as JSONL to the journal path

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Phase 3 — CLI, skill, packaging, worked example

### Task 13: `cli.py` + `__main__.py` — `measure` and `run` subcommands

**Files:**
- Create: `skill/scripts/rlm_query/cli.py`, `skill/scripts/rlm_query/__main__.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1: Write the failing test**

```python
import json
from rlm_query.cli import main

def test_measure_under_threshold_prints_read_directly(tmp_path, capsys):
    (tmp_path / "a.py").write_text("x" * 10)
    rc = main(["measure", "*.py", "--root", str(tmp_path), "--threshold-tokens", "100"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is False and out["corpus_bytes"] == 10

def test_run_under_threshold_short_circuits_without_calling_executor(tmp_path, capsys):
    (tmp_path / "a.py").write_text("x" * 10)
    called = {"executor": False}

    def boom_factory(cfg):
        called["executor"] = True
        raise AssertionError("executor must not run under threshold")

    rc = main(["run", "*.py", "--question", "q", "--root", str(tmp_path),
               "--threshold-tokens", "100", "--journal", str(tmp_path / "j")],
              _executor_factory=boom_factory)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is False and called["executor"] is False

def test_run_over_threshold_invokes_executor_and_prints_answer(tmp_path, capsys):
    (tmp_path / "a.py").write_text("login handler\n" * 50)   # > threshold below

    class FakeExec:
        def __init__(self, cfg): pass
        def execute(self, plan):
            from rlm_query.executor import ReduceResult
            return ReduceResult("the answer", [{"chunk_id": "a.py#0000", "span": "login"}],
                                "full", {"output_tokens": 7})

    rc = main(["run", "*.py", "--question", "login", "--root", str(tmp_path),
               "--threshold-tokens", "1", "--journal", str(tmp_path / "j")],
              _executor_factory=lambda cfg: FakeExec(cfg))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is True and out["answer"] == "the answer"
    assert out["tokens_saved_est"] > 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_cli.py -q`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Write minimal implementation**

`cli.py`:
```python
from __future__ import annotations
import argparse, json, sys
from .config import Config
from .corpus import resolve, total_bytes, read_files
from .measure import gate
from .planner import chunk_corpus, build_plan
from .prepass import select
from .executor import SubprocessExecutor
from . import journal as journal_mod

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="rlm_query")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("measure", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("globs", nargs="+")
        sp.add_argument("--root", default=".")
        sp.add_argument("--threshold-tokens", type=int, default=None)
        if name == "run":
            sp.add_argument("--question", required=True)
            sp.add_argument("--journal", default=None)
    return p

def _config(args) -> Config:
    overrides = {}
    if args.threshold_tokens is not None:
        overrides["threshold_tokens"] = args.threshold_tokens
    return Config.from_overrides(overrides)

def main(argv=None, *, _executor_factory=lambda cfg: SubprocessExecutor(cfg)) -> int:
    args = _build_parser().parse_args(argv)
    cfg = _config(args)
    files = resolve(args.globs, root=args.root)
    verdict = gate(total_bytes(files), cfg)

    if args.cmd == "measure":
        print(json.dumps(verdict, sort_keys=True))
        return 0

    # cmd == "run"
    if not verdict["fired"]:
        verdict["action"] = "read_directly"
        print(json.dumps(verdict, sort_keys=True))
        return 0

    texts = read_files(args.globs, root=args.root)
    chunks = chunk_corpus(texts, cfg)
    selected = select(chunks, args.question, cfg)
    plan = build_plan(selected, args.question, cfg)
    result = _executor_factory(cfg).execute(plan)

    answer_tokens = len(result.answer) // cfg.chars_per_token
    record = {**verdict, "chunk_count": len(chunks), "prepass_survivors": len(selected),
              "fanout_count": len(plan.map_tasks), "orchestrator_tokens_in": answer_tokens,
              "tokens_saved_est": verdict["corpus_tokens_est"] - answer_tokens}
    if args.journal:
        journal_mod.append(record, args.journal)
    out = {**record, "answer": result.answer, "citations": result.citations,
           "coverage_note": result.coverage_note}
    print(json.dumps(out, sort_keys=True))
    return 0
```

`__main__.py`:
```python
import sys
from .cli import main
sys.exit(main())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_cli.py -q`
Expected: PASS (3 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/scripts/rlm_query/cli.py skill/scripts/rlm_query/__main__.py tests/test_cli.py
git commit -m "feat(cli): measure + run subcommands; run gates, fans out, journals, prints answer

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 14: `SKILL.md` — the Superpowers skill

**Files:**
- Create: `skill/SKILL.md`
- Test: `tests/test_skill_md.py` (structural sanity)

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path

def test_skill_md_has_frontmatter_and_invocation():
    text = Path("skill/SKILL.md").read_text()
    assert text.startswith("---")
    assert "name: recursive-context" in text
    assert "description:" in text
    assert "python -m rlm_query measure" in text
    assert "python -m rlm_query run" in text
    assert "CLAUDE_PLUGIN_ROOT" in text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_skill_md.py -q`
Expected: FAIL — `FileNotFoundError`.

- [ ] **Step 3: Write `skill/SKILL.md`**

```markdown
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
Let `H="$CLAUDE_PLUGIN_ROOT/skill/scripts"` (the helper package lives there).

1. **Gate (mechanical, always first):**
   ```bash
   PYTHONPATH="$H" python -m rlm_query measure <globs> --root <dir>
   ```
   If the JSON shows `"fired": false`, read the file(s) normally — the corpus is small enough.

2. **Query (only when `fired` is true):**
   ```bash
   PYTHONPATH="$H" python -m rlm_query run <globs> --root <dir> --question "<your question>" --journal .recursive-context/journal
   ```
   Use the returned `answer` + `citations`. Do not paste the corpus into your context.

## Notes
- This is a leaf capability the Superpowers loop *invokes*; it never takes over orchestration.
- Threshold and chunk size are configurable and journaled for calibration (see the project's DECISIONS.md).
- Requires `python3` and the `claude` CLI on PATH; runs on your subscription (no API key).
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_skill_md.py -q`
Expected: PASS (1 passed).

- [ ] **Step 5: Commit**

```bash
git add skill/SKILL.md tests/test_skill_md.py
git commit -m "feat(skill): SKILL.md — gate-first invocation discipline for recursive-context

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

### Task 15: Packaging + worked example + README

**Files:**
- Create: `skill/plugin.json`, `tests/fixtures/corpus_large/` (generated), `bench/bench_token_intake.py`, `README.md`
- Test: `tests/test_bench.py`

- [ ] **Step 1: Create `skill/plugin.json`**

```json
{
  "name": "recursive-context",
  "version": "0.1.0",
  "description": "Portable RLM map-reduce helper — query corpora larger than your context window without ingesting them.",
  "author": "PartlyWhole"
}
```

- [ ] **Step 2: Generate the worked-example fixture (one-off script)**

Run (creates a self-contained >50k-token / >200KB multi-file corpus deterministically):
```bash
python - <<'PY'
import os
base = "tests/fixtures/corpus_large"
os.makedirs(base, exist_ok=True)
for n in range(8):
    body = []
    for f in range(400):
        body.append(
            f"def feature_{n}_{f}(x):\n"
            f"    # module {n} feature {f}: computes a value and returns it\n"
            f"    result = x + {f}\n"
            f"    return result\n")
    open(f"{base}/module_{n}.py", "w").write("\n".join(body))
total = sum(os.path.getsize(f"{base}/{p}") for p in os.listdir(base))
print("fixture bytes:", total)
PY
```
Expected: `fixture bytes:` prints a value > 200000 (≈ 374 KB), so the fixture exceeds the ~200 KB (50k-token) threshold.

- [ ] **Step 3: Write the failing benchmark test**

`tests/test_bench.py`:
```python
import json
from rlm_query.cli import main
from rlm_query.executor import ReduceResult

class FakeExec:
    def __init__(self, cfg): pass
    def execute(self, plan):
        return ReduceResult("feature_3_7 adds 7 to its input",
                            [{"chunk_id": plan.map_tasks[0].chunk_id, "span": "return x + 7"}],
                            "full", {"output_tokens": 9})

def test_worked_example_reduces_orchestrator_intake(capsys):
    rc = main(["run", "module_*.py", "--root", "tests/fixtures/corpus_large",
               "--question", "what does feature_3_7 return?", "--threshold-tokens", "50000",
               "--journal", ".recursive-context/journal"],
              _executor_factory=lambda cfg: FakeExec(cfg))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is True
    # the orchestrator would have ingested the whole corpus; instead it gets a tiny answer
    assert out["orchestrator_tokens_in"] < out["corpus_tokens_est"] / 20
    assert out["tokens_saved_est"] > 10000
```

- [ ] **Step 4: Run test to verify it passes** (fixture from Step 2 must exist)

Run: `python -m pytest tests/test_bench.py -q`
Expected: PASS (1 passed) — demonstrates the MVP "reduce orchestrator token intake" criterion.

- [ ] **Step 5: Write `bench/bench_token_intake.py`** (runnable demo wrapper)

```python
"""Run the worked example end-to-end against the fixture and print the intake reduction.
With a live `claude` on PATH this exercises real map-reduce; otherwise pass --fake."""
import json, sys
from rlm_query.cli import main

if __name__ == "__main__":
    argv = ["run", "module_*.py", "--root", "tests/fixtures/corpus_large",
            "--question", "what does feature_3_7 return?",
            "--threshold-tokens", "50000", "--journal", ".recursive-context/journal"]
    sys.exit(main(argv))
```

- [ ] **Step 6: Write `README.md`**

````markdown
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
PYTHONPATH=skill/scripts python -m rlm_query measure "tests/fixtures/corpus_large/*.py" --threshold-tokens 50000
# → {"fired": true, ...}  (the fixture exceeds the threshold)

PYTHONPATH=skill/scripts python bench/bench_token_intake.py
# → a small answer + tokens_saved_est, with the corpus never entering the orchestrator's context
```

## How it works
corpus → measure-gate → chunk (block-respecting) → keyword pre-pass → map (parallel `claude -p`) → reduce → small
answer. Determinism lives in the pure planner; calibration data is journaled to a git-ignored path.
````

- [ ] **Step 7: Run the full suite (final green checkpoint)**

Run: `python -m pytest -q`
Expected: PASS (all tests across all phases green).

- [ ] **Step 8: Commit**

```bash
git add skill/plugin.json bench/ README.md tests/test_bench.py tests/fixtures/
git commit -m "feat(package): plugin.json, worked-example fixture + benchmark, README

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-review (plan vs. spec)

**Spec coverage:**
- §4/§7 architecture + data flow → Tasks 1–13 (full pipeline) + §isolation preserved by the CLI `run` short-circuit and the subprocess seam.
- §5 module layout → every module has a task (config T1, corpus T2, measure T3, chunker T4, planner T5, prepass T6, schemas T7, reduce T8, errors/model_call T10, executor T11, journal T12, cli/__main__ T13).
- §6 contracts → `Config`(T1), `Chunk`(T4), `MapTask`/`Plan`(T5), `MapResult`(T8), `ReduceResult`(T11), `Executor`(T11), schemas(T7).
- §8 model-call seam (env scrub, no `--bare`, CLAUDECODE cleared, injectable) → T10.
- §9 config surface → T1 (+ `max_retries` added in T11).
- §10 determinism + testing → T9 determinism gate + per-module unit tests; T15 token-intake benchmark.
- §11 observability/privacy → T12 journal; `.gitignore` already ignores `.recursive-context/`.
- §12 skill behavior (gate-first) → T14.
- §13 packaging (own plugin) → T15 `plugin.json` + README install section.
- §14 worked example (>50k corpus) → T15 fixture + benchmark.
- §15 acceptance mapping → covered by the above; intake-reduction asserted in T15.

**Placeholder scan:** No "TBD/TODO/implement later". The two `> integration note` items (T10) are explicit, scoped follow-ups (verify exact `claude -p` effort flag + JSON envelope against the live CLI) listed in spec §16 as planning-level — they do not block any test, since `model_call` is dependency-injected and fully unit-tested offline. Flagged, not hidden.

**Type consistency:** `Config` fields referenced in later tasks (`chunk_budget_chars`, `threshold_bytes`, `max_parallel`, `max_retries`, `effort_map/effort_reduce`, `model`) all defined in T1/T11. `MapResult` defined once (T8), imported by executor (T11). `ReduceResult` defined T11, used by CLI (T13) and bench (T15). `Plan.map_tasks`/`reduce_prompt`/`meta` consistent T5→T11→T13. `validate()` signature `(obj, schema) -> (ok, err)` consistent T7→T11. Chunk id format `f"{path}#{i:04d}"` consistent T4→tests.

No gaps found.

---

## Execution handoff

After the plan is approved, two execution options (see the skill prompt). Build happens on branch `feat/mvp`; full suite green + commit at each task; **no push without explicit per-push authorization.**
