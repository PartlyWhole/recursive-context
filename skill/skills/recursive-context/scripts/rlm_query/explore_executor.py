from __future__ import annotations
import json
import os
import shutil
import subprocess
from .config import Config
from .model_call import _clean_env, _parse_envelope, _raise_for_returncode
from .explore_settings import write_settings_file
from .errors import ClaudeNotFound, TransientModelError, AuthError, ModelCallError, BadModelOutput
from .schemas import EXPLORE_SCHEMA, validate
from .executor import ReduceResult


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


def _validate_citations(citations: list, note: str, root: str) -> tuple:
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
                data = _extract_json(out.get("result", ""))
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
