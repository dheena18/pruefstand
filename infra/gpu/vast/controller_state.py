"""The GPU controller's state file, the contract with the orchestrator (ADR-0022 item 6, D1500).

``$PRUEFSTAND_DATA_ROOT/gpu/controller.json`` (override ``PRUEFSTAND_GPU_STATE``) holds exactly
``{"state": <State>, "updated_at": <ISO-8601 UTC, "Z">}``. It is written atomically (temp file in
the same directory, then rename), mode 0640 so group ``pruefstand`` can read it, and refreshed at
least every 5 min in every state. Readers count the GPU as online only for READY or RUNNING with
``updated_at`` younger than 10 min. It never holds a hostname, IP, instance ID or token.
"""

import json
import os
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from enum import Enum
from pathlib import Path

ONLINE_MAX_AGE = timedelta(minutes=10)
REFRESH_EVERY = timedelta(minutes=5)
_FMT = "%Y-%m-%dT%H:%M:%SZ"


class State(Enum):
    """Controller states, in lifecycle order; BREAKER = stopped after repeated failure."""

    IDLE = "IDLE"
    CREATING = "CREATING"
    BOOTING = "BOOTING"
    PULLING = "PULLING"
    READY = "READY"
    RUNNING = "RUNNING"
    DRAINING = "DRAINING"
    DESTROYING = "DESTROYING"
    BREAKER = "BREAKER"


ONLINE_STATES = frozenset({State.READY, State.RUNNING})


def state_path(env: Mapping[str, str]) -> Path:
    """The state file path from ``PRUEFSTAND_GPU_STATE`` or ``PRUEFSTAND_DATA_ROOT``.

    Raises:
        ValueError: when neither is set.
    """
    if env.get("PRUEFSTAND_GPU_STATE"):
        return Path(env["PRUEFSTAND_GPU_STATE"])
    root = env.get("PRUEFSTAND_DATA_ROOT", "")
    if not root:
        msg = "PRUEFSTAND_DATA_ROOT (or PRUEFSTAND_GPU_STATE) is not set"
        raise ValueError(msg)
    return Path(root) / "gpu" / "controller.json"


def write_state(path: Path, state: State, now: datetime) -> None:
    """Atomically write ``{"state", "updated_at"}`` to ``path`` (mode 0640).

    Raises:
        ValueError: when ``now`` is naive.
    """
    if now.tzinfo is None:
        msg = "now must be timezone-aware"
        raise ValueError(msg)
    body = {"state": state.value, "updated_at": now.astimezone(UTC).strftime(_FMT)}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".controller.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(body, fh)
            fh.flush()
            os.fsync(fh.fileno())
        Path(tmp).chmod(0o640)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_state(path: Path) -> tuple[State, datetime] | None:
    """``(state, updated_at)``, or ``None`` when the file is missing or not exactly the contract."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or set(raw) != {"state", "updated_at"}:
        return None
    try:
        state = State(raw["state"])
        updated = datetime.strptime(str(raw["updated_at"]), _FMT).replace(tzinfo=UTC)
    except ValueError:
        return None
    return state, updated


def is_online(path: Path, now: datetime) -> bool:
    """True only for READY/RUNNING with ``updated_at`` younger than :data:`ONLINE_MAX_AGE`."""
    got = read_state(path)
    if got is None:
        return False
    state, updated = got
    return state in ONLINE_STATES and now - updated < ONLINE_MAX_AGE
