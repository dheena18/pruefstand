"""Print `sha256sum -c` lines for one service's pinned TEI weights (``make e5-check``, D1328).

uv run python scripts/models/tei_sums.py infra/gpu/vm-cpu-models.yaml embed-e5-cpu [--dir]
"""

import sys
from pathlib import Path

import yaml


def _entry(manifest: Path, service: str) -> dict[str, object]:
    data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    for entry in data["embeddings"]:
        if isinstance(entry, dict) and entry.get("service") == service:
            return entry
    raise KeyError(service)


def tei_sums(manifest: Path, service: str) -> list[str]:
    """The ``<sha256>  <path>`` lines of ``service``'s pinned weight files in ``manifest``.

    Args:
        manifest: a model manifest with an ``embeddings`` list (``infra/gpu/vm-cpu-models.yaml``).
        service: the compose service the entry names.

    Returns:
        One line per pinned file, paths relative to the HF snapshot directory.

    Raises:
        KeyError: no entry names ``service``.
        TypeError: the entry's ``weights`` is not a list.
    """
    weights = _entry(manifest, service)["weights"]
    if not isinstance(weights, list):
        msg = f"{service}: weights must be a list"
        raise TypeError(msg)
    return [f"{w['sha256']}  {w['path']}" for w in weights]


def snapshot_dir(manifest: Path, service: str) -> str:
    """The HF cache snapshot directory (inside TEI's ``/data``) of ``service``'s pinned revision.

    Raises:
        KeyError: no entry names ``service``.
    """
    entry = _entry(manifest, service)
    repo = str(entry["repo"]).replace("/", "--")
    return f"/data/models--{repo}/snapshots/{entry['revision']}"


def main(argv: list[str]) -> int:
    """``tei_sums.py <manifest> <service> [--dir]``: print the check lines, or the snapshot dir."""
    manifest, service = Path(argv[0]), argv[1]
    if argv[2:] == ["--dir"]:
        print(snapshot_dir(manifest, service))
    else:
        print("\n".join(tei_sums(manifest, service)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
