"""What the controller calls out to, injected so tests record every side effect (D1512)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from vast.connectors import Verdict
from vast.vast_api import Endpoints


class Api(Protocol):
    """The Vast calls the controller needs (:class:`vast.vast_api.VastApi`)."""

    def account_env_names(self) -> frozenset[str]:
        """Names of the account's environment variables (D1514 pre-check)."""

    def balance_usd(self) -> float:
        """Account balance in USD."""

    def search(self, query: dict[str, object]) -> list[dict[str, object]]:
        """Raw offers for ``query``."""

    def create(self, offer_id: int, *, template_id: str, disk_gb: int, env: dict[str, str]) -> int:
        """Rent ``offer_id``; returns the instance id."""

    def status(self, instance_id: int) -> str | None:
        """``actual_status`` of the instance (``None`` when gone)."""

    def endpoints(self, instance_id: int) -> Endpoints | None:
        """Public IP and SSH endpoint, in memory only."""


@dataclass
class Deps:
    """Everything with side effects, injected (tests record calls)."""

    api: Api
    template_id: str
    ready: Callable[[str], None]  # bearer -> raises ReadyError / JudgeDigestError
    connectors: Callable[[str], Verdict]  # public IP -> verdict
    heartbeat: Callable[[str], int]  # bearer -> HTTP status of GET /api/version (0 = no answer)
    pause: Callable[[float], bool]  # stop-aware wait in seconds; True = the service stops
    teardown: Callable[[int, Endpoints | None], bool]  # copy ollama.log, destroy, confirm gone
    restart_ollama: Callable[[Endpoints], None]
    gpu_mem: Callable[[Endpoints], None]
    alert: Callable[[str], None]
    set_bearer: Callable[[str | None], None]  # the loopback forwarder's bearer
    last_activity: Callable[[], float | None]  # monotonic time of the last forwarded call
    ingress: Callable[[], str | None]  # tunnel ingress pre-check: None = ok, else reason class
    lock_free: Callable[[], bool]  # gpu.lock not held by anyone (vast.gpu_lock), probed per create
