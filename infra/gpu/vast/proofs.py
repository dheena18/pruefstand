"""Instance-1 proofs on the VM side (ADR-0022 item 10, D1512, D1514).

The per-instance create ``env`` (``WEB_PASSWORD``, D1514) must not drop what the template sets
(``infra/gpu/vast/README.md``, A2): the Ollama settings, ``PORTAL_CONFIG`` (without "Instance
Portal" the named tunnel stops) and the loader pins, nor its port mappings. If it does, the create
request has to carry the template env as well: an owner decision before any further instance.
The env is read with :attr:`vast.remote.RemoteCommand.TEMPLATE_ENV`, which lists only these
non-secret names, and the problems never echo a value. The auth check proves that the instance
bearer opens ``/api/version`` and every other form is refused. That the old account-level
password is refused is the owner's check: the controller never knows that value.
``OLLAMA_MODEL`` may be unset or empty (Vast refuses an empty value, so the template leaves it
unset); any other value fails. The ready check records what the instance listed before our first
pull (``pre-pull.json``); :func:`check_pre_pull` requires that record, for this instance, empty.
"""

import re
from collections.abc import Callable

PORTAL_CONFIG = (
    "localhost:1111:11111:/:Instance Portal|localhost:21434:11434:/:Ollama API|"
    "localhost:8080:18080:/:Jupyter|localhost:8080:8080:/terminals/1:Jupyter Terminal"
)
TEMPLATE_ENV: dict[str, re.Pattern[str]] = {
    "OLLAMA_MAX_LOADED_MODELS": re.compile("3"),
    "OLLAMA_NUM_PARALLEL": re.compile("4"),
    "OLLAMA_KEEP_ALIVE": re.compile("-1"),
    "OLLAMA_FLASH_ATTENTION": re.compile("1"),
    "OLLAMA_KV_CACHE_TYPE": re.compile("q8_0"),
    "PORTAL_CONFIG": re.compile(re.escape(PORTAL_CONFIG)),
    "LOADER_COMMIT": re.compile("[0-9a-f]{40}"),
    "LOADER_SHA256": re.compile("[0-9a-f]{64}"),
}
OPTIONAL_EMPTY = ("OLLAMA_MODEL",)  # unset or empty; never a model the image would pull at start
REQUIRED_PORTS = ("8080/tcp", "21434/tcp")
# Allow-list: exactly the template's ports, plus 22/tcp, which Vast's SSH/Jupyter launch modes map
# for direct SSH (sshd, account keys only). The controller itself uses Vast's SSH proxy endpoint
# (``ssh_host``/``ssh_port``), so 22/tcp is tolerated, never required; anything else is a FAIL.
TOLERATED_PORTS = ("22/tcp",)
Probe = Callable[[str, str | None], int]  # (path, Authorization header or None) -> HTTP status


def check_template_env(out: bytes) -> list[str]:
    """Problems with the instance's template env (``NAME=value`` lines of PID 1); [] = intact."""
    seen: dict[str, str] = {}
    for line in out.decode("utf-8", "replace").splitlines():
        name, sep, value = line.partition("=")
        if sep:
            seen[name] = value
    problems = []
    for name, pattern in TEMPLATE_ENV.items():
        if name not in seen:
            problems.append(f"{name} is missing")
        elif not pattern.fullmatch(seen[name]):
            problems.append(f"{name} differs from the template")
    problems += [f"{n} differs from the template" for n in OPTIONAL_EMPTY if seen.get(n, "")]
    return problems


def check_ports(ports: frozenset[str]) -> list[str]:
    """Problems with the mapped container ports (Vast ``ports`` keys); [] = the allow-list holds."""
    missing = [f"port {p} is not mapped" for p in REQUIRED_PORTS if p not in ports]
    allowed = {*REQUIRED_PORTS, *TOLERATED_PORTS}
    return missing + [f"port {p} must not be mapped" for p in sorted(ports - allowed)]


def check_auth_forms(probe: Probe, bearer: str) -> list[str]:
    """The bearer opens ``/api/version``; no token, a wrong bearer or ``?token=`` do not."""
    problems = []
    status = probe("/api/version", f"Bearer {bearer}")
    if status != 200:
        problems.append(f"the instance bearer was refused ({status})")
    wrong = {
        "no credential": ("/api/version", None),
        "a wrong bearer": ("/api/version", "Bearer " + "w" * 43),
        "?token=wrong": ("/api/version?token=wrong", None),
    }
    problems += [f"{name} was accepted" for name, args in wrong.items() if probe(*args) < 400]
    return problems


def check_pre_pull(record: object, instance_id: int) -> list[str]:
    """The ``pre-pull.json`` record is this instance's and lists no model; [] = clean."""
    ok = isinstance(record, dict) and record.get("instance_id") == instance_id
    models = record.get("models") if isinstance(record, dict) else None
    if not ok or not isinstance(models, list):
        return ["no pre-pull record for this instance"]
    return [f"unexpected model: {', '.join(map(str, models))}"] if models else []


def run_proofs(
    *, env_out: bytes, ports: frozenset[str], probe: Probe, bearer: str, pre_pull: list[str]
) -> list[str]:
    """One ``PASS <check>`` or ``FAIL <check>: <problems>`` line per check, never a secret.

    ``pre_pull`` is :func:`check_pre_pull` of the recorded listing.
    """
    results = {
        "template env": check_template_env(env_out),
        "ports": check_ports(ports),
        "auth forms": check_auth_forms(probe, bearer),
        "no model before the first pull": pre_pull,
    }
    return [
        f"FAIL {name}: {'; '.join(problems)}" if problems else f"PASS {name}"
        for name, problems in results.items()
    ]
