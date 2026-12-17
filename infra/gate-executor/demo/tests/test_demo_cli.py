"""demo_cli (T8.5 S6): $GITHUB_OUTPUT lines, exit codes, and the deploy/pin/rollback round trip."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from demo_cli import main
from resolve_demo_ready import Fetch, FetchError

NOW = datetime(2026, 12, 10, 5, 18, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures"
REPO = "dheena18/pruefstand"
API, DOWNLOADS = "https://api.example.test", "https://dl.example.test"
DIGEST = "sha256:" + "a" * 64
OLD = "sha256:" + "d" * 64


def _fetch(url: str) -> bytes:
    """Serves the committed fixtures by URL; anything else is a 404."""
    if url == f"{API}/repos/{REPO}/releases/latest":
        text = (FIXTURES / "release.json").read_text(encoding="utf-8")
        return text.replace("{api}", API).replace("{downloads}", DOWNLOADS).encode()
    prefix = f"{DOWNLOADS}/{REPO}/releases/download/v0.1.0/"
    if url.startswith(prefix):
        return (FIXTURES / url.removeprefix(prefix)).read_bytes()
    raise FetchError(404, "HTTP 404")


def _limited(url: str) -> bytes:
    del url
    raise FetchError(429, "HTTP 429")


def _out(capsys: pytest.CaptureFixture[str]) -> dict[str, str]:
    lines = capsys.readouterr().out.splitlines()
    return dict(line.split("=", 1) for line in lines)


def _cli(args: list[str], fetch: Fetch = _fetch, now: datetime = NOW) -> int:
    return main(args, fetch=fetch, clock=lambda: now)


def _resolve(state: Path) -> list[str]:
    return ["resolve", "--state-dir", str(state), "--api", API, "--downloads", DOWNLOADS]


def test_guard_prints_run_and_note(capsys: pytest.CaptureFixture[str]) -> None:
    assert _cli(["guard", "--event", "schedule", "--schedule", "17 5 * * *"]) == 0
    assert _out(capsys) == {"run": "true", "note": "06:17 Europe/Berlin (CEST/CET cron matches)"}


def test_resolve_deploys_the_demo_ready_release(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _cli(_resolve(tmp_path)) == 0
    out = _out(capsys)
    assert (out["action"], out["tag"], out["digest"], out["previous"]) == (
        "deploy",
        "v0.1.0",
        DIGEST,
        "",
    )


def test_rate_limit_is_exit_0_and_no_action(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _cli(_resolve(tmp_path), fetch=_limited) == 0
    out = _out(capsys)
    assert (out["action"], out["digest"]) == ("none", "")
    assert "HTTP 429" in out["note"]


def test_record_then_resolve_is_a_no_op_and_pin_rolls_back(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = str(tmp_path)
    assert _cli(["record", "--state-dir", state, "--tag", "v0.0.9", "--digest", OLD]) == 0
    assert _cli(["record", "--state-dir", state, "--tag", "v0.1.0", "--digest", DIGEST]) == 0
    capsys.readouterr()
    assert _cli(_resolve(tmp_path)) == 0
    out = _out(capsys)
    assert (out["action"], out["previous"], out["previous_tag"]) == ("none", DIGEST, "v0.1.0")
    assert _cli(["pin", "--state-dir", state]) == 0
    assert "pinned v0.0.9" in _out(capsys)["note"]
    assert _cli(_resolve(tmp_path)) == 0
    out = _out(capsys)
    assert (out["action"], out["tag"], out["digest"]) == ("deploy", "v0.0.9", OLD)
    later = NOW + timedelta(days=15)
    assert _cli(_resolve(tmp_path), now=later) == 0
    assert _out(capsys)["action"] == "none"  # pin expired, v0.1.0 runs already
    assert _cli(["unpin", "--state-dir", state]) == 0
    assert _out(capsys) == {"note": "pin removed"}


@pytest.mark.parametrize(
    "args",
    [
        ["guard", "--event", "push"],
        ["record", "--state-dir", "{state}", "--tag", "v1", "--digest", DIGEST],
        ["pin", "--state-dir", "{state}"],
        ["resolve", "--state-dir", "{state}", "--tag", "main"],
    ],
)
def test_errors_exit_2(tmp_path: Path, args: list[str]) -> None:
    assert _cli([a.replace("{state}", str(tmp_path)) for a in args]) == 2


def test_notes_stay_on_one_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "deployed.json").write_text(json.dumps({"current": None, "history": []}))
    assert _cli(_resolve(tmp_path)) == 0
    assert all("=" in line for line in capsys.readouterr().out.splitlines())


def test_disable_holds_every_deploy_until_enable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The kill switch lives in the state dir, so a recreate can re-apply it (D1402)."""
    state = str(tmp_path)
    assert _cli(["disable", "--state-dir", state]) == 0
    assert _out(capsys) == {"disabled": "true", "note": "demo disabled (kill switch recorded)"}
    assert _cli(["status", "--state-dir", state]) == 0
    assert _out(capsys) == {"disabled": "true", "digest": ""}
    assert _cli(_resolve(tmp_path)) == 0
    out = _out(capsys)
    assert (out["action"], out["digest"], out["disabled"]) == ("none", "", "true")
    assert _cli(["enable", "--state-dir", state]) == 0
    assert _out(capsys) == {"disabled": "false", "note": "demo enabled (kill switch removed)"}
    assert _cli(_resolve(tmp_path)) == 0
    out = _out(capsys)
    assert (out["action"], out["digest"], out["disabled"]) == ("deploy", DIGEST, "false")
    assert _cli(["record", "--state-dir", state, "--tag", "v0.1.0", "--digest", DIGEST]) == 0
    capsys.readouterr()
    assert _cli(["status", "--state-dir", state]) == 0
    assert _out(capsys) == {"disabled": "false", "digest": DIGEST}
