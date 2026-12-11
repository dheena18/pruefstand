"""The controller's Vast REST client (ADR-0022 item 5). A recording transport, no network."""

import importlib
import urllib.error
import urllib.request
from typing import Any

import pytest
from vast import http_json
from vast.vast_api import VastApi, VastApiError, check_api_key, check_template_id

KEY = "k" * 64
TEMPLATE = "0123456789abcdef0123456789abcdef"


class Recorder:
    """Answers each (method, path) from a table and records the calls."""

    def __init__(self, replies: dict[tuple[str, str], tuple[int, Any]]) -> None:
        self.replies = replies
        self.calls: list[tuple[str, str, Any]] = []

    def __call__(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        self.calls.append((method, path, body))
        return self.replies[(method, path)]


def _api(replies: dict[tuple[str, str], tuple[int, Any]]) -> tuple[VastApi, Recorder]:
    rec = Recorder(replies)
    return VastApi(rec), rec


def test_balance_reads_the_credit() -> None:
    api, rec = _api({("GET", "/users/current/"): (200, {"credit": 12.5, "email": "x"})})
    assert api.balance_usd() == 12.5
    assert rec.calls == [("GET", "/users/current/", None)]


def test_search_posts_the_query_and_returns_offers() -> None:
    api, rec = _api({("POST", "/bundles/"): (200, {"offers": [{"id": 1}]})})
    assert api.search({"q": 1}) == [{"id": 1}]
    assert rec.calls[0][2] == {"q": 1}


def test_create_uses_the_template_and_returns_the_contract() -> None:
    api, rec = _api({("PUT", "/asks/42/"): (200, {"success": True, "new_contract": 777})})
    env = {"WEB_PASSWORD": "p" * 43}
    assert api.create(42, template_id=TEMPLATE, disk_gb=100, env=env) == 777
    body = rec.calls[0][2]
    assert body == {
        "client_id": "me",
        "template_hash_id": TEMPLATE,
        "disk": 100,
        "label": "pruefstand-gpu",
        "env": env,  # per-instance values override the account's (D1514)
    }


@pytest.mark.parametrize("env", [{"lower": "x"}, {"WEB_PASSWORD": "a b"}, {"X": "a\nb"}])
def test_create_refuses_an_env_that_could_break_the_container_command(env: dict[str, str]) -> None:
    api, rec = _api({})
    with pytest.raises(ValueError, match="env"):
        api.create(42, template_id=TEMPLATE, disk_gb=100, env=env)
    assert rec.calls == []


def test_endpoints_are_read_in_memory_only() -> None:
    inst = {
        "actual_status": "running",
        "public_ipaddr": "192.0.2.5",
        "ssh_host": "s.example.test",
        "ssh_port": 4022,
    }
    api, _ = _api({("GET", "/instances/777/"): (200, {"instances": inst})})
    ep = api.endpoints(777)
    assert ep is not None
    assert (ep.public_ip, ep.ssh_host, ep.ssh_port) == ("192.0.2.5", "s.example.test", 4022)
    assert "192.0.2.5" not in repr(ep)
    assert "s.example.test" not in repr(ep)


def test_status_and_gone() -> None:
    api, _ = _api(
        {
            ("GET", "/instances/777/"): (200, {"instances": {"actual_status": "running"}}),
            ("GET", "/instances/778/"): (200, {"instances": None}),
            ("GET", "/instances/779/"): (404, {}),
        }
    )
    assert api.status(777) == "running"
    assert api.status(778) is None
    assert api.is_gone(778)
    assert api.is_gone(779)
    assert not api.is_gone(777)


def test_destroy_must_be_accepted() -> None:
    api, rec = _api(
        {
            ("DELETE", "/instances/777/"): (200, {"success": True}),
            ("DELETE", "/instances/9/"): (500, {}),
        }
    )
    api.destroy(777)
    assert rec.calls == [("DELETE", "/instances/777/", None)]
    with pytest.raises(VastApiError, match="HTTP 500"):
        api.destroy(9)


@pytest.mark.parametrize(
    "reply",
    [(401, {}), (200, []), (200, {"credit": "x"}), (200, {"credit": True})],
)
def test_bad_replies_raise_without_echoing_the_body(reply: tuple[int, Any]) -> None:
    api, _ = _api({("GET", "/users/current/"): reply})
    with pytest.raises(VastApiError) as err:
        api.balance_usd()
    assert "email" not in str(err.value)


def test_key_and_template_shapes() -> None:
    assert check_api_key(KEY) == KEY
    assert check_template_id(TEMPLATE) == TEMPLATE
    for bad in ("", "short", "k" * 64 + " ", "k" * 63 + ";"):
        with pytest.raises(ValueError, match="VAST_API_KEY"):
            check_api_key(bad)
    for bad in ("", TEMPLATE.upper(), TEMPLATE[:-1]):
        with pytest.raises(ValueError, match="VAST_TEMPLATE_ID"):
            check_template_id(bad)


def test_the_transport_ignores_environment_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    opener = importlib.reload(http_json).OPENER  # built while a proxy is in the environment
    proxies = [h for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)]
    assert all(
        getattr(h, "proxies", None) == {} for h in proxies
    )  # the empty ProxyHandler replaces the env default


class _Captured:
    def __init__(self) -> None:
        self.headers: list[dict[str, str]] = []

    def open(self, req: urllib.request.Request, timeout: float) -> Any:
        self.headers.append({k.lower(): v for k, v in req.header_items()})
        msg = "offline test"
        raise urllib.error.URLError(msg)


@pytest.mark.parametrize(("bearer", "auth"), [("k" * 40, "Bearer " + "k" * 40), (None, None)])
def test_the_transport_sends_the_bearer_only_when_given(
    monkeypatch: pytest.MonkeyPatch, bearer: str | None, auth: str | None
) -> None:
    cap = _Captured()
    monkeypatch.setattr(http_json, "OPENER", cap)
    call = http_json.https_transport("https://gpu.example.test", bearer)
    assert call("GET", "/api/version", None) == (0, None)
    (headers,) = cap.headers
    assert headers.get("authorization") == auth


def test_mapped_ports_are_the_container_port_keys() -> None:
    inst = {"ports": {"8080/tcp": [{"HostPort": "40001"}], "21434/tcp": [{"HostPort": "40002"}]}}
    api, _ = _api({("GET", "/instances/9/"): (200, {"instances": inst})})
    assert api.mapped_ports(9) == frozenset({"8080/tcp", "21434/tcp"})
    api, _ = _api({("GET", "/instances/9/"): (200, {"instances": {}})})
    assert api.mapped_ports(9) == frozenset()
