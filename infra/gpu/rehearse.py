"""Dry run of a GPU block against the CPU stand-in (B1, D1522), before an instance is paid for.

A block file (``infra/gpu/standin/blocks/block<N>.yaml``) lists the block's steps as real commands.
``rehearse.py`` checks that the server is the loopback stand-in (``standin_plan.is_standin``), then
runs each step from the repository root with ``OLLAMA_GPU0_URL``/``OLLAMA_GPU1_URL`` pointing at it,
``REHEARSE_OUT`` = the output directory and ``PRUEFSTAND_REHEARSAL=1``. It proves the plumbing
(commands, configs, model names, options, outputs); quality, timing and VRAM need the real block.
A step with ``needs`` waits for something not merged yet and is reported as skipped.

Usage: ``rehearse.py <block.yaml> --out <dir> [--url <stand-in url>]``; ``make rehearse BLOCK=<n>``
runs it under ``pruefstand-lock`` because the GPU scripts it calls require the lock. Writes
``<out>/rehearsal.json``, ``<out>/rehearsal.md`` and ``<out>/logs/<step>.log``.
Exit: 0 every step that ran is ok, 1 a step failed, 3 the server is not the stand-in, 64 usage.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

import standin_plan as sp
import yaml

REPO = Path(__file__).resolve().parents[2]
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
# The runner sets these to the checked loopback stand-in; a step must not point them elsewhere.
RESERVED_ENV = re.compile(r"OLLAMA_GPU\w*_URL")
STEP_KEYS = frozenset({"name", "run", "needs", "env", "produces", "timeout_min"})
LOOPBACK = frozenset({"127.0.0.1", "localhost"})


class BlockError(Exception):
    """A block file is invalid."""


@dataclass(frozen=True)
class Step:
    """One command of a block; ``{out}`` and ``{url}`` in ``run``/``env`` are filled in."""

    name: str
    run: tuple[str, ...]
    needs: str = ""
    env: tuple[tuple[str, str], ...] = ()
    produces: tuple[str, ...] = ()
    timeout_min: float = 30.0


@dataclass(frozen=True)
class Block:
    """A block file: its number, title, the planned 3090 minutes and the steps."""

    block: int
    title: str
    estimate_min: int
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class Outcome:
    """``status`` is ok, failed, timeout, missing-output or skipped."""

    name: str
    status: str
    seconds: float
    detail: str


def _strings(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        msg = f"{what} must be a list of strings"
        raise BlockError(msg)
    return tuple(value)


def _step(raw: dict[str, object]) -> Step:
    if set(raw) - STEP_KEYS:
        msg = f"unknown keys {sorted(set(raw) - STEP_KEYS)}"
        raise BlockError(msg)
    name = str(raw.get("name", ""))
    if not NAME_RE.fullmatch(name):
        msg = f"step name {name!r} must match {NAME_RE.pattern}"
        raise BlockError(msg)
    run = _strings(raw.get("run", []), f"{name}: run")
    needs = str(raw.get("needs", ""))
    if not run and not needs:
        msg = f"{name}: a step needs run or needs"
        raise BlockError(msg)
    timeout = raw.get("timeout_min", 30.0)
    if not isinstance(timeout, int | float) or isinstance(timeout, bool) or timeout <= 0:
        msg = f"{name}: timeout_min must be a positive number"
        raise BlockError(msg)
    env = raw.get("env", {})
    if not isinstance(env, dict):
        msg = f"{name}: env must be a mapping"
        raise BlockError(msg)
    pairs = tuple((str(k), str(v)) for k, v in env.items())
    if reserved := sorted(k for k, _ in pairs if RESERVED_ENV.fullmatch(k)):
        msg = f"{name}: env must not set {', '.join(reserved)} (the runner sets the stand-in URL)"
        raise BlockError(msg)
    produces = _strings(raw.get("produces", []), f"{name}: produces")
    return Step(name, run, needs, pairs, produces, float(timeout))


def load_block(path: Path) -> Block:
    """Read and validate a block file.

    Raises:
        BlockError: unknown keys, a bad or duplicate step name, a step without run or needs.
    """
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    steps = tuple(_step(dict(s)) for s in data.get("steps") or [])
    names = [s.name for s in steps]
    if len(set(names)) != len(names):
        msg = f"duplicate step name in {path.name}"
        raise BlockError(msg)
    return Block(int(data["block"]), str(data["title"]), int(data["estimate_min"]), steps)


def preflight(url: str, tags_json: str, cfg: sp.Config) -> str | None:
    """Why ``url`` must not be rehearsed against, or ``None`` when it is the loopback stand-in."""
    parts = urlsplit(url)
    if parts.port == sp.EXECUTOR_PORT:
        return f"port {sp.EXECUTOR_PORT} is the executor's model port"
    if parts.scheme != "http" or parts.hostname not in LOOPBACK:
        return "the stand-in is loopback only (http://127.0.0.1:<port>)"
    if not sp.is_standin(cfg, tags_json):
        return f"{url} is not the CPU stand-in (no {cfg.sentinel} with the stand-in digest)"
    return None


def _fill(text: str, out: Path, url: str) -> str:
    return text.replace("{out}", str(out)).replace("{url}", url)


def _run_step(step: Step, out: Path, url: str) -> Outcome:
    env = {**os.environ, "OLLAMA_GPU0_URL": url, "OLLAMA_GPU1_URL": url}
    env |= {"REHEARSE_OUT": str(out), "PRUEFSTAND_REHEARSAL": "1"}
    env |= {k: _fill(v, out, url) for k, v in step.env}
    argv = [_fill(a, out, url) for a in step.run]
    log = out / "logs" / f"{step.name}.log"
    start = time.monotonic()
    with log.open("w", encoding="utf-8") as sink:
        try:
            done = subprocess.run(  # noqa: S603 - argv from the committed block file
                argv,
                cwd=REPO,
                env=env,
                stdout=sink,
                stderr=subprocess.STDOUT,
                timeout=step.timeout_min * 60,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return Outcome(step.name, "timeout", _since(start), f"over {step.timeout_min:g} min")
    if done.returncode != 0:
        return Outcome(step.name, "failed", _since(start), f"exit {done.returncode}")
    missing = [g for g in step.produces if not any(out.glob(g))]
    if missing:
        return Outcome(step.name, "missing-output", _since(start), f"no {', '.join(missing)}")
    return Outcome(step.name, "ok", _since(start), "")


def _since(start: float) -> float:
    return round(time.monotonic() - start, 1)


def run_block(block: Block, out: Path, url: str) -> list[Outcome]:
    """Run every step in order (a failure does not stop the rest: each finding counts)."""
    (out / "logs").mkdir(parents=True, exist_ok=True)
    return [
        Outcome(s.name, "skipped", 0.0, f"needs {s.needs}") if s.needs else _run_step(s, out, url)
        for s in block.steps
    ]


def report(block: Block, outcomes: Sequence[Outcome]) -> str:
    """A Markdown table of the outcomes with the totals."""
    count = {k: sum(o.status == k for o in outcomes) for k in ("ok", "skipped")}
    failed = len(outcomes) - count["ok"] - count["skipped"]
    lines = [
        f"# Rehearsal of block {block.block}: {block.title}",
        "",
        f"Planned on the 3090s: {block.estimate_min} min. CPU stand-in: plumbing only.",
        "",
        "| Step | Status | Detail | Seconds |",
        "| --- | --- | --- | --- |",
        *(f"| {o.name} | {o.status} | {o.detail} | {o.seconds:g} |" for o in outcomes),
        "",
        f"{count['ok']} ok, {failed} failed, {count['skipped']} skipped",
    ]
    return "\n".join(lines) + "\n"


def exit_code(outcomes: Sequence[Outcome]) -> int:
    """0 when every step that ran is ok, else 1."""
    return 0 if all(o.status in ("ok", "skipped") for o in outcomes) else 1


def _tags(url: str) -> str:
    with urllib.request.urlopen(f"{url}/api/tags", timeout=10) as resp:  # noqa: S310 - loopback
        return str(resp.read().decode("utf-8"))


def main(argv: Sequence[str] | None = None, tags: Callable[[str], str] = _tags) -> int:
    """CLI (see the module docstring); ``tags`` reads ``/api/tags`` of the URL."""
    ap = argparse.ArgumentParser(prog="rehearse.py")
    ap.add_argument("block", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--url", default="")
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return 64
    cfg = sp.load()
    url = args.url or f"http://127.0.0.1:{cfg.port}"
    block = load_block(args.block)
    if (why := preflight(url, tags(url), cfg)) is not None:
        sys.stderr.write(f"rehearse: refusing: {why}\n")
        return 3
    outcomes = run_block(block, args.out, url)
    body = {"block": block.block, "url": url, "steps": [asdict(o) for o in outcomes]}
    (args.out / "rehearsal.json").write_text(json.dumps(body, indent=2), encoding="utf-8")
    text = report(block, outcomes)
    (args.out / "rehearsal.md").write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    return exit_code(outcomes)


if __name__ == "__main__":
    sys.exit(main())
