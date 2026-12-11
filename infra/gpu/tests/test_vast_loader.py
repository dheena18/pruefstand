"""ADR-0022 / D1505 CPU tests: the template's on-start loader (``infra/gpu/vast/loader.sh``).

In Jupyter launch mode the on-start field replaces the image's own startup, so the loader must
verify ``onstart.sh`` against the pinned SHA-256, start it in the background and ``exec`` the
image's startup (``/opt/instance-tools/bin/entrypoint.sh``) as its last line. Vast stores the
field itself as ``/root/onstart.sh`` (the image's boot moves it to ``/onstart.sh``), so the
loader never writes there. Runs with stubs only: no network, no real instance.
"""

import hashlib
import os
import shlex
import subprocess
import time
from pathlib import Path

import pytest
from gpu_testkit import GPU_DIR
from vm_testkit import Stubs, bash

LOADER = GPU_DIR / "vast" / "loader.sh"
COMMIT = "a" * 40
BODY = '#!/usr/bin/env bash\necho onstart-ran > "$MARK"\n'


def _fake_curl(stubs: Stubs, body: str) -> None:
    """A curl that logs its args and writes ``body`` to the ``-o`` path."""
    script = (
        "#!/usr/bin/env bash\n"
        f'echo "curl $*" >> {stubs.log}\n'
        'out=""; while [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done\n'
        f"printf '%s' {shlex.quote(body)} > \"$out\"\n"
    )
    (stubs.bin / "curl").write_text(script, encoding="utf-8")
    (stubs.bin / "curl").chmod(0o755)


def _run(
    tmp_path: Path, stubs: Stubs, sha: str, commit: str = COMMIT
) -> subprocess.CompletedProcess[str]:
    stubs.link("sha256sum", Path("/usr/bin/sha256sum"))
    stubs.link("nohup", Path("/usr/bin/nohup"))
    startup = tmp_path / "entrypoint.sh"
    startup.write_text(f'#!/usr/bin/env bash\necho "startup $*" >> {stubs.log}\n', encoding="utf-8")
    startup.chmod(0o755)
    env = {
        "PATH": str(stubs.bin),
        "LOADER_COMMIT": commit,
        "LOADER_SHA256": sha,
        "PRUEFSTAND_LOADER_DIR": str(tmp_path / "opt"),
        "PRUEFSTAND_ONSTART_LOG": str(tmp_path / "onstart.log"),
        "VAST_IMAGE_STARTUP": str(startup),
        "MARK": str(tmp_path / "mark"),
    }
    return subprocess.run(  # noqa: S603 - fixed argv, restricted PATH
        [bash(), str(LOADER)], env=env, capture_output=True, text=True, timeout=20, check=False
    )


def _wait_for(path: Path) -> bool:
    for _ in range(50):
        if path.exists():
            return True
        time.sleep(0.1)
    return False


def test_a_matching_hash_starts_onstart_in_the_background_and_execs_the_image_startup(
    tmp_path: Path, stubs: Stubs
) -> None:
    _fake_curl(stubs, BODY)
    res = _run(tmp_path, stubs, hashlib.sha256(BODY.encode()).hexdigest())
    assert res.returncode == 0, res.stderr
    assert _wait_for(tmp_path / "mark")
    calls = stubs.calls()
    assert calls[-1].strip() == "startup"  # exec'd the image's own startup, nothing after it
    url = (
        f"https://raw.githubusercontent.com/dheena18/pruefstand/{COMMIT}/infra/gpu/vast/onstart.sh"
    )
    assert any(url in c for c in stubs.calls("curl"))


def test_a_wrong_hash_never_runs_onstart_or_the_startup(tmp_path: Path, stubs: Stubs) -> None:
    _fake_curl(stubs, BODY + "# tampered\n")
    res = _run(tmp_path, stubs, hashlib.sha256(BODY.encode()).hexdigest())
    assert res.returncode == 1
    assert "sha256" in res.stderr
    assert not stubs.calls("startup")
    assert not (tmp_path / "mark").exists()


@pytest.mark.parametrize(
    ("commit", "sha"),
    [("main", "b" * 64), ("A" * 40, "b" * 64), (COMMIT, "b" * 63), (COMMIT, "x" * 64), ("", "")],
)
def test_pins_that_are_not_exact_hex_are_refused_before_any_download(
    tmp_path: Path, stubs: Stubs, commit: str, sha: str
) -> None:
    _fake_curl(stubs, BODY)
    res = _run(tmp_path, stubs, sha, commit=commit)
    assert res.returncode == 1
    assert not stubs.calls("curl")
    assert not stubs.calls("startup")


def test_the_loader_shape_keeps_the_image_startup_last_and_off_root_onstart() -> None:
    text = LOADER.read_text(encoding="utf-8")
    lines = [
        ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")
    ]
    assert lines[-1] == 'exec "${VAST_IMAGE_STARTUP:-/opt/instance-tools/bin/entrypoint.sh}"'
    assert not any("/root/onstart.sh" in ln for ln in lines)  # Vast's own copy of this field
    assert "pyworker" not in text
    assert "start_server" not in text  # the image's pyworker.sh greps /root/onstart.sh for both
    assert os.access(LOADER, os.R_OK)
