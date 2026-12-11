"""Per-instance bearer file and the Cloudflare rogue-connector check (D1514). No network."""

import stat
from pathlib import Path
from typing import Any

import pytest
from vast.connectors import CF_BASE, ConnectorGuard, Verdict, check_connectors
from vast.instance_secret import delete_secret, new_instance_env, read_bearer, write_secret

IP = "192.0.2.5"


def test_each_create_gets_a_fresh_password_in_the_env() -> None:
    bearer1, env1 = new_instance_env()
    bearer2, _ = new_instance_env()
    assert env1 == {"WEB_PASSWORD": bearer1}
    assert bearer1 != bearer2
    assert len(bearer1) >= 40


def test_the_secret_file_is_0600_atomic_and_deleted(tmp_path: Path) -> None:
    path = tmp_path / "gpu" / "instance-secret.json"
    write_secret(path, "b" * 43)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in path.parent.iterdir()] == ["instance-secret.json"]
    assert read_bearer(path) == "b" * 43
    delete_secret(path)
    assert not path.exists()
    with pytest.raises(FileNotFoundError):
        read_bearer(path)
    delete_secret(path)  # idempotent


def test_a_wider_mode_is_refused_on_read(tmp_path: Path) -> None:
    path = tmp_path / "instance-secret.json"
    write_secret(path, "b" * 43)
    path.chmod(0o644)
    with pytest.raises(PermissionError, match="0600"):
        read_bearer(path)


def _cf(result: Any, status: int = 200, *, success: bool = True) -> Any:
    def call(method: str, path: str, body: object) -> tuple[int, object]:
        assert (method, path) == ("GET", "/accounts/acc/cfd_tunnel/tun/connections")
        return status, {"success": success, "result": result}

    return call


def _conns(client: str, *ips: str) -> dict[str, Any]:
    return {"id": client, "conns": [{"client_id": client, "origin_ip": ip} for ip in ips]}


def test_one_connector_with_four_connections_from_the_instance_passes() -> None:
    cf = _cf([_conns("c1", IP, IP, IP, IP)])
    assert check_connectors(cf, "acc", "tun", IP) is Verdict.OK
    assert CF_BASE == "https://api.cloudflare.com/client/v4"


@pytest.mark.parametrize(
    "result",
    [
        [_conns("c1", IP, IP), _conns("c2", IP)],  # a second connector, even from the same IP
        [_conns("c1", IP, "198.51.100.9")],  # one connection from elsewhere
        [_conns("c1")],  # no connection at all
        [],
        [{"id": "c1", "conns": [{"client_id": "c9", "origin_ip": IP}]}],  # inconsistent ids
    ],
)
def test_anything_else_is_a_mismatch(result: Any) -> None:
    assert check_connectors(_cf(result), "acc", "tun", IP) is Verdict.MISMATCH


@pytest.mark.parametrize("cf", [_cf(None, status=500), _cf([], success=False), _cf("x")])
def test_an_api_failure_is_reported_as_such(cf: Any) -> None:
    assert check_connectors(cf, "acc", "tun", IP) is Verdict.API_ERROR


def test_the_guard_destroys_on_mismatch_and_only_after_two_api_failures() -> None:
    guard = ConnectorGuard()
    assert guard.decide(Verdict.OK) == "ok"
    assert guard.decide(Verdict.API_ERROR) == "stop"
    assert guard.decide(Verdict.OK) == "ok"  # resets the count
    assert guard.decide(Verdict.API_ERROR) == "stop"
    assert guard.decide(Verdict.API_ERROR) == "destroy"
    assert ConnectorGuard().decide(Verdict.MISMATCH) == "destroy"
