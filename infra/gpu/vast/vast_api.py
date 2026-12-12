"""The controller's Vast REST client (ADR-0022 item 5, D1511).

Calls: ``GET /users/current/`` (credit), ``GET /secrets/`` (account env names, values dropped),
``POST /bundles/`` (offer search), ``PUT /asks/<offer>/`` (create from the private template),
``GET /instances/<id>/`` (status, endpoints, mapped ports), ``DELETE /instances/<id>/`` (destroy,
never stop). The key (``VAST_API_KEY``, runner.env) is sent
only as a bearer header by :func:`http_json.https_transport`. Errors name the call and the HTTP
status, never a body.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from vast.http_json import Transport, https_transport

VAST_BASE = "https://console.vast.ai/api/v0"
LABEL = "pruefstand-gpu"
_KEY_RE = re.compile(r"[A-Za-z0-9_-]{32,128}")
_TEMPLATE_RE = re.compile(r"[0-9a-f]{32}")
_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_ENV_VALUE = re.compile(r"[A-Za-z0-9._~+/=-]{1,256}")


@dataclass(frozen=True)
class Endpoints:
    """Where the instance is, from the API; kept in memory only and hidden from the repr."""

    public_ip: str = field(repr=False)
    ssh_host: str = field(repr=False)
    ssh_port: int


class VastApiError(RuntimeError):
    """A Vast call failed or answered something unexpected."""


def check_api_key(key: str) -> str:
    """``key`` when it has the D1509 shape; ``ValueError`` naming ``VAST_API_KEY`` otherwise."""
    if not _KEY_RE.fullmatch(key):
        msg = "VAST_API_KEY is missing or malformed"
        raise ValueError(msg)
    return key


def check_template_id(template: str) -> str:
    """``template`` when it is 32 lowercase hex; ``ValueError`` naming ``VAST_TEMPLATE_ID``."""
    if not _TEMPLATE_RE.fullmatch(template):
        msg = "VAST_TEMPLATE_ID is missing or malformed"
        raise ValueError(msg)
    return template


class VastApi:
    """Thin typed wrapper over a :data:`Transport`."""

    def __init__(self, transport: Transport) -> None:
        """Use ``transport`` for every call."""
        self._call = transport

    @classmethod
    def from_key(cls, key: str) -> "VastApi":
        """A client on the real API with a checked key."""
        return cls(https_transport(VAST_BASE, check_api_key(key)))

    def _ok(self, what: str, method: str, path: str, body: object = None) -> dict[str, Any]:
        status, reply = self._call(method, path, body)
        if not 200 <= status < 300 or not isinstance(reply, dict):
            msg = f"vast {what}: HTTP {status}"
            raise VastApiError(msg)
        return reply

    def balance_usd(self) -> float:
        """The account credit in USD."""
        credit = self._ok("balance", "GET", "/users/current/").get("credit")
        if not isinstance(credit, int | float) or isinstance(credit, bool):
            msg = "vast balance: no numeric credit"
            raise VastApiError(msg)
        return float(credit)

    def account_env_names(self) -> frozenset[str]:
        """Names of the account's environment variables; the values are dropped at once."""
        secrets = self._ok("account env", "GET", "/secrets/").get("secrets")
        if not isinstance(secrets, dict):
            msg = "vast account env: no secrets map"
            raise VastApiError(msg)
        return frozenset(str(name) for name in secrets)

    def search(self, query: dict[str, Any]) -> list[dict[str, Any]]:
        """Raw offers for ``query`` (filtered again by :mod:`vast.offers`)."""
        offers = self._ok("search", "POST", "/bundles/", query).get("offers")
        return [o for o in offers if isinstance(o, dict)] if isinstance(offers, list) else []

    def create(self, offer_id: int, *, template_id: str, disk_gb: int, env: dict[str, str]) -> int:
        """Rent ``offer_id`` from the private template with per-instance ``env``; returns the id.

        ``env`` (e.g. the per-instance ``WEB_PASSWORD``, D1514) overrides the template value; an
        account-level variable of the same name wins over it (block 1, attempt 3), so the
        controller creates nothing while the account holds one (:mod:`vast.prechecks`). Names are
        upper-case identifiers and values plain token characters, because Vast turns them into
        ``-e NAME=value`` options.

        Raises:
            ValueError: for an env name or value outside those shapes (nothing is sent).
        """
        if any(not _ENV_NAME.fullmatch(k) or not _ENV_VALUE.fullmatch(v) for k, v in env.items()):
            msg = "create env: names A-Z0-9_ and values of token characters only"
            raise ValueError(msg)
        body = {
            "client_id": "me",
            "template_hash_id": template_id,
            "disk": disk_gb,
            "label": LABEL,
            "env": dict(env),
        }
        contract = self._ok("create", "PUT", f"/asks/{int(offer_id)}/", body).get("new_contract")
        if not isinstance(contract, int) or isinstance(contract, bool):
            msg = "vast create: no instance id in the reply"
            raise VastApiError(msg)
        return contract

    def _instance(self, instance_id: int) -> tuple[int, dict[str, Any] | None]:
        status, reply = self._call("GET", f"/instances/{int(instance_id)}/", None)
        inst = reply.get("instances") if isinstance(reply, dict) else None
        return status, inst if isinstance(inst, dict) else None

    def status(self, instance_id: int) -> str | None:
        """``actual_status`` (e.g. ``loading``, ``running``), or ``None`` when no instance."""
        _, inst = self._instance(instance_id)
        value = inst.get("actual_status") if inst else None
        return value if isinstance(value, str) else None

    def endpoints(self, instance_id: int) -> Endpoints | None:
        """Public IP and SSH host/port of a running instance, or ``None`` while unknown."""
        _, inst = self._instance(instance_id)
        if not inst:
            return None
        ip, host, port = inst.get("public_ipaddr"), inst.get("ssh_host"), inst.get("ssh_port")
        if not (isinstance(ip, str) and isinstance(host, str) and isinstance(port, int)):
            return None
        return Endpoints(public_ip=ip.strip(), ssh_host=host, ssh_port=port)

    def mapped_ports(self, instance_id: int) -> frozenset[str]:
        """The instance's mapped container ports (``"21434/tcp"`` …; host ports are dropped)."""
        _, inst = self._instance(instance_id)
        ports = inst.get("ports") if inst else None
        return frozenset(str(k) for k in ports) if isinstance(ports, dict) else frozenset()

    def is_gone(self, instance_id: int) -> bool:
        """True when the API confirms the instance no longer exists (404 or empty)."""
        status, inst = self._instance(instance_id)
        return status == 404 or (status == 200 and inst is None)

    def destroy(self, instance_id: int) -> None:
        """Destroy (never stop) the instance; raises unless the API accepts."""
        self._ok("destroy", "DELETE", f"/instances/{int(instance_id)}/")
