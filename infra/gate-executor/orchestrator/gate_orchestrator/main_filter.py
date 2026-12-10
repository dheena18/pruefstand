"""promote-poll gated-path filter (D1520): skip the `main` run when nothing gated changed.

Every new `main` head used to cost one PR-tier GPU run (about 44 min on the on-demand
GPUs). A head whose diff against the last **promoted** `main` (``state/main_baseline_sha``)
touches neither a gated path (``gated_paths.txt``) nor an input of the eval fingerprint
(:data:`EVAL_PATHS`) keeps that baseline: same fingerprint, and nothing a candidate or the
evaluation reads has changed. The rule fails closed: no baseline SHA yet, a diff GitHub cannot
give as a plain fast-forward, a truncated file list or a failed read all mean "run".
"""

from collections.abc import Sequence
from typing import Any, Protocol

from gate_orchestrator.github_read import COMPARE_FILES_LIMIT
from gate_orchestrator.jobs import touches_gated

# Inputs of the eval fingerprint that the gated-path list (a PR-level rule) does not name: the
# trusted gate config and the whole gate package (pipeline, dataset loader, judge prompts).
EVAL_PATHS = ("pruefstand.yaml", "packages/pruefstand/**")
__all__ = ["COMPARE_FILES_LIMIT", "EVAL_PATHS", "MainDiffReader", "skip_reason"]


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
