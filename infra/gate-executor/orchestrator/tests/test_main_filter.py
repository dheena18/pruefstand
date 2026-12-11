"""promote-poll gated-path filter (D1520): no gated or eval change keeps the `main` baseline."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from gate_orchestrator.cmd_promote import PollDeps, run_poll
from gate_orchestrator.github_read import GitHubReadError, PublicRepo
from gate_orchestrator.jobs import load_gated_paths
from gate_orchestrator.main_filter import (
    COMPARE_FILES_LIMIT,
    read_baseline_sha,
    skip_reason,
    write_baseline_sha,
)

GATED = load_gated_paths()
BASE = "a" * 40
HEAD = "b" * 40
IMAGE = {"context": "pruefstand/image", "state": "success", "description": "sha256:" + "d" * 64}
REPO = Path(__file__).resolve().parents[4]


@pytest.mark.parametrize(
    ("files", "skipped"),
    [
        (["docs/ops/runbook.md", "apps/dashboard/src/x.ts"], True),
        ([".github/workflows/ci.yml", "infra/gate-executor/orchestrator/x.py"], True),
        ([], True),
        (["docs/x.md", "apps/rag-demo/configs/rag.gpu.yaml"], False),
        (["uv.lock"], False),
        (["infra/gpu/models.yaml"], False),
        (["pruefstand.yaml"], False),  # the trusted gate config moves the eval fingerprint
        (["packages/pruefstand/src/pruefstand/pipeline/fingerprints.py"], False),
        (["datasets/fixtures/slice_v1/cases.jsonl"], False),
        ([".github/workflows/build-images.yml"], False),  # builds the candidate image
        (["data/sources.yaml"], False),  # corpus pins
    ],
)
def test_skip_reason_only_without_gated_or_eval_paths(files: list[str], *, skipped: bool) -> None:
    reason = skip_reason(BASE, files, GATED)
    assert (reason is not None) is skipped
    if reason is not None:
        assert reason.startswith("no gated change since aaaaaaa")


def test_no_baseline_sha_or_unknown_diff_never_skips() -> None:
    assert skip_reason(None, ["docs/x.md"], GATED) is None  # first baseline: always run
    assert skip_reason(BASE, None, GATED) is None  # compare failed or truncated: fail closed


def _repo(handler: Any) -> PublicRepo:
    return PublicRepo(None, transport=httpx.MockTransport(handler))


def _compare(status: str, files: list[str]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith(f"/compare/{BASE}...{HEAD}")
        body = {"status": status, "files": [{"filename": f} for f in files]}
        return httpx.Response(200, json=body)

    return handler


def test_compare_files_lists_paths_including_renames() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        files = [{"filename": "new.md", "previous_filename": "apps/rag-demo/old.md"}]
        return httpx.Response(200, json={"status": "ahead", "files": files})

    assert _repo(handler).compare_files(BASE, HEAD) == ["new.md", "apps/rag-demo/old.md"]


@pytest.mark.parametrize("status", ["behind", "diverged"])
def test_compare_files_is_none_unless_head_is_ahead_or_identical(status: str) -> None:
    assert _repo(_compare(status, ["docs/x.md"])).compare_files(BASE, HEAD) is None
    assert _repo(_compare("identical", [])).compare_files(BASE, HEAD) == []


def test_compare_files_is_none_at_the_file_limit() -> None:
    many = [f"docs/{i}.md" for i in range(COMPARE_FILES_LIMIT)]
    assert _repo(_compare("ahead", many)).compare_files(BASE, HEAD) is None


def test_compare_files_raises_on_http_errors() -> None:
    with pytest.raises(GitHubReadError):
        _repo(lambda _r: httpx.Response(500)).compare_files(BASE, HEAD)


class _Reader:
    def __init__(self, files: list[str] | None, *, fail: bool = False) -> None:
        self.files = files
        self.fail = fail
        self.compared: list[tuple[str, str]] = []

    def branch_head(self, branch: str) -> str | None:
        return HEAD

    def statuses(self, sha: str) -> list[dict[str, Any]]:
        return [IMAGE]

    def compare_files(self, base: str, head: str) -> list[str] | None:
        self.compared.append((base, head))
        if self.fail:
            msg = "GitHub GET /compare: HTTP 502"
            raise GitHubReadError(msg)
        return self.files


def _poll(tmp: Path, reader: _Reader, baseline: str | None, result: str) -> tuple[list[str], int]:
    state = tmp / "home" / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "last_prune").write_text("2026-12\n", encoding="utf-8")
    if baseline is not None:
        (state / "main_baseline_sha").write_text(baseline + "\n", encoding="utf-8")
    jobs: list[str] = []

    def run_job(attempt: object, health: Path) -> str:
        jobs.append(HEAD)
        return result

    def run(argv: Sequence[str], env: Mapping[str, str]) -> tuple[int, str]:
        return 0, ""

    gpu = tmp / "controller.json"  # D1521: an online controller, fresh at the poll's clock
    gpu.write_text('{"state": "READY", "updated_at": "2026-12-10T11:59:00+00:00"}', "utf-8")
    deps = PollDeps(
        env={
            "PRUEFSTAND_HOME": str(tmp / "home"),
            "PRUEFSTAND_MAIN_DIR": str(REPO),
            "PRUEFSTAND_GPU_STATE": str(gpu),
        },
        reader=reader,
        run=run,
        run_job=run_job,
        now=lambda: datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
    )
    return run_poll(deps, tmp / "work"), len(jobs)


def test_a_head_without_gated_changes_keeps_the_baseline_and_runs_nothing(tmp_path: Path) -> None:
    lines, jobs = _poll(tmp_path, _Reader(["docs/x.md"]), BASE, "promoted r1 to main")
    state = tmp_path / "home" / "state"
    assert jobs == 0
    assert any("no gated change since aaaaaaa" in line for line in lines)
    assert (state / "promote_main_sha").read_text(encoding="utf-8").strip() == HEAD
    assert (state / "main_baseline_sha").read_text(encoding="utf-8").strip() == BASE


@pytest.mark.parametrize(
    ("reader", "baseline"),
    [
        (_Reader(["uv.lock"]), BASE),  # gated change
        (_Reader(["docs/x.md"]), None),  # no baseline yet
        (_Reader(None), BASE),  # diff unknown or truncated
        (_Reader(["docs/x.md"], fail=True), BASE),  # compare failed: fail closed
    ],
)
def test_the_main_run_happens_and_a_promotion_moves_the_baseline_sha(
    tmp_path: Path, reader: _Reader, baseline: str | None
) -> None:
    _, jobs = _poll(tmp_path, reader, baseline, "promoted r1 to main")
    assert jobs == 1
    sha = (tmp_path / "home" / "state" / "main_baseline_sha").read_text(encoding="utf-8")
    assert sha.strip() == HEAD


def test_a_refused_promotion_does_not_move_the_baseline_sha(tmp_path: Path) -> None:
    _, jobs = _poll(tmp_path, _Reader(["uv.lock"]), BASE, "not promoted: r1 to main (refused)")
    assert jobs == 1
    sha = (tmp_path / "home" / "state" / "main_baseline_sha").read_text(encoding="utf-8")
    assert sha.strip() == BASE


def test_baseline_sha_is_written_atomically_and_validated_on_read(tmp_path: Path) -> None:
    path = tmp_path / "state" / "main_baseline_sha"
    assert read_baseline_sha(path) is None
    write_baseline_sha(path, HEAD)
    assert read_baseline_sha(path) == HEAD
    assert [p.name for p in path.parent.iterdir()] == ["main_baseline_sha"]  # no temp file left
    for bad in ("", "abc", "B" * 40, "a" * 39, "a" * 40 + "/../x", "../" + "a" * 37):
        path.write_text(bad + "\n", encoding="utf-8")
        assert read_baseline_sha(path) is None  # never reaches the compare URL


def test_write_baseline_sha_refuses_a_non_sha(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not a commit SHA"):
        write_baseline_sha(tmp_path / "main_baseline_sha", "main")


def test_a_garbled_baseline_sha_means_run(tmp_path: Path) -> None:
    _, jobs = _poll(tmp_path, _Reader(["docs/x.md"]), "not-a-sha", "promoted r1 to main")
    assert jobs == 1


def test_an_offline_gpu_postpones_the_main_run_without_recording_the_head(tmp_path: Path) -> None:
    gpu = tmp_path / "controller.json"  # D1521: no controller state = gpu offline
    state = tmp_path / "home" / "state"
    state.mkdir(parents=True)
    (state / "last_prune").write_text("2026-12\n", encoding="utf-8")
    jobs: list[str] = []

    def run_job(attempt: object, health: Path) -> str:
        jobs.append("x")
        return "promoted r1 to main"

    deps = PollDeps(
        env={
            "PRUEFSTAND_HOME": str(tmp_path / "home"),
            "PRUEFSTAND_MAIN_DIR": str(REPO),
            "PRUEFSTAND_GPU_STATE": str(gpu),
        },
        reader=_Reader(["uv.lock"]),
        run=lambda argv, env: (0, ""),
        run_job=run_job,
        now=lambda: datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
    )
    lines = run_poll(deps, tmp_path / "work")
    assert jobs == []
    assert "main bbbbbbb: gpu offline (no controller state); retried next poll" in lines
    assert not (state / "promote_main_sha").exists()
