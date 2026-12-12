"""Loopback forwarder on the VM: ``127.0.0.1:11434`` -> the instance's tunnel (ADR-0022, D1512).

Trusted VM callers (``OLLAMA_GPU0/1_URL``, health checks, the bench) keep their loopback URL. The
forwarder accepts ``GET``/``POST`` on ``/api/*`` only, drops the caller's ``Authorization`` and
sends the request to ``https://$PRUEFSTAND_GPU_TUNNEL_HOST`` with the controller's bearer
(:func:`https_sender`: header only, no redirects, 95 s timeout). Each forwarded call marks
:class:`Activity`, which the idle rule reads. It binds to loopback only. The ``llm-proxy`` keeps
judges away from candidates, so the judge's own in-flight cap lives here: at most
:data:`JUDGE_IN_FLIGHT` calls naming a judge model are upstream at once (``OLLAMA_NUM_PARALLEL=4``
on the instance, D1503/D1504); further judge calls wait. Other models are not held back.
"""

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address

from vast.health import STUCK_CAP_S
from vast.http_json import OPENER, USER_AGENT

Sender = Callable[[str, str, bytes | None], tuple[int, bytes]]
MAX_BODY = 8 * 1024 * 1024
JUDGE_IN_FLIGHT = 4


def _model(body: bytes | None) -> str | None:
    """The ``model`` field of a JSON body, or ``None``."""
    try:
        raw = json.loads(body) if body else None
    except ValueError:
        return None
    model = raw.get("model") if isinstance(raw, dict) else None
    return model if isinstance(model, str) else None


class Activity:
    """The monotonic time of the last forwarded call; thread-safe."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Use ``clock`` for timestamps."""
        self._clock = clock
        self._lock = threading.Lock()
        self.last: float | None = None

    def mark(self) -> None:
        """Record a call now."""
        with self._lock:
            self.last = self._clock()


def https_sender(base: str, bearer: str, timeout_s: float = STUCK_CAP_S) -> Sender:
    """A :data:`Sender` to ``base`` (https only) with ``Authorization: Bearer`` added.

    Raises:
        ValueError: when ``base`` is not https.
    """
    if not base.startswith("https://"):
        msg = "forwarder upstream must be https"
        raise ValueError(msg)

    def send(method: str, path: str, body: bytes | None) -> tuple[int, bytes]:
        headers = {"Authorization": f"Bearer {bearer}", "User-Agent": USER_AGENT}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=body, method=method, headers=headers)  # noqa: S310 - https only
        try:
            with OPENER.open(req, timeout=timeout_s) as resp:
                return int(resp.status), bytes(resp.read())
        except urllib.error.HTTPError as err:
            return int(err.code), bytes(err.read())
        except (urllib.error.URLError, OSError):
            return 502, b'{"error":"gpu unreachable"}'

    return send


def _handler(
    send: Sender, activity: Activity, judge_tags: frozenset[str], judges: threading.Semaphore
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _reply(self, status: int, data: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True

        def _go(self, body: bytes | None) -> None:
            if not self.path.startswith("/api/"):
                self._reply(403, b'{"error":"path not allowed"}')
                return
            activity.mark()
            if _model(body) in judge_tags:
                with judges:
                    reply = send(self.command, self.path, body)
            else:
                reply = send(self.command, self.path, body)
            self._reply(*reply)

        def do_GET(self) -> None:
            self._go(None)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= MAX_BODY:
                self._reply(403, b'{"error":"body too large"}')
                return
            self._go(self.rfile.read(length))

        def do_PUT(self) -> None:
            self._reply(403, b'{"error":"method not allowed"}')

        do_DELETE = do_PUT  # noqa: N815 - stdlib handler name
        do_HEAD = do_PUT  # noqa: N815 - stdlib handler name

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002, ARG002 - stdlib override, logs nothing
            return

    return Handler


def serve_forwarder(
    address: tuple[str, int],
    send: Sender,
    activity: Activity,
    *,
    judge_tags: frozenset[str] = frozenset(),
) -> ThreadingHTTPServer:
    """Create (not start) the forwarder; ``ValueError`` unless ``address`` is loopback.

    ``judge_tags`` are the Ollama tags of the judge models (``role: judge`` in ``models.yaml``);
    their calls share :data:`JUDGE_IN_FLIGHT` slots.
    """
    if not ip_address(address[0]).is_loopback:
        msg = "the forwarder binds to loopback only"
        raise ValueError(msg)
    judges = threading.BoundedSemaphore(JUDGE_IN_FLIGHT)
    server = ThreadingHTTPServer(address, _handler(send, activity, judge_tags, judges))
    server.daemon_threads = True
    return server
