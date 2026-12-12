"""A small JSON-over-HTTPS transport for the controller's API calls (Vast, GitHub).

``Transport(method, path, body) -> (status, parsed JSON or None)``. The bearer goes only into the
``Authorization`` header; redirects are never followed; a network failure is status 0. Nothing here
logs or raises with the URL's host, the header or the body.

Every request carries ``User-Agent: pruefstand-controller/<VERSION>`` (the opener's default too):
Cloudflare's Browser Integrity Check answers urllib's own ``Python-urllib/3.x`` with a 403 at the
edge, which failed instance 1 of block 1 (D1512).
"""

import json
import urllib.error
import urllib.request
from collections.abc import Callable

Transport = Callable[[str, str, object], tuple[int, object]]
TIMEOUT_S = 30.0
VERSION = "1.0.0"  # the agent version: set only here (llm_proxy_upstream keeps a test-pinned copy)
USER_AGENT = f"pruefstand-controller/{VERSION}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return


# no environment proxies (HTTP_PROXY etc.), no redirects
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
OPENER.addheaders = [("User-agent", USER_AGENT)]  # replaces urllib's Python-urllib/3.x


def _parse(raw: bytes) -> object:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def https_transport(
    base: str, bearer: str | None, extra_headers: dict[str, str] | None = None
) -> Transport:
    """A transport for ``base`` (``https://`` only) that adds ``Authorization: Bearer <bearer>``.

    ``bearer=None`` sends no credential (the "refused without a token" checks).

    Raises:
        ValueError: when ``base`` is not https.
    """
    if not base.startswith("https://"):
        msg = "transport base must be https"
        raise ValueError(msg)

    def call(method: str, path: str, body: object) -> tuple[int, object]:
        headers = {"Accept": "application/json"}
        if bearer is not None:
            headers["Authorization"] = f"Bearer {bearer}"
        headers |= extra_headers or {}
        headers["User-Agent"] = USER_AGENT  # last: no caller replaces it
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=data, method=method, headers=headers)  # noqa: S310 - https only
        try:
            with OPENER.open(req, timeout=TIMEOUT_S) as resp:
                return int(resp.status), _parse(resp.read())
        except urllib.error.HTTPError as err:
            return int(err.code), _parse(err.read())
        except (urllib.error.URLError, OSError):
            return 0, None

    return call
