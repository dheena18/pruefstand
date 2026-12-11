"""runner-env-keys.sh --vast (ADR-0022, D1507, D1514): hidden prompts, Vast + CF + alert values.

The owner runs the script from stdin (``bash -s -- --vast <file> < runner-env-keys.sh``), so the
prompts read the terminal (``/dev/tty``); tests point ``RUNNER_ENV_TTY`` at a file instead. A value
is never printed, all are checked before anything is written, and an existing key is kept.
Only fake files and reserved test names (``*.test``) are used.
"""

import stat
import subprocess
from pathlib import Path

import pytest
from vast.controller_config import config_from_env

KEYS = Path(__file__).resolve().parents[2] / "host" / "runner-env-keys.sh"
GENERATED = ("PRUEFSTAND_NONCE_KEY", "PRUEFSTAND_CANDIDATE_API_KEY", "QDRANT_READ_ONLY_API_KEY")
# D1514: the bearer is per instance (controller state), so it is no longer asked for here.
VAST = (
    "VAST_API_KEY",
    "PRUEFSTAND_GPU_TUNNEL_HOST",
    "VAST_TEMPLATE_ID",
    "PRUEFSTAND_CF_API_TOKEN",
    "PRUEFSTAND_CF_ACCOUNT_ID",
    "PRUEFSTAND_CF_TUNNEL_ID",
    "PRUEFSTAND_ALERT_TOKEN",
)
GOOD = {
    "VAST_API_KEY": "f" * 64,
    "PRUEFSTAND_GPU_TUNNEL_HOST": "gpu.pruefstand.test",
    "VAST_TEMPLATE_ID": "0123456789abcdef0123456789abcdef",
    "PRUEFSTAND_CF_API_TOKEN": "Cf_Test-Token" + "x" * 27,
    "PRUEFSTAND_CF_ACCOUNT_ID": "abcdef0123456789abcdef0123456789",
    "PRUEFSTAND_CF_TUNNEL_ID": "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0",
    "PRUEFSTAND_ALERT_TOKEN": "github_pat_" + "A1b2_" * 16,
}


def run(
    path: Path, tty: Path, *, vast: bool = True, stdin: bool = True
) -> subprocess.CompletedProcess[str]:
    args = ["--vast", str(path)] if vast else [str(path)]
    argv = ["bash", "-s", "--", *args] if stdin else ["bash", str(KEYS), *args]
    return subprocess.run(  # noqa: S603 - fixed argv, our script
        argv,
        input=KEYS.read_text(encoding="utf-8") if stdin else None,
        env={"PATH": "/usr/bin:/bin", "RUNNER_ENV_TTY": str(tty)},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def answers(tmp_path: Path, values: dict[str, str]) -> Path:
    tty = tmp_path / "tty"
    tty.write_text(
        "".join(f"{values[name]}\n" for name in VAST if name in values), encoding="utf-8"
    )
    return tty


@pytest.fixture
def env_file(tmp_path: Path) -> Path:
    path = tmp_path / "runner.env"
    path.write_text("PRUEFSTAND_DATA_ROOT=/mnt/x\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def entries(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines())


@pytest.mark.parametrize("stdin", [True, False])
def test_vast_mode_asks_for_every_value_and_never_prints_one(
    tmp_path: Path, env_file: Path, *, stdin: bool
) -> None:
    done = run(env_file, answers(tmp_path, GOOD), stdin=stdin)
    assert done.returncode == 0, done.stderr
    got = entries(env_file)
    assert {name: got[name] for name in VAST} == GOOD
    assert set(GENERATED) <= set(got)
    for value in GOOD.values():
        assert value not in done.stdout
        assert value not in done.stderr
    for name in VAST:
        assert f"{name}: added" in done.stdout
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600


def test_present_values_are_kept_and_nothing_is_asked(tmp_path: Path, env_file: Path) -> None:
    assert run(env_file, answers(tmp_path, GOOD)).returncode == 0
    before = env_file.read_text(encoding="utf-8")
    empty = tmp_path / "empty"
    empty.write_text("", encoding="utf-8")
    again = run(env_file, empty)
    assert again.returncode == 0, again.stderr
    assert env_file.read_text(encoding="utf-8") == before
    for name in VAST:
        assert f"{name}: present, kept" in again.stdout


@pytest.mark.parametrize(
    ("name", "bad"),
    [
        ("VAST_API_KEY", "short"),
        ("VAST_API_KEY", "f" * 63 + " "),
        ("PRUEFSTAND_CF_API_TOKEN", "short"),
        ("PRUEFSTAND_CF_API_TOKEN", "a" * 40 + "$HOME"),
        ("PRUEFSTAND_CF_ACCOUNT_ID", "ABCDEF0123456789abcdef0123456789"),
        ("PRUEFSTAND_CF_TUNNEL_ID", "not-a-uuid"),
        ("PRUEFSTAND_ALERT_TOKEN", "ghp_" + "a" * 36),  # a classic PAT: fine-grained only
        ("PRUEFSTAND_GPU_TUNNEL_HOST", "https://gpu.pruefstand.test"),
        ("PRUEFSTAND_GPU_TUNNEL_HOST", "GPU.pruefstand.test"),
        ("PRUEFSTAND_GPU_TUNNEL_HOST", "192.0.2.10"),
        ("PRUEFSTAND_GPU_TUNNEL_HOST", "localhost"),
        ("PRUEFSTAND_GPU_TUNNEL_HOST", "abc-def.trycloudflare.com"),
        ("VAST_TEMPLATE_ID", "1234"),
        ("VAST_TEMPLATE_ID", "0123456789ABCDEF0123456789ABCDEF"),
        ("VAST_TEMPLATE_ID", ""),
    ],
)
def test_a_malformed_value_writes_nothing_and_is_not_echoed(
    tmp_path: Path, env_file: Path, name: str, bad: str
) -> None:
    before = env_file.read_text(encoding="utf-8")
    done = run(env_file, answers(tmp_path, {**GOOD, name: bad}))
    assert done.returncode == 2
    assert name in done.stderr
    assert env_file.read_text(encoding="utf-8") == before  # all-or-nothing, generated keys too
    if bad:
        assert bad not in done.stdout + done.stderr


def test_without_a_terminal_vast_mode_refuses_and_writes_nothing(
    tmp_path: Path, env_file: Path
) -> None:
    before = env_file.read_text(encoding="utf-8")
    done = run(env_file, tmp_path / "no-tty")
    assert done.returncode == 2
    assert "terminal" in done.stderr
    assert env_file.read_text(encoding="utf-8") == before


def test_too_few_answers_write_nothing(tmp_path: Path, env_file: Path) -> None:
    before = env_file.read_text(encoding="utf-8")
    partial = {k: v for k, v in GOOD.items() if k != "VAST_TEMPLATE_ID"}
    done = run(env_file, answers(tmp_path, partial))
    assert done.returncode == 2
    assert "VAST_TEMPLATE_ID" in done.stderr
    assert env_file.read_text(encoding="utf-8") == before


def test_without_the_flag_nothing_is_asked(tmp_path: Path, env_file: Path) -> None:
    done = run(env_file, tmp_path / "no-tty", vast=False)
    assert done.returncode == 0, done.stderr
    assert set(entries(env_file)) == {"PRUEFSTAND_DATA_ROOT", *GENERATED}


def test_an_empty_vast_line_is_refused_like_the_generated_keys(tmp_path: Path) -> None:
    path = tmp_path / "runner.env"
    path.write_text("PRUEFSTAND_CF_TUNNEL_ID=\n", encoding="utf-8")
    path.chmod(0o600)
    done = run(path, answers(tmp_path, GOOD))
    assert done.returncode == 2
    assert "empty" in done.stderr
    assert path.read_text(encoding="utf-8") == "PRUEFSTAND_CF_TUNNEL_ID=\n"


def _fresh(tmp_path: Path, text: str = "") -> Path:
    path = tmp_path / "fresh.env"
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)
    return path


def test_vast_mode_adds_the_default_data_root_without_asking(tmp_path: Path) -> None:
    env_file = _fresh(tmp_path)
    done = run(env_file, answers(tmp_path, GOOD))
    assert done.returncode == 0, done.stderr
    assert entries(env_file)["PRUEFSTAND_DATA_ROOT"] == "/mnt/pruefstand"
    assert "PRUEFSTAND_DATA_ROOT: added" in done.stdout
    assert "PRUEFSTAND_DATA_ROOT (input hidden)" not in done.stderr  # never a prompt


def test_an_existing_data_root_is_kept(tmp_path: Path, env_file: Path) -> None:
    done = run(env_file, answers(tmp_path, GOOD))
    assert entries(env_file)["PRUEFSTAND_DATA_ROOT"] == "/mnt/x"
    assert "PRUEFSTAND_DATA_ROOT: present, kept" in done.stdout


def test_an_empty_data_root_is_refused_in_vast_mode(tmp_path: Path) -> None:
    env_file = _fresh(tmp_path, "PRUEFSTAND_DATA_ROOT=\n")
    done = run(env_file, answers(tmp_path, GOOD))
    assert done.returncode == 2
    assert env_file.read_text(encoding="utf-8") == "PRUEFSTAND_DATA_ROOT=\n"


def test_without_the_flag_no_data_root_is_added(tmp_path: Path) -> None:
    env_file = _fresh(tmp_path)
    assert run(env_file, answers(tmp_path, GOOD), vast=False).returncode == 0
    assert "PRUEFSTAND_DATA_ROOT" not in entries(env_file)


def test_the_written_file_is_enough_for_the_controller_config(tmp_path: Path) -> None:
    # the controller CLI reads exactly these lines (systemd EnvironmentFile=, all values unquoted)
    env_file = _fresh(tmp_path)
    assert run(env_file, answers(tmp_path, GOOD)).returncode == 0
    cfg = config_from_env(entries(env_file))
    assert cfg.gpu_dir == Path("/mnt/pruefstand/gpu")
    assert cfg.template_id == GOOD["VAST_TEMPLATE_ID"]
