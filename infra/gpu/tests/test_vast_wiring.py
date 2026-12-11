"""The controller's real wiring, offline parts (D1512): forwarder switch, SSH key, deps."""

import threading
from pathlib import Path

import pytest
from vast.controller_config import config_from_env
from vast.controller_wiring import BearerSwitch, Wiring, ensure_ssh_key
from vast.forwarder import Activity
from vast.ready import StoppingError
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
