"""Exactly one "GPU controller" issue (block 1 opened two, 4 s apart).

GitHub's issue list lags a fresh issue by seconds, so a second alert that listed again created a
second issue. The sink now remembers the number (in memory and in ``alert-issue.json`` next to the
fallback file), serialises the lookup with a lock, lists open issues by exact title through the
paginated REST list (never search), and re-lists after a create to settle a race.
"""

import json
import threading
from pathlib import Path
from typing import Any

from vast.alerts import ISSUE_TITLE, AlertSink

REPO = "owner/private"


class LaggingHub:
    """GitHub REST: the issue list never shows issues created during the test (list lag)."""

    def __init__(self, listed: list[dict[str, Any]] | None = None) -> None:
        self.listed = listed or []
        self.created: list[int] = []
        self.calls: list[tuple[str, str]] = []
        self.closed: list[int] = []
        self.lock = threading.Lock()

    def __call__(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        with self.lock:
            self.calls.append((method, path))
            if method == "GET" and "/issues?" in path:
                page = int(path.rsplit("page=", 1)[1])
                open_ = [i for i in self.listed if i.get("state", "open") == "open"]
                return 200, open_[(page - 1) * 100 : page * 100]
            if method == "GET":  # one issue
                number = int(path.rsplit("/", 1)[1])
                known = {i["number"]: i for i in self.listed}
                if number in self.created:
                    return 200, {"number": number, "title": ISSUE_TITLE, "state": "open"}
                return (200, known[number]) if number in known else (404, {})
            if method == "PATCH":
                self.closed.append(int(path.rsplit("/", 1)[1]))
                return 200, {}
            if path.endswith("/issues"):
                self.created.append(40 + len(self.created))
                return 201, {"number": self.created[-1]}
            return 201, {}

    def comments_on(self) -> list[str]:
        return [p for m, p in self.calls if m == "POST" and p.endswith("/comments")]


def _sink(hub: LaggingHub, root: Path) -> AlertSink:
    return AlertSink(repo=REPO, transport=hub, fallback=root / "alerts.jsonl")


def test_two_quick_alerts_open_exactly_one_issue(tmp_path: Path) -> None:
    hub = LaggingHub()
    sink = _sink(hub, tmp_path)
    sink.send("block 1: READY")
    sink.send("block 1 done")
    assert hub.created == [40]
    assert hub.comments_on() == [f"/repos/{REPO}/issues/40/comments"] * 2


def test_two_processes_share_the_issue_number(tmp_path: Path) -> None:
    hub = LaggingHub()
    _sink(hub, tmp_path).send("from serve")
    _sink(hub, tmp_path).send("from the proof command")  # a second process, same data root
    assert hub.created == [40]
    assert json.loads((tmp_path / "alert-issue.json").read_text("utf-8")) == {"number": 40}


def test_concurrent_alerts_open_one_issue(tmp_path: Path) -> None:
    hub = LaggingHub()
    threads = [
        threading.Thread(target=_sink(hub, tmp_path).send, args=(f"alert {i}",)) for i in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert hub.created == [40]
    assert len(hub.comments_on()) == 4


def test_the_title_is_found_on_a_later_page_and_prs_are_ignored(tmp_path: Path) -> None:
    filler = [{"number": n, "title": f"other {n}"} for n in range(100, 200)]
    pr = {"number": 7, "title": ISSUE_TITLE, "pull_request": {}}
    hub = LaggingHub([*filler, pr, {"number": 12, "title": ISSUE_TITLE + " (old)"},
                      {"number": 31, "title": ISSUE_TITLE}])  # fmt: skip
    _sink(hub, tmp_path).send("x")
    assert hub.created == []
    assert hub.comments_on() == [f"/repos/{REPO}/issues/31/comments"]
    pages = [p for m, p in hub.calls if m == "GET" and "/issues?" in p]
    assert pages == [
        f"/repos/{REPO}/issues?state=open&per_page=100&page=1",
        f"/repos/{REPO}/issues?state=open&per_page=100&page=2",
    ]
    assert all("search" not in p for _, p in hub.calls)


def test_of_two_open_issues_the_oldest_is_used(tmp_path: Path) -> None:
    hub = LaggingHub([{"number": 33, "title": ISSUE_TITLE}, {"number": 32, "title": ISSUE_TITLE}])
    _sink(hub, tmp_path).send("x")
    assert hub.comments_on() == [f"/repos/{REPO}/issues/32/comments"]


def test_a_persisted_issue_closed_by_the_owner_is_not_reused(tmp_path: Path) -> None:
    (tmp_path / "alert-issue.json").write_text('{"number": 9}', encoding="utf-8")
    hub = LaggingHub([{"number": 9, "title": ISSUE_TITLE, "state": "closed"}])
    _sink(hub, tmp_path).send("x")
    assert hub.created == [40]
    assert hub.comments_on() == [f"/repos/{REPO}/issues/40/comments"]


def test_a_create_race_keeps_the_oldest_and_closes_the_new_one(tmp_path: Path) -> None:
    hub = LaggingHub()
    real = hub.__call__

    def racing(method: str, path: str, body: Any) -> tuple[int, Any]:
        reply = real(method, path, body)
        if method == "POST" and path.endswith("/issues"):  # another process won meanwhile
            hub.listed = [{"number": 39, "title": ISSUE_TITLE}]
        return reply

    AlertSink(repo=REPO, transport=racing, fallback=tmp_path / "alerts.jsonl").send("x")
    assert hub.closed == [40]
    assert hub.comments_on() == [f"/repos/{REPO}/issues/39/comments"]
