"""B1 (D1522): ``standin.sh`` arguments and refusals (stub docker/curl), and a live check."""

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest
import standin_plan as sp

SCRIPT = Path(sp.__file__).parent / "standin" / "standin.sh"
CFG = sp.load()


def _run(tmp: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp / "calls.log"
    for name, body in {
        "docker": f'echo "docker $*" >> {log}; echo cid',
        "curl": f'echo "curl $*" >> {log}; echo \'{{"version": "0.40.18"}}\'',
    }.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    full = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp)}
    full |= {"PRUEFSTAND_PYTHON": sys.executable, **env}
    return subprocess.run(  # noqa: S603 - fixed argv
        ["bash", str(SCRIPT), *args],  # noqa: S607 - bash from PATH
        env=full,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_up_runs_the_pinned_image_unprivileged_on_loopback_only(tmp_path: Path) -> None:
    res = _run(tmp_path, "up")
    assert res.returncode == 0, res.stderr
    (call,) = [
        c for c in (tmp_path / "calls.log").read_text().splitlines() if c.startswith("docker")
    ]
    assert f"-p 127.0.0.1:{CFG.port}:11434" in call
    assert f" {CFG.image} serve" in call
    assert "--security-opt no-new-privileges --cap-drop ALL" in call
    assert f"--user {os.getuid()}:{os.getgid()}" in call
    assert f"-v {tmp_path}/.cache/pruefstand-standin:/models" in call
    assert "standin: up on http://127.0.0.1:21434" in res.stdout


@pytest.mark.parametrize(
    ("url", "why"),
    [
        ("http://127.0.0.1:11434", "executor's model port"),
        ("http://localhost:11434/", "executor's model port"),
        ("https://gpu.example.org", "loopback only"),
        ("http://10.0.0.5:21434", "loopback only"),
    ],
)
def test_any_url_but_a_loopback_stand_in_is_refused(tmp_path: Path, url: str, why: str) -> None:
    res = _run(tmp_path, "status", STANDIN_URL=url)
    assert res.returncode == 64
    assert why in res.stderr
    assert not (tmp_path / "calls.log").exists()  # refused before any request


def test_usage(tmp_path: Path) -> None:
    assert _run(tmp_path, "nope").returncode == 64


@pytest.mark.live
def test_live_stand_in_serves_every_catalogue_tag() -> None:
    """Needs a loaded stand-in (``make standin-up``); STANDIN_URL overrides the default URL."""
    url = os.environ.get("STANDIN_URL", f"http://127.0.0.1:{CFG.port}")
    with urllib.request.urlopen(f"{url}/api/tags", timeout=10) as resp:  # noqa: S310 - loopback
        tags = resp.read().decode("utf-8")
    import gpu_catalogue as cat  # noqa: PLC0415 - only the live test needs the catalogue

    assert sp.problems(CFG, cat.ollama_entries(), tags) == []
    body = {
        "model": "gemma3:12b",
        "messages": [{"role": "user", "content": "Antworte nur mit dem Wort: Kündigung"}],
        "stream": False,
        "think": False,
        "options": {"num_predict": 8},
    }
    req = urllib.request.Request(  # noqa: S310 - loopback
        f"{url}/api/chat",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 - loopback
        answer = json.loads(resp.read())
    assert answer["model"] == "gemma3:12b"
    assert answer["message"]["content"].strip()
