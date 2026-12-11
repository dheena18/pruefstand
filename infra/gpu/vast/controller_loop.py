"""The controller's two loops (D1512): ticks, and the state-file refresher thread."""

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from vast.controller_state import State, write_state

TICK_S = 60.0
STATE_EVERY_S = 60.0
Wait = Callable[[float], bool]


class Ticking(Protocol):
    """What the loops need from :class:`vast.controller.Controller`."""

    state: State

    def tick(self, now: float) -> None:
        """Advance one step."""

    def shutdown(self, now: float) -> None:
        """Destroy any instance; end IDLE."""


def _now() -> datetime:
    return datetime.now(UTC)


def run_loop(
    ctl: Ticking, state_file: Path, stop: threading.Event, *, wait: Wait,
    clock: Callable[[], float] = time.monotonic,
) -> None:  # fmt: skip
    """Tick until ``stop``; then shut down and record the final state."""
    while not stop.is_set():
        ctl.tick(clock())
        write_state(state_file, ctl.state, _now())
        wait(TICK_S)
    ctl.shutdown(clock())
    write_state(state_file, ctl.state, _now())


def refresh_state(ctl: Ticking, state_file: Path, stop: threading.Event, *, wait: Wait) -> None:
    """Write ``controller.json`` every minute until ``wait`` reports the stop."""
    while True:
        write_state(state_file, ctl.state, _now())
        if wait(STATE_EVERY_S) or stop.is_set():
            return
