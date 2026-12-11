"""The controller CLI's offline parts (D1512): request, lease, status, the loop and its stop."""

import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
from vast.controller_cli import main, refresh_state, run_loop
from vast.controller_files import Files
from vast.controller_state import State, read_state, write_state


class FakeCtl:
    def __init__(self) -> None:
        self.state = State.IDLE
        self.ticks: list[float] = []
        self.stopped = False

    def tick(self, now: float) -> None:
        self.ticks.append(now)
        self.state = State.READY

    def shutdown(self, now: float) -> None:
        self.stopped = True
        self.state = State.IDLE


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("PRUEFSTAND_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv("PRUEFSTAND_GPU_STATE", raising=False)
    return tmp_path / "gpu"


def test_request_records_the_block(env: Path) -> None:
    assert main(["request", "2"]) == 0
    assert Files(env).pending_request() == 2


def test_a_lease_is_held_while_the_job_runs_and_a_failure_is_signalled(env: Path) -> None:
    code = "import os,sys; sys.exit(0 if os.listdir(sys.argv[1]) else 3)"
    assert main(["lease", "--", sys.executable, "-c", code, str(env / "leases")]) == 0
    assert Files(env).leases() == 0  # released afterwards
    assert Files(env).take_job_failures() == 0
    assert main(["lease", "--", sys.executable, "-c", "raise SystemExit(5)"]) == 5
    assert Files(env).take_job_failures() == 1


def test_status_prints_the_state_and_whether_it_is_online(
    env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["status"]) == 1
    assert "no controller state" in capsys.readouterr().out
    write_state(env / "controller.json", State.READY, datetime.now(UTC))
    assert main(["status"]) == 0
    assert capsys.readouterr().out.startswith("READY online=yes")


def test_the_loop_ticks_writes_the_state_and_tears_down_on_stop(env: Path) -> None:
    ctl, stop = FakeCtl(), threading.Event()
    waits: list[float] = []

    def wait(seconds: float) -> bool:
        waits.append(seconds)
        stop.set()
        return True

    run_loop(ctl, env / "controller.json", stop, wait=wait, clock=lambda: 42.0)
    assert ctl.ticks == [42.0]
    assert ctl.stopped
    got = read_state(env / "controller.json")
    assert got is not None
    assert got[0] is State.IDLE


def test_the_state_file_is_refreshed_while_a_long_tick_runs(env: Path) -> None:
    ctl, stop = FakeCtl(), threading.Event()
    ctl.state = State.PULLING
    beats = iter([False, True])
    refresh_state(ctl, env / "controller.json", stop, wait=lambda _s: next(beats))
    got = read_state(env / "controller.json")
    assert got is not None
    assert got[0] is State.PULLING
    assert (env / "controller.json").stat().st_mode & 0o777 == 0o640
