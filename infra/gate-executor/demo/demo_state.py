"""State of the public demo on the VM (T8.5 S6, UI13-11; D1402): ``pin.json`` and ``deployed.json``.

Both files live in the state directory ``/var/lib/pruefstand/demo`` and are written **only** by
``demo-nightly.yml`` (CLAUDE.md section 1 rule 8: never by hand):

* ``deployed.json`` ``{"current": {tag, digest, at} | null, "history": [{tag, digest, at}]}``
  (oldest first, the last ``HISTORY`` deploys), written by ``record`` after a passed smoke;
* ``pin.json`` ``{tag, digest, until}``, written by ``pin_previous`` (dispatch ``mode: pin``: the
  deploy before the current one, for ``PIN_DAYS`` days) and removed by ``unpin``. A pin whose
  ``until`` is in the future wins over the latest release; an expired one is ignored;
* ``disabled.json`` ``{since}``, the kill switch (dispatch ``mode: disable``, removed by
  ``enable``). The flag file ``/run/demo/disabled`` sits on a tmpfs that every recreate
  (deploy, rollback, reboot) empties, so this record is the source of truth: while it exists
  ``choose`` deploys nothing and every ``demo-nightly.yml`` run re-applies the flag. A
  malformed record counts as disabled (fail closed).
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from resolve_demo_ready import DIGEST, TAG, Outcome, Release

PIN = "pin.json"
DEPLOYED = "deployed.json"
DISABLED = "disabled.json"
HISTORY = 20
PIN_DAYS = 14
MAX_BYTES = 1_000_000


class StateError(Exception):
    """A state file is malformed, or ``pin`` has no earlier deploy to go back to."""


@dataclass(frozen=True)
class Decision:
    """``action`` is ``deploy`` or ``none``; ``release`` is the target; ``note`` is one line."""

    action: str
    release: Release | None
    note: str


def _read(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    if path.stat().st_size > MAX_BYTES:
        msg = f"{path.name} is larger than 1 MB"
        raise StateError(msg)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        msg = f"{path.name} is not JSON"
        raise StateError(msg) from exc
    if not isinstance(value, dict):
        msg = f"{path.name} is not a JSON object"
        raise StateError(msg)
    return value


def _write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def parse_release(raw: object, name: str) -> Release:
    """``{tag, digest}`` checked against the tag and digest patterns.

    Raises:
        StateError: not an object, or a bad tag or digest.
    """
    if not isinstance(raw, dict):
        msg = f"{name}: entry is not an object"
        raise StateError(msg)
    tag, digest = raw.get("tag"), raw.get("digest")
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        msg = f"{name}: bad tag {tag!r}"
        raise StateError(msg)
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        msg = f"{name}: bad digest"
        raise StateError(msg)
    return Release(tag, digest)


def _aware(stamp: object, name: str) -> datetime:
    try:
        moment = datetime.fromisoformat(str(stamp))
    except ValueError as exc:
        msg = f"{name}: bad time {stamp!r}"
        raise StateError(msg) from exc
    if moment.tzinfo is None:
        msg = f"{name}: time without a zone"
        raise StateError(msg)
    return moment


def active_pin(state: Path, now: datetime) -> Release | None:
    """The pinned release while ``until`` is in the future, else ``None``.

    Raises:
        StateError: ``pin.json`` is malformed.
    """
    raw = _read(state / PIN)
    if raw is None:
        return None
    release = parse_release(raw, PIN)
    return release if _aware(raw.get("until"), PIN) > now else None


def _history(state: Path) -> tuple[Release | None, list[dict[str, object]]]:
    raw = _read(state / DEPLOYED) or {}
    current = raw.get("current")
    history = raw.get("history")
    entries = [e for e in history if isinstance(e, dict)] if isinstance(history, list) else []
    return (None if current is None else parse_release(current, DEPLOYED)), entries


def deployed(state: Path) -> Release | None:
    """The release the demo runs now (``deployed.json`` ``current``); ``None`` before the first.

    Raises:
        StateError: ``deployed.json`` is malformed.
    """
    return _history(state)[0]


def record(state: Path, release: Release, now: datetime) -> None:
    """Make ``release`` the current one and append it to the history (last ``HISTORY`` kept).

    Raises:
        StateError: ``deployed.json`` is malformed.
    """
    _, history = _history(state)
    entry: dict[str, object] = {"tag": release.tag, "digest": release.digest, "at": now.isoformat()}
    _write(state / DEPLOYED, {"current": entry, "history": [*history, entry][-HISTORY:]})


def pin_previous(state: Path, now: datetime) -> Release:
    """Pin the deploy before the current one for ``PIN_DAYS`` days (dispatch ``mode: pin``).

    Raises:
        StateError: there is no earlier deploy with another digest, or a file is malformed.
    """
    current, history = _history(state)
    earlier = [parse_release(e, DEPLOYED) for e in history]
    previous = [r for r in earlier if current is None or r.digest != current.digest]
    if not previous:
        msg = "nothing to pin: deployed.json has no earlier deploy with another digest"
        raise StateError(msg)
    target = previous[-1]
    until = (now + timedelta(days=PIN_DAYS)).isoformat()
    _write(state / PIN, {"tag": target.tag, "digest": target.digest, "until": until})
    return target


def unpin(state: Path) -> bool:
    """Remove ``pin.json``; ``True`` if there was one."""
    path = state / PIN
    if not path.exists():
        return False
    path.unlink()
    return True


def set_disabled(state: Path, now: datetime) -> None:
    """Record the kill switch (dispatch ``mode: disable``)."""
    _write(state / DISABLED, {"since": now.isoformat()})


def clear_disabled(state: Path) -> bool:
    """Remove the kill-switch record; ``True`` if there was one."""
    path = state / DISABLED
    if not path.exists():
        return False
    path.unlink()
    return True


def is_disabled(state: Path) -> bool:
    """Whether the kill switch is on; a malformed record counts as on (fail closed)."""
    try:
        return _read(state / DISABLED) is not None
    except StateError:
        return True


def choose(
    outcome: Outcome, pin: Release | None, current: Release | None, *, disabled: bool = False
) -> Decision:
    """Deploy the pin if any, else the demo-ready release, unless it already runs or is disabled.

    While ``disabled`` nothing is deployed, not even a pin, until ``enable``.

    >>> d = "sha256:" + "a" * 64
    >>> choose(Outcome(Release("v1.0.0", d), "ok"), None, Release("v1.0.0", d)).action
    'none'
    """
    if disabled:
        return Decision("none", None, f"demo disabled (kill switch); no deploy; {outcome.note}")
    target = pin if pin is not None else outcome.release
    note = outcome.note if pin is None else f"pinned to {pin.tag} ({outcome.note})"
    if target is None:
        return Decision("none", None, note)
    if current is not None and current.digest == target.digest:
        return Decision("none", target, f"{target.tag} already deployed; {note}")
    return Decision("deploy", target, note)
