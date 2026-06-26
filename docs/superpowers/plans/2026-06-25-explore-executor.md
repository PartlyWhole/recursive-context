# ExploreExecutor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a model-decided `ExploreExecutor` as the new default mode — one read-only-plus-guarded-Bash `claude -p` agent that adaptively explores an over-threshold corpus and returns a small cited answer — while keeping the fixed map-reduce available as `--mode fixed`.

**Architecture:** Slot a new executor behind the existing CLI `run` path. The gate (`measure`) runs first either way. When it fires: `--mode explore` (default) routes to `ExploreExecutor`, which spawns one `claude -p` agent (cwd = corpus root) with `Read/Grep/Glob` + `Bash` restricted by an injected `PreToolUse` hook guard (`bash_guard.py`), parses/validates the agent's cited JSON answer, and returns a `ReduceResult`; `--mode fixed` runs the unchanged chunk→plan→`SubprocessExecutor` path. Explore **fails loud** — never silently falls back to fixed. The corpus never enters the orchestrator's context (the agent is a separate process; only the small answer returns).

**Tech Stack:** Python 3.11+ stdlib only (`shlex`, `tempfile`, `subprocess`, `json`, `argparse`, `os`, `shutil`). Tests use `pytest` with an **injected fake agent** — never call real `claude` in unit tests. The `claude` CLI is the sole external dependency. Run the suite with `python3 -m pytest -q` from the repo root.

---

## Authoritative inputs (already read — do not re-derive)

- Spec: [`docs/superpowers/specs/2026-06-25-explore-executor-design.md`](../specs/2026-06-25-explore-executor-design.md) — implement this.
- Decisions + verified live-CLI facts: [`docs/DECISIONS.md`](../../DECISIONS.md) (D5a/D5b + "Grounded facts").

**Non-negotiable facts (verified against `claude` 2.1.79 — trust them):**
- `--effort low|medium|high|max` is the real effort knob. **`--max-turns` does NOT exist** (never add it). **`--bare` is forbidden** (breaks subscription auth).
- `--allowedTools` does **NOT** sandbox Bash in `-p` mode. The ONLY headless Bash restriction is a **`PreToolUse` hook** injected via `--settings`: the guard reads the hook JSON on stdin (`tool_input.command`) and **exits 0 = allow, exit 2 = deny** (stderr = reason fed back to the model). The run continues after a denial.
- Reuse `model_call._clean_env` (scrub `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_USE_BEDROCK/_VERTEX/_FOUNDRY`; set `CLAUDECODE=""`).
- Envelope (`--output-format json`) keys: `result` (str = answer), `usage` (incl `output_tokens`), `is_error` (bool — can be true on exit 0; treat as failure), `num_turns`, `total_cost_usd`, `subtype`.

## Existing code this plan reuses or modifies

Package root: `skill/skills/recursive-context/scripts/rlm_query/` (importable as `rlm_query` via `pyproject.toml` `pythonpath`).

- **Reuse unchanged:** `corpus.py` (`resolve`, `total_bytes`), `measure.py` (`gate`), `journal.py` (`append`), `errors.py` (`RlmError`, `ClaudeNotFound`, `AuthError`, `BadModelOutput`, `TransientModelError`, `ModelCallError`), `executor.py` (`ReduceResult` dataclass: `answer, citations, coverage_note, usage, errored_chunk_ids`), all fixed-mode modules (`chunker`, `planner`, `prepass`, `reduce`).
- **Modify:** `schemas.py` (add `EXPLORE_SCHEMA`), `config.py` (add `mode`, `explore_budget_usd`, `effort_explore`, `explore_timeout`, `bash_allowlist`), `model_call.py` (extract two shared helpers, reuse in `run_claude`), `cli.py` (add `--mode`/`--budget-usd`, route, journal `mode`).
- **Create:** `bash_guard.py`, `explore_settings.py`, `explore_executor.py`.

## File structure (new + touched)

| File | Responsibility |
|---|---|
| `…/rlm_query/bash_guard.py` (new) | `is_allowed(command, *, corpus_root, allowlist)` pure function + `DEFAULT_ALLOWLIST` + standalone hook `__main__` (stdin JSON → exit 0/2). No `rlm_query` imports (runs as a bare script). |
| `…/rlm_query/explore_settings.py` (new) | `guard_script_path()` + `write_settings_file(*, corpus_root, allowlist)` → temp `--settings` JSON wiring the `PreToolUse` Bash guard. |
| `…/rlm_query/explore_executor.py` (new) | `build_explore_prompt`, `build_explore_argv`, `run_explore_agent` (default agent runner), `_extract_json`, `_validate_citations`, `ExploreExecutor.explore(...)` → `ReduceResult`. |
| `…/rlm_query/schemas.py` (mod) | add `EXPLORE_SCHEMA`. |
| `…/rlm_query/config.py` (mod) | add explore knobs. |
| `…/rlm_query/model_call.py` (mod) | extract `_raise_for_returncode` + `_parse_envelope`; reuse in `run_claude`. |
| `…/rlm_query/cli.py` (mod) | `--mode explore\|fixed` (default explore) + `--budget-usd`; route; journal `mode`. |
| `…/recursive-context/SKILL.md` (mod) | note the `--mode` default. |
| `tests/test_bash_guard.py` (new) | guard allow/deny matrix + hook entrypoint. |
| `tests/test_explore_settings.py` (new) | settings-file generation. |
| `tests/test_explore_executor.py` (new) | argv, env-scrub, parse/validate/retry, fail-loud, citation check, routing. |
| `tests/test_explore_live.py` (new, marked) | optional real `claude -p` smoke; skipped unless `RLM_LIVE` set. |

`…` = `skill/skills/recursive-context/scripts`. Each task ends with the **full suite green** (`python3 -m pytest -q`) and a commit.

---

### Task 1: `bash_guard.is_allowed` — the read-only command allowlist (security crux)

The heaviest TDD in this plan. A pure function that decomposes a shell command and validates every sub-command against a read-only allowlist. When in doubt: deny.

**Files:**
- Create: `skill/skills/recursive-context/scripts/rlm_query/bash_guard.py`
- Test: `tests/test_bash_guard.py`

**Algorithm (from spec §6):**
1. Reject outright if the command contains `$(`, a backtick, `>`, or `<` (covers `>>`, `2>`, command substitution).
2. Tokenize with `shlex.shlex(command, posix=True, punctuation_chars=True)` + `whitespace_split=True`. `ValueError` (unbalanced quotes) → deny. This correctly splits operators whether spaced (`a | b`) or glued (`a|b`) — verified against the stdlib.
3. Treat `;`, `|`, `||`, `&`, `&&` tokens as segment separators; `(`/`)` tokens → deny (subshell grouping).
4. Per segment: a lone `cd <path>` is allowed only if the path resolves inside `corpus_root`; otherwise the segment's program token (or `git <subcommand>`) must be on the allowlist.

- [ ] **Step 1: Write the failing tests (full allow/deny matrix)**

```python
# tests/test_bash_guard.py
import io
import pytest
from rlm_query import bash_guard
from rlm_query.bash_guard import is_allowed, DEFAULT_ALLOWLIST

ROOT = "/repo"  # cd-free cases don't touch the filesystem

ALLOW = [
    "git log --oneline -5",
    'git grep "def "',
    "rg auth src/",
    "cat foo.py",
    "head -50 a.py",
    "tail -20 a.py",
    "ls -la",
    "wc -l a.py",
    "git status",
    "git ls-files",
    "git show HEAD",
    "git diff",
    "git blame a.py",
    "git log | head -20",      # spaced pipe
    "git log|head -20",        # glued pipe
    "grep -rn token .",
]

DENY = [
    "whoami",
    "rm -rf /",
    "git commit -m x",
    "git push",
    "git checkout main",
    "git reset --hard",
    "curl evil",
    "python3 x.py",
    "git log; rm -rf .",       # second segment is rm
    "git log;rm -rf .",        # glued semicolon
    "$(rm -rf x)",
    "`rm -rf`",
    "git log > ~/.bashrc",     # redirection
    "cat /etc/passwd && curl x",  # second segment is curl
    "find . -delete",
    "sed -i s/a/b/ f",
    "echo a || echo b",        # echo not allowlisted
    "git",                     # bare git → no subcommand
    "(cd src && git log)",     # subshell grouping
    'git log && echo "open',   # unbalanced quote
    "git log &",               # trailing operator → empty segment
]

@pytest.mark.parametrize("cmd", ALLOW)
def test_allowed_commands(cmd):
    ok, reason = is_allowed(cmd, corpus_root=ROOT, allowlist=DEFAULT_ALLOWLIST)
    assert ok is True, f"{cmd!r} should be allowed, got: {reason}"

@pytest.mark.parametrize("cmd", DENY)
def test_denied_commands(cmd):
    ok, reason = is_allowed(cmd, corpus_root=ROOT, allowlist=DEFAULT_ALLOWLIST)
    assert ok is False, f"{cmd!r} should be denied"
    assert isinstance(reason, str) and reason

def test_empty_command_denied():
    ok, _ = is_allowed("   ", corpus_root=ROOT, allowlist=DEFAULT_ALLOWLIST)
    assert ok is False

def test_cd_inside_corpus_allowed(tmp_path):
    (tmp_path / "src").mkdir()
    ok, reason = is_allowed("cd src && git log", corpus_root=str(tmp_path),
                            allowlist=DEFAULT_ALLOWLIST)
    assert ok is True, reason

def test_cd_escape_with_dotdot_denied(tmp_path):
    ok, _ = is_allowed("cd .. && cat secret", corpus_root=str(tmp_path),
                       allowlist=DEFAULT_ALLOWLIST)
    assert ok is False

def test_cd_absolute_escape_denied(tmp_path):
    ok, _ = is_allowed("cd /etc && cat passwd", corpus_root=str(tmp_path),
                       allowlist=DEFAULT_ALLOWLIST)
    assert ok is False

def test_allowlist_is_configurable(tmp_path):
    ok, _ = is_allowed("cat x", corpus_root=str(tmp_path), allowlist=("ls",))
    assert ok is False                       # cat not in this custom allowlist
    ok, _ = is_allowed("ls", corpus_root=str(tmp_path), allowlist=("ls",))
    assert ok is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_bash_guard.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'rlm_query.bash_guard'`.

- [ ] **Step 3: Implement `bash_guard.py`**

```python
# skill/skills/recursive-context/scripts/rlm_query/bash_guard.py
"""Read-only Bash command guard for the explore agent.

Runs both as an importable module (`is_allowed`, `DEFAULT_ALLOWLIST`) and as a
standalone PreToolUse hook (`python3 bash_guard.py --corpus-root <dir>`): reads
the hook JSON on stdin, exits 0 to allow or 2 (reason on stderr) to deny.
Imports only the standard library so it can run as a bare script via --settings.
"""
from __future__ import annotations
import os
import shlex

# Read-only allowlist (spec §6). git write subcommands, find, sed, awk are
# deliberately excluded. Entries are "program" or "git <subcommand>".
DEFAULT_ALLOWLIST = (
    "git log", "git grep", "git show", "git diff", "git blame",
    "git status", "git ls-files",
    "rg", "grep", "ls", "wc", "head", "tail", "cat",
)

_REJECT_SUBSTRINGS = ("$(", "`", ">", "<")   # substitution / redirection
_SEPARATORS = {";", "|", "||", "&", "&&"}


def is_allowed(command, *, corpus_root, allowlist=DEFAULT_ALLOWLIST):
    """Return (allowed: bool, reason: str). Conservative: when in doubt, deny."""
    if not command or not command.strip():
        return (False, "empty command")
    for bad in _REJECT_SUBSTRINGS:
        if bad in command:
            return (False, f"forbidden substitution/redirection: {bad!r}")
    lex = shlex.shlex(command, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        tokens = list(lex)
    except ValueError as exc:
        return (False, f"unparsable command: {exc}")
    segments, cur = [], []
    for tok in tokens:
        if tok in _SEPARATORS:
            segments.append(cur)
            cur = []
        elif tok in ("(", ")"):
            return (False, "subshell grouping not allowed")
        else:
            cur.append(tok)
    segments.append(cur)
    for seg in segments:
        ok, reason = _check_segment(seg, corpus_root, allowlist)
        if not ok:
            return (False, reason)
    return (True, "ok")


def _check_segment(seg, corpus_root, allowlist):
    if not seg:
        return (False, "empty segment (dangling operator)")
    if seg[0] == "cd":
        if len(seg) != 2:
            return (False, "unsupported cd form")
        return _check_cd(seg[1], corpus_root)
    prog = seg[0]
    if prog == "git":
        if len(seg) < 2:
            return (False, "bare git not allowed")
        key = f"git {seg[1]}"
    else:
        key = prog
    if key not in allowlist:
        return (False, f"program not allowed: {key}")
    return (True, "ok")


def _check_cd(path, corpus_root):
    root_real = os.path.realpath(corpus_root)
    target = path if os.path.isabs(path) else os.path.join(root_real, path)
    target_real = os.path.realpath(target)
    if target_real == root_real or target_real.startswith(root_real + os.sep):
        return (True, "ok")
    return (False, f"cd escapes corpus root: {path}")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_bash_guard.py -q`
Expected: PASS (all matrix + cd cases green).

- [ ] **Step 5: Run the full suite**

Run: `python3 -m pytest -q`
Expected: PASS (58 prior + new bash_guard tests).

- [ ] **Step 6: Commit**

```bash
git add skill/skills/recursive-context/scripts/rlm_query/bash_guard.py tests/test_bash_guard.py
git commit -m "$(cat <<'EOF'
feat(explore): bash_guard.is_allowed read-only command allowlist

Decompose shell commands (split on &&/;/|, reject $(/`/>/<, scope cd inside
corpus_root) and validate each sub-command against a read-only allowlist.
Heavy TDD over the spec's allow/deny matrix.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

### Task 2: `bash_guard` hook entrypoint (stdin JSON → exit 0/2)

The standalone `__main__` that the injected `--settings` PreToolUse hook invokes.

**Files:**
- Modify: `skill/skills/recursive-context/scripts/rlm_query/bash_guard.py`
- Test: `tests/test_bash_guard.py` (add)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_bash_guard.py  (append)
import json

def _run_hook(command, corpus_root, allow=None):
    argv = ["--corpus-root", corpus_root]
    for prog in (allow or []):
        argv += ["--allow", prog]
    stdin = io.StringIO(json.dumps({"tool_input": {"command": command}}))
    err = io.StringIO()
    rc = bash_guard._main(argv=argv, stdin=stdin, stderr=err)
    return rc, err.getvalue()

def test_hook_allows_readonly_command():
    rc, _ = _run_hook("git log --oneline", "/repo")
    assert rc == 0

def test_hook_denies_write_command_with_reason_on_stderr():
    rc, err = _run_hook("rm -rf /", "/repo")
    assert rc == 2
    assert "deni" in err.lower() or "not allowed" in err.lower()

def test_hook_denies_when_stdin_is_not_valid_json():
    err = io.StringIO()
    rc = bash_guard._main(argv=["--corpus-root", "/repo"],
                          stdin=io.StringIO("not json"), stderr=err)
    assert rc == 2

def test_hook_denies_when_command_key_missing():
    err = io.StringIO()
    rc = bash_guard._main(argv=["--corpus-root", "/repo"],
                          stdin=io.StringIO("{}"), stderr=err)
    assert rc == 2

def test_hook_honors_custom_allow_flags():
    rc, _ = _run_hook("cat x", "/repo", allow=["ls"])   # cat not allowed
    assert rc == 2
    rc, _ = _run_hook("ls", "/repo", allow=["ls"])
    assert rc == 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_bash_guard.py -k hook -q`
Expected: FAIL with `AttributeError: module 'rlm_query.bash_guard' has no attribute '_main'`.

- [ ] **Step 3: Implement the hook entrypoint**

Append to `bash_guard.py`:

```python
def _main(argv=None, stdin=None, stderr=None):
    import argparse
    import json
    import sys
    stdin = stdin if stdin is not None else sys.stdin
    stderr = stderr if stderr is not None else sys.stderr
    parser = argparse.ArgumentParser(prog="bash_guard")
    parser.add_argument("--corpus-root", required=True)
    parser.add_argument("--allow", action="append", default=None)
    args = parser.parse_args(argv)
    allowlist = tuple(args.allow) if args.allow else DEFAULT_ALLOWLIST
    try:
        payload = json.loads(stdin.read())
        command = payload["tool_input"]["command"]
    except (ValueError, TypeError, KeyError):
        stderr.write("bash_guard: could not read tool_input.command from hook input")
        return 2
    ok, reason = is_allowed(command, corpus_root=args.corpus_root, allowlist=allowlist)
    if ok:
        return 0
    stderr.write(f"bash_guard denied: {reason}")
    return 2


if __name__ == "__main__":
    raise SystemExit(_main())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_bash_guard.py -q`
Expected: PASS.

- [ ] **Step 5: Smoke-test the standalone hook invocation (the real mechanism)**

Run:
```bash
echo '{"tool_input":{"command":"rm -rf /"}}' | \
  python3 skill/skills/recursive-context/scripts/rlm_query/bash_guard.py --corpus-root /repo; echo "exit=$?"
echo '{"tool_input":{"command":"git log"}}' | \
  python3 skill/skills/recursive-context/scripts/rlm_query/bash_guard.py --corpus-root /repo; echo "exit=$?"
```
Expected: first prints `bash_guard denied: ...` then `exit=2`; second prints nothing then `exit=0`.

- [ ] **Step 6: Run the full suite**

Run: `python3 -m pytest -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add skill/skills/recursive-context/scripts/rlm_query/bash_guard.py tests/test_bash_guard.py
git commit -m "$(cat <<'EOF'
feat(explore): bash_guard PreToolUse hook entrypoint (stdin JSON -> exit 0/2)

Standalone __main__ reads the hook's tool_input.command, runs is_allowed, and
exits 0 (allow) or 2 (deny, reason on stderr) — the verified headless Bash
restriction mechanism.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

### Task 3: `EXPLORE_SCHEMA` in `schemas.py`

The cited-answer schema the explore agent must emit (validated + retried).

**Files:**
- Modify: `skill/skills/recursive-context/scripts/rlm_query/schemas.py`
- Test: `tests/test_schemas.py` (add)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_schemas.py  (append; module already imports validate + schemas)
from rlm_query.schemas import EXPLORE_SCHEMA

def test_explore_schema_accepts_valid_answer():
    obj = {"answer": "it logs in via handler X",
           "citations": [{"file": "auth/login.py", "span": "L10-L24"}],
           "coverage_note": "searched auth/ and api/"}
    ok, err = validate(obj, EXPLORE_SCHEMA)
    assert ok is True and err is None

def test_explore_schema_rejects_missing_citations():
    obj = {"answer": "x", "coverage_note": "y"}
    ok, err = validate(obj, EXPLORE_SCHEMA)
    assert ok is False and "citations" in err

def test_explore_schema_rejects_bad_citation_item():
    obj = {"answer": "x", "citations": [{"file": "a.py"}], "coverage_note": "y"}
    ok, err = validate(obj, EXPLORE_SCHEMA)
    assert ok is False                       # missing "span"
```

(Confirm `tests/test_schemas.py` already does `from rlm_query.schemas import ... validate`; if it only imports specific names, add `EXPLORE_SCHEMA` to that import or import as above.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_schemas.py -k explore -q`
Expected: FAIL with `ImportError: cannot import name 'EXPLORE_SCHEMA'`.

- [ ] **Step 3: Implement the schema**

Add to `schemas.py` after `REDUCE_SCHEMA`:

```python
EXPLORE_SCHEMA = {
    "answer": str,
    "citations": ("list", {"file": str, "span": str}),
    "coverage_note": str,
}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_schemas.py -q`
Expected: PASS.

- [ ] **Step 5: Run the full suite + commit**

Run: `python3 -m pytest -q` → PASS.

```bash
git add skill/skills/recursive-context/scripts/rlm_query/schemas.py tests/test_schemas.py
git commit -m "$(cat <<'EOF'
feat(explore): EXPLORE_SCHEMA for the cited explore answer

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

### Task 4: `Config` explore knobs

Add the explore-mode configuration surface (spec §7, §8).

**Files:**
- Modify: `skill/skills/recursive-context/scripts/rlm_query/config.py`
- Test: `tests/test_config.py` (add)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_config.py  (append; module already imports Config)
from rlm_query.bash_guard import DEFAULT_ALLOWLIST

def test_config_explore_defaults():
    c = Config()
    assert c.mode == "explore"
    assert c.explore_budget_usd == 1.0
    assert c.effort_explore == "high"
    assert c.explore_timeout == 300
    assert c.bash_allowlist == DEFAULT_ALLOWLIST

def test_config_explore_overrides():
    c = Config.from_overrides({"mode": "fixed", "explore_budget_usd": 2.5})
    assert c.mode == "fixed" and c.explore_budget_usd == 2.5

def test_config_rejects_unknown_explore_key():
    import pytest
    with pytest.raises(ValueError):
        Config.from_overrides({"explore_budgett": 2.0})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_config.py -k explore -q`
Expected: FAIL (`AttributeError: 'Config' object has no attribute 'mode'`).

- [ ] **Step 3: Implement the config additions**

In `config.py`, add the import and fields:

```python
from .bash_guard import DEFAULT_ALLOWLIST
```

Add these fields to the `Config` dataclass (after `journal_path`):

```python
    mode: str = "explore"                # "explore" (default) | "fixed"
    explore_budget_usd: float = 1.0      # --max-budget-usd cap for the explore agent
    effort_explore: str = "high"         # the agent IS the reasoning (constraint #5)
    explore_timeout: int = 300           # seconds; explore is multi-turn
    bash_allowlist: tuple = DEFAULT_ALLOWLIST
```

(`bash_guard` imports only stdlib, so `config → bash_guard` introduces no cycle.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_config.py -q`
Expected: PASS.

- [ ] **Step 5: Run the full suite + commit**

Run: `python3 -m pytest -q` → PASS.

```bash
git add skill/skills/recursive-context/scripts/rlm_query/config.py tests/test_config.py
git commit -m "$(cat <<'EOF'
feat(explore): Config knobs — mode, explore_budget_usd, effort_explore, bash_allowlist

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

### Task 5: `model_call` shared envelope helpers (refactor, behavior-preserving)

Extract the non-zero-exit classification and envelope parsing so the explore runner can reuse the MVP's hardening (`is_error` guard, typed errors). `run_claude`'s observable behavior is unchanged.

**Files:**
- Modify: `skill/skills/recursive-context/scripts/rlm_query/model_call.py`
- Test: `tests/test_model_call.py` (add; existing tests are the regression guard)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_model_call.py  (append)
def test_parse_envelope_returns_turns_and_cost():
    out = mc._parse_envelope(
        '{"result":"hi","usage":{"output_tokens":3},"num_turns":4,"total_cost_usd":0.05}')
    assert out["result"] == "hi"
    assert out["usage"] == {"output_tokens": 3}
    assert out["num_turns"] == 4
    assert out["total_cost_usd"] == 0.05

def test_parse_envelope_error_result_raises():
    with pytest.raises(BadModelOutput):
        mc._parse_envelope('{"is_error": true, "subtype": "x", "result": "boom"}')

def test_raise_for_returncode_zero_is_noop():
    assert mc._raise_for_returncode(0, "") is None

def test_raise_for_returncode_auth():
    with pytest.raises(AuthError):
        mc._raise_for_returncode(1, "unauthorized — please log in")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_model_call.py -k "parse_envelope or returncode" -q`
Expected: FAIL (`AttributeError: module ... has no attribute '_parse_envelope'`).

- [ ] **Step 3: Refactor `model_call.py`**

Add the two helpers and rewrite `run_claude` to use them (keep `_clean_env`, `build_argv`, `_BILLING_VARS` exactly as-is):

```python
def _raise_for_returncode(returncode: int, stderr: str) -> None:
    if returncode == 0:
        return
    stderr = (stderr or "").strip()
    low = stderr.lower()
    if any(m in low for m in ("authenticat", "unauthor", "401", "403", "log in",
                              "login", "no api key", "invalid api key", "credit balance")):
        raise AuthError(f"claude -p auth failure: {stderr}")
    if any(m in low for m in ("rate limit", "429", "overloaded", "529",
                              "temporarily", "timeout", "timed out")):
        raise TransientModelError(f"claude -p transient failure: {stderr}")
    raise ModelCallError(f"claude -p failed (exit {returncode}): {stderr}")


def _parse_envelope(stdout: str) -> dict:
    try:
        payload = json.loads(stdout)
    except (ValueError, TypeError) as exc:
        raise BadModelOutput(f"could not parse claude -p envelope: {exc}") from exc
    if payload.get("is_error"):
        raise BadModelOutput(
            f"claude -p returned an error result (subtype={payload.get('subtype')})")
    try:
        result = payload["result"]
    except KeyError as exc:
        raise BadModelOutput(f"claude -p output missing 'result': {exc}") from exc
    return {"result": result, "usage": payload.get("usage", {}),
            "num_turns": payload.get("num_turns"),
            "total_cost_usd": payload.get("total_cost_usd")}


def run_claude(prompt: str, *, model: str, system_prompt: str, effort: str,
               timeout: int, _runner=subprocess.run, _which=shutil.which) -> dict:
    if _which("claude") is None:
        raise ClaudeNotFound("the `claude` CLI is not on PATH")
    argv = build_argv(prompt, model=model, system_prompt=system_prompt, effort=effort)
    try:
        proc = _runner(argv, env=_clean_env(), timeout=timeout,
                       capture_output=True, text=True)
    except subprocess.TimeoutExpired as exc:
        raise TransientModelError(f"claude -p timed out after {timeout}s") from exc
    _raise_for_returncode(proc.returncode, proc.stderr)
    return _parse_envelope(proc.stdout)
```

(`run_claude` still returns a dict with `result` + `usage`; the two extra keys are harmless to existing callers, which only read `out["result"]` and `out.get("usage", {})`.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_model_call.py -q`
Expected: PASS (new helpers + all 11 existing model_call tests still green — the regression guard).

- [ ] **Step 5: Run the full suite + commit**

Run: `python3 -m pytest -q` → PASS.

```bash
git add skill/skills/recursive-context/scripts/rlm_query/model_call.py tests/test_model_call.py
git commit -m "$(cat <<'EOF'
refactor(model_call): extract _raise_for_returncode + _parse_envelope (shared seam)

Behavior-preserving for run_claude; explore reuses the same is_error guard and
typed-error classification. Envelope parse now also surfaces num_turns/total_cost_usd.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

### Task 6: `explore_settings` — generate the `--settings` Bash-guard wiring

Build the temp `--settings` JSON that injects the `PreToolUse` Bash hook (absolute guard path, corpus root, allowlist). Self-contained per call — no global hook merge.

**Files:**
- Create: `skill/skills/recursive-context/scripts/rlm_query/explore_settings.py`
- Test: `tests/test_explore_settings.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_explore_settings.py
import json
import os
from rlm_query import explore_settings

def test_guard_script_path_points_at_bash_guard():
    p = explore_settings.guard_script_path()
    assert p.endswith(os.path.join("rlm_query", "bash_guard.py"))
    assert os.path.isabs(p) and os.path.exists(p)

def test_write_settings_file_wires_pretooluse_bash_hook(tmp_path):
    path = explore_settings.write_settings_file(
        corpus_root=str(tmp_path), allowlist=("git log", "rg"))
    try:
        data = json.loads((open(path).read()))
        hook = data["hooks"]["PreToolUse"][0]
        assert hook["matcher"] == "Bash"
        cmd = hook["hooks"][0]["command"]
        assert hook["hooks"][0]["type"] == "command"
        assert "bash_guard.py" in cmd
        assert "--corpus-root" in cmd
        assert "--allow" in cmd
        # absolute corpus root present (quoted)
        assert os.path.realpath(str(tmp_path)) in cmd or str(tmp_path) in cmd
    finally:
        os.unlink(path)

def test_write_settings_file_default_allowlist(tmp_path):
    path = explore_settings.write_settings_file(corpus_root=str(tmp_path))
    try:
        cmd = json.loads(open(path).read())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        assert "git log" in cmd      # default allowlist threaded through
    finally:
        os.unlink(path)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_explore_settings.py -q`
Expected: FAIL (`ModuleNotFoundError: No module named 'rlm_query.explore_settings'`).

- [ ] **Step 3: Implement `explore_settings.py`**

```python
# skill/skills/recursive-context/scripts/rlm_query/explore_settings.py
from __future__ import annotations
import json
import os
import shlex
import tempfile
from .bash_guard import DEFAULT_ALLOWLIST


def guard_script_path() -> str:
    """Absolute path to bash_guard.py shipped next to this module."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "bash_guard.py")


def write_settings_file(*, corpus_root: str, allowlist=DEFAULT_ALLOWLIST) -> str:
    """Write a temp --settings JSON wiring the PreToolUse Bash guard. Returns the path.

    Caller owns cleanup (os.unlink). Self-contained — no global hook merge.
    """
    parts = ["python3", guard_script_path(),
             "--corpus-root", os.path.realpath(corpus_root)]
    for prog in allowlist:
        parts += ["--allow", prog]
    command = " ".join(shlex.quote(p) for p in parts)
    settings = {"hooks": {"PreToolUse": [
        {"matcher": "Bash",
         "hooks": [{"type": "command", "command": command}]}]}}
    fd, path = tempfile.mkstemp(prefix="rlm_explore_settings_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(settings, fh)
    return path
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_explore_settings.py -q`
Expected: PASS.

- [ ] **Step 5: Run the full suite + commit**

Run: `python3 -m pytest -q` → PASS.

```bash
git add skill/skills/recursive-context/scripts/rlm_query/explore_settings.py tests/test_explore_settings.py
git commit -m "$(cat <<'EOF'
feat(explore): explore_settings — generate per-call PreToolUse Bash-guard --settings

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

### Task 7: `run_explore_agent` — the default `claude -p` explore runner

Builds the explore argv (with `--allowedTools "Read Grep Glob Bash"`, injected `--settings`, `--max-budget-usd`, `--effort`; **no `--max-turns`, no `--bare`**), runs `claude -p` with a scrubbed env and `cwd = corpus root`, cleans up the temp settings file, and parses the envelope. Injectable runner for tests.

**Files:**
- Create: `skill/skills/recursive-context/scripts/rlm_query/explore_executor.py`
- Test: `tests/test_explore_executor.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_explore_executor.py
import json
import os
import subprocess
import pytest
from rlm_query.config import Config
from rlm_query import explore_executor as ee
from rlm_query.errors import ClaudeNotFound, AuthError, TransientModelError

def _ok_proc(stdout):
    return type("R", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

def test_build_explore_argv_flags():
    argv = ee.build_explore_argv("PROMPT", model="opus", effort="high",
                                 budget_usd=1.0, settings_path="/tmp/s.json")
    assert argv[0] == "claude" and "-p" in argv and "PROMPT" in argv
    assert "--model" in argv and "opus" in argv
    assert "--output-format" in argv and "json" in argv
    assert "--allowedTools" in argv
    i = argv.index("--allowedTools")
    assert "Bash" in argv[i + 1] and "Read" in argv[i + 1]
    assert "--settings" in argv and "/tmp/s.json" in argv
    assert "--strict-mcp-config" in argv
    assert "--effort" in argv and "high" in argv
    assert "--max-budget-usd" in argv and "1.0" in argv
    assert "--max-turns" not in argv          # does not exist in 2.1.79
    assert "--bare" not in argv               # forbidden

def test_run_explore_agent_scrubs_env_and_runs_in_corpus_cwd(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "leak")
    captured = {}
    def spy(argv, env, cwd, timeout, **kw):
        captured["env"] = env
        captured["cwd"] = cwd
        captured["argv"] = argv
        return _ok_proc(json.dumps({"result": '{"answer":"a","citations":[],'
                                    '"coverage_note":"c"}', "usage": {},
                                    "num_turns": 2, "total_cost_usd": 0.04}))
    out = ee.run_explore_agent("P", root=str(tmp_path), config=Config(),
                               _runner=spy, _which=lambda _: "/usr/bin/claude")
    assert "ANTHROPIC_API_KEY" not in captured["env"]
    assert captured["env"]["CLAUDECODE"] == ""
    assert captured["cwd"] == str(tmp_path)
    assert out["num_turns"] == 2 and out["total_cost_usd"] == 0.04

def test_run_explore_agent_cleans_up_settings_file(tmp_path):
    seen = {}
    def spy(argv, env, cwd, timeout, **kw):
        i = argv.index("--settings")
        seen["settings_path"] = argv[i + 1]
        assert os.path.exists(seen["settings_path"])      # exists during the call
        return _ok_proc(json.dumps({"result": "{}", "usage": {}}))
    ee.run_explore_agent("P", root=str(tmp_path), config=Config(),
                         _runner=spy, _which=lambda _: "/usr/bin/claude")
    assert not os.path.exists(seen["settings_path"])      # removed afterward

def test_run_explore_agent_missing_cli_raises(tmp_path):
    with pytest.raises(ClaudeNotFound):
        ee.run_explore_agent("P", root=str(tmp_path), config=Config(),
                             _runner=None, _which=lambda _: None)

def test_run_explore_agent_cleans_up_on_timeout(tmp_path):
    seen = {}
    def boom(argv, env, cwd, timeout, **kw):
        seen["settings_path"] = argv[argv.index("--settings") + 1]
        raise subprocess.TimeoutExpired("claude", timeout)
    with pytest.raises(TransientModelError):
        ee.run_explore_agent("P", root=str(tmp_path), config=Config(),
                             _runner=boom, _which=lambda _: "/usr/bin/claude")
    assert not os.path.exists(seen["settings_path"])      # cleaned up even on error

def test_run_explore_agent_auth_failure_raises(tmp_path):
    def fail(argv, env, cwd, timeout, **kw):
        return type("R", (), {"returncode": 1, "stdout": "",
                              "stderr": "unauthorized — log in"})()
    with pytest.raises(AuthError):
        ee.run_explore_agent("P", root=str(tmp_path), config=Config(),
                             _runner=fail, _which=lambda _: "/usr/bin/claude")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_explore_executor.py -q`
Expected: FAIL (`ModuleNotFoundError: No module named 'rlm_query.explore_executor'`).

- [ ] **Step 3: Implement the prompt builder, argv builder, and runner**

```python
# skill/skills/recursive-context/scripts/rlm_query/explore_executor.py
from __future__ import annotations
import os
import shutil
import subprocess
from .config import Config
from .model_call import _clean_env, _parse_envelope, _raise_for_returncode
from .explore_settings import write_settings_file
from .errors import ClaudeNotFound, TransientModelError


def build_explore_prompt(question: str, globs) -> str:
    globs_str = ", ".join(globs)
    return (
        "You are exploring a code/document corpus on disk to answer a question. "
        "Your working directory is the corpus root; the corpus is the files matching "
        f"these globs (relative to the cwd): {globs_str}.\n"
        "Use your Read, Grep, Glob, and (read-only) Bash tools ADAPTIVELY — grep for "
        "relevant symbols, read only what you need, follow references. Do NOT dump file "
        "contents into your answer; distill it.\n"
        f"QUESTION: {question}\n"
        "When done, end your reply with EXACTLY ONE LINE of JSON (no code fence) matching:\n"
        '{"answer": "<concise answer>", '
        '"citations": [{"file": "<path relative to corpus root>", '
        '"span": "<line range or symbol>"}], '
        '"coverage_note": "<what you did and did not cover>"}'
    )


def build_explore_argv(prompt: str, *, model: str, effort: str,
                       budget_usd: float, settings_path: str) -> list[str]:
    # --max-turns does NOT exist (2.1.79); --bare is forbidden (breaks subscription auth).
    argv = [
        "claude", "-p", prompt,
        "--model", model,
        "--output-format", "json",
        "--allowedTools", "Read Grep Glob Bash",
        "--strict-mcp-config",
        "--settings", settings_path,
        "--effort", effort,
        "--max-budget-usd", str(budget_usd),
    ]
    assert "--bare" not in argv, "--bare breaks subscription auth"
    assert "--max-turns" not in argv, "--max-turns is not a valid flag"
    return argv


def run_explore_agent(prompt: str, *, root: str, config: Config,
                      _runner=subprocess.run, _which=shutil.which) -> dict:
    if _which("claude") is None:
        raise ClaudeNotFound("the `claude` CLI is not on PATH")
    settings_path = write_settings_file(corpus_root=root, allowlist=config.bash_allowlist)
    argv = build_explore_argv(prompt, model=config.model, effort=config.effort_explore,
                              budget_usd=config.explore_budget_usd,
                              settings_path=settings_path)
    try:
        proc = _runner(argv, env=_clean_env(), cwd=root, timeout=config.explore_timeout,
                       capture_output=True, text=True)
    except subprocess.TimeoutExpired as exc:
        raise TransientModelError(
            f"explore agent timed out after {config.explore_timeout}s") from exc
    finally:
        try:
            os.unlink(settings_path)
        except OSError:
            pass
    _raise_for_returncode(proc.returncode, proc.stderr)
    return _parse_envelope(proc.stdout)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_explore_executor.py -q`
Expected: PASS.

- [ ] **Step 5: Run the full suite + commit**

Run: `python3 -m pytest -q` → PASS.

```bash
git add skill/skills/recursive-context/scripts/rlm_query/explore_executor.py tests/test_explore_executor.py
git commit -m "$(cat <<'EOF'
feat(explore): run_explore_agent — claude -p explore runner (argv + env-scrub + cwd)

Read Grep Glob + guarded Bash via injected --settings, --max-budget-usd cap, no
--max-turns / no --bare. Cleans up the temp settings file on success and error.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

### Task 8: `ExploreExecutor.explore` — parse / validate / retry / cite → `ReduceResult`

Drive the agent, extract the trailing JSON line, validate against `EXPLORE_SCHEMA`, retry on transient/parse/schema failures (bounded by `max_attempts`), fail loud on fatal errors, and validate citations against real paths.

**Files:**
- Modify: `skill/skills/recursive-context/scripts/rlm_query/explore_executor.py`
- Test: `tests/test_explore_executor.py` (add)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_explore_executor.py  (append)
from rlm_query.executor import ReduceResult
from rlm_query.errors import BadModelOutput, ModelCallError

def _answer_envelope(answer="found it", citations=None, note="covered auth/",
                     num_turns=3, cost=0.05):
    payload = {"answer": answer,
               "citations": citations if citations is not None else [],
               "coverage_note": note}
    return {"result": json.dumps(payload), "usage": {"output_tokens": 9},
            "num_turns": num_turns, "total_cost_usd": cost}

def test_explore_returns_reduce_result_with_turns_and_cost(tmp_path):
    (tmp_path / "a.py").write_text("def f(): pass\n")
    fake = lambda prompt, **kw: _answer_envelope(
        citations=[{"file": "a.py", "span": "L1"}])
    res = ee.ExploreExecutor(Config(), run_agent=fake).explore(
        "what does f do", root=str(tmp_path), globs=["*.py"])
    assert isinstance(res, ReduceResult)
    assert res.answer == "found it"
    assert res.citations == [{"file": "a.py", "span": "L1"}]
    assert res.usage["num_turns"] == 3 and res.usage["total_cost_usd"] == 0.05
    assert res.errored_chunk_ids == []

def test_explore_extracts_trailing_json_line(tmp_path):
    # Agent emits prose then one JSON line — only the JSON line is parsed.
    payload = {"answer": "yes", "citations": [], "coverage_note": "n"}
    chatty = {"result": "Here is my reasoning...\nAnd more.\n" + json.dumps(payload),
              "usage": {}, "num_turns": 1, "total_cost_usd": 0.01}
    res = ee.ExploreExecutor(Config(), run_agent=lambda p, **kw: chatty).explore(
        "q", root=str(tmp_path), globs=["*.py"])
    assert res.answer == "yes"

def test_explore_retries_on_invalid_then_succeeds(tmp_path):
    calls = {"n": 0}
    def flaky(prompt, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"result": "not json at all", "usage": {}}
        return _answer_envelope(answer="ok")
    res = ee.ExploreExecutor(Config(max_attempts=2), run_agent=flaky).explore(
        "q", root=str(tmp_path), globs=["*.py"])
    assert calls["n"] == 2 and res.answer == "ok"

def test_explore_invalid_every_time_raises_bad_model_output(tmp_path):
    bad = lambda prompt, **kw: {"result": "never json", "usage": {}}
    with pytest.raises(BadModelOutput, match="explore failed"):
        ee.ExploreExecutor(Config(max_attempts=2), run_agent=bad).explore(
            "q", root=str(tmp_path), globs=["*.py"])

def test_explore_schema_violation_retries_then_fails(tmp_path):
    # valid JSON but missing "citations" → schema failure, never satisfied
    half = lambda prompt, **kw: {"result": json.dumps(
        {"answer": "x", "coverage_note": "y"}), "usage": {}}
    with pytest.raises(BadModelOutput):
        ee.ExploreExecutor(Config(max_attempts=2), run_agent=half).explore(
            "q", root=str(tmp_path), globs=["*.py"])

def test_explore_fatal_auth_error_fails_loud(tmp_path):
    def auth(prompt, **kw):
        raise AuthError("subscription expired")
    with pytest.raises(AuthError):
        ee.ExploreExecutor(Config(max_attempts=3), run_agent=auth).explore(
            "q", root=str(tmp_path), globs=["*.py"])

def test_explore_fatal_model_call_error_fails_loud(tmp_path):
    def boom(prompt, **kw):
        raise ModelCallError("exit 2")
    with pytest.raises(ModelCallError):
        ee.ExploreExecutor(Config(max_attempts=3), run_agent=boom).explore(
            "q", root=str(tmp_path), globs=["*.py"])

def test_explore_flags_unverified_citation_in_coverage_note(tmp_path):
    (tmp_path / "real.py").write_text("x\n")
    fake = lambda prompt, **kw: _answer_envelope(
        citations=[{"file": "real.py", "span": "L1"},
                   {"file": "ghost.py", "span": "L9"}], note="base")
    res = ee.ExploreExecutor(Config(), run_agent=fake).explore(
        "q", root=str(tmp_path), globs=["*.py"])
    assert "ghost.py" in res.coverage_note
    assert "unverified" in res.coverage_note.lower()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_explore_executor.py -k "ExploreExecutor or explore_" -q`
Expected: FAIL (`AttributeError: module ... has no attribute 'ExploreExecutor'`).

- [ ] **Step 3: Implement `_extract_json`, `_validate_citations`, and `ExploreExecutor`**

Add to `explore_executor.py`:

```python
import json
from .schemas import EXPLORE_SCHEMA, validate
from .executor import ReduceResult
from .errors import AuthError, ModelCallError, BadModelOutput


def _extract_json(text: str) -> dict:
    """Return the JSON object the agent emitted — the whole reply or its last JSON line."""
    text = (text or "").strip()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                continue
    raise ValueError("no JSON object found in explore result")


def _validate_citations(citations, note, root):
    missing = []
    for c in citations:
        f = c.get("file", "")
        candidate = f if os.path.isabs(f) else os.path.join(root, f)
        if not f or not os.path.exists(candidate):
            missing.append(f or "<empty>")
    if missing:
        note = (note + f" [unverified citations: {', '.join(missing)}]").strip()
    return citations, note


class ExploreExecutor:
    def __init__(self, config: Config, run_agent=run_explore_agent):
        self.config = config
        self.run_agent = run_agent

    def explore(self, question: str, *, root: str, globs) -> ReduceResult:
        prompt = build_explore_prompt(question, globs)
        attempts = max(1, self.config.max_attempts)
        last = "unknown"
        for _ in range(attempts):
            try:
                out = self.run_agent(prompt, root=root, config=self.config)
            except (ClaudeNotFound, AuthError, ModelCallError):
                raise                                  # fatal → fail loud
            except (TransientModelError, BadModelOutput) as exc:
                last = f"transient: {exc}"
                continue
            try:
                data = _extract_json(out["result"])
            except ValueError as exc:
                last = f"parse: {exc}"
                continue
            ok, err = validate(data, EXPLORE_SCHEMA)
            if not ok:
                last = f"schema: {err}"
                continue
            citations, note = _validate_citations(data["citations"],
                                                  data["coverage_note"], root)
            usage = dict(out.get("usage", {}))
            usage["num_turns"] = out.get("num_turns")
            usage["total_cost_usd"] = out.get("total_cost_usd")
            return ReduceResult(answer=data["answer"], citations=citations,
                                coverage_note=note, usage=usage, errored_chunk_ids=[])
        raise BadModelOutput(f"explore failed after {attempts} attempt(s): {last}")
```

(Place the `import json` / `from .schemas …` / `from .executor …` / `from .errors …` lines with the module's other imports at the top; shown here grouped for clarity. `explore_executor → executor` is a one-way import — no cycle.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_explore_executor.py -q`
Expected: PASS.

- [ ] **Step 5: Run the full suite + commit**

Run: `python3 -m pytest -q` → PASS.

```bash
git add skill/skills/recursive-context/scripts/rlm_query/explore_executor.py tests/test_explore_executor.py
git commit -m "$(cat <<'EOF'
feat(explore): ExploreExecutor.explore — parse/validate/retry/cite -> ReduceResult

Extract the agent's trailing JSON, validate vs EXPLORE_SCHEMA, retry transient/
parse/schema failures, fail loud on fatal errors, flag unverified citations.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

### Task 9: CLI mode routing (`--mode explore|fixed`, default explore) + journal `mode`

Wire mode selection into the `run` path. Gate still runs first. Explore is the default; fixed routes to the unchanged map-reduce. Existing fixed-path CLI tests must opt in with `--mode fixed`.

**Files:**
- Modify: `skill/skills/recursive-context/scripts/rlm_query/cli.py`
- Test: `tests/test_cli.py` (modify existing + add)

- [ ] **Step 1: Update existing fixed-path tests to opt into `--mode fixed`, then add explore tests**

In `tests/test_cli.py`, add `"--mode", "fixed"` to the argv of the two tests that inject `_executor_factory` and exercise the map-reduce path:
- `test_run_over_threshold_invokes_executor_and_prints_answer`
- `test_run_cli_catches_auth_error`

For example, the first becomes:

```python
    rc = main(["run", "*.py", "--question", "login", "--root", str(tmp_path),
               "--mode", "fixed",
               "--threshold-tokens", "1", "--journal", str(journal_dir)],
              _executor_factory=lambda cfg: FakeExec(cfg))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is True and out["answer"] == "the answer"
    assert out["mode"] == "fixed"            # NEW: mode is journaled/printed
    assert out["tokens_saved_est"] > 0
    record = json.loads((journal_dir / "runs.jsonl").read_text().strip())
    assert "coverage_note" in record and record["mode"] == "fixed"
```

And add `"--mode", "fixed"` to the `run_cli([...])` argv in `test_run_cli_catches_auth_error`.

Then append new explore-routing tests:

```python
# tests/test_cli.py  (append)
def test_run_default_mode_routes_to_explore(tmp_path, capsys):
    (tmp_path / "a.py").write_text("login handler\n" * 50)
    seen = {}

    class FakeExplore:
        def __init__(self, cfg): pass
        def explore(self, question, *, root, globs):
            from rlm_query.executor import ReduceResult
            seen["question"], seen["root"], seen["globs"] = question, root, globs
            return ReduceResult("explored answer", [{"file": "a.py", "span": "L1"}],
                                "covered", {"num_turns": 4, "total_cost_usd": 0.06,
                                            "output_tokens": 8})

    def _no_fixed(cfg):
        raise AssertionError("fixed executor must not run in explore mode")

    journal_dir = tmp_path / "j"
    rc = main(["run", "*.py", "--question", "login", "--root", str(tmp_path),
               "--threshold-tokens", "1", "--journal", str(journal_dir)],
              _explore_factory=lambda cfg: FakeExplore(cfg),
              _executor_factory=_no_fixed)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["mode"] == "explore"
    assert out["answer"] == "explored answer"
    assert out["citations"] == [{"file": "a.py", "span": "L1"}]
    assert seen["question"] == "login" and seen["globs"] == ["*.py"]
    record = json.loads((journal_dir / "runs.jsonl").read_text().strip())
    assert record["mode"] == "explore" and record["num_turns"] == 4
    assert record["total_cost_usd"] == 0.06 and record["tokens_saved_est"] > 0

def test_run_explore_under_threshold_still_short_circuits(tmp_path, capsys):
    (tmp_path / "a.py").write_text("x" * 10)

    def boom(cfg):
        raise AssertionError("explore must not run under threshold")

    rc = main(["run", "*.py", "--question", "q", "--root", str(tmp_path),
               "--threshold-tokens", "100"], _explore_factory=boom)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["fired"] is False

def test_run_explore_fail_loud_via_run_cli(tmp_path, capsys):
    (tmp_path / "a.py").write_text("y" * 1000)
    from rlm_query.errors import BadModelOutput

    class FailExplore:
        def __init__(self, cfg): pass
        def explore(self, question, *, root, globs):
            raise BadModelOutput("explore failed after 2 attempt(s)")

    rc = run_cli(["run", "*.py", "--question", "q", "--root", str(tmp_path),
                  "--threshold-tokens", "1"],
                 _explore_factory=lambda cfg: FailExplore(cfg))
    captured = capsys.readouterr()
    assert rc == 1 and "recursive-context:" in captured.err  # no silent fallback
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_cli.py -q`
Expected: FAIL — new explore tests error on the unknown `_explore_factory` kwarg / missing `mode` key; the two edited fixed tests fail on `out["mode"]`.

- [ ] **Step 3: Implement CLI mode routing**

Edit `cli.py`. Add the import and the new args, thread `_explore_factory`, and branch after the gate fires.

Imports (top of file):

```python
from .explore_executor import ExploreExecutor
```

In `_build_parser`, inside the `if name == "run":` block, add:

```python
            sp.add_argument("--mode", choices=["explore", "fixed"], default="explore")
            sp.add_argument("--budget-usd", type=float, default=None)
```

In `_config`, map the new flags (guard with `getattr` so the `measure` subcommand, which lacks them, still works):

```python
def _config(args) -> Config:
    overrides = {}
    if args.threshold_tokens is not None:
        overrides["threshold_tokens"] = args.threshold_tokens
    if getattr(args, "mode", None) is not None:
        overrides["mode"] = args.mode
    if getattr(args, "budget_usd", None) is not None:
        overrides["explore_budget_usd"] = args.budget_usd
    return Config.from_overrides(overrides)
```

Update `main`'s signature and the over-threshold branch:

```python
def main(argv=None, *, _executor_factory=lambda cfg: SubprocessExecutor(cfg),
         _explore_factory=lambda cfg: ExploreExecutor(cfg)) -> int:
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
        if args.journal:
            journal_mod.append(verdict, args.journal)
        print(json.dumps(verdict, sort_keys=True))
        return 0

    if cfg.mode == "explore":
        result = _explore_factory(cfg).explore(
            args.question, root=args.root, globs=args.globs)
        answer_tokens = result.usage.get("output_tokens") or (
            len(result.answer) // cfg.chars_per_token)
        record = {**verdict, "mode": "explore",
                  "num_turns": result.usage.get("num_turns"),
                  "total_cost_usd": result.usage.get("total_cost_usd"),
                  "orchestrator_tokens_in": answer_tokens,
                  "tokens_saved_est": verdict["corpus_tokens_est"] - answer_tokens,
                  "coverage_note": result.coverage_note,
                  "had_errors": bool(result.errored_chunk_ids)}
    else:  # cfg.mode == "fixed"
        texts = read_files(args.globs, root=args.root)
        chunks = chunk_corpus(texts, cfg)
        selected = select(chunks, args.question, cfg)
        plan = build_plan(selected, args.question, cfg)
        result = _executor_factory(cfg).execute(plan)
        answer_tokens = result.usage.get("output_tokens") or (
            len(result.answer) // cfg.chars_per_token)
        record = {**verdict, "mode": "fixed", "chunk_count": len(chunks),
                  "prepass_survivors": len(selected), "fanout_count": len(plan.map_tasks),
                  "orchestrator_tokens_in": answer_tokens,
                  "tokens_saved_est": verdict["corpus_tokens_est"] - answer_tokens,
                  "coverage_note": result.coverage_note,
                  "had_errors": bool(result.errored_chunk_ids)}

    if args.journal:
        journal_mod.append(record, args.journal)
    out = {**record, "answer": result.answer, "citations": result.citations}
    print(json.dumps(out, sort_keys=True))
    return 0
```

`run_cli` is unchanged except it forwards `**kwargs` (already does), so `_explore_factory` flows through and `BadModelOutput`/`AuthError` from explore are caught → exit 1 (fail loud, no fallback).

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_cli.py -q`
Expected: PASS.

- [ ] **Step 5: Run the full suite + commit**

Run: `python3 -m pytest -q` → PASS.

```bash
git add skill/skills/recursive-context/scripts/rlm_query/cli.py tests/test_cli.py
git commit -m "$(cat <<'EOF'
feat(explore): CLI --mode explore|fixed (default explore) + journal mode

Gate runs first; explore is the default and fails loud (no silent fixed
fallback); --mode fixed keeps the deterministic map-reduce. Journal records mode,
num_turns, total_cost_usd for explore runs.

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

### Task 10: Document the mode default in `SKILL.md`

Tell the orchestrator that `run` defaults to explore (one adaptive agent) and `--mode fixed` selects the deterministic map-reduce. Keep `test_skill_md.py` green.

**Files:**
- Modify: `skill/skills/recursive-context/SKILL.md`
- Test: `tests/test_skill_md.py` (existing — already passes; optionally assert the mode note)

- [ ] **Step 1: Add an assertion for the mode note (optional, drives the doc edit)**

Append to `tests/test_skill_md.py::test_skill_md_has_frontmatter_and_invocation`:

```python
    assert "--mode" in text
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python3 -m pytest tests/test_skill_md.py -q`
Expected: FAIL on the new `--mode` assertion.

- [ ] **Step 3: Update `SKILL.md`**

In the "Query" step, replace the run command block and add a short note so it reads:

```markdown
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
```

- [ ] **Step 4: Run the suite + commit**

Run: `python3 -m pytest -q` → PASS.

```bash
git add skill/skills/recursive-context/SKILL.md tests/test_skill_md.py
git commit -m "$(cat <<'EOF'
docs(skill): document --mode explore (default) | fixed and fail-loud behavior

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

### Task 11 (optional): live `claude -p` explore smoke test (marked, skipped by default)

One real explore run over a fixture corpus, asserting a valid cited answer comes back. Gated behind `RLM_LIVE` so `python3 -m pytest -q` stays green and offline without real `claude`.

**Files:**
- Modify: `pyproject.toml` (register the `live` marker)
- Test: `tests/test_explore_live.py` (new)

- [ ] **Step 1: Register the marker**

In `pyproject.toml` under `[tool.pytest.ini_options]`, add:

```toml
markers = ["live: hits the real claude CLI; opt in with RLM_LIVE=1"]
```

- [ ] **Step 2: Write the live smoke test**

```python
# tests/test_explore_live.py
import os
import shutil
import pytest
from rlm_query.config import Config
from rlm_query.explore_executor import ExploreExecutor

pytestmark = pytest.mark.live

@pytest.mark.skipif(not os.environ.get("RLM_LIVE"),
                    reason="set RLM_LIVE=1 to run the real claude -p explore smoke test")
@pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not on PATH")
def test_live_explore_returns_cited_answer():
    root = "tests/fixtures/corpus_large"
    res = ExploreExecutor(Config()).explore(
        "What do these modules have in common?", root=root, globs=["*.py"])
    assert isinstance(res.answer, str) and res.answer.strip()
    assert isinstance(res.citations, list)
    assert res.usage.get("num_turns")
```

- [ ] **Step 3: Verify it is skipped by default**

Run: `python3 -m pytest tests/test_explore_live.py -q`
Expected: `1 skipped` (no `RLM_LIVE`). The default suite remains green.

- [ ] **Step 4: (manual, optional) run the live smoke**

Run: `RLM_LIVE=1 python3 -m pytest tests/test_explore_live.py -q`
Expected: one real explore run; PASS with a non-empty cited answer. (Costs ~a few cents; requires a logged-in subscription.)

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml tests/test_explore_live.py
git commit -m "$(cat <<'EOF'
test(explore): optional live claude -p explore smoke (RLM_LIVE-gated, skipped by default)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
EOF
)"
```

---

## Final verification (before finishing the branch)

- [ ] `python3 -m pytest -q` → all green (58 prior + new; live test skipped).
- [ ] Manual guard smoke from Task 2 Step 5 still denies writes / allows reads.
- [ ] `git log --oneline` shows one focused commit per task, each with the `Co-Authored-By: Claude Opus 4.8` trailer.
- [ ] Confirm the helper still imports only stdlib: `grep -rnE '^\s*(import|from) ' skill/skills/recursive-context/scripts/rlm_query | grep -vE '\b(from \.|import (os|sys|json|shlex|shutil|subprocess|tempfile|argparse|glob|dataclasses|concurrent|__future__)\b)'` returns nothing unexpected.

Then use **superpowers:finishing-a-development-branch**. Do NOT `git push` without explicit per-push authorization.

---

## Acceptance-criteria → task map (spec §10)

| Criterion | Task(s) |
|---|---|
| Explore is the default; over-threshold corpus → small cited answer from an adaptive agent; corpus stays out of orchestrator context (separate process) | 7, 8, 9 |
| Bash genuinely restricted — guard denies the full deny matrix (unit) and the injected hook blocks headlessly | 1, 2, 6 |
| `--mode fixed` still produces the deterministic map-reduce | 9 |
| Explore fails loud (typed error, clean CLI message) — never a silent fixed fallback | 8, 9 |
| Zero new third-party/compiled deps (stdlib + `claude`) | all (stdlib-only imports) |
| Journal records the explore run (mode, num_turns, cost) | 9 |

## Self-review notes (done while writing)

- **Spec coverage:** D5a tool scope → Tasks 1/2/6/7; D5b default+fail-loud → Tasks 8/9; EXPLORE_SCHEMA → 3; config knobs → 4; module layout (`bash_guard`, `explore_executor`, settings gen) → 1/2/6/7/8; journal mode → 9; testing strategy (guard matrix, injected fake agent, CLI routing, marked live) → 1/2/7/8/9/11. No spec section left unmapped.
- **Type/name consistency:** `ReduceResult(answer, citations, coverage_note, usage, errored_chunk_ids)` reused verbatim from `executor.py`; explore sets `errored_chunk_ids=[]`. `run_agent(prompt, *, root, config)` signature is identical between the default `run_explore_agent` and every injected fake. `is_allowed(command, *, corpus_root, allowlist)` matches between guard, hook, and settings wiring. `ExploreExecutor.explore(question, *, root, globs)` matches the CLI call site and the `FakeExplore` test double.
- **No placeholders:** every code/edit step shows the full content; the two edited existing CLI tests are spelled out with the exact `--mode fixed` insertion.
