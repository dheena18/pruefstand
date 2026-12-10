"""Controller alerts: one issue, "GPU controller", in the private repo (ADR-0022 item 5, D1511).

Every text passes :func:`sanitize` first: IP addresses, hostnames and URLs, bearer values, long
token-like strings and instance ids are replaced, so an alert never carries an address, the tunnel
domain or a secret. Without a transport (no ``PRUEFSTAND_ALERT_TOKEN``), or when GitHub fails, the
alert is appended to a local JSONL file under the data root instead; it is never dropped.
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from vast.http_json import Transport

ISSUE_TITLE = "GPU controller"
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
    """Posts sanitized alerts as comments on the one "GPU controller" issue."""

    def __init__(self, *, repo: str, transport: Transport | None, fallback: Path) -> None:
        """``repo`` = ``owner/name``; ``transport`` = GitHub REST or ``None`` (file only)."""
        self._repo = repo
        self._call = transport
        self._fallback = fallback

    def _issue_number(self) -> int | None:
        assert self._call is not None  # noqa: S101 - only called with a transport
        status, issues = self._call(
            "GET", f"/repos/{self._repo}/issues?state=open&per_page=100", None
        )
        if status != 200 or not isinstance(issues, list):
            return None
        for issue in issues:
            if isinstance(issue, dict) and issue.get("title") == ISSUE_TITLE:
                number = issue.get("number")
                return number if isinstance(number, int) else None
        body = {"title": ISSUE_TITLE, "body": "Alerts of the on-demand GPU controller (ADR-0022)."}
        status, made = self._call("POST", f"/repos/{self._repo}/issues", body)
        number = made.get("number") if status == 201 and isinstance(made, dict) else None
        return number if isinstance(number, int) else None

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
