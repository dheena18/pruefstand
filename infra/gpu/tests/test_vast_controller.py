"""The controller state machine: the main flow, the ladder and the connector guard (D1512)."""

import os
from pathlib import Path

from vast.connectors import Verdict
from vast.controller import BOOT_TIMEOUT_S
from vast.controller_state import State
from vast.ready import JudgeDigestError, ReadyError
from vast_world import World, make_ctl, st


def test_a_block_runs_from_request_to_destroy(world: World) -> None:
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert st(ctl) is State.CREATING
    ((offer, env),) = world.created
    assert offer == 1  # cheapest
    secret = world.files.secret
    assert secret == world.files.root / "secret" / "instance-secret.json"
    assert secret.stat().st_mode & 0o777 == 0o600
    assert secret.parent.stat().st_mode & 0o777 == 0o700
    assert env["WEB_PASSWORD"] in secret.read_text("utf-8")
    ctl.tick(60)
    assert st(ctl) is State.PULLING
    ctl.tick(120)
    assert st(ctl) is State.READY
    assert world.bearer == env["WEB_PASSWORD"]
    ctl.tick(120 + 9 * 60)
    assert st(ctl) is State.READY  # 9 idle minutes
    ctl.tick(120 + 10 * 60)
    assert st(ctl) is State.IDLE
    assert world.torn == [1001]
    assert not secret.exists()
    assert world.forwarder_bearer() is None
    assert world.files.done() == {1}


def test_a_running_job_or_recent_call_keeps_the_instance(world: World, tmp_path: Path) -> None:
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    lease = world.files.path("leases")
    lease.mkdir()
    (lease / str(os.getpid())).touch()
    ctl.tick(120 + 30 * 60)
    assert st(ctl) is State.RUNNING
    (lease / str(os.getpid())).unlink()
    world.activity = 120 + 30 * 60
    ctl.tick(120 + 35 * 60)
    assert st(ctl) is State.READY


def test_below_the_floor_nothing_is_created(world: World) -> None:
    world.balance = 4.0
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert st(ctl) is State.IDLE
    assert world.created == []
    assert "floor" in world.alerts[-1]


def test_block_3_is_refused_without_approval(world: World) -> None:
    ctl = make_ctl(world)
    world.files.request(3)
    ctl.tick(0)
    assert world.created == []
    assert "not runnable" in world.alerts[-1]


def test_boot_timeout_blacklists_and_recreates_then_breaks(world: World) -> None:
    world.vast_status = "loading"
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)
    assert st(ctl) is State.BOOTING
    ctl.tick(BOOT_TIMEOUT_S + 61)
    assert world.files.blacklist() == {11}
    assert [o for o, _ in world.created] == [1, 2]  # recreated on the next offer
    ctl.tick(2 * BOOT_TIMEOUT_S + 200)
    assert st(ctl) is State.BREAKER
    assert world.files.blacklist() == {11, 12}
    assert any("BREAKER" in a for a in world.alerts)


def test_a_judge_digest_stop_never_recreates(world: World) -> None:
    world.ready_errors = [JudgeDigestError("STOP: judge digest differs")]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.BREAKER
    assert len(world.created) == 1
    assert world.torn == [1001]


def test_a_failed_ready_check_recreates_elsewhere(world: World) -> None:
    world.ready_errors = [ReadyError("not loaded: bge-m3")]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.CREATING
    assert [o for o, _ in world.created] == [1, 2]
    assert world.created[0][1] != world.created[1][1]  # a fresh password per instance


def test_a_rogue_connector_destroys_and_asks_for_rotation(world: World) -> None:
    world.verdicts = [Verdict.MISMATCH]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.BREAKER
    assert any("rotate tunnel token" in a for a in world.alerts)
    assert "192.0.2.5" not in " ".join(world.alerts)


def test_one_cf_api_failure_holds_two_destroy(world: World) -> None:
    world.verdicts = [Verdict.API_ERROR, Verdict.OK]
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert st(ctl) is State.DRAINING
    assert world.bearer is None
    ctl.tick(180)
    assert st(ctl) is State.READY
    world.verdicts = [Verdict.API_ERROR, Verdict.API_ERROR]
    ctl.tick(180 + 10 * 60)
    assert st(ctl) is State.DRAINING
    ctl.tick(240 + 10 * 60)
    assert st(ctl) is State.BREAKER
    assert world.torn == [1001]


def test_job_failures_climb_the_ladder(world: World) -> None:
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    for _ in range(3):
        world.files.signal_job_failed()
    ctl.tick(180)
    assert world.restarts == 1
    assert st(ctl) is State.READY
    world.files.signal_job_failed()
    ctl.tick(240)
    assert world.files.blacklist() == {11}
    assert st(ctl) is State.CREATING


def test_three_missed_heartbeats_count_as_one_failure(world: World) -> None:
    ctl = make_ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    world.beat_ok = False
    for t in (180, 240, 300, 360, 420, 480, 540, 600, 660):
        ctl.tick(t)
    assert world.restarts == 1  # failures 1, 2 = retry; 3 = restart
