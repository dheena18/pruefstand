"""The controller: HTTP errors on the tunnel route stop without blacklisting (owner, block 1).

Instance 1 of block 1 was healthy, but Cloudflare answered 403 to urllib's agent. The controller
blacklisted the host, the recreate timed out and two failed recreates ended in BREAKER. Now an
HTTP or auth error on the tunnel route destroys the instance, never blacklists the host, never
counts toward the recreate chain and alerts with the stage and the status code only.
"""

from vast.controller import BOOT_TIMEOUT_S
from vast.controller_state import State
from vast.ready import TunnelHttpError
from vast_world import World, make_ctl, ready, st


def test_a_refused_bearer_destroys_without_blacklisting(world: World) -> None:
    world.ready_errors = [TunnelHttpError("ready:auth", 403)]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.IDLE
    assert world.torn == [1001]
    assert world.files.blacklist() == frozenset()
    assert len(world.created) == 1  # no recreate
    assert world.files.load_instance() is None
    assert not world.files.secret.exists()
    assert world.files.done() == frozenset()
    (alert,) = [a for a in world.alerts if "HTTP 403" in a]
    assert "ready:auth" in alert
    assert "not blacklisted" in alert
    assert world.forwarder_bearer() is None


def test_a_tunnel_stop_never_feeds_the_breaker_chain(world: World) -> None:
    ctl = make_ctl(world)
    for round_, t0 in enumerate((0, 600, 1200)):
        world.ready_errors = [TunnelHttpError("ready:auth", 403)]
        world.files.request(1)
        for t in (t0, t0 + 60, t0 + 120):
            ctl.tick(t)
        assert st(ctl) is State.IDLE, round_
    assert len(world.created) == 3  # each a fresh owner request, never BREAKER
    assert ctl.ladder.open is False
    assert world.files.blacklist() == frozenset()


def test_an_unconfirmed_destroy_after_a_tunnel_error_keeps_the_record(world: World) -> None:
    world.ready_errors = [TunnelHttpError("ready:auth", 403)]
    world.gone = False
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.BREAKER
    assert world.files.load_instance() is not None
    assert world.files.secret.exists()
    world.gone = True
    ctl.tick(180)
    assert world.files.load_instance() is None
    assert len(world.created) == 1


def test_three_failed_heartbeats_stop_without_blacklisting(world: World) -> None:
    ctl = ready(world)
    world.beat_status = 530
    for t in (180, 240, 300):
        ctl.tick(t)
    assert st(ctl) is State.IDLE
    assert world.torn == [1001]
    assert world.files.blacklist() == frozenset()
    assert world.restarts == 0
    assert len(world.created) == 1
    assert any("stage heartbeat" in a and "HTTP 530" in a for a in world.alerts)


def test_one_good_heartbeat_resets_the_count(world: World) -> None:
    ctl = ready(world)
    for t, status in ((180, 0), (240, 0), (300, 200), (360, 0), (420, 0)):
        world.beat_status = status
        ctl.tick(t)
    assert st(ctl) is State.READY
    assert world.torn == []


def test_the_boot_timeout_is_25_minutes_and_still_blacklists(world: World) -> None:
    assert BOOT_TIMEOUT_S == 25 * 60
    world.vast_status = "loading"
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)
    ctl.tick(60 + 20 * 60)  # 20 min: the old limit, now still booting
    assert st(ctl) is State.BOOTING
    assert world.files.blacklist() == frozenset()
    ctl.tick(60 + BOOT_TIMEOUT_S + 1)
    assert world.files.blacklist() == {11}
