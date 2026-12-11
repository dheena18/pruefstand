"""The host GPU lock probe (ADR-0022, D1512; CLAUDE.md §1 rule 8, D212).

The VM CPU judge sessions (T5.4e, ``scripts/models/vm_llm.sh``) and every ``pruefstand-lock <cmd>``
hold ``/var/lib/pruefstand/gpu.lock`` (override ``PRUEFSTAND_GPU_LOCK``) for up to 100 min. The
controller never creates a paid instance while anyone holds it: right before a create it tries a
non-blocking exclusive ``flock`` and releases it at once. It never waits for the lock and never
creates or changes the file; a missing file counts as busy (fail closed).
"""

import fcntl
import os
from pathlib import Path

DEFAULT_LOCK = Path("/var/lib/pruefstand/gpu.lock")


def lock_path() -> Path:
    """``$PRUEFSTAND_GPU_LOCK`` or the executor default."""
    return Path(os.environ.get("PRUEFSTAND_GPU_LOCK") or DEFAULT_LOCK)


def lock_is_free(path: Path) -> bool:
    """True when nobody holds ``path``; the probe lock is released before returning."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    finally:
        os.close(fd)
