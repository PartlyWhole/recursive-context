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
