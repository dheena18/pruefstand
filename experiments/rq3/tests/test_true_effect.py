"""T7.2 S3c (P3.3): true effect per statistical mutation, matched BASE runs, should-detect CSV."""

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from mutations.schema import load_all
from rq3.score import Decision, summarise
from rq3.true_effect import (
    ReferencePair,
    TrueEffect,
    check_matched_bases,
    pooled_drops,
    reference_metric,
    true_effect,
)
from rq3.true_effect_csv import read_should_detect, write_true_effect
from testsupport.builders import make_case, make_run

from pruefstand.core.enums import GateStatus
from pruefstand.core.errors import ConfigError
from pruefstand.core.models.run import RunResults

SPECS = {s.id: s for s in load_all()}
CASES = [make_case(i, cluster=i // 2) for i in range(80)]  # 40 clusters x 2
METRIC = "context_recall"


def run(run_id: str, values: Sequence[float | None], seed: int = 0) -> RunResults:
    r = make_run(run_id, CASES, {METRIC: values})
    return r.model_copy(update={"manifest": r.manifest.model_copy(update={"seed": seed})})


def manifest(r: RunResults, **update: object) -> RunResults:
    return r.model_copy(update={"manifest": r.manifest.model_copy(update=update)})


def pairs(mutation: str, drop: float, *, seeds: tuple[int, ...] = (1, 2, 3)) -> list[ReferencePair]:
    return [
        ReferencePair(
            mutation=mutation,
            seed=s,
            base=run(f"{mutation}-base-{s}", [0.8] * 80, s),
            mutant=run(f"{mutation}-mut-{s}", [0.8 - drop] * 80, s),
        )
        for s in seeds
    ]


def effect(ps: list[ReferencePair], *, higher: bool = True, delta: float = 0.05) -> TrueEffect:
    return true_effect(
        ps, METRIC, higher_is_better=higher, max_drop=delta, n_resamples=999,
        rng=np.random.default_rng(1234),
    )  # fmt: skip


def test_a_drop_at_or_above_delta_is_should_detect_below_is_not() -> None:
    assert effect(pairs("M01", 0.08)).should_detect
    assert not effect(pairs("M02", 0.02)).should_detect


def test_delta_true_is_the_mean_over_seeds_with_a_bootstrap_ci() -> None:
    ps = pairs("M01", 0.0)
    drops = (0.03, 0.06, 0.09)
    ps = [
        p.model_copy(update={"mutant": run(p.mutant.manifest.run_id, [0.8 - x] * 80, p.seed)})
        for p, x in zip(ps, drops, strict=True)
    ]
    r = effect(ps)
    assert r.delta_true == pytest.approx(0.06)
    assert r.ci_low == pytest.approx(0.06)
    assert r.ci_high == pytest.approx(0.06)
    assert r.should_detect
    assert r.base_run_ids == ("M01-base-1", "M01-base-2", "M01-base-3")


def test_a_cluster_level_drop_gives_a_ci_that_spans_the_spread() -> None:
    ps = pairs("M01", 0.0)
    worse = [0.8 - (0.2 if (i // 2) % 4 == 0 else 0.0) for i in range(80)]  # 1/4 clusters lose 0.2
    ps = [p.model_copy(update={"mutant": run(p.mutant.manifest.run_id, worse, p.seed)}) for p in ps]
    r = effect(ps)
    assert r.delta_true == pytest.approx(0.05)
    assert r.ci_low < 0.05 < r.ci_high
    assert r.n_clusters == 40


def test_lower_is_better_metrics_count_a_rise_as_a_drop() -> None:
    assert effect(pairs("M01", -0.1), higher=False).delta_true == pytest.approx(0.1)


def test_each_reference_pair_needs_its_own_matched_base_run() -> None:
    ps = pairs("M01", 0.08)
    shared = [p.model_copy(update={"base": ps[0].base}) for p in ps]
    with pytest.raises(ConfigError, match="shared"):
        effect(shared)


def test_a_base_run_reused_across_mutations_is_refused() -> None:
    a, b = pairs("M01", 0.08), pairs("M02", 0.08)
    b[0] = b[0].model_copy(update={"base": a[0].base})
    with pytest.raises(ConfigError, match="shared"):
        check_matched_bases([*a, *b])


@pytest.mark.parametrize("seeds", [(1, 2), (1, 2, 3, 4), (1, 1, 2)])
def test_the_pre_registered_three_distinct_seeds_are_required(seeds: tuple[int, ...]) -> None:
    # a repeated seed also repeats the run ids, which the matched-BASE check refuses first
    with pytest.raises(ConfigError, match=r"seeds|shared"):
        effect(pairs("M01", 0.08, seeds=seeds))


def test_pairs_of_two_mutations_are_not_mixed() -> None:
    with pytest.raises(ConfigError, match="another mutation"):
        effect([*pairs("M01", 0.08)[:2], pairs("M02", 0.08)[2]])


def test_only_cases_ok_in_every_run_enter_so_seeds_weigh_equally() -> None:
    ps = pairs("M01", 0.1)
    holes: list[float | None] = [0.7] * 80
    holes[0] = None  # case 0 errors in seed 2 only
    ps[1] = ps[1].model_copy(update={"mutant": run("M01-mut-2", holes, 2)})
    diffs, clusters = pooled_drops(ps, METRIC, higher_is_better=True)
    assert diffs.size == 3 * 79
    assert clusters.size == diffs.size


def test_no_common_ok_case_is_refused() -> None:
    ps = pairs("M01", 0.1)
    ps[0] = ps[0].model_copy(update={"base": run("M01-base-1", [None] * 80, 1)})
    with pytest.raises(ConfigError, match="no case"):
        effect(ps)


def test_reference_metric_is_the_first_expected_metric_of_statistical_mutations() -> None:
    statistical = [s for s in SPECS.values() if s.stratum == "statistical" and not s.is_noop]
    assert statistical
    for spec in statistical:
        assert reference_metric(spec) == spec.expected.metrics[0]
    others = [s for s in SPECS.values() if s.stratum != "statistical" or s.is_noop]
    for spec in others:
        with pytest.raises(ConfigError, match="statistical"):
            reference_metric(spec)


def test_m14_is_the_truncation_mutation_with_a_reference_metric() -> None:
    assert "128" in SPECS["M14"].title
    assert reference_metric(SPECS["M14"])


def test_csv_round_trip_carries_the_prereg_sha_and_feeds_the_scorer(tmp_path: Path) -> None:
    rows = [effect(pairs("M01", 0.08)), effect(pairs("M02", 0.01))]
    path = tmp_path / "true_effect.csv"
    write_true_effect(path, "a" * 40, rows)
    header, *lines = path.read_text(encoding="utf-8").splitlines()
    assert header.startswith("prereg_sha,id,metric,delta_true,ci_low,ci_high,should_detect")
    assert all(line.startswith("a" * 40 + ",") for line in lines)
    should = read_should_detect(path, prereg="a" * 40)
    assert should == {"M01": True, "M02": False}
    decisions = [
        Decision(entry=m, rep=1, variant="pruefstand", tier="pr", status=GateStatus.PASS)
        for m in ("M01", "M02")
    ]
    outcomes = {r.outcome for r in summarise(decisions, SPECS, should, pending=())}
    assert {"detection_statistical", "below_delta_flagged"} <= outcomes


def test_reading_a_csv_of_another_preregistration_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "true_effect.csv"
    write_true_effect(path, "a" * 40, [effect(pairs("M01", 0.08))])
    with pytest.raises(ConfigError, match="pre-registration"):
        read_should_detect(path, prereg="b" * 40)


def test_a_file_without_the_columns_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "x.csv"
    path.write_text("id,should_detect\nM01,true\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="columns"):
        read_should_detect(path)


def test_a_base_run_with_another_seed_is_not_matched() -> None:
    ps = pairs("M01", 0.08)
    ps[1] = ps[1].model_copy(update={"base": manifest(ps[1].base, seed=7)})
    with pytest.raises(ConfigError, match="seed"):
        effect(ps)


def test_a_pair_seed_that_differs_from_both_runs_is_refused() -> None:
    ps = pairs("M01", 0.08)
    ps[2] = ps[2].model_copy(update={"seed": 9})
    with pytest.raises(ConfigError, match="matched"):
        effect(ps)


@pytest.mark.parametrize(
    "update", [{"eval_fingerprint": "ef-other"}, {"stratum": "refusal"}, {"block": 1}]
)
def test_base_and_mutant_of_a_pair_share_fingerprint_and_shape(update: dict[str, object]) -> None:
    ps = pairs("M01", 0.08)
    ps[0] = ps[0].model_copy(update={"mutant": manifest(ps[0].mutant, **update)})
    with pytest.raises(ConfigError, match="differ"):
        effect(ps)


def test_all_pairs_of_a_mutation_share_one_shape() -> None:
    ps = pairs("M01", 0.08)
    ps[2] = ps[2].model_copy(
        update={
            "base": manifest(ps[2].base, stratum="refusal"),
            "mutant": manifest(ps[2].mutant, stratum="refusal"),
        }
    )
    with pytest.raises(ConfigError, match="shapes"):
        effect(ps)


def test_a_run_used_as_base_and_as_mutant_is_refused() -> None:
    a = pairs("M01", 0.08)
    b = pairs("M02", 0.08)
    b[0] = b[0].model_copy(update={"base": run("M01-mut-1", [0.8] * 80, 1)})
    with pytest.raises(ConfigError, match="both as BASE and as mutant"):
        check_matched_bases([*a, *b])


def test_a_case_that_changes_its_cluster_between_runs_is_refused() -> None:
    ps = pairs("M01", 0.08)
    moved = [make_case(i, cluster=(i // 2 + 1) if i == 0 else i // 2) for i in range(80)]
    mutant = make_run("M01-mut-2", moved, {METRIC: [0.72] * 80})
    ps[1] = ps[1].model_copy(update={"mutant": manifest(mutant, seed=2)})
    with pytest.raises(ConfigError, match="cluster differs"):
        pooled_drops(ps, METRIC, higher_is_better=True)


def test_should_detect_includes_the_delta_boundary() -> None:
    ps = [
        ReferencePair(
            mutation="M01",
            seed=s,
            base=run(f"base-{s}", [0.75] * 80, s),
            mutant=run(f"mut-{s}", [0.5] * 80, s),
        )
        for s in (1, 2, 3)
    ]
    r = effect(ps, delta=0.25)
    assert r.delta_true == 0.25
    assert r.should_detect


def test_no_pairs_is_refused() -> None:
    with pytest.raises(ConfigError, match="no reference pairs"):
        pooled_drops([], METRIC, higher_is_better=True)


def test_a_csv_of_two_preregistrations_is_refused_without_an_expected_sha(tmp_path: Path) -> None:
    path = tmp_path / "true_effect.csv"
    write_true_effect(path, "a" * 40, [effect(pairs("M01", 0.08)), effect(pairs("M02", 0.01))])
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[-1] = lines[-1].replace("a" * 40, "b" * 40)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="more than one pre-registration"):
        read_should_detect(path)
