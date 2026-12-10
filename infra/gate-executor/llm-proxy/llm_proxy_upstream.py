"""The llm-proxy's upstream: validation, the bearer and the forward call (ADR-0022, D1510).

Two shapes are allowed. ``http://<host>:<port>`` without a bearer (the old tunnel on
``172.17.0.1``), and ``https://<dns-name>`` with a bearer (the Vast instance behind its named
Cloudflare tunnel; ``LLM_PROXY_UPSTREAM_BEARER`` = ``PRUEFSTAND_GPU_BEARER_TOKEN``, D1507). The
bearer
travels only as ``Authorization: Bearer …``, never in a URL (Caddy also takes ``?token=``, which
would end up in access logs), never over plain http, and never in a log line or a repr. The
candidate's own ``Authorization`` is never forwarded. An upstream 401/403 means the proxy's
credential is wrong: the candidate gets a 502. At most :data:`GENERATOR_IN_FLIGHT` generator calls
(``POST /api/chat``) are in flight at once (D1503: the worst call stays inside the 100 s window).
"""

import json
import logging
import re
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from ipaddress import ip_address
from urllib.parse import urlsplit

from llm_proxy_policy import Forward

GENERATOR_IN_FLIGHT = 3  # D1503: 3 x 24.9 s (Q4) / 27.3 s (Q5) stays under the 95 s stuck cap
GENERATOR_PATH = "/api/chat"
BEARER_RE = re.compile(r"[A-Za-z0-9._~+/=-]{32,256}")
DNS_RE = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
LOG = logging.getLogger("llm_proxy")
_BAD = "LLM_PROXY_UPSTREAM must be http://<host>:<port>, or https://<dns-name> with a bearer"


@dataclass(frozen=True)
class Upstream:
    """A checked upstream: base URL without a trailing slash, and the bearer (https only)."""

    base: str
    bearer: str | None = field(default=None, repr=False)


def _is_ip(host: str) -> bool:
    try:
        ip_address(host)
    except ValueError:
        return False
    return True


def check_upstream(url: str, bearer: str | None = None) -> Upstream:
    """Validate ``LLM_PROXY_UPSTREAM`` (+ ``LLM_PROXY_UPSTREAM_BEARER``).

    Args:
        url: ``http://host:port`` or ``https://dns-name``.
        bearer: required for https, refused for http.

    Returns:
        The checked :class:`Upstream`.

    Raises:
        ValueError: naming ``LLM_PROXY_UPSTREAM`` (never the bearer's value).
    """
    parts = urlsplit(url)
    plain = parts.path in ("", "/") and not parts.query and not parts.fragment
    if not plain or not parts.hostname or "@" in parts.netloc:
        raise ValueError(_BAD)
    if parts.scheme == "http" and bearer is None:
        return Upstream(url.rstrip("/"))
    if parts.scheme != "https" or bearer is None or not BEARER_RE.fullmatch(bearer):
        raise ValueError(_BAD)
    host = parts.netloc
    if parts.port is not None or _is_ip(host) or not DNS_RE.fullmatch(host):
        raise ValueError(_BAD)
    return Upstream(f"https://{host}", bearer)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow an upstream redirect (D1073)."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        """Refuse: the 3xx surfaces as ``HTTPError`` and becomes a 502."""
        return


# No environment proxies (HTTP_PROXY etc.), no redirects: only LLM_PROXY_UPSTREAM (D1073)
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _error(reason: str) -> tuple[int, bytes]:
    return 502, json.dumps({"error": reason}).encode()


def forward(upstream: Upstream, fwd: Forward, timeout_s: float) -> tuple[int, bytes]:
    """Send ``fwd`` upstream; return ``(status, body)``, or a 502 error body.

    Args:
        upstream: the checked upstream; its bearer goes into the Authorization header only.
        fwd: method, path and body allowed by the policy.
        timeout_s: socket timeout for the call.

    Returns:
        The upstream status and body; 502 when unreachable, redirected or refusing the bearer.
    """
    headers = {"Content-Type": "application/json"} if fwd.body is not None else {}
    if upstream.bearer is not None:
        headers["Authorization"] = f"Bearer {upstream.bearer}"
    req = urllib.request.Request(  # noqa: S310 - scheme fixed to http/https by check_upstream
        upstream.base + fwd.path, data=fwd.body, method=fwd.method, headers=headers
    )
    try:
        with _OPENER.open(req, timeout=timeout_s) as resp:
            return int(resp.status), bytes(resp.read())
    except urllib.error.HTTPError as err:
        if 300 <= err.code < 400:
            LOG.warning("upstream redirect refused: %d", err.code)
            return _error("upstream redirect refused")
        if err.code in (401, 403):
            LOG.warning("upstream refused the proxy's credential: %d", err.code)
            return _error("upstream refused the proxy's credential")
        return int(err.code), bytes(err.read())
    except (urllib.error.URLError, OSError) as err:
        LOG.warning("upstream unreachable: %s", type(err).__name__)
        return _error("upstream unreachable")


class InFlight:
    """Caps concurrent generator calls; other paths pass straight through."""

    def __init__(self, limit: int = GENERATOR_IN_FLIGHT) -> None:
        """Create the gate with ``limit`` generator slots."""
        self._slots = threading.BoundedSemaphore(limit)

    def call(self, upstream: Upstream, fwd: Forward, timeout_s: float) -> tuple[int, bytes]:
        """:func:`forward`, holding a slot for ``POST /api/chat``; 503 when none frees in time."""
        if fwd.path != GENERATOR_PATH:
            return forward(upstream, fwd, timeout_s)
        if not self._slots.acquire(timeout=timeout_s):
            return 503, json.dumps({"error": "busy: generator in-flight limit"}).encode()
        try:
            return forward(upstream, fwd, timeout_s)
        finally:
            self._slots.release()
