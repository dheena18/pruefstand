"""The controller's files under ``$PRUEFSTAND_DATA_ROOT/gpu/`` (D1512).

``instance.json`` (0600: instance id, machine id, block; never an address), ``blacklist.json``
(machine ids), ``done.json`` (finished blocks), ``request.json`` (a block the owner asked for),
``leases/<pid>`` (jobs running now; a lease whose process is gone is dropped), ``signals/``
(``job-failed`` marks from the lease wrapper) and ``pre-pull.json`` (what the instance listed
before the first pull, for the instance-1 proof). The state file and the instance secret
(``secret/instance-secret.json``, D1514) have their own modules.
"""

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


def _write_json(path: Path, body: object, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(body, fh)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


@dataclass(frozen=True)
class Instance:
    """The one instance the controller owns."""

    instance_id: int
    machine_id: int
    block: int


class Files:
    """All controller files in one directory."""

    def __init__(self, root: Path) -> None:
        """``root`` = ``$PRUEFSTAND_DATA_ROOT/gpu``."""
        self.root = root

    def path(self, name: str) -> Path:
        """A file in the controller directory."""
        return self.root / name

    @property
    def secret(self) -> Path:
        """``secret/instance-secret.json``: the only file in a 0700 directory the proxy mounts."""
        return self.root / "secret" / "instance-secret.json"

    def save_instance(self, inst: Instance) -> None:
        """Record the instance (0600)."""
        body = {"instance_id": inst.instance_id, "machine_id": inst.machine_id, "block": inst.block}
        _write_json(self.path("instance.json"), body, 0o600)

    def load_instance(self) -> Instance | None:
        """The recorded instance, if any."""
        raw = _read_json(self.path("instance.json"))
        if not isinstance(raw, dict):
            return None
        try:
            return Instance(int(raw["instance_id"]), int(raw["machine_id"]), int(raw["block"]))
        except (KeyError, TypeError, ValueError):
            return None

    def save_pre_pull(self, instance_id: int, models: list[str]) -> None:
        """Record what ``instance_id`` listed before the first pull (0640, model names only)."""
        _write_json(
            self.path("pre-pull.json"), {"instance_id": instance_id, "models": models}, 0o640
        )

    def load_pre_pull(self) -> object:
        """The raw pre-pull record, or ``None``; :func:`vast.proofs.check_pre_pull` judges it."""
        return _read_json(self.path("pre-pull.json"))

    def clear_instance(self) -> None:
        """Forget the instance (after a confirmed destroy)."""
        self.path("instance.json").unlink(missing_ok=True)

    def _ints(self, name: str) -> frozenset[int]:
        raw = _read_json(self.path(name))
        return (
            frozenset(int(x) for x in raw if isinstance(x, int))
            if isinstance(raw, list)
            else frozenset()
        )

    def _add_int(self, name: str, value: int) -> None:
        _write_json(self.path(name), sorted(self._ints(name) | {value}), 0o640)

    def blacklist(self) -> frozenset[int]:
        """Blacklisted machine ids."""
        return self._ints("blacklist.json")

    def add_blacklist(self, machine_id: int) -> None:
        """Never rent this machine again."""
        self._add_int("blacklist.json", machine_id)

    def done(self) -> frozenset[int]:
        """Finished blocks."""
        return self._ints("done.json")

    def mark_done(self, block: int) -> None:
        """Record a finished block."""
        self._add_int("done.json", block)

    def request(self, block: int) -> None:
        """Ask the controller to run ``block``."""
        _write_json(self.path("request.json"), {"block": block}, 0o640)

    def pending_request(self) -> int | None:
        """The requested block, left in place; ``None`` when there is none."""
        raw = _read_json(self.path("request.json"))
        block = raw.get("block") if isinstance(raw, dict) else None
        return block if isinstance(block, int) and not isinstance(block, bool) else None

    def take_request(self) -> int | None:
        """The requested block, removing the request; ``None`` when there is none."""
        raw = _read_json(self.path("request.json"))
        self.path("request.json").unlink(missing_ok=True)
        block = raw.get("block") if isinstance(raw, dict) else None
        return block if isinstance(block, int) and not isinstance(block, bool) else None

    def leases(self) -> int:
        """Running jobs: lease files whose process is alive (stale ones are removed)."""
        alive = 0
        for lease in self.path("leases").glob("*") if self.path("leases").is_dir() else []:
            try:
                os.kill(int(lease.name), 0)
                alive += 1
            except (ValueError, ProcessLookupError):
                lease.unlink(missing_ok=True)
            except PermissionError:
                alive += 1
        return alive

    def signal_job_failed(self) -> None:
        """One failed job attempt (from the lease wrapper)."""
        sig = self.path("signals")
        sig.mkdir(parents=True, exist_ok=True)
        fd, _ = tempfile.mkstemp(dir=sig, prefix="job-failed.")
        os.close(fd)

    def take_job_failures(self) -> int:
        """Count and remove the ``job-failed`` marks."""
        sig = self.path("signals")
        marks = list(sig.glob("job-failed.*")) if sig.is_dir() else []
        for mark in marks:
            mark.unlink(missing_ok=True)
        return len(marks)
