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
