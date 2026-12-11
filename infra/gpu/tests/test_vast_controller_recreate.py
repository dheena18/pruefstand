"""The controller: a recreate in the middle of a block, conditions (i)-(iii) of D1512."""

import pytest
from vast.controller_state import State
from vast.ready import DigestMismatchError
from vast_world import World, recreate_mid_block, st


def test_a_mid_block_recreate_is_never_ready_before_its_checks(world: World) -> None:
    # (i) during the recreate the state is never READY/RUNNING and the forwarder has no bearer
    ctl = recreate_mid_block(world)
    world.vast_status = "loading"
    seen = []
    for t in (240, 300):
        ctl.tick(t)
        seen.append(st(ctl))
        assert world.forwarder_bearer() is None
    assert seen == [State.BOOTING, State.BOOTING]
    assert any("recreate for active block 1" in a for a in world.alerts)
    world.vast_status = "running"
    ctl.tick(360)
    assert st(ctl) is State.PULLING
    assert world.forwarder_bearer() is None
    ctl.tick(420)
    assert st(ctl) is State.READY
    assert world.forwarder_bearer() == world.created[-1][1]["WEB_PASSWORD"]
    assert world.files.pending_request() is None  # tied to the active block, no new one


@pytest.mark.parametrize("model", ["generator", "embed"])
def test_a_digest_mismatch_after_a_recreate_is_a_breaker(world: World, model: str) -> None:
    # (ii) the new instance must serve the same digests (judge_serving is in the fingerprint)
    ctl = recreate_mid_block(world)
    world.ready_errors = [DigestMismatchError(f"{model}: digest differs from the catalogue pin")]
    ctl.tick(240)
    assert st(ctl) is State.PULLING
    ctl.tick(300)
    assert st(ctl) is State.BREAKER
    assert len(world.created) == 2  # no third instance
    assert any("STOP" in a and "digest" in a for a in world.alerts)
