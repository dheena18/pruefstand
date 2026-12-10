"""Idle destroy: copy ONLY /var/log/ollama.log, destroy (never stop), confirm gone (D1512)."""

import inspect
import json
from pathlib import Path
from typing import Any

import pytest
from vast import remote, teardown
from vast.gpu_mem import parse_nvidia_smi, write_gpu_mem
from vast.remote import OLLAMA_LOG, Remote, RemoteCommand, SshTarget, ssh_argv
from vast.teardown import copy_log, destroy_and_confirm
from vast.vast_api import VastApiError

NOW = "20261210T140000Z"


class Box:
    """Records remote commands; answers the log."""

    def __init__(self, log: bytes = b'[GIN] | 200 | GET "/api/version"\n') -> None:
        self.log = log
        self.argvs: list[list[str]] = []

    def __call__(self, argv: list[str], timeout_s: float) -> tuple[int, bytes]:
        self.argvs.append(argv)
        return 0, self.log


def _remote(box: Box) -> Remote:
    return Remote(
        SshTarget("ssh.example.test", 40022), runner=box, key=Path("/k"), known_hosts=Path("/kh")
    )


def test_only_four_fixed_remote_commands_exist_and_only_two_read_a_file() -> None:
    assert OLLAMA_LOG == "/var/log/ollama.log"
    assert {c.name for c in RemoteCommand} == {
        "READ_OLLAMA_LOG",
        "RESTART_OLLAMA",
        "GPU_MEMORY",
        "TEMPLATE_ENV",
    }
    assert RemoteCommand.READ_OLLAMA_LOG.value == f"cat {OLLAMA_LOG}"
    assert RemoteCommand.GPU_MEMORY.value.startswith(
        "nvidia-smi --query-gpu=index,memory.used,memory.total"
    )
    reads = [c for c in RemoteCommand if "/" in c.value]
    assert reads == [RemoteCommand.READ_OLLAMA_LOG, RemoteCommand.TEMPLATE_ENV]
    assert RemoteCommand.TEMPLATE_ENV.value.split(" | ")[0] == "tr '\\0' '\\n' < /proc/1/environ"


def test_no_other_log_path_appears_in_the_controller_sources() -> None:
    for module in (remote, teardown):
        src = inspect.getsource(module).replace("PORTAL_CONFIG", "")  # an env name, not a log
        for forbidden in ("caddy", "portal", "onstart", "boot", "/var/log/portal", "supervisor/"):
            assert forbidden not in src.lower().replace("boot timeout", ""), (module, forbidden)


def test_copy_log_writes_the_log_and_runs_only_the_log_command(tmp_path: Path) -> None:
    box = Box()
    path = copy_log(_remote(box), tmp_path, NOW)
    assert path == tmp_path / f"{NOW}-ollama.log"
    assert path.read_bytes() == box.log
    (argv,) = box.argvs
    assert argv[-1] == "cat /var/log/ollama.log"


def test_ssh_is_batch_mode_with_its_own_known_hosts() -> None:
    argv = ssh_argv(
        SshTarget("ssh.example.test", 40022), RemoteCommand.RESTART_OLLAMA, Path("/k"), Path("/kh")
    )
    assert argv[0] == "ssh"
    assert "BatchMode=yes" in argv
    assert "UserKnownHostsFile=/kh" in argv
    assert argv[argv.index("-p") + 1] == "40022"
    assert argv[-1] == "supervisorctl restart ollama"
    assert "ssh.example.test" not in repr(SshTarget("ssh.example.test", 1))


def test_remote_refuses_anything_but_a_remote_command() -> None:
    with pytest.raises(TypeError):
        _remote(Box()).run("cat /var/log/portal/caddy.log")


class Api:
    def __init__(self, destroy_ok: list[bool], gone: list[bool]) -> None:
        self.destroy_ok = destroy_ok
        self.gone = gone
        self.calls: list[str] = []

    def destroy(self, instance_id: int) -> None:
        self.calls.append("destroy")
        if not self.destroy_ok.pop(0):
            msg = "vast destroy: HTTP 500"
            raise VastApiError(msg)

    def is_gone(self, instance_id: int) -> bool:
        self.calls.append("gone?")
        return self.gone.pop(0) if len(self.gone) > 1 else self.gone[0]


def test_destroy_retries_and_waits_until_the_api_confirms() -> None:
    api = Api([False, True], [False, False, True])
    assert destroy_and_confirm(api, 7, sleep=lambda _s: None, polls=5) is True
    assert api.calls == ["destroy", "destroy", "gone?", "gone?", "gone?"]


def test_destroy_not_confirmed_is_reported() -> None:
    api = Api([True], [False])
    assert destroy_and_confirm(api, 7, sleep=lambda _s: None, polls=3) is False


def test_no_stop_call_exists() -> None:
    src: Any = inspect.getsource(teardown)
    assert "stop" not in src.replace("never stop", "")


def test_gpu_memory_is_parsed_and_written_without_ids(tmp_path: Path) -> None:
    figures = parse_nvidia_smi(b"0, 20100, 24576\n1, 12000, 24576\n")
    assert figures == {
        "gpu0_used_mib": 20100,
        "gpu0_total_mib": 24576,
        "gpu1_used_mib": 12000,
        "gpu1_total_mib": 24576,
    }
    assert parse_nvidia_smi(b"garbage\n") == {}
    path = tmp_path / "gpu-mem.json"
    write_gpu_mem(path, figures, "2026-12-10T14:00:00Z")
    assert json.loads(path.read_text("utf-8")) == {"updated_at": "2026-12-10T14:00:00Z", **figures}
    assert oct(path.stat().st_mode & 0o777) == "0o640"
