"""llm-proxy https upstream with the per-instance bearer (ADR-0022, D1503, D1510, D1514).

The proxy reaches the Vast instance as ``https://$PRUEFSTAND_GPU_TUNNEL_HOST`` and adds
``Authorization: Bearer <bearer>`` itself. The bearer is read per request from the controller's
read-only mounted ``instance-secret.json``, sent only in that header, never in a URL; the
candidate's own key never goes upstream. No file or no host -> 503 "gpu offline", never a crash.
An upstream 401/403 is the proxy's problem, not the candidate's (502). At most 3 generator
requests are in flight (D1503), and an upstream call is stuck after 95 s. The fake upstream is
plain http on 127.0.0.1 (the config is built directly); no network.
"""

import http.client
import json
import logging
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import llm_proxy as proxy
import llm_proxy_upstream as upstream
import pytest
import yaml
from llm_proxy_policy import build_policy

ROOT = Path(__file__).resolve().parents[4]
CATALOGUE = yaml.safe_load((ROOT / "infra/gpu/models.yaml").read_text(encoding="utf-8"))["models"]
GEN, EMB = "qwen3.8:27b-q8_0", "bge-m3"
KEY = "unit-test-candidate-key"
BEARER = "Bearer-Token.For~Tests+only/0123456789="
HOST = "gpu.pruefstand.test"


@dataclass
class Seen:
    headers: list[dict[str, str]] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    status: int = 200
    hold_s: float = 0.0
    active: int = 0
    peak: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)


def _server(seen: Seen) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
            with seen.lock:
                seen.headers.append(dict(self.headers.items()))
                seen.paths.append(self.path)
                seen.active += 1
                seen.peak = max(seen.peak, seen.active)
            time.sleep(seen.hold_s)
            with seen.lock:
                seen.active -= 1
            reply = b'{"message": {"content": "ok"}}'
            self.send_response(seen.status)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib name
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def seen() -> Seen:
    return Seen()


def _secret(path: Path, bearer: str = BEARER) -> Path:
    path.write_text(json.dumps({"bearer": bearer}), encoding="utf-8")
    return path


@pytest.fixture
def secret(tmp_path: Path) -> Path:
    return _secret(tmp_path / "instance-secret.json")


@pytest.fixture
def port(seen: Seen, secret: Path) -> Iterator[int]:
    up = _server(seen)
    cfg = proxy.ProxyConfig(
        key=KEY,
        policy=build_policy(CATALOGUE, [GEN, EMB]),
        upstream=f"http://127.0.0.1:{up.server_address[1]}",
        bearer_file=str(secret),  # built directly: check_upstream never pairs a bearer with http
        timeout_s=5,
    )
    server = proxy.serve(cfg, ("127.0.0.1", 0))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield int(server.server_address[1])
    server.shutdown()
    up.shutdown()


def _post(port: int, path: str, body: dict[str, Any]) -> tuple[int, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", path, json.dumps(body).encode(), {"Authorization": f"Bearer {KEY}"})
    resp = conn.getresponse()
    raw = resp.read()
    conn.close()
    return resp.status, json.loads(raw)


def _chat() -> dict[str, Any]:
    messages = [{"role": "user", "content": "Kündigungsfrist?"}]
    return {"model": GEN, "messages": messages, "stream": False}


def test_the_bearer_goes_upstream_in_the_header_only_and_the_candidate_key_never(
    port: int, seen: Seen, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    status, _ = _post(port, "/api/chat", _chat())
    assert status == 200
    (headers,) = seen.headers
    assert headers["Authorization"] == f"Bearer {BEARER}"
    assert KEY not in json.dumps(headers)
    assert seen.paths == ["/api/chat"]  # no ?token= or any query
    assert BEARER not in caplog.text


@pytest.mark.parametrize("code", [401, 403])
def test_an_upstream_auth_refusal_is_a_502_for_the_candidate(
    port: int, seen: Seen, code: int
) -> None:
    seen.status = code
    status, body = _post(port, "/api/chat", _chat())
    assert status == 502
    assert body == {"error": "upstream refused the proxy's credential"}


def test_at_most_three_generator_requests_are_in_flight(port: int, seen: Seen) -> None:
    seen.hold_s = 0.4
    results: list[int] = []
    threads = [
        threading.Thread(target=lambda: results.append(_post(port, "/api/chat", _chat())[0]))
        for _ in range(6)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert results == [200] * 6
    assert seen.peak == upstream.GENERATOR_IN_FLIGHT == 3


def test_embeddings_are_not_held_behind_the_generator_limit(port: int, seen: Seen) -> None:
    seen.hold_s = 0.4
    body = {"model": EMB, "input": ["Mietvertrag"]}
    threads = [threading.Thread(target=_post, args=(port, "/api/embed", body)) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert seen.peak == 5


def test_a_new_instance_bearer_is_used_without_a_restart(
    port: int, seen: Seen, secret: Path
) -> None:
    _post(port, "/api/chat", _chat())
    _secret(secret, "Another-Bearer-For-The-Next-Instance-0123456789")
    _post(port, "/api/chat", _chat())
    assert [h["Authorization"] for h in seen.headers] == [
        f"Bearer {BEARER}",
        "Bearer Another-Bearer-For-The-Next-Instance-0123456789",
    ]


@pytest.mark.parametrize("content", [None, "{", '{"bearer": "short"}', '{"bearer": "a b"}'])
def test_no_valid_bearer_file_is_gpu_offline(
    port: int, seen: Seen, secret: Path, content: str | None
) -> None:
    if content is None:
        secret.unlink()
    else:
        secret.write_text(content, encoding="utf-8")
    assert _post(port, "/api/chat", _chat()) == (503, {"error": "gpu offline"})
    assert seen.headers == []


def test_no_tunnel_host_is_gpu_offline_not_a_crash(tmp_path: Path, secret: Path) -> None:
    up = upstream.check_upstream("https://", str(secret))
    assert up.base is None
    fwd = upstream.Forward("POST", "/api/chat", b"{}")
    assert upstream.forward(up, fwd, 1.0) == (503, b'{"error": "gpu offline"}')


def test_the_proxy_refuses_to_run_as_root() -> None:
    with pytest.raises(SystemExit, match="root"):
        proxy.refuse_root(0)
    proxy.refuse_root(10001)


def test_the_stuck_cap_is_95_seconds() -> None:
    assert proxy.UPSTREAM_TIMEOUT_S == 95.0


FILE = "/run/pruefstand-gpu/instance-secret.json"


def test_https_upstream_needs_a_bearer_file_and_a_dns_name() -> None:
    up = upstream.check_upstream(f"https://{HOST}", FILE)
    assert (up.base, str(up.bearer_file)) == (f"https://{HOST}", FILE)
    assert upstream.check_upstream(f"https://{HOST}/", FILE).base == f"https://{HOST}"


@pytest.mark.parametrize(
    ("url", "bearer_file"),
    [
        (f"https://{HOST}", None),  # https without the bearer file
        ("http://172.17.0.1:11434", FILE),  # the bearer never travels in clear
        ("https://192.0.2.10", FILE),  # an IP has no certificate for the tunnel
        (f"https://{HOST}/api", FILE),
        (f"https://{HOST}?token=x", FILE),
        (f"https://user@{HOST}", FILE),
        ("https://GPU.Pruefstand.test", FILE),
        (f"https://{HOST}", "relative/secret.json"),
    ],
)
def test_bad_upstream_settings_refuse_to_start(url: str, bearer_file: str | None) -> None:
    with pytest.raises(ValueError, match="LLM_PROXY_UPSTREAM"):
        upstream.check_upstream(url, bearer_file)


def test_the_bearer_shape_is_the_controllers_contract() -> None:
    assert upstream.BEARER_RE.fullmatch("x" * 43)  # secrets.token_urlsafe(32)
    assert not upstream.BEARER_RE.fullmatch("x" * 31)


def test_config_from_env_reads_the_https_upstream_and_bearer_file() -> None:
    policy = json.dumps({GEN: next(e for e in CATALOGUE if e["tag"] == GEN)})
    env = {
        "PRUEFSTAND_CANDIDATE_API_KEY": KEY,
        "LLM_PROXY_POLICY": policy,
        "LLM_PROXY_UPSTREAM": f"https://{HOST}",
        "LLM_PROXY_BEARER_FILE": FILE,
    }
    cfg = proxy.config_from_env(env)
    assert (cfg.upstream, cfg.bearer_file) == (f"https://{HOST}", FILE)
    assert BEARER not in repr(cfg)
    assert BEARER not in repr(upstream.check_upstream(f"https://{HOST}", FILE))


def test_compose_mounts_the_secret_dir_read_only_and_needs_no_gpu_to_start() -> None:
    compose = yaml.safe_load((ROOT / "infra/gate-executor/compose.executor.yml").read_text("utf-8"))
    svc = compose["services"]["llm-proxy"]
    env = svc["environment"]
    assert env["LLM_PROXY_UPSTREAM"] == "https://${PRUEFSTAND_GPU_TUNNEL_HOST:-}"
    assert env["LLM_PROXY_BEARER_FILE"] == "/run/pruefstand-gpu/instance-secret.json"
    assert "LLM_PROXY_UPSTREAM_BEARER" not in env
    assert "PRUEFSTAND_GPU_BEARER_TOKEN" not in json.dumps(svc)
    (vol,) = svc["volumes"]
    assert vol["target"] == "/run/pruefstand-gpu"
    assert vol["read_only"] is True
    assert vol["source"] == "${PRUEFSTAND_DATA_ROOT:-/mnt/pruefstand}/gpu/secret"
    assert vol["bind"] == {"create_host_path": False}
    dockerfile = (ROOT / "infra/gate-executor/llm-proxy/Dockerfile").read_text("utf-8")
    assert "llm_proxy_upstream.py" in dockerfile


def test_an_unreadable_bearer_file_is_a_502_logged_once(
    port: int,
    seen: Seen,
    secret: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # the proxy runs under another uid than the file's owner: not "gpu offline" but a config error
    real = Path.read_text

    def deny(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == secret:
            raise PermissionError(13, "Permission denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", deny)
    monkeypatch.setattr(upstream, "UNREADABLE_WARNED", threading.Event())
    expected = (502, {"error": "bearer file unreadable: uid mismatch"})
    with caplog.at_level(logging.ERROR, logger="llm_proxy"):
        assert _post(port, "/api/chat", _chat()) == expected
        assert _post(port, "/api/chat", _chat()) == expected
    assert sum("uid mismatch" in r.getMessage() for r in caplog.records) == 1
    assert seen.headers == []
