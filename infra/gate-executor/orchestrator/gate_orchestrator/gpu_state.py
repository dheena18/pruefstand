"""Whether the on-demand GPU instance is usable now (D1521; contract: ADR-0022 and interfaces.md).

The GPU controller (``infra/gpu/vast/``) keeps one JSON file, by default
``$PRUEFSTAND_DATA_ROOT/gpu/controller.json`` (override ``PRUEFSTAND_GPU_STATE``), holding
``{"state": <controller state>, "updated_at": <aware ISO time>}`` and refreshing ``updated_at`` at
least every 5 min in every state. The executor treats the GPU as online only in ``READY`` or
``RUNNING`` with a state younger than 10 min. Anything else (another state, a stale, missing or
unreadable file) is "gpu offline": nightlies skip, gated PRs stay pending, the `main` promotion
waits. The executor only reads the file; it never starts an instance.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

ONLINE_STATES = frozenset({"READY", "RUNNING"})
MAX_AGE = timedelta(minutes=10)
DEFAULT_DATA_ROOT = "/mnt/pruefstand"
NIGHTLY_GPU_OFFLINE = "skipped: gpu offline"
NIGHTLY_DISABLED = "skipped: nightly disabled"
AWAITING_GPU = "gated: awaiting GPU (gpu offline); dispatch again when it is online"


@dataclass(frozen=True)
class GpuState:
    """``online`` and a one-line detail (``gpu online (READY)``, ``gpu offline (...)``)."""

    online: bool
    detail: str


def state_path(env: Mapping[str, str]) -> Path:
    """The state file: ``PRUEFSTAND_GPU_STATE``, else ``<data root>/gpu/controller.json``."""
    if env.get("PRUEFSTAND_GPU_STATE"):
        return Path(env["PRUEFSTAND_GPU_STATE"])
    return Path(env.get("PRUEFSTAND_DATA_ROOT") or DEFAULT_DATA_ROOT) / "gpu" / "controller.json"


def _offline(reason: str) -> GpuState:
    return GpuState(online=False, detail=f"gpu offline ({reason})")


def _parse(path: Path, now: datetime) -> tuple[str, datetime] | str:
    """``(state, updated_at)`` from the file, or the offline reason."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "no controller state"
    except (OSError, ValueError):
        return "unreadable controller state"
    if not isinstance(data, dict):
        return "unreadable controller state"
    state = data.get("state")
    try:
        updated = datetime.fromisoformat(str(data.get("updated_at")))
    except ValueError:
        return "unreadable controller state"
    if not isinstance(state, str) or updated.tzinfo is None or updated > now + timedelta(minutes=1):
        return "unreadable controller state"
    return state, updated


def read_gpu_state(path: Path, now: datetime) -> GpuState:
    """Read the controller state at ``now`` (aware); never raises.

    >>> read_gpu_state(Path("/nonexistent/controller.json"), datetime.now().astimezone())
    GpuState(online=False, detail='gpu offline (no controller state)')
    """
    parsed = _parse(path, now)
    if isinstance(parsed, str):
        return _offline(parsed)
    state, updated = parsed
    age = now - updated
    if age > MAX_AGE:
        return _offline(f"controller state {int(age.total_seconds() // 60)} min old")
    if state not in ONLINE_STATES:
        return _offline(f"controller {state}")
    return GpuState(online=True, detail=f"gpu online ({state})")


def nightly_enabled(env: Mapping[str, str]) -> bool:
    """Nightlies run only with ``PRUEFSTAND_NIGHTLY=enabled`` (unfunded on on-demand GPUs)."""
    return env.get("PRUEFSTAND_NIGHTLY") == "enabled"


def heartbeat_fields(env: Mapping[str, str], now: datetime) -> dict[str, str]:
    """``gpu_online`` (``"true"``/``"false"``) and ``gpu_state`` (the detail) for the heartbeat.

    ``executor-health`` reads ``gpu_online`` to silence the GPU health fields while the
    on-demand instance is simply not up (D1521). The detail holds no host, IP or instance id.
    """
    got = read_gpu_state(state_path(env), now)
    return {"gpu_online": "true" if got.online else "false", "gpu_state": got.detail}
