"""RQ3 ``results/rq3/true_effect.csv`` (T7.2 S3c, D1320): writer and the should-detect reader.

``read_should_detect`` feeds ``score.summarise``; every row carries the pre-registration SHA.
"""

import csv
from collections.abc import Mapping, Sequence
from pathlib import Path

from rq3.true_effect import TrueEffect

from pruefstand.core.errors import ConfigError

COLUMNS = ["prereg_sha", "id", "metric", "delta_true", "ci_low", "ci_high", "should_detect",
           "n_cases", "n_clusters", "base_run_ids"]  # fmt: skip


def write_true_effect(path: Path, sha: str, rows: Sequence[TrueEffect]) -> None:
    """Write ``rows`` (sorted by id) to ``path``, with the pre-registration SHA in every row."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        for r in sorted(rows, key=lambda r: r.id):
            writer.writerow([sha, r.id, r.metric, repr(r.delta_true), repr(r.ci_low),
                             repr(r.ci_high), str(r.should_detect).lower(), r.n_cases,
                             r.n_clusters, ";".join(r.base_run_ids)])  # fmt: skip


def read_should_detect(path: Path, *, prereg: str | None = None) -> Mapping[str, bool]:
    """``true_effect.csv`` -> statistical mutation id -> should-detect (input of ``score``).

    Args:
        path: the CSV written by :func:`write_true_effect`.
        prereg: when given, every row must carry this pre-registration SHA.

    Raises:
        ConfigError: a missing column, a duplicate id, a bad flag, more than one SHA, or a SHA
            other than ``prereg``.
    """
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows or any(c not in rows[0] for c in COLUMNS):
        msg = f"{path}: not a true_effect.csv (columns {', '.join(COLUMNS)})"
        raise ConfigError(msg)
    shas = {row["prereg_sha"] for row in rows}
    if len(shas) != 1:
        msg = f"{path}: rows of more than one pre-registration: {sorted(shas)}"
        raise ConfigError(msg)
    out: dict[str, bool] = {}
    for row in rows:
        if prereg is not None and row["prereg_sha"] != prereg:
            msg = f"{path}: {row['id']} follows pre-registration {row['prereg_sha']}, not {prereg}"
            raise ConfigError(msg)
        if row["id"] in out or row["should_detect"] not in {"true", "false"}:
            msg = f"{path}: duplicate id or bad should_detect in row {row['id']}"
            raise ConfigError(msg)
        out[row["id"]] = row["should_detect"] == "true"
    return out
