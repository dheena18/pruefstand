"""The GPU controller's state machine (ADR-0022 item 5, D1511, D1512, D1514).

``tick()`` advances one step; ``controller_cli`` runs it every minute and keeps ``controller.json``
fresh from a thread. IDLE takes a block request and creates an instance only when the budget floor
holds; CREATING/BOOTING wait for ``running`` within the boot timeout; PULLING runs the ready check
and the rogue-connector check; READY/RUNNING heartbeat, re-check connectors every 10 min, follow
the job-failure ladder, run the mid-block budget guard (:mod:`vast.block_guard`), and tear down
after ``idle_min`` without a job or a forwarded call. Every create goes through
:func:`vast.instance_secret.create_instance` (per-instance ``WEB_PASSWORD``, D1514). A failed
instance is destroyed and blacklisted and the block is retried on another host; two failed
recreates in a row, a judge digest STOP or a connector mismatch end in BREAKER with an alert.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from vast.alerts import sanitize
from vast.block_guard import BlockGuard
from vast.budget import BudgetError, Queue, check_floor
from vast.connectors import ConnectorGuard, Verdict
from vast.controller_files import Files, Instance
from vast.controller_state import State
from vast.health import Action, Ladder
from vast.instance_secret import create_instance, delete_secret, read_bearer
from vast.offers import offer_query, rank_offers
from vast.ready import JudgeDigestError, ReadyError
from vast.vast_api import Endpoints, VastApiError

BOOT_TIMEOUT_S = 15 * 60
CONNECTOR_EVERY_S = 10 * 60
HEARTBEAT_FAILURES = 3
DISK_GB = 100


class Api(Protocol):
    """The Vast calls the controller needs (:class:`vast.vast_api.VastApi`)."""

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
    heartbeat: Callable[[str], bool]  # bearer -> GET /api/version ok
    teardown: Callable[[int, Endpoints | None], bool]  # copy ollama.log, destroy, confirm gone
    restart_ollama: Callable[[Endpoints], None]
    gpu_mem: Callable[[Endpoints], None]
    alert: Callable[[str], None]
    set_bearer: Callable[[str | None], None]  # the loopback forwarder's bearer
    last_activity: Callable[[], float | None]  # monotonic time of the last forwarded call


class Controller:
    """One instance at most; one block at a time."""

    def __init__(self, deps: Deps, queue: Queue, files: Files) -> None:
        """Start IDLE (``resume`` picks up a recorded instance)."""
        self.d, self.q, self.f = deps, queue, files
        self.state = State.IDLE
        self.inst: Instance | None = None
        self.bearer: str | None = None
        self.since = 0.0
        self.ready_at = 0.0
        self.checked_at = 0.0
        self.guard_budget = BlockGuard(queue.budget)
        self.beats_failed = 0
        self.ladder = Ladder()
        self.guard = ConnectorGuard()

    def _go(self, state: State, now: float) -> None:
        self.state, self.since = state, now

    def tick(self, now: float) -> None:
        """Advance one step at monotonic time ``now``."""
        step = {
            State.IDLE: self._idle,
            State.CREATING: self._booting,
            State.BOOTING: self._booting,
            State.PULLING: self._pulling,
            State.READY: self._serving,
            State.RUNNING: self._serving,
            State.DRAINING: self._held,
        }.get(self.state)
        if step is not None:
            step(now)

    def _idle(self, now: float) -> None:
        block_id = self.f.take_request()
        if block_id is None:
            return
        runnable = {b.block_id for b in self.q.runnable(self.f.done())}
        if block_id not in runnable:
            self.d.alert(f"block {block_id} not runnable (not approved, done or unknown)")
            return
        self._create(block_id, now)

    def _create(self, block_id: int, now: float) -> None:
        block, budget = self.q.block(block_id), self.q.budget
        pull_gb = self.q.pull_gb(block)
        try:
            raw = self.d.api.search(offer_query(disk_gb=DISK_GB))
            offers = rank_offers(
                raw, minutes=block.minutes, pull_gb=pull_gb, blacklist=self.f.blacklist()
            )
            if not offers:
                self.d.alert(f"block {block_id}: no offer passes the filters; nothing created")
                return
            best = offers[0]
            cost = best.block_cost_usd(block.minutes, pull_gb)
            check_floor(balance_usd=self.d.api.balance_usd(), cost_usd=cost, budget=budget)
            instance_id = create_instance(
                self.d.api, best.offer_id, template_id=self.d.template_id, disk_gb=DISK_GB,
                secret=self.f.secret,
            )  # fmt: skip
            self.bearer = read_bearer(self.f.secret)
        except (BudgetError, VastApiError) as err:
            self.d.alert(sanitize(f"block {block_id} not created: {err}"))
            return
        self.inst = Instance(instance_id, best.machine_id, block_id)
        self.f.save_instance(self.inst)
        self.guard_budget.start(now)
        self._go(State.CREATING, now)

    def _booting(self, now: float) -> None:
        assert self.inst is not None  # noqa: S101 - set in _create / resume
        status = self.d.api.status(self.inst.instance_id)
        if status == "running":
            self._go(State.PULLING, now)
        elif now - self.since > BOOT_TIMEOUT_S:
            self._fail("boot timeout", now)
        elif status == "loading" and self.state is State.CREATING:
            self.state = State.BOOTING

    def _pulling(self, now: float) -> None:
        assert self.inst is not None  # noqa: S101
        assert self.bearer is not None  # noqa: S101
        try:
            self.d.ready(self.bearer)
        except JudgeDigestError as err:
            self._breaker(str(err), now)
            return
        except ReadyError as err:
            self._fail(f"ready check failed: {err}", now)
            return
        if not self._connectors_ok(now):
            return
        self.ladder.on_recreate_ok()
        self.d.set_bearer(self.bearer)
        self.ready_at = now
        self._go(State.READY, now)
        self.d.alert(f"block {self.inst.block}: READY")

    def _connectors_ok(self, now: float) -> bool:
        assert self.inst is not None  # noqa: S101
        ep = self.d.api.endpoints(self.inst.instance_id)
        verdict = self.d.connectors(ep.public_ip) if ep else Verdict.API_ERROR
        self.checked_at = now
        action = self.guard.decide(verdict)
        if action == "ok":
            return True
        if action == "stop":
            self.d.alert(
                "connector check failed (API error): jobs held; destroy on the next failure"
            )
            self.d.set_bearer(None)
            self._go(State.DRAINING, now)  # offline for readers until a check passes
            return False
        self._breaker("rogue-connector check failed: rotate tunnel token", now)
        return False

    def _held(self, now: float) -> None:
        if self.inst is not None and self._connectors_ok(now):
            self.d.set_bearer(self.bearer)
            self._go(State.READY, now)

    def _serving(self, now: float) -> None:
        assert self.inst is not None  # noqa: S101
        assert self.bearer is not None  # noqa: S101
        if now - self.checked_at >= CONNECTOR_EVERY_S and not self._connectors_ok(now):
            return
        if not self._within_budget(now):
            return
        self.d.set_bearer(self.bearer)
        if not self._health(now):
            return
        ep = self.d.api.endpoints(self.inst.instance_id)
        if ep is not None:
            self.d.gpu_mem(ep)
        busy = self.f.leases() > 0
        self.state = State.RUNNING if busy else State.READY
        last = max(self.ready_at, self.d.last_activity() or 0.0)
        if not busy and now - last >= self.q.budget.idle_min * 60:
            self._finish(now)

    def _within_budget(self, now: float) -> bool:
        assert self.inst is not None  # noqa: S101
        res = self.guard_budget.check(
            now, self.q.block(self.inst.block).minutes, self.d.api.balance_usd
        )
        if res.stop:
            self._stop_block(res.alert or "budget", now)
            return False
        if res.alert:
            self.d.alert(sanitize(f"block {self.inst.block}: {res.alert}"))
        return True

    def _stop_block(self, reason: str, now: float) -> None:
        """Destroy now; the block stays not done and nothing is recreated (owner decides)."""
        assert self.inst is not None  # noqa: S101
        block = self.inst.block
        self.d.alert(sanitize(f"STOP block {block}: {reason}; destroying, block NOT done"))
        self._teardown(now)
        self.inst = None
        self._go(State.IDLE, now)

    def _health(self, now: float) -> bool:
        assert self.inst is not None  # noqa: S101
        assert self.bearer is not None  # noqa: S101
        failures = self.f.take_job_failures()
        self.beats_failed = 0 if self.d.heartbeat(self.bearer) else self.beats_failed + 1
        if self.beats_failed >= HEARTBEAT_FAILURES:
            self.beats_failed, failures = 0, failures + 1
        for _ in range(failures):
            action = self.ladder.on_failure()
            if action is Action.RESTART_OLLAMA and (
                ep := self.d.api.endpoints(self.inst.instance_id)
            ):
                self.d.restart_ollama(ep)
            elif action in (Action.RECREATE, Action.BREAKER):
                self._fail("health ladder: recreate", now)
                return False
        return True

    def _teardown(self, now: float) -> bool:
        assert self.inst is not None  # noqa: S101
        self._go(State.DESTROYING, now)
        self.d.set_bearer(None)
        gone = self.d.teardown(self.inst.instance_id, self.d.api.endpoints(self.inst.instance_id))
        delete_secret(self.f.secret)
        if not gone:
            self.d.alert("destroy NOT confirmed by the Vast API: check the console now")
        self.f.clear_instance()
        self.bearer = None
        return gone

    def _finish(self, now: float) -> None:
        assert self.inst is not None  # noqa: S101
        block = self.inst.block
        self._go(State.DRAINING, now)
        self._teardown(now)
        self.f.mark_done(block)
        self.inst = None
        self._go(State.IDLE, now)
        self.d.alert(f"block {block} done; instance destroyed")

    def _fail(self, reason: str, now: float) -> None:
        assert self.inst is not None  # noqa: S101
        block, machine = self.inst.block, self.inst.machine_id
        self.d.alert(sanitize(f"block {block}: {reason}; destroying and blacklisting the host"))
        self._teardown(now)
        self.f.add_blacklist(machine)
        self.inst = None
        if self.ladder.on_recreate_failed() is Action.BREAKER:
            self._go(State.BREAKER, now)
            self.d.alert(
                f"BREAKER: 2 failed recreates in a row; block {block} failed, nothing is created"
            )
            return
        self._go(State.IDLE, now)
        self._create(block, now)

    def _breaker(self, reason: str, now: float) -> None:
        assert self.inst is not None  # noqa: S101
        self.d.alert(sanitize(f"STOP: {reason}"))
        self.f.add_blacklist(self.inst.machine_id)
        self._teardown(now)
        self.inst = None
        self._go(State.BREAKER, now)
