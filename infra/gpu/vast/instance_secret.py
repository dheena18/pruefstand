"""The per-instance bearer (``WEB_PASSWORD``) on the VM (D1514).

The controller generates a fresh value on every create, sends it as instance env and keeps it only
in ``$PRUEFSTAND_DATA_ROOT/gpu/secret/instance-secret.json`` (directory 0700 holding nothing
else, mounted read-only into the ``llm-proxy``): written atomically, mode 0600, deleted on destroy,
never logged. The ``llm-proxy`` re-reads it per request (D1510); :func:`read_bearer` is the
controller's own reader, and a file wider than 0600 is refused.
"""

import json
import os
import secrets
import stat
import tempfile
from pathlib import Path
from typing import Protocol

ENV_NAME = "WEB_PASSWORD"


def new_instance_env() -> tuple[str, dict[str, str]]:
    """A fresh bearer and the create env that sets it on the instance."""
    bearer = secrets.token_urlsafe(32)
    return bearer, {ENV_NAME: bearer}


def write_secret(path: Path, bearer: str) -> None:
    """Atomically write ``{"bearer": ...}`` to ``path`` with mode 0600."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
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
    bearer = raw.get("bearer") if isinstance(raw, dict) else None
    if not isinstance(bearer, str) or not 32 <= len(bearer) <= 256:
        msg = "instance secret is malformed"
        raise ValueError(msg)
    return bearer


def delete_secret(path: Path) -> None:
    """Remove the file (no error when it is already gone)."""
    path.unlink(missing_ok=True)


class Creator(Protocol):
    """The one Vast call this module needs."""

    def create(self, offer_id: int, *, template_id: str, disk_gb: int, env: dict[str, str]) -> int:
        """Rent the offer with ``env``; returns the instance id."""


def create_instance(
    api: Creator, offer_id: int, *, template_id: str, disk_gb: int, secret: Path
) -> int:
    """Create an instance with a fresh ``WEB_PASSWORD``, stored first at ``secret`` (0600).

    The secret is written before the create, so the instance never runs with a bearer the VM does
    not hold; a failed create removes it again.
    """
    bearer, env = new_instance_env()
    write_secret(secret, bearer)
    try:
        return api.create(offer_id, template_id=template_id, disk_gb=disk_gb, env=env)
    except BaseException:
        delete_secret(secret)
        raise
