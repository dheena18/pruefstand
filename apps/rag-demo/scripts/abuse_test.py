r"""Local load/abuse test of the public demo (T8.4 S7, ADR-0012, D1407). Local only, never in CI.

Sends ``POST /v1/query`` open-loop at ``--rps`` for ``--seconds`` (one thread per request, so a
slow generation never slows the schedule), spreading the requests over ``--keys`` client keys
via ``X-Forwarded-For`` from the documentation range 203.0.113.0/24. It prints the counts per
HTTP status and error ``code``, the p50/p95 latency of the 2xx answers and, with ``--rss-pid``,
the peak ``VmRSS`` of that process, then a verdict. Exit 1 when any 5xx other than the 503s
``budget_exhausted`` / ``demo_disabled`` occurs, a request is lost, or a key sent more than
``--rate-per-min`` requests within 60 s without getting a single 429.

Never run it against the live public demo (project ``pruefstand-demo``): its requests count
against the real daily budget, so the public demo would answer ``budget_exhausted`` until 00:00
UTC. Run it inside the test instance ``rag-demo-e2e`` (profile ``e2e``, which has the reset
route; it keys by the TCP peer, so ``--keys`` has no effect there). Commands: README "Public
demo mode" and D1407::

    $c exec -T rag-demo-e2e python - --rps 5 --seconds 30 --rss-pid 1 < abuse_test.py
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

ALLOWED_5XX = frozenset({(503, "budget_exhausted"), (503, "demo_disabled")})
MAX_KEYS = 253
TOO_MANY = 429
SERVER_ERROR = 500
SUCCESS_CLASS = 2
WINDOW_S = 60
QUESTION = "Welche Kündigungsfrist gilt für einen Mietvertrag?"


@dataclass(frozen=True)
class Result:
    """One request: HTTP status (0 = no response), code, key index, latency, send offset (s)."""

    status: int
    code: str | None
    key: int
    latency_s: float
    sent_s: float = 0.0


class Summary(TypedDict):
    """Aggregated results: counts per ``"<status> <code>"``, latency of 2xx, first 429 index."""

    requests: int
    counts: dict[str, int]
    p50_s: float | None
    p95_s: float | None
    first_429: int | None


def forwarded_for(key: int) -> str:
    """The ``X-Forwarded-For`` value of client key ``key`` (0-based), a documentation address.

    >>> forwarded_for(0)
    '203.0.113.1'
    """
    if not 0 <= key < MAX_KEYS:
        msg = f"key index {key} outside 0..{MAX_KEYS - 1}"
        raise ValueError(msg)
    return f"203.0.113.{key + 1}"


def payload(tenant: str, question: str, index: int) -> bytes:
    """The JSON body of request ``index`` (``request_id`` unique per request)."""
    body = {"tenant_id": tenant, "question": question, "request_id": f"abuse-{index:05d}"}
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def error_code(body: bytes) -> str | None:
    """The ``code`` of a public-mode error body, or ``None`` for anything else."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    code = data.get("code") if isinstance(data, dict) else None
    return code if isinstance(code, str) else None


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile ``q`` in (0, 1] of ``values``; ``None`` when empty.

    >>> percentile([1.0, 2.0, 3.0, 4.0], 0.5)
    2.0
    """
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(q * len(ordered) - 1e-9))
    return ordered[rank - 1]


def _label(result: Result) -> str:
    return f"{result.status} {result.code}" if result.code else str(result.status)


def summarise(results: list[Result]) -> Summary:
    """Counts per status/code, p50/p95 latency of 2xx, and the index of the first 429."""
    ok = [r.latency_s for r in results if r.status // 100 == SUCCESS_CLASS]
    first = next((i for i, r in enumerate(results) if r.status == TOO_MANY), None)
    return Summary(
        requests=len(results),
        counts=dict(sorted(Counter(_label(r) for r in results).items())),
        p50_s=percentile(ok, 0.5),
        p95_s=percentile(ok, 0.95),
        first_429=first,
    )


def over_limit(sent_s: list[float], rate_per_min: int) -> bool:
    """Whether more than ``rate_per_min`` sends fall into one 60 s window.

    >>> over_limit([0.0, 1.0, 2.0], 2), over_limit([0.0, 30.0, 60.0], 2)
    (True, False)
    """
    times = sorted(sent_s)
    first = 0
    for last, moment in enumerate(times):
        while moment - times[first] >= WINDOW_S:
            first += 1
        if last - first + 1 > rate_per_min:
            return True
    return False


def problems(results: list[Result], *, rate_per_min: int, sent: int | None = None) -> list[str]:
    """What fails the run: unexpected 5xx, lost requests, a key over the limit without a 429.

    ``sent`` is the number of requests fired; results missing from it count as lost.
    """
    bad = Counter(
        _label(r)
        for r in results
        if r.status == 0 or (r.status >= SERVER_ERROR and (r.status, r.code) not in ALLOWED_5XX)
    )
    found = [f"{label} x{n}" for label, n in sorted(bad.items())]
    if sent is not None and sent > len(results):
        found.append(f"lost x{sent - len(results)} (no result: the request thread died)")
    for key in sorted({r.key for r in results}):
        mine = [r for r in results if r.key == key]
        if over_limit([r.sent_s for r in mine], rate_per_min) and not any(
            r.status == TOO_MANY for r in mine
        ):
            found.append(
                f"no 429 for key {key} although it sent more than {rate_per_min} requests"
                f" within {WINDOW_S} s"
            )
    return found


def rss_kib(status_text: str) -> int | None:
    """``VmRSS`` in KiB from the text of ``/proc/<pid>/status``, or ``None``."""
    match = re.search(r"^VmRSS:\s+(\d+)\s+kB", status_text, re.MULTILINE)
    return int(match.group(1)) if match else None


def report(summary: Summary, *, rss_peak_kib: int | None, found: list[str]) -> str:
    """The printed report: counts, latency, RSS, problems and the verdict line."""
    lines = [f"requests: {summary['requests']}"]
    lines += [f"  {label}: {n}" for label, n in summary["counts"].items()]
    lines.append(f"first_429: {summary['first_429']}")
    for name, value in (("p50_s", summary["p50_s"]), ("p95_s", summary["p95_s"])):
        lines.append(f"{name}: {'n/a' if value is None else f'{value:.3f}'}")
    rss = "n/a" if rss_peak_kib is None else f"{rss_peak_kib / 1024:.1f}"
    lines.append(f"rss_peak_mib: {rss}")
    lines += [f"problem: {p}" for p in found]
    lines.append(f"verdict: {'FAIL' if found else 'pass'}")
    return "\n".join(lines) + "\n"


def _positive(kind: type[int] | type[float]) -> Callable[[str], int | float]:
    def parse(text: str) -> int | float:
        value = kind(text)
        if value <= 0:
            msg = f"must be > 0, got {text}"
            raise argparse.ArgumentTypeError(msg)
        return value

    return parse


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="rag-demo base URL")
    parser.add_argument("--rps", type=_positive(float), default=5.0)
    parser.add_argument("--seconds", type=_positive(float), default=30.0)
    parser.add_argument("--keys", type=_positive(int), default=1, help=f"1..{MAX_KEYS}")
    parser.add_argument("--rate-per-min", type=_positive(int), default=10)
    parser.add_argument("--tenant", default="kanzlei_mueller")
    parser.add_argument("--question", default=QUESTION)
    parser.add_argument("--timeout", type=_positive(float), default=90.0)
    parser.add_argument("--rss-pid", type=int, default=None, help="process whose VmRSS to sample")
    args = parser.parse_args(argv)
    if args.keys > MAX_KEYS:
        parser.error(f"--keys must be <= {MAX_KEYS}")
    return args


def total_requests(args: argparse.Namespace) -> int:
    """How many requests the schedule fires (at least one)."""
    return max(1, round(float(args.rps) * float(args.seconds)))


def send(args: argparse.Namespace, index: int) -> Result:
    """Send request ``index`` and classify the answer (never raises for HTTP or network errors)."""
    key = index % args.keys
    request = urllib.request.Request(  # noqa: S310  # URL from the operator's command line
        f"{args.url.rstrip('/')}/v1/query",
        data=payload(args.tenant, args.question, index),
        headers={"Content-Type": "application/json", "X-Forwarded-For": forwarded_for(key)},
        method="POST",
    )
    start = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=args.timeout) as response:  # noqa: S310
            status, code = response.status, None
    except urllib.error.HTTPError as err:
        status, code = err.code, error_code(err.read())
    except (urllib.error.URLError, http.client.HTTPException, OSError) as err:
        status, code = 0, f"connection_error ({type(err).__name__})"
    return Result(
        status=status,
        code=code,
        key=key,
        latency_s=time.monotonic() - start,
        sent_s=index / args.rps,
    )


def _sample_rss(pid: int, stop: threading.Event, peak: list[int]) -> None:
    path = Path(f"/proc/{pid}/status")
    while True:
        value = rss_kib(path.read_text(encoding="utf-8")) if path.exists() else None
        if value is not None and value > peak[0]:
            peak[0] = value
        if stop.wait(0.5):
            return


def run(args: argparse.Namespace) -> list[Result]:
    """Fire the open-loop schedule and wait for every answer; results in send order."""
    total = total_requests(args)
    results: list[Result | None] = [None] * total

    def one(i: int) -> None:
        results[i] = send(args, i)

    threads = []
    start = time.monotonic()
    for i in range(total):
        time.sleep(max(0.0, start + i / args.rps - time.monotonic()))
        thread = threading.Thread(target=one, args=(i,), daemon=True)
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join()
    return [r for r in results if r is not None]


def main(argv: list[str]) -> int:
    """Run, print the report and return the exit code (0 pass, 1 fail)."""
    args = parse_args(argv)
    peak, stop = [0], threading.Event()
    sampler = None
    if args.rss_pid is not None:
        sampler = threading.Thread(target=_sample_rss, args=(args.rss_pid, stop, peak), daemon=True)
        sampler.start()
    results = run(args)
    stop.set()
    if sampler is not None:
        sampler.join()
    found = problems(results, rate_per_min=args.rate_per_min, sent=total_requests(args))
    rss = peak[0] if args.rss_pid is not None and peak[0] else None
    sys.stdout.write(report(summarise(results), rss_peak_kib=rss, found=found))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
