"""Is the on-demand GPU instance usable now? The block-3 runner's start check (D1524).

Same rule as the executor (D1521, ``gate_orchestrator.gpu_state``): the controller state file
(``PRUEFSTAND_GPU_STATE``, else ``<PRUEFSTAND_DATA_ROOT>/gpu/controller.json``) must read
``READY`` or ``RUNNING`` with a timezone-aware ``updated_at`` at most 10 min old and at most 1 min
ahead. The runner holds ``gpu.lock``; the controller probes that lock right before it creates the
instance, so a locked runner that waited for the GPU would block its own instance. It refuses at
start instead: queue the block, wait for ``READY``, then run it (B3 runbook order).
"""

import json
import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path

ONLINE = frozenset({"READY", "RUNNING"})
MAX_AGE = timedelta(minutes=10)
STATE_RE = re.compile(r"[A-Z][A-Z_]{0,31}")


def state_file(env: Mapping[str, str]) -> Path:
    """The controller state file named by ``env`` (the executor's default)."""
    if env.get("PRUEFSTAND_GPU_STATE"):
        return Path(env["PRUEFSTAND_GPU_STATE"])
    return Path(env.get("PRUEFSTAND_DATA_ROOT") or "/mnt/pruefstand") / "gpu" / "controller.json"


def _read(path: Path, now: datetime) -> tuple[str, datetime] | str:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "no controller state"
    except (OSError, ValueError):
        return "unreadable controller state"
    if not isinstance(data, dict) or not isinstance(data.get("state"), str):
        return "unreadable controller state"
    try:
        updated = datetime.fromisoformat(str(data.get("updated_at")))
    except ValueError:
        return "unreadable controller state"
    if updated.tzinfo is None or updated > now + timedelta(minutes=1):
        return "unreadable controller state"
    return str(data["state"]), updated


def gpu_ready(path: Path, now: datetime) -> str | None:
    """``None`` when the GPU is usable at ``now`` (aware), else why not (never raises).

    >>> gpu_ready(Path("/nonexistent/controller.json"), datetime.now().astimezone())
    'gpu offline (no controller state)'
    """
    parsed = _read(path, now)
    if isinstance(parsed, str):
        return f"gpu offline ({parsed})"
    state, updated = parsed
    if not STATE_RE.fullmatch(state):
        return "gpu offline (controller state unknown)"
    if state not in ONLINE:
        return f"gpu offline (controller {state})"
    age = now - updated
    if age > MAX_AGE:
        return f"gpu offline (controller state {int(age.total_seconds() // 60)} min old)"
    return None
