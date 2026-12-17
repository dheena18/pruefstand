"""RQ3 outputs (T7.2 S4/S6): ``decisions.csv``, ``summary.csv``, ``table.md`` and their check.

Every file carries the commit SHA of ``PREREGISTRATION.md`` in every row (``table.md`` in its
header). ``table.md`` is rendered from ``summary.csv`` only, so ``check_table`` re-renders it and
compares byte for byte; the first table is the pre-registered headline: detection on the
should-detect ``statistical`` mutations of the **PR tier**, per variant.
"""

import csv
from collections import defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path

from rq3.decide import DecisionRow, Rerun
from rq3.score import Rate, SummaryRow, Variant, rate

from pruefstand.core.errors import ConfigError

DECISION_COLUMNS = ["prereg_sha", "entry", "rep", "variant", "tier", "status", "expected_status",
                    "matches_expected", "likely_cause_expected", "likely_cause_got",
                    "likely_cause_ok", "minutes", "usd", "gpu_seconds", "base_run_id",
                    "run_id"]  # fmt: skip
SUMMARY_COLUMNS = ["prereg_sha", "variant", "tier", "outcome", "k", "n", "rate", "ci_low",
                   "ci_high", "reruns"]  # fmt: skip
VARIANTS: tuple[Variant, ...] = ("pruefstand", "naive", "no_slices")
HEADLINE = "detection_statistical"


def _flag(value: object) -> str:
    return "" if value is None else str(value).lower()


def write_decisions(path: Path, sha: str, rows: Iterable[DecisionRow]) -> None:
    """Write one CSV row per scored decision, sorted by entry, repeat and variant."""
    ordered = sorted(rows, key=lambda r: (r.decision.entry, r.decision.rep,
                                          VARIANTS.index(r.decision.variant)))  # fmt: skip
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(DECISION_COLUMNS)
        for r in ordered:
            d = r.decision
            writer.writerow([sha, d.entry, d.rep, d.variant, d.tier, d.status.value,
                             r.expected_status, _flag(r.matches_expected),
                             r.likely_cause_expected or "", r.likely_cause_got or "",
                             _flag(r.likely_cause_ok), f"{r.minutes:.2f}", f"{r.usd:.4f}",
                             f"{r.gpu_seconds:.1f}", r.base_run_id, r.run_id])  # fmt: skip


def _cell(value: float | None) -> str:
    return "" if value is None else f"{value:.4f}"


def write_summary(
    path: Path, sha: str, summary: Sequence[SummaryRow], reruns: Sequence[Rerun]
) -> None:
    """Write ``summary.csv``; ``reruns`` (the count of re-run, never scored runs) in every row."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(SUMMARY_COLUMNS)
        for s in summary:
            r = s.rate
            writer.writerow([sha, s.variant, s.tier, s.outcome, r.k, r.n, _cell(r.rate),
                             _cell(r.ci_low), _cell(r.ci_high), len(reruns)])  # fmt: skip


def read_summary(path: Path) -> list[dict[str, str]]:
    """Rows of ``summary.csv`` as written by :func:`write_summary`.

    Raises:
        ConfigError: a missing column or more than one pre-registration SHA.
    """
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows or any(c not in rows[0] for c in SUMMARY_COLUMNS):
        msg = f"{path}: not a summary.csv (columns {', '.join(SUMMARY_COLUMNS)})"
        raise ConfigError(msg)
    if len({r["prereg_sha"] for r in rows}) != 1:
        msg = f"{path}: rows of more than one pre-registration"
        raise ConfigError(msg)
    return rows


def cause_accuracy(rows: Iterable[DecisionRow]) -> dict[Variant, Rate]:
    """likely_cause hits per variant over the decisions with an expected cause (naive: none).

    Examples:
        >>> cause_accuracy([])
        {}
    """
    tally: dict[Variant, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        if r.likely_cause_ok is None:
            continue
        cell = tally[r.decision.variant]
        cell[0] += r.likely_cause_ok
        cell[1] += 1
    return {v: rate(k, n) for v, (k, n) in sorted(tally.items())}


def _line(row: dict[str, str]) -> str:
    share = "–" if row["rate"] == "" else f"{float(row['rate']):.3f}"
    ci = f"[{float(row['ci_low']):.3f}, {float(row['ci_high']):.3f}]"
    return f"| {row['variant']} | {row['outcome']} | {row['k']}/{row['n']} | {share} | {ci} |"


def render_table(rows: Sequence[dict[str, str]]) -> str:
    """``table.md`` from the ``summary.csv`` rows: headline first, then one table per tier.

    Raises:
        ConfigError: the rows hold no PR-tier ``detection_statistical`` row (no headline).
    """
    head = [r for r in rows if r["tier"] == "pr" and r["outcome"] == HEADLINE]
    if not head:
        msg = "summary has no PR-tier detection_statistical row: no headline (PREREGISTRATION §5)"
        raise ConfigError(msg)
    header = "| variant | outcome | k/n | rate | Wilson 95 % CI |\n| --- | --- | --- | --- | --- |"
    order: dict[str, int] = {v: i for i, v in enumerate(VARIANTS)}
    parts = [
        "# RQ3 results",
        "",
        f"Pre-registration: `{rows[0]['prereg_sha']}`. Re-run, never scored: {rows[0]['reruns']}.",
        "",
        "## Headline: detection on the should-detect statistical mutations, PR tier",
        "",
        header,
        *(_line(r) for r in sorted(head, key=lambda r: order[r["variant"]])),
    ]
    for tier in ("pr", "nightly"):
        rest = [r for r in rows if r["tier"] == tier]
        if rest:
            rest.sort(key=lambda r: (r["outcome"], order[r["variant"]]))
            parts += ["", f"## All outcomes, {tier} tier", "", header, *(_line(r) for r in rest)]
    return "\n".join(parts) + "\n"


def check_table(table: Path, summary: Path) -> list[str]:
    """Problems of ``table.md`` against ``summary.csv`` (empty list: they match)."""
    try:
        expected = render_table(read_summary(summary))
    except ConfigError as exc:
        return [str(exc)]
    if not table.exists():
        return [f"{table}: missing"]
    if table.read_text(encoding="utf-8") != expected:
        return [f"{table}: differs from the rendering of {summary}"]
    return []
