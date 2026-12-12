"""CLI of ``demo-nightly.yml`` (T8.5 S6; D1402). Prints ``key=value`` lines for ``$GITHUB_OUTPUT``.

Usage (from the repository root, ``PYTHONPATH=infra/gate-executor/demo``)::

    python3 -m demo_cli guard --event E --schedule S --mode M      -> run=, note=
    python3 -m demo_cli resolve --state-dir D [--tag T]             -> action=, tag=, digest=,
                                                                       previous=, disabled=, note=
    python3 -m demo_cli record --state-dir D --tag T --digest G     -> note=
    python3 -m demo_cli pin|unpin --state-dir D                     -> note=
    python3 -m demo_cli disable|enable --state-dir D                -> disabled=, note=
    python3 -m demo_cli status --state-dir D                        -> disabled=, digest=

Exit 0 also when nothing is deployed (``action=none``); exit 2 on a usage or state error.
"""

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import demo_state
from demo_guard import GuardError, decide
from resolve_demo_ready import API, DOWNLOADS, REPO, Fetch, Release, http_get, resolve

Clock = Callable[[], datetime]


def _now() -> datetime:
    return datetime.now(UTC)


def _lines(**values: str) -> str:
    return "".join(f"{k}={' '.join(v.split())}\n" for k, v in values.items())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="demo_cli")
    sub = parser.add_subparsers(dest="command", required=True)
    guard = sub.add_parser("guard")
    guard.add_argument("--event", required=True)
    guard.add_argument("--schedule", default="")
    guard.add_argument("--mode", default="deploy")
    res = sub.add_parser("resolve")
    res.add_argument("--state-dir", type=Path, required=True)
    res.add_argument("--tag", default="")
    res.add_argument("--api", default=API)
    res.add_argument("--downloads", default=DOWNLOADS)
    res.add_argument("--repo", default=REPO)
    rec = sub.add_parser("record")
    rec.add_argument("--state-dir", type=Path, required=True)
    rec.add_argument("--tag", required=True)
    rec.add_argument("--digest", required=True)
    for name in ("pin", "unpin", "disable", "enable", "status"):
        sub.add_parser(name).add_argument("--state-dir", type=Path, required=True)
    return parser


def _logged(fetch: Fetch) -> Fetch:
    def run(url: str) -> bytes:
        sys.stderr.write(f"GET {url}\n")
        return fetch(url)

    return run


def _flag(*, value: bool) -> str:
    return "true" if value else "false"


def _kill_switch(args: argparse.Namespace, now: datetime) -> str:
    if args.command == "disable":
        demo_state.set_disabled(args.state_dir, now)
        return _lines(disabled="true", note="demo disabled (kill switch recorded)")
    if args.command == "enable":
        demo_state.clear_disabled(args.state_dir)
        return _lines(disabled="false", note="demo enabled (kill switch removed)")
    current = demo_state.deployed(args.state_dir)
    return _lines(
        disabled=_flag(value=demo_state.is_disabled(args.state_dir)),
        digest=current.digest if current else "",
    )


def _resolve(args: argparse.Namespace, fetch: Fetch, now: datetime) -> str:
    outcome = resolve(
        _logged(fetch), api=args.api, downloads=args.downloads, repo=args.repo, tag=args.tag
    )
    current = demo_state.deployed(args.state_dir)
    off = demo_state.is_disabled(args.state_dir)
    pin = demo_state.active_pin(args.state_dir, now)
    decision = demo_state.choose(outcome, pin, current, disabled=off)
    target = decision.release
    return _lines(
        action=decision.action,
        tag=target.tag if target else "",
        digest=target.digest if target else "",
        previous=current.digest if current else "",
        previous_tag=current.tag if current else "",
        disabled=_flag(value=off),
        note=decision.note,
    )


def _run(args: argparse.Namespace, fetch: Fetch, now: datetime) -> str:
    if args.command == "guard":
        run, note = decide(args.event, args.schedule, args.mode, now)
        return _lines(run=_flag(value=run), note=note)
    if args.command == "resolve":
        return _resolve(args, fetch, now)
    if args.command == "record":
        release = demo_state.parse_release({"tag": args.tag, "digest": args.digest}, "record")
        demo_state.record(args.state_dir, release, now)
        return _lines(note=f"deployed {release.tag} ({release.digest})")
    if args.command in {"disable", "enable", "status"}:
        return _kill_switch(args, now)
    if args.command == "pin":
        target: Release = demo_state.pin_previous(args.state_dir, now)
        return _lines(note=f"pinned {target.tag} ({target.digest}) for {demo_state.PIN_DAYS} days")
    removed = demo_state.unpin(args.state_dir)
    return _lines(note="pin removed" if removed else "no pin to remove")


def main(argv: Sequence[str] | None = None, *, fetch: Fetch = http_get, clock: Clock = _now) -> int:
    """Run one command; see the module docstring. Returns the exit code."""
    args = _parser().parse_args(argv)
    try:
        out = _run(args, fetch, clock())
    except (GuardError, demo_state.StateError, ValueError) as exc:
        sys.stderr.write(f"demo_cli: {exc}\n")
        return 2
    sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
