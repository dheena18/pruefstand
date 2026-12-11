"""Controller settings from runner.env (D1509, D1512): shapes checked, secrets never in a repr."""

from pathlib import Path

import pytest
from vast.controller_config import ALERT_REPO, DEFAULT_GENERATOR, config_from_env

ENV = {
    "PRUEFSTAND_DATA_ROOT": "/srv/data",
    "VAST_API_KEY": "v" * 64,
    "VAST_TEMPLATE_ID": "0123456789abcdef0123456789abcdef",
    "PRUEFSTAND_GPU_TUNNEL_HOST": "gpu.example.test",
    "PRUEFSTAND_CF_API_TOKEN": "c" * 40,
    "PRUEFSTAND_CF_ACCOUNT_ID": "a" * 32,
    "PRUEFSTAND_CF_TUNNEL_ID": "01234567-89ab-cdef-0123-456789abcdef",
    "PRUEFSTAND_ALERT_TOKEN": "github_pat_" + "g" * 70,
}


def test_a_complete_env_gives_the_config_and_hides_every_secret() -> None:
    cfg = config_from_env(ENV)
    assert cfg.gpu_dir == Path("/srv/data/gpu")
    assert cfg.tunnel_base == "https://gpu.example.test"
    assert cfg.serve.generator == DEFAULT_GENERATOR
    assert (cfg.serve.judge, cfg.serve.embed) == ("gemma3:12b", "bge-m3")
    assert cfg.alert_repo == ALERT_REPO
    text = repr(cfg)
    for name in ("VAST_API_KEY", "PRUEFSTAND_CF_API_TOKEN", "PRUEFSTAND_ALERT_TOKEN"):
        assert ENV[name] not in text
    assert "gpu.example.test" not in text


def test_the_alert_token_is_optional_and_the_generator_can_be_chosen() -> None:
    env = {k: v for k, v in ENV.items() if k != "PRUEFSTAND_ALERT_TOKEN"}
    env["PRUEFSTAND_GPU_GENERATOR"] = "hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q5_K_M"
    cfg = config_from_env(env)
    assert cfg.alert_token is None
    assert cfg.serve.generator.endswith("UD-Q5_K_M")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("VAST_API_KEY", "short"),
        ("VAST_TEMPLATE_ID", "XYZ"),
        ("PRUEFSTAND_GPU_TUNNEL_HOST", "https://gpu.example.test"),
        ("PRUEFSTAND_GPU_TUNNEL_HOST", "x.trycloudflare.com"),
        ("PRUEFSTAND_CF_API_TOKEN", "c" * 10),
        ("PRUEFSTAND_CF_ACCOUNT_ID", "A" * 32),
        ("PRUEFSTAND_CF_TUNNEL_ID", "not-a-uuid"),
        ("PRUEFSTAND_ALERT_TOKEN", "ghp_classic"),
        ("PRUEFSTAND_DATA_ROOT", ""),
        ("PRUEFSTAND_GPU_GENERATOR", "gemma3:12b"),
    ],
)
def test_a_bad_value_names_the_variable_never_the_value(name: str, value: str) -> None:
    with pytest.raises(ValueError, match=name) as err:
        config_from_env({**ENV, name: value})
    if value:
        assert value not in str(err.value)
