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


README = (Path(__file__).resolve().parents[1] / "vast" / "README.md").read_text(encoding="utf-8")


def _readme_runner() -> str:
    start = README.index("gpu() {")
    return README[start : README.index("\n}\n", start)]


def test_the_readme_commands_run_like_the_unit_with_runner_env_parsed_by_systemd() -> None:
    # runner.env is parsed by systemd (EnvironmentFile=), never sourced by bash (D1509)
    service, runner = _section("Service"), _readme_runner()
    assert "sudo systemd-run" in runner
    assert "--pipe --wait" in runner
    assert f"--uid={service['User'][0]} --gid={service['Group'][0]}" in runner
    assert f"-p EnvironmentFile={service['EnvironmentFile'][0]}" in runner
    assert f"-p WorkingDirectory={service['WorkingDirectory'][0]}" in runner
    assert f"-p UMask={service['UMask'][0]}" in runner
    assert f"-E {service['Environment'][0]}" in runner
    assert service["ExecStart"][0].removesuffix(" serve") + ' "$@"' in runner
    assert "set -a" not in README
    assert ". /home/pruefstand/runner.env" not in README


def test_the_readme_shows_every_owner_command() -> None:
    for command in ("gpu status", "gpu keygen", "gpu request 1", "gpu proof"):
        assert f"\n{command}" in README
