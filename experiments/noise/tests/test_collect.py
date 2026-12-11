"""T6.3 block-3 cut (D1524): from the cut's runs to sigma/mde/parquet and the run checks."""

import json
from pathlib import Path

import polars as pl
import pytest
from noise.collect import answer_change_rate, collect, diffs_of
from noise.cut import Pair
from testsupport.builders import fixture_f0, make_record, make_run

from pruefstand.core.models.run import RunResults


def answered(run_id: str, answers: list[str]) -> RunResults:
    cases, values = fixture_f0()
    records = []
    for case, answer in zip(cases, answers, strict=False):
        record = make_record(case)
        assert record.response is not None
        response = record.response.model_copy(update={"answer": answer})
        records.append(record.model_copy(update={"response": response}))
    return make_run(run_id, cases, values, records=records)


def test_answer_change_rate_counts_cases_answered_in_both_runs() -> None:
    a = answered("a", ["x"] * 10)
    b = answered("b", ["x"] * 9 + ["y"])
    assert answer_change_rate(a, b) == pytest.approx(0.1)
    assert answer_change_rate(a, make_run("e", *fixture_f0())) == 0.0


def test_diffs_carry_the_pair_arm_kind_and_the_pr_split() -> None:
    cases, values = fixture_f0()
    runs = {"ref": make_run("ref", cases, values), "t1": make_run("t1", cases, values)}
    found = [Pair(arm="churn", kind="temp03", name="t1", base="ref", candidate="t1")]
    diffs = diffs_of(found, runs.__getitem__)
    assert diffs.height > 0
    assert set(diffs["arm"]) == {"churn"}
    assert set(diffs["split"]) == {"pr"}
    assert diffs.filter(pl.col("slice") == "overall")["diff"].abs().max() == 0.0


def test_collect_writes_the_results_and_checks_the_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cases, values = fixture_f0()
    ref = answered("ref", ["a"] * len(cases))
    runs = {
        "ref": ref,
        "churn-temp03-1": answered("t1", ["b"] * len(cases)),
        "churn-temp03-2": answered("t2", ["c"] * len(cases)),
        "repeat-production-1": ref,
        "switch-language": make_run("sl", cases, {**values, "language_match": [0.0] * len(cases)}),
        "j4": ref,
    }
    labels = ["ref", "churn-temp03-1", "churn-temp03-2", "repeat-production-1", "switch-language"]
    rows: list[dict[str, str | None]] = [{"label": k, "run_dir": f"/runs/{k}"} for k in labels]
    rows.append({"label": "churn-quant_swap-1", "run_dir": None, "status": "blocked",
                 "detail": "mutation N09 is pending"})  # fmt: skip
    (tmp_path / "cut.json").write_text(json.dumps(rows), encoding="utf-8")

    def load(key: str) -> RunResults:
        return runs[key]

    code = collect(
        tmp_path,
        [("reindex", Path("j4"), Path("ref"))],
        load=lambda key: load(Path(key).name if key.startswith("/runs/") else key),
        results=tmp_path / "results",
        parquet=tmp_path / "paired_diffs.parquet",
    )
    out = capsys.readouterr()
    assert code == 0, out.err
    assert "4 pairs" in out.out
    assert "planned pair churn-quant_swap-1 missing: blocked: mutation N09 is pending" in out.out
    assert "planned pair switch-errors missing: not run" in out.out
    notes = (tmp_path / "results/notes.md").read_text(encoding="utf-8")
    assert "- planned pair churn-quant_swap-1 missing: blocked: mutation N09 is pending" in notes
    mde = pl.read_csv(tmp_path / "results/mde.csv")
    assert mde["sigma_d_noop"].null_count() < mde.height
    assert (tmp_path / "results/sigma.csv").is_file()
    assert (tmp_path / "paired_diffs.parquet").stat().st_size > 0


def test_collect_reports_a_sampling_override(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cases, _ = fixture_f0()
    same = answered("s", ["a"] * len(cases))
    labels = ["ref", "churn-temp03-1", "churn-temp03-2"]
    rows = [{"label": k, "run_dir": k} for k in labels]
    (tmp_path / "cut.json").write_text(json.dumps(rows), encoding="utf-8")
    code = collect(
        tmp_path, [], load=lambda _key: same, results=tmp_path / "r", parquet=tmp_path / "p.parquet"
    )
    assert code == 1
    assert "sampling is overridden" in capsys.readouterr().err


def test_collect_says_ref_is_missing_and_skips_the_switch_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cases, values = fixture_f0()
    rows = [{"label": "switch-language", "run_dir": "sl"}, {"label": "ref", "run_dir": None,
             "status": "failed", "detail": "exit 1"}]  # fmt: skip
    (tmp_path / "cut.json").write_text(json.dumps(rows), encoding="utf-8")
    code = collect(
        tmp_path,
        [("reindex", Path("a"), Path("b"))],
        load=lambda _key: make_run("r", cases, values),
        results=tmp_path / "r",
        parquet=tmp_path / "p.parquet",
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "planned pair ref missing: failed: exit 1" in out
    assert "ref missing: no churn, repeat or cause-switch pair can be checked" in out
