"""The controller's real side effects, composed into :class:`vast.controller_deps.Deps` (D1512).

Vast REST (:class:`vast.vast_api.VastApi`), the instance through the dedicated tunnel (bearer per
instance, D1514), Vast SSH with the controller's own key (log copy, Ollama restart, GPU memory,
the template-env proof), the Cloudflare read-only connector check, alerts, the gpu.lock probe and
the loopback forwarder's bearer. Nothing here logs an address, an id or a secret.
"""

import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from vast.alerts import AlertSink
from vast.connectors import CF_BASE, Verdict, check_connectors
from vast.controller_config import Config
from vast.controller_deps import Deps
from vast.controller_files import Files
from vast.forwarder import Activity, Sender, https_sender
from vast.gpu_lock import lock_is_free, lock_path
from vast.gpu_mem import parse_nvidia_smi, write_gpu_mem
from vast.http_json import Transport, https_transport
from vast.prechecks import check_ingress
from vast.ready import (
    ReadyError,
    StoppingError,
    check_auth,
    check_digests,
    check_placement,
    models_present,
    preload,
    pull_all,
)
from vast.remote import Remote, RemoteCommand, SshTarget, subprocess_runner
from vast.teardown import copy_log, destroy_and_confirm
from vast.vast_api import Endpoints, VastApi

GITHUB_API = "https://api.github.com"
PULL_ATTEMPTS = 40  # each /api/pull call may end at the tunnel's 100 s window; Ollama resumes
DESTROY_POLLS = 30
_OFFLINE = (503, b'{"error":"gpu offline"}')


class BearerSwitch:
    """The forwarder's :data:`Sender`: offline (503) until the controller sets a READY bearer."""

    def __init__(self, base: str) -> None:
        """Forward to ``base`` once a bearer is set."""
        self._base = base
        self._lock = threading.Lock()
        self._send: Sender | None = None

    def set(self, bearer: str | None) -> None:
        """Use ``bearer`` from now on; ``None`` = offline."""
        with self._lock:
            self._send = https_sender(self._base, bearer) if bearer else None

    def __call__(self, method: str, path: str, body: bytes | None) -> tuple[int, bytes]:
        """Forward, or 503 "gpu offline" while no instance is READY."""
        with self._lock:
            send = self._send
        return send(method, path, body) if send else _OFFLINE


def ensure_ssh_key(key: Path) -> str:
    """Create the controller's ed25519 key once (0600, no passphrase); return the public key."""
    if not key.exists():
        key.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        argv = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "pruefstand-vast", "-f"]
        subprocess.run([*argv, str(key)], check=True, timeout=30)  # noqa: S603 - fixed argv
    return key.with_suffix(".pub").read_text(encoding="utf-8").strip()


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


class Wiring:
    """Builds the side-effect callables for one controller process."""

    def __init__(
        self, cfg: Config, api: VastApi, switch: BearerSwitch, activity: Activity,
        *, stop: threading.Event | None = None,
    ) -> None:  # fmt: skip
        """Bind the config, the Vast client, the forwarder switch, its clock and the stop event."""
        self.cfg, self.api, self.switch, self.activity = cfg, api, switch, activity
        self.stop = stop or threading.Event()
        self.key = cfg.gpu_dir / "ssh" / "id_ed25519"
        transport = https_transport(GITHUB_API, cfg.alert_token) if cfg.alert_token else None
        self.alerts = AlertSink(
            repo=cfg.alert_repo, transport=transport, fallback=cfg.gpu_dir / "alerts.jsonl"
        )

    def remote(self, ep: Endpoints) -> Remote:
        """SSH to the instance with the controller's key and its own known-hosts file."""
        target = SshTarget(host=ep.ssh_host, port=ep.ssh_port)
        known = self.cfg.gpu_dir / "ssh" / "known_hosts"
        return Remote(target, runner=subprocess_runner, key=self.key, known_hosts=known)

    def ready(self, bearer: str) -> None:
        """Auth, pulls, digests, preload, placement (raises ReadyError / DigestMismatchError).

        A set stop event raises :class:`StoppingError` before the first call and between pulls.
        """
        if self.stop.is_set():
            msg = "stopping"
            raise StoppingError(msg)
        authed = https_transport(self.cfg.tunnel_base, bearer)
        check_auth(authed, https_transport(self.cfg.tunnel_base, None))
        self._require_no_models(authed)
        pull_all(authed, self.cfg.serve, attempts=PULL_ATTEMPTS, stopping=self.stop.is_set)
        check_digests(authed, self.cfg.serve)
        preload(authed, self.cfg.serve)
        check_placement(authed, self.cfg.serve)

    def _require_no_models(self, authed: Transport) -> None:
        """Record the listing for the proof; any model before our first pull is a ReadyError."""
        present = models_present(authed)
        files = Files(self.cfg.gpu_dir)
        inst = files.load_instance()
        files.save_pre_pull(inst.instance_id if inst else 0, present)
        if present:  # the alert gets a count only: the names come from an untrusted instance
            msg = f"unexpected model before the first pull ({len(present)} listed)"
            raise ReadyError(msg)

    def heartbeat(self, bearer: str) -> int:
        """HTTP status of ``GET /api/version`` with the bearer (200 = alive, 0 = no answer)."""
        status, _ = https_transport(self.cfg.tunnel_base, bearer)("GET", "/api/version", None)
        return status

    def connectors(self, public_ip: str) -> Verdict:
        """The Cloudflare connector check for the dedicated tunnel."""
        cf = https_transport(CF_BASE, self.cfg.cf_token)
        return check_connectors(cf, self.cfg.cf_account, self.cfg.cf_tunnel, public_ip)

    def ingress(self) -> str | None:
        """The tunnel ingress pre-check (:func:`vast.prechecks.check_ingress`)."""
        cf = https_transport(CF_BASE, self.cfg.cf_token)
        return check_ingress(cf, self.cfg.cf_account, self.cfg.cf_tunnel, self.cfg.tunnel_host)

    def teardown(self, instance_id: int, ep: Endpoints | None) -> bool:
        """Copy ``ollama.log`` (if reachable), destroy, and wait for the API to confirm."""
        if ep is not None:
            copy_log(self.remote(ep), self.cfg.gpu_dir / "logs", _stamp())
        return destroy_and_confirm(self.api, instance_id, sleep=time.sleep, polls=DESTROY_POLLS)

    def restart_ollama(self, ep: Endpoints) -> None:
        """``supervisorctl restart ollama`` over SSH."""
        self.remote(ep).run(RemoteCommand.RESTART_OLLAMA)

    def gpu_mem(self, ep: Endpoints) -> None:
        """Refresh ``gpu-mem.json`` for the bench (D1512)."""
        code, out = self.remote(ep).run(RemoteCommand.GPU_MEMORY)
        figures = parse_nvidia_smi(out) if code == 0 else {}
        if figures:
            write_gpu_mem(self.cfg.gpu_dir / "gpu-mem.json", figures, _stamp())

    def deps(self) -> Deps:
        """Everything the state machine calls."""
        return Deps(
            api=self.api,
            template_id=self.cfg.template_id,
            ready=self.ready,
            connectors=self.connectors,
            heartbeat=self.heartbeat,
            pause=self.stop.wait,
            ingress=self.ingress,
            teardown=self.teardown,
            restart_ollama=self.restart_ollama,
            gpu_mem=self.gpu_mem,
            alert=self.alerts.send,
            set_bearer=self.switch.set,
            last_activity=lambda: self.activity.last,
            lock_free=lambda: lock_is_free(lock_path()),
        )
