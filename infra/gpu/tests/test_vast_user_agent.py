"""Every controller HTTP request carries ``User-Agent: pruefstand-controller/<version>``.

Cloudflare's Browser Integrity Check refused urllib's default ``Python-urllib/3.x`` with a 403 at
the edge (block 1, instance 1), so no request may go out without the explicit agent (D1512).
"""

import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from vast import forwarder, http_json
from vast.alerts import sanitize
from vast.forwarder import https_sender
from vast.http_json import USER_AGENT, VERSION, https_transport

VAST_DIR = Path(__file__).resolve().parents[1] / "vast"


class Capture:
    """Stands in for the opener: records each request, answers like an unreachable host."""

    def __init__(self) -> None:
        self.requests: list[urllib.request.Request] = []

    def open(self, req: urllib.request.Request, timeout: float) -> Any:
        del timeout
        self.requests.append(req)
        reason = "offline"
        raise urllib.error.URLError(reason)


@pytest.fixture
def capture(monkeypatch: pytest.MonkeyPatch) -> Capture:
    cap = Capture()
    monkeypatch.setattr(http_json, "OPENER", cap)
    monkeypatch.setattr(forwarder, "OPENER", cap)
    return cap


def test_the_agent_is_one_constant_without_a_host() -> None:
    assert f"pruefstand-controller/{VERSION}" == USER_AGENT
    assert re.fullmatch(r"\d+\.\d+\.\d+", VERSION)
    assert not re.search(r"\b(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,63}\b", USER_AGENT)  # no host
    assert "[addr]" not in sanitize(USER_AGENT)  # no address


@pytest.mark.parametrize("bearer", ["b" * 43, None])
@pytest.mark.parametrize(
    "extra", [None, {"Authorization": "Bearer x"}, {"User-Agent": "Python-urllib/3.13"}]
)
def test_every_transport_request_sends_the_agent(
    capture: Capture, bearer: str | None, extra: dict[str, str] | None
) -> None:
    for base in ("https://api.example.test", "https://gpu.example.test"):
        for method, body in (("GET", None), ("POST", {"model": "x"})):
            assert https_transport(base, bearer, extra)(method, "/api/version", body)[0] == 0
    assert len(capture.requests) == 4
    for req in capture.requests:
        assert req.get_header("User-agent") == USER_AGENT


def test_every_forwarded_request_sends_the_agent(capture: Capture) -> None:
    send = https_sender("https://gpu.example.test", "b" * 43)
    assert send("POST", "/api/chat", b"{}")[0] == 502
    assert send("GET", "/api/tags", None)[0] == 502
    assert [r.get_header("User-agent") for r in capture.requests] == [USER_AGENT, USER_AGENT]


def test_the_shared_opener_never_falls_back_to_the_urllib_agent() -> None:
    for module in (http_json, forwarder):
        assert getattr(module, "OPENER").addheaders == [("User-agent", USER_AGENT)]  # noqa: B009


def test_no_module_sends_http_another_way() -> None:
    for path in sorted(VAST_DIR.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "urlopen(" not in text, path.name
        assert not re.search(r"^\s*(import|from)\s+(httpx|requests|http\.client)\b", text, re.M)
        if "urllib.request.Request(" in text:
            assert path.name in {"http_json.py", "forwarder.py"}, path.name
        for call in re.findall(r"(\w+)\.open\(req", text):
            assert call == "OPENER", path.name
