"""The controller state machine end to end with recorded side effects (D1512, D1514)."""

from pathlib import Path
from typing import Any

import pytest
from vast.budget import load_queue
from vast.connectors import Verdict
from vast.controller import BOOT_TIMEOUT_S, Controller, Deps
from vast.controller_files import Files
from vast.controller_state import State
from vast.ready import JudgeDigestStop, ReadyError
from vast.vast_api import Endpoints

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

    def balance_usd(self) -> float:
        return self.balance

    def search(self, query: dict[str, object]) -> list[dict[str, object]]:
        return list(self.offers)

    def create(self, offer_id: int, *, template_id: str, disk_gb: int, env: dict[str, str]) -> int:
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
        )  # fmt: skip

    def _teardown(self, instance_id: int, ep: Endpoints | None) -> bool:
        self.torn.append(instance_id)
        return True


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _ctl(world: World) -> Controller:
    return Controller(world.deps(), QUEUE, world.files)


def test_a_block_runs_from_request_to_destroy(world: World) -> None:
    ctl = _ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert ctl.state is State.CREATING
    ((offer, env),) = world.created
    assert offer == 1  # cheapest
    secret = world.files.path("instance-secret.json")
    assert secret.exists()
    assert env["WEB_PASSWORD"] in secret.read_text("utf-8")
    ctl.tick(60)
    assert ctl.state is State.PULLING
    ctl.tick(120)
    assert ctl.state is State.READY
    assert world.bearer == env["WEB_PASSWORD"]
    ctl.tick(120 + 9 * 60)
    assert ctl.state is State.READY  # 9 idle minutes
    ctl.tick(120 + 10 * 60)
    assert ctl.state is State.IDLE
    assert world.torn == [1001]
    assert not secret.exists()
    assert world.bearer is None
    assert world.files.done() == {1}


def test_a_running_job_or_recent_call_keeps_the_instance(world: World, tmp_path: Path) -> None:
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    lease = world.files.path("leases")
    lease.mkdir()
    import os

    (lease / str(os.getpid())).touch()
    ctl.tick(120 + 30 * 60)
    assert ctl.state is State.RUNNING
    (lease / str(os.getpid())).unlink()
    world.activity = 120 + 30 * 60
    ctl.tick(120 + 35 * 60)
    assert ctl.state is State.READY


def test_below_the_floor_nothing_is_created(world: World) -> None:
    world.balance = 4.0
    ctl = _ctl(world)
    world.files.request(1)
    ctl.tick(0)
    assert ctl.state is State.IDLE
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
    assert ctl.state is State.BOOTING
    ctl.tick(BOOT_TIMEOUT_S + 61)
    assert world.files.blacklist() == {11}
    assert [o for o, _ in world.created] == [1, 2]  # recreated on the next offer
    ctl.tick(2 * BOOT_TIMEOUT_S + 200)
    assert ctl.state is State.BREAKER
    assert world.files.blacklist() == {11, 12}
    assert any("BREAKER" in a for a in world.alerts)


def test_a_judge_digest_stop_never_recreates(world: World) -> None:
    world.ready_errors = [JudgeDigestStop("STOP: judge digest differs")]
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert ctl.state is State.BREAKER
    assert len(world.created) == 1
    assert world.torn == [1001]


def test_a_failed_ready_check_recreates_elsewhere(world: World) -> None:
    world.ready_errors = [ReadyError("not loaded: bge-m3")]
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert ctl.state is State.CREATING
    assert [o for o, _ in world.created] == [1, 2]
    assert world.created[0][1] != world.created[1][1]  # a fresh password per instance


def test_a_rogue_connector_destroys_and_asks_for_rotation(world: World) -> None:
    world.verdicts = [Verdict.MISMATCH]
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert ctl.state is State.BREAKER
    assert any("rotate tunnel token" in a for a in world.alerts)
    assert "192.0.2.5" not in " ".join(world.alerts)


def test_one_cf_api_failure_holds_two_destroy(world: World) -> None:
    world.verdicts = [Verdict.API_ERROR, Verdict.OK]
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    assert ctl.state is State.DRAINING
    assert world.bearer is None
    ctl.tick(180)
    assert ctl.state is State.READY
    world.verdicts = [Verdict.API_ERROR, Verdict.API_ERROR]
    ctl.tick(180 + 10 * 60)
    assert ctl.state is State.DRAINING
    ctl.tick(240 + 10 * 60)
    assert ctl.state is State.BREAKER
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
    assert ctl.state is State.READY
    world.files.signal_job_failed()
    ctl.tick(240)
    assert world.files.blacklist() == {11}
    assert ctl.state is State.CREATING


def test_three_missed_heartbeats_count_as_one_failure(world: World) -> None:
    ctl = _ctl(world)
    world.files.request(1)
    for t in (0, 60, 120):
        ctl.tick(t)
    world.beat_ok = False
    for t in (180, 240, 300, 360, 420, 480, 540, 600, 660):
        ctl.tick(t)
    assert world.restarts == 1  # failures 1, 2 = retry; 3 = restart
