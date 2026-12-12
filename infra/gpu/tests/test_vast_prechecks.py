"""Free checks before any paid action (owner, block 1 attempt 3).

Instance 4 failed twice for reasons a free API call would have shown: the dedicated tunnel's
public hostname pointed at ``https://localhost:21434`` (Caddy serves plain http there) and the
account-level ``WEB_PASSWORD`` overrode the per-instance one. Now the tunnel's ingress must be
exactly the GPU hostname -> ``http://localhost:21434`` plus the ``http_status:404`` catch-all, and
the Vast account must hold no ``WEB_PASSWORD``, at request time (before any create) and again
before READY.
"""

from typing import Any

import pytest
from vast.prechecks import EXPECTED_SERVICE, check_account_env, check_ingress
from vast.vast_api import VastApi

HOST = "gpu.pruefstand.test"
ACCOUNT, TUNNEL = "a" * 32, "0f0e0d0c-0b0a-4900-8800-070605040302"
GOOD = [{"hostname": HOST, "service": EXPECTED_SERVICE}, {"service": "http_status:404"}]


def _cf(ingress: object, *, status: int = 200, success: bool = True) -> Any:
    seen: list[str] = []

    def call(method: str, path: str, body: object) -> tuple[int, object]:
        seen.append(f"{method} {path}")
        assert body is None
        return status, {"success": success, "result": {"config": {"ingress": ingress}}}

    call.seen = seen  # type: ignore[attr-defined]  # test probe: the recorded paths
    return call


def test_the_expected_service_is_plain_http_on_caddys_port() -> None:
    assert EXPECTED_SERVICE == "http://localhost:21434"


def test_the_dedicated_route_alone_passes() -> None:
    cf = _cf(GOOD)
    assert check_ingress(cf, ACCOUNT, TUNNEL, HOST) is None
    assert cf.seen == [f"GET /accounts/{ACCOUNT}/cfd_tunnel/{TUNNEL}/configurations"]


def test_the_hostname_is_compared_without_case() -> None:
    rules = [{"hostname": HOST.upper(), "service": EXPECTED_SERVICE}, GOOD[1]]
    assert check_ingress(_cf(rules), ACCOUNT, TUNNEL, HOST) is None


@pytest.mark.parametrize(
    ("ingress", "reason"),
    [
        ([{"hostname": HOST, "service": "https://localhost:21434"}, GOOD[1]], "wrong-service"),
        ([{"hostname": HOST, "service": "http://localhost:11434"}, GOOD[1]], "wrong-service"),
        ([{"hostname": HOST, "service": "http://127.0.0.1:21434"}, GOOD[1]], "wrong-service"),
        ([{"hostname": HOST, "service": EXPECTED_SERVICE, "path": "/api"}, GOOD[1]], "path-set"),
        ([{"hostname": "other.pruefstand.test", "service": EXPECTED_SERVICE}, GOOD[1]],
         "wrong-hostname"),
        ([GOOD[0], {"hostname": "demo.pruefstand.test", "service": "http://127.0.0.1:18000"},
          GOOD[1]], "extra-rule"),
        ([GOOD[0]], "extra-rule"),
        ([GOOD[0], {"service": "http_status:503"}], "no-catch-all"),
        ([], "no-remote-config"),
        (None, "no-remote-config"),
        ([GOOD[0], "x"], "no-remote-config"),
    ],
)  # fmt: skip
def test_any_other_ingress_fails_with_a_reason_class(ingress: object, reason: str) -> None:
    got = check_ingress(_cf(ingress), ACCOUNT, TUNNEL, HOST)
    assert got == reason
    assert "pruefstand.test" not in (got or "")


@pytest.mark.parametrize("status", [403, 200, 0])
def test_a_failed_cloudflare_call_fails_closed(status: int) -> None:
    cf = _cf(GOOD, status=status, success=False)
    assert check_ingress(cf, ACCOUNT, TUNNEL, HOST) == "cf-api-error"


def _vast(status: int, body: object) -> VastApi:
    def call(method: str, path: str, sent: object) -> tuple[int, object]:
        assert (method, path, sent) == ("GET", "/secrets/", None)
        return status, body

    return VastApi(call)


def test_no_account_web_password_passes() -> None:
    api = _vast(200, {"secrets": {"CF_TUNNEL_TOKEN": "x" * 40}})
    assert check_account_env(api) is None


def test_an_account_web_password_fails() -> None:
    api = _vast(200, {"secrets": {"WEB_PASSWORD": "y" * 40, "CF_TUNNEL_TOKEN": "x"}})
    assert check_account_env(api) == "account-web-password"


@pytest.mark.parametrize(("status", "body"), [(403, {}), (200, {"secrets": []}), (200, [])])
def test_an_unreadable_account_env_fails_closed(status: int, body: object) -> None:
    assert check_account_env(_vast(status, body)) == "vast-env-unreadable"


def test_the_names_come_back_without_values() -> None:
    api = _vast(200, {"secrets": {"WEB_PASSWORD": "secret-value-" * 4}})
    names = api.account_env_names()
    assert names == frozenset({"WEB_PASSWORD"})
    assert "secret-value" not in repr(names)
