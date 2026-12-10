"""RQ3 true-effect reference (T7.2 S3c, round 13 P3.3): delta_true per statistical mutation.

Pre-registered rule (``PREREGISTRATION.md`` §4): every ``statistical`` mutation is run on the
reference shape (all 3 blocks + the refusal stratum of ``full``) with **3 seeds**, each seed paired
with a **matched ``BASE`` re-run** of the same shape and seed made for that mutation (never one
shared baseline). delta_true is the mean over seeds of the paired drop on the expected metric
(``expected.metrics[0]`` of ``mutation.yaml``), with the 95 % CI of the gate's paired cluster
bootstrap (``gate.stats.paired_cluster_bootstrap``); the mutation is **should-detect** iff
delta_true >= ``max_drop`` of that metric in the shipped policy.

Pooling (D1320): only the cases scored ``ok`` in both arms of **every** seed enter, so every seed
contributes the same cases and the pooled case mean equals the mean over seeds; the copies of one
cluster from the 3 seeds are resampled together (the cluster stays the resampling unit). A drop is
positive when the mutant is worse, in the metric's own direction.
"""

import csv
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

import numpy as np
from mutations.schema import MutationSpec
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict

from pruefstand.core.errors import ConfigError
from pruefstand.core.models.metric import MetricStatus
from pruefstand.core.models.run import RunResults
from pruefstand.gate.stats import paired_cluster_bootstrap

N_SEEDS = 3  # pre-registered (P3.3)
COLUMNS = ["prereg_sha", "id", "metric", "delta_true", "ci_low", "ci_high", "should_detect",
           "n_cases", "n_clusters", "base_run_ids"]  # fmt: skip


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ReferencePair(_Frozen):
    """One seed of a mutation's reference arm: the matched ``BASE`` re-run and the mutant run."""

    mutation: str
    seed: int
    base: RunResults
    mutant: RunResults


class TrueEffect(_Frozen):
    """One row of ``results/rq3/true_effect.csv``."""

    id: str
    metric: str
    delta_true: float
    ci_low: float
    ci_high: float
    should_detect: bool
    n_cases: int
    n_clusters: int
    base_run_ids: tuple[str, ...]


def reference_metric(spec: MutationSpec) -> str:
    """The metric the true effect is measured on: the first ``expected.metrics`` entry.

    Raises:
        ConfigError: ``spec`` is not a ``statistical`` mutation or names no expected metric.
    """
    if spec.is_noop or spec.stratum != "statistical":
        msg = f"{spec.id}: only statistical mutations have a true-effect reference (P3.3)"
        raise ConfigError(msg)
    if not spec.expected.metrics:
        msg = f"{spec.id}: no expected.metrics entry to measure the true effect on"
        raise ConfigError(msg)
    return spec.expected.metrics[0]


def _ok_values(run: RunResults, metric: str) -> dict[str, tuple[str, float]]:
    """Case id -> (cluster id, value) for the cases whose ``metric`` is ``ok`` with a number."""
    out: dict[str, tuple[str, float]] = {}
    for scored in run.values:
        for v in scored.values:
            if v.metric == metric and v.status is MetricStatus.OK and v.value is not None:
                out[scored.case.id] = (scored.case.cluster_id, float(v.value))
    return out


def check_matched_bases(pairs: Iterable[ReferencePair]) -> None:
    """Refuse a ``BASE`` run used by more than one (mutation, seed), or used as a mutant run.

    Raises:
        ConfigError: a shared or reused base run id (P3.3: one matched BASE per mutation and seed).
    """
    seen: dict[str, tuple[str, int]] = {}
    mutants: set[str] = set()
    for pair in pairs:
        base_id = pair.base.manifest.run_id
        if base_id in seen:
            first = seen[base_id]
            msg = (
                f"BASE run {base_id} is shared by {first[0]}/seed {first[1]} and "
                f"{pair.mutation}/seed {pair.seed}; every reference pair needs its own matched BASE"
            )
            raise ConfigError(msg)
        seen[base_id] = (pair.mutation, pair.seed)
        mutants.add(pair.mutant.manifest.run_id)
    reused = sorted(mutants & seen.keys())
    if reused:
        msg = f"run used both as BASE and as mutant: {', '.join(reused)}"
        raise ConfigError(msg)


def _shape(run: RunResults) -> tuple[object, ...]:
    """The reference shape of a run: fingerprint, splits, stratum, block."""
    m = run.manifest
    return (m.eval_fingerprint, tuple(m.splits), m.stratum, m.block)


def check_matched_pair(pair: ReferencePair) -> None:
    """Refuse a pair whose BASE re-run is not matched to the mutant run (P3.3).

    Both runs must carry the pair's seed and the same eval fingerprint, splits, stratum and block.

    Raises:
        ConfigError: a seed or a shape field differs.
    """
    seeds = (pair.seed, pair.base.manifest.seed, pair.mutant.manifest.seed)
    if len(set(seeds)) != 1:
        msg = (
            f"{pair.mutation}: seed {pair.seed} but BASE run seed {seeds[1]} and mutant run "
            f"seed {seeds[2]}; the BASE re-run must be matched (P3.3)"
        )
        raise ConfigError(msg)
    if _shape(pair.base) != _shape(pair.mutant):
        msg = (
            f"{pair.mutation}/seed {pair.seed}: BASE and mutant differ in eval fingerprint, "
            f"splits, stratum or block: {_shape(pair.base)} vs {_shape(pair.mutant)}"
        )
        raise ConfigError(msg)


def _check_seeds(mutation: str, pairs: Sequence[ReferencePair], n_seeds: int) -> None:
    if any(p.mutation != mutation for p in pairs):
        msg = f"{mutation}: reference pairs of another mutation mixed in"
        raise ConfigError(msg)
    seeds = [p.seed for p in pairs]
    if len(set(seeds)) != len(seeds) or len(seeds) != n_seeds:
        msg = f"{mutation}: {len(seeds)} reference seeds {sorted(seeds)}, need {n_seeds} distinct"
        raise ConfigError(msg)
    for pair in pairs:
        check_matched_pair(pair)
    shapes = {_shape(p.base)[1:] for p in pairs}
    if len(shapes) != 1:
        msg = f"{mutation}: reference pairs of different shapes (splits, stratum, block): {shapes}"
        raise ConfigError(msg)


def pooled_drops(
    pairs: Sequence[ReferencePair], metric: str, *, higher_is_better: bool
) -> tuple[NDArray[np.float64], NDArray[np.str_]]:
    """Per-case "better" differences (mutant - base, negative = worse) and cluster ids, all seeds.

    Only cases ``ok`` in both arms of every seed are kept (D1320), so each seed has the same cases.

    Raises:
        ConfigError: no pairs, no case is ``ok`` in every run, or a case changes its cluster
            across runs.
    """
    if not pairs:
        msg = "no reference pairs"
        raise ConfigError(msg)
    tables = [(_ok_values(p.base, metric), _ok_values(p.mutant, metric)) for p in pairs]
    common = set.intersection(*(set(b) & set(m) for b, m in tables))
    if not common:
        msg = f"{pairs[0].mutation}: no case has an ok {metric} value in every reference run"
        raise ConfigError(msg)
    sign = 1.0 if higher_is_better else -1.0
    diffs: list[float] = []
    clusters: list[str] = []
    for base, mutant in tables:
        for case_id in sorted(common):
            cluster = tables[0][0][case_id][0]
            if {base[case_id][0], mutant[case_id][0]} != {cluster}:
                msg = f"case {case_id}: cluster differs between reference runs"
                raise ConfigError(msg)
            diffs.append(sign * (mutant[case_id][1] - base[case_id][1]))
            clusters.append(cluster)
    return np.asarray(diffs, dtype=np.float64), np.asarray(clusters, dtype=np.str_)


def true_effect(
    pairs: Sequence[ReferencePair],
    metric: str,
    *,
    higher_is_better: bool,
    max_drop: float,
    n_resamples: int,
    rng: np.random.Generator,
    n_seeds: int = N_SEEDS,
) -> TrueEffect:
    """delta_true of one mutation with its 95 % CI and the should-detect flag.

    Args:
        pairs: the mutation's reference pairs, one per seed.
        metric: the expected metric (:func:`reference_metric`).
        higher_is_better: direction of ``metric``.
        max_drop: delta of ``metric`` in the shipped policy.
        n_resamples: bootstrap replicates.
        rng: the generator of the bootstrap.
        n_seeds: pre-registered number of seeds.

    Returns:
        The ``TrueEffect`` row; ``should_detect`` iff ``delta_true >= max_drop``.

    Raises:
        ConfigError: wrong seed count, mixed mutations, a BASE run that is shared or not matched
            (seed, eval fingerprint, splits, stratum, block), mixed shapes, or no common ok case.

    Examples:
        40 clusters x 2 cases, 3 seeds; the mutant loses 0.08 everywhere (delta 0.05):

        >>> from testsupport.builders import make_case, make_run
        >>> cases = [make_case(i, cluster=i // 2) for i in range(80)]
        >>> def run(run_id, seed, value):
        ...     r = make_run(run_id, cases, {"context_recall": [value] * 80})
        ...     manifest = r.manifest.model_copy(update={"seed": seed})
        ...     return r.model_copy(update={"manifest": manifest})
        >>> pairs = [ReferencePair(mutation="M01", seed=s, base=run(f"base-{s}", s, 0.8),
        ...                        mutant=run(f"mut-{s}", s, 0.72)) for s in (1, 2, 3)]
        >>> r = true_effect(pairs, "context_recall", higher_is_better=True, max_drop=0.05,
        ...                 n_resamples=999, rng=np.random.default_rng(1234))
        >>> round(r.delta_true, 4), round(r.ci_low, 4), r.should_detect, r.n_cases, r.n_clusters
        (0.08, 0.08, True, 240, 40)
    """
    mutation = pairs[0].mutation if pairs else "?"
    check_matched_bases(pairs)
    _check_seeds(mutation, pairs, n_seeds)
    diffs, clusters = pooled_drops(pairs, metric, higher_is_better=higher_is_better)
    result = paired_cluster_bootstrap(
        diffs, clusters, n_resamples=n_resamples, confidence=0.95, rng=rng
    )
    delta = -result.mean_diff
    return TrueEffect(
        id=mutation,
        metric=metric,
        delta_true=delta,
        ci_low=-result.ci_high,
        ci_high=-result.ci_low,
        should_detect=delta >= max_drop,
        n_cases=result.n_cases,
        n_clusters=result.n_clusters,
        base_run_ids=tuple(p.base.manifest.run_id for p in pairs),
    )


def write_true_effect(path: Path, sha: str, rows: Sequence[TrueEffect]) -> None:
    """Write ``rows`` (sorted by id) to ``path``, with the pre-registration SHA in every row."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        for r in sorted(rows, key=lambda r: r.id):
            writer.writerow([sha, r.id, r.metric, repr(r.delta_true), repr(r.ci_low),
                             repr(r.ci_high), str(r.should_detect).lower(), r.n_cases,
                             r.n_clusters, ";".join(r.base_run_ids)])  # fmt: skip


def read_should_detect(path: Path, *, prereg: str | None = None) -> Mapping[str, bool]:
    """``true_effect.csv`` -> statistical mutation id -> should-detect (input of ``score``).

    Args:
        path: the CSV written by :func:`write_true_effect`.
        prereg: when given, every row must carry this pre-registration SHA.

    Raises:
        ConfigError: a missing column, a duplicate id, a bad flag, more than one SHA, or a SHA
            other than ``prereg``.
    """
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows or any(c not in rows[0] for c in COLUMNS):
        msg = f"{path}: not a true_effect.csv (columns {', '.join(COLUMNS)})"
        raise ConfigError(msg)
    shas = {row["prereg_sha"] for row in rows}
    if len(shas) != 1:
        msg = f"{path}: rows of more than one pre-registration: {sorted(shas)}"
        raise ConfigError(msg)
    out: dict[str, bool] = {}
    for row in rows:
        if prereg is not None and row["prereg_sha"] != prereg:
            msg = f"{path}: {row['id']} follows pre-registration {row['prereg_sha']}, not {prereg}"
            raise ConfigError(msg)
        if row["id"] in out or row["should_detect"] not in {"true", "false"}:
            msg = f"{path}: duplicate id or bad should_detect in row {row['id']}"
            raise ConfigError(msg)
        out[row["id"]] = row["should_detect"] == "true"
    return out
