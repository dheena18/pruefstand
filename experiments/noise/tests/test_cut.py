"""T6.3 block-3 cut (D1524): the approved runs, what is dropped or blocked, and the run pairs."""

from pathlib import Path

from noise.cut import DROPPED, SCENARIOS, CutRun, build_cut, pairs
from noise.noop import REPO, load_base


def by_label(runs: list[CutRun]) -> dict[str, CutRun]:
    return {run.label: run for run in runs}


def test_the_cut_is_the_approved_list_in_order() -> None:
    labels = [run.label for run in build_cut()]
    assert labels == [
        "ref",
        "churn-temp03-1",
        "churn-temp03-2",
        "churn-quant_swap-1",
        "repeat-production-1",
        "switch-citation_format",
        "switch-language",
        "switch-errors",
    ]


def test_ref_is_the_unchanged_config_on_a_fresh_cache() -> None:
    ref = by_label(build_cut())["ref"]
    assert ref.rag == load_base()
    assert ref.cache == "fresh"
    assert ref.env == {}
    assert ref.gate_config == "pruefstand.yaml"


def test_temp03_runs_get_distinct_seeds_and_temperature() -> None:
    runs = by_label(build_cut(seed=1234))
    seeds = []
    for label in ("churn-temp03-1", "churn-temp03-2"):
        rag = runs[label].rag
        assert rag is not None
        generation = rag["generation"]
        assert isinstance(generation, dict)
        assert generation["temperature"] == 0.3
        seeds.append(generation["seed"])
    assert seeds == [1235, 1236]


def test_quant_swap_is_blocked_while_n09_is_pending_never_dropped() -> None:
    quant = by_label(build_cut())["churn-quant_swap-1"]
    assert quant.blocked is not None
    assert "N09" in quant.blocked
    assert quant.rag is None


def test_the_cache_hit_repeat_shares_refs_cache() -> None:
    repeat = by_label(build_cut())["repeat-production-1"]
    assert repeat.cache == "ref"
    assert repeat.rag == load_base()


def test_switches_skip_the_judge_and_serve_committed_cause_configs() -> None:
    runs = by_label(build_cut())
    for name in SCENARIOS:
        run = runs[f"switch-{name}"]
        assert run.env == {"PRUEFSTAND_JUDGE_MODE": "skipped"}
        assert run.rag_file is not None
        assert (REPO / run.rag_file).is_file()
        assert (REPO / run.gate_config).is_file()
    assert set(SCENARIOS).isdisjoint(DROPPED)
    assert {"retrieval", "refusal_policy", "prompt_synonym"} == set(DROPPED)


def test_pairs_put_churn_and_repeat_on_ref_and_skip_blocked_runs(tmp_path: Path) -> None:
    j4, ref = tmp_path / "j4", tmp_path / "ref"
    found = pairs(build_cut(), [("reindex", j4, ref)])
    assert [(p.arm, p.kind, p.name, p.base, p.candidate) for p in found] == [
        ("noop", "reindex", "noop-reindex-1", str(j4), str(ref)),
        ("churn", "temp03", "churn-temp03-1", "ref", "churn-temp03-1"),
        ("churn", "temp03", "churn-temp03-2", "ref", "churn-temp03-2"),
        ("repeat", "production", "repeat-production-1", "ref", "repeat-production-1"),
    ]
