"""promote-poll gated-path filter (D1520): skip the `main` run when nothing gated changed.

Every new `main` head used to cost one PR-tier GPU run (about 44 min on the on-demand
GPUs). A head whose diff against the last **promoted** `main` (``state/main_baseline_sha``)
touches neither a gated path (``gated_paths.txt``) nor an input of the eval fingerprint
(:data:`EVAL_PATHS`) keeps that baseline: same fingerprint, and nothing a candidate or the
evaluation reads has changed. The rule fails closed: no baseline SHA yet, a diff GitHub cannot
give as a plain fast-forward, a truncated file list or a failed read all mean "run".
"""

import os
import re
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from gate_orchestrator.github_read import COMPARE_FILES_LIMIT
from gate_orchestrator.jobs import touches_gated

# Paths outside the PR-level gated list that still change what a `main` run measures: the trusted
# gate config and the whole gate package (pipeline, dataset loader, judge prompts), the workflow
# that builds and signs the candidate image, and the corpus source pins.
EVAL_PATHS = (
    "pruefstand.yaml",
    "packages/pruefstand/**",
    ".github/workflows/build-images.yml",
    "data/sources.yaml",
)
SHA = re.compile(r"[0-9a-f]{40}")
__all__ = [
    "COMPARE_FILES_LIMIT",
    "EVAL_PATHS",
    "MainDiffReader",
    "read_baseline_sha",
    "skip_reason",
    "write_baseline_sha",
]


class MainDiffReader(Protocol):
    """The public reads of one promote poll (anonymous)."""

    def branch_head(self, branch: str) -> str | None:
        """Head SHA of ``branch``."""

    def statuses(self, sha: str) -> list[dict[str, Any]]:
        """Combined status entries of ``sha``."""

    def compare_files(self, base: str, head: str) -> list[str] | None:
        """Changed paths ``base...head``; ``None`` when not a complete fast-forward diff."""


def skip_reason(base: str | None, files: Sequence[str] | None, gated: Sequence[str]) -> str | None:
    """Why the `main` run can be skipped, or ``None`` when it must run.

    Args:
        base: SHA of the last promoted `main` run (``None``: no baseline yet).
        files: changed paths from ``base`` to the new head (``None``: unknown).
        gated: the gated-path patterns.

    >>> skip_reason("a" * 40, ["docs/x.md"], ["apps/rag-demo/**"])
    'no gated change since aaaaaaa; main baseline kept'
    >>> skip_reason("a" * 40, ["pruefstand.yaml"], ["apps/rag-demo/**"]) is None
    True
    """
    if base is None or files is None:
        return None
    if touches_gated(files, [*gated, *EVAL_PATHS]):
        return None
    return f"no gated change since {base[:7]}; main baseline kept"


def read_baseline_sha(path: Path) -> str | None:
    """The stored SHA of the last promoted `main`, or ``None`` (missing or not a 40-hex SHA).

    The value goes into the compare URL, so anything else is treated as "no baseline" (= run).
    """
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text if SHA.fullmatch(text) else None


def write_baseline_sha(path: Path, sha: str) -> None:
    """Store ``sha`` atomically (temp file + fsync + rename, as ``state.increment_counter``).

    Raises:
        ValueError: ``sha`` is not a 40-hex commit SHA.
    """
    if not SHA.fullmatch(sha):
        msg = f"not a commit SHA: {sha[:12]!r}"
        raise ValueError(msg)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".main_baseline_sha.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{sha}\n")
            handle.flush()
            os.fsync(handle.fileno())
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
