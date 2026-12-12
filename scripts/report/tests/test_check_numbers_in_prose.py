"""check_numbers_in_prose (T9.3 S5; D1405): hand-typed numbers in the report prose are flagged."""

from pathlib import Path

import pytest
from report.check_numbers_in_prose import findings_in, main


def _numbers(text: str) -> list[str]:
    return [number for _, number, _ in findings_in(text)]


def test_detects_18_of_19_outside_a_macro_is_flagged() -> None:
    assert _numbers("Prüfstand detects 18 of 19 seeded regressions.") == ["18", "19"]


@pytest.mark.parametrize(
    "text",
    [
        "As shown in Section 3, the gate is pure.",
        "Table~2 and Figure 4 summarise RQ1.",
        "The data were collected in 2026.",
        "Since 2024, judges have been compared (Zheng et al., 2023).",
        "Released in October 2025 under the EU AI Act.",
        "Prüfstand detects \\rqThreeDetectionStatistical{} of the statistical mutations.",
        "Mutations M1--M19 and judges gemma3 on two A40 GPUs (RQ2).",
        "See \\cite{ragas2024} and \\ref{fig:arch1} and \\label{sec:2}.",
        "\\includegraphics[width=0.9\\linewidth]{figures/heatmap_v2.png}",
        "\\begin{table}[t] \\end{table}",
        "Under § 622 BGB and Art. 6 DSGVO the period differs.",
        "% a comment with 42 numbers is not prose",
        "\\url{https://doi.org/10.1145/3626772}",
    ],
)
def test_allowed_numbers(text: str) -> None:
    assert _numbers(text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("We wrote 1984 questions by hand.", ["1984"]),
        ("The corpus has 2048 chunks.", ["2048"]),
        ("Agreement rose to .62 on the subset.", [".62"]),
        ("See \\href{https://example.org/r1}{the 42 cases} online.", ["42"]),
    ],
)
def test_review_gaps_are_flagged(text: str, expected: list[str]) -> None:
    """Opus review of #293: a year-shaped count, a leading-dot decimal, digits in link text."""
    assert _numbers(text) == expected


def test_version_parts_and_href_targets_stay_allowed() -> None:
    text = "Built with v1.20 and \\href{https://doi.org/10.1145/3626772}{the paper}."
    assert _numbers(text) == []


def test_decimals_and_percent_are_flagged() -> None:
    assert _numbers("The judge reached κ = 0.82 and 95% coverage.") == ["0.82", "95"]


def test_cli_reports_file_and_line_and_skips_numbers_tex(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "numbers.tex").write_text("\\newcommand{\\x}{0.62}\n", encoding="utf-8")
    section = tmp_path / "sections" / "results.tex"
    section.parent.mkdir()
    section.write_text("Intro.\nIt blocks 3 regressions.\n", encoding="utf-8")
    assert main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert f'{section}:2: "3"' in out
    assert str(tmp_path / "numbers.tex") not in out
    section.write_text("It blocks \\rqThreeDetection{} regressions.\n", encoding="utf-8")
    assert main([str(tmp_path)]) == 0
    assert main([str(tmp_path / "nope")]) == 2
