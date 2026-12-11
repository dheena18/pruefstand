"""Local processes of the noise runner: the rag-demo server and ``pruefstand run`` (D1524)."""

import subprocess
import urllib.request
from collections.abc import Mapping, Sequence
from http import HTTPStatus
from pathlib import Path
from typing import IO

REPO = Path(__file__).resolve().parents[2]


class _Process:
    def __init__(self, proc: "subprocess.Popen[bytes]", log: IO[bytes]) -> None:
        self.proc, self.log = proc, log

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.log.close()


class LocalShell:
    """Subprocesses in the repository root and ``urllib`` health checks."""

    def start(self, argv: Sequence[str], env: Mapping[str, str], log: Path) -> "_Process":
        """Start ``argv`` with stdout and stderr in ``log``."""
        log.parent.mkdir(parents=True, exist_ok=True)
        sink = log.open("ab")
        proc = subprocess.Popen(list(argv), cwd=REPO, env=dict(env), stdout=sink, stderr=sink)  # noqa: S603 - fixed argv
        return _Process(proc, sink)

    def run(self, argv: Sequence[str], env: Mapping[str, str], log: Path) -> int:
        """Run ``argv`` to completion with its output in ``log``."""
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("ab") as sink:
            done = subprocess.run(list(argv), cwd=REPO, env=dict(env), stdout=sink, stderr=sink,  # noqa: S603 - fixed argv
                                  check=False)  # fmt: skip
        return done.returncode

    def healthy(self, url: str) -> bool:
        """``GET url`` answers 200 within 5 s."""
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:  # noqa: S310 - loopback http only
                return bool(resp.status == HTTPStatus.OK)
        except (OSError, ValueError):
            return False
