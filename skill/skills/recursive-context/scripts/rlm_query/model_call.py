from __future__ import annotations
import json, os, shutil, subprocess
from .errors import ClaudeNotFound, BadModelOutput, AuthError, TransientModelError, ModelCallError

# design §8 — keep in sync: Vars that route Claude Code to METERED API billing — scrubbed to force subscription auth.
_BILLING_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                 "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")

def _clean_env(src: dict | None = None) -> dict:
    env = dict(os.environ if src is None else src)
    for v in _BILLING_VARS:
        env.pop(v, None)
    env["CLAUDECODE"] = ""          # clear (not remove) to dodge the nested-session abort
    return env

def build_argv(prompt: str, *, model: str, system_prompt: str, effort: str) -> list[str]:
    # --bare is intentionally NEVER used (it falls back to API-key auth).
    # --effort is the only quality dial (low/medium/high/max); verified against claude 2.1.79.
    # NOTE: --max-turns is NOT a valid CLI flag (confirmed via `claude --help`) — do not add it.
    argv = [
        "claude", "-p", prompt,
        "--model", model,
        "--output-format", "json",
        "--system-prompt", system_prompt,
        "--strict-mcp-config",
        "--effort", effort,
    ]
    assert "--bare" not in argv, "--bare breaks subscription auth"
    return argv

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
