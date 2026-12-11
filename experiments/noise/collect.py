"""Turn the block-3 cut's run directories into the T6.3 results (D1524).

A planned run without a run directory (blocked, failed, not run) is printed as
"planned pair <label> missing: <status>: <detail>" and listed in ``results/noise/notes.md``
next to ``sigma.csv`` and ``mde.csv``.

Usage::

    uv run python experiments/noise/collect.py \
        --noop reindex <J4 run dir> runs/noise/cut/ref/runs/<id> \
        --noop rebuild <J4 run dir> <Dependabot run dir>

Reads ``<cut>/cut.json`` (written by ``execute.py``), pairs the churn and repeat runs with ``ref``
and the given no-op pairs (runs made anyway), and writes ``results/noise/sigma.csv``,
``results/noise/mde.csv`` and ``results/_inputs/noise/paired_diffs.parquet`` with the existing
writers. Checks the temp03 answers (two seeds differ on >= 10 % of the answered cases, else the
proxy still overrides sampling options) and each cause switch against ``ref``
(:mod:`noise.cause_switches`: MDE pre-check, expected ``likely_cause``). Exit 1 on a problem.
"""

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmarks"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from noise.cause_switches import BY_NAME, ScenarioUnderpoweredError, decide, precheck, problems
from noise.cut import SCENARIOS, Pair, build_cut, pairs
from noise.noop import REPO
from noise.outputs import mde_rows, paired_diffs, write_mde, write_paired_diffs, write_sigma

from pruefstand.core.config_loader import load_config
from pruefstand.core.errors import PruefstandError
from pruefstand.core.models.run import RunResults
from pruefstand.metrics.registry import MetricRegistry
from pruefstand.store.artifacts import ArtifactStore

SPLIT = "pr"  # every run has the PR run's shape (core with the judged subset + robust_pr)
MIN_CHANGED = 0.10
CUT = Path("runs/noise/cut")
RESULTS = REPO / "results/noise"
PARQUET = REPO / "results/_inputs/noise/paired_diffs.parquet"
Loader = Callable[[str], RunResults]


def answer_change_rate(a: RunResults, b: RunResults) -> float:
    """Share of the cases answered in both runs whose answers differ (0.0 when none are)."""
    first = {r.case_id: r.response.answer for r in a.records if r.response is not None}
    second = {r.case_id: r.response.answer for r in b.records if r.response is not None}
    shared = first.keys() & second.keys()
    if not shared:
        return 0.0
    return sum(first[c] != second[c] for c in shared) / len(shared)


def diffs_of(found: Sequence[Pair], load: Loader) -> pl.DataFrame:
    """The paired diffs of every pair, with the shipped gate policy and metric directions."""
    policy = load_config(REPO / "pruefstand.yaml").gate
    directions = MetricRegistry.full().directions()
    frames = [
        paired_diffs(load(p.base), load(p.candidate), policy, directions=directions,
                     arm=p.arm, kind=p.kind, pair=p.name, split=SPLIT)
        for p in found
    ]  # fmt: skip
    return pl.concat(frames) if frames else pl.DataFrame()


def switch_problems(name: str, ref: RunResults, switch: RunResults) -> list[str]:
    """What is wrong with one cause switch of the cut, judged against ``ref``."""
    scenario = BY_NAME[name]
    cfg = load_config(REPO / f"experiments/noise/configs/scenario_{name}.yaml")
    try:
        precheck(ref, scenario, cfg)
    except ScenarioUnderpoweredError as err:
        return [str(err)]
    return problems(scenario, switch, decide(ref, switch, cfg))


def temp03_problems(load: Loader) -> list[str]:
    """The >= 10 % different-answers check of the two temp03 seeds (N2)."""
    rate = answer_change_rate(load("churn-temp03-1"), load("churn-temp03-2"))
    if rate < MIN_CHANGED:
        return [f"temp03 seeds differ on {rate:.1%} of answers (< 10 %): sampling is overridden"]
    return []


def loader(run_dirs: Mapping[str, str]) -> Loader:
    """Read a run by cut label (``ref``, ``churn-temp03-1``, ...) or by directory."""

    def load(key: str) -> RunResults:
        path = Path(run_dirs.get(key, key))
        return ArtifactStore(path.parent).read_run(path).results

    return load


def missing(rows: Sequence[Mapping[str, object]]) -> list[str]:
    """One line per planned run of the cut without a run directory (blocked, failed, not run)."""
    by_label = {str(r["label"]): r for r in rows}
    planned = [run.label for run in build_cut()]  # blocked runs included
    lines = []
    for label in planned:
        row = by_label.get(label)
        if row is None or not row.get("run_dir"):
            status = "not run" if row is None else f"{row.get('status')}: {row.get('detail')}"
            lines.append(f"planned pair {label} missing: {status}")
    return lines


def write_notes(path: Path, lines: Sequence[str]) -> None:
    """``notes.md`` next to ``sigma.csv`` / ``mde.csv``: the planned pairs they lack."""
    body = "\n".join(f"- {line}" for line in lines) if lines else "- none"
    text = (
        "# Noise study notes (block-3 cut, D1524)\n\n"
        "Planned pairs missing from `sigma.csv` and `mde.csv`:\n\n" + body + "\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def collect(
    cut: Path,
    noop: Sequence[tuple[str, Path, Path]],
    *,
    load: Loader | None = None,
    results: Path = RESULTS,
    parquet: Path = PARQUET,
) -> int:
    """Write the result files and print the checks; 1 if a check found a problem."""
    rows = json.loads((cut / "cut.json").read_text(encoding="utf-8"))
    dirs = {r["label"]: r["run_dir"] for r in rows if r["run_dir"]}
    load = load or loader(dirs)
    gaps = missing(rows)
    for line in gaps:
        print(line)
    write_notes(results / "notes.md", gaps)
    found = [
        p
        for p in pairs(build_cut(), noop)
        if p.arm == "noop" or {p.base, p.candidate} <= dirs.keys()
    ]
    diffs = diffs_of(found, load)
    write_sigma(results / "sigma.csv", diffs)
    write_mde(results / "mde.csv", mde_rows(diffs, load_config(REPO / "pruefstand.yaml").gate,
                                           SPLIT))  # fmt: skip
    size = write_paired_diffs(parquet, diffs)
    print(f"{len(found)} pairs, {diffs.height} diffs, paired_diffs.parquet {size} bytes")
    issues = temp03_problems(load) if {"churn-temp03-1", "churn-temp03-2"} <= dirs.keys() else []
    if "ref" not in dirs:
        print("ref missing: no churn, repeat or cause-switch pair can be checked")
    for name in SCENARIOS:
        if "ref" in dirs and f"switch-{name}" in dirs:
            found_here = switch_problems(name, load("ref"), load(f"switch-{name}"))
            issues += [f"{name}: {p}" for p in found_here]
    for issue in issues:
        print(f"problem: {issue}", file=sys.stderr)
    return 1 if issues else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Collect the cut; 2 on unreadable input."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--cut", type=Path, default=CUT)
    parser.add_argument("--noop", nargs=3, action="append", default=[],
                        metavar=("KIND", "BASE_RUN", "CANDIDATE_RUN"))  # fmt: skip
    args = parser.parse_args(argv)
    noop = [(kind, Path(base), Path(cand)) for kind, base, cand in args.noop]
    try:
        return collect(args.cut, noop)
    except (OSError, ValueError, PruefstandError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
