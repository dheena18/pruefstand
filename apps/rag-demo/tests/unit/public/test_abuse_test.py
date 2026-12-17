"""T8.4 S7: the pure parts of the local load/abuse script ``apps/rag-demo/scripts/abuse_test.py``.

The script is a stdlib-only CLI outside every import root (it is piped into the container with
``python -``), so the test loads it by path. The HTTP run itself is the [DOCKER] evidence (D1407).
"""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "abuse_test.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("abuse_test", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["abuse_test"] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


abuse = _load()


def _result(
    status: int, code: str | None = None, key: int = 0, latency: float = 0.1, sent: float = 0.0
) -> object:
    return abuse.Result(status=status, code=code, key=key, latency_s=latency, sent_s=sent)


def test_forwarded_for_uses_the_documentation_range_and_cycles_over_the_keys() -> None:
    assert abuse.forwarded_for(0) == "203.0.113.1"
    assert abuse.forwarded_for(3) == "203.0.113.4"
    with pytest.raises(ValueError, match="key"):
        abuse.forwarded_for(254)


def test_payload_is_a_valid_query_body_with_a_unique_request_id() -> None:
    first = json.loads(abuse.payload("kanzlei_mueller", "Wie lange gilt die Kündigungsfrist?", 0))
    second = json.loads(abuse.payload("kanzlei_mueller", "Wie lange gilt die Kündigungsfrist?", 1))
    assert set(first) == {"tenant_id", "question", "request_id"}
    assert first["question"] == "Wie lange gilt die Kündigungsfrist?"
    assert first["request_id"] != second["request_id"]


def test_error_code_is_read_from_the_fixed_error_body_only() -> None:
    body = b'{"code": "rate_limited", "message": "Zu viele Anfragen.", "retry_after_s": 6}'
    assert abuse.error_code(body) == "rate_limited"
    assert abuse.error_code(b'{"answer": "Drei Monate."}') is None
    assert abuse.error_code(b"<html>Bad Gateway</html>") is None


def test_percentile_is_nearest_rank() -> None:
    values = [float(v) for v in range(1, 21)]
    assert abuse.percentile(values, 0.95) == 19.0
    assert abuse.percentile(values, 0.5) == 10.0
    assert abuse.percentile([2.5], 0.95) == 2.5
    assert abuse.percentile([], 0.95) is None


def test_summary_counts_status_and_code_and_times_successes_only() -> None:
    results = [
        _result(200, latency=4.0),
        _result(200, latency=8.0),
        _result(429, "busy", latency=0.01),
        _result(429, "rate_limited", latency=0.01),
        _result(429, "rate_limited", latency=0.02),
    ]
    summary = abuse.summarise(results)
    assert summary["counts"] == {"200": 2, "429 busy": 1, "429 rate_limited": 2}
    assert summary["requests"] == 5
    assert summary["p95_s"] == 8.0
    assert summary["first_429"] == 2


def test_allowed_503s_are_not_problems_but_other_5xx_and_lost_requests_are() -> None:
    ok = [_result(503, "budget_exhausted"), _result(503, "demo_disabled"), _result(200)]
    assert abuse.problems(ok, rate_per_min=10) == []
    bad = [_result(503, "server_error"), _result(504, "timeout"), _result(0, "connection_error")]
    found = abuse.problems(bad, rate_per_min=10)
    assert len(found) == 3
    assert any("server_error" in p for p in found)
    assert any("connection_error" in p for p in found)


def test_a_key_over_the_limit_without_any_429_is_a_problem() -> None:
    eleven = [_result(200, key=0) for _ in range(11)]
    assert any("429" in p for p in abuse.problems(eleven, rate_per_min=10))
    limited = [*eleven[:10], _result(429, "rate_limited", key=0)]
    assert abuse.problems(limited, rate_per_min=10) == []
    spread = [_result(200, key=k % 2) for k in range(20)]
    assert abuse.problems(spread, rate_per_min=10) == []


def test_rss_is_read_in_kib_from_proc_status_text() -> None:
    text = "Name:\tuvicorn\nVmPeak:\t  612340 kB\nVmRSS:\t  301228 kB\nThreads:\t9\n"
    assert abuse.rss_kib(text) == 301228
    assert abuse.rss_kib("Name:\tkthreadd\n") is None


def test_arguments_default_to_the_in_container_demo_and_validate_ranges() -> None:
    args = abuse.parse_args(["--rps", "5", "--seconds", "30"])
    assert args.url == "http://127.0.0.1:8000"
    assert (args.rps, args.seconds, args.keys, args.rate_per_min) == (5.0, 30.0, 1, 10)
    assert args.rss_pid is None
    with pytest.raises(SystemExit):
        abuse.parse_args(["--keys", "0"])
    with pytest.raises(SystemExit):
        abuse.parse_args(["--rps", "0"])


def test_report_prints_counts_latency_and_rss() -> None:
    summary = abuse.summarise([_result(200, latency=3.0), _result(429, "rate_limited")])
    text = abuse.report(summary, rss_peak_kib=301228, found=[])
    assert "429 rate_limited: 1" in text
    assert "p95_s: 3.000" in text
    assert "rss_peak_mib: 294.2" in text
    assert text.rstrip().endswith("verdict: pass")
    failing = abuse.report(summary, rss_peak_kib=None, found=["503 server_error x1"])
    assert "rss_peak_mib: n/a" in failing
    assert failing.rstrip().endswith("verdict: FAIL")


def test_requests_without_a_result_count_as_lost() -> None:
    """A thread that died on an unexpected exception leaves no result (Opus review of #298)."""
    found = abuse.problems([_result(200), _result(429, "busy")], rate_per_min=10, sent=5)
    assert found == ["lost x3 (no result: the request thread died)"]
    assert abuse.problems([_result(200)], rate_per_min=10, sent=1) == []


def test_the_429_check_is_per_key_within_60_seconds() -> None:
    burst = [_result(200, key=0, sent=i * 1.0) for i in range(11)]
    other_key_429 = [_result(429, "rate_limited", key=1, sent=0.5)]
    found = abuse.problems(burst + other_key_429, rate_per_min=10)
    assert found == ["no 429 for key 0 although it sent more than 10 requests within 60 s"]
    slow = [_result(200, key=0, sent=i * 7.0) for i in range(11)]  # 11 sends over 70 s
    assert abuse.problems(slow, rate_per_min=10) == []


def test_over_limit_window() -> None:
    assert abuse.over_limit([0.0, 1.0, 2.0], 2) is True
    assert abuse.over_limit([0.0, 30.0, 60.0], 2) is False
    assert abuse.over_limit([0.0, 30.0, 59.9], 2) is True
    assert abuse.over_limit([], 2) is False
