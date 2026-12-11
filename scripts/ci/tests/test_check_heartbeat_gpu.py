"""check_heartbeat with the on-demand GPU (D1521): offline GPU and deliberate nightly skips."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from ci.check_heartbeat import Action, evaluate

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)


def _ago(**delta: float) -> str:
    return (NOW - timedelta(**delta)).isoformat()


def _hb(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ts": _ago(minutes=30),
        **dict.fromkeys(("tunnel_ok", "ollama_gpu0_ok", "ollama_gpu1_ok", "data_root_ok"), "true"),
        "laptop_backup_age_days": "3",
        "last_nightly_result": "success",
        "last_nightly_status": "ok",
        "last_nightly_at": _ago(hours=10),
        "maintenance": "false",
    }
    return {**base, **changes}


def _ops(actions: list[Action]) -> dict[str, str]:
    return {a.label: a.op for a in actions}


# D1521: the GPU is on demand; an offline GPU or a deliberately disabled nightly is no alert.
OFFLINE = {"gpu_online": "false", "gpu_checked_at": _ago(minutes=30)}
GPU_DOWN = {
    "tunnel_ok": "false",
    "ollama_gpu0_ok": "false",
    "ollama_gpu1_ok": "false",
    "tunnel_ok_false_since": _ago(hours=20),
    "ollama_gpu0_ok_false_since": _ago(hours=20),
    "ollama_gpu1_ok_false_since": _ago(hours=20),
}


def test_an_offline_gpu_suppresses_the_model_endpoint_fields() -> None:
    hb = _hb(gpu_state="gpu offline (controller IDLE)", **OFFLINE, **GPU_DOWN)
    assert evaluate(hb, NOW, open_labels=set()) == []


def test_an_offline_reading_older_than_the_failure_still_alerts() -> None:
    # Opus #300 blocker 1: a night-time "false" must not silence a later daytime outage
    hb = _hb(gpu_online="false", gpu_checked_at=_ago(hours=21), **GPU_DOWN)
    (action,) = evaluate(hb, NOW, open_labels=set())
    assert (action.label, action.op) == ("executor-down", "open")
    assert "tunnel_ok false" in action.body
    undated = _hb(gpu_online="false", **GPU_DOWN)  # no gpu_checked_at: no evidence
    assert _ops(evaluate(undated, NOW, open_labels=set())) == {"executor-down": "open"}


def test_a_stale_controller_state_is_executor_down() -> None:
    # Opus #300 minor (b): a dead controller is not offline-by-design
    hb = _hb(gpu_controller_stale="true", gpu_state="gpu offline (controller state 30 min old)")
    (action,) = evaluate(hb, NOW, open_labels=set())
    assert (action.label, action.op) == ("executor-down", "open")
    assert "gpu controller state is stale" in action.body
    assert evaluate(hb, NOW, open_labels={"executor-down"})[0].op == "comment"


def test_an_online_gpu_still_alerts_on_the_model_endpoint_fields() -> None:
    hb = _hb(gpu_online="true", **GPU_DOWN)
    assert _ops(evaluate(hb, NOW, open_labels=set())) == {"executor-down": "open"}


def test_an_offline_gpu_keeps_the_data_root_and_stale_ts_alerts() -> None:
    hb = _hb(**OFFLINE, data_root_ok="false", data_root_ok_false_since=_ago(hours=3))
    (action,) = evaluate(hb, NOW, open_labels=set())
    assert "data_root_ok false" in action.body
    stale = _hb(**OFFLINE, ts=_ago(hours=3))
    assert _ops(evaluate(stale, NOW, open_labels=set())) == {"executor-down": "open"}


def test_an_offline_gpu_closes_executor_down_on_a_healthy_data_root() -> None:
    hb = _hb(**OFFLINE, **GPU_DOWN)
    assert _ops(evaluate(hb, NOW, open_labels={"executor-down"})) == {"executor-down": "close"}


@pytest.mark.parametrize("status", ["skipped: gpu offline", "skipped: nightly disabled"])
def test_a_deliberate_nightly_skip_is_no_alert_even_after_26_h(status: str) -> None:
    hb = _hb(last_nightly_status=status, last_nightly_at=_ago(days=5))
    assert evaluate(hb, NOW, open_labels=set()) == []
    # an issue opened before the switch stays open until a completed nightly (N4.3)
    assert evaluate(hb, NOW, open_labels={"nightly-skipped"}) == []
