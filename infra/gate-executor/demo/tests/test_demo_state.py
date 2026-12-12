"""demo_state (T8.5 S6, UI13-11): pin.json wins while valid; deployed.json is for rollback."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from demo_state import (
    HISTORY,
    StateError,
    active_pin,
    choose,
    clear_disabled,
    deployed,
    is_disabled,
    pin_previous,
    record,
    set_disabled,
    unpin,
)
from resolve_demo_ready import Outcome, Release

NOW = datetime(2026, 12, 10, 5, 18, tzinfo=UTC)
A = Release("v0.1.0", "sha256:" + "a" * 64)
B = Release("v0.2.0", "sha256:" + "b" * 64)
C = Release("v0.3.0", "sha256:" + "c" * 64)


def _pin(state: Path, release: Release, until: datetime) -> None:
    body = {"tag": release.tag, "digest": release.digest, "until": until.isoformat()}
    (state / "pin.json").write_text(json.dumps(body), encoding="utf-8")


def test_a_pin_in_the_future_wins(tmp_path: Path) -> None:
    _pin(tmp_path, A, NOW + timedelta(days=1))
    pin = active_pin(tmp_path, NOW)
    assert pin == A
    decision = choose(Outcome(B, "v0.2.0 is demo-ready"), pin, B)
    assert (decision.action, decision.release) == ("deploy", A)
    assert decision.note.startswith("pinned to v0.1.0")


def test_an_expired_pin_is_ignored(tmp_path: Path) -> None:
    _pin(tmp_path, A, NOW - timedelta(seconds=1))
    assert active_pin(tmp_path, NOW) is None


def test_no_pin_file_means_no_pin(tmp_path: Path) -> None:
    assert active_pin(tmp_path, NOW) is None


@pytest.mark.parametrize(
    "body",
    [
        "[]",
        "{",
        '{"tag": "v0.1.0", "digest": "sha256:short", "until": "2027-01-01T00:00:00+00:00"}',
        '{"tag": "latest", "digest": "sha256:' + "a" * 64 + '", "until": "2027-01-01T00:00Z"}',
        '{"tag": "v0.1.0", "digest": "sha256:' + "a" * 64 + '", "until": "2027-01-01T00:00:00"}',
    ],
)
def test_a_malformed_pin_is_an_error_not_a_silent_deploy(tmp_path: Path, body: str) -> None:
    (tmp_path / "pin.json").write_text(body, encoding="utf-8")
    with pytest.raises(StateError):
        active_pin(tmp_path, NOW)


def test_record_keeps_current_and_bounded_history(tmp_path: Path) -> None:
    assert deployed(tmp_path) is None
    for i in range(HISTORY + 3):
        record(tmp_path, A if i % 2 else B, NOW + timedelta(days=i))
    raw = json.loads((tmp_path / "deployed.json").read_text(encoding="utf-8"))
    assert len(raw["history"]) == HISTORY
    assert raw["current"] == raw["history"][-1]
    assert deployed(tmp_path) == B


def test_pin_previous_pins_the_deploy_before_the_current_one(tmp_path: Path) -> None:
    for release in (A, B, C):
        record(tmp_path, release, NOW)
    assert pin_previous(tmp_path, NOW) == B
    pin = json.loads((tmp_path / "pin.json").read_text(encoding="utf-8"))
    until = (NOW + timedelta(days=14)).isoformat()
    assert pin == {"tag": B.tag, "digest": B.digest, "until": until}
    assert active_pin(tmp_path, NOW + timedelta(days=13)) == B
    assert active_pin(tmp_path, NOW + timedelta(days=14)) is None


def test_pin_without_an_earlier_deploy_fails(tmp_path: Path) -> None:
    record(tmp_path, A, NOW)
    with pytest.raises(StateError, match="nothing to pin"):
        pin_previous(tmp_path, NOW)
    assert not (tmp_path / "pin.json").exists()


def test_unpin_removes_the_file(tmp_path: Path) -> None:
    assert unpin(tmp_path) is False
    _pin(tmp_path, A, NOW + timedelta(days=1))
    assert unpin(tmp_path) is True
    assert not (tmp_path / "pin.json").exists()


def test_choose_skips_the_deployed_digest_and_nothing_to_deploy() -> None:
    assert choose(Outcome(A, "ok"), None, A).action == "none"
    nothing = choose(Outcome(None, "no release yet (404)"), None, A)
    assert (nothing.action, nothing.release, nothing.note) == ("none", None, "no release yet (404)")
    assert choose(Outcome(B, "ok"), None, None).action == "deploy"


def test_the_kill_switch_is_recorded_in_the_state_dir_and_survives_until_enable(
    tmp_path: Path,
) -> None:
    assert is_disabled(tmp_path) is False
    set_disabled(tmp_path, NOW)
    assert is_disabled(tmp_path) is True
    assert json.loads((tmp_path / "disabled.json").read_text(encoding="utf-8")) == {
        "since": NOW.isoformat()
    }
    assert clear_disabled(tmp_path) is True
    assert is_disabled(tmp_path) is False
    assert clear_disabled(tmp_path) is False


def test_a_malformed_kill_switch_file_counts_as_disabled(tmp_path: Path) -> None:
    """Fail closed: a damaged flag never re-enables the public demo."""
    (tmp_path / "disabled.json").write_text("{not json", encoding="utf-8")
    assert is_disabled(tmp_path) is True


def test_choose_deploys_nothing_while_the_demo_is_disabled() -> None:
    for pin in (None, B):
        decision = choose(Outcome(C, "ok"), pin, A, disabled=True)
        assert (decision.action, decision.release) == ("none", None)
        assert "disabled" in decision.note
