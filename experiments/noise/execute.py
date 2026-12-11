"""Run the block-3 noise cut on the tier-2 stack (T6.3 S1 runner, D1524).

Usage (owner shell on the VM, one locked command; no night window on on-demand instances, D1524)::

    pruefstand-lock uv run python experiments/noise/execute.py --collection noise_main
    pruefstand-lock uv run python experiments/noise/execute.py --collection noise_main --dry-run

For every run of :func:`noise.cut.build_cut`, in order: serve the rag-demo on 127.0.0.1 with the
run's config (``RAG_CONFIG``; models through ``LLM_PROXY_URL`` / ``RERANK_URL`` from the shell),
wait for ``/v1/health``, run ``pruefstand run --tier pr --judged-subset`` (the ``main`` baseline
shape) with the run's cache directory and env, stop the server. A finished run is skipped on a
rerun (resume). A run aborted with ``infra_error`` (Y5.2) is moved to ``discarded/`` and repeated
once; it never enters a sigma_d. A blocked run (pending mutation) is reported, never run.
It refuses to start unless the GPU controller state is ``READY`` or ``RUNNING`` (``gpu_ready``).
Writes ``<out>/cut.json`` (one row per run) and ``<out>/timings.csv``.
"""

import argparse
import json
import os
import shutil
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmarks"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from noise.cut import CutRun, build_cut
from noise.gpu_ready import gpu_ready, state_file
from noise.noop import REPO
from noise.outputs import timing_row, write_rows
from noise.shell import LocalShell

OUT = Path("runs/noise/cut")
RUN_BUDGET_S = 72 * 60.0  # the PR-tier limit (D655): each run has the PR run's shape
Status = Literal["ok", "done", "failed", "blocked"]


class Handle(Protocol):
    """A started server process."""

    def stop(self) -> None:
        """Terminate the process and wait for it."""


class Shell(Protocol):
    """Process and HTTP access of the runner (real: :class:`LocalShell`)."""

    def start(self, argv: Sequence[str], env: Mapping[str, str], log: Path) -> Handle:
        """Start a long-running process with its output in ``log``."""

    def run(self, argv: Sequence[str], env: Mapping[str, str], log: Path) -> int:
        """Run a command to completion; return its exit code."""

    def healthy(self, url: str) -> bool:
        """Whether ``GET url`` answers 200."""


@dataclass(frozen=True)
class Outcome:
    """What happened to one run of the cut."""

    label: str
    status: Status
    detail: str
    seconds: float
    run_dir: str | None = None


def serve_argv(port: int) -> list[str]:
    """The rag-demo server on loopback (the config comes from ``RAG_CONFIG``)."""
    return ["uv", "run", "uvicorn", "rag_demo.api:create_app", "--factory",
            "--host", "127.0.0.1", "--port", str(port)]  # fmt: skip


def run_argv(config: Path, runs: Path) -> list[str]:
    """``pruefstand run`` in the shape of the ``main`` baseline run (D1523)."""
    return ["uv", "run", "pruefstand", "run", "--config", str(config), "--tier", "pr",
            "--judged-subset", "--out", str(runs)]  # fmt: skip


def gate_config(source: Path, out: Path, url: str) -> Path:
    """Copy a pruefstand config with ``target.url`` set to ``url``."""
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    data.setdefault("target", {})["url"] = url
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return out


def rag_path(run: CutRun, out: Path) -> Path:
    """The rag-demo config file of a run (a generated one is written first)."""
    if run.rag_file is not None:
        return REPO / run.rag_file
    path = out / f"rag.{run.label}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(run.rag, sort_keys=False, allow_unicode=True)
    path.write_text(text, encoding="utf-8")
    return path


def latest_run(runs: Path) -> tuple[Path, dict[str, object]] | None:
    """The newest run directory under ``runs`` with a readable ``run.json``."""
    found = []
    for manifest in runs.glob("*/run.json") if runs.is_dir() else ():
        try:
            found.append(
                (manifest.stat().st_mtime, manifest.parent, json.loads(manifest.read_text()))
            )
        except (OSError, ValueError):
            continue
    if not found:
        return None
    _, path, data = max(found, key=lambda item: item[0])
    return path, data


Kind = Literal["ok", "infra", "crashed", "failed"]
RETRY: frozenset[str] = frozenset({"infra", "crashed"})


def classify(run: CutRun, manifest: Mapping[str, object]) -> Kind:
    """How a run ended.

    ``infra``: aborted with ``infra_error`` (Y5.2); ``crashed``: aborted without one; ``ok``:
    completed, or a cause-switch run stopped by its budget (``errors`` records candidate errors
    and completes); else ``failed``. ``infra`` and ``crashed`` runs are discarded and repeated once.
    """
    stop = manifest.get("stop_reason")
    if stop == "aborted":
        return "infra" if manifest.get("infra_error") else "crashed"
    if manifest.get("complete") is True or (run.arm == "switch" and stop == "budget_exceeded"):
        return "ok"
    return "failed"


@dataclass(frozen=True)
class Runner:
    """Executes the cut through a :class:`Shell` (tests record the calls; real: subprocesses)."""

    shell: Shell
    out: Path
    collection: str
    port: int = 18100
    env: Mapping[str, str] | None = None
    clock: Callable[[], float] = time.monotonic
    health_timeout_s: float = 300.0
    poll_s: float = 2.0

    def _env(self, run: CutRun, rag: Path) -> tuple[dict[str, str], dict[str, str]]:
        base = dict(os.environ if self.env is None else self.env)
        cache = self.out / "cache" / ("ref" if run.cache == "ref" else run.label)
        serve = {**base, "RAG_CONFIG": str(rag), "RAG_COLLECTION": self.collection}
        return serve, {**base, **run.env, "PRUEFSTAND_CACHE_DIR": str(cache)}

    def _wait(self, url: str) -> bool:
        deadline = self.clock() + self.health_timeout_s
        while self.clock() < deadline:
            if self.shell.healthy(url):
                return True
            time.sleep(self.poll_s)
        return False

    def attempt(self, run: CutRun) -> tuple[Kind, str, Path | None]:
        """Serve, run and stop once; return the classification, a detail and the run dir."""
        work = self.out / run.label
        url = f"http://127.0.0.1:{self.port}"
        serve_env, run_env = self._env(run, rag_path(run, work))
        config = gate_config(REPO / run.gate_config, work / "pruefstand.yaml", url)
        server = self.shell.start(serve_argv(self.port), serve_env, work / "serve.log")
        try:
            if not self._wait(f"{url}/v1/health"):
                return "infra", "rag-demo not healthy", None
            code = self.shell.run(run_argv(config, work / "runs"), run_env, work / "run.log")
        finally:
            server.stop()
        found = latest_run(work / "runs")
        if found is None:
            return "crashed", f"pruefstand run exited {code} without run.json", None
        path, manifest = found
        detail = manifest.get("infra_error") or f"exit {code}, {manifest.get('stop_reason')}"
        return classify(run, manifest), str(detail), path

    def _discard(self, run: CutRun, path: Path | None) -> None:
        """Move an aborted run aside: it never enters a sigma_d (Y5.2)."""
        if path is not None:
            target = self.out / "discarded" / f"{run.label}-{path.name}"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(target))

    def execute(self, run: CutRun) -> Outcome:
        """One run of the cut: blocked, already done, or attempted (an abort or crash once more)."""
        start = self.clock()
        if run.blocked is not None:
            return Outcome(run.label, "blocked", run.blocked, 0.0)
        done = latest_run(self.out / run.label / "runs")
        if done is not None and classify(run, done[1]) == "ok":
            return Outcome(run.label, "done", "finished earlier", 0.0, str(done[0]))
        kind, detail, path = self.attempt(run)
        if kind in RETRY:
            self._discard(run, path)
            kind, detail, path = self.attempt(run)
            if kind in RETRY:
                self._discard(run, path)
        status: Status = "ok" if kind == "ok" else "failed"  # two aborts or crashes: failed
        where = None if path is None or kind in RETRY else str(path)
        return Outcome(run.label, status, detail, self.clock() - start, where)


def summary(out: Path, outcomes: Sequence[Outcome]) -> None:
    """Write ``cut.json`` and ``timings.csv`` (one row per run, PR-run budget) into ``out``."""
    out.mkdir(parents=True, exist_ok=True)
    rows = [o.__dict__ for o in outcomes]
    (out / "cut.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    timed = [timing_row(f"noise:{o.label}", o.seconds, RUN_BUDGET_S) for o in outcomes
             if o.status == "ok"]  # fmt: skip
    if timed:
        write_rows(out / "timings.csv", timed)


def _refusal(env: Mapping[str, str]) -> str | None:
    if env.get("PRUEFSTAND_LOCK_HELD") != "1":
        return (
            "run it under the GPU lock: pruefstand-lock uv run python experiments/noise/execute.py"
        )
    offline = gpu_ready(state_file(env), datetime.now(UTC))
    if offline is not None:  # the controller cannot create the instance while we hold the lock
        return f"{offline}: queue the block, wait for READY, then start this command"
    return None


def main(argv: Sequence[str] | None = None, shell: Shell | None = None) -> int:
    """Run (or ``--dry-run``: list) the cut; 1 if a run failed, 2 if refused."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--collection", required=True, help="Qdrant collection of the v1 corpus")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--port", type=int, default=18100)
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    runs = build_cut(seed=args.seed)
    if args.dry_run:
        for run in runs:
            note = f" BLOCKED: {run.blocked}" if run.blocked else ""
            print(f"{run.label}: {run.arm}/{run.kind}{note}")
        return 0
    refused = _refusal(os.environ)
    if refused is not None:
        print(f"error: {refused}", file=sys.stderr)
        return 2
    runner = Runner(shell or LocalShell(), args.out, args.collection, port=args.port)
    outcomes = []
    for run in runs:
        outcome = runner.execute(run)
        outcomes.append(outcome)
        print(f"{outcome.label}: {outcome.status} ({outcome.detail}, {outcome.seconds:.0f} s)")
    summary(args.out, outcomes)
    return 1 if any(o.status == "failed" for o in outcomes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
