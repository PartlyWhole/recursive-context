"""Run the worked example end-to-end against the fixture and print the intake reduction.
With a live `claude` on PATH this exercises real map-reduce; otherwise pass --fake."""
import json, sys
from rlm_query.cli import main

if __name__ == "__main__":
    argv = ["run", "module_*.py", "--root", "tests/fixtures/corpus_large",
            "--question", "what does feature_3_7 return?",
            "--threshold-tokens", "50000", "--journal", ".recursive-context/journal"]
    sys.exit(main(argv))
