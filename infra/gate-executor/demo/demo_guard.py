"""Time guard of ``demo-nightly.yml`` (T8.5 S6, D244, D1402): 06:17 Europe/Berlin, both DST seasons.

The workflow has two UTC crons, ``17 4 * * *`` (06:17 CEST) and ``17 5 * * *`` (06:17 CET); only the
one matching the Berlin offset of the fired instant runs. A dispatched ``deploy``/``pin``/``unpin``
never runs inside the night window 22:00-06:00 (the executor's nightly owns the VM then); the kill
switch (``disable``/``enable``) always runs.
"""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
CRONS = {"17 4 * * *": timedelta(hours=2), "17 5 * * *": timedelta(hours=1)}
MODES = frozenset({"deploy", "pin", "unpin", "disable", "enable"})
KILL_SWITCH = frozenset({"disable", "enable"})
WINDOW_START, WINDOW_END = time(22, 0), time(6, 0)


class GuardError(Exception):
    """Unknown event, cron or mode, or a naive time."""


def _fired(schedule: str, now: datetime) -> datetime:
    minute, hour = (int(v) for v in schedule.split(" ")[:2])
    fired = now.astimezone(UTC).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return fired if fired <= now else fired - timedelta(days=1)


def decide(event: str, schedule: str, mode: str, now: datetime) -> tuple[bool, str]:
    """``(run, note)``.

    >>> decide("schedule", "17 4 * * *", "deploy", datetime(2026, 7, 1, 4, 18, tzinfo=UTC))
    (True, '06:17 Europe/Berlin (CEST/CET cron matches)')
    >>> decide("schedule", "17 5 * * *", "deploy", datetime(2026, 7, 1, 5, 18, tzinfo=UTC))[0]
    False

    Raises:
        GuardError: see the class.
    """
    if now.tzinfo is None:
        msg = "now must be timezone-aware"
        raise GuardError(msg)
    if mode not in MODES:
        msg = f"unknown mode {mode!r}"
        raise GuardError(msg)
    if event == "workflow_dispatch":
        local = now.astimezone(BERLIN).time()
        if mode not in KILL_SWITCH and (local >= WINDOW_START or local < WINDOW_END):
            return False, f"mode {mode} is refused inside the night window 22:00-06:00"
        return True, f"dispatch, mode {mode}"
    if event != "schedule":
        msg = f"unknown event {event!r}"
        raise GuardError(msg)
    if schedule not in CRONS:
        msg = f"unknown cron {schedule!r}"
        raise GuardError(msg)
    if _fired(schedule, now).astimezone(BERLIN).utcoffset() == CRONS[schedule]:
        return True, "06:17 Europe/Berlin (CEST/CET cron matches)"
    return False, "the other DST season's cron; skipped"
