"""RQ1 analysis, command line (T7.3 S3/S4).

Usage::

    uv run python experiments/rq1/analyze_cli.py [--runs runs/rq1] [--seed 1234]

Reads every cell's newest complete run (``collect.py``), writes ``results/rq1/drops.csv`` (one row
per config x perturbation x metric, plus the ``answer_correctness`` rows without the
``closed_book_answerable`` cases, column ``closed_book``), one heatmap per metric present,
``fix_first.md`` (BH q 0.10 over all cells) and ``results/_inputs/rq1/drops_input.parquet`` (the
paired per-case differences), then prints the worst cell. Same runs and seed -> byte-identical
``drops.csv``.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import polars as pl

# run as a script: import rq1.*
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rq1.analyze import drop_table, fix_first, paired_diffs, write_heatmap
from rq1.collect import collect

REPO = Path(__file__).resolve().parents[2]
HEATMAPS = {"evidence_recall": "evidence", "context_recall": "recall",
            "answer_correctness": "correctness"}  # fmt: skip
CORRECTNESS = "answer_correctness"
N_RESAMPLES = 10_000


def drops(diffs: pl.DataFrame, seed: int, n_resamples: int = N_RESAMPLES) -> pl.DataFrame:
    """All cells (``closed_book`` = "included") plus correctness without closed-book cases."""
    table = drop_table(diffs, n_resamples=n_resamples, seed=seed)
    table = table.with_columns(pl.lit("included").alias("closed_book"))
    correctness = diffs.filter(pl.col("metric") == CORRECTNESS)
    if correctness.height:
        excluded = drop_table(correctness, n_resamples=n_resamples, seed=seed,
                              exclude_closed_book=True)  # fmt: skip
        table = pl.concat([table, excluded.with_columns(pl.lit("excluded").alias("closed_book"))])
    return table.sort(
        ["closed_book", "config", "perturbation", "metric"], descending=[True, False, False, False]
    )


def fix_first_md(table: pl.DataFrame) -> str:
    """The top-5 list as Markdown (all cells with the closed-book cases included)."""
    top = fix_first(table.filter(pl.col("closed_book") == "included").drop("closed_book"))
    lines = ["# RQ1: fix first", "", "Largest drops with BH-adjusted p < 0.10 over all cells.", "",
             "| config | perturbation | metric | drop | 95 % CI | p (BH) |",
             "| --- | --- | --- | --- | --- | --- |"]  # fmt: skip
    for r in top.iter_rows(named=True):
        lines.append(f"| {r['config']} | {r['perturbation']} | {r['metric']} | {r['drop']:.3f} | "
                     f"[{r['ci_low']:.3f}, {r['ci_high']:.3f}] | {r['p_bh']:.4f} |")  # fmt: skip
    if not top.height:
        lines.append("| – | – | – | – | – | – |")
    return "\n".join(lines) + "\n"


def write_outputs(diffs: pl.DataFrame, results: Path, inputs: Path, seed: int) -> pl.DataFrame:
    """Write every RQ1 output; return the drop table."""
    table = drops(diffs, seed)
    results.mkdir(parents=True, exist_ok=True)
    table.write_csv(results / "drops.csv", float_precision=6)
    for metric, stem in HEATMAPS.items():
        included = table.filter(pl.col("closed_book") == "included")
        if included.filter(pl.col("metric") == metric).height:
            write_heatmap(included, metric, results / f"heatmap_{stem}.png")
    (results / "fix_first.md").write_text(fix_first_md(table), encoding="utf-8")
    inputs.mkdir(parents=True, exist_ok=True)
    diffs.write_parquet(inputs / "drops_input.parquet", compression="zstd", statistics=False)
    return table


def main(argv: Sequence[str] | None = None) -> int:
    """Collect the grid runs and write the RQ1 outputs; 1 when no cell has a complete run."""
    parser = argparse.ArgumentParser(description="RQ1 analysis (T7.3 S3/S4)")
    parser.add_argument("--runs", type=Path, default=REPO / "runs/rq1")
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--results", type=Path, default=REPO / "results/rq1")
    parser.add_argument("--inputs", type=Path, default=REPO / "results/_inputs/rq1")
    args = parser.parse_args(argv)
    frame, missing = collect(args.runs)
    for name in missing:
        print(f"no complete run: {name}", file=sys.stderr)
    if not frame.height:
        print("no cell has a complete run", file=sys.stderr)
        return 1
    table = write_outputs(paired_diffs(frame), args.results, args.inputs, args.seed)
    worst = table.filter(pl.col("closed_book") == "included").sort("drop").row(0, named=True)
    print(f"worst: {worst['config']} / {worst['perturbation']} / {worst['metric']}: "
          f"{worst['drop']:.3f} [{worst['ci_low']:.3f}, {worst['ci_high']:.3f}]")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
