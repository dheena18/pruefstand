"""Per-GPU memory for the bench: parse ``nvidia-smi`` and write ``gpu/gpu-mem.json`` (D1512).

The file holds only ``updated_at`` and ``gpuN_used_mib`` / ``gpuN_total_mib`` (no ids, no
addresses), mode 0640 so the bench (group ``pruefstand``) can read it; written atomically.
"""

import json
import os
import re
import tempfile
from pathlib import Path

_LINE = re.compile(r"\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*")


def parse_nvidia_smi(out: bytes) -> dict[str, int]:
    """``index, used, total`` CSV lines -> ``{"gpuN_used_mib", "gpuN_total_mib"}``; bad lines skipped."""
    figures: dict[str, int] = {}
    for line in out.decode("utf-8", "replace").splitlines():
        if m := _LINE.fullmatch(line):
            figures[f"gpu{m[1]}_used_mib"] = int(m[2])
            figures[f"gpu{m[1]}_total_mib"] = int(m[3])
    return figures


def write_gpu_mem(path: Path, figures: dict[str, int], stamp: str) -> None:
    """Atomically write ``{"updated_at": stamp, **figures}`` with mode 0640."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".gpu-mem.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o640)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"updated_at": stamp, **figures}, fh)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
