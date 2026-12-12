"""T7.2 S4/S6: decisions.csv, summary.csv, table.md (headline first) and the --check."""

import csv
from pathlib import Path

import pytest
from rq3.decide import DecisionRow, Rerun
from rq3.score import Decision, Outcome, SummaryRow, Tier, Variant, rate
from rq3.score_cli import main
from rq3.score_io import (
    cause_accuracy,
    check_table,
    read_summary,
    render_table,
    write_decisions,
    write_summary,
)

from pruefstand.core.enums import GateStatus
from pruefstand.core.errors import ConfigError

SHA = "a" * 40


def row(entry: str, variant: Variant, status: GateStatus, *, ok: bool | None = None) -> DecisionRow:
    return DecisionRow(
        decision=Decision(entry=entry, rep=1, variant=variant, tier="pr", status=status),
        base_run_id="base-1", run_id=f"{entry}-1", expected_status="FAIL",
        matches_expected=status is GateStatus.FAIL,
        likely_cause_expected=None if ok is None else "retrieval",
        likely_cause_got="retrieval" if ok else None, likely_cause_ok=ok,
        minutes=42.5, usd=0.0, gpu_seconds=1800.0,
    )  # fmt: skip


def summary_row(variant: Variant, tier: Tier, outcome: Outcome, k: int, n: int) -> SummaryRow:
    return SummaryRow(variant=variant, tier=tier, outcome=outcome, rate=rate(k, n))


SUMMARY = [
    summary_row("naive", "pr", "detection_statistical", 7, 11),
    summary_row("pruefstand", "pr", "detection_statistical", 10, 11),
    summary_row("no_slices", "pr", "detection_statistical", 8, 11),
    summary_row("pruefstand", "pr", "false_block", 0, 30),
    summary_row("pruefstand", "nightly", "detection_statistical", 1, 1),
]
RERUNS = [Rerun(entry="M03", rep=1, run_id="r", reason="infra_error: tunnel_lost: x")]


def written(tmp_path: Path) -> tuple[Path, Path]:
    summary = tmp_path / "summary.csv"
    write_summary(summary, SHA, SUMMARY, RERUNS)
    table = tmp_path / "table.md"
    table.write_text(render_table(read_summary(summary)), encoding="utf-8")
    return summary, table


def test_decisions_csv_has_the_sha_in_every_row_sorted_by_entry_and_variant(tmp_path: Path) -> None:
    path = tmp_path / "decisions.csv"
    write_decisions(path, SHA, [row("M02", "naive", GateStatus.PASS),
                                row("M01", "no_slices", GateStatus.FAIL, ok=False),
                                row("M01", "pruefstand", GateStatus.FAIL, ok=True)])  # fmt: skip
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert [(r["entry"], r["variant"]) for r in rows] == [
        ("M01", "pruefstand"),
        ("M01", "no_slices"),
        ("M02", "naive"),
    ]
    assert {r["prereg_sha"] for r in rows} == {SHA}
    assert rows[0]["likely_cause_ok"] == "true"
    assert rows[1]["likely_cause_ok"] == "false"
    assert rows[2]["likely_cause_ok"] == ""
    assert (rows[0]["status"], rows[0]["minutes"], rows[0]["gpu_seconds"]) == (
        "fail",
        "42.50",
        "1800.0",
    )


def test_summary_csv_round_trips_with_the_rerun_count(tmp_path: Path) -> None:
    summary, _ = written(tmp_path)
    rows = read_summary(summary)
    assert len(rows) == len(SUMMARY)
    assert {r["reruns"] for r in rows} == {"1"}
    assert {r["prereg_sha"] for r in rows} == {SHA}
    pr = next(r for r in rows if r["variant"] == "pruefstand" and r["outcome"] == "false_block")
    assert (pr["k"], pr["n"], pr["rate"], pr["ci_high"]) == ("0", "30", "0.0000", "0.1135")


def test_the_headline_is_the_pr_tier_statistical_detection_in_variant_order(tmp_path: Path) -> None:
    _, table = written(tmp_path)
    text = table.read_text(encoding="utf-8")
    headline = text.split("## Headline")[1].split("## All outcomes")[0]
    lines = [line for line in headline.splitlines() if line.startswith("| ") and "---" not in line][
        1:
    ]
    assert [line.split(" | ")[0] for line in lines] == ["| pruefstand", "| naive", "| no_slices"]
    assert "10/11" in lines[0]
    assert "false_block" not in headline
    assert "## All outcomes, nightly tier" in text
    assert SHA in text.splitlines()[2]


def test_no_headline_row_is_refused(tmp_path: Path) -> None:
    summary = tmp_path / "summary.csv"
    write_summary(summary, SHA, SUMMARY[3:], [])
    with pytest.raises(ConfigError, match="headline"):
        render_table(read_summary(summary))


def test_check_accepts_the_rendering_and_refuses_an_edit_or_a_missing_table(tmp_path: Path) -> None:
    summary, table = written(tmp_path)
    assert check_table(table, summary) == []
    table.write_text(table.read_text(encoding="utf-8").replace("10/11", "11/11"), encoding="utf-8")
    assert check_table(table, summary) != []
    table.unlink()
    assert check_table(table, summary) != []


def test_a_summary_of_two_preregistrations_is_refused(tmp_path: Path) -> None:
    summary = tmp_path / "summary.csv"
    write_summary(summary, SHA, SUMMARY, [])
    text = summary.read_text(encoding="utf-8").splitlines()
    text[-1] = text[-1].replace(SHA, "b" * 40)
    summary.write_text("\n".join(text) + "\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="pre-registration"):
        read_summary(summary)


def test_cause_accuracy_counts_only_rows_with_an_expected_cause() -> None:
    rows = [row("M01", "pruefstand", GateStatus.FAIL, ok=True),
            row("M05", "pruefstand", GateStatus.FAIL, ok=False),
            row("M01", "naive", GateStatus.FAIL)]  # fmt: skip
    acc = cause_accuracy(rows)
    assert set(acc) == {"pruefstand"}
    assert (acc["pruefstand"].k, acc["pruefstand"].n) == (1, 2)


def test_cli_renders_then_checks(tmp_path: Path) -> None:
    summary, table = written(tmp_path)
    table.unlink()
    args = ["--summary", str(summary), "--table", str(table)]
    assert main([*args, "--check"]) == 1
    assert main(args) == 0
    assert main([*args, "--check"]) == 0


def test_an_empty_cell_renders_a_dash(tmp_path: Path) -> None:
    summary = tmp_path / "summary.csv"
    write_summary(summary, SHA, [*SUMMARY, summary_row("naive", "pr", "false_warn", 0, 0)], [])
    rows = read_summary(summary)
    empty = next(r for r in rows if r["outcome"] == "false_warn")
    assert (empty["n"], empty["rate"]) == ("0", "")
    assert "| naive | false_warn | 0/0 | – |" in render_table(rows)


def test_a_summary_without_the_columns_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "summary.csv"
    path.write_text("variant,outcome,k,n\npruefstand,false_block,0,30\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="columns"):
        read_summary(path)
