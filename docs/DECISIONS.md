# recursive-context — Decision Record (evergreen)

**Status:** Living document. Updated as design forks are resolved across brainstorming → planning → build.
**Last updated:** 2026-06-24
**What this is:** A portable RLM (Recursive Language Model) capability that ships as a companion for the
Superpowers agent framework. It lets a Superpowers-equipped coding agent read and reason over corpora far
larger than its context window — by treating large inputs as external data and querying them through a fixed,
deterministic map-reduce, instead of ingesting them. This file is the single source of truth for *why* the
design is the way it is.

## How to use this document
- Each locked decision is an entry: **Decision / Context / Options considered / Rationale / Consequences**.
- **Binding constraints** are non-negotiable inputs from the project brief — design within them, don't relitigate.
- **Open / queued** tracks forks not yet resolved (surfaced one at a time during brainstorming).
- **Grounded facts & risks** captures load-bearing external facts (with sources) the design depends on;
  re-verify the *dated* ones before relying on them.
- Append new decisions; don't rewrite history — supersede a decision with a dated note if it changes.

---

## Binding constraints (from the proposal + brief)
1. **One orchestrator.** Superpowers stays the sole control loop; recursive-context is a skill it *invokes* —
   never a rival orchestrator, complexity classifier, or auto-takeover.
2. **Skill + pure-Python helper.** Recursion lives in code, not nested agents (assume shallow ~2-level nesting).
3. **Fixed-scaffold, deterministic map-reduce.** Fixed chunking / fan-out / reduce, schema-constrained returns.
   A model-decided-decomposition escape hatch is optional at most.
4. **Hard, configurable size threshold** gates whether it fires — mechanical, not soft model judgment.
5. **Single model (Opus), effort as the only knob.** map = medium, reduce = high/max.
6. **Zero compiled/native dependencies — pure Python.**
7. **Portable install** via the Superpowers companion/manifest mechanism; avoid global-settings hook-merge
   friction (prefer project-local + skill-internal guards). Ship via the user's fork
   (github.com/PartlyWhole/superpowers).
8. **Wire into plan / review / orchestrator-reads only** — not well-scoped execution leaves.
9. **Privacy.** Over sensitive/private corpora, logs/journals default to a **git-ignored** location, never
   tracked or pushed; journal path configurable, default safe.

---

## Locked decisions

### D1 — Execution substrate & model-call layer: pure-Python helper + `claude -p` subprocess, behind an Executor seam
**Decision.** The helper (`rlm-query`) is pure Python. It produces a deterministic map-reduce **Plan** and runs
it through an **Executor** abstraction. The only MVP executor is `SubprocessExecutor`, which makes each map/reduce
model call by shelling out to `claude -p` (Claude Code headless / print mode), riding the user's Claude
**subscription** (no API key). `InSessionExecutor` (host-agent fan-out) is a documented, pre-architected second
backend — **NOT built for the MVP**.

**Context.** Must ride the subscription (no metered API key), be pure Python, be TDD-able, fire from any agent
depth, and keep the corpus out of the orchestrator's context window.

**Options considered.**
- *Option 1 — in-session host-agent / `Workflow agent()` fan-out:* lowest *apparent* overhead, but it's JS not
  Python, hard to TDD, and only reachable from a Python helper via a fragile two-phase yield/continuation protocol.
- *Option 2 — `claude -p` subprocess:* self-contained single call, any depth, 100% Python, TDD-able, rides the
  subscription today. **(CHOSEN as the MVP default.)**
- *Option 3 — Anthropic SDK + API key:* **rejected** — metered API billing violates the subscription constraint.
- *Hybrid (auto-select):* the pattern is sound (pure Plan + one Executor contract + capability-probed selection,
  à la joblib `loky→threading`), but the in-session half carries the complexity. **Adopt the seam, default to
  subprocess.** User chose "subprocess-only MVP + Executor seam."

**Rationale.** Subprocess is the conservative, simplest path that satisfies every acceptance criterion and gives
the cleanest corpus isolation (the whole map-reduce is one opaque Bash call; child processes are fully isolated
from the orchestrator). The Executor seam keeps the in-session backend a drop-in for later (large-scale fan-out,
or a re-shipped billing split) without touching the pure planner. Practitioner research verdict: *"the subprocess
path is simpler and should be the conservative default when in doubt."*

**Consequences / safeguards (mandatory).**
- **Subscription billing:** the child env MUST scrub `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, and
  `CLAUDE_CODE_USE_BEDROCK` / `_USE_VERTEX` / `_USE_FOUNDRY` — any of these silently routes `-p` to metered API.
- **Reentrancy:** the child env MUST clear `CLAUDECODE`, else `claude -p` aborts ("cannot be launched inside
  another Claude Code session").
- **Do NOT use `--bare`** — it skips OAuth/keychain and falls back to an API key, breaking subscription billing.
  Trim per-call overhead via targeted flags instead: replaced `--system-prompt`, restricted `--allowedTools`,
  no MCP (`--strict-mcp-config`), `--max-turns 1`, `--model opus`, `--output-format json`.
- **Rate limits:** the subscription is ONE shared pool; parallelism *divides* it. Bound concurrency (small
  semaphore) and implement our own 429/529 backoff (Claude Code's is unreliable).
- **Determinism** lives in the pure planner, not the executor.

### D2 — Chunking: block-respecting greedy-pack with window fallback (Option B)
**Decision.** A deterministic, zero-dep, content-aware chunker. Detect natural boundaries with cheap heuristics
(blank-line gaps; top-level `def`/`class`/`function`/markdown headings; brace-depth-0; never split inside a braced
or fenced code block) and greedily pack consecutive units up to a size budget. If a single unit exceeds the budget
(a giant function, or a minified / no-boundary file), fall back to a fixed window *within that unit* so no chunk is
ever oversized or arbitrarily severed.

**Context.** Must be deterministic, pure Python (no tree-sitter / tiktoken / embeddings), content-aware, and
"good enough for MVP yet no garbage on source files."

**Options considered.**
- *A — fixed line/char window + overlap:* simplest (~30 lines) but splits mid-block → risks garbage on code.
- *B — block-respecting greedy-pack + window fallback:* ~120 lines, kind to code + prose, robust on pathological
  inputs. **(CHOSEN.)**
- *AST / tree-sitter (#4), semantic / embedding (#5):* out of scope for MVP (compiled deps / non-determinism).

**Rationale.** Modestly more code for the exact property the MVP is graded on; the window fallback means it
degrades to A's behavior only where heuristics can't help — no downside.

**Consequences / settled defaults.**
- **Per-file chunking** — a chunk never spans files; each carries `{chunk_id, path, start_line, end_line}` for
  citation/journaling. A sub-budget file = one chunk.
- **Size by char budget** (~chars/4 token estimate; a real tokenizer is a banned dep). Default target
  **~8k tokens (~32 KB)/chunk**; configurable.
- **Overlap** default **0** for the block-respecting path (configurable); the window-fallback uses a few lines of overlap.
- **Pure function** (`bytes → [chunk]`): identical input+config → identical `chunk_id`s + line ranges. This is the
  determinism property we unit-test (Q10).
- **Grep/keyword pre-pass** sits *downstream* of chunking: filters chunks to question-relevant candidates before
  the map fan-out (configurable; can be disabled to map-all). Main lever to keep `claude -p` call count + rate
  pressure down.

### D3 — Threshold gate: mechanical corpus-size byte-gate, default ~50k tokens (provisional), configurable
**Decision.** A mechanical, skill-driven, **project-local** gate — no global hook (constraints #4 + #7). Before
reading a corpus, the orchestrator runs the helper's cheap `--measure` mode on the **resolved corpus**; it returns
total size + an over/under verdict. `size > threshold` → invoke the RLM helper; `size ≤ threshold` → `Read` normally.

**Measurement.** Total **bytes** of the resolved corpus, summed across every file a glob matches (`os.path.getsize`).
The threshold is *expressed/configured* in estimated tokens (`~chars/4`) for intuitive units. It is **not** the
orchestrator's live context usage, and **not** the chunk size — it's "how big is the thing I'm asked to ingest this time."

**Default.** **~50k tokens (~200 KB) — PROVISIONAL**, configurable. Chosen conservative on a 1M window: comfortably
below the empirical rot-onset zone (~132k tokens, per the RLM data) with headroom for co-resident session context,
while still reading any genuinely moderate file directly. (~75k is defensible if biasing toward fewer fan-outs;
~100k is the upper bound, not the default.)

**Rationale.** A 1M window raises *when* fanning-out beats reading-directly but does not abolish it — rot hits well
below 1M and the orchestrator's budget is shared across a long, multi-stream session. The configurable hard
threshold is exactly the dial that adapts the tool to context capacity.

**Consequences.**
- The default is **provisional pending calibration** — see "Calibration & measurement" below.
- At ~50k the worked-example demo needs a genuinely large / multi-file corpus; `index.html` (~30k) correctly does *not* fire.
- Errors are asymmetric (too-high → silent rot; too-low → visible overhead); the default leans slightly toward
  firing, matching the anti-rot mission.

### D4 — Packaging granularity: its own plugin entry in the fork's marketplace
**Decision.** recursive-context ships as **its own plugin** listed in the `PartlyWhole/superpowers` fork's
`marketplace.json` (a distinct `plugin.json`), enable/disable **independently** of Superpowers core, with its own
version. Development lives in the standalone `recursive-context` repo; the packaged skill + helper are synced into
the fork for release.
**Context.** The fork's marketplace can list multiple plugins; "enabling a plugin enables all its skills" is
per-plugin. Bundling into the Superpowers plugin would force recursive-context on every Superpowers user and weld
its versioning to Superpowers'.
**Options considered.**
- *Bundled skill inside the Superpowers plugin* — simplest, one plugin, but force-enabled for all + coupled versioning. (rejected)
- *Own plugin entry in the fork's marketplace* — independent opt-in + versioning; slightly more manifest setup. **(CHOSEN.)**
**Rationale.** Independent opt-in matches the project's identity (a generic, portable companion that drops into a
project without inheriting baggage) and keeps a threshold-gated tool from being force-enabled on every Superpowers user.
**Consequences.**
- Two-repo flow: dev in `recursive-context`, release-sync into the fork (`skills/recursive-context/` + `plugin.json`
  + marketplace entry). The sync mechanism is a planning/impl detail.
- Install UX: a downstream project adds the fork marketplace and installs the `recursive-context` plugin
  specifically (project-local opt-in).

### D5 — Model-decided "explore" executor as the default (RLM-faithful); fixed scaffold kept as `--mode fixed`
**Decision.** Add an `ExploreExecutor` and make it the **default**: over an over-threshold corpus, spawn one
read-only-plus-guarded-Bash `claude -p` agent that explores adaptively (its own grep/read/follow) and returns a small
cited answer. The fixed map-reduce (D1/D2) becomes the explicit `--mode fixed` deterministic alternative. Explore
**fails loud** — no silent fallback to fixed.
**Context.** The MVP's fixed scaffold captures orchestrator-context-hygiene but NOT RLM's source of power — the paper's
decomposition is *model-decided*, and for code (sparse, cross-referential) adaptive grep/read beats uniform chunking.
The proposal explicitly reserved a model-decided "escape hatch" (Q7).
**Sub-decisions.**
- *D5a — tool scope:* `Read`/`Grep`/`Glob` + `Bash` restricted to a read-only allowlist enforced by an injected
  `PreToolUse` hook guard — verified the *only* mechanism that restricts Bash headlessly (`--allowedTools` does NOT
  sandbox Bash in `-p`). The guard decomposes commands and validates each sub-command (security-sensitive crux).
- *D5b — mode default + fallback:* explore default, `--mode fixed` explicit alternative, fail-loud (a silently-worse
  answer poisons a planning loop).
**Consequences.** Explore is non-deterministic by design (tested on *contract*, not reproducibility). Full design:
`docs/superpowers/specs/2026-06-25-explore-executor-design.md`. Build on branch `feat/explore-executor`.

---

## Settled defaults / folding-in (low-contention; from grounded research)
- **Install / packaging (Q9):** ship as a skill dir — `skills/recursive-context/SKILL.md` + `scripts/*.py`
  (python3 shebang, no deps) — inside the `PartlyWhole/superpowers` fork manifest. Auto-discovered, project-local
  opt-in, no global-settings edit. (Packaging *granularity* → **D4**: its own plugin entry in the fork's marketplace.)
- **Schemas (Q5):** map-output `{chunk_id, relevant: bool, findings: [{claim, evidence_span}]}`; reduce-output
  `{answer, citations: [{chunk_id, span}], coverage_note}`. Via `claude -p` the schema is enforced by
  instruct-emit-JSON + validate + retry (CLI `-p` cannot *force* a tool call), not hard tool-forcing.
- **Observability + privacy (Q8):** journal chunk boundaries, fan-out count, per-chunk relevance, timings to a
  **git-ignored** path (default `.recursive-context/journal/`), configurable, never tracked/pushed.
- **Determinism testing (Q10):** unit-test the chunker + planner as pure functions (identical boundaries + fan-out
  plan); set temperature 0 on calls but do not assert LLM reproducibility.
- **Escape hatch (Q7):** deferred — the RLM paper's depth-1 finding shows the fixed scaffold suffices for MVP.
- **Effort knob (constraint #5):** map = medium, reduce = high/max; single model Opus.

---

## Calibration & measurement (provisional defaults — track and tune)
Two defaults are deliberately **provisional** and must be validated from real runs, not set-and-forget: the
**threshold** (D3, ~50k tokens) and the **chunk size** (D2, ~8–16k tokens). To make "remember to test/measure/track"
a *designed feature* rather than a sticky note, calibration is wired into three in-repo layers:

**1. Measure — the journal records calibration signals on every invocation** (extends Q8 observability; written to
the git-ignored journal path, constraint #9). Per run:
- `corpus_bytes`, `corpus_tokens_est`
- `threshold_in_effect`, `fired` (bool) — **including near-threshold *no-fire* decisions**, so the distribution of
  corpus sizes vs. the gate is visible over time (the data needed to know whether the threshold is set right)
- if fired: `chunk_count`, `prepass_survivors`, `fanout_count`, per-stage `timings`
- `orchestrator_tokens_in` (size of the small answer returned) and `tokens_saved_est`
  (= `corpus_tokens_est − orchestrator_tokens_in`) — the MVP's "reduced orchestrator token intake" number, captured automatically

**2. Test — repeatable checks in the suite:**
- determinism: chunker + planner as pure functions (identical boundaries + fan-out plan for identical input+config)
- a **token-intake-reduction benchmark** on a fixture corpus that emits `tokens_saved_est` — the MVP acceptance
  criterion encoded as a standing test
- `rlm-query --measure <corpus>` CLI mode for ad-hoc probing of any corpus (size + fire/no-fire) without running the fan-out

**3. Track — the tuning loop lives in this evergreen doc.** Record threshold/chunk-size revisions *here* with a
dated rationale, so the history (and *why* each value moved) is durable and version-controlled.

> **Tuning loop:** set provisional default → exercise on real corpora → inspect journal (`tokens_saved_est`,
> `fired` distribution, per-chunk relevance) → revise the default in D2/D3 with date + reason.

**Calibration log:**
- 2026-06-24 — initial provisional defaults set: threshold ~50k tokens (D3), chunk size ~8k tokens (D2). No
  real-run data yet; revisit after the first end-to-end runs.

---

## Open / queued forks
- ✅ **Fork 3 — Threshold enforcement (Q4):** RESOLVED → **D3** (mechanical ~50k-token corpus byte-gate; provisional + tracked via Calibration).
- ✅ **Fork 4 — Packaging granularity:** RESOLVED → **D4** (own plugin entry in the fork's marketplace; independent enable/disable).

**All brainstorm forks + the 10 open questions are resolved.** Remaining items are planning-level details, not forks:
- Map/reduce prompt + schema details (Q5) — refine during planning.
- Pre-pass selection policy (keyword vs always-map-all; relevance scoring) — refine during planning.
- Worked-example corpus choice — must exceed the ~50k threshold (e.g. a multi-file subsystem); decide in the spec.

---

## Grounded facts & risks (re-verify *dated* items)
- **Billing (as of 2026-06-24):** the announced 2026-06-15 move of headless/SDK usage to a separate API-rate
  credit pool was **paused before taking effect** (support.claude.com art. 15036540 — "nothing has changed").
  So `claude -p` and in-session subagents both ride the subscription *today*. In-session subagents were never in
  scope for the split → the **durable** subscription path if Anthropic re-ships a revised version (they've
  signaled they will). Re-verify before relying.
- **Auth precedence footgun:** a stray `ANTHROPIC_API_KEY` silently bills the API in `-p` mode (documented
  ~$1,800 surprise bill). Hence the env-scrub safeguard in D1.
- **CLAUDECODE reentrancy:** `claude -p` aborts inside another Claude session unless `CLAUDECODE` is cleared
  (claude-agent-sdk-python #573).
- **`--bare` vs subscription:** `--bare` skips OAuth/keychain → API key only. Incompatible with subscription billing.
- **Shared rate pool:** one org = one RPM/TPM pool; 429s observed at ~3 parallel sessions / ~65% of weekly cap;
  529 "Overloaded" hard-fails with no backoff. Bound concurrency + own retry.
- **Nesting:** Claude Code ≥ v2.1.172 lets subagents spawn subagents down to depth 5 (relevant only to the
  deferred in-session executor).
- **`claude -p` flags (verified 2026-06-25, CLI 2.1.79):** `--effort low|medium|high|max` is the real effort knob;
  **`--max-turns` does NOT exist** (was removed from the seam). Envelope (`--output-format json`) keys: `result`
  (str = model answer), `usage.output_tokens`, `is_error` (can be true on exit 0 — treat as failure), `num_turns`,
  `total_cost_usd`, `permission_denials`.
- **`--allowedTools` does NOT sandbox Bash in `-p` mode** (the cwd is *trusted*) — verified `whoami`/`rm -rf` ran
  anyway. The only headless enforcement of a Bash allowlist is a **`PreToolUse` hook** injected via `--settings`
  (guard exits 0=allow / 2=deny, blocks the command, run continues). Basis for D5a.

---

## References
- Proposal: `recursive-context-proposal.md`; Handoff: `recursive-context-handoff.md` (held by the user).
- RLM: arXiv:2512.24601 (Zhang, Kraska, Khattab; MIT CSAIL); alexzhang13.github.io/blog/2025/rlm/.
- `rand/rlm-claude-code` (primitive designs to harvest — deferred-op pattern, map_reduce, find_relevant);
  `Tenobrus/claude-rlm` (minimal subprocess fan-out: tmux slot pool, env-propagated config).
- Superpowers: `obra/superpowers`; fork `github.com/PartlyWhole/superpowers` (marketplace + plugin, `source "."`).
- Billing/auth: code.claude.com/docs/en/authentication; support.claude.com art. 15036540, 11145838.
- Hybrid pattern lineage: joblib `loky→threading` fallback; litellm fallback chains; LangChain
  `Runnable`/`RemoteRunnable` interface parity; MCP capability negotiation.
