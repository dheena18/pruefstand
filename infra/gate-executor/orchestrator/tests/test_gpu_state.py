"""GPU-offline handling of the on-demand GPUs (D1521): controller state file, nightly, dispatch."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from gate_orchestrator.gpu_state import (
    AWAITING_GPU,
    NIGHTLY_DISABLED,
    NIGHTLY_GPU_OFFLINE,
    GpuState,
    heartbeat_fields,
    nightly_enabled,
    read_gpu_state,
    state_path,
)
from gate_orchestrator.heartbeat import check_nightly_status
from gate_orchestrator.nightly_flow import final_status

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def _write(tmp: Path, state: object, age: timedelta = timedelta(minutes=1)) -> Path:
    path = tmp / "gpu" / "controller.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"state": state, "updated_at": (NOW - age).isoformat()}
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def test_state_path_defaults_to_the_data_root_and_env_overrides() -> None:
    assert state_path({"PRUEFSTAND_DATA_ROOT": "/d"}) == Path("/d/gpu/controller.json")
    assert state_path({}) == Path("/mnt/pruefstand/gpu/controller.json")
    env = {"PRUEFSTAND_DATA_ROOT": "/d", "PRUEFSTAND_GPU_STATE": "/x/s.json"}
    assert state_path(env) == Path("/x/s.json")


@pytest.mark.parametrize("state", ["READY", "RUNNING"])
def test_ready_and_running_are_online(tmp_path: Path, state: str) -> None:
    got = read_gpu_state(_write(tmp_path, state), NOW)
    assert got == GpuState(online=True, detail=f"gpu online ({state})")


@pytest.mark.parametrize(
    "state", ["IDLE", "CREATING", "BOOTING", "PULLING", "DRAINING", "DESTROYING", "BREAKER"]
)
def test_every_other_controller_state_is_offline(tmp_path: Path, state: str) -> None:
    got = read_gpu_state(_write(tmp_path, state), NOW)
    assert not got.online
    assert got.detail == f"gpu offline (controller {state})"


def test_a_stale_state_is_offline(tmp_path: Path) -> None:
    got = read_gpu_state(_write(tmp_path, "READY", timedelta(minutes=11)), NOW)
    detail = "gpu offline (controller state 11 min old)"
    assert got == GpuState(online=False, detail=detail, stale=True)
    fresh = read_gpu_state(_write(tmp_path, "READY", timedelta(minutes=9)), NOW)
    assert fresh.online


def test_missing_unreadable_or_malformed_state_is_offline(tmp_path: Path) -> None:
    missing = read_gpu_state(tmp_path / "nope.json", NOW)
    assert missing == GpuState(online=False, detail="gpu offline (no controller state)")
    bad = tmp_path / "bad.json"
    for text in ("{", "[]", '{"state": "READY"}', '{"state": 3, "updated_at": "x"}'):
        bad.write_text(text, encoding="utf-8")
        got = read_gpu_state(bad, NOW)
        assert got == GpuState(online=False, detail="gpu offline (unreadable controller state)")
    naive = tmp_path / "naive.json"
    naive.write_text('{"state": "READY", "updated_at": "2026-12-10T11:59:00"}', encoding="utf-8")
    assert not read_gpu_state(naive, NOW).online
    assert not read_gpu_state(_write(tmp_path, "READY", timedelta(minutes=-30)), NOW).online


def test_nightlies_run_only_when_explicitly_enabled() -> None:
    assert not nightly_enabled({})
    assert not nightly_enabled({"PRUEFSTAND_NIGHTLY": "disabled"})
    assert nightly_enabled({"PRUEFSTAND_NIGHTLY": "enabled"})
    # Opus #300 minor (c): a capitalised or padded value is no silent "off"
    assert nightly_enabled({"PRUEFSTAND_NIGHTLY": " Enabled\n"})


@pytest.mark.parametrize("status", [NIGHTLY_GPU_OFFLINE, NIGHTLY_DISABLED])
def test_the_two_skips_are_heartbeat_values_and_a_success_status(status: str) -> None:
    assert check_nightly_status(status) == status
    assert final_status(status) == ("success", status)


def test_texts() -> None:
    assert NIGHTLY_GPU_OFFLINE == "skipped: gpu offline"
    assert NIGHTLY_DISABLED == "skipped: nightly disabled"
    assert AWAITING_GPU == "gated: awaiting GPU (gpu offline); dispatch again when it is online"


def test_heartbeat_fields(tmp_path: Path) -> None:
    env = {"PRUEFSTAND_GPU_STATE": str(_write(tmp_path, "RUNNING"))}
    assert heartbeat_fields(env, NOW) == {
        "gpu_online": "true",
        "gpu_state": "gpu online (RUNNING)",
        "gpu_checked_at": NOW.isoformat(),
        "gpu_controller_stale": "false",
    }
    env = {"PRUEFSTAND_GPU_STATE": str(tmp_path / "none.json")}
    assert heartbeat_fields(env, NOW)["gpu_online"] == "false"
    assert heartbeat_fields(env, NOW)["gpu_controller_stale"] == "false"  # no controller yet


def test_a_stale_controller_file_is_flagged(tmp_path: Path) -> None:
    # Opus #300 minor (b): the contract refreshes every 5 min in every state, so a stale file
    # means a dead controller, not an instance that is down by design
    env = {"PRUEFSTAND_GPU_STATE": str(_write(tmp_path, "IDLE", timedelta(minutes=30)))}
    assert heartbeat_fields(env, NOW)["gpu_controller_stale"] == "true"
    assert read_gpu_state(Path(env["PRUEFSTAND_GPU_STATE"]), NOW).stale


@pytest.mark.parametrize("state", ["evil@host.example", "READY.x", "ready", "A" * 33, ""])
def test_an_unexpected_state_string_is_never_published(tmp_path: Path, state: str) -> None:
    # Opus #300 blocker 2: the detail reaches the public heartbeat
    got = read_gpu_state(_write(tmp_path, state), NOW)
    assert got == GpuState(online=False, detail="gpu offline (controller state unknown)")
