from __future__ import annotations
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from .config import Config
from .planner import Plan
from .reduce import MapResult, assemble_reduce_input
from .schemas import MAP_SCHEMA, REDUCE_SCHEMA, validate
from .model_call import run_claude
from .errors import BadModelOutput, ClaudeNotFound, AuthError, ModelCallError, TransientModelError

@dataclass(frozen=True)
class ReduceResult:
    answer: str
    citations: list
    coverage_note: str
    usage: dict
    errored_chunk_ids: list = field(default_factory=list)

class SubprocessExecutor:
    def __init__(self, config: Config, model_call=run_claude):
        self.config = config
        self.model_call = model_call

    def _one_map(self, task) -> MapResult:
        attempts = max(1, self.config.max_attempts)
        last = "unknown"
        for _ in range(attempts):
            try:
                out = self.model_call(task.prompt, model=self.config.model,
                                      system_prompt="Extract relevant findings as JSON.",
                                      effort=self.config.effort_map, timeout=120)
            except (ClaudeNotFound, AuthError, ModelCallError):
                raise                                   # fatal → abort run, fail loud
            except (TransientModelError, BadModelOutput) as exc:
                last = f"transient: {exc}"; continue
            try:
                data = json.loads(out["result"])
            except (ValueError, TypeError) as exc:
                last = f"parse: {exc}"; continue
            ok, err = validate(data, MAP_SCHEMA)
            if not ok:
                last = f"schema: {err}"; continue
            return MapResult(task.chunk_id, True, data, None)
        return MapResult(task.chunk_id, False, None, last)

    def execute(self, plan: Plan) -> ReduceResult:
        with ThreadPoolExecutor(max_workers=self.config.max_parallel) as pool:
            map_results = list(pool.map(self._one_map, plan.map_tasks))
        reduce_input = assemble_reduce_input(map_results)
        errored = [r.chunk_id for r in map_results if not r.ok]
        prompt = plan.reduce_prompt + "\n\n" + reduce_input
        last = "unknown"
        for _ in range(max(1, self.config.max_attempts)):
            try:
                out = self.model_call(prompt, model=self.config.model,
                                      system_prompt="Synthesize a final answer as JSON.",
                                      effort=self.config.effort_reduce, timeout=180)
            except (ClaudeNotFound, AuthError, ModelCallError):
                raise                                   # fatal → fail loud
            except (TransientModelError, BadModelOutput) as exc:
                last = f"transient: {exc}"; continue
            try:
                data = json.loads(out["result"])
            except (ValueError, TypeError) as exc:
                last = f"parse: {exc}"; continue
            ok, err = validate(data, REDUCE_SCHEMA)
            if not ok:
                last = f"schema: {err}"; continue
            note = data["coverage_note"]
            if errored:
                note = (note + f" [{len(errored)} chunk(s) errored: {','.join(errored)}]").strip()
            return ReduceResult(answer=data["answer"], citations=data["citations"],
                                coverage_note=note, usage=out.get("usage", {}),
                                errored_chunk_ids=errored)
        raise BadModelOutput(f"reduce failed after {max(1, self.config.max_attempts)} attempt(s): {last}")
