"""The controller's settings from ``runner.env`` (D1509, D1512).

Every value is checked against the shape ``runner-env-keys.sh --vast`` enforces; an error names the
variable, never the value. Secrets (Vast key, Cloudflare read token, alert PAT) and the tunnel host
are hidden from the repr. ``PRUEFSTAND_ALERT_TOKEN`` is optional: without it alerts go to the
local file only. The served models are the default bake-off generator (override
``PRUEFSTAND_GPU_GENERATOR``, a generator in ``models.yaml``), the judge and ``bge-m3``.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import NoReturn

from vast.ready import ReadyError, ServeSet
from vast.vast_api import check_api_key, check_template_id

ALERT_REPO = "dheena18/pruefstand-gate"  # the private executor repo (CLAUDE.md §2)
DEFAULT_GENERATOR = "hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q4_K_M"  # D1506 default candidate
JUDGE, EMBED = "gemma3:12b", "bge-m3"
_SHAPES = {
    "PRUEFSTAND_CF_API_TOKEN": re.compile(r"[A-Za-z0-9_-]{40,64}"),
    "PRUEFSTAND_CF_ACCOUNT_ID": re.compile(r"[0-9a-f]{32}"),
    "PRUEFSTAND_CF_TUNNEL_ID": re.compile(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    ),
    "PRUEFSTAND_ALERT_TOKEN": re.compile(r"github_pat_[A-Za-z0-9_]{60,120}"),
}
_HOST = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


@dataclass(frozen=True)
class Config:
    """Checked controller settings."""

    data_root: Path
    template_id: str
    cf_account: str
    cf_tunnel: str
    serve: ServeSet
    vast_key: str = field(repr=False)
    tunnel_host: str = field(repr=False)
    cf_token: str = field(repr=False)
    alert_token: str | None = field(repr=False)
    alert_repo: str = ALERT_REPO

    @property
    def gpu_dir(self) -> Path:
        """``$PRUEFSTAND_DATA_ROOT/gpu``: every controller file."""
        return self.data_root / "gpu"

    @property
    def tunnel_base(self) -> str:
        """``https://<tunnel host>``."""
        return f"https://{self.tunnel_host}"


def _fail(name: str) -> NoReturn:
    msg = f"{name} is missing or malformed"
    raise ValueError(msg)


def _shaped(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if not _SHAPES[name].fullmatch(value):
        _fail(name)
    return value


def _serve(env: Mapping[str, str]) -> ServeSet:
    try:
        generator = env.get("PRUEFSTAND_GPU_GENERATOR") or DEFAULT_GENERATOR
        return ServeSet(generator, JUDGE, EMBED).check()
    except ReadyError:
        _fail("PRUEFSTAND_GPU_GENERATOR")


def config_from_env(env: Mapping[str, str]) -> Config:
    """Build the config; ``ValueError`` naming the first bad variable."""
    root = env.get("PRUEFSTAND_DATA_ROOT", "")
    if not root.startswith("/"):
        _fail("PRUEFSTAND_DATA_ROOT")
    host = env.get("PRUEFSTAND_GPU_TUNNEL_HOST", "")
    if not _HOST.fullmatch(host) or host.endswith(".trycloudflare.com"):
        _fail("PRUEFSTAND_GPU_TUNNEL_HOST")
    key = check_api_key(env.get("VAST_API_KEY", ""))  # errors name the variable only
    template = check_template_id(env.get("VAST_TEMPLATE_ID", ""))
    alert = env.get("PRUEFSTAND_ALERT_TOKEN") or None
    return Config(
        data_root=Path(root),
        template_id=template,
        cf_account=_shaped(env, "PRUEFSTAND_CF_ACCOUNT_ID"),
        cf_tunnel=_shaped(env, "PRUEFSTAND_CF_TUNNEL_ID"),
        serve=_serve(env),
        vast_key=key,
        tunnel_host=host,
        cf_token=_shaped(env, "PRUEFSTAND_CF_API_TOKEN"),
        alert_token=_shaped(env, "PRUEFSTAND_ALERT_TOKEN") if alert else None,
    )
