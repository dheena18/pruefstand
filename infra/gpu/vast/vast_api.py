"""The controller's Vast REST client (ADR-0022 item 5, D1511).

Calls: ``GET /users/current/`` (credit), ``POST /bundles/`` (offer search), ``PUT /asks/<offer>/``
(create from the private template), ``GET /instances/<id>/`` (status), ``DELETE /instances/<id>/``
(destroy, never stop). The key (``VAST_API_KEY``, runner.env) is sent only as a bearer header by
:func:`http_json.https_transport`. Errors name the call and the HTTP status, never a body.
"""

import re
from typing import Any

from vast.http_json import Transport, https_transport

VAST_BASE = "https://console.vast.ai/api/v0"
LABEL = "pruefstand-gpu"
_KEY_RE = re.compile(r"[A-Za-z0-9_-]{32,128}")
_TEMPLATE_RE = re.compile(r"[0-9a-f]{32}")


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

    def search(self, query: dict[str, Any]) -> list[dict[str, Any]]:
        """Raw offers for ``query`` (filtered again by :mod:`vast.offers`)."""
        offers = self._ok("search", "POST", "/bundles/", query).get("offers")
        return [o for o in offers if isinstance(o, dict)] if isinstance(offers, list) else []

    def create(self, offer_id: int, *, template_id: str, disk_gb: int) -> int:
        """Rent ``offer_id`` from the private template; returns the new instance id."""
        body = {"client_id": "me", "template_hash_id": template_id, "disk": disk_gb, "label": LABEL}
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

    def is_gone(self, instance_id: int) -> bool:
        """True when the API confirms the instance no longer exists (404 or empty)."""
        status, inst = self._instance(instance_id)
        return status == 404 or (status == 200 and inst is None)

    def destroy(self, instance_id: int) -> None:
        """Destroy (never stop) the instance; raises unless the API accepts."""
        self._ok("destroy", "DELETE", f"/instances/{int(instance_id)}/")
