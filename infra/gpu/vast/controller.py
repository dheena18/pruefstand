"""The GPU controller's state machine (ADR-0022 item 5, D1511, D1512, D1514).

``tick()`` advances one step every minute (``controller_loop``). IDLE takes a block request and
creates an instance (per-instance ``WEB_PASSWORD`` via :func:`vast.instance_secret.create_instance`)
when the budget floor holds; CREATING/BOOTING wait for ``running``; PULLING runs the ready and
rogue-connector checks; READY/RUNNING heartbeat, re-check connectors every 10 min, follow the
job-failure ladder and the block guard (:mod:`vast.block_guard`) and tear down after ``idle_min``.
Boot waits at most 25 min. A tunnel HTTP error (non-200 at the auth, pre-pull or preload stage, or 3
heartbeats in a row with no answer, a 4xx or a 52x) destroys the instance without blacklisting it or
counting toward BREAKER (:mod:`vast.controller_end`); 3 heartbeats in a row with 502/503 restart
Ollama first, then follow the ladder. An instance that serves without a token is BREAKER. Any
other failed instance is destroyed, blacklisted and recreated for the same block; two failed
recreates, a digest STOP or a connector mismatch end in BREAKER. An instance is forgotten only once
the API confirms it is gone; otherwise BREAKER retries the destroy every tick and creates nothing.
"""

from vast.alerts import sanitize
from vast.block_guard import BlockGuard
from vast.budget import BudgetError, Queue, check_floor
from vast.connectors import ConnectorGuard, Verdict
from vast.controller_deps import Deps
from vast.controller_end import Lifecycle
from vast.controller_files import Files, Instance
from vast.controller_state import State
from vast.health import Action, BeatClass, Ladder, classify_beat
from vast.instance_secret import create_instance, read_bearer
from vast.offers import offer_query, rank_offers
from vast.ready import (
    STAGE_AUTH,
    STAGE_WAIT,
    AnonymousAccessError,
    DigestMismatchError,
    ReadyError,
    StoppingError,
    TunnelHttpError,
)
from vast.vast_api import VastApiError

BOOT_TIMEOUT_S = 25 * 60  # owner, block 1: 15 min was too short for a healthy host
CONNECTOR_EVERY_S = 10 * 60
HEARTBEAT_FAILURES = 3
DISK_GB = 100
READY_WAIT_S = 10 * 60  # own timer from PULLING: start-up of Caddy, Ollama, cloudflared
PROBE_EVERY_S = 15
PROBES_PER_TICK = 4  # 45 s of stop-aware pauses + up to 4 probe timeouts (30 s) per tick
STARTING = frozenset({0, 502, 503, 504, *range(520, 531)})  # 504: Caddy while Ollama starts
OKS_NEEDED = 2  # consecutive 200s: one 200 in a flapping start-up is not enough
READY_BOUND_S = READY_WAIT_S + 60  # hard end: a pending 200 gets one grace tick, never more


class Controller(Lifecycle):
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
        self.beats: tuple[BeatClass, int] = ("ok", 0)  # last heartbeat class, how many in a row
        self.oks = 0  # consecutive 200s in the start-up wait
        self.ladder = Ladder()
        self.guard = ConnectorGuard()
        self.lock_warned: int | None = None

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
            State.BREAKER: self._retry_destroy,
        }.get(self.state)
        if step is not None:
            step(now)

    def _idle(self, now: float) -> None:
        block_id = self.f.pending_request()
        if block_id is None:
            return
        if not self.d.lock_free():  # a CPU judge or pruefstand-lock holds the GPU: wait, unpaid
            if self.lock_warned != block_id:
                self.lock_warned = block_id
                self.d.alert(f"block {block_id} waits: gpu.lock busy; no instance created")
            return
        self.lock_warned = None
        self.f.take_request()
        runnable = {b.block_id for b in self.q.runnable(self.f.done())}
        if block_id not in runnable:
            self.d.alert(f"block {block_id} not runnable (not approved, done or unknown)")
            return
        self.guard_budget.start(now)  # a new block only; a mid-block recreate keeps the clock
        self._create(block_id, now)

    def _create(self, block_id: int, now: float) -> None:
        if reason := self._precheck():  # free; before any search, secret or paid create
            self.d.alert(
                f"block {block_id} not created: pre-check failed at stage request: {reason}"
            )
            return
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
        self._go(State.CREATING, now)

    def _booting(self, now: float) -> None:
        assert self.inst is not None  # noqa: S101 - set in _create / resume
        status = self.d.api.status(self.inst.instance_id)
        if status == "running":
            self.oks = 0
            self._go(State.PULLING, now)
        elif now - self.since > BOOT_TIMEOUT_S:
            self._fail("boot timeout", now)
        elif status == "loading" and self.state is State.CREATING:
            self.state = State.BOOTING

    def _pulling(self, now: float) -> None:
        assert self.inst is not None  # noqa: S101
        assert self.bearer is not None  # noqa: S101
        if not self._answering(now):
            return
        try:
            self.d.ready(self.bearer)
        except StoppingError:  # the service stops: shutdown() destroys; not a host failure
            return
        except TunnelHttpError as err:  # the route, not the host: never blacklisted (D1512)
            self._tunnel_stop(err.stage, err.status, now)
            return
        except (DigestMismatchError, AnonymousAccessError) as err:  # the instance itself: BREAKER
            self._breaker(str(err), now)
            return
        except ReadyError as err:
            self._fail(f"ready check failed: {err}", now)
            return
        if self._precheck_stopped(now) or not self._connectors_ok(now):
            return
        self.ladder.on_recreate_ok()
        self.beats = ("ok", 0)
        self.d.set_bearer(self.bearer)
        self.ready_at = now
        self._go(State.READY, now)
        self.d.alert(f"block {self.inst.block}: READY")

    def _answering(self, now: float) -> bool:
        """Probe ``/api/version`` with the bearer until 2 consecutive 200s; ``False`` = not yet.

        0, 502, 503, 504 and 520-530 are start-up answers, retried every 15 s for 10 min after
        PULLING starts (``ready:wait``); any other non-200 (401/403) is the tunnel stop at once. A
        stop reported by the pause ends the wait; ``shutdown()`` then destroys.
        """
        assert self.bearer is not None  # noqa: S101
        status = 0
        for probe in range(PROBES_PER_TICK):
            if probe and self.d.pause(PROBE_EVERY_S):
                return False  # SIGTERM: shutdown() destroys, nothing else happens here
            status = self.d.heartbeat(self.bearer)
            self.oks = self.oks + 1 if status == 200 else 0
            if self.oks >= OKS_NEEDED:
                self.oks = 0
                return True
            if status != 200 and status not in STARTING:
                self._tunnel_stop(STAGE_AUTH, status, now)
                return False
        waited = now - self.since
        if waited >= READY_BOUND_S or (self.oks == 0 and waited >= READY_WAIT_S):
            self._tunnel_stop(STAGE_WAIT, status, now)
        return False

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

    def _health(self, now: float) -> bool:
        assert self.inst is not None  # noqa: S101
        assert self.bearer is not None  # noqa: S101
        failures = self.f.take_job_failures()
        status = self.d.heartbeat(self.bearer)
        kind = classify_beat(status)
        same = self.beats[0] == kind
        self.beats = (kind, self.beats[1] + 1 if same else 1)
        if kind != "ok" and self.beats[1] >= HEARTBEAT_FAILURES:
            self.beats = ("ok", 0)
            if kind == "tunnel":  # the route fails, not the host: never blacklisted (D1512)
                self._tunnel_stop("heartbeat", status, now)
                return False
            if not self._ladder_step(self.ladder.on_server_error(), now):
                return False  # 502/503: Ollama behind a working route; restart first
        return all(self._ladder_step(self.ladder.on_failure(), now) for _ in range(failures))

    def _ladder_step(self, action: Action, now: float) -> bool:
        """Apply one ladder rung; ``False`` once the instance is being replaced."""
        assert self.inst is not None  # noqa: S101
        if action is Action.RESTART_OLLAMA:
            if ep := self.d.api.endpoints(self.inst.instance_id):
                self.d.restart_ollama(ep)
        elif action in (Action.RECREATE, Action.BREAKER):
            self._fail("health ladder: recreate", now)
            return False
        return True

    def _fail(self, reason: str, now: float) -> None:
        assert self.inst is not None  # noqa: S101
        block, machine = self.inst.block, self.inst.machine_id
        self.d.alert(sanitize(f"block {block}: {reason}; destroying and blacklisting the host"))
        self.f.add_blacklist(machine)
        if not self._destroy(now):
            return  # BREAKER: never a second paid instance next to an unconfirmed one
        if self.ladder.on_recreate_failed() is Action.BREAKER:
            self._go(State.BREAKER, now)
            self.d.alert(
                f"BREAKER: 2 failed recreates in a row; block {block} failed, nothing is created"
            )
            return
        # recreate for the ACTIVE block only (never a new one); lock-free by design, never READY
        # until the new instance passes the same ready checks (D1512 (i)-(iii))
        self.d.alert(f"recreate for active block {block}: gpu.lock not probed (mid-block)")
        self._go(State.IDLE, now)
        self._create(block, now)
