"""The controller's only remote actions on the instance, over Vast's SSH (D1512).

Exactly four fixed commands exist: read ``/var/log/ollama.log``, restart Ollama, read the
per-GPU memory from ``nvidia-smi`` (for the bench's VRAM figures), and read the template's
non-secret env names from PID 1 (instance-1 proof, :mod:`vast.proofs`). The other logs on the
instance print the access password, so they are never read: :class:`Remote` accepts nothing but a
:class:`RemoteCommand`. The SSH host and port come from the Vast API at run time and live only in
memory (the repr hides them); the host key goes to a per-instance known-hosts file.
"""

import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

OLLAMA_LOG = "/var/log/ollama.log"
SSH_TIMEOUT_S = 60.0
Runner = Callable[[list[str], float], tuple[int, bytes]]


class RemoteCommand(Enum):
    """The only commands the controller ever runs on an instance."""

    READ_OLLAMA_LOG = f"cat {OLLAMA_LOG}"
    RESTART_OLLAMA = "supervisorctl restart ollama"
    GPU_MEMORY = (
        "nvidia-smi --query-gpu=index,memory.used,memory.total --format=csv,noheader,nounits"
    )
    TEMPLATE_ENV = (  # instance-1 proof: only these non-secret names, never the whole env
        "tr '\\0' '\\n' < /proc/1/environ | grep -E '^(OLLAMA_MODEL|OLLAMA_MAX_LOADED_MODELS|"
        "OLLAMA_NUM_PARALLEL|OLLAMA_KEEP_ALIVE|OLLAMA_FLASH_ATTENTION|OLLAMA_KV_CACHE_TYPE|"
        "PORTAL_CONFIG|LOADER_COMMIT|LOADER_SHA256)='"
    )


@dataclass(frozen=True)
class SshTarget:
    """Where to reach the instance's SSH; never logged."""

    host: str = field(repr=False)
    port: int


def ssh_argv(target: SshTarget, command: RemoteCommand, key: Path, known_hosts: Path) -> list[str]:
    """The ``ssh`` argv for ``command`` (batch mode, own key, own known-hosts file)."""
    return [
        "ssh",
        "-p",
        str(int(target.port)),
        "-i",
        str(key),
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        f"UserKnownHostsFile={known_hosts}",
        "-o",
        "ConnectTimeout=20",
        f"root@{target.host}",
        command.value,
    ]


def subprocess_runner(argv: list[str], timeout_s: float) -> tuple[int, bytes]:
    """Run ``argv``; ``(returncode, stdout)``; stderr is discarded (it may name the host)."""
    try:
        done = subprocess.run(argv, capture_output=True, timeout=timeout_s, check=False)  # noqa: S603 - fixed argv
    except (OSError, subprocess.TimeoutExpired):
        return 255, b""
    return done.returncode, done.stdout


class Remote:
    """Runs :class:`RemoteCommand` s on one instance."""

    def __init__(self, target: SshTarget, *, runner: Runner, key: Path, known_hosts: Path) -> None:
        """Bind the target, the runner and the SSH key + known-hosts paths."""
        self._target = target
        self._runner = runner
        self._key = key
        self._known_hosts = known_hosts

    def run(self, command: object) -> tuple[int, bytes]:
        """Run one command; ``TypeError`` for anything that is not a :class:`RemoteCommand`."""
        if not isinstance(command, RemoteCommand):
            msg = "only RemoteCommand values run on an instance"
            raise TypeError(msg)
        argv = ssh_argv(self._target, command, self._key, self._known_hosts)
        return self._runner(argv, SSH_TIMEOUT_S)
