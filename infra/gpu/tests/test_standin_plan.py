"""B1 (D1522): the CPU stand-in plan from the real ``standin.yaml`` and the real ``models.yaml``."""

import json
from pathlib import Path

import gpu_catalogue as cat
import pytest
import standin_plan as sp
import yaml

CFG = sp.load()
ENTRIES = cat.ollama_entries()
GEN, JUDGE, EMBED = (CFG.stand_ins[r] for r in ("generator", "judge", "embed"))


def _tags(*rows: tuple[str, str]) -> str:
    """An ``/api/tags`` body in Ollama's shape (``bge-m3`` listed as ``bge-m3:latest``)."""
    return json.dumps({"models": [{"name": n, "model": n, "digest": d} for n, d in rows]})


def _complete() -> list[tuple[str, str]]:
    rows = [(cat.normalise(str(e["tag"])), CFG.stand_ins[str(e["role"])][1]) for e in ENTRIES]
    rows += [(cat.normalise(t), d) for t, d in sp.pulls(CFG)]
    return [*rows, (CFG.sentinel, GEN[1])]


def test_the_committed_config_is_valid_and_off_the_executor_port() -> None:
    assert CFG.port == 21434  # 11434 + PORT_OFFSET (D214)
    assert CFG.image.startswith("ollama/ollama:0.40.18@sha256:")
    assert EMBED[0] == "bge-m3"  # the real embedder, same dimension
    assert EMBED[1] == cat.by_tag("bge-m3")["digest"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"port": 11434}, "belongs to the executor"),
        ({"port": 80}, "between 1025"),
        ({"image": "ollama/ollama:latest"}, "@sha256"),
        ({"sentinel": "standin"}, "explicit :<tag>"),
        (
            {"stand_ins": {"generator": {"tag": "qwen3:0.6b", "digest": "0" * 64}}},
            "exactly the roles",
        ),
    ],
)
def test_a_bad_config_is_refused(tmp_path: Path, change: dict[str, object], message: str) -> None:
    data = {**yaml.safe_load(sp.DEFAULT.read_text(encoding="utf-8")), **change}
    path = tmp_path / "standin.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(sp.ConfigError, match=message):
        sp.load(path)


def test_every_catalogue_tag_is_copied_from_its_role_and_the_sentinel_last() -> None:
    pairs = sp.copies(CFG, ENTRIES)
    by_dest = {dst: src for src, dst in pairs}
    assert by_dest["qwen3.8:27b-q8_0"] == GEN[0]
    assert by_dest["gemma3:12b"] == JUDGE[0]
    assert by_dest["jeffh/intfloat-multilingual-e5-large-instruct:f16"] == EMBED[0]
    assert "bge-m3" not in by_dest  # never copied onto itself
    assert pairs[-1] == (GEN[0], CFG.sentinel)
    covered = {cat.normalise(d) for d in by_dest} | {cat.normalise(EMBED[0])}
    assert covered >= {cat.normalise(str(e["tag"])) for e in ENTRIES}


def test_pulls_are_the_three_tiny_models_once() -> None:
    assert sp.pulls(CFG) == [GEN, JUDGE, EMBED]


def test_a_complete_stand_in_has_no_problems_and_is_recognised() -> None:
    body = _tags(*_complete())
    assert sp.problems(CFG, ENTRIES, body) == []
    assert sp.is_standin(CFG, body)


def test_missing_tags_and_real_models_are_problems() -> None:
    rows = [r for r in _complete() if r[0] != "gemma3:12b"]
    rows = [
        (n, cat.by_tag("qwen3.8:27b-q8_0")["digest"]) if n == "qwen3.8:27b-q8_0" else (n, d)
        for n, d in rows
    ]
    found = sp.problems(CFG, ENTRIES, _tags(*rows))
    assert "gemma3:12b: not listed" in found
    assert any(
        p.startswith("qwen3.8:27b-q8_0: digest 8f5fb6b71ea0 is not the stand-in") for p in found
    )


def test_a_real_server_is_not_a_stand_in() -> None:
    real = _tags(("gemma3:12b", cat.by_tag("gemma3:12b")["digest"]))
    assert not sp.is_standin(CFG, real)
    assert not sp.is_standin(CFG, _tags((CFG.sentinel, "0" * 64)))  # a sentinel of the wrong model


def test_cli_lines() -> None:
    assert sp.run(["config", "port"]) == (0, ["21434"])
    code, lines = sp.run(["copies"])
    assert code == 0
    assert f"{GEN[0]}\tgemma3:12b" not in lines  # the judge tag comes from the judge stand-in
    assert f"{JUDGE[0]}\tgemma3:12b" in lines
    assert sp.run(["check"], _tags(*_complete())) == (0, ["stand-in complete"])
    assert sp.run(["check"], _tags())[0] == 1
    assert sp.run(["nope"])[0] == 64
    assert sp.main(["config", "sentinel"]) == 0
