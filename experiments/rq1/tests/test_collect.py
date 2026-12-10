"""T7.3 S3/S4: grid run directories -> analysis frame (with evidence_recall) -> RQ1 outputs."""

import json
from datetime import UTC, datetime
from pathlib import Path

import polars as pl
from rq1.analyze_cli import main
from rq1.collect import collect, run_rows
from testsupport.builders import make_case, make_run

from pruefstand.core.models.run import RunArtifacts, RunResults
from pruefstand.core.models.target import (
    CaseRecord,
    RetrievedChunk,
    TargetRequest,
    TargetResponse,
)
from pruefstand.core.models.testcase import TestCase
from pruefstand.store.artifacts import ArtifactStore

SPAN = "Die Kündigungsfrist beträgt vier Wochen."
HIT = "(1) Die Kündi-\ngungsfrist beträgt vier Wochen. Sie endet zum Monatsende."
MISS = "(2) Die Probezeit beträgt höchstens sechs Monate."
HASHES = ("0123456789abcdef", "fedcba9876543210")


def record(case: TestCase, text: str | None, mode: str = "retrieve") -> CaseRecord:
    chunks = (
        None
        if text is None
        else (
            RetrievedChunk.model_validate(
                {"chunk_id": "d#0", "doc_id": "d", "text": text, "score": 0.9, "rank": 1}
            ),
        )
    )
    return CaseRecord(
        case_id=case.id,
        request=TargetRequest(tenant_id=case.tenant, question=case.question, request_id=case.id),
        response=TargetResponse(answer="", chunks=chunks), error=None, latency_ms=1.0,
        cached=False, attempt=1, mode=mode,  # type: ignore[arg-type]  # Literal from a test parameter
    )  # fmt: skip


def grid_run(run_id: str, *, typo_hits: bool, clusters: int = 40) -> RunResults:
    """Per cluster a base case (span retrieved) and a ``typos`` variant (retrieved iff hits)."""
    cases: list[TestCase] = []
    records: list[CaseRecord] = []
    for k in range(clusters):
        base = make_case(2 * k, cluster=k).model_copy(update={"evidence_span": SPAN})
        variant = make_case(2 * k + 1, cluster=k, perturbation="typos", base=2 * k).model_copy(
            update={"evidence_span": SPAN}
        )
        cases += [base, variant]
        records += [record(base, HIT), record(variant, HIT if typo_hits else MISS)]
    values: dict[str, list[float | None]] = {"context_recall": [0.8, 0.6] * clusters}
    return make_run(run_id, cases, values, records=records)


def write_cell(out: Path, rag_hash: str, run: RunResults) -> None:
    cell = out / rag_hash
    cell.mkdir(parents=True, exist_ok=True)
    ArtifactStore(cell).write_run(RunArtifacts(results=run, root=cell / run.manifest.run_id))


def grid(out: Path, *names: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    cells = [{"rag_config_hash": h, "name": n} for h, n in zip(HASHES, names, strict=False)]
    (out / "grid.json").write_text(json.dumps({"cells": cells}), encoding="utf-8")


def test_evidence_recall_is_computed_from_the_retrieved_chunks() -> None:
    run = grid_run("r", typo_hits=False, clusters=1)
    rows = {(r["case_id"], r["metric"]): r for r in run_rows(run, "dense")}
    assert rows[("c0000", "evidence_recall")]["value"] == 1.0
    assert rows[("c0001", "evidence_recall")]["value"] == 0.0
    assert rows[("c0001", "context_recall")]["value"] == 0.6
    assert {r["config"] for r in rows.values()} == {"dense"}


def test_the_retrieve_record_wins_and_a_case_without_chunks_is_an_error() -> None:
    a, b = make_case(0, cluster=0), make_case(1, cluster=1)
    a, b = (c.model_copy(update={"evidence_span": SPAN}) for c in (a, b))
    records = [record(a, HIT, "retrieve"), record(a, MISS, "answer"), record(b, None, "answer")]
    run = make_run("r", [a, b], {"context_recall": [0.8, 0.8]}, records=records)
    ev = {r["case_id"]: r for r in run_rows(run, "x") if r["metric"] == "evidence_recall"}
    assert (ev["c0000"]["value"], ev["c0000"]["status"]) == (1.0, "ok")
    assert (ev["c0001"]["value"], ev["c0001"]["status"]) == (None, "error")


def test_a_case_without_span_is_not_applicable() -> None:
    case = make_case(0, cluster=0)
    run = make_run("r", [case], {"context_recall": [0.8]}, records=[record(case, HIT)])
    ev = [r for r in run_rows(run, "x") if r["metric"] == "evidence_recall"]
    assert ev[0]["status"] == "not_applicable"


def test_collect_takes_complete_runs_only_and_names_the_missing_cells(tmp_path: Path) -> None:
    grid(tmp_path, "dense", "hybrid")
    write_cell(tmp_path, HASHES[0], grid_run("ok", typo_hits=True, clusters=2))
    bad = make_run("bad", [make_case(0, cluster=0)], {"context_recall": [0.8]}, complete=False)
    write_cell(tmp_path, HASHES[1], bad)
    frame, missing = collect(tmp_path)
    assert missing == ["hybrid"]
    assert set(frame["config"].to_list()) == {"dense"}
    assert set(frame["metric"].to_list()) == {"context_recall", "evidence_recall"}


def test_the_newest_complete_run_of_a_cell_is_used(tmp_path: Path) -> None:
    grid(tmp_path, "dense")
    old = grid_run("old", typo_hits=True, clusters=2)
    new = grid_run("new", typo_hits=False, clusters=2)
    later = new.manifest.model_copy(update={"created_at": datetime(2026, 12, 1, tzinfo=UTC)})
    write_cell(tmp_path, HASHES[0], old)
    write_cell(tmp_path, HASHES[0], new.model_copy(update={"manifest": later}))
    frame, _ = collect(tmp_path)
    ev = frame.filter((pl.col("metric") == "evidence_recall") & (pl.col("case_id") == "c0001"))
    assert ev["value"].to_list() == [0.0]


def test_cli_writes_every_output_byte_identically(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    grid(runs, "dense", "hybrid")
    write_cell(runs, HASHES[0], grid_run("a", typo_hits=False))
    write_cell(runs, HASHES[1], grid_run("b", typo_hits=True))
    args = ["--runs", str(runs), "--results", str(tmp_path / "res"),
            "--inputs", str(tmp_path / "in"), "--seed", "1234"]  # fmt: skip
    assert main(args) == 0
    first = (tmp_path / "res/drops.csv").read_bytes()
    assert main(args) == 0
    assert (tmp_path / "res/drops.csv").read_bytes() == first
    table = pl.read_csv(tmp_path / "res/drops.csv")
    ev = table.filter(pl.col("metric") == "evidence_recall").sort("config")
    assert ev["drop"].to_list() == [-1.0, 0.0]
    assert ev["ci_high"].to_list()[0] < 0
    for name in ("heatmap_evidence.png", "heatmap_recall.png", "fix_first.md"):
        assert (tmp_path / "res" / name).is_file()
    assert "dense | typos | evidence_recall" in (tmp_path / "res/fix_first.md").read_text(
        encoding="utf-8"
    )
    assert (tmp_path / "in/drops_input.parquet").is_file()


def test_cli_without_any_complete_run_exits_1(tmp_path: Path) -> None:
    grid(tmp_path, "dense")
    assert main(["--runs", str(tmp_path), "--results", str(tmp_path / "r"),
                 "--inputs", str(tmp_path / "i")]) == 1  # fmt: skip


def test_a_newer_complete_run_with_an_infra_error_is_skipped(tmp_path: Path) -> None:
    grid(tmp_path, "dense")
    old = grid_run("old", typo_hits=True, clusters=2)
    new = grid_run("new", typo_hits=False, clusters=2)
    later = new.manifest.model_copy(
        update={"created_at": datetime(2026, 12, 1, tzinfo=UTC), "infra_error": "tunnel_lost: x"}
    )
    write_cell(tmp_path, HASHES[0], old)
    write_cell(tmp_path, HASHES[0], new.model_copy(update={"manifest": later}))
    frame, missing = collect(tmp_path)
    assert missing == []
    ev = frame.filter((pl.col("metric") == "evidence_recall") & (pl.col("case_id") == "c0001"))
    assert ev["value"].to_list() == [1.0]


def test_a_corrupt_run_json_next_to_a_complete_run_does_not_crash(tmp_path: Path) -> None:
    grid(tmp_path, "dense")
    write_cell(tmp_path, HASHES[0], grid_run("ok", typo_hits=True, clusters=2))
    broken = tmp_path / HASHES[0] / "half"
    broken.mkdir()
    (broken / "run.json").write_text("{not json", encoding="utf-8")
    frame, missing = collect(tmp_path)
    assert missing == []
    assert frame.height > 0


def test_a_stored_evidence_recall_value_is_replaced_not_duplicated() -> None:
    case = make_case(0, cluster=0).model_copy(update={"evidence_span": SPAN})
    run = make_run("r", [case], {"evidence_recall": [0.0], "context_recall": [0.8]},
                   records=[record(case, HIT)])  # fmt: skip
    ev = [r for r in run_rows(run, "x") if r["metric"] == "evidence_recall"]
    assert len(ev) == 1
    assert ev[0]["value"] == 1.0
