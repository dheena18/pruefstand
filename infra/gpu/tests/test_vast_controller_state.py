"""controller.json: the controller <-> orchestrator contract (ADR-0022 item 6, D1500)."""

import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from vast.controller_state import (
    ONLINE_MAX_AGE,
    State,
    is_online,
    read_state,
    state_path,
    write_state,
)

NOW = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)


def test_the_file_holds_exactly_state_and_updated_at(tmp_path: Path) -> None:
    path = tmp_path / "gpu" / "controller.json"
    write_state(path, State.READY, NOW)
    assert json.loads(path.read_text("utf-8")) == {
        "state": "READY",
        "updated_at": "2026-12-10T14:00:00Z",
    }
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert [p.name for p in path.parent.iterdir()] == ["controller.json"]  # tmp renamed away


def test_every_contract_state_exists() -> None:
    names = ["IDLE", "CREATING", "BOOTING", "PULLING", "READY", "RUNNING"]
    names += ["DRAINING", "DESTROYING", "BREAKER"]
    assert [s.value for s in State] == names


@pytest.mark.parametrize(
    ("state", "age", "online"),
    [
        (State.READY, timedelta(minutes=9, seconds=59), True),
        (State.RUNNING, timedelta(0), True),
        (State.READY, ONLINE_MAX_AGE, False),
        (State.PULLING, timedelta(0), False),
        (State.DRAINING, timedelta(0), False),
        (State.BREAKER, timedelta(0), False),
    ],
)
def test_online_only_for_ready_or_running_and_fresh(
    tmp_path: Path, state: State, age: timedelta, *, online: bool
) -> None:
    path = tmp_path / "controller.json"
    write_state(path, state, NOW - age)
    assert is_online(path, NOW) is online


@pytest.mark.parametrize(
    "text",
    [
        None,
        "{",
        '{"state": "READY"}',
        '{"state": "UP", "updated_at": "2026-12-10T14:00:00Z"}',
        '{"state": "READY", "updated_at": "2026-12-10T14:00:00"}',
        '{"state": "READY", "updated_at": "2026-12-10T14:00:00Z", "host": "x"}',
    ],
)
def test_a_missing_or_malformed_file_is_offline(tmp_path: Path, text: str | None) -> None:
    path = tmp_path / "controller.json"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    assert read_state(path) is None
    assert is_online(path, NOW) is False


def test_the_path_follows_the_data_root_and_the_override() -> None:
    assert state_path({"PRUEFSTAND_DATA_ROOT": "/d"}) == Path("/d/gpu/controller.json")
    env = {"PRUEFSTAND_DATA_ROOT": "/d", "PRUEFSTAND_GPU_STATE": "/x/s.json"}
    assert state_path(env) == Path("/x/s.json")
    with pytest.raises(ValueError, match="PRUEFSTAND_DATA_ROOT"):
        state_path({})


def test_a_naive_clock_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="aware"):
        write_state(tmp_path / "c.json", State.IDLE, datetime(2026, 12, 10))  # noqa: DTZ001
    assert not list(tmp_path.iterdir())
