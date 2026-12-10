"""Loopback forwarder: trusted VM callers keep http://127.0.0.1:11434 (ADR-0022 item 3, D1512)."""

import http.client
import json
import threading
import time
from collections.abc import Iterator

import pytest
from vast.forwarder import JUDGE_IN_FLIGHT, Activity, https_sender, serve_forwarder


class Sent:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, bytes | None]] = []

    def __call__(self, method: str, path: str, body: bytes | None) -> tuple[int, bytes]:
        self.calls.append((method, path, body))
        return 200, b'{"version":"0.13.0"}'


@pytest.fixture
def rig() -> Iterator[tuple[int, Sent, Activity]]:
    sent, activity = Sent(), Activity(clock=lambda: 1000.0)
    server = serve_forwarder(("127.0.0.1", 0), sent, activity)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield int(server.server_address[1]), sent, activity
    server.shutdown()


def _call(port: int, method: str, path: str, body: bytes | None = None) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Authorization": "Bearer candidate-should-not-pass"}
    conn.request(method, path, body, headers)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, data


def test_api_calls_are_forwarded_and_mark_activity(rig: tuple[int, Sent, Activity]) -> None:
    port, sent, activity = rig
    assert activity.last is None
    assert _call(port, "GET", "/api/version") == (200, b'{"version":"0.13.0"}')
    assert _call(port, "POST", "/api/chat", b'{"model":"m"}')[0] == 200
    assert sent.calls == [("GET", "/api/version", None), ("POST", "/api/chat", b'{"model":"m"}')]
    assert activity.last == 1000.0


@pytest.mark.parametrize(
    ("method", "path"), [("GET", "/"), ("GET", "/.well-known/x"), ("PUT", "/api/x")]
)
def test_other_paths_and_methods_are_refused(
    rig: tuple[int, Sent, Activity], method: str, path: str
) -> None:
    port, sent, _ = rig
    assert _call(port, method, path)[0] == 403
    assert sent.calls == []


def test_only_loopback_binds() -> None:
    with pytest.raises(ValueError, match="loopback"):
        serve_forwarder(("0.0.0.0", 0), Sent(), Activity())  # noqa: S104 - the refused case


def test_the_sender_is_https_only() -> None:
    with pytest.raises(ValueError, match="https"):
        https_sender("http://gpu.example.test", "b" * 40)


class Slow:
    """A sender that holds every call briefly and records the peak concurrency."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0

    def __call__(self, method: str, path: str, body: bytes | None) -> tuple[int, bytes]:
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        time.sleep(0.3)
        with self.lock:
            self.active -= 1
        return 200, b"{}"


def _peak(model: str, n: int) -> int:
    slow = Slow()
    server = serve_forwarder(
        ("127.0.0.1", 0), slow, Activity(), judge_tags=frozenset({"gemma3:12b"})
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = int(server.server_address[1])
    body = json.dumps({"model": model, "messages": []}).encode()
    threads = [
        threading.Thread(target=_call, args=(port, "POST", "/api/chat", body)) for _ in range(n)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    server.shutdown()
    return slow.peak


def test_at_most_four_judge_calls_are_in_flight() -> None:
    assert JUDGE_IN_FLIGHT == 4  # OLLAMA_NUM_PARALLEL=4 on the instance (D1503, D1504)
    assert _peak("gemma3:12b", 7) == JUDGE_IN_FLIGHT


def test_other_models_are_not_held_behind_the_judge_cap() -> None:
    assert _peak("bge-m3", 6) == 6
