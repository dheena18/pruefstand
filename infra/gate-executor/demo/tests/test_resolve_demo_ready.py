"""resolve_demo_ready (T8.5 S6, UI13-03, N5.3, P5.3): one anonymous API call, two download URLs.

A local ``http.server`` plays api.github.com (``/api``) and github.com (``/dl``) and serves the
release answer and the two assets from ``fixtures/`` (shaped like the REST answer; no release of
the public repo exists yet to record, D1402).
"""

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from resolve_demo_ready import Release, http_get, release_url, resolve

FIXTURES = Path(__file__).parent / "fixtures"
REPO = "dheena18/pruefstand"


@dataclass
class LocalGitHub:
    """Serves ``/api/repos/<repo>/releases/...`` and ``/dl/<repo>/releases/download/...``."""

    base: str = ""
    requests: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    status: dict[str, int] = field(default_factory=dict)
    bodies: dict[str, bytes] = field(default_factory=dict)

    @property
    def api(self) -> str:
        return f"{self.base}/api"

    @property
    def downloads(self) -> str:
        return f"{self.base}/dl"

    def release(self) -> dict[str, object]:
        text = (FIXTURES / "release.json").read_text(encoding="utf-8")
        text = text.replace("{api}", self.api).replace("{downloads}", self.downloads)
        value: dict[str, object] = json.loads(text)
        return value

    def set_release(self, value: dict[str, object]) -> None:
        for path in ("/releases/latest", "/releases/tags/v0.1.0"):
            self.bodies[f"/api/repos/{REPO}{path}"] = json.dumps(value).encode()

    def set_asset(self, name: str, value: object) -> None:
        self.bodies[f"/dl/{REPO}/releases/download/v0.1.0/{name}"] = json.dumps(value).encode()


def _handler(local: LocalGitHub) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            local.requests.append((self.path, dict(self.headers.items())))
            status = local.status.get(self.path, 200 if self.path in local.bodies else 404)
            body = local.bodies.get(self.path, b"{}") if status == 200 else b"{}"
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            del format, args

    return Handler


@pytest.fixture
def github() -> Iterator[LocalGitHub]:
    local = LocalGitHub()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(local))
    local.base = f"http://127.0.0.1:{server.server_address[1]}"
    local.set_release(local.release())
    for name in ("demo-ready.json", "image-digests.json"):
        local.set_asset(name, json.loads((FIXTURES / name).read_text(encoding="utf-8")))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield local
    server.shutdown()
    server.server_close()


DIGEST = "sha256:" + "a" * 64
LATEST = f"/api/repos/{REPO}/releases/latest"


def _resolve(github: LocalGitHub, tag: str = "") -> tuple[Release | None, str]:
    out = resolve(http_get, api=github.api, downloads=github.downloads, repo=REPO, tag=tag)
    return out.release, out.note


def _paths(github: LocalGitHub) -> list[str]:
    return [path for path, _ in github.requests]


def test_one_api_call_then_the_two_browser_download_urls(github: LocalGitHub) -> None:
    release, note = _resolve(github)
    assert release == Release("v0.1.0", DIGEST)
    assert "demo-ready" in note
    paths = _paths(github)
    assert paths[0] == LATEST
    assert [p for p in paths if p.startswith("/api/")] == [LATEST]
    assert sorted(paths[1:]) == [
        f"/dl/{REPO}/releases/download/v0.1.0/demo-ready.json",
        f"/dl/{REPO}/releases/download/v0.1.0/image-digests.json",
    ]
    assert not any("/actions/" in p or "/releases/assets/" in p for p in paths)


def test_no_authorization_header_is_ever_sent(github: LocalGitHub) -> None:
    _resolve(github)
    assert github.requests
    for _, headers in github.requests:
        assert "authorization" not in {k.lower() for k in headers}


def test_a_tag_uses_releases_tags_still_one_api_call(github: LocalGitHub) -> None:
    release, _ = _resolve(github, tag="v0.1.0")
    assert release is not None
    assert [p for p in _paths(github) if p.startswith("/api/")] == [
        f"/api/repos/{REPO}/releases/tags/v0.1.0"
    ]


def test_a_malformed_tag_is_refused_before_any_request() -> None:
    with pytest.raises(ValueError, match=r"v1\.2\.3"):
        release_url("https://api.github.com", REPO, "main; rm -rf /")


@pytest.mark.parametrize(("status", "word"), [(403, "HTTP 403"), (429, "HTTP 429"), (404, "404")])
def test_api_errors_mean_nothing_to_deploy(github: LocalGitHub, status: int, word: str) -> None:
    github.status[LATEST] = status
    release, note = _resolve(github)
    assert release is None
    assert word in note
    assert "unchanged" in note
    assert _paths(github) == [LATEST]


def test_network_error_means_nothing_to_deploy() -> None:
    out = resolve(http_get, api="http://127.0.0.1:9", downloads="http://127.0.0.1:9", repo=REPO)
    assert out.release is None
    assert "network error" in out.note


def test_a_release_without_demo_ready_json_is_not_demo_ready(github: LocalGitHub) -> None:
    release = github.release()
    assets = release["assets"]
    assert isinstance(assets, list)
    release["assets"] = [a for a in assets if a["name"] != "demo-ready.json"]
    github.set_release(release)
    got, note = _resolve(github)
    assert got is None
    assert "not demo-ready" in note
    assert _paths(github) == [LATEST]


def test_demo_ready_for_another_tag_is_refused(github: LocalGitHub) -> None:
    github.set_asset("demo-ready.json", {"tag": "v0.0.9", "digest": DIGEST})
    release, note = _resolve(github)
    assert release is None
    assert "demo-ready.json is for 'v0.0.9'" in note


def test_demo_ready_digest_must_equal_the_rag_demo_digest(github: LocalGitHub) -> None:
    github.set_asset("demo-ready.json", {"tag": "v0.1.0", "digest": "sha256:" + "c" * 64})
    release, note = _resolve(github)
    assert release is None
    assert "differs" in note


@pytest.mark.parametrize("bad", [None, "latest", "sha256:abc", "sha256:" + "A" * 64])
def test_image_digests_without_a_sha256_rag_demo_digest_is_rejected(
    github: LocalGitHub, bad: str | None
) -> None:
    github.set_asset("image-digests.json", {"tag": "v0.1.0", "rag-demo": bad})
    release, note = _resolve(github)
    assert release is None
    assert "no rag-demo sha256 digest" in note


def test_an_asset_url_outside_the_release_downloads_is_never_fetched(github: LocalGitHub) -> None:
    release = github.release()
    text = json.dumps(release).replace(
        f"{github.downloads}/{REPO}/releases/download/v0.1.0/demo-ready.json",
        f"{github.api}/repos/{REPO}/actions/artifacts/1/zip",
    )
    github.set_release(json.loads(text))
    got, note = _resolve(github)
    assert got is None
    assert "not a release download URL" in note
    assert _paths(github) == [LATEST]


def test_image_digests_for_another_tag_is_refused(github: LocalGitHub) -> None:
    github.set_asset("image-digests.json", {"tag": "v0.0.9", "rag-demo": DIGEST})
    release, note = _resolve(github)
    assert release is None
    assert "image-digests.json is for 'v0.0.9'" in note


def test_an_asset_url_of_another_repo_is_never_fetched(github: LocalGitHub) -> None:
    """An off-origin release download without ``/actions/``: only the prefix check refuses it."""
    other = f"{github.downloads}/other/repo/releases/download/v0.1.0/demo-ready.json"
    github.bodies["/dl/other/repo/releases/download/v0.1.0/demo-ready.json"] = json.dumps(
        {"tag": "v0.1.0", "digest": DIGEST}
    ).encode()
    text = json.dumps(github.release()).replace(
        f"{github.downloads}/{REPO}/releases/download/v0.1.0/demo-ready.json", other
    )
    github.set_release(json.loads(text))
    got, note = _resolve(github)
    assert got is None
    assert "not a release download URL" in note
    assert _paths(github) == [LATEST]


def test_a_non_json_answer_is_nothing_to_deploy(github: LocalGitHub) -> None:
    github.bodies[LATEST] = b"<html>"
    release, note = _resolve(github)
    assert release is None
    assert "tag_name" in note
