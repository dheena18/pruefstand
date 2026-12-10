"""Health ladder, stuck and crash rules (ADR-0022 item 5, D1503, D1512)."""

import pytest
from vast.health import STUCK_CAP_S, Action, Ladder, crash_lines, is_stuck


def test_the_ladder_retries_twice_then_restarts_then_recreates() -> None:
    ladder = Ladder()
    got = [ladder.on_failure() for _ in range(4)]
    assert got == [Action.RETRY, Action.RETRY, Action.RESTART_OLLAMA, Action.RECREATE]


def test_two_failed_recreates_in_a_row_open_the_breaker() -> None:
    ladder = Ladder()
    assert ladder.on_recreate_failed() is Action.RECREATE
    assert ladder.on_recreate_failed() is Action.BREAKER
    assert ladder.on_failure() is Action.BREAKER  # stays open


def test_a_good_job_resets_the_ladder_but_not_the_breaker() -> None:
    ladder = Ladder()
    ladder.on_failure()
    ladder.on_failure()
    ladder.on_success()
    assert ladder.on_failure() is Action.RETRY
    ladder.on_recreate_failed()
    ladder.on_recreate_ok()
    assert ladder.on_recreate_failed() is Action.RECREATE  # not "in a row" any more


def test_stuck_after_the_95_s_cap() -> None:
    assert STUCK_CAP_S == 95.0
    assert not is_stuck(94.9)
    assert is_stuck(95.0)


@pytest.mark.parametrize(
    "line",
    [
        "CUDA error: an illegal memory access was encountered",
        "ggml_cuda_compute_forward: cudaMalloc failed: out of memory",
        "panic: runtime error: index out of range",
        'level=ERROR source=sched.go msg="llama runner process has terminated: exit status 2"',
    ],
)
def test_crash_lines_are_found(line: str) -> None:
    log = f'[GIN] 2026/12/10 - 14:03:22 | 200 | 1ms | 127.0.0.1 | GET "/api/version"\n{line}\n'
    assert crash_lines(log) == [line]


def test_an_ordinary_log_has_no_crash_lines() -> None:
    log = 'time=2026 level=INFO msg="model loaded"\n[GIN] | 200 | POST "/api/chat"\n'
    assert crash_lines(log) == []
