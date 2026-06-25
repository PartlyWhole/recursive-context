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
    try:
        argv = build_explore_argv(prompt, model=config.model, effort=config.effort_explore,
                                  budget_usd=config.explore_budget_usd,
                                  settings_path=settings_path)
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
