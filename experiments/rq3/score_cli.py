"""RQ3 table, command line (T7.2 S4/S6).

Usage::

    uv run python experiments/rq3/score_cli.py           # re-render results/rq3/table.md
    uv run python experiments/rq3/score_cli.py --check   # exit 1 if table.md != summary.csv

``summary.csv`` and ``decisions.csv`` are written by ``score_io`` from the scored runs; the table
is only ever rendered from ``summary.csv``, so ``--check`` proves the two agree and that the
headline row (PR-tier ``statistical`` detection) is there.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

# run as a script: import rq3.* and (through rq3.score) mutations.*
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmarks"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rq3.score_io import check_table, read_summary, render_table

RESULTS = Path(__file__).resolve().parents[2] / "results" / "rq3"


def main(argv: Sequence[str] | None = None) -> int:
    """Render or check ``table.md``; returns the exit code."""
    parser = argparse.ArgumentParser(description="RQ3 table (T7.2 S4/S6)")
    parser.add_argument("--summary", type=Path, default=RESULTS / "summary.csv")
    parser.add_argument("--table", type=Path, default=RESULTS / "table.md")
    parser.add_argument("--check", action="store_true", help="compare, do not write")
    args = parser.parse_args(argv)
    if args.check:
        problems = check_table(args.table, args.summary)
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1 if problems else 0
    args.table.write_text(render_table(read_summary(args.summary)), encoding="utf-8")
    print(f"wrote {args.table}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
