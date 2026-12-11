"""``llm-proxy``: the candidate's only route to the Ollama server (T6.2a S4b; D206, D242, ADR-0018).

A trusted stdlib HTTP server in a normal container on ``gate-net`` + ``proxy-egress``. It listens on
``0.0.0.0:11500`` inside the container (reached as ``http://llm-proxy:11500``; no host port) and
forwards only what :func:`llm_proxy_policy.decide` allows to ``LLM_PROXY_UPSTREAM`` (default
``http://172.17.0.1:11434``; under ADR-0022 ``https://<tunnel host>`` with the per-instance bearer
read from ``LLM_PROXY_BEARER_FILE``, see :mod:`llm_proxy_upstream`). ``GET /health`` returns the
cumulative counters ``{"model_reloads", "upstream_errors", "requests"}`` (interfaces 1.5, N6.4).

Environment: ``PRUEFSTAND_CANDIDATE_API_KEY`` (required, never logged), ``LLM_PROXY_POLICY`` (JSON
``{tag: {"role", "options", "option_bounds"}}`` for the run's generator + embedding tags, written by
the orchestrator from ``infra/gpu/models.yaml``), ``LLM_PROXY_UPSTREAM``. Bodies are never logged.
"""

import json
import logging
import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import ClassVar

from llm_proxy_policy import (
    Answer,
    Forward,
    ModelPolicy,
    PolicyError,
    build_policy,
    decide,
    is_reload,
)
from llm_proxy_server import BoundedServer, health_only, request_read
from llm_proxy_upstream import InFlight, Upstream, check_upstream, forward

__all__ = ["Counters", "ProxyConfig", "check_upstream", "config_from_env", "forward", "serve"]

DEFAULT_LISTEN = ("0.0.0.0", 11500)  # noqa: S104 - container-internal port on gate-net, no host port (D242)
DEFAULT_UPSTREAM = "http://172.17.0.1:11434"
MAX_BODY_BYTES = 4 * 1024 * 1024
UPSTREAM_TIMEOUT_S = 95.0  # D1503: stuck cap inside the 100 s tunnel window
CLIENT_TIMEOUT_S = 30.0  # socket timeout per client read (slowloris, D1072)
REQUEST_DEADLINE_S = 60.0  # request line + headers + body, in total (D1075)
RESERVE_DEADLINE_S = 2.0  # the same on a reserved /health slot (D1077)
TRUSTED_PEERS = frozenset(
    {"127.0.0.1", "::1"}
)  # reserve slots: healthcheck + docker exec only (D1078)
PER_PEER_CONNECTIONS = 16  # per untrusted peer address, of MAX_CONNECTIONS (D1078)
MAX_CONNECTIONS = 32  # concurrent client connections; more are closed at once (D1072)
LOG = logging.getLogger("llm_proxy")


@dataclass
class Counters:
    """Cumulative counters since start; thread-safe."""

    model_reloads: int = 0
    upstream_errors: int = 0
    requests: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(
        self, *, reload: bool = False, upstream_error: bool = False, request: bool = False
    ) -> None:
        """Increment the named counters by one."""
        with self._lock:
            self.model_reloads += int(reload)
            self.upstream_errors += int(upstream_error)
            self.requests += int(request)

    def snapshot(self) -> dict[str, int]:
        """The ``/health`` body: exactly ``model_reloads``, ``upstream_errors``, ``requests``."""
        with self._lock:
            return {
                "model_reloads": self.model_reloads,
                "upstream_errors": self.upstream_errors,
                "requests": self.requests,
            }


@dataclass(frozen=True)
class ProxyConfig:
    """Everything a handler needs: key, policy, upstream base URL and limits."""

    key: str
    policy: Mapping[str, ModelPolicy]
    upstream: str = DEFAULT_UPSTREAM
    bearer_file: str | None = None  # https upstream only; read per request (D1510, D1514)
    max_body: int = MAX_BODY_BYTES
    timeout_s: float = UPSTREAM_TIMEOUT_S
    client_timeout_s: float = CLIENT_TIMEOUT_S
    max_connections: int = MAX_CONNECTIONS
    request_deadline_s: float = REQUEST_DEADLINE_S
    reserve_deadline_s: float = RESERVE_DEADLINE_S
    trusted_peers: frozenset[str] = TRUSTED_PEERS
    per_peer_connections: int = PER_PEER_CONNECTIONS


def policy_from_json(text: str) -> dict[str, ModelPolicy]:
    """Parse ``LLM_PROXY_POLICY`` (``{tag: catalogue fields}``) through :func:`build_policy`."""
    raw = json.loads(text)
    if not isinstance(raw, dict) or not raw:
        msg = "LLM_PROXY_POLICY must be a non-empty JSON object"
        raise PolicyError(msg)
    entries = [{**fields, "tag": tag} for tag, fields in raw.items() if isinstance(fields, dict)]
    return build_policy(entries, list(raw))


def config_from_env(env: Mapping[str, str]) -> ProxyConfig:
    """Build the config from the container environment; raise ``ValueError`` when incomplete."""
    key = env.get("PRUEFSTAND_CANDIDATE_API_KEY", "")
    if not key:
        msg = "PRUEFSTAND_CANDIDATE_API_KEY is not set"
        raise ValueError(msg)
    policy = policy_from_json(env.get("LLM_PROXY_POLICY", ""))
    bearer_file = env.get("LLM_PROXY_BEARER_FILE") or None
    up = check_upstream(env.get("LLM_PROXY_UPSTREAM", DEFAULT_UPSTREAM), bearer_file)
    file = str(up.bearer_file) if up.bearer_file else None
    return ProxyConfig(key=key, policy=policy, upstream=up.base or "", bearer_file=file)


class ProxyHandler(BaseHTTPRequestHandler):
    """Request handler; :func:`make_handler` binds ``cfg`` and ``counters``."""

    cfg: ClassVar[ProxyConfig]
    counters: ClassVar[Counters]
    inflight: ClassVar[InFlight]
    protocol_version = "HTTP/1.1"

    server_version = "llm-proxy"

    def do_GET(self) -> None:
        """Serve ``/health`` or route the request through :func:`decide`."""
        request_read(self.server)
        if self.path == "/health":
            self._send(200, json.dumps(self.counters.snapshot()).encode())
            return
        if not self._health_slot_ok():
            return
        self._handle(b"")

    def do_POST(self) -> None:
        """Cap the body size, then route the request through :func:`decide`."""
        if not self._health_slot_ok():
            return
        length = self._length()
        if length is None or not 0 <= length <= self.cfg.max_body:
            self.close_connection = True
            self._error(403, "body too large or without Content-Length")
            return
        body = self.rfile.read(length)
        request_read(self.server)
        if len(body) != length:  # D1077: a cut or half-closed body is never forwarded
            self.close_connection = True
            self._error(403, "body shorter than Content-Length")
            return
        self._handle(body)

    def do_PUT(self) -> None:
        """Always 403."""
        self._refuse()

    def do_DELETE(self) -> None:
        """Always 403."""
        self._refuse()

    def do_HEAD(self) -> None:
        """Always 403."""
        self._refuse()

    def _health_slot_ok(self) -> bool:
        if health_only(self.server):
            self._error(503, "busy: only /health is served now")
            return False
        return True

    def _refuse(self) -> None:
        self.close_connection = True
        self._error(403, f"path not allowed: {self.command} {self.path}")

    def _length(self) -> int | None:
        try:
            return int(self.headers.get("Content-Length", ""))
        except ValueError:
            return None

    def _handle(self, body: bytes) -> None:
        verdict = decide(
            self.command,
            self.path,
            auth=self.headers.get("Authorization"),
            body=body,
            key=self.cfg.key,
            policy=self.cfg.policy,
        )
        if isinstance(verdict, Forward):
            self._forward(verdict)
        elif isinstance(verdict, Answer):
            self._send(verdict.status, verdict.body)
        else:
            self._error(verdict.status, verdict.reason)

    def _forward(self, fwd: Forward) -> None:
        self.counters.add(request=True)
        file = Path(self.cfg.bearer_file) if self.cfg.bearer_file else None
        up = Upstream(self.cfg.upstream or None, file)
        status, payload = self.inflight.call(up, fwd, self.cfg.timeout_s)
        if status >= 500:
            self.counters.add(upstream_error=True)
        elif is_reload(payload):
            self.counters.add(reload=True)
        self._send(status, payload)

    def _error(self, status: int, reason: str) -> None:
        self._send(status, json.dumps({"error": reason}).encode())

    def _send(self, status: int, payload: bytes) -> None:
        self.close_connection = True  # one request per connection (D1075)
        self.send_response(status)
        self.send_header("Connection", "close")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002, ARG002 - stdlib signature
        """Log method and path only: never a body, a query or a header."""
        # D1077: set only after a valid request line; a 400/414/505 is logged before that
        path = str(getattr(self, "path", "") or "")
        LOG.info("%s %s", getattr(self, "command", None) or "-", path.split("?", 1)[0][:200])


def make_handler(cfg: ProxyConfig, counters: Counters) -> type[ProxyHandler]:
    """A request handler class bound to ``cfg`` and ``counters``."""
    attrs = {
        "cfg": cfg,
        "counters": counters,
        "inflight": InFlight(),  # D1510: generator in-flight cap
        "timeout": cfg.client_timeout_s,  # D1072
    }
    return type("BoundProxyHandler", (ProxyHandler,), attrs)


def serve(cfg: ProxyConfig, address: tuple[str, int] = DEFAULT_LISTEN) -> BoundedServer:
    """Create (not start) the bounded threaded server; the caller runs ``serve_forever``."""
    handler = make_handler(cfg, Counters())
    return BoundedServer(
        address,
        handler,
        slots=cfg.max_connections,
        deadline_s=cfg.request_deadline_s,
        reserve_deadline_s=cfg.reserve_deadline_s,
        trusted_peers=cfg.trusted_peers,
        per_peer=cfg.per_peer_connections,
    )


def refuse_root(uid: int) -> None:
    """Exit when running as root (the compose ``user`` comes from the environment)."""
    if uid == 0:
        msg = "llm-proxy refuses to run as root"
        raise SystemExit(msg)


def main() -> None:
    """Container entry point: config from the environment, serve on ``0.0.0.0:11500``."""
    refuse_root(os.getuid())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    server = serve(config_from_env(os.environ))
    LOG.info("llm-proxy listening on %s:%d", *DEFAULT_LISTEN)
    server.serve_forever()


if __name__ == "__main__":
    main()
