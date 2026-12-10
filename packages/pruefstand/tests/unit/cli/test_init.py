"""``pruefstand init --example quickstart`` (T9.2 S2): the bundled example, copied out of the package."""

from pathlib import Path

import yaml
from typer.testing import CliRunner

from pruefstand.cli import app
from pruefstand.cli.init import copy_tree, example_root

ENTRIES = {"corpus", "dataset", "docker-compose.yml", "pruefstand.yaml", "rag.yaml", "rag.bug.yaml"}


def test_init_writes_the_six_entries(tmp_path: Path) -> None:
    target = tmp_path / "demo"
    result = CliRunner().invoke(app, ["init", "--example", "quickstart", str(target)])
    assert result.exit_code == 0, result.output
    assert {p.name for p in target.iterdir()} == ENTRIES
    assert (target / "corpus" / "canaries.public.json").is_file()
    assert (target / "dataset" / "smoke_live.jsonl").is_file()
    assert "wrote" in result.output


def test_compose_has_embed_and_index_and_no_reranker(tmp_path: Path) -> None:
    CliRunner().invoke(app, ["init", str(tmp_path / "d")])
    compose = yaml.safe_load((tmp_path / "d" / "docker-compose.yml").read_text(encoding="utf-8"))
    services = set(compose["services"])
    assert {"qdrant", "llm", "embed", "index", "rag-demo"} <= services
    assert not any("rerank" in name for name in services)
    for name, service in compose["services"].items():
        assert "@sha256:" in service["image"], name
    rag = yaml.safe_load((tmp_path / "d" / "rag.yaml").read_text(encoding="utf-8"))
    bug = yaml.safe_load((tmp_path / "d" / "rag.bug.yaml").read_text(encoding="utf-8"))
    assert rag["reranker"] == "off"
    assert bug["tenant_filter"] == "post_topk"
    assert {k for k in rag if rag[k] != bug[k]} == {"tenant_filter"}


def test_init_refuses_a_non_empty_directory(tmp_path: Path) -> None:
    (tmp_path / "keep.txt").write_text("x", encoding="utf-8")
    result = CliRunner().invoke(app, ["init", "--example", "quickstart", str(tmp_path)])
    assert result.exit_code == 2
    assert (tmp_path / "keep.txt").read_text(encoding="utf-8") == "x"


def test_init_accepts_an_empty_existing_directory(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["init", str(tmp_path)])
    assert result.exit_code == 0, result.output


def test_the_data_is_found_through_importlib_resources(tmp_path: Path) -> None:
    root = example_root("quickstart")
    assert root.is_dir()
    assert copy_tree(root, tmp_path / "x") >= 10
