"""A scripted Vast account and every other controller side effect (tests only, D1512).

``World`` records creates, alerts, teardowns, restarts and the forwarder's bearer; ``make_ctl``,
``st``, ``ready`` and ``recreate_mid_block`` drive a :class:`vast.controller.Controller` through
the usual steps. Used by ``infra/gpu/tests/test_vast_controller*.py`` (no network, no Vast).
"""

from pathlib import Path
from typing import Any

from vast.budget import load_queue
from vast.connectors import Verdict
from vast.controller import Controller
from vast.controller_deps import Deps
from vast.controller_files import Files
from vast.controller_state import State
from vast.vast_api import Endpoints, VastApiError

QUEUE = load_queue(Path(__file__).resolve().parent / "vast" / "queue.yaml")
TEMPLATE = "0123456789abcdef0123456789abcdef"
EP = Endpoints(public_ip="192.0.2.5", ssh_host="ssh.example.test", ssh_port=4022)


def offer(i: int, machine: int, price: float) -> dict[str, Any]:
    """A 2x RTX 3090 offer ``i`` on ``machine`` at ``price`` USD/h."""
    return {
        "id": i, "machine_id": machine, "dph_total": price, "inet_down_cost": 0.0, "num_gpus": 2,
        "gpu_name": "RTX 3090", "geolocation": "Ireland, IE", "inet_down": 1500.0, "inet_up": 800.0,
        "reliability2": 0.99,
    }  # fmt: skip


class World:
    """A scripted Vast account plus every other side effect."""

    def __init__(self, tmp: Path) -> None:
        self.files = Files(tmp / "gpu")
        self.balance = 20.0
        self.offers = [offer(1, 11, 0.5), offer(2, 12, 0.6)]
        self.vast_status = "running"
        self.created: list[tuple[int, dict[str, str]]] = []
        self.ready_errors: list[Exception] = []
        self.verdicts: list[Verdict] = []
        self.alerts: list[str] = []
        self.torn: list[int] = []
        self.restarts = 0
        self.beat_status = 200
        self.beats: list[int] = []  # scripted answers first, then beat_status
        self.probes = 0
        self.pauses: list[float] = []
        self.stop_on_pause = False  # a SIGTERM arrives during a stop-aware wait
        self.bearer: str | None = None
        self.activity: float | None = None
        self.create_error: Exception | None = None
        self.lock_free = True
        self.gone = True
        self.queries: list[dict[str, object]] = []
        self.ingress_reason: str | None = None  # the tunnel ingress check's reason class
        self.ingress_calls = 0
        self.account_env: set[str] = set()  # names of the Vast account's env variables
        self.account_env_error = False

    def account_env_names(self) -> frozenset[str]:
        """The scripted account env names (or a failed call)."""
        if self.account_env_error:
            msg = "vast account env: HTTP 403"
            raise VastApiError(msg)
        return frozenset(self.account_env)

    def _ingress(self) -> str | None:
        self.ingress_calls += 1
        return self.ingress_reason

    def balance_usd(self) -> float:
        """The scripted account balance."""
        return self.balance

    def forwarder_bearer(self) -> str | None:
        """The bearer the controller last handed to the forwarder."""
        return self.bearer

    def search(self, query: dict[str, object]) -> list[dict[str, object]]:
        """Record ``query`` and return the scripted offers."""
        self.queries.append(query)
        return list(self.offers)

    def create(self, offer_id: int, *, template_id: str, disk_gb: int, env: dict[str, str]) -> int:
        """Record a create (or raise ``create_error``); ids start at 1001."""
        del template_id, disk_gb
        if self.create_error is not None:
            raise self.create_error
        self.created.append((offer_id, env))
        return 1000 + len(self.created)

    def status(self, instance_id: int) -> str | None:
        """The scripted Vast status of every instance."""
        del instance_id
        return self.vast_status

    def endpoints(self, instance_id: int) -> Endpoints | None:
        """The documentation-range endpoints of every instance."""
        del instance_id
        return EP

    def ready(self, bearer: str) -> None:
        """Raise the next scripted ready error, if any."""
        del bearer
        if self.ready_errors:
            raise self.ready_errors.pop(0)

    def deps(self) -> Deps:
        """Controller dependencies backed by this world."""
        api: Any = self
        return Deps(
            api=api, template_id=TEMPLATE, ready=self.ready,
            connectors=lambda _ip: self.verdicts.pop(0) if self.verdicts else Verdict.OK,
            heartbeat=self._beat, pause=self._pause, teardown=self._teardown,
            restart_ollama=lambda _ep: setattr(self, "restarts", self.restarts + 1),
            gpu_mem=lambda _ep: None, alert=self.alerts.append,
            set_bearer=lambda b: setattr(self, "bearer", b), last_activity=lambda: self.activity,
            lock_free=lambda: self.lock_free, ingress=self._ingress,
        )  # fmt: skip

    def _beat(self, bearer: str) -> int:
        del bearer
        self.probes += 1
        return self.beats.pop(0) if self.beats else self.beat_status

    def _pause(self, seconds: float) -> bool:
        self.pauses.append(seconds)
        return self.stop_on_pause

    def _teardown(self, instance_id: int, ep: Endpoints | None) -> bool:
        del ep
        self.torn.append(instance_id)
        return self.gone


def st(ctl: Controller) -> State:
    """The state through a call, so mypy does not narrow it across ticks."""
    return ctl.state


def make_ctl(world: "World") -> Controller:
    """A controller on ``world`` with the real queue."""
    return Controller(world.deps(), QUEUE, world.files)


def ready(world: "World", block: int = 1) -> Controller:
    """Request ``block`` and tick to READY."""
    c = make_ctl(world)
    world.files.request(block)
    for t in (0, 60, 120):
        c.tick(t)
    assert st(c) is State.READY  # noqa: S101 - test helper
    return c


def recreate_mid_block(world: "World") -> Controller:
    """READY, then 4 job failures: restart Ollama, then recreate on another host."""
    c = ready(world)
    for _ in range(4):
        world.files.signal_job_failed()
    c.tick(180)
    assert world.files.blacklist() == {11}  # noqa: S101 - test helper
    assert st(c) is State.CREATING  # noqa: S101
    assert world.forwarder_bearer() is None  # noqa: S101
    return c
