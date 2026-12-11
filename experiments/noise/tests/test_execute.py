"""T6.3 noise runner (D1524): argv, env, resume, infra discard and the CLI refusals.

The shell records the calls and writes the ``run.json`` a ``pruefstand run`` would leave; the
real stack is exercised by the ``[GPU]`` block-3 run (process plumbing only, like the
orchestrator's injected runner).
"""

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from noise.cut import CutRun, build_cut
from noise.execute import (
    Runner,
    classify,
    gate_config,
    main,
    run_argv,
    serve_argv,
)
from noise.noop import REPO

COMPLETE = {"complete": True, "stop_reason": "completed", "infra_error": None}
INFRA = {"complete": False, "stop_reason": "aborted", "infra_error": "tunnel_lost: reset"}
BUDGET = {"complete": False, "stop_reason": "budget_exceeded", "infra_error": None}
CRASH = {"complete": False, "stop_reason": "aborted", "infra_error": None}


class Stopped:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    def stop(self) -> None:
        self.calls.append("stop")


class RecordingShell:
    """Answers each ``pruefstand run`` with the next scripted manifest."""

    def __init__(self, manifests: Sequence[Mapping[str, object]], *, healthy: bool = True) -> None:
        self.manifests = list(manifests)
        self.is_healthy = healthy
        self.calls: list[str] = []
        self.serve_env: list[Mapping[str, str]] = []
        self.run_env: list[Mapping[str, str]] = []
        self.argv: list[Sequence[str]] = []

    def start(self, argv: Sequence[str], env: Mapping[str, str], log: Path) -> Stopped:
        self.calls.append("start")
        self.serve_env.append(env)
        return Stopped(self.calls)

    def run(self, argv: Sequence[str], env: Mapping[str, str], log: Path) -> int:
        self.calls.append("run")
        self.run_env.append(env)
        self.argv.append(argv)
        out = Path(argv[argv.index("--out") + 1]) / f"run-{len(self.argv)}"
        out.mkdir(parents=True)
        (out / "run.json").write_text(json.dumps(self.manifests.pop(0)), encoding="utf-8")
        return 0

    def healthy(self, url: str) -> bool:
        return self.is_healthy


def runner(shell: RecordingShell, out: Path) -> Runner:
    return Runner(
        shell, out, "noise_main", env={"PATH": "/usr/bin"}, health_timeout_s=0.05, poll_s=0.01
    )


def cut() -> dict[str, CutRun]:
    return {run.label: run for run in build_cut()}


def test_argv_has_the_main_baseline_shape_and_a_loopback_server(tmp_path: Path) -> None:
    argv = run_argv(tmp_path / "c.yaml", tmp_path / "runs")
    assert argv[:4] == ["uv", "run", "pruefstand", "run"]
    assert argv[argv.index("--tier") + 1] == "pr"
    assert "--judged-subset" in argv
    serve = serve_argv(18100)
    assert serve[serve.index("--host") + 1] == "127.0.0.1"
    assert serve[-1] == "18100"


def test_gate_config_replaces_only_the_target_url(tmp_path: Path) -> None:
    out = gate_config(REPO / "pruefstand.yaml", tmp_path / "p.yaml", "http://127.0.0.1:18100")
    data = yaml.safe_load(out.read_text(encoding="utf-8"))
    original = yaml.safe_load((REPO / "pruefstand.yaml").read_text(encoding="utf-8"))
    assert data["target"]["url"] == "http://127.0.0.1:18100"
    assert {k: v for k, v in data.items() if k != "target"} == {
        k: v for k, v in original.items() if k != "target"
    }


def test_a_run_serves_its_config_and_uses_its_own_cache(tmp_path: Path) -> None:
    shell = RecordingShell([COMPLETE])
    outcome = runner(shell, tmp_path).execute(cut()["churn-temp03-1"])
    assert outcome.status == "ok"
    assert shell.calls == ["start", "run", "stop"]
    served = yaml.safe_load(Path(shell.serve_env[0]["RAG_CONFIG"]).read_text(encoding="utf-8"))
    assert served == cut()["churn-temp03-1"].rag
    assert shell.serve_env[0]["RAG_COLLECTION"] == "noise_main"
    assert shell.run_env[0]["PRUEFSTAND_CACHE_DIR"] == str(tmp_path / "cache/churn-temp03-1")
    assert "PRUEFSTAND_JUDGE_MODE" not in shell.run_env[0]


def test_the_cache_hit_repeat_reads_refs_cache_and_switches_skip_the_judge(tmp_path: Path) -> None:
    shell = RecordingShell([COMPLETE, COMPLETE])
    run = runner(shell, tmp_path)
    run.execute(cut()["repeat-production-1"])
    run.execute(cut()["switch-language"])
    assert shell.run_env[0]["PRUEFSTAND_CACHE_DIR"] == str(tmp_path / "cache/ref")
    assert shell.run_env[1]["PRUEFSTAND_JUDGE_MODE"] == "skipped"
    assert shell.serve_env[1]["RAG_CONFIG"] == str(
        REPO / "apps/rag-demo/configs/cause/answer_language_en.yaml"
    )


def test_a_finished_run_is_not_repeated(tmp_path: Path) -> None:
    shell = RecordingShell([COMPLETE])
    run = runner(shell, tmp_path)
    run.execute(cut()["ref"])
    again = run.execute(cut()["ref"])
    assert again.status == "done"
    assert shell.calls == ["start", "run", "stop"]


def test_an_infra_abort_is_discarded_and_repeated_once(tmp_path: Path) -> None:
    shell = RecordingShell([INFRA, COMPLETE])
    outcome = runner(shell, tmp_path).execute(cut()["ref"])
    assert outcome.status == "ok"
    assert outcome.run_dir is not None
    assert outcome.run_dir.endswith("run-2")
    assert [p.name for p in (tmp_path / "discarded").iterdir()] == ["ref-run-1"]
    assert not (tmp_path / "ref/runs/run-1").exists()


def test_two_infra_aborts_fail_the_run(tmp_path: Path) -> None:
    outcome = runner(RecordingShell([INFRA, INFRA]), tmp_path).execute(cut()["ref"])
    assert outcome.status == "failed"
    assert outcome.run_dir is None
    assert "tunnel_lost" in outcome.detail


def test_an_unhealthy_server_is_stopped_and_counts_as_infra(tmp_path: Path) -> None:
    shell = RecordingShell([], healthy=False)
    outcome = runner(shell, tmp_path).execute(cut()["ref"])
    assert outcome.status == "failed"
    assert shell.calls == ["start", "stop", "start", "stop"]


def test_a_blocked_run_is_reported_never_started(tmp_path: Path) -> None:
    shell = RecordingShell([])
    outcome = runner(shell, tmp_path).execute(cut()["churn-quant_swap-1"])
    assert outcome.status == "blocked"
    assert "N09" in outcome.detail
    assert shell.calls == []


def test_only_switch_runs_may_end_incomplete() -> None:
    assert classify(cut()["switch-errors"], BUDGET) == "ok"
    assert classify(cut()["ref"], BUDGET) == "failed"
    assert classify(cut()["switch-errors"], INFRA) == "infra"
    assert classify(cut()["switch-errors"], CRASH) == "crashed"


def test_a_crashed_switch_run_is_repeated_once_then_failed(tmp_path: Path) -> None:
    shell = RecordingShell([CRASH, COMPLETE])
    outcome = runner(shell, tmp_path).execute(cut()["switch-errors"])
    assert outcome.status == "ok"
    assert [p.name for p in (tmp_path / "discarded").iterdir()] == ["switch-errors-run-1"]
    failed = runner(RecordingShell([CRASH, CRASH]), tmp_path / "b").execute(cut()["switch-errors"])
    assert failed.status == "failed"
    assert failed.run_dir is None


def test_a_crashed_run_is_not_taken_as_done_on_a_rerun(tmp_path: Path) -> None:
    run = runner(RecordingShell([CRASH, CRASH]), tmp_path)
    assert run.execute(cut()["switch-language"]).status == "failed"
    again = runner(RecordingShell([COMPLETE]), tmp_path).execute(cut()["switch-language"])
    assert again.status == "ok"


def test_the_cli_refuses_without_the_lock_and_dry_runs_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("PRUEFSTAND_LOCK_HELD", raising=False)
    assert main(["--collection", "c", "--out", str(tmp_path)]) == 2
    assert "pruefstand-lock" in capsys.readouterr().err
    assert main(["--collection", "c", "--dry-run"]) == 0
    assert "churn-quant_swap-1: churn/quant_swap BLOCKED" in capsys.readouterr().out


def test_the_cli_writes_one_row_per_run_and_timings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PRUEFSTAND_LOCK_HELD", "1")
    state = tmp_path / "controller.json"
    now = datetime.now(UTC).isoformat()
    state.write_text(json.dumps({"state": "READY", "updated_at": now}), encoding="utf-8")
    monkeypatch.setenv("PRUEFSTAND_GPU_STATE", str(state))
    shell = RecordingShell([COMPLETE] * 7)
    assert main(["--collection", "c", "--out", str(tmp_path)], shell=shell) == 0
    rows = json.loads((tmp_path / "cut.json").read_text(encoding="utf-8"))
    assert [r["status"] for r in rows].count("blocked") == 1
    assert len(rows) == 8
    assert (tmp_path / "timings.csv").read_text(encoding="utf-8").count("noise:") == 7
