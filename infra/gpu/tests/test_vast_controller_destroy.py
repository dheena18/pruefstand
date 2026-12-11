"""The controller: an unconfirmed destroy, a stop during the pull, the block clock (D1512)."""

from vast.controller_state import State
from vast.ready import StoppingError
from vast_world import QUEUE, World, make_ctl, ready, recreate_mid_block, st


def test_an_unconfirmed_destroy_never_creates_a_second_instance(world: World) -> None:
    # Opus repro: gone=False plus 4 job failures used to create 1002 while 1001 was forgotten
    ctl = ready(world)
    world.gone = False
    for _ in range(4):
        world.files.signal_job_failed()
    ctl.tick(180)
    assert st(ctl) is State.BREAKER
    assert len(world.created) == 1
    recorded = world.files.load_instance()
    assert recorded is not None
    assert recorded.instance_id == 1001
    assert world.files.secret.exists()
    assert world.forwarder_bearer() is None
    assert any("NOT confirmed" in a for a in world.alerts)
    world.files.request(2)
    ctl.tick(240)  # retried, still not gone: no new block, no create
    assert world.torn == [1001, 1001]
    assert len(world.created) == 1
    assert world.files.load_instance() is not None
    world.gone = True
    ctl.tick(300)
    assert world.torn == [1001, 1001, 1001]
    assert world.files.load_instance() is None
    assert not world.files.secret.exists()
    assert st(ctl) is State.BREAKER  # the owner resets; never a recreate on its own
    assert len(world.created) == 1


def test_an_unconfirmed_idle_teardown_keeps_the_record(world: World) -> None:
    ctl = ready(world)
    world.gone = False
    world.activity = None
    ctl.tick(120 + QUEUE.budget.idle_min * 60)
    assert st(ctl) is State.BREAKER
    assert world.files.load_instance() is not None
    assert world.files.secret.exists()


def test_an_unconfirmed_budget_stop_keeps_the_record(world: World) -> None:
    ctl = ready(world)
    world.gone = False
    planned = QUEUE.block(1).minutes * 60
    world.activity = 2 * planned
    ctl.tick(2 * planned)
    assert st(ctl) is State.BREAKER
    assert world.files.load_instance() is not None
    assert world.files.done() == frozenset()


def test_resume_retries_an_unconfirmed_destroy_until_gone(world: World) -> None:
    ready(world)
    world.gone = False
    fresh = make_ctl(world)  # a restarted service
    fresh.resume(0)
    assert st(fresh) is State.BREAKER
    assert world.files.load_instance() is not None
    assert world.files.secret.exists()
    world.gone = True
    fresh.tick(60)
    assert world.torn == [1001, 1001]
    assert world.files.load_instance() is None
    assert len(world.created) == 1


def test_a_service_stop_with_an_unconfirmed_destroy_keeps_the_record(world: World) -> None:
    ctl = ready(world)
    world.gone = False
    ctl.shutdown(500)
    assert world.files.load_instance() is not None  # the next start retries via resume
    assert world.files.secret.exists()


def test_a_stop_during_the_pull_neither_blacklists_nor_recreates(world: World) -> None:
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)
    assert st(ctl) is State.PULLING
    world.ready_errors = [StoppingError("stopping")]
    ctl.tick(120)
    assert st(ctl) is State.PULLING
    assert world.files.blacklist() == frozenset()
    assert world.torn == []
    assert len(world.created) == 1
    ctl.shutdown(130)
    assert world.torn == [1001]
    assert world.files.load_instance() is None


def test_the_overrun_clock_keeps_the_block_start_across_a_recreate(world: World) -> None:
    ctl = recreate_mid_block(world)  # block 1 started at 0, recreated at 180
    ctl.tick(240)
    ctl.tick(300)
    assert st(ctl) is State.READY
    planned = QUEUE.block(1).minutes * 60
    world.activity = 2 * planned
    ctl.tick(2 * planned)  # 2x since the block started, not since the recreate
    assert st(ctl) is State.IDLE
    assert any("2x" in a for a in world.alerts)
