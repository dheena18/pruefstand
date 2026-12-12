"""Alerts go to one issue, "GPU controller", and never carry an address or token (ADR-0022)."""

import json
from pathlib import Path
from typing import Any

import pytest
from vast.alerts import ISSUE_TITLE, AlertSink, sanitize


@pytest.mark.parametrize(
    "secret",
    [
        "192.0.2.17",
        "2001:db8::1",
        "gpu.pruefstand.test",
        "ssh7.vast.ai",
        "https://gpu.example.org/api/version",
        "Bearer abcdefghijklmnopqrstuvwxyz012345",
        "Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MDEyMzQ1Njc4OTA=",
        "instance 28471934",
        "password=hunter2-secret",
        "WEB_PASSWORD: s3cr3t",
        "api_key=abc123",
        "token = xyz789",
    ],
)
def test_sanitize_removes_addresses_tokens_and_ids(secret: str) -> None:
    text = sanitize(f"BOOTING timeout: {secret} did not answer")
    for part in secret.replace("/", " ").replace("=", " ").replace(":", " ").split():
        if len(part) > 3 and part.lower() not in {
            "instance",
            "bearer",
            "password",
            "web_password",
            "api_key",
            "token",
        }:
            assert part not in text
    assert text.startswith("BOOTING timeout:")


def test_sanitize_keeps_ordinary_words_and_numbers() -> None:
    msg = "budget floor: EUR 2.80 left < EUR 3.00; block 1 not created (165 min, IE)"
    assert sanitize(msg) == msg


class Hub:
    """A recording GitHub REST transport."""

    def __init__(self, issues: list[dict[str, Any]]) -> None:
        self.issues = issues
        self.calls: list[tuple[str, str, Any]] = []

    def __call__(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        self.calls.append((method, path, body))
        if method == "GET":
            return 200, self.issues
        if path.endswith("/issues"):
            return 201, {"number": 5}
        return 201, {}


def test_the_first_alert_opens_the_issue_and_later_ones_comment(tmp_path: Path) -> None:
    hub = Hub([])
    sink = AlertSink(repo="owner/private", transport=hub, fallback=tmp_path / "alerts.jsonl")
    sink.send("BREAKER after 2 failed recreates on 10.0.0.9")
    posts = [c for c in hub.calls if c[0] == "POST"]
    assert posts[0][0:2] == ("POST", "/repos/owner/private/issues")
    assert posts[0][2]["title"] == ISSUE_TITLE
    assert posts[1][0:2] == ("POST", "/repos/owner/private/issues/5/comments")
    assert "10.0.0.9" not in json.dumps(hub.calls)

    hub2 = Hub([{"number": 9, "title": ISSUE_TITLE}, {"number": 3, "title": "other"}])
    other = tmp_path / "other"
    AlertSink(repo="owner/private", transport=hub2, fallback=other / "a.jsonl").send("x")
    assert [c[:2] for c in hub2.calls if c[0] == "POST"] == [
        ("POST", "/repos/owner/private/issues/9/comments")
    ]


def test_without_a_transport_alerts_land_in_the_local_file(tmp_path: Path) -> None:
    path = tmp_path / "alerts.jsonl"
    AlertSink(repo="owner/private", transport=None, fallback=path).send("floor 203.0.113.5")
    (line,) = path.read_text("utf-8").splitlines()
    assert json.loads(line)["text"] == "floor [addr]"


def test_a_failing_hub_falls_back_to_the_file(tmp_path: Path) -> None:
    def broken(method: str, path: str, body: Any) -> tuple[int, Any]:
        return 500, {}

    path = tmp_path / "alerts.jsonl"
    AlertSink(repo="o/p", transport=broken, fallback=path).send("x")
    assert json.loads(path.read_text("utf-8"))["delivered"] is False
