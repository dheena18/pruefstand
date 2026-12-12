"""Ready check of a new instance before any job is released (ADR-0022 items 5/8, D1512).

In order: the bearer opens ``/api/version`` and no token is refused; ``/api/tags`` and ``/api/ps``
list no model at all (:func:`models_present`; the template leaves ``OLLAMA_MODEL`` unset, and an
image that pulled something by itself is caught here, before our first pull); the serve set is
pulled (``/api/pull`` with ``stream: false`` again and again: a pull longer than the tunnel's 100 s
window gets a 524, and Ollama resumes the partial blobs on the next call); every ``/api/tags``
digest equals the catalogue pin, and a different **judge** digest is a STOP (owner correction 7:
report before anything judged runs); the models are preloaded generator -> judge -> bge-m3 with
exactly the catalogue options (D1504); ``/api/ps`` shows all three fully in VRAM.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import gpu_catalogue as cat
from vast.http_json import Transport

STAGE_AUTH = "ready:auth"
STAGE_WAIT = "ready:wait"  # no 200 within the start-up window (controller, D1512)
STAGE_AUTH_ANON = "ready:auth-anon"
STAGE_PRE_PULL = "ready:pre-pull"
STAGE_PRELOAD = "ready:preload"


class ReadyError(RuntimeError):
    """The instance is not ready; the ladder decides what happens next."""


class StoppingError(ReadyError):
    """The service is stopping: abort between attempts; never a host failure (no blacklist)."""


def _never() -> bool:
    return False


class TunnelHttpError(ReadyError):
    """An HTTP or auth error on the tunnel route: stop, never blacklist the host (D1512).

    Carries only ``stage`` and ``status`` (0 = no answer), never a host or a body.
    """

    def __init__(self, stage: str, status: int) -> None:
        """``stage`` e.g. ``ready:auth``; ``status`` the HTTP code."""
        super().__init__(f"{stage}: HTTP {status}")
        self.stage, self.status = stage, status


class AnonymousAccessError(ReadyError):
    """The instance answered ``/api/version`` without a token: a template or host fault, BREAKER.

    Never a tunnel stop: the route works, the instance itself is open (D1512).
    """

    def __init__(self) -> None:
        """A fixed message: no host, no body."""
        super().__init__(f"{STAGE_AUTH_ANON}: served without a token")


class DigestMismatchError(ReadyError):
    """A served digest differs from the catalogue pin: BREAKER, never retried on another host.

    Another host pulls the same registry blob, so a retry cannot help, and the served digests are
    part of the eval fingerprint (``judge_serving``): a recreated instance in the middle of a block
    must serve exactly the same models (D1512).
    """


class JudgeDigestError(DigestMismatchError):
    """The judge digest differs from the pinned one: stop and report before any judged run."""


@dataclass(frozen=True)
class ServeSet:
    """The three models resident during a block."""

    generator: str
    judge: str
    embed: str

    def ordered(self) -> list[tuple[str, str]]:
        """``(role, tag)`` in preload order (D1504)."""
        return [("generator", self.generator), ("judge", self.judge), ("embed", self.embed)]

    def check(self) -> "ServeSet":
        """Raise :class:`ReadyError` unless each tag is in the catalogue with its role."""
        for role, tag in self.ordered():
            try:
                entry = cat.by_tag(tag)
            except (cat.UsageError, SystemExit) as err:
                msg = f"{tag} is not in the catalogue"
                raise ReadyError(msg) from err
            if entry["role"] != role:
                msg = f"{tag}: catalogue role {entry['role']}, wanted {role}"
                raise ReadyError(msg)
        return self


def check_auth(authed: Transport, anon: Transport) -> None:
    """The bearer opens ``/api/version``; a request without a token is refused.

    Raises:
        TunnelHttpError: the bearer request is not answered 200, or the anonymous one gets an
            answer other than 200, 401 or 403 (the route, never blacklisted).
        AnonymousAccessError: the anonymous request is answered 200 (the instance, BREAKER).
    """
    status, _ = authed("GET", "/api/version", None)
    if status != 200:
        raise TunnelHttpError(STAGE_AUTH, status)
    status, _ = anon("GET", "/api/version", None)
    if status == 200:
        raise AnonymousAccessError
    if status not in (401, 403):
        raise TunnelHttpError(STAGE_AUTH_ANON, status)


_SAFE_NAME = re.compile(r"[A-Za-z0-9._:/@+-]{1,200}")
UNPRINTABLE = "<unprintable name>"


def _names(authed: Transport, path: str) -> list[str]:
    status, body = authed("GET", path, None)
    if status != 200:
        raise TunnelHttpError(STAGE_PRE_PULL, status)
    if not isinstance(body, dict):
        msg = f"{path} unreadable before the first pull"
        raise ReadyError(msg)
    models = body.get("models") or []
    names = (
        [m.get("name") for m in models if isinstance(m, dict)] if isinstance(models, list) else []
    )
    return [n if isinstance(n, str) and _SAFE_NAME.fullmatch(n) else UNPRINTABLE for n in names]


def models_present(authed: Transport) -> list[str]:
    """Every model ``/api/tags`` lists or ``/api/ps`` holds, sorted; [] on a fresh instance.

    A name outside ``[A-Za-z0-9._:/@+-]`` is reported as ``UNPRINTABLE`` (the instance is not
    trusted). An unreadable listing raises :class:`ReadyError`, never counts as empty.
    """
    return sorted({*_names(authed, "/api/tags"), *_names(authed, "/api/ps")})


def _listed(authed: Transport) -> dict[str, str]:
    status, body = authed("GET", "/api/tags", None)
    models = body.get("models") if status == 200 and isinstance(body, dict) else None
    out: dict[str, str] = {}
    for m in models if isinstance(models, list) else []:
        if isinstance(m, dict) and isinstance(m.get("name"), str):
            out[cat.normalise(m["name"])] = str(m.get("digest", ""))
    return out


def pull_all(
    authed: Transport, serve: ServeSet, *, attempts: int, stopping: Callable[[], bool] = _never
) -> None:
    """Pull every tag not yet listed, retrying each up to ``attempts`` calls.

    ``stopping`` is asked before every call; once it answers true, :class:`StoppingError` is
    raised so a service stop does not wait for up to ``attempts`` tunnel timeouts.
    """
    for _, tag in serve.ordered():
        for _ in range(attempts):
            if cat.normalise(tag) in _listed(authed):
                break
            if stopping():
                msg = "stopping"
                raise StoppingError(msg)
            authed("POST", "/api/pull", {"model": tag, "stream": False})
        else:
            if cat.normalise(tag) not in _listed(authed):
                msg = f"pull of {tag} did not finish in {attempts} calls"
                raise ReadyError(msg)


def check_digests(authed: Transport, serve: ServeSet) -> None:
    """Every listed digest equals the catalogue pin; the judge's differing is a STOP."""
    listed = _listed(authed)
    for role, tag in serve.ordered():
        pinned = str(cat.by_tag(tag)["digest"])
        got = listed.get(cat.normalise(tag), "")
        if got == pinned:
            continue
        if role == "judge":
            msg = f"STOP: judge {tag} digest differs from the pin; report before any judged run"
            raise JudgeDigestError(msg)
        msg = f"{tag}: digest differs from the catalogue pin"
        raise DigestMismatchError(msg)


def preload(authed: Transport, serve: ServeSet) -> None:
    """Load generator, judge, bge-m3 in that order with the catalogue options."""
    for role, tag in serve.ordered():
        entry = cat.by_tag(tag)
        body: dict[str, Any] = {
            "model": tag,
            "keep_alive": entry["keep_alive"],
            "options": entry["options"],
        }
        path = "/api/embed" if role == "embed" else "/api/generate"
        if role == "embed":
            body["input"] = ["."]
        status, _ = authed("POST", path, body)
        if status != 200:
            raise TunnelHttpError(STAGE_PRELOAD, status)


def check_placement(authed: Transport, serve: ServeSet) -> None:
    """``/api/ps`` lists the three models, each with ``size_vram == size`` (no CPU spill)."""
    status, body = authed("GET", "/api/ps", None)
    rows = body.get("models") if status == 200 and isinstance(body, dict) else None
    resident = {
        cat.normalise(str(m.get("name"))): m
        for m in (rows if isinstance(rows, list) else [])
        if isinstance(m, dict)
    }
    for _, tag in serve.ordered():
        row = resident.get(cat.normalise(tag))
        if row is None:
            msg = f"not loaded: {tag}"
            raise ReadyError(msg)
        if row.get("size_vram") != row.get("size"):
            msg = f"{tag} is not fully on the GPU"
            raise ReadyError(msg)
