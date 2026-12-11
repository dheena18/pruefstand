"""Per-instance bearer (WEB_PASSWORD) in the create path (D1514). No network."""

import re
import stat
from pathlib import Path

import pytest
from vast.instance_secret import (
    create_instance,
    delete_secret,
    new_instance_env,
    read_bearer,
    write_secret,
)
from vast.vast_api import VastApiError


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


class Api:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.env: dict[str, str] = {}

    def create(self, offer_id: int, *, template_id: str, disk_gb: int, env: dict[str, str]) -> int:
        self.env = env
        if self.fail:
            msg = "vast create: HTTP 500"
            raise VastApiError(msg)
        return 777


def test_create_instance_writes_the_secret_then_creates_with_it(tmp_path: Path) -> None:
    path = tmp_path / "gpu" / "secret" / "instance-secret.json"
    api = Api()
    assert create_instance(api, 42, template_id="t" * 32, disk_gb=100, secret=path) == 777
    assert read_bearer(path) == api.env["WEB_PASSWORD"]
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_a_failed_create_leaves_no_secret(tmp_path: Path) -> None:
    path = tmp_path / "secret" / "instance-secret.json"
    with pytest.raises(VastApiError):
        create_instance(Api(fail=True), 42, template_id="t" * 32, disk_gb=100, secret=path)
    assert not path.exists()


def test_the_bearer_matches_the_proxy_contract() -> None:
    bearer, _ = new_instance_env()
    assert re.fullmatch(r"[A-Za-z0-9._~+/=-]{32,256}", bearer)  # llm_proxy_upstream.BEARER_RE
