"""The controller's real wiring, offline parts (D1512): forwarder switch, SSH key, deps."""

import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from vast import controller_wiring
from vast.controller_config import config_from_env
from vast.controller_files import Files, Instance
from vast.controller_wiring import BearerSwitch, Wiring, ensure_ssh_key
from vast.forwarder import Activity
from vast.ready import ReadyError, StoppingError
from vast.vast_api import VastApi

ENV = {
    "VAST_API_KEY": "v" * 64,
    "VAST_TEMPLATE_ID": "0123456789abcdef0123456789abcdef",
    "PRUEFSTAND_GPU_TUNNEL_HOST": "gpu.example.test",
    "PRUEFSTAND_CF_API_TOKEN": "c" * 40,
    "PRUEFSTAND_CF_ACCOUNT_ID": "a" * 32,
    "PRUEFSTAND_CF_TUNNEL_ID": "01234567-89ab-cdef-0123-456789abcdef",
}


def test_the_forwarder_is_offline_until_a_bearer_is_set_and_again_after() -> None:
    switch = BearerSwitch("https://gpu.example.test")
    assert switch("GET", "/api/version", None) == (503, b'{"error":"gpu offline"}')
    switch.set("b" * 43)
    assert switch._send is not None
    switch.set(None)
    assert switch("GET", "/api/version", None)[0] == 503


def test_an_existing_ssh_key_is_reused_not_regenerated(tmp_path: Path) -> None:
    key = tmp_path / "ssh" / "id_ed25519"
    key.parent.mkdir()
    key.write_text("private", encoding="utf-8")
    key.with_suffix(".pub").write_text("ssh-ed25519 AAAA pruefstand-vast\n", encoding="utf-8")
    assert ensure_ssh_key(key) == "ssh-ed25519 AAAA pruefstand-vast"
    assert key.read_text(encoding="utf-8") == "private"


def test_deps_are_built_without_any_network_call(tmp_path: Path) -> None:
    cfg = config_from_env({**ENV, "PRUEFSTAND_DATA_ROOT": str(tmp_path)})
    calls: list[str] = []

    def transport(method: str, path: str, body: object) -> tuple[int, object]:
        calls.append(path)
        return 500, None

    wiring = Wiring(cfg, VastApi(transport), BearerSwitch(cfg.tunnel_base), Activity())
    deps = wiring.deps()
    assert deps.template_id == cfg.template_id
    assert deps.last_activity() is None
    assert wiring.key == tmp_path / "gpu" / "ssh" / "id_ed25519"
    assert calls == []


def test_ready_refuses_at_once_once_the_service_stops(tmp_path: Path) -> None:
    cfg = config_from_env({**ENV, "PRUEFSTAND_DATA_ROOT": str(tmp_path)})
    stop = threading.Event()
    stop.set()
    api = VastApi(lambda method, path, body: (500, None))
    wiring = Wiring(cfg, api, BearerSwitch(cfg.tunnel_base), Activity(), stop=stop)
    with pytest.raises(StoppingError, match="stopping"):
        wiring.ready("b" * 43)


class _Instance:
    """Scripted instance behind the tunnel: version auth, listings, and every call made."""

    def __init__(self, tags: list[str]) -> None:
        self.tags = tags
        self.calls: list[str] = []

    def transport(self, base: str, bearer: str | None) -> Callable[..., tuple[int, object]]:
        del base

        def call(method: str, path: str, body: object) -> tuple[int, object]:
            del body
            self.calls.append(f"{method} {path}")
            if path == "/api/version":
                return (200, {}) if bearer else (401, None)
            if path == "/api/tags":
                return 200, {"models": [{"name": t} for t in self.tags]}
            return 200, {"models": []}

        return call


@pytest.mark.parametrize("tags", [["llama3.2:1b"], []])
def test_the_ready_check_records_the_listing_before_the_first_pull(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tags: list[str]
) -> None:
    cfg = config_from_env({**ENV, "PRUEFSTAND_DATA_ROOT": str(tmp_path)})
    files = Files(cfg.gpu_dir)
    files.save_instance(Instance(1001, 11, 1))
    inst = _Instance(tags)
    monkeypatch.setattr(controller_wiring, "https_transport", inst.transport)
    monkeypatch.setattr(controller_wiring, "pull_all", _no_pull)
    api = VastApi(lambda method, path, body: (500, None))
    wiring = Wiring(cfg, api, BearerSwitch(cfg.tunnel_base), Activity())
    if tags:
        with pytest.raises(ReadyError, match=r"unexpected model before the first pull") as err:
            wiring.ready("b" * 43)
        assert "(1 listed)" in str(err.value)
        assert "llama3.2" not in str(err.value)  # the alert gets a count; names stay local
    else:
        with pytest.raises(_PulledError):
            wiring.ready("b" * 43)
    assert files.load_pre_pull() == {"instance_id": 1001, "models": tags}
    assert inst.calls[-2:] == ["GET /api/tags", "GET /api/ps"]


class _PulledError(Exception):
    """The ready check reached the pull."""


def _no_pull(*args: object, **kwargs: object) -> None:
    raise _PulledError
