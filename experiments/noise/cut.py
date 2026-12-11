"""The approved block-3 cut of the noise study and its run pairs (T6.3, D1524).

The on-demand GPU budget (ADR-0022) funds one block for T6.3 instead of the ~1 050 GPU minutes of
the full study. The owner approved this cut (Vast plan, 2026-12-10):

* reference ``ref``: the unchanged ``rag.gpu.yaml`` with a fresh, empty cache (caches off). It is
  the repeat with caches off and the base of every pair below;
* churn: ``temp03`` x 2 (two seeds, needed for the >= 10 % different-answers check) and
  ``quant_swap`` x 1; ``prompt_synonym`` dropped;
* repeat with caches on x 1: ``ref``'s config again, on ``ref``'s cache (the cache-hit floor);
* cause switches ``citation_format``, ``language`` and ``errors`` against ``ref`` with the judge
  skipped; ``retrieval`` (the T6.5 reranker demo covers it) and ``refusal_policy`` dropped;
* no-op pairs from runs made anyway (J4 = the executor's ``main`` baseline run vs ``ref``,
  the Dependabot runs with a rebuilt image, the T6.5 whitespace run), given as run directories.

Every run has the shape of the ``main`` baseline run (``--tier pr --judged-subset``, D1523) so it
pairs with J4 and the gated PR runs.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from noise.cause_switches import BY_NAME, CAUSE_DIR, CONFIG_DIR
from noise.noop import REPO, build_plan, load_base
from pydantic import BaseModel, ConfigDict, JsonValue

from pruefstand.core.errors import ConfigError

Arm = Literal["reference", "churn", "repeat", "switch"]
CHURN: tuple[tuple[str, int], ...] = (("temp03", 2), ("quant_swap", 1))
SCENARIOS: tuple[str, ...] = ("citation_format", "language", "errors")
DROPPED: Mapping[str, str] = {
    "prompt_synonym": "churn kind dropped by the block-3 cut (D1524)",
    "retrieval": "cause switch dropped: the T6.5 reranker demo covers `retrieval` (D1524)",
    "refusal_policy": "cause switch dropped: refusal_policy stays untested (D1524)",
}
MAIN_CONFIG = REPO / "pruefstand.yaml"


class CutRun(BaseModel):
    """One run of the cut: the rag-demo config it serves, the gate config, cache and extra env."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str
    arm: Arm
    kind: str
    rag: dict[str, JsonValue] | None = None  # a generated config, written to rag.<label>.yaml
    rag_file: str | None = None  # a committed config (repo-relative), served as it is
    gate_config: str  # repo-relative pruefstand config; target.url is replaced by the runner
    cache: Literal["fresh", "ref"]  # an empty cache dir, or ref's (the cache-hit repeat)
    env: dict[str, str] = {}
    blocked: str | None = None  # why the run cannot happen yet (e.g. a pending mutation)


class Pair(BaseModel):
    """One paired comparison for ``analyze.py``: base and candidate run labels or directories."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    arm: Literal["noop", "churn", "repeat"]
    kind: str
    name: str
    base: str
    candidate: str


def _churn(kind: str, repeats: int, seed: int, base: Mapping[str, JsonValue]) -> list[CutRun]:
    main = str(MAIN_CONFIG.relative_to(REPO))
    try:
        planned = build_plan("churn", kind, repeats=repeats, cache_mode="production", seed=seed,
                             base=base)[1:]  # fmt: skip
    except ConfigError as err:
        return [
            CutRun(label=f"churn-{kind}-{i}", arm="churn", kind=kind, gate_config=main,
                   cache="fresh", blocked=str(err))
            for i in range(1, repeats + 1)
        ]  # fmt: skip
    return [
        CutRun(label=run.label, arm="churn", kind=kind, rag=run.config, gate_config=main,
               cache="fresh")
        for run in planned
    ]  # fmt: skip


def _switch(name: str) -> CutRun:
    scenario = BY_NAME[name]
    return CutRun(
        label=f"switch-{name}", arm="switch", kind=name,
        rag_file=f"{CAUSE_DIR}/{scenario.candidate}",
        gate_config=str(CONFIG_DIR.relative_to(REPO) / f"scenario_{name}.yaml"),
        cache="fresh", env={"PRUEFSTAND_JUDGE_MODE": "skipped"},
    )  # fmt: skip


def build_cut(seed: int = 1234, base: Mapping[str, JsonValue] | None = None) -> list[CutRun]:
    """The runs of the cut in execution order (``ref`` first; deterministic for a seed).

    A churn kind whose mutation is pending (``quant_swap`` until a second quantisation tag is in
    the catalogue, N09) is returned with ``blocked`` set, never dropped silently. Both churn kinds
    of the cut change ``rag.gpu.yaml`` only (no patch mutation, so no candidate worktree).
    """
    config = load_base() if base is None else dict(base)
    main = str(MAIN_CONFIG.relative_to(REPO))
    runs = [CutRun(label="ref", arm="reference", kind="off", rag=config, gate_config=main,
                   cache="fresh")]  # fmt: skip
    for kind, repeats in CHURN:
        runs += _churn(kind, repeats, seed, config)
    runs.append(CutRun(label="repeat-production-1", arm="repeat", kind="production", rag=config,
                       gate_config=main, cache="ref"))  # fmt: skip
    runs += [_switch(name) for name in SCENARIOS]
    return runs


def pairs(runs: Sequence[CutRun], noop: Sequence[tuple[str, Path, Path]] = ()) -> list[Pair]:
    """The pairs of the cut: churn and repeat runs against ``ref``, plus the given no-op pairs.

    Args:
        runs: the cut (blocked runs give no pair).
        noop: ``(kind, base_dir, candidate_dir)`` of runs made anyway, e.g.
            ``("reindex", <J4 run dir>, <ref run dir>)``.
    """
    found = [
        Pair(arm="noop", kind=kind, name=f"noop-{kind}-{i}", base=str(b), candidate=str(c))
        for i, (kind, b, c) in enumerate(noop, start=1)
    ]
    for run in runs:
        if run.blocked is None and run.arm in ("churn", "repeat"):
            arm: Literal["churn", "repeat"] = "churn" if run.arm == "churn" else "repeat"
            found.append(Pair(arm=arm, kind=run.kind, name=run.label, base="ref",
                              candidate=run.label))  # fmt: skip
    return found
