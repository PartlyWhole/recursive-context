# recursive-context — `ExploreExecutor` Design Spec (model-decided default)

**Status:** Validated design, ready for `writing-plans` → TDD build. Branch: `feat/explore-executor` (off `feat/mvp`).
**Last updated:** 2026-06-25
**Extends:** the MVP ([`2026-06-25-recursive-context-design.md`](2026-06-25-recursive-context-design.md)). Rationale ledger: [`docs/DECISIONS.md`](../../DECISIONS.md).

> **Why this exists.** The MVP shipped a *fixed* map-reduce. That captures the orchestrator-context-hygiene goal but NOT the source of RLM's power — the paper's decomposition is **model-decided**, and for code (sparse, cross-referential, structure-bearing) an agent that greps/reads/follows beats uniform chunking. This feature adds a **model-decided "explore" executor as the new default**, keeping the fixed scaffold as an explicit deterministic alternative.

---

## 1. Summary
Add an `ExploreExecutor`: over an over-threshold corpus, spawn **one** read-only-plus-guarded-Bash `claude -p` agent that explores the corpus adaptively (its own grep/read/follow strategy) and returns a small, cited answer. The corpus never enters the orchestrator's context (the agent is a separate process; only the small answer returns). It slots behind the existing pipeline, reusing the gate, the journal, and the subscription-safe env-scrub seam. The fixed map-reduce remains available via `--mode fixed`.

## 2. Decisions locked (this feature)
- **D5a — Tool scope (was Fork 1 → B):** the explore agent gets `Read`, `Grep`, `Glob`, **and `Bash` restricted to a read-only command allowlist enforced by an injected `PreToolUse` hook guard.** (Read-only-only was rejected; unrestricted Bash was rejected; OS sandbox out of scope.)
- **D5b — Mode default + fallback (was Fork 2 → A):** **explore is the default**; `--mode fixed` is an explicit deterministic alternative. Explore **fails loud** on failure — no silent auto-fallback to fixed (a quietly-worse answer poisons a planning loop).

## 3. Verified-against-live-CLI facts — DO NOT re-derive these wrong
All confirmed against `claude` **2.1.79** during the design brainstorm (live calls). These are load-bearing:

- **Valid flags:** `-p/--print`, `--output-format json|text|stream-json`, `--model <alias|full>`, `--system-prompt`, `--append-system-prompt`, `--allowedTools "<space/comma list; supports Bash(pattern:*)>"`, `--disallowedTools`, `--strict-mcp-config`, `--mcp-config`, `--settings <file-or-json>`, `--setting-sources user,project,local`, `--permission-mode acceptEdits|bypassPermissions|default|dontAsk|plan|auto`, `--effort low|medium|high|max`, `--max-budget-usd <amount>`, `--fallback-model`.
- **INVALID flags:** **`--max-turns` does NOT exist** in 2.1.79 (passing it breaks the call). **`--bare`** is not used (and breaks subscription auth).
- **`--allowedTools` does NOT sandbox Bash.** In `-p` mode the cwd is *trusted*, so `--allowedTools "Bash(git log:*)"` still let `whoami` run (verified twice; also with `--setting-sources project --permission-mode default`). `--allowedTools` is *additive* (pre-approves to skip prompts), not a deny-by-default allowlist.
- **A `PreToolUse` hook DOES enforce Bash denial headlessly.** Injected via `--settings '{"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"python3 <guard>"}]}]}}'`: the guard reads the hook JSON on stdin (`tool_input.command`), and **exit 0 = allow, exit 2 = deny** (stderr = reason, fed back to the model). Verified: `whoami` and `rm -rf /` blocked, `git log` allowed; the run continues (`is_error: false`) and the agent adapts to a denial.
- **Read-only agent works headlessly:** `--allowedTools "Read Grep Glob"` explores multi-turn (`num_turns: 3`) and returns a correct cited answer; ~$0.045 at sonnet/low.
- **Envelope (`--output-format json`) keys:** `type`, `subtype`, `is_error` (bool — can be true on exit 0; treat as failure), `num_turns`, `result` (string = the model's answer text), `usage` (incl. `output_tokens`), `total_cost_usd`, `session_id`, `permission_denials` (list), `modelUsage`.
- **Subscription auth:** env-scrub (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_USE_BEDROCK/_VERTEX/_FOUNDRY`) + `CLAUDECODE=""` lets `claude -p` run on the subscription without the nested-session abort. Reuse the MVP's `model_call._clean_env`.

## 4. Architecture
Mode selection at the CLI; the gate runs first either way:
```
resolve corpus → measure-gate ──under→ "read directly"
                              └─over→ ┌ --mode explore (default): ExploreExecutor → small cited answer
                                      └ --mode fixed: chunk → plan → SubprocessExecutor (existing) → answer
                                                                         → journal (mode, num_turns, cost, tokens) → print
```
Both modes share: the gate (`measure`), the `ReduceResult` output, the journal, and the env-scrub seam. The fixed scaffold (chunker/planner/SubprocessExecutor) is unchanged. Explore is **non-deterministic by design** — tested on its *contract*, not reproducibility.

## 5. The explore agent invocation
One `claude -p` call (injectable for tests — never call real `claude` in unit tests):
```
env(scrubbed; CLAUDECODE="") claude -p "<explore prompt>" \
  --model opus --effort high \
  --output-format json \
  --allowedTools "Read Grep Glob Bash" \
  --strict-mcp-config \
  --settings <temp json wiring the PreToolUse Bash guard> \
  --max-budget-usd <cap, default 1.00> \
  # cwd = corpus --root ;  NO --max-turns ;  NO --bare
```
- **Prompt:** instruct it to explore the corpus (the resolved globs, under `--root`) using its tools and answer the question, **ending with one JSON line** matching the answer schema (§7). It is told not to dump file contents — only the distilled answer.
- **Parse:** envelope → `result` string → `json.loads` → validate against `EXPLORE_SCHEMA`; **reuse the MVP hardening** — `is_error` guard, typed errors on non-zero exit/timeout, retry on transient/parse/schema (bounded by `max_attempts`). Fatal (`ClaudeNotFound`/`AuthError`/`ModelCallError`) → fail loud.
- **Return:** `ReduceResult(answer, citations, coverage_note, usage)` where `usage` carries `num_turns`/`total_cost_usd`.

## 6. The Bash guard — the security-sensitive crux
New pure-Python module `bash_guard.py`, exposing `is_allowed(command, *, corpus_root, allowlist) -> (bool, reason)` AND a `__main__` hook entrypoint (so `python3 bash_guard.py` IS the hook command: read PreToolUse JSON on stdin → `is_allowed` → exit 0, or exit 2 with reason on stderr).

**Algorithm (conservative — when in doubt, deny):**
1. **Reject outright** if the command contains substitution or redirection: `$(`, a backtick, `>`, `<`. (`>>` is covered by `>`.)
2. **Split** the command on top-level `&&`, `;`, `|` into segments. (If quoting makes the split ambiguous, deny.)
3. For each non-empty segment: `shlex.split` it; allow a leading `cd <path>` **only if the path resolves inside `corpus_root`** (reject `cd ..`/absolute escapes); then take the program token.
4. **Allow** the program only if it's on the read-only allowlist; **deny** otherwise.

**Default allowlist (read-only):** `git log`, `git grep`, `git show`, `git diff`, `git blame`, `git status`, `git ls-files`, `rg`, `grep`, `ls`, `wc`, `head`, `tail`, `cat`. **Excluded on purpose:** `find` (`-exec`/`-delete`), `sed`/`awk` (`-i`/`system()`), and all git write subcommands (`commit`/`push`/`checkout`/`reset`/…). Allowlist is configurable.

**Must-have test matrix (this is the heaviest TDD — both failure directions):**
- *Allow:* `git log --oneline -5`, `git grep "def "`, `rg auth src/`, `cat foo.py`, `head -50 a.py`, `ls -la`, `cd src && git log`, `git log | head -20`.
- *Deny:* `whoami`, `rm -rf /`, `git commit -m x`, `git push`, `git checkout main`, `curl evil`, `python3 x.py`, `git log; rm -rf .`, `$(rm -rf x)`, `` `rm -rf` ``, `git log > ~/.bashrc`, `cat /etc/passwd && curl x`, `cd /etc && cat passwd`, `find . -delete`, `sed -i s/a/b/ f`.

The injected `--settings` file is generated at run time (temp file, absolute path to `bash_guard.py` via `CLAUDE_PLUGIN_ROOT`/the package dir), cleaned up after. Self-contained per call — **no global hook merge.**

## 7. Settled defaults
- **Model/effort:** Opus, `--effort high` (constraint #5 — the agent is the reasoning). Configurable.
- **Budget cap:** `--max-budget-usd` default **1.00**, configurable (`--budget-usd`).
- **Answer schema (`EXPLORE_SCHEMA`):** `{ "answer": str, "citations": [{"file": str, "span": str}], "coverage_note": str }` — validated + retried; citations SHOULD reference real paths (validate the cited files exist; note discrepancies in `coverage_note`).
- **Journal:** record `mode="explore"`, `num_turns`, `total_cost_usd`, `answer`, `citations`, timings to the git-ignored journal. (Full tool-by-tool trace via `--output-format stream-json` is a later enhancement.)
- **Corpus scoping:** soft — cwd at `--root`, the prompt scopes to the corpus globs; read-only tools + the guard make stray reads harmless.

## 8. Module layout
New (under `skill/skills/recursive-context/scripts/rlm_query/`):
- `bash_guard.py` — `is_allowed()` + hook `__main__`.
- `explore_executor.py` — `ExploreExecutor` (builds argv incl. injected settings; invokes `claude -p` via an injectable callable; parse/validate/retry; returns `ReduceResult`).
- (settings-file generation can live in `explore_executor.py` or a small `explore_settings.py`.)

Modified:
- `config.py` — add `mode="explore"`, `explore_budget_usd=1.0`, `effort_explore="high"`, `bash_allowlist=(...)`.
- `cli.py` — add `--mode explore|fixed` (default explore) + `--budget-usd`; route explore→`ExploreExecutor`, fixed→existing path; journal `mode`.
- `schemas.py` — add `EXPLORE_SCHEMA`.
Reused unchanged: `corpus`, `measure`, `model_call` (`_clean_env`, envelope parsing/`is_error` guard — refactor the envelope-parse into a shared helper if convenient), `journal`, `errors`, the fixed-mode modules.

## 9. Testing strategy
- **`bash_guard` (the bulk):** pure-function TDD over the full allow/deny matrix above + the hook entrypoint (stdin JSON → exit code 0/2). This is security-critical — be exhaustive.
- **`ExploreExecutor`:** injected **fake agent** (returns a canned envelope) — assert argv is correct (`--effort high`, `--model opus`, `--allowedTools` includes Bash, `--settings` present, `--max-budget-usd` present, **no `--max-turns`, no `--bare`**), env is scrubbed, the answer is parsed+validated, invalid output retries, `is_error:true` is treated as failure, fatal errors fail loud, citations validated against real paths.
- **CLI/mode:** `--mode explore` (default) routes to explore (injected); `--mode fixed` routes to the deterministic path; gate still short-circuits under threshold.
- **Live smoke (optional, marked):** one real `claude -p` explore over `tests/fixtures/corpus_large/` (or this repo) asserting a valid cited answer comes back.
- Fixed-mode determinism tests are retained unchanged.

## 10. Acceptance criteria
- Explore is the default; an over-threshold corpus + question returns a small, **cited** answer from an adaptive agent, with the corpus never entering the orchestrator's context.
- Bash is genuinely restricted: the guard denies every command in the deny matrix (unit-tested) and the injected hook blocks them headlessly (the verified mechanism).
- `--mode fixed` still produces the deterministic map-reduce answer.
- Explore fails loud (typed error, clean CLI message) — never a silent fixed fallback.
- Zero new third-party/compiled deps (stdlib + the `claude` CLI). Journal records the explore run.

## 11. Open follow-ups (not blockers)
- Full tool-by-tool session trace via `--output-format stream-json` (the "record everything" ask).
- Budget/effort calibration from journal data; allowlist expansion as needs arise.
- Optional `cd`-scoping hardening / running the agent in a copied-corpus temp dir for hard isolation.
