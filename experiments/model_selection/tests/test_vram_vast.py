"""vram.snapshot on Vast: read the controller's gpu-mem.json, fail loud (D1512)."""

import json
import os
import time
from pathlib import Path

import pytest
from model_selection.vram import REHEARSAL_NO_VRAM, VramUnavailableError, snapshot

GOOD = {
    "updated_at": 0,
    "gpu0_used_mib": 20100,
    "gpu0_total_mib": 24576,
    "gpu1_used_mib": 12000,
    "gpu1_total_mib": 24576,
}


def _write(path: Path, body: object, age_s: float = 0.0) -> Path:
    path.write_text(json.dumps(body), encoding="utf-8")
    t = time.time() - age_s
    os.utime(path, (t, t))
    return path


def test_a_fresh_file_gives_the_per_gpu_figures(tmp_path: Path) -> None:
    path = _write(tmp_path / "gpu-mem.json", GOOD)
    assert snapshot(path) == {k: v for k, v in GOOD.items() if k != "updated_at"}


@pytest.mark.parametrize(
    ("body", "age_s", "why"),
    [
        (GOOD, 181.0, "stale"),
        ({"updated_at": 0}, 0.0, "no GPU"),
        ({"updated_at": 0, "gpu0_used_mib": "x"}, 0.0, "malformed"),
        ("[", 0.0, "malformed"),
    ],
)
def test_stale_empty_or_malformed_raises(
    tmp_path: Path, body: object, age_s: float, why: str
) -> None:
    path = _write(tmp_path / "gpu-mem.json", body, age_s)
    with pytest.raises(VramUnavailableError, match=why):
        snapshot(path)


def test_a_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(VramUnavailableError, match="missing"):
        snapshot(tmp_path / "nope.json")


def test_the_default_path_follows_the_data_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "gpu").mkdir()
    _write(tmp_path / "gpu" / "gpu-mem.json", GOOD)
    monkeypatch.delenv("PRUEFSTAND_GPU_MEM", raising=False)
    monkeypatch.setenv("PRUEFSTAND_DATA_ROOT", str(tmp_path))
    assert snapshot()["gpu1_used_mib"] == 12000


def test_a_rehearsal_gets_an_explicit_no_vram_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the CPU stand-in (#305) has no GPU and no controller: no raise, no invented figures
    monkeypatch.setenv("PRUEFSTAND_REHEARSAL", "1")
    assert snapshot(tmp_path / "missing.json") == {REHEARSAL_NO_VRAM: 1}


def test_only_the_exact_rehearsal_flag_skips_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PRUEFSTAND_REHEARSAL", "0")
    with pytest.raises(VramUnavailableError, match="missing"):
        snapshot(tmp_path / "missing.json")
