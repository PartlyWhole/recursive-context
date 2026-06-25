# recursive-context — Design Spec (MVP)

**Status:** Validated design, ready for `writing-plans`.
**Last updated:** 2026-06-25
**Rationale ledger:** see [`docs/DECISIONS.md`](../../DECISIONS.md) (evergreen ADR log, decisions **D1–D4**). This spec
is the build-facing "what + how"; DECISIONS.md is the "why." Where they overlap, DECISIONS.md is authoritative on
rationale and this spec is authoritative on structure.

---

## 1. Summary

`recursive-context` is a portable RLM (Recursive Language Model) capability that ships as a companion plugin for the
Superpowers agent framework. It lets a Superpowers-equipped coding agent read and reason over corpora **larger than is
healthy for its context window** — not by ingesting them, but by treating a large input as external data and querying
it through a **fixed, deterministic map-reduce** that returns a small answer. The orchestrator never ingests the corpus;
only a metadata-sized result crosses back.

It is **two artifacts**: a Superpowers **skill** (`SKILL.md`, the discipline + invocation) backed by a pure-Python
**helper** (`rlm_query`, the fixed map-reduce engine). The helper runs each map/reduce model call by shelling out to
`claude -p` (Claude Code headless mode) on the user's **subscription** — no API key.

## 2. Goal & MVP scope

Smallest thing that is genuinely portable, configurable, and documented. **In scope:** the fixed-scaffold map-reduce,
the threshold gate, the `claude -p` executor behind a seam, the journal/calibration loop, the skill wiring, packaging
into the fork's marketplace, a README + one worked example. **Out of scope (non-goals):** persistent/cross-session
memory, multi-provider routing, an adaptive complexity classifier, model tiering, deep (>2-level) recursion, a
model-decided-decomposition escape hatch (deferred), any drift toward a full RLM-agent framework.

## 3. Binding constraints (summary — full list in DECISIONS.md)

One orchestrator (skill is invoked, never a rival loop) · skill + pure-Python helper · fixed deterministic map-reduce ·
hard configurable threshold gate · single model (Opus), effort the only knob · **zero compiled/native deps** · portable
install via the fork manifest, no global-settings edit · wired into plan/review/orchestrator-reads only · privacy:
journals default to a git-ignored path, never tracked.

## 4. Architecture overview

```
                         ┌──────────────────────────────────────────────────────────┐
  orchestrator           │                     rlm_query  (pure Python)              │
  (Superpowers)          │                                                           │
      │  question + corpus selector                                                  │
      │                  │   corpus.py ── resolve globs ──▶ [(path, bytes), ...]      │
      ▼                  │        │                                                   │
  SKILL.md  ──Bash──▶  cli ──▶ measure.py ── size vs threshold ──▶ verdict           │
   (gate: run            │        │  under ─▶ exit "read directly" (orchestrator Reads)│
    --measure;           │        │  over  ─▶ ...                                     │
    if over, --run)      │        ▼                                                   │
      ▲                  │   chunker.py (pure) ─▶ planner.py (pure) ─▶ Plan           │
      │                  │        │                    │                              │
      │                  │   prepass.py (pure) ◀───────┘  filter to candidate chunks  │
      │                  │        ▼                                                   │
      │                  │   executor.py: SubprocessExecutor                          │
      │                  │     map  (parallel, medium effort) ─┐  via model_call.py   │
      │   small answer   │                                     ├─▶ `claude -p` × N     │
      └──────────────────┤     reduce (1 call, high effort) ───┘  (subscription)      │
        (JSON: answer +   │        │                                                   │
         citations)       │   journal.py ── calibration record ─▶ .recursive-context/ │
                          └──────────────────────────────────────────────────────────┘
                                   Bulk content stays on disk / in child processes.
                                   Only the small answer returns to the orchestrator.
```

**Key isolation property:** the entire map-reduce runs inside a single `Bash` call from the orchestrator's view. The
corpus is read from disk by the helper; each map call is a separate `claude -p` **process** with its own window. The
orchestrator sees one Bash invocation in, one small JSON answer out — the corpus never enters its context.

## 5. Module layout (standalone repo)

The helper lives **under the skill dir** so packaging is a clean copy (the helper travels with the skill via
`CLAUDE_PLUGIN_ROOT`). Dev-only files (tests, docs, tooling) stay out of the shipped dir.

```
recursive-context/
├── skill/                          # ← the shippable plugin/skill dir (synced into the fork)
│   ├── plugin.json                 # plugin manifest (name, version) for the fork marketplace entry
│   ├── SKILL.md                    # the skill: when to fire, how to invoke, how to use the result
│   └── scripts/
│       └── rlm_query/              # pure-Python helper package (stdlib only, zero deps)
│           ├── __init__.py
│           ├── __main__.py         # `python -m rlm_query` entry
│           ├── cli.py              # arg parsing; subcommands: measure, run
│           ├── config.py           # Config dataclass + load (defaults ← file ← CLI)
│           ├── corpus.py           # resolve globs → [(path, size_bytes)]; total size
│           ├── measure.py          # the gate: total bytes vs threshold → verdict
│           ├── chunker.py          # block-respecting greedy-pack chunker (PURE)
│           ├── planner.py          # build_plan(corpus, question, config) → Plan (PURE)
│           ├── prepass.py          # keyword/grep relevance filter over chunks (PURE)
│           ├── schemas.py          # map/reduce JSON schemas + validate() (PURE)
│           ├── reduce.py           # assemble_reduce_input(map_results) (PURE) + reduce orchestration
│           ├── executor.py         # Executor ABC + SubprocessExecutor (concurrency, retry)
│           ├── model_call.py       # the `claude -p` seam: build argv, scrub env, run, parse, errors
│           ├── journal.py          # append calibration/observability JSONL to git-ignored path
│           └── errors.py           # typed errors (Offline, Auth, Threshold, MapFailure, ...)
├── tests/                          # dev tests (pytest); not shipped
│   ├── test_chunker.py  test_planner.py  test_prepass.py  test_measure.py
│   ├── test_schemas.py  test_reduce.py   test_config.py   test_journal.py
│   ├── test_executor.py            # model_call mocked
│   ├── test_determinism.py         # the scaffold-determinism property
│   ├── test_cli.py
│   ├── bench_token_intake.py       # MVP acceptance: tokens_saved_est on a fixture
│   └── fixtures/
│       └── corpus_large/           # self-contained >50k-token multi-file corpus + sample question
├── docs/
│   ├── DECISIONS.md
│   └── superpowers/specs/2026-06-25-recursive-context-design.md
├── README.md
├── pyproject.toml                  # dev-only tooling (pytest, ruff); the helper itself uses only stdlib
└── .gitignore
```

**Design-for-isolation note:** `chunker`, `planner`, `prepass`, `schemas`, `reduce` (assembly), `measure`, `config`
are **pure** and unit-tested in isolation. All non-determinism (the model) is confined to `model_call` + the
`SubprocessExecutor`, which is the single mock point in tests.

## 6. Core data contracts

Python-flavored (dataclasses; stdlib only):

```python
@dataclass(frozen=True)
class Chunk:
    chunk_id: str        # stable, deterministic, e.g. f"{path}#{index:04d}"
    path: str
    start_line: int
    end_line: int
    text: str
    content_type: str    # "code" | "prose" | "generic"

@dataclass(frozen=True)
class MapTask:
    chunk_id: str
    prompt: str          # map prompt for this chunk (question + chunk text + schema instruction)

@dataclass(frozen=True)
class Plan:
    question: str
    map_tasks: tuple[MapTask, ...]   # ordered, deterministic
    reduce_prompt: str               # template; filled with assembled map results at reduce time
    meta: dict                       # corpus size, chunk_count, prepass_survivors, config snapshot

@dataclass(frozen=True)
class MapResult:
    chunk_id: str
    ok: bool
    data: dict | None    # validated against MAP_SCHEMA, or None on failure
    error: str | None

@dataclass(frozen=True)
class ReduceResult:
    answer: str
    citations: list[dict]     # [{chunk_id, span}]
    coverage_note: str        # notes any chunks that errored / were skipped
    usage: dict               # token/cost accounting harvested from `claude -p` JSON

class Executor(ABC):
    @abstractmethod
    def execute(self, plan: Plan) -> ReduceResult: ...
```

**Schemas** (`schemas.py`; enforced by *instruct-emit-JSON + validate + retry*, since `claude -p` cannot force a tool call):

```json
// MAP_SCHEMA — one per chunk
{ "chunk_id": "str", "relevant": true,
  "findings": [ { "claim": "str", "evidence_span": "str" } ] }

// REDUCE_SCHEMA — final answer
{ "answer": "str",
  "citations": [ { "chunk_id": "str", "span": "str" } ],
  "coverage_note": "str" }
```

## 7. Data flow (with safeguards inline)

1. **Invoke.** Orchestrator (in a plan/review/large-read context) calls the helper via Bash with a corpus selector +
   question. (The skill decides *whether* to, via the gate — step 2.)
2. **Resolve + measure (the gate, D3).** `corpus.py` resolves globs → files; `measure.py` sums bytes.
   `total ≤ threshold` → emit verdict "read directly" and exit (orchestrator just `Read`s). `total > threshold` → continue.
   *Measurement is mechanical bytes, not model judgment.*
3. **Chunk (D2).** `chunker.py` splits each file into block-respecting, size-budgeted, deterministic `Chunk`s
   (window fallback for oversized/no-boundary units). Per-file; a chunk never spans files.
4. **Plan (pure).** `planner.py` builds the ordered `Plan` (one `MapTask` per chunk + the reduce prompt + meta).
   *This Plan is a pure function of (corpus bytes, config) — the determinism unit under test.*
5. **Pre-pass (pure).** `prepass.py` filters `map_tasks` to question-relevant candidates (keyword/grep), configurable;
   can be disabled to map-all. *Main lever to minimize `claude -p` call count + rate pressure.*
6. **Map (parallel, medium effort).** `SubprocessExecutor` runs each surviving `MapTask` via `model_call.py` →
   `claude -p`, bounded by a semaphore, with retry/backoff. Each call: **scrubbed env** (remove `ANTHROPIC_API_KEY`,
   `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_USE_BEDROCK/_VERTEX/_FOUNDRY`; set `CLAUDECODE=""`), **no `--bare`**, minimal
   system prompt, no MCP, `--output-format json`. Output validated against `MAP_SCHEMA` (retry on invalid). Failures
   become `MapResult(ok=False)` — never silently dropped.
7. **Reduce (1 call, high/max effort).** `reduce.py` deterministically assembles the map results in chunk order →
   fills the reduce prompt → one `claude -p` call → validated against `REDUCE_SCHEMA` → `ReduceResult`. `coverage_note`
   records any errored/skipped chunks.
8. **Journal (D3/Q8).** `journal.py` appends one calibration record to the git-ignored journal path.
9. **Return.** The small `ReduceResult` (answer + citations + coverage) is printed as JSON to stdout → the orchestrator.
   *Bulk content never left the helper / child processes.*

**Failure & offline policy:** `claude` missing on PATH, or auth failure → **fail loud** with a typed error (never a
silent empty reduce). Transient 429/529 → bounded retry honoring `retry-after`; persistent → surface a clear error.

## 8. The model-call layer (`model_call.py`, the seam)

Single choke point for every model call; the only place the `claude -p` mechanism lives, so a future `InSessionExecutor`
(D1, deferred) is a drop-in behind `Executor` without touching the planner.

Intended invocation shape (exact flags pinned during implementation against `claude --help`):

```
env(scrubbed) claude -p "<prompt>" \
    --model opus \
    --output-format json \
    --max-turns 1 \
    --system-prompt "<minimal map|reduce system prompt>" \
    --strict-mcp-config            # no MCP tool defs
    # restrict/disable tools; NOT --bare (──bare breaks subscription auth)
```

- **Auth:** relies on the interactive subscription login (no API key). The env scrub guarantees no accidental API
  billing; **`--bare` is forbidden** (it skips OAuth/keychain and falls back to an API key).
- **Effort knob (constraint #5):** map = medium, reduce = high/max — conveyed per call via the appropriate `claude -p`
  effort/thinking mechanism. *(Exact flag/setting to pin in impl; effort is the only quality dial.)*
- **Output:** parse stdout JSON → `.result` (text → validate as the schema JSON) and `.usage`/cost for the journal.
- **Concurrency/retry:** `asyncio` + `Semaphore(config.max_parallel)` (default small, e.g. 5, given the shared
  subscription rate pool) + `gather`; retry max ~2–3 with backoff on 429/529/transient. Results keyed by `chunk_id`
  and reassembled in deterministic chunk order regardless of completion order.

## 9. Configuration surface (defaults)

Project-local config (file + CLI overrides), no global settings:

| Knob | Default | Notes |
|---|---|---|
| `threshold` | **~50k tokens (~200 KB)** *(provisional)* | corpus-size gate (D3); measured in bytes, expressed in ~tokens |
| `corpus` | (required per call) | globs / include-exclude |
| `chunking.size` | **~8k tokens** *(provisional)* | per-chunk char budget (~chars/4) |
| `chunking.overlap` | 0 (block path); few lines (window fallback) | |
| `chunking.content_type` | by extension; `generic` default | code / prose / generic |
| `prepass` | keyword filter on | set off → map-all |
| `phases` | plan, review (+ orchestrator reads) | constraint #8 |
| `effort.map` / `effort.reduce` | medium / high | only quality dial |
| `model` | opus | single model |
| `max_parallel` | 5 | shared rate-pool aware |
| `journal_path` | `.recursive-context/journal/` (git-ignored) | configurable; privacy default safe |

## 10. Determinism & testing strategy

- **Scaffold determinism (Q10):** `chunker` + `planner` are pure; `test_determinism.py` asserts identical chunk
  boundaries + identical ordered fan-out plan for identical (corpus, config) across repeated runs. The LLM is *not*
  asserted reproducible; `temperature=0` is set but quality, not text-equality, is the bar.
- **Unit tests (pure modules):** chunker boundary cases (fenced blocks, brace depth, oversized-unit window fallback,
  empty/CRLF/no-trailing-newline, multi-file), planner ordering & `chunk_id` stability, prepass selection, measure gate
  edges (exactly at threshold), schema validate/reject, reduce assembly ordering, config precedence.
- **Executor tests:** `model_call` mocked — verify env-scrub, `CLAUDECODE` clearing, no `--bare`, concurrency bound,
  retry/backoff, schema-retry, and that a `MapResult(ok=False)` flows into `coverage_note` rather than vanishing.
- **Acceptance benchmark (`bench_token_intake.py`):** on the fixture corpus, assert `tokens_saved_est` is large
  (orchestrator intake = small answer ≪ corpus size) — the MVP "reduce token intake" criterion as a standing check.

## 11. Observability, privacy & calibration

`journal.py` appends one JSONL record per invocation to the **git-ignored** `journal_path` (constraint #9 — corpus
content never enters a tracked file): `corpus_bytes`, `corpus_tokens_est`, `threshold_in_effect`, `fired` (incl.
near-threshold no-fires), `chunk_count`, `prepass_survivors`, `fanout_count`, per-stage `timings`,
`orchestrator_tokens_in`, `tokens_saved_est`. This is the calibration data source (D3 "Calibration & measurement"):
provisional threshold/chunk-size are tuned from real runs and revisions logged in DECISIONS.md.

## 12. The skill (`SKILL.md`)

Encodes the discipline (Rigid skill): *if a body of content exceeds the threshold, do not read it directly — run the
helper with (corpus selector, question) and use the small answer.* Behavior:

- **Auto-triggers within plan/review/orchestrator-reads** (constraint #8), gated by the mechanical threshold.
- **Gate first:** instruct the orchestrator to run `python -m rlm_query measure <corpus>`; if "read directly", proceed
  normally; if "over", run `python -m rlm_query run <corpus> --question "..."` and consume the JSON answer.
- **Never** positions itself as an orchestrator/classifier; it is a leaf capability the Superpowers loop calls.
- Uses `CLAUDE_PLUGIN_ROOT` for helper paths (portability).

## 13. Packaging & install (D4)

- **Ships as its own plugin** in the `PartlyWhole/superpowers` fork's `marketplace.json` (distinct `plugin.json`,
  independent enable/disable + version). The fork lists it via its own `source` subdir; the marketplace supports
  multiple plugins.
- **Two-repo flow:** dev in this standalone repo; release = copy `skill/` → the fork's plugin dir + register the
  marketplace entry. (Exact sync mechanism — script vs manual — pinned in the plan.)
- **Install UX (one command, no global edit):** downstream adds the fork marketplace and installs the
  `recursive-context` plugin specifically; project-local opt-in; requires `python3` + the `claude` CLI on PATH.

## 14. Worked example (MVP deliverable)

A **self-contained fixture corpus** (`tests/fixtures/corpus_large/`, a multi-file body > 50k tokens / ~200 KB) plus a
representative planning-stage question. README walks: (a) `measure` shows it's over threshold; (b) `run` returns a
small, correct, cited answer; (c) the journal's `tokens_saved_est` quantifies the orchestrator-intake reduction vs.
reading the corpus directly. Reproducible with no external repos. (Exact fixture content chosen in the plan.)

## 15. MVP acceptance mapping

| Criterion | Satisfied by |
|---|---|
| One-command install, no global-settings edit | §13 own-plugin marketplace entry, project-local |
| Over-threshold corpus → correct small answer, corpus NOT in orchestrator context | §4 isolation property, §7 flow |
| Deterministic scaffold (identical chunking + fan-out) | §10 pure chunker/planner + `test_determinism` |
| Demonstrably reduces orchestrator token intake | §11 `tokens_saved_est` + §10 `bench_token_intake` |
| Zero compiled/native deps; runs anywhere Python + `claude` run | stdlib-only helper; `claude -p` substrate (D1) |
| README + one end-to-end worked example | §14 |
| Privacy: journals git-ignored by default | §11 + `.gitignore` (already in repo) |

## 16. Open planning-level details (not forks)

- Exact map/reduce **prompt templates** + final schema field tuning (Q5).
- **Pre-pass** scoring policy (keyword vs. add lightweight relevance ranking).
- Exact `claude -p` **flags** (effort mechanism, tool-restriction, output parsing) — pin against `claude --help`.
- Fork **sync mechanism** (script vs. manual) + exact `marketplace.json`/`plugin.json` wiring.
- **Fixture corpus** selection for the worked example/benchmark.
