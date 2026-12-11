"""The controller systemd unit (D1512): user pruefstand, runner.env, never beside the tunnel."""

from pathlib import Path

UNIT = (
    Path(__file__).resolve().parents[1] / "vast" / "pruefstand-gpu-controller.service"
).read_text(encoding="utf-8")


def _section(name: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    current = ""
    for line in UNIT.splitlines():
        if line.startswith("["):
            current = line.strip("[]")
        elif "=" in line and not line.startswith("#") and current == name:
            key, _, value = line.partition("=")
            out.setdefault(key, []).append(value)
    return out


def test_it_runs_serve_as_pruefstand_from_the_trusted_main_checkout() -> None:
    service = _section("Service")
    assert service["User"] == ["pruefstand"]
    assert service["Group"] == ["pruefstand"]
    assert service["EnvironmentFile"] == ["/home/pruefstand/runner.env"]
    assert service["WorkingDirectory"] == ["/home/pruefstand/pruefstand-main"]
    assert service["Environment"] == ["PYTHONPATH=/home/pruefstand/pruefstand-main/infra/gpu"]
    assert service["ExecStart"] == [
        "/home/pruefstand/pruefstand-main/.venv/bin/python -m vast.controller_cli serve"
    ]
    assert service["Restart"] == ["on-failure"]
    assert service["KillSignal"] == ["SIGTERM"]  # SIGTERM destroys a running instance first


def test_the_stop_timeout_covers_a_log_copy_and_a_confirmed_destroy() -> None:
    # 60 s SSH log copy + 3 destroy tries + 30 polls x 10 s
    assert _section("Service")["TimeoutStopSec"] == ["10min"]


def test_it_never_runs_beside_the_old_cluster_tunnel_on_11434() -> None:
    unit = _section("Unit")
    assert unit["Conflicts"] == ["pruefstand-tunnel.service"]
    assert "network-online.target" in unit["After"][0]
    assert _section("Install")["WantedBy"] == ["multi-user.target"]
