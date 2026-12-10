"""The mid-block budget guard (D1511, Opus review of #309).

The create-time floor check uses the block's *estimate*; a slow host, a retry or a stuck job can
spend more. While an instance serves, the controller asks :meth:`BlockGuard.check` every tick:

* the balance is read every 10 min; below the floor (EUR 3.00 at the conservative rate) the
  block stops at once;
* past 1.25x the block's planned minutes the owner gets one alert; at 2x the block stops.

A stopped block is destroyed and stays *not done*; nothing is recreated until the owner asks again.
A failed balance read only alerts (the overrun cap still bounds the spend).
"""

from collections.abc import Callable
from dataclasses import dataclass

from vast.budget import Budget, BudgetError, check_floor
from vast.vast_api import VastApiError

BUDGET_EVERY_S = 10 * 60
OVERRUN_WARN = 1.25
OVERRUN_STOP = 2.0


@dataclass(frozen=True)
class GuardResult:
    """``stop`` ends the block; ``alert`` is a message for the owner (or ``None``)."""

    stop: bool
    alert: str | None = None


class BlockGuard:
    """Balance and overrun checks for one block on one instance."""

    def __init__(self, budget: Budget) -> None:
        """Idle until :meth:`start`."""
        self._budget = budget
        self._started = 0.0
        self._balance_at = 0.0
        self._warned = False

    def start(self, now: float) -> None:
        """A new instance was created at monotonic ``now``."""
        self._started = self._balance_at = now
        self._warned = False

    def check(self, now: float, minutes: int, balance_usd: Callable[[], float]) -> GuardResult:
        """Decide for a block planned at ``minutes``.

        >>> g = BlockGuard(Budget(floor_eur=3.0, usd_per_eur=1.2, pull_gb=27, idle_min=10))
        >>> g.start(0.0)
        >>> g.check(60.0, 10, lambda: 20.0).stop
        False
        >>> g.check(1200.0, 10, lambda: 20.0).stop  # 2x of 10 min
        True
        """
        elapsed = now - self._started
        if elapsed >= OVERRUN_STOP * minutes * 60:
            return GuardResult(stop=True, alert=f"overrun: 2x the planned {minutes} min")
        alert = None
        if not self._warned and elapsed >= OVERRUN_WARN * minutes * 60:
            self._warned = True
            alert = f"overrun past 1.25x the planned {minutes} min"
        if now - self._balance_at < BUDGET_EVERY_S:
            return GuardResult(stop=False, alert=alert)
        self._balance_at = now
        try:
            check_floor(balance_usd=balance_usd(), cost_usd=0.0, budget=self._budget)
        except BudgetError as err:
            return GuardResult(stop=True, alert=f"floor reached mid-block ({err})")
        except VastApiError as err:
            return GuardResult(stop=False, alert=f"balance check failed: {err}")
        return GuardResult(stop=False, alert=alert)
