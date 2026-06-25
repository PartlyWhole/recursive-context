"""Run the worked example end-to-end against the fixture and print the intake reduction.
Requires a live `claude` on PATH, logged in on a Pro/Max subscription.
The fake-executor path (for CI) is covered by tests/test_bench.py."""
import json, sys
from rlm_query.cli import main

if __name__ == "__main__":
    argv = ["run", "module_*.py", "--root", "tests/fixtures/corpus_large",
            "--question", "what does feature_3_7 return?",
            "--threshold-tokens", "50000", "--journal", ".recursive-context/journal"]
    sys.exit(main(argv))
