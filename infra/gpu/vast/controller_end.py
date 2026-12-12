"""Ending an instance (D1512): confirmed destroys, stops, service stop and start.

The base of :class:`vast.controller.Controller`. An instance is forgotten (``instance.json`` and
its secret removed) only once the Vast API confirms it is gone; an unconfirmed destroy is a
BREAKER that retries every tick and creates nothing. A **tunnel stop** (an HTTP or auth error on
the tunnel route: the ready check's ``TunnelHttpError`` or 3 failed heartbeats) destroys the
instance, never blacklists the host, never counts toward the recreate chain and leaves the block
not done, so the owner can request it again once the cause is fixed (owner decision, block 1).
The free pre-checks (:mod:`vast.prechecks`) run before every create and again before READY.
"""

from vast.alerts import sanitize
from vast.controller_deps import Deps
from vast.controller_files import Files, Instance
from vast.controller_state import State
from vast.instance_secret import delete_secret
from vast.prechecks import check_account_env


class Lifecycle:
    """The end of an instance; the state machine (:mod:`vast.controller`) builds on it."""

    d: Deps
    f: Files
    state: State
    since: float
    inst: Instance | None
    bearer: str | None

    def _go(self, state: State, now: float) -> None:
        self.state, self.since = state, now

    def _precheck(self) -> str | None:
        """The free pre-checks (D1514): no account ``WEB_PASSWORD``, the tunnel's exact ingress."""
        return check_account_env(self.d.api) or self.d.ingress()

    def _precheck_stopped(self, now: float) -> bool:
        """Before READY: a failed pre-check destroys (no blacklist, block not done)."""
        if reason := self._precheck():  # the route may have changed while pulling
            self._stop_block(f"pre-check failed at stage ready: {reason}", now)
            return True
        return False

    def _stop_block(self, reason: str, now: float) -> None:
        """Destroy now; the block stays not done and nothing is recreated (owner decides)."""
        assert self.inst is not None  # noqa: S101
        block = self.inst.block
        self.d.alert(sanitize(f"STOP block {block}: {reason}; destroying, block NOT done"))
        if self._destroy(now):
            self._go(State.IDLE, now)

    def _tunnel_stop(self, stage: str, status: int, now: float) -> None:
        """Destroy for an HTTP/auth error on the tunnel route; no blacklist, no recreate."""
        assert self.inst is not None  # noqa: S101
        self.d.alert(
            f"STOP block {self.inst.block}: tunnel route answered HTTP {status} at stage {stage};"
            " destroying, host not blacklisted, block NOT done (request it again once fixed)"
        )
        if self._destroy(now):
            self._go(State.IDLE, now)

    def _destroy(self, now: float) -> bool:
        """Destroy; forget instance and secret only once gone, else BREAKER (retried per tick)."""
        assert self.inst is not None  # noqa: S101
        retrying = self.state is State.BREAKER
        self._go(State.DESTROYING, now)
        self.d.set_bearer(None)
        gone = self.d.teardown(self.inst.instance_id, self.d.api.endpoints(self.inst.instance_id))
        if not gone:
            if not retrying:
                self.d.alert(
                    f"BREAKER: destroy of block {self.inst.block} NOT confirmed by the Vast API;"
                    " retried every tick, nothing is created: check the console now"
                )
            self._go(State.BREAKER, now)
            return False
        delete_secret(self.f.secret)  # the bearer goes only with the confirmed instance
        self.f.clear_instance()
        self.inst, self.bearer = None, None
        return True

    def _retry_destroy(self, now: float) -> None:
        if self.inst is not None and self._destroy(now):
            self.d.alert("destroy confirmed; BREAKER stays until the owner resets the controller")
            self._go(State.BREAKER, now)

    def _finish(self, now: float) -> None:
        assert self.inst is not None  # noqa: S101
        block = self.inst.block
        self.f.mark_done(block)
        if self._destroy(now):
            self._go(State.IDLE, now)
            self.d.alert(f"block {block} done; instance destroyed")

    def shutdown(self, now: float) -> None:
        """Service stop: destroy a running instance (it is paid) and end IDLE."""
        if self.inst is not None:
            self.d.alert(f"controller stopping: destroying the instance of block {self.inst.block}")
            self._destroy(now)  # unconfirmed: instance.json stays for resume() to retry
        if self.inst is None:
            self._go(State.IDLE, now)

    def resume(self, now: float) -> None:
        """At start: an instance recorded by an earlier run is destroyed (its state is unknown).

        If the destroy is not confirmed the controller starts in BREAKER and retries every tick.
        """
        recorded = self.f.load_instance()
        if recorded is not None:
            self.inst = recorded
            self.d.alert(f"found the instance of block {recorded.block} from an earlier run")
            self.shutdown(now)

    def _breaker(self, reason: str, now: float) -> None:
        assert self.inst is not None  # noqa: S101
        self.d.alert(sanitize(f"STOP: {reason}"))
        self.f.add_blacklist(self.inst.machine_id)
        self._destroy(now)
        self._go(State.BREAKER, now)
