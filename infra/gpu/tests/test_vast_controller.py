"""The controller state machine end to end with recorded side effects (D1512, D1514)."""

import os
from pathlib import Path
from typing import Any

import pytest
from vast.block_guard import BUDGET_EVERY_S
from vast.budget import load_queue
from vast.connectors import Verdict
from vast.controller import BOOT_TIMEOUT_S, Controller
from vast.controller_deps import Deps
from vast.controller_files import Files
from vast.controller_state import State
from vast.ready import DigestMismatchError, JudgeDigestError, ReadyError
from vast.vast_api import Endpoints, VastApiError

QUEUE = load_queue(Path(__file__).resolve().parents[1] / "vast" / "queue.yaml")
TEMPLATE = "0123456789abcdef0123456789abcdef"
EP = Endpoints(public_ip="192.0.2.5", ssh_host="ssh.example.test", ssh_port=4022)


def _offer(i: int, machine: int, price: float) -> dict[str, Any]:
    return {
        "id": i, "machine_id": machine, "dph_total": price, "inet_down_cost": 0.0, "num_gpus": 2,
        "gpu_name": "RTX 3090", "geolocation": "Ireland, IE", "inet_down": 1500.0, "inet_up": 800.0,
        "reliability2": 0.99,
    }  # fmt: skip


class World:
    """A scripted Vast account plus every other side effect."""

    def __init__(self, tmp: Path) -> None:
        self.files = Files(tmp / "gpu")
        self.balance = 20.0
        self.offers = [_offer(1, 11, 0.5), _offer(2, 12, 0.6)]
        self.vast_status = "running"
        self.created: list[tuple[int, dict[str, str]]] = []
        self.ready_errors: list[Exception] = []
        self.verdicts: list[Verdict] = []
        self.alerts: list[str] = []
        self.torn: list[int] = []
        self.restarts = 0
        self.beat_ok = True
        self.bearer: str | None = None
        self.activity: float | None = None
        self.create_error: Exception | None = None
        self.lock_free = True
        self.gone = True
        self.queries: list[dict[str, object]] = []

    def balance_usd(self) -> float:
        return self.balance

    def forwarder_bearer(self) -> str | None:
        return self.bearer

    def search(self, query: dict[str, object]) -> list[dict[str, object]]:
        self.queries.append(query)
        return list(self.offers)

    def create(self, offer_id: int, *, template_id: str, disk_gb: int, env: dict[str, str]) -> int:
        if self.create_error is not None:
            raise self.create_error
        self.created.append((offer_id, env))
        return 1000 + len(self.created)

    def status(self, instance_id: int) -> str | None:
        return self.vast_status

    def endpoints(self, instance_id: int) -> Endpoints | None:
        return EP

    def ready(self, bearer: str) -> None:
        if self.ready_errors:
            raise self.ready_errors.pop(0)

    def deps(self) -> Deps:
        api: Any = self
        return Deps(
            api=api, template_id=TEMPLATE, ready=self.ready,
            connectors=lambda ip: self.verdicts.pop(0) if self.verdicts else Verdict.OK,
            heartbeat=lambda b: self.beat_ok, teardown=self._teardown,
            restart_ollama=lambda ep: setattr(self, "restarts", self.restarts + 1),
            gpu_mem=lambda ep: None, alert=self.alerts.append,
            set_bearer=lambda b: setattr(self, "bearer", b), last_activity=lambda: self.activity,
            lock_free=lambda: self.lock_free,
        )  # fmt: skip

    def _teardown(self, instance_id: int, ep: Endpoints | None) -> bool:
        self.torn.append(instance_id)
        return self.gone


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _st(ctl: Controller) -> State:
    return ctl.state  # a call, so mypy does not narrow the state across ticks


def _ctl(world: World) -> Controller:
    return Controller(world.deps(), QUEUE, world.files)


def test_a_block_runs_from_request_to_destroy(world: World) -> None:
    ctl = _ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert _st(ctl) is State.CREATING
    ((offer, env),) = world.created
    assert offer == 1  # cheapest
    secret = world.files.secret
    assert secret == world.files.root / "secret" / "instance-secret.json"
    assert secret.stat().st_mode & 0o777 == 0o600
    assert secret.parent.stat().st_mode & 0o777 == 0o700
    assert env["WEB_PASSWORD"] in secret.read_text("utf-8")
    ctl.tick(60)
    assert _st(ctl) is State.PULLING
    ctl.tick(120)
    assert _st(ctl) is State.READY
    assert world.bearer == env["WEB_PASSWORD"]
    ctl.tick(120 + 9 * 60)
    assert _st(ctl) is State.READY  # 9 idle minutes
    ctl.tick(120 + 10 * 60)
    assert _st(ctl) is State.IDLE
    assert world.torn == [1001]
    assert not secret.exists()
    assert world.forwarder_bearer() is None
    assert world.files.done() == {1}


def test_a_running_job_or_recent_call_keeps_the_instance(world: World, tmp_path: Path) -> None:
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    lease = world.files.path("leases")
    lease.mkdir()
    (lease / str(os.getpid())).touch()
    ctl.tick(120 + 30 * 60)
    assert _st(ctl) is State.RUNNING
    (lease / str(os.getpid())).unlink()
    world.activity = 120 + 30 * 60
    ctl.tick(120 + 35 * 60)
    assert _st(ctl) is State.READY


def test_below_the_floor_nothing_is_created(world: World) -> None:
    world.balance = 4.0
    ctl = _ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert _st(ctl) is State.IDLE
    assert world.created == []
    assert "floor" in world.alerts[-1]


def test_block_3_is_refused_without_approval(world: World) -> None:
    ctl = _ctl(world)
    world.files.request(3)
    ctl.tick(0)
    assert world.created == []
    assert "not runnable" in world.alerts[-1]


def test_boot_timeout_blacklists_and_recreates_then_breaks(world: World) -> None:
    world.vast_status = "loading"
    ctl = _ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)
    assert _st(ctl) is State.BOOTING
    ctl.tick(BOOT_TIMEOUT_S + 61)
    assert world.files.blacklist() == {11}
    assert [o for o, _ in world.created] == [1, 2]  # recreated on the next offer
    ctl.tick(2 * BOOT_TIMEOUT_S + 200)
    assert _st(ctl) is State.BREAKER
    assert world.files.blacklist() == {11, 12}
    assert any("BREAKER" in a for a in world.alerts)


def test_a_judge_digest_stop_never_recreates(world: World) -> None:
    world.ready_errors = [JudgeDigestError("STOP: judge digest differs")]
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert _st(ctl) is State.BREAKER
    assert len(world.created) == 1
    assert world.torn == [1001]


def test_a_failed_ready_check_recreates_elsewhere(world: World) -> None:
    world.ready_errors = [ReadyError("not loaded: bge-m3")]
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert _st(ctl) is State.CREATING
    assert [o for o, _ in world.created] == [1, 2]
    assert world.created[0][1] != world.created[1][1]  # a fresh password per instance


def test_a_rogue_connector_destroys_and_asks_for_rotation(world: World) -> None:
    world.verdicts = [Verdict.MISMATCH]
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert _st(ctl) is State.BREAKER
    assert any("rotate tunnel token" in a for a in world.alerts)
    assert "192.0.2.5" not in " ".join(world.alerts)


def test_one_cf_api_failure_holds_two_destroy(world: World) -> None:
    world.verdicts = [Verdict.API_ERROR, Verdict.OK]
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert _st(ctl) is State.DRAINING
    assert world.bearer is None
    ctl.tick(180)
    assert _st(ctl) is State.READY
    world.verdicts = [Verdict.API_ERROR, Verdict.API_ERROR]
    ctl.tick(180 + 10 * 60)
    assert _st(ctl) is State.DRAINING
    ctl.tick(240 + 10 * 60)
    assert _st(ctl) is State.BREAKER
    assert world.torn == [1001]


def test_job_failures_climb_the_ladder(world: World) -> None:
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    for _ in range(3):
        world.files.signal_job_failed()
    ctl.tick(180)
    assert world.restarts == 1
    assert _st(ctl) is State.READY
    world.files.signal_job_failed()
    ctl.tick(240)
    assert world.files.blacklist() == {11}
    assert _st(ctl) is State.CREATING


def test_three_missed_heartbeats_count_as_one_failure(world: World) -> None:
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    world.beat_ok = False
    for t in (180, 240, 300, 360, 420, 480, 540, 600, 660):
        ctl.tick(t)
    assert world.restarts == 1  # failures 1, 2 = retry; 3 = restart


def _ready(world: World, block: int = 1) -> Controller:
    ctl = _ctl(world)
    world.files.request(block)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert _st(ctl) is State.READY
    return ctl


def test_a_failed_create_leaves_no_secret(world: World) -> None:
    world.create_error = VastApiError("create refused")
    ctl = _ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert _st(ctl) is State.IDLE
    assert not world.files.secret.exists()
    assert any("not created" in a for a in world.alerts)


def test_the_bake_off_block_is_costed_with_its_own_pull_size(world: World) -> None:
    # block 1 pulls 66 GB; at 0.02 USD/GB that is 1.32 USD of bandwidth on top of the hourly price
    world.offers = [{**_offer(1, 11, 0.5), "inet_down_cost": 0.02}]
    world.balance = 3.6 + 0.5 * 165 / 60 + 1.0  # floor + hours, but less than the 66 GB pull
    ctl = _ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert world.created == []
    assert any("below the floor" in a for a in world.alerts)


def test_the_floor_reached_mid_block_destroys_without_marking_done(world: World) -> None:
    ctl = _ready(world)
    world.activity = 120 + BUDGET_EVERY_S  # busy enough that idle never ends the block
    world.balance = 3.5  # EUR 2.92 < 3.00
    ctl.tick(120 + BUDGET_EVERY_S)
    assert _st(ctl) is State.IDLE
    assert world.torn == [1001]
    assert world.files.done() == frozenset()
    assert any("floor" in a and "mid-block" in a for a in world.alerts)
    assert len(world.created) == 1  # no recreate


def test_an_overrunning_block_warns_then_stops(world: World) -> None:
    ctl = _ready(world)
    planned = QUEUE.block(1).minutes * 60
    world.activity = 1.3 * planned
    ctl.tick(1.3 * planned)
    assert _st(ctl) is State.READY
    assert sum("overrun" in a for a in world.alerts) == 1
    world.activity = 1.5 * planned
    ctl.tick(1.5 * planned)
    assert sum("overrun" in a for a in world.alerts) == 1  # warned once
    world.activity = 2 * planned
    ctl.tick(2 * planned)
    assert _st(ctl) is State.IDLE
    assert world.files.done() == frozenset()
    assert any("2x" in a for a in world.alerts)


def test_a_held_gpu_lock_creates_nothing_and_keeps_the_request(world: World) -> None:
    world.lock_free = False  # a VM CPU judge session holds gpu.lock
    ctl = _ctl(world)
    world.files.request(1)
    ctl.tick(0)
    ctl.tick(60)
    assert _st(ctl) is State.IDLE
    assert world.created == []
    assert world.queries == []  # not even an offer search
    assert sum("gpu.lock busy" in a for a in world.alerts) == 1  # once per waiting request
    world.lock_free = True
    ctl.tick(120)
    assert _st(ctl) is State.CREATING
    assert len(world.created) == 1


def test_the_secret_stays_until_the_destroy_is_confirmed(world: World) -> None:
    ctl = _ready(world)
    world.gone = False
    world.activity = None
    ctl.tick(120 + 10 * 60)  # idle teardown, destroy not confirmed
    assert world.files.secret.exists()
    assert any("NOT confirmed" in a for a in world.alerts)


def _recreate_mid_block(world: World) -> Controller:
    ctl = _ready(world)
    for _ in range(4):  # 3 -> restart Ollama, the 4th -> recreate on another host
        world.files.signal_job_failed()
    ctl.tick(180)
    assert world.files.blacklist() == {11}
    assert _st(ctl) is State.CREATING
    assert world.forwarder_bearer() is None
    return ctl


def test_a_mid_block_recreate_is_never_ready_before_its_checks(world: World) -> None:
    # (i) during the recreate the state is never READY/RUNNING and the forwarder has no bearer
    ctl = _recreate_mid_block(world)
    world.vast_status = "loading"
    seen = []
    for t in (240, 300):
        ctl.tick(t)
        seen.append(_st(ctl))
        assert world.forwarder_bearer() is None
    assert seen == [State.BOOTING, State.BOOTING]
    assert any("recreate for active block 1" in a for a in world.alerts)
    world.vast_status = "running"
    ctl.tick(360)
    assert _st(ctl) is State.PULLING
    assert world.forwarder_bearer() is None
    ctl.tick(420)
    assert _st(ctl) is State.READY
    assert world.forwarder_bearer() == world.created[-1][1]["WEB_PASSWORD"]
    assert world.files.pending_request() is None  # tied to the active block, no new one


@pytest.mark.parametrize("model", ["generator", "embed"])
def test_a_digest_mismatch_after_a_recreate_is_a_breaker(world: World, model: str) -> None:
    # (ii) the new instance must serve the same digests (judge_serving is in the fingerprint)
    ctl = _recreate_mid_block(world)
    world.ready_errors = [DigestMismatchError(f"{model}: digest differs from the catalogue pin")]
    ctl.tick(240)
    assert _st(ctl) is State.PULLING
    ctl.tick(300)
    assert _st(ctl) is State.BREAKER
    assert len(world.created) == 2  # no third instance
    assert any("STOP" in a and "digest" in a for a in world.alerts)


def test_a_service_stop_destroys_the_running_instance(world: World) -> None:
    ctl = _ready(world)
    ctl.shutdown(500)
    assert world.torn == [1001]
    assert _st(ctl) is State.IDLE
    assert not world.files.secret.exists()
    assert world.files.load_instance() is None


def test_an_instance_from_an_earlier_run_is_destroyed_at_start(world: World) -> None:
    _ready(world)
    fresh = _ctl(world)  # a restarted service
    fresh.resume(0)
    assert world.torn == [1001]
    assert world.files.load_instance() is None
    assert _st(fresh) is State.IDLE
