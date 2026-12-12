"""Free checks before any paid action (D1512, D1514; owner, block 1 attempt 3).

Instance 4 of block 1 failed twice for reasons these two read-only calls show without renting
anything:

* :func:`check_ingress`: ``GET /accounts/<account>/cfd_tunnel/<tunnel>/configurations`` (the
  existing Cloudflare Tunnel **Read** token). The dedicated GPU tunnel must route exactly one
  public hostname, the configured GPU host, to ``http://localhost:21434`` (Caddy serves plain http
  there, ADR-0022; ``https://`` gives "first record does not look like a TLS handshake"), with no
  path, followed by the ``http_status:404`` catch-all and nothing else (the tunnel is dedicated,
  D1514: a second route widens what a stolen tunnel token can impersonate).
* :func:`check_account_env`: ``GET /secrets/`` (Vast account environment variables, names only
  are kept). An account-level ``WEB_PASSWORD`` wins over the per-instance one we send at create,
  so Caddy refuses our bearer with 401.

Each returns ``None`` when the check passes, else a reason class that never holds a hostname, an
id or a value. Both fail closed: an API error is a failed check.
"""

from typing import Protocol

from vast.http_json import Transport
from vast.vast_api import VastApiError

EXPECTED_SERVICE = "http://localhost:21434"
CATCH_ALL = "http_status:404"
CADDY_ENV_NAME = "WEB_PASSWORD"  # the base image's Caddy bearer variable


def _ingress(cf: Transport, account: str, tunnel: str) -> list[object] | str | None:
    status, body = cf("GET", f"/accounts/{account}/cfd_tunnel/{tunnel}/configurations", None)
    if status != 200 or not isinstance(body, dict) or body.get("success") is not True:
        return "cf-api-error"
    result = body.get("result")
    config = result.get("config") if isinstance(result, dict) else None
    rules = config.get("ingress") if isinstance(config, dict) else None
    return rules if isinstance(rules, list) else None


def check_ingress(cf: Transport, account: str, tunnel: str, host: str) -> str | None:
    """``None`` when the tunnel routes only ``host`` -> :data:`EXPECTED_SERVICE`, else a reason.

    Reasons: ``cf-api-error``, ``no-remote-config``, ``extra-rule``, ``no-catch-all``,
    ``wrong-hostname``, ``path-set``, ``wrong-service``.
    """
    rules = _ingress(cf, account, tunnel)
    if isinstance(rules, str):
        return rules
    if not rules or not all(isinstance(r, dict) for r in rules):
        return "no-remote-config"
    if len(rules) != 2:  # the GPU route and the catch-all, nothing else
        return "extra-rule"
    route, last = rules
    assert isinstance(route, dict)  # noqa: S101 - checked above
    assert isinstance(last, dict)  # noqa: S101
    if last.get("service") != CATCH_ALL or last.get("hostname") or last.get("path"):
        return "no-catch-all"
    return _route_reason(route, host)


def _route_reason(route: dict[str, object], host: str) -> str | None:
    if str(route.get("hostname", "")).lower() != host.lower():
        return "wrong-hostname"
    if route.get("path"):
        return "path-set"
    return None if route.get("service") == EXPECTED_SERVICE else "wrong-service"


class EnvNames(Protocol):
    """What :func:`check_account_env` needs from :class:`vast.vast_api.VastApi`."""

    def account_env_names(self) -> frozenset[str]:
        """Names of the account's environment variables."""


def check_account_env(api: EnvNames) -> str | None:
    """``None`` when the Vast account holds no ``WEB_PASSWORD``; else a reason class."""
    try:
        names = api.account_env_names()
    except VastApiError:
        return "vast-env-unreadable"
    return "account-web-password" if CADDY_ENV_NAME in names else None
