"""Health rules while an instance serves jobs (ADR-0022 item 5, D1503, D1512).

Ladder (owner plan): a failed job is retried at most twice; the next failure restarts Ollama; the
one after that destroys the instance, blacklists the host and recreates elsewhere. Two failed
recreates in a row open the breaker: no more creates, the job is failed and an alert goes out.
A request open for 95 s is stuck (D1503). :func:`classify_beat` sorts a heartbeat status:
a 502/503 means Ollama behind a working route fails (:meth:`Ladder.on_server_error`); no answer,
a 4xx or a 52x means the route itself fails (a tunnel stop, D1512). :func:`crash_lines` finds
Ollama, CUDA and out-of-memory failures in a copied ``ollama.log``.
"""

import re
from enum import Enum
from typing import Literal

BeatClass = Literal["ok", "server", "tunnel"]

STUCK_CAP_S = 95.0
MAX_RETRIES = 2
MAX_RECREATES_IN_A_ROW = 2
_CRASH = re.compile(
    r"CUDA error|out of memory|cudaMalloc failed|^panic:|runner process has terminated|SIGSEGV",
    re.IGNORECASE,
)


class Action(Enum):
    """What the controller does next."""

    RETRY = "retry"
    RESTART_OLLAMA = "restart-ollama"
    RECREATE = "recreate"
    BREAKER = "breaker"


class Ladder:
    """The response ladder; one per block."""

    def __init__(self) -> None:
        """Start with nothing failed."""
        self._failures = 0
        self._recreates_failed = 0
        self.open = False

    def on_failure(self) -> Action:
        """A job or health check failed: the next rung."""
        if self.open:
            return Action.BREAKER
        self._failures += 1
        if self._failures <= MAX_RETRIES:
            return Action.RETRY
        if self._failures == MAX_RETRIES + 1:
            return Action.RESTART_OLLAMA
        self._failures = 0
        return Action.RECREATE

    def on_server_error(self) -> Action:
        """Ollama fails behind a working route (heartbeat 502/503): restart first, then the ladder.

        >>> ladder = Ladder()
        >>> [ladder.on_server_error().value for _ in range(2)]
        ['restart-ollama', 'recreate']
        """
        if self.open:
            return Action.BREAKER
        if self._failures <= MAX_RETRIES:
            self._failures = MAX_RETRIES + 1
            return Action.RESTART_OLLAMA
        self._failures = 0
        return Action.RECREATE

    def on_success(self) -> None:
        """A job finished: failures start from zero again."""
        self._failures = 0

    def on_recreate_failed(self) -> Action:
        """A recreated instance did not become ready (boot timeout, ready check)."""
        self._recreates_failed += 1
        if self._recreates_failed >= MAX_RECREATES_IN_A_ROW:
            self.open = True
            return Action.BREAKER
        return Action.RECREATE

    def on_recreate_ok(self) -> None:
        """A recreated instance became ready."""
        self._recreates_failed = 0


def classify_beat(status: int) -> BeatClass:
    """The class of a heartbeat's HTTP status (0 = no answer).

    >>> [classify_beat(s) for s in (200, 502, 503, 0, 403, 530)]
    ['ok', 'server', 'server', 'tunnel', 'tunnel', 'tunnel']
    """
    if status == 200:
        return "ok"
    if status == 0 or 400 <= status < 500 or 520 <= status <= 530:  # 52x and 530: the CDN edge
        return "tunnel"
    return "server"


def is_stuck(elapsed_s: float) -> bool:
    """True once a request has been open for :data:`STUCK_CAP_S` seconds."""
    return elapsed_s >= STUCK_CAP_S


def crash_lines(log: str) -> list[str]:
    """The lines of ``log`` that show an Ollama, CUDA or out-of-memory failure."""
    return [line for line in log.splitlines() if _CRASH.search(line)]
