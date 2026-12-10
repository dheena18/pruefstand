"""Plan of the CPU stand-in (B1, D1522): the tiny models to pull and the catalogue tags they serve.

The stand-in is one Ollama server on the VM CPU (``infra/gpu/standin/standin.sh``). Every Ollama
tag of ``models.yaml`` becomes a copy (``/api/copy``) of the tiny model of its role
(``standin.yaml``), so code that asks for ``gemma3:12b`` or a bake-off candidate gets an answer,
cheaply. A copy shares the manifest of its source, so ``/api/tags`` shows the stand-in digest under
every catalogue tag: a server is never mistaken for the paid instance, nor the reverse
(:func:`is_standin`).

PyYAML only, like ``gpu_catalogue.py``. Commands (``PRUEFSTAND_STANDIN_CONFIG`` overrides the path):
  config <key>     ``image``, ``port`` or ``sentinel``
  pulls            TSV ``tag digest`` of each tiny model, the pull list
  copies           TSV ``source destination``: the catalogue tags and the sentinel
  check            reads an ``/api/tags`` body on stdin; prints each problem, exit 1 when any
Exit 64 on a bad config or usage.
"""

import json
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import gpu_catalogue as cat
import yaml

DEFAULT = Path(__file__).resolve().parent / "standin" / "standin.yaml"
EXECUTOR_PORT = 11434
IMAGE_RE = re.compile(r"[a-z0-9./_-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}")
HEX64 = re.compile(r"[0-9a-f]{64}")
ROLES = ("generator", "judge", "embed")


class ConfigError(Exception):
    """``standin.yaml`` is invalid."""


@dataclass(frozen=True)
class Config:
    """The validated ``standin.yaml``: ``stand_ins`` maps a role to ``(tag, digest)``."""

    image: str
    port: int
    sentinel: str
    stand_ins: dict[str, tuple[str, str]]


def load(path: Path | None = None) -> Config:
    """Read and validate the config (``PRUEFSTAND_STANDIN_CONFIG`` or the default).

    Raises:
        ConfigError: wrong image pin, the executor's port, an unknown or missing role, a bad digest.
    """
    chosen = path or Path(os.environ.get("PRUEFSTAND_STANDIN_CONFIG") or DEFAULT)
    data = yaml.safe_load(chosen.read_text(encoding="utf-8"))
    if not IMAGE_RE.fullmatch(str(data.get("image", ""))):
        msg = "image must be <name>:<tag>@sha256:<64 hex>"
        raise ConfigError(msg)
    port = data.get("port")
    if not isinstance(port, int) or isinstance(port, bool) or not 1024 < port < 65536:
        msg = "port must be an integer between 1025 and 65535"
        raise ConfigError(msg)
    if port == EXECUTOR_PORT:
        msg = f"port {EXECUTOR_PORT} belongs to the executor; use 11434 + PORT_OFFSET"
        raise ConfigError(msg)
    sentinel = str(data.get("sentinel", ""))
    if not cat.TAG_RE.match(sentinel) or ":" not in sentinel:
        msg = "sentinel must be a tag with an explicit :<tag> part"
        raise ConfigError(msg)
    raw = data.get("stand_ins")
    if not isinstance(raw, dict) or set(raw) != set(ROLES):
        msg = f"stand_ins needs exactly the roles {list(ROLES)}"
        raise ConfigError(msg)
    stand_ins: dict[str, tuple[str, str]] = {}
    for role in ROLES:
        tag, digest = str(raw[role].get("tag", "")), str(raw[role].get("digest", ""))
        if not cat.TAG_RE.match(tag) or not HEX64.fullmatch(digest):
            msg = f"stand_ins.{role}: a tag and a 64-hex digest are required"
            raise ConfigError(msg)
        stand_ins[role] = (tag, digest)
    return Config(str(data["image"]), port, sentinel, stand_ins)


def pulls(cfg: Config) -> list[tuple[str, str]]:
    """``(tag, digest)`` of each tiny model, once each, in role order."""
    seen: dict[str, str] = {}
    for role in ROLES:
        tag, digest = cfg.stand_ins[role]
        seen.setdefault(tag, digest)
    return list(seen.items())


def copies(cfg: Config, entries: Sequence[cat.Entry]) -> list[tuple[str, str]]:
    """``(source, destination)`` per catalogue Ollama tag (its role's tiny model), sentinel last.

    A catalogue tag that already is its stand-in (``bge-m3``) is not copied onto itself.
    """
    out: list[tuple[str, str]] = []
    for entry in entries:
        source = cfg.stand_ins[str(entry["role"])][0]
        if cat.normalise(source) != cat.normalise(str(entry["tag"])):
            out.append((source, str(entry["tag"])))
    out.append((cfg.stand_ins["generator"][0], cfg.sentinel))
    return out


def _listed(tags_json: str) -> dict[str, str]:
    """``normalised name -> digest`` of an ``/api/tags`` body."""
    out: dict[str, str] = {}
    for model in json.loads(tags_json).get("models", []):
        for key in ("name", "model"):
            if model.get(key):
                out[cat.normalise(str(model[key]))] = str(model.get("digest", ""))
    return out


def problems(cfg: Config, entries: Sequence[cat.Entry], tags_json: str) -> list[str]:
    """What keeps the server from being a complete stand-in (empty = ready to rehearse).

    Each catalogue tag must be listed with the digest of its role's tiny model, and so must the
    sentinel: a real catalogue model (another digest) means this is not the stand-in.
    """
    listed = _listed(tags_json)
    wanted = [(str(e["tag"]), cfg.stand_ins[str(e["role"])][1]) for e in entries]
    wanted += [(tag, digest) for tag, digest in pulls(cfg)]
    wanted.append((cfg.sentinel, cfg.stand_ins["generator"][1]))
    out: list[str] = []
    for tag, digest in wanted:
        got = listed.get(cat.normalise(tag))
        if got is None:
            out.append(f"{tag}: not listed")
        elif got != digest:
            out.append(f"{tag}: digest {got[:12]} is not the stand-in digest {digest[:12]}")
    return out


def is_standin(cfg: Config, tags_json: str) -> bool:
    """True when the server lists the sentinel with the stand-in generator digest."""
    return _listed(tags_json).get(cat.normalise(cfg.sentinel)) == cfg.stand_ins["generator"][1]


def run(argv: Sequence[str], stdin: str = "") -> tuple[int, list[str]]:
    """The CLI as a function: ``(exit code, output lines)``."""
    cfg = load()
    if len(argv) == 2 and argv[0] == "config" and argv[1] in ("image", "port", "sentinel"):
        return 0, [str(getattr(cfg, argv[1]))]
    if list(argv) == ["pulls"]:
        return 0, [f"{tag}\t{digest}" for tag, digest in pulls(cfg)]
    if list(argv) == ["copies"]:
        return 0, [f"{src}\t{dst}" for src, dst in copies(cfg, cat.ollama_entries())]
    if list(argv) == ["check"]:
        found = problems(cfg, cat.ollama_entries(), stdin)
        return (1 if found else 0), found or ["stand-in complete"]
    return 64, ["usage: standin_plan.py config image|port|sentinel | pulls | copies | check"]


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point: print the lines of :func:`run`."""
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        code, lines = run(args, sys.stdin.read() if args == ["check"] else "")
    except ConfigError as exc:
        sys.stderr.write(f"standin_plan: {exc}\n")
        return 64
    sys.stdout.write("".join(f"{line}\n" for line in lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
