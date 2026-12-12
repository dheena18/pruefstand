"""The llm-proxy's upstream: checks, the per-instance bearer, the forward call (D1510, D1514).

Two shapes are allowed. ``http://<host>:<port>`` without a bearer (the old tunnel on
``172.17.0.1``), and ``https://<dns-name>`` with a bearer **file**: the controller's
``instance-secret.json``, mounted read-only and read again on every request, so a new instance's
bearer is used without a restart. ``https://`` with an empty host (no tunnel host configured yet),
a missing file or a malformed bearer mean "gpu offline": 503, never a crash. A file the proxy's uid
cannot read is a configuration error (``PRUEFSTAND_UID``/``GID``), not an offline GPU: 502, logged
once. The bearer travels
only as ``Authorization: Bearer …``, never in a URL (Caddy also takes ``?token=``, which would end
up in access logs), never over plain http, never in a log line or a repr. The candidate's own
``Authorization`` is never forwarded. An upstream 401/403 means the proxy's credential is wrong:
the candidate gets a 502. At most :data:`GENERATOR_IN_FLIGHT` generator calls are in flight.
Every upstream request sends :data:`USER_AGENT`, set last so nothing replaces it: the CDN in front
of the GPU instance refuses urllib's default agent with HTTP 403 (block 1). It is a copy of
``vast.http_json.USER_AGENT``, because this container holds only ``llm_proxy*.py``; a test pins the
two together.
"""

import json
import logging
import re
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from llm_proxy_policy import Forward

__all__ = [
    "BEARER_RE",
    "USER_AGENT",
    "Forward",
    "InFlight",
    "Upstream",
    "check_upstream",
    "forward",
    "read_bearer",
]

USER_AGENT = "pruefstand-controller/1.0.0"  # = vast.http_json.USER_AGENT (pinned by a test)
GENERATOR_IN_FLIGHT = 3  # D1503: 3 x 24.9 s (Q4) / 27.3 s (Q5) stays under the 95 s stuck cap
GENERATOR_PATH = "/api/chat"
BEARER_RE = re.compile(r"[A-Za-z0-9._~+/=-]{32,256}")
DNS_RE = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
LOG = logging.getLogger("llm_proxy")
_BAD = "LLM_PROXY_UPSTREAM must be http://<host>:<port>, or https://<dns-name> with a bearer file"
_OFFLINE = (503, json.dumps({"error": "gpu offline"}).encode())
_UNREADABLE = "bearer file unreadable: uid mismatch"
UNREADABLE_WARNED = threading.Event()  # log the uid mismatch once per process, not per request


@dataclass(frozen=True)
class Upstream:
    """A checked upstream: base URL (``None`` = no host yet) and the bearer file (https only)."""

    base: str | None
    bearer_file: Path | None = None


def read_bearer(path: Path) -> str | None:
    """The bearer at ``path`` (``{"bearer": ...}``); ``None`` if missing or malformed.

    Raises:
        PermissionError: the proxy's uid cannot read the file (``PRUEFSTAND_UID``/``GID`` unset
            or wrong); a configuration error, not "gpu offline".
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        if isinstance(err, PermissionError):
            raise
        return None
    bearer = raw.get("bearer") if isinstance(raw, dict) else None
    return bearer if isinstance(bearer, str) and BEARER_RE.fullmatch(bearer) else None


def _is_ip(host: str) -> bool:
    try:
        ip_address(host)
    except ValueError:
        return False
    return True


def check_upstream(url: str, bearer_file: str | None = None) -> Upstream:
    """Validate ``LLM_PROXY_UPSTREAM`` (+ ``LLM_PROXY_BEARER_FILE``).

    Args:
        url: ``http://host:port``, ``https://dns-name``, or ``https://`` (no host yet: offline).
        bearer_file: absolute path; required for https, refused for http.

    Returns:
        The checked :class:`Upstream`.

    Raises:
        ValueError: naming ``LLM_PROXY_UPSTREAM``.
    """
    parts = urlsplit(url)
    plain = parts.path in ("", "/") and not parts.query and not parts.fragment
    if not plain or "@" in parts.netloc:
        raise ValueError(_BAD)
    if parts.scheme == "http" and bearer_file is None and parts.hostname:
        return Upstream(url.rstrip("/"))
    if parts.scheme != "https" or bearer_file is None or not Path(bearer_file).is_absolute():
        raise ValueError(_BAD)
    host = parts.netloc
    if not host:
        return Upstream(None, Path(bearer_file))
    if parts.port is not None or _is_ip(host) or not DNS_RE.fullmatch(host):
        raise ValueError(_BAD)
    return Upstream(f"https://{host}", Path(bearer_file))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow an upstream redirect (D1073)."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        """Refuse: the 3xx surfaces as ``HTTPError`` and becomes a 502."""
        return


# No environment proxies (HTTP_PROXY etc.), no redirects: only LLM_PROXY_UPSTREAM (D1073)
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
_OPENER.addheaders = [("User-agent", USER_AGENT)]  # replaces urllib's Python-urllib/3.x


def _error(reason: str) -> tuple[int, bytes]:
    return 502, json.dumps({"error": reason}).encode()


def _unreadable() -> tuple[int, bytes]:
    if not UNREADABLE_WARNED.is_set():
        UNREADABLE_WARNED.set()
        LOG.error("%s: set PRUEFSTAND_UID/GID to the file owner's ids", _UNREADABLE)
    return _error(_UNREADABLE)


def _headers(upstream: Upstream, fwd: Forward) -> dict[str, str] | tuple[int, bytes]:
    """Request headers with the bearer read now, or the reply when there is no usable bearer."""
    if upstream.base is None:
        return _OFFLINE
    headers = {"Content-Type": "application/json"} if fwd.body is not None else {}
    if upstream.bearer_file is not None:
        try:
            bearer = read_bearer(upstream.bearer_file)
        except PermissionError:
            return _unreadable()
        if bearer is None:
            return _OFFLINE
        headers["Authorization"] = f"Bearer {bearer}"
    headers["User-Agent"] = USER_AGENT  # last: nothing replaces it
    return headers


def forward(upstream: Upstream, fwd: Forward, timeout_s: float) -> tuple[int, bytes]:
    """Send ``fwd`` upstream; return ``(status, body)``, or a 502 error body.

    Args:
        upstream: the checked upstream; its bearer (read now) goes only into the Authorization
            header.
        fwd: method, path and body allowed by the policy.
        timeout_s: socket timeout for the call.

    Returns:
        The upstream status and body; 502 when unreachable, redirected or refusing the bearer;
        503 "gpu offline" without a host or a valid bearer file; 502 "bearer file unreadable:
        uid mismatch" when the proxy's uid cannot read the file (logged once).
    """
    headers = _headers(upstream, fwd)
    if isinstance(headers, tuple):
        return headers
    req = urllib.request.Request(  # noqa: S310 - scheme fixed to http/https by check_upstream
        f"{upstream.base}{fwd.path}", data=fwd.body, method=fwd.method, headers=headers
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
        """:func:`forward`, holding a slot for ``POST /api/chat``; 503 when none frees in time.

        Worst case for the candidate: up to ``timeout_s`` waiting for a slot plus ``timeout_s``
        for the call (95 + 95 s); its client timeout must exceed that (D1510).
        """
        if fwd.path != GENERATOR_PATH:
            return forward(upstream, fwd, timeout_s)
        if not self._slots.acquire(timeout=timeout_s):
            return 503, json.dumps({"error": "busy: generator in-flight limit"}).encode()
        try:
            return forward(upstream, fwd, timeout_s)
        finally:
            self._slots.release()
