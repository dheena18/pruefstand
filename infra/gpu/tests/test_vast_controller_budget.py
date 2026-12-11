"""The controller: create, budget guards, gpu.lock, teardown, stop and start (D1511, D1512)."""

from vast.block_guard import BUDGET_EVERY_S
from vast.controller_state import State
from vast.vast_api import VastApiError
from vast_world import QUEUE, World, make_ctl, offer, ready, st


def test_a_failed_create_leaves_no_secret(world: World) -> None:
    world.create_error = VastApiError("create refused")
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert st(ctl) is State.IDLE
    assert not world.files.secret.exists()
    assert any("not created" in a for a in world.alerts)


def test_the_bake_off_block_is_costed_with_its_own_pull_size(world: World) -> None:
    # block 1 pulls 66 GB; at 0.02 USD/GB that is 1.32 USD of bandwidth on top of the hourly price
    world.offers = [{**offer(1, 11, 0.5), "inet_down_cost": 0.02}]
    world.balance = 3.6 + 0.5 * 165 / 60 + 1.0  # floor + hours, but less than the 66 GB pull
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert world.created == []
    assert any("below the floor" in a for a in world.alerts)


def test_the_floor_reached_mid_block_destroys_without_marking_done(world: World) -> None:
    ctl = ready(world)
    world.activity = 120 + BUDGET_EVERY_S  # busy enough that idle never ends the block
    world.balance = 3.5  # EUR 2.92 < 3.00
    ctl.tick(120 + BUDGET_EVERY_S)
    assert st(ctl) is State.IDLE
    assert world.torn == [1001]
    assert world.files.done() == frozenset()
    assert any("floor" in a and "mid-block" in a for a in world.alerts)
    assert len(world.created) == 1  # no recreate


def test_an_overrunning_block_warns_then_stops(world: World) -> None:
    ctl = ready(world)
    planned = QUEUE.block(1).minutes * 60
    world.activity = 1.3 * planned
    ctl.tick(1.3 * planned)
    assert st(ctl) is State.READY
    assert sum("overrun" in a for a in world.alerts) == 1
    world.activity = 1.5 * planned
    ctl.tick(1.5 * planned)
    assert sum("overrun" in a for a in world.alerts) == 1  # warned once
    world.activity = 2 * planned
    ctl.tick(2 * planned)
    assert st(ctl) is State.IDLE
    assert world.files.done() == frozenset()
    assert any("2x" in a for a in world.alerts)


def test_a_held_gpu_lock_creates_nothing_and_keeps_the_request(world: World) -> None:
    world.lock_free = False  # a VM CPU judge session holds gpu.lock
    ctl = make_ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)
    assert st(ctl) is State.IDLE
    assert world.created == []
    assert world.queries == []  # not even an offer search
    assert sum("gpu.lock busy" in a for a in world.alerts) == 1  # once per waiting request
    world.lock_free = True
    ctl.tick(120)
    assert st(ctl) is State.CREATING
    assert len(world.created) == 1


def test_the_secret_stays_until_the_destroy_is_confirmed(world: World) -> None:
    ctl = ready(world)
    world.gone = False
    world.activity = None
    ctl.tick(120 + 10 * 60)  # idle teardown, destroy not confirmed
    assert world.files.secret.exists()
    assert any("NOT confirmed" in a for a in world.alerts)


def test_a_service_stop_destroys_the_running_instance(world: World) -> None:
    ctl = ready(world)
    ctl.shutdown(500)
    assert world.torn == [1001]
    assert st(ctl) is State.IDLE
    assert not world.files.secret.exists()
    assert world.files.load_instance() is None


def test_an_instance_from_an_earlier_run_is_destroyed_at_start(world: World) -> None:
    ready(world)
    fresh = make_ctl(world)  # a restarted service
    fresh.resume(0)
    assert world.torn == [1001]
    assert world.files.load_instance() is None
    assert st(fresh) is State.IDLE
