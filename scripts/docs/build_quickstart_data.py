"""Generate the quickstart package data from the repository sources (T9.2 S2).

``pruefstand init --example quickstart <dir>`` copies ``pruefstand/examples/quickstart/`` out of the
wheel. Every file there except the hand-written ``docker-compose.yml`` is derived from a repository
source, so the two never drift:

* ``corpus/``       <- ``corpus/slice_v1/`` (the real 5-law slice corpus with
  ``canaries.public.json``)
* ``dataset/``      <- ``datasets/fixtures/slice_v1/`` (the 40 hand-written cases, T1.11)
* ``rag.yaml``      <- ``apps/rag-demo/configs/rag.yaml`` (tier-1 CPU profile, ``reranker: off``)
* ``rag.bug.yaml``  <- ``apps/rag-demo/configs/bugs/tenant_filter_post_topk.yaml``
* ``pruefstand.yaml`` <- ``examples/live/pruefstand.yaml`` with the dataset and baseline paths of
  the quickstart directory

Usage: ``python scripts/docs/build_quickstart_data.py [--check]``; ``--check`` writes nothing and
exits 1 on drift.
"""

import argparse
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TARGET = REPO / "packages/pruefstand/src/pruefstand/examples/quickstart"
TREES = {"corpus": "corpus/slice_v1", "dataset": "datasets/fixtures/slice_v1"}
FILES = {
    "rag.yaml": "apps/rag-demo/configs/rag.yaml",
    "rag.bug.yaml": "apps/rag-demo/configs/bugs/tenant_filter_post_topk.yaml",
}
CONFIG_SOURCE = "examples/live/pruefstand.yaml"
CONFIG_HEADER = (
    "# Quickstart gate config (generated from examples/live/pruefstand.yaml by\n"
    "# scripts/docs/build_quickstart_data.py; do not edit in the package).\n"
)
REPLACEMENTS = (
    ("dataset: datasets/fixtures/slice_v1", "dataset: dataset"),
    ("  path: baselines/live", "  path: baselines"),
)


def quickstart_config(source: str) -> str:
    """The quickstart ``pruefstand.yaml``: the live example with the quickstart paths.

    Raises:
        ValueError: a line to replace is missing from the source (the example changed shape).
    """
    lines = [
        line for line in source.splitlines(keepends=True) if "yaml-language-server" not in line
    ]
    text = "".join(lines)
    for old, new in REPLACEMENTS:
        if old not in text:
            msg = f"{CONFIG_SOURCE} has no line starting with {old!r}"
            raise ValueError(msg)
        text = text.replace(old, new, 1)
    return CONFIG_HEADER + text


def expected(repo: Path = REPO) -> dict[str, bytes]:
    """Every derived file by its path below the quickstart directory."""
    out: dict[str, bytes] = {}
    for name, src in TREES.items():
        for path in sorted((repo / src).rglob("*")):
            if path.is_file():
                out[f"{name}/{path.relative_to(repo / src).as_posix()}"] = path.read_bytes()
    for name, src in FILES.items():
        out[name] = (repo / src).read_bytes()
    source = (repo / CONFIG_SOURCE).read_text(encoding="utf-8")
    out["pruefstand.yaml"] = quickstart_config(source).encode("utf-8")
    return out


def drift(target: Path = TARGET, repo: Path = REPO) -> list[str]:
    """Derived paths that are missing, differ or are extra in ``target`` (empty = in step)."""
    want = expected(repo)
    found = {
        p.relative_to(target).as_posix()
        for name in (*TREES, *FILES, "pruefstand.yaml")
        for p in ([target / name] if (target / name).is_file() else (target / name).rglob("*"))
        if p.is_file()
    }
    problems = [f"extra: {name}" for name in sorted(found - set(want))]
    for name, data in want.items():
        path = target / name
        if not path.is_file():
            problems.append(f"missing: {name}")
        elif path.read_bytes() != data:
            problems.append(f"differs: {name}")
    return problems


def write(target: Path = TARGET, repo: Path = REPO) -> None:
    """Rewrite the derived files of ``target`` (``docker-compose.yml`` is left alone)."""
    for name in TREES:
        shutil.rmtree(target / name, ignore_errors=True)
    for name, data in expected(repo).items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: ``build_quickstart_data.py [--check]``."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--check", action="store_true", help="exit 1 on drift, write nothing")
    args = parser.parse_args(argv)
    if args.check:
        problems = drift()
        for line in problems:
            print(f"build_quickstart_data: {line}", file=sys.stderr)
        if problems:
            print("run: uv run python scripts/docs/build_quickstart_data.py", file=sys.stderr)
            return 1
        print("build_quickstart_data: in step")
        return 0
    write()
    print(f"build_quickstart_data: wrote {TARGET.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
