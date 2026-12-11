"""The network side of the controller CLI (D1512): ``serve``, ``keygen`` and ``proof``.

``serve`` reads runner.env's values from the process environment (the systemd unit's
``EnvironmentFile``), starts the loopback forwarder (judge calls capped at 4 in flight), destroys
an instance left by an earlier run, refreshes ``controller.json`` from its own thread and ticks
until SIGTERM, which destroys a running instance. ``proof`` prints one PASS/FAIL line per
instance-1 check and never a secret, an address or an id.
"""

import os
import sys
import threading
import time

from vast.budget import load_queue
from vast.connectors import Verdict
from vast.controller import Controller
from vast.controller_config import config_from_env
from vast.controller_files import Files
from vast.controller_loop import refresh_state, run_loop
from vast.controller_state import state_path
from vast.controller_wiring import BearerSwitch, Wiring, ensure_ssh_key
from vast.forwarder import Activity, serve_forwarder
from vast.http_json import https_transport
from vast.instance_secret import read_bearer
from vast.proofs import check_pre_pull, run_proofs
from vast.remote import RemoteCommand
from vast.vast_api import VastApi

FORWARDER = ("127.0.0.1", 11434)


def _wiring(stop: threading.Event | None = None) -> tuple[Wiring, Files]:
    cfg = config_from_env(os.environ)
    switch = BearerSwitch(cfg.tunnel_base)
    wiring = Wiring(cfg, VastApi.from_key(cfg.vast_key), switch, Activity(), stop=stop)
    return wiring, Files(cfg.gpu_dir)


def serve(stop: threading.Event) -> int:
    """Run the controller until ``stop`` is set; returns 0 (a pull in flight aborts on stop)."""
    wiring, files = _wiring(stop)
    ensure_ssh_key(wiring.key)
    judges = frozenset({wiring.cfg.serve.judge})
    fwd = serve_forwarder(FORWARDER, wiring.switch, wiring.activity, judge_tags=judges)
    threading.Thread(target=fwd.serve_forever, daemon=True).start()
    ctl = Controller(wiring.deps(), load_queue(), files)
    ctl.resume(time.monotonic())
    state_file = state_path(os.environ)
    refresher = threading.Thread(
        target=refresh_state, args=(ctl, state_file, stop), kwargs={"wait": stop.wait}, daemon=True
    )
    refresher.start()
    try:
        run_loop(ctl, state_file, stop, wait=stop.wait)
    finally:
        fwd.shutdown()
    return 0


def keygen() -> int:
    """Create the controller's SSH key once and print the public key (for the Vast account)."""
    key = state_path(os.environ).parent / "ssh" / "id_ed25519"
    sys.stdout.write(ensure_ssh_key(key) + "\n")
    return 0


def proof() -> int:
    """Instance-1 proofs on the current instance; exit 1 on any FAIL."""
    wiring, files = _wiring()
    inst = files.load_instance()
    ep = wiring.api.endpoints(inst.instance_id) if inst else None
    if inst is None or ep is None:
        sys.stdout.write("FAIL no running instance\n")
        return 1
    bearer = read_bearer(files.secret)

    def probe(path: str, auth: str | None) -> int:
        headers = {"Authorization": auth} if auth else None
        status, _ = https_transport(wiring.cfg.tunnel_base, None, headers)("GET", path, None)
        return status

    code, env_out = wiring.remote(ep).run(RemoteCommand.TEMPLATE_ENV)
    lines = run_proofs(
        env_out=env_out if code == 0 else b"",
        ports=wiring.api.mapped_ports(inst.instance_id),
        probe=probe,
        bearer=bearer,
        pre_pull=check_pre_pull(files.load_pre_pull(), inst.instance_id),
    )
    verdict = wiring.connectors(ep.public_ip)
    ok = verdict is Verdict.OK
    lines.append("PASS connector check" if ok else f"FAIL connector check: {verdict.name}")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0 if all(line.startswith("PASS") for line in lines) else 1
