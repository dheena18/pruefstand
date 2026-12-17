"""RQ1 analysis input (T7.3 S3/S4): the grid's run directories as one long frame.

Every cell of ``<out>/grid.json`` (``run_grid.py``) contributes its newest complete run
(``grid_state``: ``complete`` and no ``infra_error``; a cell without one is reported, never
scored). One row per case x metric: the run's own metric values plus ``evidence_recall``
(``rq1.evidence_recall``, X3.2), computed here from the chunks the target retrieved for the case
(the ``retrieve`` record if there is one, else the ``answer`` record). A case without a recorded
response or chunk list gets ``evidence_recall`` status ``error``.

Columns: ``config, case_id, base_id, cluster_id, perturbation, metric, value, status, tags``
(the input of ``analyze.paired_diffs``); ``config`` is the cell name of ``grid.json``.
"""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import polars as pl
from rq1.evidence_recall import METRIC, evidence_recall
from rq1.grid_state import is_complete, load_cells

from pruefstand.core.models.run import RunResults
from pruefstand.core.models.target import CaseRecord, RetrievedChunk
from pruefstand.store.artifacts import ArtifactStore

_TEXT = ("config", "case_id", "base_id", "cluster_id", "perturbation", "metric")
SCHEMA = pl.Schema([
    *((name, pl.String()) for name in _TEXT),
    ("value", pl.Float64()), ("status", pl.String()), ("tags", pl.List(pl.String())),
])  # fmt: skip


def _chunks(records: Sequence[CaseRecord]) -> dict[str, tuple[RetrievedChunk, ...]]:
    """Case id -> retrieved chunks; a ``retrieve`` record wins over an ``answer`` record."""
    out: dict[str, tuple[RetrievedChunk, ...]] = {}
    for record in sorted(records, key=lambda r: r.mode == "retrieve"):
        if record.response is not None and record.response.chunks is not None:
            out[record.case_id] = record.response.chunks
    return out


def run_rows(run: RunResults, config: str) -> list[dict[str, Any]]:
    """The rows of one run: every stored metric value plus ``evidence_recall`` per case."""
    chunks = _chunks(run.records)
    rows: list[dict[str, Any]] = []
    for scored in run.values:
        case = scored.case
        key = {
            "config": config, "case_id": case.id, "base_id": case.base_id,
            "cluster_id": case.cluster_id, "perturbation": case.perturbation,
            "tags": list(case.tags),
        }  # fmt: skip
        for v in scored.values:
            if v.metric != METRIC:
                rows.append({**key, "metric": v.metric, "value": v.value, "status": v.status.value})
        if case.id in chunks:
            ev = evidence_recall(case, chunks[case.id])
            rows.append({**key, "metric": METRIC, "value": ev.value, "status": ev.status.value})
        else:
            rows.append({**key, "metric": METRIC, "value": None, "status": "error"})
    return rows


def newest_complete(cell: Path) -> RunResults | None:
    """The newest complete run of a cell (by ``created_at``), or None when it has none.

    Only run directories whose ``run.json`` passes ``grid_state``'s completeness check are read,
    so a half-written or corrupt older run never reaches ``read_run``.
    """
    store = ArtifactStore(cell)
    done = [p.parent for p in sorted(cell.glob("*/run.json")) if is_complete(p)]
    runs = [store.read_run(path).results for path in done]
    if not runs:  # no run, or only aborted / infra-error ones
        return None
    return max(runs, key=lambda r: r.manifest.created_at)


def cell_names(out: Path) -> dict[str, str]:
    """Rag config hash -> cell name, from ``<out>/grid.json``."""
    rows = json.loads((out / "grid.json").read_text(encoding="utf-8"))["cells"]
    return {str(row["rag_config_hash"]): str(row["name"]) for row in rows}


def collect(out: Path) -> tuple[pl.DataFrame, list[str]]:
    """All scored rows of the grid under ``out`` and the cells without a complete run.

    Raises:
        ConfigError: no ``grid.json`` or a bad cell hash (``grid_state.load_cells``).
    """
    names = cell_names(out)
    rows: list[dict[str, Any]] = []
    missing: list[str] = []
    for rag_hash in load_cells(out):
        run = newest_complete(out / rag_hash)
        if run is None:
            missing.append(names[rag_hash])
            continue
        rows += run_rows(run, names[rag_hash])
    frame = pl.DataFrame(rows, schema=SCHEMA, orient="row") if rows else pl.DataFrame(schema=SCHEMA)
    return frame.sort(["config", "metric", "case_id"]), missing
