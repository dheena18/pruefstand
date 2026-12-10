"""demo_guard (T8.5 S6, D244): 06:17 Europe/Berlin in both DST seasons; kill switch always runs."""

from datetime import UTC, datetime

import pytest
from demo_guard import GuardError, decide

SUMMER, WINTER = "17 4 * * *", "17 5 * * *"


def _at(month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


@pytest.mark.parametrize(
    ("schedule", "now", "run"),
    [
        (SUMMER, _at(7, 1, 4, 18), True),
        (WINTER, _at(7, 1, 5, 18), False),
        (WINTER, _at(11, 16, 5, 19), True),
        (SUMMER, _at(11, 16, 4, 19), False),
        # DST ends 2026-10-25 03:00 CEST: that morning 06:17 is CET
        (WINTER, _at(10, 25, 5, 17), True),
        (SUMMER, _at(10, 25, 4, 17), False),
        # DST starts 2026-03-29 02:00 CET: that morning 06:17 is CEST
        (SUMMER, _at(3, 29, 4, 17), True),
        (WINTER, _at(3, 29, 5, 17), False),
        # a delayed start still belongs to the cron that fired
        (SUMMER, _at(7, 1, 5, 40), True),
    ],
)
def test_only_the_cron_of_the_current_season_runs(
    schedule: str, now: datetime, *, run: bool
) -> None:
    assert decide("schedule", schedule, "deploy", now)[0] is run


@pytest.mark.parametrize("mode", ["deploy", "pin", "unpin"])
def test_dispatch_inside_the_night_window_is_refused(mode: str) -> None:
    run, note = decide("workflow_dispatch", "", mode, _at(12, 10, 23, 0))  # 00:00 CET
    assert run is False
    assert "night window" in note
    assert decide("workflow_dispatch", "", mode, _at(12, 10, 12, 0))[0] is True


@pytest.mark.parametrize("mode", ["disable", "enable"])
def test_the_kill_switch_runs_at_any_time(mode: str) -> None:
    assert decide("workflow_dispatch", "", mode, _at(12, 10, 23, 0))[0] is True


@pytest.mark.parametrize(
    ("event", "schedule", "mode", "now"),
    [
        ("push", "", "deploy", _at(7, 1, 4, 18)),
        ("schedule", "17 6 * * *", "deploy", _at(7, 1, 6, 18)),
        ("workflow_dispatch", "", "nuke", _at(7, 1, 12, 0)),
        ("schedule", SUMMER, "deploy", datetime(2026, 7, 1, 4, 18)),  # noqa: DTZ001 (naive on purpose)
    ],
)
def test_bad_input_is_an_error(event: str, schedule: str, mode: str, now: datetime) -> None:
    with pytest.raises(GuardError):
        decide(event, schedule, mode, now)
