"""The controller runs the free pre-checks before any create and again before READY."""

import re

import pytest
from vast.controller_state import State
from vast_world import World, make_ctl, st

_HOSTISH = re.compile(r"[a-z0-9-]+\.[a-z]{2,}|\d+\.\d+\.\d+\.\d+", re.IGNORECASE)


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        (lambda w: setattr(w, "ingress_reason", "wrong-service"), "wrong-service"),
        (lambda w: setattr(w, "ingress_reason", "extra-rule"), "extra-rule"),
        (lambda w: setattr(w, "ingress_reason", "cf-api-error"), "cf-api-error"),
        (lambda w: w.account_env.add("WEB_PASSWORD"), "account-web-password"),
        (lambda w: setattr(w, "account_env_error", True), "vast-env-unreadable"),
    ],
)
def test_a_failed_precheck_creates_nothing(world: World, setup: object, reason: str) -> None:
    setup(world)  # type: ignore[operator]  # the parametrized world change
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert st(ctl) is State.IDLE
    assert world.created == []
    assert world.queries == []  # not even an offer search
    assert not world.files.secret.exists()
    assert world.files.pending_request() is None  # the request is consumed: ask again
    assert world.files.blacklist() == frozenset()
    assert world.files.done() == frozenset()
    (alert,) = world.alerts
    assert f"stage request: {reason}" in alert
    assert not _HOSTISH.search(alert)


def test_a_route_changed_while_pulling_stops_before_ready(world: World) -> None:
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)
    world.ingress_reason = "wrong-service"
    ctl.tick(120)
    assert st(ctl) is State.IDLE
    assert world.torn == [1001]
    assert world.files.load_instance() is None
    assert world.files.blacklist() == frozenset()
    assert world.files.done() == frozenset()
    assert world.forwarder_bearer() is None
    (alert,) = [a for a in world.alerts if "pre-check" in a]
    assert "stage ready: wrong-service" in alert
    assert not _HOSTISH.search(alert)


def test_passing_prechecks_change_nothing(world: World) -> None:
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.READY
    assert world.ingress_calls == 2  # request time and ready time
