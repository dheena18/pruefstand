"""The controller's heartbeat classes and the anonymous-access stop (owner, after block 1).

- 200: healthy, every count starts again.
- 502/503 (the instance's Ollama does not answer behind a working route): the restart ladder,
  restart Ollama first, then the existing ladder steps.
- no answer (0), 4xx and 52x (the route itself): after 3 in a row a tunnel stop, destroy without
  blacklisting (D1512).
- An instance that serves ``/api/version`` without a token is a template or host fault: BREAKER.
"""

import re

import pytest
from vast.controller_state import State
from vast.health import classify_beat
from vast.ready import AnonymousAccessError
from vast_world import World, make_ctl, ready, st

_HOSTISH = re.compile(r"[a-z0-9-]+\.[a-z]{2,}|\d+\.\d+\.\d+\.\d+", re.IGNORECASE)


@pytest.mark.parametrize(
    ("status", "kind"),
    [(200, "ok"), (502, "server"), (503, "server"), (0, "tunnel"), (400, "tunnel"),
     (401, "tunnel"), (403, "tunnel"), (404, "tunnel"), (429, "tunnel"), (499, "tunnel"),
     (520, "tunnel"), (521, "tunnel"), (522, "tunnel"), (524, "tunnel"), (526, "tunnel"),
     (530, "tunnel"), (500, "server"), (504, "server")],
)  # fmt: skip
def test_each_heartbeat_status_has_one_class(status: int, kind: str) -> None:
    assert classify_beat(status) == kind


@pytest.mark.parametrize("status", [502, 503])
def test_three_server_errors_restart_ollama_and_never_destroy(world: World, status: int) -> None:
    ctl = ready(world)
    world.beat_status = status
    for t in (180, 240, 300):
        ctl.tick(t)
    assert world.restarts == 1
    assert world.torn == []
    assert st(ctl) is State.READY
    assert world.files.blacklist() == frozenset()


def test_server_errors_that_persist_follow_the_ladder_to_a_recreate(world: World) -> None:
    ctl = ready(world)
    world.beat_status = 502
    for t in range(180, 180 + 6 * 60, 60):
        ctl.tick(t)
    assert world.restarts == 1  # the first strike restarts, the second recreates
    assert world.torn == [1001]
    assert len(world.created) == 2


def test_two_server_errors_then_a_200_do_nothing(world: World) -> None:
    ctl = ready(world)
    for t, status in ((180, 502), (240, 503), (300, 200), (360, 502), (420, 502)):
        world.beat_status = status
        ctl.tick(t)
    assert world.restarts == 0
    assert world.torn == []


@pytest.mark.parametrize("status", [0, 403, 404, 520, 530])
def test_three_tunnel_errors_destroy_without_blacklisting(world: World, status: int) -> None:
    ctl = ready(world)
    world.beat_status = status
    for t in (180, 240, 300):
        ctl.tick(t)
    assert st(ctl) is State.IDLE
    assert world.torn == [1001]
    assert world.restarts == 0
    assert world.files.blacklist() == frozenset()
    assert any(f"HTTP {status}" in a and "stage heartbeat" in a for a in world.alerts)


def test_mixed_classes_never_add_up(world: World) -> None:
    ctl = ready(world)
    for t, status in ((180, 502), (240, 530), (300, 502), (360, 530)):
        world.beat_status = status
        ctl.tick(t)
    assert world.restarts == 0
    assert world.torn == []


def test_an_anonymous_200_is_breaker_not_a_tunnel_stop(world: World) -> None:
    world.ready_errors = [AnonymousAccessError()]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.BREAKER
    assert world.torn == [1001]
    assert len(world.created) == 1
    assert world.forwarder_bearer() is None
    (alert,) = [a for a in world.alerts if "without a token" in a]
    assert "STOP" in alert
    assert "not blacklisted" not in alert
    assert not _HOSTISH.search(alert)
