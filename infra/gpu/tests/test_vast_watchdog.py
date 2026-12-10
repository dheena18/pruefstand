"""ADR-0022 / D1505 CPU tests: the instance-side watchdog (``infra/gpu/vast/onstart.sh``).

The VM sends an authenticated ``GET /api/version`` every minute; job requests count too. Only
requests that reach Ollama (behind Caddy's bearer check) appear in its log, from ``127.0.0.1``.
With no such request for the idle limit (20 min in production, seconds here) the instance
destroys itself through the Vast API with its own ``CONTAINER_API_KEY``, which never appears in
a process argument list. Stubs only: no network.
"""

import subprocess
import time
from pathlib import Path

from gpu_testkit import GPU_DIR
from vm_testkit import Stubs, bash

ONSTART = GPU_DIR / "vast" / "onstart.sh"
KEY = "k3y-For.Test_only"
GIN = '[GIN] 2026/12/10 - 14:03:22 | 200 |      12.3µs |       127.0.0.1 | {m}      "{p}"\n'


def _fake_curl(stubs: Stubs, code: str) -> None:
    """A curl that logs args and stdin (the -K config) and answers ``code``."""
    script = (
        "#!/usr/bin/env bash\n"
        f'echo "curl $*" >> {stubs.log}\n'
        f'sed "s/^/curl-stdin /" >> {stubs.log}\n'
        f"printf '%s' {code}\n"
    )
    (stubs.bin / "curl").write_text(script, encoding="utf-8")
    (stubs.bin / "curl").chmod(0o755)


def _start(tmp_path: Path, stubs: Stubs, cid: str = "4242", idle: int = 2) -> subprocess.Popen[str]:
    log = tmp_path / "ollama.log"
    log.touch()
    env = {
        "PATH": str(stubs.bin),
        "CONTAINER_ID": cid,
        "CONTAINER_API_KEY": KEY,
        "PRUEFSTAND_WATCHDOG_IDLE_S": str(idle),
        "PRUEFSTAND_WATCHDOG_TICK_S": "0.2",
        "PRUEFSTAND_OLLAMA_LOG": str(log),
        "PRUEFSTAND_WATCHDOG_DIR": str(tmp_path / "state"),
        "PRUEFSTAND_VAST_API": "https://vast.invalid/api/v0",
    }
    return subprocess.Popen(  # noqa: S603 - fixed argv, restricted PATH
        [bash(), str(ONSTART)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )


def _append(tmp_path: Path, method: str, path: str) -> None:
    with (tmp_path / "ollama.log").open("a", encoding="utf-8") as fh:
        fh.write(GIN.format(m=method, p=path))


def _finish(proc: subprocess.Popen[str], timeout: float = 15) -> str:
    out, _ = proc.communicate(timeout=timeout)
    return out


def test_no_request_for_the_idle_limit_destroys_the_instance_once(
    tmp_path: Path, stubs: Stubs
) -> None:
    _fake_curl(stubs, "200")
    proc = _start(tmp_path, stubs)
    out = _finish(proc)
    assert proc.returncode == 0, out
    calls = stubs.calls("curl")
    assert len(calls) == 1
    assert "-X DELETE" in calls[0]
    assert calls[0].endswith("https://vast.invalid/api/v0/instances/4242/")
    assert "destroy accepted" in out


def test_the_key_goes_through_stdin_never_argv_or_output(tmp_path: Path, stubs: Stubs) -> None:
    _fake_curl(stubs, "200")
    proc = _start(tmp_path, stubs)
    out = _finish(proc)
    assert KEY not in "\n".join(stubs.calls("curl"))
    assert stubs.calls("curl-stdin") == [f'curl-stdin header = "Authorization: Bearer {KEY}"']
    assert KEY not in out


def test_heartbeats_and_job_requests_keep_the_instance_alive(tmp_path: Path, stubs: Stubs) -> None:
    _fake_curl(stubs, "200")
    proc = _start(tmp_path, stubs, idle=2)
    for i in range(12):
        _append(tmp_path, "GET" if i % 2 else "POST", "/api/version" if i % 2 else "/api/chat")
        time.sleep(0.3)
    assert not stubs.calls("curl")  # 3.6 s, idle limit 2 s: still alive
    out = _finish(proc)
    assert proc.returncode == 0, out
    assert len(stubs.calls("curl")) == 1  # destroyed once the requests stopped


def test_requests_that_need_no_token_do_not_count(tmp_path: Path, stubs: Stubs) -> None:
    _fake_curl(stubs, "200")
    proc = _start(tmp_path, stubs, idle=2)
    for _ in range(4):
        _append(tmp_path, "GET", "/api/tags")  # the image's own boot probe
        _append(tmp_path, "GET", "/.well-known/security.txt")  # Caddy's no-auth paths
        time.sleep(0.3)
    out = _finish(proc)
    assert proc.returncode == 0, out
    assert len(stubs.calls("curl")) == 1


def test_a_refused_destroy_is_retried_on_the_next_tick(tmp_path: Path, stubs: Stubs) -> None:
    _fake_curl(stubs, "500")
    proc = _start(tmp_path, stubs, idle=1)
    time.sleep(2.5)
    proc.terminate()
    out = _finish(proc)
    assert len(stubs.calls("curl")) >= 2
    assert "destroy refused (HTTP 500)" in out


def test_without_a_numeric_container_id_it_stops_without_calling_the_api(
    tmp_path: Path, stubs: Stubs
) -> None:
    _fake_curl(stubs, "200")
    proc = _start(tmp_path, stubs, cid="42; rm -rf /")
    out = _finish(proc)
    assert proc.returncode == 2
    assert "CONTAINER_ID" in out
    assert not stubs.calls("curl")
