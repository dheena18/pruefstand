"""GPU memory figures for the bench.

On Vast (ADR-0022) the GPU controller writes ``$PRUEFSTAND_DATA_ROOT/gpu/gpu-mem.json`` (override
``PRUEFSTAND_GPU_MEM``) every minute from ``nvidia-smi`` on the instance; :func:`snapshot` reads it
and **fails loud** (:class:`VramUnavailableError`) when it is missing, stale or empty, so a bench
never records an empty VRAM row (D1512). Under ``PRUEFSTAND_REHEARSAL=1`` (the CPU stand-in,
``infra/gpu/rehearse.py``) there is no GPU: :func:`snapshot` returns only the explicit marker
``{REHEARSAL_NO_VRAM: 1}`` and no figures. :func:`parse_status` still reads the old cluster
wrapper's CSV.
"""

import json
import os
import re
import time
from pathlib import Path

import yaml
from model_selection.client import MODELS_YAML

GIB = 1024**3

_GPU = re.compile(r"^gpu:(\d+),INFO,.*?used_mib=(\d+) total_mib=(\d+)$")
_DISK = re.compile(r"^disk-models,\w+,free_kb=(\d+)")
_FIGURE = re.compile(r"gpu\d+_(used|total)_mib")
MAX_AGE_S = 180.0


MALFORMED = "gpu-mem.json is malformed"
REHEARSAL_NO_VRAM = "rehearsal_no_vram"


class VramUnavailableError(RuntimeError):
    """No fresh GPU memory figures: the bench must not record a VRAM row."""


def parse_status(csv: str) -> dict[str, int]:
    """Return ``gpuN_used_mib``.

    ``gpuN_total_mib`` and ``disk_models_free_kb`` from the status CSV.
    """
    out: dict[str, int] = {}
    for line in csv.splitlines():
        if m := _GPU.match(line):
            out[f"gpu{m[1]}_used_mib"] = int(m[2])
            out[f"gpu{m[1]}_total_mib"] = int(m[3])
        elif m := _DISK.match(line):
            out["disk_models_free_kb"] = int(m[1])
    return out


def _default_path() -> Path:
    if os.environ.get("PRUEFSTAND_GPU_MEM"):
        return Path(os.environ["PRUEFSTAND_GPU_MEM"])
    return Path(os.environ.get("PRUEFSTAND_DATA_ROOT", "/mnt/pruefstand")) / "gpu" / "gpu-mem.json"


def snapshot(path: Path | None = None) -> dict[str, int]:
    """``gpuN_used_mib`` / ``gpuN_total_mib`` from the controller's file.

    Under ``PRUEFSTAND_REHEARSAL=1`` the file is not read and ``{REHEARSAL_NO_VRAM: 1}`` is
    returned: a rehearsal row says "no VRAM" instead of failing or inventing figures.

    Raises:
        VramUnavailableError: the file is missing, older than 3 min, malformed or holds no GPU.
    """
    if os.environ.get("PRUEFSTAND_REHEARSAL") == "1":
        return {REHEARSAL_NO_VRAM: 1}
    chosen = path or _default_path()
    try:
        age = time.time() - chosen.stat().st_mtime
        raw = json.loads(chosen.read_text(encoding="utf-8"))
    except FileNotFoundError as err:
        msg = "gpu-mem.json is missing; is the GPU controller READY?"
        raise VramUnavailableError(msg) from err
    except (OSError, ValueError) as err:
        raise VramUnavailableError(MALFORMED) from err
    if age > MAX_AGE_S:
        msg = f"gpu-mem.json is stale ({age:.0f} s old)"
        raise VramUnavailableError(msg)
    if not isinstance(raw, dict):
        raise VramUnavailableError(MALFORMED)
    figures = {k: v for k, v in raw.items() if _FIGURE.fullmatch(k)}
    if any(not isinstance(v, int) or isinstance(v, bool) for v in figures.values()):
        raise VramUnavailableError(MALFORMED)
    if not figures:
        msg = "gpu-mem.json holds no GPU figures"
        raise VramUnavailableError(msg)
    return figures


def overhead_gib(size_vram: int, disk_bytes: int) -> float:
    """Provisional overhead: resident VRAM (``/api/ps`` ``size_vram``) minus disk size, in GiB.

    It still contains the KV cache at the pinned ``num_ctx`` and slots, so it is an upper bound
    of the vision tower plus compute buffer (the load log gives the exact split).

    >>> overhead_gib(11 * GIB, 8 * GIB)
    3.0
    """
    return round((size_vram - disk_bytes) / GIB, 3)


def disk_bytes_of(tag: str, path: Path = MODELS_YAML) -> int:
    """``disk_bytes`` of the catalogue entry for ``tag`` (id or tag); ``KeyError`` if unknown."""
    for m in yaml.safe_load(path.read_text(encoding="utf-8"))["models"]:
        if tag in (m["id"], m["tag"]):
            return int(m["disk_bytes"])
    raise KeyError(tag)
