"""D1523: the frozen PR run size. PR attempts and the `main` baseline both run the 150-case subset.

``judged_subset`` enters the eval fingerprint (``core/fingerprint.py``): a `main` baseline of
another size would never match a PR run ("no baseline for <fp>").
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from gate_orchestrator.gate_job import Attempt, run_gate_job
from gate_orchestrator.gate_run import PR_JUDGED_SUBSET
from gate_orchestrator.models import Job
from gate_orchestrator.promote_poll import MainPromotion
from orch_testkit import SpyPoster

SHA = "a" * 40
DIGEST = "sha256:" + "b" * 64
MAIN_CONFIG = Path(__file__).resolve().parents[4] / "pruefstand.yaml"
ENV = {"QDRANT_API_KEY": "rw-key", "QDRANT_READ_ONLY_API_KEY": "ro-key", "PATH": "/usr/bin"}


@dataclass
class Host:
    """Scripted host commands; records every ``pruefstand run`` argv."""

    tmp: Path
    runs: list[list[str]] = field(default_factory=list)

    def __call__(self, argv: Sequence[str], env: Mapping[str, str]) -> tuple[int, str]:
        args = list(argv)
        if args[:3] == ["docker", "image", "inspect"]:
            return 0, json.dumps({"org.opencontainers.image.revision": SHA})
        if args[:2] == ["docker", "inspect"]:
            return 0, "10.231.0.5\n"
        if args[:2] == ["pruefstand", "run"]:
            self.runs.append(args)
            run = self.tmp / f"run{len(self.runs)}"
            run.mkdir()
            (run / "run.json").write_text(json.dumps({"infra_error": None}), encoding="utf-8")
            gate = {"status": "pass", "candidate_run_id": run.name, "no_baseline": False}
            (run / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
            return 0, f"{run}\n"
        return 0, ""


def _attempt(cls: type[Attempt], host: Host, *, pr: bool) -> Attempt:
    job = Job(kind="gate", sha=SHA, pr_number=7, tier="pr") if pr else None
    return cls(
        job=job or Job(kind="gate", sha=SHA, pr_number=None, tier="main"),
        digest=DIGEST,
        run=host,
        poster=SpyPoster(),
        statuses=lambda _sha: [],
        main_config=MAIN_CONFIG,
        work=host.tmp,
        env=ENV,
    )


def test_the_frozen_size_is_the_judged_subset() -> None:
    assert PR_JUDGED_SUBSET is True


def test_a_pr_attempt_runs_the_judged_subset(tmp_path: Path) -> None:
    host = Host(tmp_path)
    run_gate_job(_attempt(Attempt, host, pr=True), health_sh=tmp_path / "h.sh", lock_dir=tmp_path)
    (run,) = host.runs
    assert run[run.index("--tier") + 1] == "pr"
    assert "--judged-subset" in run


def test_the_main_baseline_runs_the_same_subset(tmp_path: Path) -> None:
    host = Host(tmp_path)
    attempt = _attempt(MainPromotion, host, pr=False)
    run_gate_job(attempt, health_sh=tmp_path / "h.sh", lock_dir=tmp_path)
    (run,) = host.runs
    assert run[run.index("--tier") + 1] == "pr"  # main's baseline is a PR-tier run of main's image
    assert "--judged-subset" in run
