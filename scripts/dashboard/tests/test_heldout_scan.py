"""``scripts/dashboard/heldout_scan.py`` on copies of the real fixture runs (D1526).

The held-out value is a made-up canary planted into a copy; the real private registry is never read.
"""

import json
import shutil
from pathlib import Path

import polars as pl
import pytest
from dashboard.heldout_scan import UNREADABLE, leaked_files

REPO = Path(__file__).resolve().parents[3]
RAW = REPO / "apps" / "dashboard" / "fixtures" / "raw"
RUN = RAW / str(json.loads((RAW / "roles.json").read_text(encoding="utf-8"))["roles"]["F-T1"])
PLANTED = "CANARY-ZZ-9f00d1 Kündigungsfrist 61 Tage"


@pytest.fixture
def run(tmp_path: Path) -> Path:
    out = tmp_path / RUN.name
    shutil.copytree(RUN, out)
    return out


def test_a_clean_run_has_no_hit(run: Path) -> None:
    assert leaked_files(run, {PLANTED}) == []


def test_a_canary_in_a_compressed_parquet_cell_is_found_although_not_visible_as_bytes(
    run: Path,
) -> None:
    path = run / "results.parquet"
    frame = pl.read_parquet(path)
    planted = frame.with_columns(pl.lit(PLANTED).alias("tenant"))  # repeated in every row
    planted.write_parquet(path, compression="gzip", statistics=False)
    assert PLANTED.encode() not in path.read_bytes()  # the byte scan alone misses it
    assert leaked_files(run, {PLANTED}) == ["results.parquet"]


def test_a_canary_in_a_zstd_parquet_cell_is_found(run: Path) -> None:
    path = run / "results.parquet"
    frame = pl.read_parquet(path)
    planted = frame.with_columns(pl.col("case_id") + " " + PLANTED)
    planted.write_parquet(path, compression="zstd")
    assert leaked_files(run, {PLANTED}) == ["results.parquet"]


def test_a_canary_in_a_list_of_strings_cell_is_found(run: Path) -> None:
    path = run / "results.parquet"
    frame = pl.read_parquet(path)
    planted = frame.with_columns(pl.concat_list([pl.col("tags"), pl.lit(f"x {PLANTED} y")]))
    planted.write_parquet(path, compression="zstd")
    assert leaked_files(run, {PLANTED}) == ["results.parquet"]


def test_a_parquet_file_that_cannot_be_decoded_is_refused(run: Path) -> None:
    path = run / "results.parquet"
    path.write_bytes(path.read_bytes()[:200])
    assert leaked_files(run, {PLANTED}) == [f"results.parquet{UNREADABLE}"]


def test_a_json_escaped_canary_is_found(run: Path) -> None:
    line = json.dumps({"answer": PLANTED}, ensure_ascii=True)  # ü -> \\u00fc
    assert PLANTED.encode() not in line.encode()
    with (run / "responses.jsonl").open("a", encoding="utf-8") as out:
        out.write(line + "\n")
    with (run / "run.json").open("r+", encoding="utf-8") as fh:
        data = json.load(fh)
        data["notes"] = PLANTED
        fh.seek(0)
        fh.write(json.dumps(data, ensure_ascii=True))
        fh.truncate()
    assert leaked_files(run, {PLANTED}) == ["responses.jsonl", "run.json"]


def test_a_plain_text_canary_is_found_by_bytes(run: Path) -> None:
    (run / "notes.txt").write_text(f"see {PLANTED}\n", encoding="utf-8")
    assert leaked_files(run, {PLANTED}) == ["notes.txt"]


def test_an_empty_value_set_is_refused(run: Path) -> None:
    with pytest.raises(ValueError, match="empty held-out"):
        leaked_files(run, set())


def test_a_canary_inside_a_struct_cell_is_found(run: Path) -> None:
    path = run / "results.parquet"
    frame = pl.read_parquet(path)
    planted = frame.with_columns(
        pl.struct(pl.col("case_id"), pl.lit(PLANTED).alias("why")).alias("x")
    )
    planted.write_parquet(path, compression="zstd")
    assert leaked_files(run, {PLANTED}) == ["results.parquet"]
