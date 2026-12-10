"""Rogue-connector check of the dedicated GPU tunnel via the Cloudflare API (D1514).

``GET /accounts/<account>/cfd_tunnel/<tunnel>/connections`` with a token limited to Account >
Cloudflare Tunnel > Read. ``cloudflared`` opens about 4 HA connections from one connector, so the
check needs exactly **one** distinct connector id and **every** connection's ``origin_ip`` equal to
the instance's public IP (Vast API). IPs are compared in memory and never logged. An API failure
fails closed: stop at once, destroy only after 2 failures in a row (:class:`ConnectorGuard`).
"""

from enum import Enum
from typing import Literal

from vast.http_json import Transport

CF_BASE = "https://api.cloudflare.com/client/v4"
API_FAILURES_BEFORE_DESTROY = 2


class Verdict(Enum):
    """Outcome of one check."""

    OK = "ok"
    MISMATCH = "mismatch"
    API_ERROR = "api-error"


def _result(cf: Transport, account: str, tunnel: str) -> list[object] | None:
    status, body = cf("GET", f"/accounts/{account}/cfd_tunnel/{tunnel}/connections", None)
    if status != 200 or not isinstance(body, dict) or body.get("success") is not True:
        return None
    result = body.get("result")
    return result if isinstance(result, list) else None


def check_connectors(cf: Transport, account: str, tunnel: str, public_ip: str) -> Verdict:
    """One check: OK, MISMATCH (a foreign connector or connection) or API_ERROR."""
    result = _result(cf, account, tunnel)
    if result is None:
        return Verdict.API_ERROR
    clients: set[str] = set()
    ips: list[str] = []
    for client in result:
        if not isinstance(client, dict):
            return Verdict.API_ERROR
        clients.add(str(client.get("id")))
        conns = client.get("conns")
        for conn in conns if isinstance(conns, list) else []:
            if not isinstance(conn, dict):
                return Verdict.API_ERROR
            clients.add(str(conn.get("client_id")))
            ips.append(str(conn.get("origin_ip")))
    if len(clients) != 1 or not ips or any(ip != public_ip for ip in ips):
        return Verdict.MISMATCH
    return Verdict.OK


class ConnectorGuard:
    """Turns verdicts into actions; counts API failures in a row."""

    def __init__(self) -> None:
        """No failures yet."""
        self._api_failures = 0

    def decide(self, verdict: Verdict) -> Literal["ok", "stop", "destroy"]:
        """``ok``; ``stop`` (alert, release no work); ``destroy`` (and rotate the tunnel token)."""
        if verdict is Verdict.OK:
            self._api_failures = 0
            return "ok"
        if verdict is Verdict.MISMATCH:
            return "destroy"
        self._api_failures += 1
        return "destroy" if self._api_failures >= API_FAILURES_BEFORE_DESTROY else "stop"
