"""gen_macros (T9.3 S2, S5; D1405): results/ → numbers.tex; strict by default; --check."""

import shutil
from pathlib import Path

import pytest
from report.gen_macros import PENDING, collect, main, render_tex
from report.macro_rows import MacroError, calibration, camel, rq3_summary

FIXTURES = Path(__file__).parent / "fixtures" / "results"
JUDGE = "GemmaThreeOneTwoB"


@pytest.fixture
def results(tmp_path: Path) -> Path:
    target = tmp_path / "results"
    shutil.copytree(FIXTURES, target)
    return target


def test_names_are_stable_letters_only_control_words() -> None:
    assert camel("ollama/gemma3:12b", "answer_correctness", "legal_hard") == (
        "GemmaThreeOneTwoBAnswerCorrectnessLegalHard"
    )
    macros, _ = collect(FIXTURES)
    assert all(name.isalpha() for name in macros)


def test_rq2_kappa_with_ci_on_the_full_set(results: Path) -> None:
    macros, missing = collect(results)
    assert missing == []
    assert macros[f"rqTwoKappa{JUDGE}AnswerCorrectnessCorrectness"] == "0.82 [0.76, 0.87]"


def test_rq2_hard_negative_specificity_and_wilson_low_but_no_hard_negative_kappa(
    results: Path,
) -> None:
    macros, _ = collect(results)
    assert macros[f"rqTwoSpecificity{JUDGE}AnswerCorrectnessCorrectness"] == "0.97"
    assert macros[f"rqTwoSpecificityLow{JUDGE}AnswerCorrectnessCorrectness"] == "0.93"
    assert macros[f"rqTwoSpecificity{JUDGE}FaithfulnessMemeragMemeragNotSupported"] == "0.23"
    assert not [m for m in macros if "Kappa" in m and "HardNegative" in m]
    kappas = [m for m in macros if m.startswith("rqTwoKappa")]
    assert len(kappas) == 3  # one per (judge, metric, label set) on stratum all


def test_legal_hard_rows_exist_and_say_n_a_until_evaluated(results: Path) -> None:
    macros, _ = collect(results)
    assert macros[f"rqTwoKappa{JUDGE}FaithfulnessLegalHard"] == "n/a"
    assert macros[f"rqTwoSpecificity{JUDGE}FaithfulnessLegalHard"] == "n/a"
    assert macros[f"rqTwoSpecificityLow{JUDGE}FaithfulnessLegalHard"] == "n/a"


def test_calibration_status_not_passed_gives_no(results: Path) -> None:
    assert collect(results)[0]["rqTwoJudgePassed"] == "no"
    (results / "rq2" / "calibration_status.yaml").write_text("passed: true\n", encoding="utf-8")
    assert collect(results)[0]["rqTwoJudgePassed"] == "yes"


def test_rq3_per_stratum_per_tier_and_both_replay_arms(results: Path) -> None:
    macros, _ = collect(results)
    assert macros["rqThreeDetectionStatistical"] == "0.91 [0.62, 0.98]"
    assert macros["rqThreeDetectionPrStatistical"] == macros["rqThreeDetectionStatistical"]
    assert macros["rqThreeDetectionDeterministic"] == "1.00 [0.57, 1.00]"
    assert macros["rqThreeNightlyDetectionStatistical"] == "0.92 [0.65, 0.99]"
    assert macros["rqThreeDetection"] == "0.95 [0.75, 0.99]"  # pooled PR tier
    assert macros["rqThreeDetectionNaiveStatistical"] == "0.55 [0.28, 0.79]"
    assert macros["rqThreeFalseBlockReplayNoop"] == "0.03 [0.01, 0.17]"
    assert macros["rqThreeFalseBlockReplayChurn"] == "0.00 [0.00, 0.11]"
    assert macros["rqThreeFalseWarnReal"] == "0.07 [0.02, 0.21]"
    assert not [m for m in macros if "Detection" in m and "Replay" in m]


def test_missing_csv_is_an_error_naming_the_file(
    results: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (results / "rq3" / "summary.csv").unlink()
    assert main(["--results", str(results), "--out", str(results / "n.tex")]) == 1
    assert "rq3/summary.csv" in capsys.readouterr().err


def test_placeholders_define_the_headline_macros_as_pending(results: Path) -> None:
    (results / "rq3" / "summary.csv").unlink()
    macros, missing = collect(results, placeholders=True)
    assert missing == ["rq3/summary.csv"]
    assert macros["rqThreeDetectionStatistical"] == PENDING
    assert "% pending input: results/rq3/summary.csv" in render_tex(macros, missing)


def test_check_mode_sees_a_changed_csv_value(results: Path, tmp_path: Path) -> None:
    out = tmp_path / "numbers.tex"
    args = ["--results", str(results), "--out", str(out)]
    assert main(args) == 0
    assert main([*args, "--check"]) == 0
    summary = results / "rq3" / "summary.csv"
    summary.write_text(summary.read_text(encoding="utf-8").replace("0.909", "0.818"), "utf-8")
    assert main([*args, "--check"]) == 1


@pytest.mark.parametrize(
    ("rows", "needle"),
    [
        ([{"table": "detection", "tier": "pr", "stratum": "statistical", "variant": "pruefstand",
           "arm": "real", "rate": "x", "ci_low": "0", "ci_high": "1"}], "not a number"),
        ([{"table": "detection", "tier": "pr", "stratum": "statistical", "variant": "pruefstand",
           "arm": "real", "rate": "0.5", "ci_low": "0"}], "missing column ci_high"),
        ([{"table": "false_block", "tier": "pr", "stratum": "noop", "variant": "pruefstand",
           "arm": "real", "rate": "0", "ci_low": "0", "ci_high": "0.1"}] * 2, "duplicate"),
    ],
)  # fmt: skip
def test_malformed_rows_fail(rows: list[dict[str, str]], needle: str) -> None:
    with pytest.raises(MacroError, match=needle):
        rq3_summary(rows)


def test_malformed_input_exits_2(results: Path) -> None:
    calib = results / "rq2" / "calibration.csv"
    calib.write_text(calib.read_text(encoding="utf-8").replace("0.817650226975", "nan"), "utf-8")
    assert main(["--results", str(results), "--out", str(results / "n.tex")]) == 2
    with pytest.raises(MacroError, match="not finite"):
        calibration([{"judge": "j", "metric": "m", "label_set": "l", "stratum": "all",
                      "kappa": "inf", "kappa_ci_low": "0", "kappa_ci_high": "1"}])  # fmt: skip


def test_the_nightly_detection_macro_is_optional(results: Path) -> None:
    """Amendment A2 (#296) cuts the nightlies: a summary without nightly rows is complete."""
    summary = results / "rq3" / "summary.csv"
    rows = summary.read_text(encoding="utf-8").splitlines()
    summary.write_text("\n".join(r for r in rows if ",nightly," not in r) + "\n", encoding="utf-8")
    macros, missing = collect(results)
    assert missing == []
    assert not [m for m in macros if "Nightly" in m]
    assert macros["rqThreeDetectionStatistical"] == "0.91 [0.62, 0.98]"
