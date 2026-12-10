"""Teardown after a block: copy ``ollama.log`` to the VM, destroy, confirm gone (D1512).

The log copy reads :data:`vast.remote.OLLAMA_LOG` and nothing else (the remote side only offers
that one read). Destroy is ``DELETE /instances/<id>/``, never a pause; the instance counts as gone
only when the Vast API confirms it.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from vast.remote import Remote, RemoteCommand
from vast.vast_api import VastApiError

DESTROY_TRIES = 3
POLL_S = 10.0


class Destroyer(Protocol):
    """The two Vast calls teardown needs."""

    def destroy(self, instance_id: int) -> None:
        """Destroy the instance."""

    def is_gone(self, instance_id: int) -> bool:
        """True once the API confirms it no longer exists."""


def copy_log(remote: Remote, dest_dir: Path, stamp: str) -> Path | None:
    """Copy ``ollama.log`` to ``dest_dir/<stamp>-ollama.log`` (mode 0640); ``None`` on failure."""
    code, data = remote.run(RemoteCommand.READ_OLLAMA_LOG)
    if code != 0:
        return None
    dest_dir.mkdir(parents=True, exist_ok=True)
    path = dest_dir / f"{stamp}-ollama.log"
    path.write_bytes(data)
    path.chmod(0o640)
    return path


def destroy_and_confirm(
    api: Destroyer, instance_id: int, *, sleep: Callable[[float], None], polls: int
) -> bool:
    """Destroy (up to :data:`DESTROY_TRIES` tries), then poll until gone; False if never confirmed."""
    for _ in range(DESTROY_TRIES):
        try:
            api.destroy(instance_id)
            break
        except VastApiError:
            sleep(POLL_S)
    for _ in range(polls):
        if api.is_gone(instance_id):
            return True
        sleep(POLL_S)
    return False
