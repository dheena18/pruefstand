"""T7.2 S4: the three variants on one BASE / entry pair; re-runs; M16 precondition; likely_cause."""

import pytest
from mutations.schema import load_all
from rq3.decide import Context, DecisionRow, Rerun, decide_entry, run_problem
from rq3.score import Tier
from testsupport.builders import fixture_f0, make_run
from testsupport.gate_helpers import DIRECTIONS
from testsupport.gate_helpers import POLICY as GATE_POLICY

from pruefstand.core.enums import GateStatus
from pruefstand.core.errors import ConfigError
from pruefstand.core.models.run import CostSummary, RunResults

SPECS = {s.id: s for s in load_all()}
CTX = Context(policy=GATE_POLICY.model_copy(update={"min_clusters": 10}), directions=DIRECTIONS)
F, P = GateStatus.FAIL, GateStatus.PASS


def runs(drop: float = 0.0) -> tuple[RunResults, RunResults]:
    cases, values = fixture_f0()
    cand = {m: list(v) for m, v in values.items()}
    cand["context_recall"] = [v - drop if v is not None else None for v in cand["context_recall"]]
    return make_run("base-1", cases, values), make_run("run-1", cases, cand)


def manifest(run: RunResults, **update: object) -> RunResults:
    return run.model_copy(update={"manifest": run.manifest.model_copy(update=update)})


def rows(base: RunResults, cand: RunResults, entry: str, tier: Tier = "pr") -> list[DecisionRow]:
    out = decide_entry(base, cand, SPECS[entry], CTX, rep=1, tier=tier, seed=1234)
    assert isinstance(out, list)
    return out


def test_a_no_op_on_identical_runs_passes_in_all_three_variants() -> None:
    out = rows(*runs(), "N01")
    assert [r.decision.variant for r in out] == ["pruefstand", "naive", "no_slices"]
    assert {r.decision.status for r in out} == {P}
    assert all(r.matches_expected and r.base_run_id == "base-1" for r in out)
    assert all(r.run_id == "run-1" and r.likely_cause_ok is None for r in out)


def test_a_retrieval_drop_fails_with_the_expected_cause_in_the_production_variant() -> None:
    out = {r.decision.variant: r for r in rows(*runs(0.2), "M01")}
    assert out["pruefstand"].decision.status is F
    assert out["pruefstand"].likely_cause_expected == "retrieval"
    assert out["pruefstand"].likely_cause_got == "retrieval"
    assert out["pruefstand"].likely_cause_ok is True
    assert out["naive"].decision.status is F
    assert out["naive"].likely_cause_got is None
    assert out["naive"].likely_cause_ok is None  # the naive gate has no report


def test_minutes_and_cost_come_from_the_entry_run() -> None:
    base, cand = runs()
    cost = CostSummary(
        usd=0.0, prompt_tokens=1, completion_tokens=1, gpu_seconds=900.0, llm_calls=2
    )
    out = rows(base, manifest(cand, duration_s=1800.0, cost=cost), "N01")
    assert {(r.minutes, r.usd, r.gpu_seconds) for r in out} == {(30.0, 0.0, 900.0)}


def test_the_same_seed_gives_the_same_rows() -> None:
    assert rows(*runs(0.03), "M01") == rows(*runs(0.03), "M01")


@pytest.mark.parametrize(
    ("update", "reason"),
    [
        (
            {"infra_error": "ollama_down: gone", "complete": False, "stop_reason": "aborted"},
            "infra_error",
        ),
        ({"judge_fallback": True}, "judge_fallback"),
        ({"complete": False, "stop_reason": "budget_exceeded"}, "incomplete"),
    ],
)
def test_runs_that_cannot_be_scored_are_rerun_never_scored(
    update: dict[str, object], reason: str
) -> None:
    base, cand = runs()
    out = decide_entry(base, manifest(cand, **update), SPECS["M01"], CTX, rep=2, tier="pr", seed=1)
    assert isinstance(out, Rerun)
    assert (out.entry, out.rep, out.run_id) == ("M01", 2, "run-1")
    assert out.reason.startswith(reason)


def test_a_bad_base_run_reruns_the_base() -> None:
    base, cand = runs()
    out = decide_entry(
        manifest(base, judge_fallback=True), cand, SPECS["N01"], CTX, rep=1, tier="pr", seed=1
    )
    assert isinstance(out, Rerun)
    assert (out.entry, out.run_id) == ("BASE", "base-1")


def test_m16_corpus_mismatch_abort_is_a_fail_in_every_variant() -> None:
    base, cand = runs()
    aborted = manifest(cand, complete=False, stop_reason="aborted", counts={"corpus_mismatch": 1})
    out = rows(base, aborted, "M16")
    assert {r.decision.status for r in out} == {F}
    assert all(r.matches_expected for r in out)


def test_m16_without_the_mismatch_count_is_a_rerun() -> None:
    base, cand = runs()
    aborted = manifest(cand, complete=False, stop_reason="aborted", counts={})
    out = decide_entry(base, aborted, SPECS["M16"], CTX, rep=1, tier="pr", seed=1)
    assert isinstance(out, Rerun)


def test_a_corpus_mismatch_count_does_not_excuse_other_entries() -> None:
    base, cand = runs()
    aborted = manifest(cand, complete=False, stop_reason="aborted", counts={"corpus_mismatch": 1})
    assert isinstance(
        decide_entry(base, aborted, SPECS["M01"], CTX, rep=1, tier="pr", seed=1), Rerun
    )


def test_an_entry_is_scored_only_in_its_declared_tier() -> None:
    with pytest.raises(ConfigError, match=r"X3\.10"):
        rows(*runs(), "M01", tier="nightly")


def test_run_problem_is_none_for_a_complete_run() -> None:
    assert run_problem(runs()[1]) is None


@pytest.mark.parametrize(
    "update",
    [
        {"infra_error": "tunnel_lost: x", "counts": {"corpus_mismatch": 1}},
        {"counts": {"corpus_mismatch": 2}},
        {"counts": {}},
    ],
)
def test_m16_aborts_other_than_exactly_one_mismatch_without_infra_error_are_reruns(
    update: dict[str, object],
) -> None:
    base, cand = runs()
    aborted = manifest(cand, complete=False, stop_reason="aborted", **update)
    out = decide_entry(base, aborted, SPECS["M16"], CTX, rep=1, tier="pr", seed=1)
    assert isinstance(out, Rerun)


def test_m16_complete_run_with_a_mismatch_count_is_decided_by_the_gate() -> None:
    base, cand = runs()
    out = rows(base, manifest(cand, counts={"corpus_mismatch": 1}), "M16")
    assert {r.decision.status for r in out} == {P}


def test_the_informational_map_reaches_the_production_and_no_slices_variants() -> None:
    base, cand = runs(0.2)
    ctx = CTX.model_copy(update={"informational": {"context_recall": "judge informational"}})
    out = decide_entry(base, cand, SPECS["M01"], ctx, rep=1, tier="pr", seed=1234)
    assert isinstance(out, list)
    status = {r.decision.variant: r.decision.status for r in out}
    assert status["pruefstand"] is not F
    assert status["no_slices"] is not F
    assert status["naive"] is F  # the naive mean gate has no informational metrics
