"""RQ3 decisions of one entry (T7.2 S4): the three gate variants on one BASE / entry run pair.

Pre-registered rules (``PREREGISTRATION.md`` §1, §2, §5):

* every variant decides on the **same** runs: variant 1 = production ``evaluate_gate``, variant 2 =
  ``naive_gate`` (hard fails and absolute checks taken from variant 1's report), variant 3 =
  ``no_slice_gate``;
* a run with an infra error, with ``judge_fallback`` or with ``complete=False`` is **re-run, never
  scored** (:class:`Rerun`) -- except an entry whose ``expected.precondition`` is
  ``corpus_mismatch`` (M16): its aborted run with ``counts.corpus_mismatch == 1`` is a FAIL
  (detected) in every variant, without calling ``evaluate_gate``;
* ``likely_cause`` of a variant's report is compared with ``expected.likely_cause`` (codes only;
  the naive gate has no report, so no cause);
* minutes and cost come from the entry run's manifest.
"""

from collections.abc import Mapping

import numpy as np
from mutations.schema import MutationSpec
from pydantic import BaseModel, ConfigDict
from rq3.baselines import naive_gate, no_slice_gate
from rq3.score import Decision, Tier, Variant, check_tier, matches_expected

from pruefstand.core.config.gate import GatePolicy
from pruefstand.core.enums import GateStatus
from pruefstand.core.models.gate import CauseCode
from pruefstand.core.models.run import RunResults
from pruefstand.gate.policy import evaluate_gate

CORPUS_MISMATCH = "corpus_mismatch"


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DecisionRow(_Frozen):
    """One row of ``results/rq3/decisions.csv``: one variant's decision on one entry run."""

    decision: Decision
    base_run_id: str
    run_id: str
    expected_status: str
    matches_expected: bool
    likely_cause_expected: CauseCode | None
    likely_cause_got: CauseCode | None
    likely_cause_ok: bool | None
    minutes: float
    usd: float
    gpu_seconds: float


class Rerun(_Frozen):
    """A run pair that is not scored: which run must be repeated and why (``reruns`` column)."""

    entry: str
    rep: int
    run_id: str
    reason: str


class Context(_Frozen):
    """What every variant needs besides the runs: policy, metric directions, informational map."""

    policy: GatePolicy
    directions: Mapping[str, bool]
    informational: Mapping[str, str] = {}


def run_problem(run: RunResults) -> str | None:
    """Why ``run`` cannot be scored (infra error, judge fallback, incomplete), else None.

    Examples:
        >>> from testsupport.builders import fixture_f0, make_run
        >>> cases, values = fixture_f0()
        >>> run_problem(make_run("r", cases, values)) is None
        True
        >>> run_problem(make_run("r", cases, values, complete=False))
        'incomplete (stop_reason=aborted)'
    """
    m = run.manifest
    if m.infra_error is not None:
        return f"infra_error: {m.infra_error}"
    if m.judge_fallback:
        return "judge_fallback"
    if not m.complete:
        return f"incomplete (stop_reason={m.stop_reason})"
    return None


def precondition_detected(spec: MutationSpec, run: RunResults) -> bool:
    """M16: an aborted run that counted exactly one corpus mismatch is the expected detection."""
    m = run.manifest
    return (
        spec.expected.precondition == CORPUS_MISMATCH
        and not m.complete
        and m.infra_error is None
        and m.counts.get(CORPUS_MISMATCH) == 1
    )


def _variants(
    base: RunResults, cand: RunResults, ctx: Context, seed: int
) -> dict[Variant, tuple[GateStatus, CauseCode | None]]:
    """The three decisions on the same pair; each bootstrap gets its own generator from ``seed``."""
    prod = evaluate_gate(
        base, cand, ctx.policy, np.random.default_rng(seed),
        directions=ctx.directions, informational=ctx.informational,
    )  # fmt: skip
    naive = naive_gate(prod, base, cand, ctx.policy, directions=ctx.directions)
    sliced = no_slice_gate(
        base, cand, ctx.policy, np.random.default_rng(seed),
        directions=ctx.directions, informational=ctx.informational,
    )  # fmt: skip
    return {
        "pruefstand": (prod.status, prod.likely_cause),
        "naive": (naive, None),
        "no_slices": (sliced.status, sliced.likely_cause),
    }


def decide_entry(
    base: RunResults,
    cand: RunResults,
    spec: MutationSpec,
    ctx: Context,
    *,
    rep: int,
    tier: Tier,
    seed: int,
) -> list[DecisionRow] | Rerun:
    """Decide one entry run against its ``BASE`` run with all three variants.

    Args:
        base: the ``BASE`` run of the same tier, splits and judge.
        cand: the entry run (mutation or no-op).
        spec: the entry's ``mutation.yaml``.
        ctx: policy, directions and the informational map of the shipped config.
        rep: repeat number of the entry run.
        tier: the table the run is scored in (checked against ``spec``, X3.10).
        seed: seed of the bootstrap generators (one fresh generator per variant).

    Returns:
        Three rows (one per variant), or a :class:`Rerun` when either run cannot be scored.

    Raises:
        ConfigError: ``tier`` is not declared by ``spec``.
    """
    check_tier(Decision(entry=spec.id, rep=rep, variant="pruefstand", tier=tier,
                        status=GateStatus.PASS), spec)  # fmt: skip
    base_problem = run_problem(base)
    if base_problem is not None:
        return Rerun(entry="BASE", rep=rep, run_id=base.manifest.run_id, reason=base_problem)
    if precondition_detected(spec, cand):
        outcome: dict[Variant, tuple[GateStatus, CauseCode | None]] = dict.fromkeys(
            ("pruefstand", "naive", "no_slices"), (GateStatus.FAIL, None)
        )
    else:
        problem = run_problem(cand)
        if problem is not None:
            return Rerun(entry=spec.id, rep=rep, run_id=cand.manifest.run_id, reason=problem)
        outcome = _variants(base, cand, ctx, seed)
    decisions = {v: Decision(entry=spec.id, rep=rep, variant=v, tier=tier, status=s)
                 for v, (s, _) in outcome.items()}  # fmt: skip
    return [_row(decisions[v], outcome[v][1], spec, base, cand) for v in decisions]


def _row(
    decision: Decision,
    cause: CauseCode | None,
    spec: MutationSpec,
    base: RunResults,
    cand: RunResults,
) -> DecisionRow:
    expected_cause = spec.expected.likely_cause
    m = cand.manifest
    return DecisionRow(
        decision=decision,
        base_run_id=base.manifest.run_id,
        run_id=m.run_id,
        expected_status=spec.expected.status,
        matches_expected=matches_expected(decision, spec),
        likely_cause_expected=expected_cause,
        likely_cause_got=cause,
        likely_cause_ok=(
            None
            if expected_cause is None or decision.variant == "naive"
            else cause == expected_cause
        ),
        minutes=m.duration_s / 60,
        usd=m.cost.usd,
        gpu_seconds=m.cost.gpu_seconds,
    )
