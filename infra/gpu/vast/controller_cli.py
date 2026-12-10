"""``python -m vast.controller_cli`` (ADR-0022 item 5, D1512): the GPU controller's commands.

* ``serve``: the systemd service (``pruefstand-gpu-controller``, user ``pruefstand``). It starts the
  loopback forwarder on ``127.0.0.1:11434``, ticks the state machine every minute and refreshes
  ``controller.json`` from its own thread (a pull can block a tick for many minutes). On stop it
  destroys a running instance. An instance recorded by an earlier run is destroyed at start.
* ``request <block>``: ask for a block (the owner, or the lead's runbook step).
* ``lease -- <cmd…>``: run a GPU job under a lease (keeps the instance; a failure feeds the ladder).
* ``status``: ``<STATE> online=yes|no``; exit 0 only when online.
* ``keygen``: create the controller's SSH key once and print the public key for the Vast account.
* ``proof``: the instance-1 proofs (:mod:`vast.proofs`, connector check); exit 1 on any FAIL.
"""

import argparse
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from vast.controller_files import Files
from vast.controller_loop import refresh_state, run_loop
from vast.controller_serve import keygen, proof, serve
from vast.controller_state import is_online, read_state, state_path

__all__ = ["main", "refresh_state", "run_loop"]


def _now() -> datetime:
    return datetime.now(UTC)


def _gpu_dir() -> Path:
    return state_path(os.environ).parent


def _lease(cmd: list[str]) -> int:
    files = Files(_gpu_dir())
    lease = files.path("leases") / str(os.getpid())
    lease.parent.mkdir(parents=True, exist_ok=True)
    lease.touch(mode=0o640)
    try:
        code = subprocess.run(cmd, check=False).returncode  # noqa: S603 - the caller's own job
    finally:
        lease.unlink(missing_ok=True)
    if code != 0:
        files.signal_job_failed()
    return code


def _status() -> int:
    path = state_path(os.environ)
    got = read_state(path)
    if got is None:
        sys.stdout.write("no controller state\n")
        return 1
    online = is_online(path, _now())
    sys.stdout.write(f"{got[0].value} online={'yes' if online else 'no'}\n")
    return 0 if online else 1


def _serve() -> int:
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    return serve(stop)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vast.controller_cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("serve", "status", "keygen", "proof"):
        sub.add_parser(name)
    sub.add_parser("request").add_argument("block", type=int)
    sub.add_parser("lease").add_argument("job", nargs=argparse.REMAINDER)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command; returns the exit code."""
    args = _parser().parse_args(argv)
    if args.cmd == "request":
        Files(_gpu_dir()).request(args.block)
        return 0
    if args.cmd == "lease":
        job = list(args.job[1:] if args.job[:1] == ["--"] else args.job)
        return _lease(job) if job else 64
    if args.cmd == "status":
        return _status()
    if args.cmd == "serve":
        return _serve()
    return keygen() if args.cmd == "keygen" else proof()


if __name__ == "__main__":
    sys.exit(main())
