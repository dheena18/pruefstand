"""PULLING waits for the instance to answer before the ready check (owner, block 1 attempt 2).

Vast reports ``running`` while Caddy, Ollama and cloudflared on the instance still start, so the
first bearer ``GET /api/version`` can get 0, 502, 503, 504 or 520-530. The controller probes every
15 s (4 probes per tick, a stop-aware pause between them) for up to 10 min after PULLING starts;
only 2 consecutive 200s go on to the ready check. 401/403 stop at once; a window without them is
the tunnel stop "ready:wait". Neither blacklists the host.
"""

import pytest
from vast.controller import (
    OKS_NEEDED,
    PROBE_EVERY_S,
    PROBES_PER_TICK,
    READY_BOUND_S,
    READY_WAIT_S,
    STARTING,
)
from vast.controller_state import State
from vast_world import World, make_ctl, st


def test_the_window_is_ten_minutes_of_probes_every_15_seconds() -> None:
    assert (READY_WAIT_S, PROBE_EVERY_S, PROBES_PER_TICK, OKS_NEEDED) == (600, 15, 4, 2)
    assert {0, 502, 503, 504, 520, 530} <= STARTING
    assert not {200, 401, 403} & STARTING


def test_start_up_answers_then_200_reach_ready(world: World) -> None:
    world.beats = [502, 502, 200, 200]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.READY
    assert world.probes == 4
    assert world.pauses == [15, 15, 15]
    assert world.torn == []


def test_a_flap_after_the_first_200_never_stops(world: World) -> None:
    world.beats = [200, 502, 200, 200]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.READY
    assert world.probes == 4
    assert world.torn == []


def test_one_200_alone_is_not_enough(world: World) -> None:
    world.beats = [503, 503, 503, 200, 502]
    calls: list[str] = []
    ctl = make_ctl(world)
    ctl.d.ready = calls.append
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert calls == []  # the 200 was the tick's last probe; the next one is still pending
    assert st(ctl) is State.PULLING
    ctl.tick(180)  # 502 resets the count, then 200, 200
    assert len(calls) == 1
    assert st(ctl) is State.READY


@pytest.mark.parametrize("status", [0, 502, 503, 504, 520, 525, 530])
def test_each_start_up_answer_is_retried(world: World, status: int) -> None:
    world.beats = [status] * 6 + [200]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120, 180):
        ctl.tick(t)
    assert st(ctl) is State.READY
    assert world.torn == []
    assert world.files.blacklist() == frozenset()


def test_no_200_within_the_window_is_a_tunnel_stop(world: World) -> None:
    world.beat_status = 502
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)  # PULLING since 60
    t = 120
    while t < 60 + READY_WAIT_S:
        ctl.tick(t)
        assert st(ctl) is State.PULLING, t
        t += 60
    ctl.tick(60 + READY_WAIT_S)
    assert st(ctl) is State.IDLE
    assert world.torn == [1001]
    assert world.files.load_instance() is None  # destroy confirmed
    assert world.files.blacklist() == frozenset()
    assert world.files.done() == frozenset()
    assert len(world.created) == 1
    (alert,) = [a for a in world.alerts if "ready:wait" in a]
    assert "HTTP 502" in alert
    assert "not blacklisted" in alert


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_bearer_stops_at_once(world: World, status: int) -> None:
    world.beats = [502, status]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.IDLE
    assert world.torn == [1001]
    assert world.files.blacklist() == frozenset()
    assert any(f"HTTP {status}" in a and "ready:auth" in a for a in world.alerts)


def test_a_sigterm_during_the_wait_aborts_and_shutdown_destroys(world: World) -> None:
    world.beat_status = 502
    world.stop_on_pause = True
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)
    ctl.tick(120)  # one probe, then the pause reports the stop
    assert world.probes == 1
    assert st(ctl) is State.PULLING
    assert world.torn == []
    ctl.shutdown(125)
    assert world.torn == [1001]
    assert world.files.load_instance() is None
    assert world.files.blacklist() == frozenset()


def test_the_ready_check_runs_only_after_a_200(world: World) -> None:
    world.beats = [503] * PROBES_PER_TICK
    calls: list[str] = []
    world.ready_errors = []
    ctl = make_ctl(world)
    real_ready = ctl.d.ready

    def counted(bearer: str) -> None:
        calls.append(bearer)
        real_ready(bearer)

    ctl.d.ready = counted
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert calls == []
    ctl.tick(180)
    assert len(calls) == 1
    assert st(ctl) is State.READY


def _stopped_at(world: World, beats: list[int]) -> int:
    """Tick at 60 s until the wait decides; return the decision tick (PULLING since 60)."""
    world.beats = list(beats)
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)
    t = 120
    while st(ctl) is State.PULLING:
        ctl.tick(t)
        assert t <= 60 + READY_BOUND_S + 60, f"still PULLING at {t}"
        t += 60
    return t - 60


@pytest.mark.parametrize(
    "pattern",
    [[502, 200], [200, 502], [503, 200, 504], [0, 200, 530], [200, 0, 0, 0]],
)
def test_no_beat_pattern_without_two_200s_outlives_the_bound(
    world: World, pattern: list[int]
) -> None:
    decided = _stopped_at(world, pattern * 200)
    assert decided - 60 <= READY_BOUND_S
    assert st_of(world) == "ready:wait"
    assert world.torn == [1001]
    assert world.files.load_instance() is None  # destroy confirmed
    assert world.files.blacklist() == frozenset()
    assert world.files.done() == frozenset()
    assert len(world.created) == 1  # no recreate, no BREAKER chain


def st_of(world: World) -> str:
    (alert,) = [a for a in world.alerts if "tunnel route answered" in a]
    return "ready:wait" if "stage ready:wait" in alert else alert


def test_the_bound_holds_with_165_second_ticks(world: World) -> None:
    world.beats = [502, 200] * 400
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)  # PULLING since 60
    t = 60
    while st(ctl) is State.PULLING:
        t += 165 + 60  # worst tick plus the loop's wait
        ctl.tick(t)
    assert t - 60 <= READY_BOUND_S + 225
    assert world.files.blacklist() == frozenset()
    assert world.torn == [1001]


def test_a_healthy_instance_late_in_the_window_still_gets_ready(world: World) -> None:
    world.beat_status = 502
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)
    for t in range(120, 60 + READY_WAIT_S, 60):
        ctl.tick(t)
    world.beats = [502, 502, 502, 200]  # the first 200 is a tick's last probe, at 10 min
    world.beat_status = 200
    ctl.tick(60 + READY_WAIT_S)
    assert st(ctl) is State.PULLING  # one pending 200: the grace tick, once
    ctl.tick(60 + READY_WAIT_S + 60)
    assert st(ctl) is State.READY
    assert world.torn == []


def test_a_clean_start_reaches_ready_at_once(world: World) -> None:
    world.beats = [200, 200]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.READY
    assert world.probes == 2


def test_entering_pulling_resets_the_count(world: World) -> None:
    ctl = make_ctl(world)
    ctl.oks = 1  # left over from an earlier instance
    world.beats = [200, 502, 502, 502]
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.PULLING
