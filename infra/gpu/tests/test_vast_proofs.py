"""Instance-1 proofs on the VM side (ADR-0022 item 10, D1512, D1514; Opus review of A5b).

The per-instance create ``env`` must not drop the template's env, ports or ``PORTAL_CONFIG``; the
bearer opens the API and every wrong form is refused. Outputs never hold a secret.
"""

from typing import Any

import pytest
from vast.proofs import (
    TEMPLATE_ENV,
    check_auth_forms,
    check_ports,
    check_template_env,
    run_proofs,
)
from vast.remote import RemoteCommand

PORTAL = (
    "localhost:1111:11111:/:Instance Portal|localhost:21434:11434:/:Ollama API|"
    "localhost:8080:18080:/:Jupyter|localhost:8080:8080:/terminals/1:Jupyter Terminal"
)
GOOD_ENV = "\n".join(
    [
        "OLLAMA_MODEL=",
        "OLLAMA_MAX_LOADED_MODELS=3",
        "OLLAMA_NUM_PARALLEL=4",
        "OLLAMA_KEEP_ALIVE=-1",
        "OLLAMA_FLASH_ATTENTION=1",
        "OLLAMA_KV_CACHE_TYPE=q8_0",
        f"PORTAL_CONFIG={PORTAL}",
        "LOADER_COMMIT=" + "a" * 40,
        "LOADER_SHA256=" + "b" * 64,
    ]
).encode()
BEARER = "x" * 43


def test_the_remote_command_reads_only_non_secret_names() -> None:
    cmd = RemoteCommand.TEMPLATE_ENV.value
    assert cmd.startswith("tr '\\0' '\\n' < /proc/1/environ | grep -E '^(")
    for secret in ("WEB_PASSWORD", "CF_TUNNEL_TOKEN", "CONTAINER_API_KEY", "OPEN_BUTTON_TOKEN"):
        assert secret not in cmd
    assert set(TEMPLATE_ENV) <= set(cmd.split("'^(")[1].split(")=")[0].split("|"))


def test_the_template_env_survives() -> None:
    assert check_template_env(GOOD_ENV) == []


@pytest.mark.parametrize(
    ("drop", "problem"),
    [
        (b"PORTAL_CONFIG=", "PORTAL_CONFIG"),
        (b"OLLAMA_NUM_PARALLEL=4", "OLLAMA_NUM_PARALLEL"),
        (b"LOADER_COMMIT=", "LOADER_COMMIT"),
    ],
)
def test_a_dropped_or_changed_template_value_is_named(drop: bytes, problem: str) -> None:
    lines = [line for line in GOOD_ENV.split(b"\n") if not line.startswith(drop)]
    problems = check_template_env(b"\n".join(lines))
    assert any(problem in p for p in problems)
    assert all("aaaa" not in p for p in problems)  # values are never echoed


def test_ports_must_be_exactly_the_template_ones() -> None:
    assert check_ports(frozenset({"8080/tcp", "21434/tcp"})) == []
    assert check_ports(frozenset({"8080/tcp", "21434/tcp", "22/tcp"})) == []  # Vast direct SSH
    assert check_ports(frozenset({"8080/tcp"})) == ["port 21434/tcp is not mapped"]
    assert check_ports(frozenset({"8080/tcp", "21434/tcp", "11434/tcp"})) == [
        "port 11434/tcp must not be mapped"
    ]


@pytest.mark.parametrize("extra", ["1111/tcp", "7860/tcp", "8384/tcp", "6006/tcp", "21434/udp"])
def test_any_port_outside_the_allow_list_fails(extra: str) -> None:
    # an allow-list, not a deny-list: a port the template never asked for is a FAIL
    ports = frozenset({"8080/tcp", "21434/tcp", extra})
    assert check_ports(ports) == [f"port {extra} must not be mapped"]


Replies = dict[tuple[str, str | None], int]


def _transport(replies: Replies) -> Any:
    def call(path: str, auth: str | None) -> int:
        return replies.get((path, auth), 401)

    return call


def test_only_the_instance_bearer_opens_the_api() -> None:
    ok: Replies = {("/api/version", f"Bearer {BEARER}"): 200}
    assert check_auth_forms(_transport(ok), BEARER) == []
    leaky: Replies = {**ok, ("/api/version?token=wrong", None): 200}
    assert check_auth_forms(_transport(leaky), BEARER) == ["?token=wrong was accepted"]
    assert check_auth_forms(_transport({}), BEARER) == ["the instance bearer was refused (401)"]


def test_run_proofs_reports_every_check_without_secrets() -> None:
    ok: Replies = {("/api/version", f"Bearer {BEARER}"): 200}
    lines = run_proofs(
        env_out=GOOD_ENV,
        ports=frozenset({"8080/tcp", "21434/tcp"}),
        probe=_transport(ok),
        bearer=BEARER,
    )
    assert lines == ["PASS template env", "PASS ports", "PASS auth forms"]
    bad = run_proofs(env_out=b"", ports=frozenset(), probe=_transport({}), bearer=BEARER)
    assert [line.split(":")[0] for line in bad] == [
        "FAIL template env",
        "FAIL ports",
        "FAIL auth forms",
    ]
    assert all(BEARER not in line for line in bad)
