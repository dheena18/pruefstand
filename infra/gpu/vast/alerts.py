"""Controller alerts: one issue, "GPU controller", in the private repo (ADR-0022 item 5, D1511).

Every text passes :func:`sanitize` first: IP addresses, hostnames and URLs, bearer values, long
token-like strings and instance ids are replaced, so an alert never carries an address, the tunnel
domain or a secret. Without a transport (no ``PRUEFSTAND_ALERT_TOKEN``), or when GitHub fails, the
alert is appended to a local JSONL file under the data root instead; it is never dropped.
"""

import fcntl
import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from vast.http_json import Transport

ISSUE_TITLE = "GPU controller"
PER_PAGE = 100
MAX_PAGES = 10
_RULES = (
    (
        re.compile(r"\b(\w*(?:password|passwd|token|secret|key))(\s*[=:]\s*)\S+", re.IGNORECASE),
        r"\1\2[redacted]",
    ),
    (re.compile(r"https?://\S+"), "[url]"),
    (re.compile(r"Bearer\s+\S+", re.IGNORECASE), "Bearer [token]"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[addr]"),
    (re.compile(r"\b[0-9a-fA-F]{0,4}(?::[0-9a-fA-F]{0,4}){2,7}\b"), "[addr]"),
    (re.compile(r"\b(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,63}\b"), "[host]"),
    (re.compile(r"[A-Za-z0-9+/=_~.-]{24,}"), "[token]"),
    (re.compile(r"\b\d{6,}\b"), "[id]"),
)


def sanitize(text: str) -> str:
    """``text`` with addresses, hostnames, URLs, tokens and long ids replaced."""
    for pattern, repl in _RULES:
        text = pattern.sub(repl, text)
    return text


class AlertSink:
    """Posts sanitized alerts as comments on the one "GPU controller" issue.

    The issue number is looked up once and then kept, in memory and in ``alert-issue.json`` next
    to the fallback file (the CLI's other processes share it). The lookup holds a thread lock and
    an ``flock`` on ``alert-issue.lock``. It reads the open issues through the paginated REST list
    (never search), exact title, pull requests skipped, oldest first. GitHub's list lags a fresh
    issue by seconds; that lag opened a second issue in block 1. After a create it lists again: if
    an older issue with the title exists, the new one is closed and the older one used.
    """

    def __init__(self, *, repo: str, transport: Transport | None, fallback: Path) -> None:
        """``repo`` = ``owner/name``; ``transport`` = GitHub REST or ``None`` (file only)."""
        self._repo = repo
        self._call = transport
        self._fallback = fallback
        self._state = fallback.parent / "alert-issue.json"
        self._number: int | None = None
        self._lock = threading.Lock()

    def _get(self, path: str) -> object:
        assert self._call is not None  # noqa: S101 - only called with a transport
        status, body = self._call("GET", f"/repos/{self._repo}{path}", None)
        return body if status == 200 else None

    def _find(self) -> int | None:
        found: list[int] = []
        for page in range(1, MAX_PAGES + 1):
            issues = self._get(f"/issues?state=open&per_page={PER_PAGE}&page={page}")
            if not isinstance(issues, list):
                break
            found += [
                i["number"]
                for i in issues
                if isinstance(i, dict) and i.get("title") == ISSUE_TITLE
                and "pull_request" not in i and isinstance(i.get("number"), int)
            ]  # fmt: skip
            if len(issues) < PER_PAGE:
                break
        return min(found) if found else None

    def _persisted(self) -> int | None:
        try:
            number = json.loads(self._state.read_text(encoding="utf-8")).get("number")
        except (OSError, ValueError, AttributeError):
            return None
        if not isinstance(number, int) or isinstance(number, bool):
            return None
        issue = self._get(f"/issues/{number}")
        if not isinstance(issue, dict):
            return None
        ok = issue.get("state") == "open" and issue.get("title") == ISSUE_TITLE
        return number if ok else None

    def _create(self) -> int | None:
        assert self._call is not None  # noqa: S101
        body = {"title": ISSUE_TITLE, "body": "Alerts of the on-demand GPU controller (ADR-0022)."}
        status, made = self._call("POST", f"/repos/{self._repo}/issues", body)
        number = made.get("number") if status == 201 and isinstance(made, dict) else None
        if not isinstance(number, int):
            return None
        older = self._find()  # a race with another process: keep the oldest issue
        if older is not None and older < number:
            self._call("PATCH", f"/repos/{self._repo}/issues/{number}", {"state": "closed"})
            return older
        return number

    def _save(self, number: int) -> None:
        tmp = self._state.with_suffix(".tmp")
        tmp.write_text(json.dumps({"number": number}), encoding="utf-8")
        tmp.replace(self._state)

    def _issue_number(self) -> int | None:
        if self._number is not None:
            return self._number
        self._state.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self._state.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            number = self._persisted() or self._find() or self._create()
            if number is not None:
                self._save(number)
            self._number = number
            return number

    def _post(self, text: str) -> bool:
        if self._call is None:
            return False
        number = self._issue_number()
        if number is None:
            return False
        status, _ = self._call(
            "POST", f"/repos/{self._repo}/issues/{number}/comments", {"body": text}
        )
        return status == 201

    def send(self, text: str) -> None:
        """Sanitize ``text`` and post it; on any failure append it to the fallback file."""
        clean = sanitize(text)
        if self._post(clean):
            return
        entry: dict[str, Any] = {
            "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "text": clean,
            "delivered": False,
        }
        self._fallback.parent.mkdir(parents=True, exist_ok=True)
        with self._fallback.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
