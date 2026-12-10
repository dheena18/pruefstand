"""The per-instance bearer (``WEB_PASSWORD``) on the VM (D1514).

The controller generates a fresh value on every create, sends it as instance env and keeps it only
in ``$PRUEFSTAND_DATA_ROOT/gpu/instance-secret.json``: written atomically, mode 0600, deleted on
destroy, never logged. The orchestrator reads it per attempt (:func:`read_bearer`) for the
``llm-proxy``; a file wider than 0600 is refused.
"""

import json
import os
import secrets
import stat
import tempfile
from pathlib import Path

ENV_NAME = "WEB_PASSWORD"


def new_instance_env() -> tuple[str, dict[str, str]]:
    """A fresh bearer and the create env that sets it on the instance."""
    bearer = secrets.token_urlsafe(32)
    return bearer, {ENV_NAME: bearer}


def write_secret(path: Path, bearer: str) -> None:
    """Atomically write ``{"bearer": ...}`` to ``path`` with mode 0600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".secret.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"bearer": bearer}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_bearer(path: Path) -> str:
    """The current instance's bearer.

    Raises:
        FileNotFoundError: no instance (or it was destroyed).
        PermissionError: the file is readable by more than its owner.
        ValueError: the file is not ``{"bearer": <str>}``.
    """
    if stat.S_IMODE(path.stat().st_mode) != 0o600:
        msg = "instance secret must be mode 0600"
        raise PermissionError(msg)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("bearer"), str):
        msg = "instance secret is malformed"
        raise ValueError(msg)
    return str(raw["bearer"])


def delete_secret(path: Path) -> None:
    """Remove the file (no error when it is already gone)."""
    path.unlink(missing_ok=True)
