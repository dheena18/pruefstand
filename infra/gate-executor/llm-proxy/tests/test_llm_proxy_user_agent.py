"""The llm-proxy's upstream calls carry the controller's User-Agent (owner, block 1).

The CDN in front of the GPU instance refuses urllib's default ``Python-urllib/3.x`` agent with
HTTP 403. The proxy runs in its own container with only ``llm_proxy*.py`` (it cannot import
``vast``), so the agent string is duplicated; :func:`test_the_agent_is_the_controllers` pins the
copy to the controller's single ``vast.http_json.VERSION``.
"""

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import llm_proxy_upstream as upstream
import pytest
from llm_proxy_policy import Forward
from vast.http_json import USER_AGENT as CONTROLLER_AGENT
from vast.http_json import VERSION


@pytest.fixture
def agents() -> Iterator[tuple[int, list[str | None]]]:
    seen: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def _reply(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
            seen.append(self.headers.get("User-Agent"))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        do_GET = do_POST = _reply  # noqa: N815 - stdlib handler names

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib name
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield int(server.server_address[1]), seen
    server.shutdown()


def test_the_agent_is_the_controllers() -> None:
    assert upstream.USER_AGENT == CONTROLLER_AGENT == f"pruefstand-controller/{VERSION}"


@pytest.mark.parametrize(
    "fwd",
    [Forward("POST", "/api/chat", b"{}"), Forward("GET", "/api/version", None)],
)
def test_every_upstream_request_carries_the_agent(
    agents: tuple[int, list[str | None]], fwd: Forward
) -> None:
    port, seen = agents
    status, _ = upstream.forward(upstream.Upstream(f"http://127.0.0.1:{port}"), fwd, 5)
    assert status == 200
    assert seen == [CONTROLLER_AGENT]


def test_the_opener_never_falls_back_to_the_urllib_agent() -> None:
    assert getattr(upstream, "_OPENER").addheaders == [("User-agent", CONTROLLER_AGENT)]  # noqa: B009
