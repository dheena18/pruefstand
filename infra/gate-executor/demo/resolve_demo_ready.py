"""Which release the public demo should run (T8.5 S6; N5.3, P5.3, UI13-03; D1402).

``resolve`` makes **exactly one** anonymous REST call, ``GET <api>/repos/<repo>/releases/latest``
(or ``/releases/tags/<tag>`` for a dispatched tag), takes ``tag_name`` and the
``browser_download_url`` of the assets ``demo-ready.json`` and ``image-digests.json`` and downloads
both through those URLs (``github.com/<repo>/releases/download/...``, never the API, never an
``/actions/`` path). It sends no ``Authorization`` header. Every way to fail (403/429 rate limit,
404 no release, network error, no ``demo-ready.json``, a mismatch) yields ``Outcome(None, note)``:
the caller exits 0 and keeps the deployed digest.

The digest is accepted only when ``demo-ready.json.tag == tag_name``, ``image-digests.json.tag ==
tag_name`` and ``demo-ready.json.digest`` equals the ``rag-demo`` digest of ``image-digests.json``
(``sha256:`` + 64 hex).
"""

import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass

API = "https://api.github.com"
DOWNLOADS = "https://github.com"
REPO = "dheena18/pruefstand"
DEMO_READY = "demo-ready.json"
IMAGE_DIGESTS = "image-digests.json"
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
TAG = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
MAX_BYTES = 1_000_000
TIMEOUT_S = 20
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "pruefstand-demo-nightly"}


class FetchError(Exception):
    """A request failed; ``status`` is the HTTP status or ``None`` for a network error."""

    def __init__(self, status: int | None, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class Release:
    """A verified release: its tag and the rag-demo image digest."""

    tag: str
    digest: str


@dataclass(frozen=True)
class Outcome:
    """``release`` is ``None`` when nothing may be deployed; ``note`` says why (one line)."""

    release: Release | None
    note: str


Fetch = Callable[[str], bytes]


def http_get(url: str) -> bytes:
    """GET ``url`` anonymously (no ``Authorization``), at most ``MAX_BYTES``.

    Raises:
        FetchError: HTTP error status, network error or an oversized body.
    """
    request = urllib.request.Request(url, headers=HEADERS)  # noqa: S310 (https in production)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:  # noqa: S310
            body: bytes = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise FetchError(exc.code, f"HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise FetchError(None, f"network error ({type(exc).__name__})") from exc
    if len(body) > MAX_BYTES:
        raise FetchError(None, "response larger than 1 MB")
    return body


def release_url(api: str, repo: str, tag: str = "") -> str:
    """The one API URL: ``releases/latest``, or ``releases/tags/<tag>``.

    >>> release_url("https://api.github.com", "o/r")
    'https://api.github.com/repos/o/r/releases/latest'
    >>> release_url("https://api.github.com", "o/r", "v1.2.3")
    'https://api.github.com/repos/o/r/releases/tags/v1.2.3'

    Raises:
        ValueError: ``tag`` is not ``v<major>.<minor>.<patch>``.
    """
    if not tag:
        return f"{api}/repos/{repo}/releases/latest"
    if not TAG.fullmatch(tag):
        msg = f"tag must look like v1.2.3, got {tag!r}"
        raise ValueError(msg)
    return f"{api}/repos/{repo}/releases/tags/{tag}"


def _json(raw: bytes) -> dict[str, object] | None:
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _assets(release: Mapping[str, object]) -> dict[str, str]:
    raw = release.get("assets")
    items = raw if isinstance(raw, list) else []
    return {
        str(a["name"]): str(a["browser_download_url"])
        for a in items
        if isinstance(a, dict) and "name" in a and "browser_download_url" in a
    }


def _api_failure(exc: FetchError) -> Outcome:
    if exc.status == 404:
        return Outcome(None, "no release yet (404); deployed digest unchanged")
    return Outcome(None, f"GitHub API unavailable ({exc.reason}); deployed digest unchanged")


def _check(tag: str, ready: Mapping[str, object], digests: Mapping[str, object]) -> Outcome:
    image = digests.get("rag-demo")
    if not isinstance(image, str) or not DIGEST.fullmatch(image):
        return Outcome(None, f"{IMAGE_DIGESTS} of {tag} has no rag-demo sha256 digest")
    if digests.get("tag") != tag:
        return Outcome(None, f"{IMAGE_DIGESTS} is for {digests.get('tag')!r}, not {tag}")
    if ready.get("tag") != tag:
        return Outcome(None, f"{DEMO_READY} is for {ready.get('tag')!r}, not {tag}")
    if ready.get("digest") != image:
        return Outcome(None, f"{DEMO_READY} digest differs from the rag-demo digest of {tag}")
    return Outcome(Release(tag, image), f"{tag} is demo-ready ({image})")


def _download(fetch: Fetch, name: str, link: str, prefix: str) -> dict[str, object] | Outcome:
    if not link.startswith(prefix) or "/actions/" in link:
        return Outcome(None, f"{name} is not a release download URL ({prefix}...)")
    try:
        parsed = _json(fetch(link))
    except FetchError as exc:
        return Outcome(None, f"download of {name} failed ({exc.reason})")
    return parsed if parsed is not None else Outcome(None, f"{name} is not a JSON object")


def resolve(
    fetch: Fetch, *, api: str = API, downloads: str = DOWNLOADS, repo: str = REPO, tag: str = ""
) -> Outcome:
    """The demo-ready release, or ``None`` with the reason (see the module docstring).

    Args:
        fetch: The GET function (``http_get``); every URL it is given is logged by the caller.
        api: API base URL.
        downloads: The only allowed origin of the asset URLs (``https://github.com``).
        repo: ``owner/name``.
        tag: A dispatched tag, or ``""`` for the latest release.

    Raises:
        ValueError: ``tag`` is malformed.
    """
    url = release_url(api, repo, tag)
    try:
        release = _json(fetch(url))
    except FetchError as exc:
        return _api_failure(exc)
    if release is None or not TAG.fullmatch(str(release.get("tag_name", ""))):
        return Outcome(None, "the release answer has no v<major>.<minor>.<patch> tag_name")
    tag_name = str(release["tag_name"])
    assets = _assets(release)
    if DEMO_READY not in assets:
        return Outcome(None, f"release {tag_name} is not demo-ready (no {DEMO_READY} asset)")
    if IMAGE_DIGESTS not in assets:
        return Outcome(None, f"release {tag_name} has no {IMAGE_DIGESTS} asset")
    prefix = f"{downloads}/{repo}/releases/download/{tag_name}/"
    files: dict[str, dict[str, object]] = {}
    for name in (DEMO_READY, IMAGE_DIGESTS):
        got = _download(fetch, name, assets[name], prefix)
        if isinstance(got, Outcome):
            return got
        files[name] = got
    return _check(tag_name, files[DEMO_READY], files[IMAGE_DIGESTS])
