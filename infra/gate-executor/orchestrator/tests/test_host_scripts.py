"""install_runner.sh and check-host.sh (T6.2a S9, D1090) with stubbed system commands."""

import json
import os
import stat
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

HOST = Path(__file__).resolve().parents[2] / "host"
OK_STUBS = {
    "id": 'case "$1" in -un) echo pruefstand;; -nG) echo "pruefstand docker";; esac',
    "getent": "echo docker:x:999:pruefstand,owner",
    "stat": 'echo "660 pruefstand"',
    "systemctl": "exit 0",
    "curl": "echo '{\"models\": []}'",
    "df": 'printf "Filesystem 1K Used Available Use Mounted\\n/dev/x 1 1 52428800 1%% /mnt\\n"',
    "ssh": "exit 0",
    "ip": 'echo "    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0"',
    "docker": "echo 10.231.0.0/24",
    "ss": 'printf "L 0 1 127.0.0.1:11434 0.0.0.0:*\\nL 0 1 172.17.0.1:11434 0.0.0.0:*\\n"',
}


def _bin(tmp: Path, overrides: dict[str, str]) -> Path:
    bin_dir = tmp / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in {**OK_STUBS, **overrides}.items():
        path = bin_dir / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return bin_dir


def _check(
    tmp: Path, gpu: str | None = "READY", **overrides: str
) -> subprocess.CompletedProcess[str]:
    state = tmp / "data" / "gpu" / "controller.json"  # D1521 controller state, fresh now
    if gpu is not None:
        state.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(UTC).replace(microsecond=0).isoformat()
        state.write_text(json.dumps({"state": gpu, "updated_at": now}), encoding="utf-8")
    lock = tmp / "lock"
    lock.mkdir(exist_ok=True)
    (lock / "gpu.lock").write_text("", encoding="utf-8")
    data = tmp / "data"
    data.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "PATH": f"{_bin(tmp, overrides)}:{os.environ['PATH']}",
        "LOCK_DIR": str(lock),
        "PRUEFSTAND_DATA_ROOT": str(data),
        "OWNER_USER": "owner",
    }
    return subprocess.run(  # noqa: S603 - fixed argv
        ["bash", str(HOST / "check-host.sh")],  # noqa: S607 - bash from PATH
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_healthy_host_passes_every_check(tmp_path: Path) -> None:
    res = _check(tmp_path)
    assert res.returncode == 0, res.stdout
    rows = [line.split(",", 2) for line in res.stdout.splitlines()]
    assert {r[1] for r in rows} == {"OK"}
    assert len(rows) == 12
    assert ["gpu", "OK", "gpu online (READY)"] in rows


@pytest.mark.parametrize(
    ("gpu", "detail"),
    [(None, "gpu offline (no controller state)"), ("IDLE", "gpu offline (controller IDLE)")],
)
def test_an_offline_gpu_is_reported_and_skips_the_model_endpoint_checks(
    tmp_path: Path, gpu: str | None, detail: str
) -> None:
    # D1521: the on-demand GPU is normally down; that is no host failure
    res = _check(tmp_path, gpu=gpu, curl="exit 7", ss="true")
    assert res.returncode == 0, res.stdout
    rows = {r[0]: r[1:] for r in (line.split(",", 2) for line in res.stdout.splitlines())}
    assert rows["gpu"] == ["OK", detail]
    assert rows["tunnel"] == ["OK", "skipped: gpu offline"]
    assert rows["tunnel-binds"] == ["OK", "skipped: gpu offline"]


def test_a_stale_controller_state_is_offline(tmp_path: Path) -> None:
    res = _check(tmp_path, gpu=None)
    state = tmp_path / "data" / "gpu" / "controller.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    old = (datetime.now(UTC) - timedelta(minutes=30)).replace(microsecond=0).isoformat()
    state.write_text(json.dumps({"state": "READY", "updated_at": old}), encoding="utf-8")
    res = _check(tmp_path, gpu=None)
    gpu_row = next(line for line in res.stdout.splitlines() if line.startswith("gpu,"))
    assert gpu_row.startswith("gpu,OK,gpu offline (controller state 30 min old")


@pytest.mark.parametrize(
    ("stub", "body", "check"),
    [
        ("getent", "echo docker:x:999:pruefstand,owner,intruder", "docker-members"),
        ("stat", 'echo "666 pruefstand"', "gpu-lock"),
        ("systemctl", "exit 3", "units"),
        ("ss", 'printf "LISTEN 0 128 0.0.0.0:11434 0.0.0.0:*\\n"', "tunnel-binds"),
        ("docker", "echo 10.99.0.0/24", "proxy-egress"),
        ("df", 'printf "h\\n/dev/x 1 1 1024 1%% /mnt\\n"', "data-root"),
        ("id", 'case "$1" in -un) echo dheena;; -nG) echo "dheena";; esac', "user"),
    ],
)
def test_each_failure_is_a_fail_row_and_exit_1(
    tmp_path: Path, stub: str, body: str, check: str
) -> None:
    res = _check(tmp_path, **{stub: body})
    assert res.returncode == 1
    failed = [line.split(",", 2)[0] for line in res.stdout.splitlines() if ",FAIL," in line]
    assert check in failed


def _install(tmp: Path, **env_extra: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PATH": f"{_bin(tmp, {})}:{os.environ['PATH']}",
        "INSTALL_DRY_RUN": "1",
        "RUNNER_VERSION": "2.300.0",
        "RUNNER_SHA256": "0" * 64,
        **env_extra,
    }
    return subprocess.run(  # noqa: S603 - fixed argv
        ["bash", str(HOST / "install_runner.sh")],  # noqa: S607 - bash from PATH
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_install_is_persistent_auto_updating_and_never_takes_a_token_argument(
    tmp_path: Path,
) -> None:
    res = _install(tmp_path)
    assert res.returncode == 0, res.stderr
    config = next(line for line in res.stdout.splitlines() if "./config.sh" in line)
    assert "--labels a40" in config
    code = "\n".join(
        line
        for line in (HOST / "install_runner.sh").read_text("utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    for forbidden in ("--ephemeral", "--disableupdate", "--token", "--unattended"):
        assert forbidden not in res.stdout
        assert forbidden not in code
    assert "sha256sum -c" in res.stdout
    assert "actions-runner-linux-x64-2.300.0.tar.gz" in res.stdout


@pytest.mark.parametrize(
    "env",
    [{"RUNNER_VERSION": "latest"}, {"RUNNER_SHA256": "abc"}],
)
def test_install_needs_a_pinned_version_and_hash(tmp_path: Path, env: dict[str, str]) -> None:
    assert _install(tmp_path, **env).returncode == 2


def test_install_refuses_another_user(tmp_path: Path) -> None:
    (_bin(tmp_path, {"id": "echo dheena"}))
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "INSTALL_DRY_RUN": "1"}
    res = subprocess.run(  # noqa: S603 - fixed argv
        ["bash", str(HOST / "install_runner.sh")],  # noqa: S607 - bash from PATH
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 2
    assert "pruefstand" in res.stderr


def test_install_refuses_a_runner_dir_the_unit_does_not_use(tmp_path: Path) -> None:
    # the systemd unit hard-codes /home/pruefstand/pruefstand/runner (WorkingDirectory, ExecStart)
    res = _install(tmp_path, RUNNER_DIR=str(tmp_path / "elsewhere"))
    assert res.returncode == 2
    assert "pruefstand-runner.service" in res.stderr


@pytest.mark.parametrize(
    "text", ["not json", '{"state": "READY", "updated_at": "2026-12-10T12:00:00"}']
)
def test_an_unreadable_controller_state_is_offline(tmp_path: Path, text: str) -> None:
    state = tmp_path / "data" / "gpu" / "controller.json"
    state.parent.mkdir(parents=True)
    state.write_text(text, encoding="utf-8")
    res = _check(tmp_path, gpu=None)
    assert "gpu,OK,gpu offline (unreadable controller state)" in res.stdout.splitlines()


@pytest.mark.parametrize("state", ["evil@host.example", "READY.x", "ready", ""])
def test_an_unexpected_state_string_is_never_printed(tmp_path: Path, state: str) -> None:
    res = _check(tmp_path, gpu=state)  # Opus #300 blocker 2: same rule as gpu_state.py
    assert "gpu,OK,gpu offline (controller state unknown)" in res.stdout.splitlines()
    assert "@" not in res.stdout


@pytest.mark.parametrize("offset", ["+0000", "+00:00", "Z", "+01:00"])
def test_the_offsets_python_accepts_are_read(tmp_path: Path, offset: str) -> None:
    # Opus #300 minor (a): bash and Python read the same timestamps
    state = tmp_path / "data" / "gpu" / "controller.json"
    state.parent.mkdir(parents=True)
    hours = 1 if offset == "+01:00" else 0
    local = datetime.now(UTC) + timedelta(hours=hours)
    stamp = local.replace(microsecond=0, tzinfo=None).isoformat() + offset
    state.write_text(json.dumps({"state": "READY", "updated_at": stamp}), encoding="utf-8")
    res = _check(tmp_path, gpu=None)
    assert "gpu,OK,gpu online (READY)" in res.stdout.splitlines()
