"""The block-3 runner starts only while the GPU instance is READY or RUNNING (D1524, D1521 rule).

The controller probes ``gpu.lock`` before it creates the instance, so a locked command that waits
for the GPU would block its own instance: ``execute.py`` refuses at start instead.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from noise.execute import main
from noise.gpu_ready import gpu_ready, state_file

NOW = datetime(2026, 12, 10, 18, 0, tzinfo=UTC)


def write(path: Path, state: str, at: datetime | str = NOW) -> Path:
    stamp = at if isinstance(at, str) else at.isoformat()
    path.write_text(json.dumps({"state": state, "updated_at": stamp}), encoding="utf-8")
    return path


@pytest.mark.parametrize("state", ["READY", "RUNNING"])
def test_ready_and_running_are_usable(tmp_path: Path, state: str) -> None:
    assert gpu_ready(write(tmp_path / "c.json", state), NOW) is None


@pytest.mark.parametrize(
    ("state", "at", "reason"),
    [
        ("IDLE", NOW, "controller IDLE"),
        ("CREATING", NOW, "controller CREATING"),
        ("PULLING", NOW, "controller PULLING"),
        ("READY", NOW - timedelta(minutes=11), "11 min old"),
        ("READY", "2026-12-10T18:00:00", "unreadable"),  # naive time
        ("READY", NOW + timedelta(minutes=5), "unreadable"),  # from the future
        ("ready; rm -rf", NOW, "controller state unknown"),
    ],
)
def test_any_other_state_is_refused(
    tmp_path: Path, state: str, at: datetime | str, reason: str
) -> None:
    refusal = gpu_ready(write(tmp_path / "c.json", state, at), NOW)
    assert refusal is not None
    assert reason in refusal


def test_a_missing_or_broken_file_is_refused(tmp_path: Path) -> None:
    assert "no controller state" in str(gpu_ready(tmp_path / "missing.json", NOW))
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert "unreadable" in str(gpu_ready(tmp_path / "bad.json", NOW))


def test_the_state_file_follows_the_executor_default() -> None:
    assert state_file({"PRUEFSTAND_GPU_STATE": "/x/c.json"}) == Path("/x/c.json")
    root = {"PRUEFSTAND_DATA_ROOT": "/data"}
    assert state_file(root) == Path("/data/gpu/controller.json")
    assert state_file({}) == Path("/mnt/pruefstand/gpu/controller.json")


def test_the_cli_refuses_under_the_lock_while_the_gpu_is_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PRUEFSTAND_LOCK_HELD", "1")
    state = write(tmp_path / "c.json", "IDLE", datetime.now(UTC))
    monkeypatch.setenv("PRUEFSTAND_GPU_STATE", str(state))
    assert main(["--collection", "c", "--out", str(tmp_path / "out")]) == 2
    err = capsys.readouterr().err
    assert "controller IDLE" in err
    assert "wait for READY" in err
    assert not (tmp_path / "out").exists()
