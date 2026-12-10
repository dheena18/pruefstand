"""scripts/docs (T9.2): README quickstart extraction, results sync, quickstart package data."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from docs import build_quickstart_data as bqd
from docs.extract_quickstart import QuickstartError, commands, script
from docs.sync_readme import BEGIN, END, PENDING, ReadmeError, synced, table

REPO = Path(__file__).resolve().parents[3]
README = (REPO / "README.md").read_text(encoding="utf-8")
# runbook §9 records the production URL on a line of its own once the first deploy is live (T8.5)
PRODUCTION = re.compile(
    r"^\*\*Production:\*\* https://dheena18\.github\.io/pruefstand/", re.MULTILINE
)


def test_readme_never_mentions_a_run_gate_label() -> None:
    assert "run-gate" not in README


def test_live_demo_section_only_with_a_production_url_in_the_runbook() -> None:
    runbook = REPO / "docs" / "ops" / "runbook.md"
    recorded = runbook.is_file() and bool(PRODUCTION.search(runbook.read_text(encoding="utf-8")))
    assert ("## Live demo" in README) is recorded


def test_readme_has_one_quickstart_block_with_at_most_five_commands() -> None:
    cmds = commands(README)
    assert 1 <= len(cmds) <= 5
    assert cmds[0] == "uv tool install --python 3.12 pruefstand"
    assert any("pruefstand init --example quickstart" in c for c in cmds)
    assert any("rag.bug.yaml" in c for c in cmds)


def test_extractor_rejects_zero_two_or_too_long_blocks() -> None:
    block = "<!-- quickstart -->\n```bash\n{}\n```\n<!-- /quickstart -->\n"
    with pytest.raises(QuickstartError, match="exactly one"):
        commands("no block here")
    with pytest.raises(QuickstartError, match="exactly one"):
        commands(block.format("echo a") * 2)
    with pytest.raises(QuickstartError, match="6 commands"):
        commands(block.format("\n".join(f"echo {i}" for i in range(6))))


def test_script_records_every_exit_code_and_swaps_the_install(tmp_path: Path) -> None:
    text = script(
        ["uv tool install --python 3.12 pruefstand", "true", "false"], install_from="dist/p.whl"
    )
    assert "uv tool install --python 3.12 dist/p.whl" in text
    assert "uv tool install --python 3.12 pruefstand\n" not in text
    bash = shutil.which("bash")
    assert bash is not None
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "uv").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (stub / "uv").chmod(0o755)
    out = subprocess.run(  # noqa: S603  # fixed argv
        [bash, "-c", text],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": f"{stub}:/usr/bin:/bin"},
    ).stdout
    assert out.strip().endswith("quickstart exit codes: 0 0 1")


def test_sync_readme_replaces_the_region_and_check_mode_sees_drift(tmp_path: Path) -> None:
    readme = f"x\n{BEGIN}\nold\n{END}\ny\n"
    assert synced(readme, "new") == f"x\n{BEGIN}\nnew\n{END}\ny\n"
    with pytest.raises(ReadmeError):
        synced("no markers", "new")
    (tmp_path / "results" / "rq3").mkdir(parents=True)
    (tmp_path / "results" / "rq3" / "table.md").write_text(
        "| a |\n| - |\n| 1 |\n", encoding="utf-8"
    )
    assert table(tmp_path).startswith("| a |")
    assert table(tmp_path / "missing") == PENDING
    assert synced(README, table(REPO)) == README  # the committed README is in step


def test_quickstart_package_data_is_in_step() -> None:
    assert bqd.drift() == []


def test_quickstart_check_sees_drift(tmp_path: Path) -> None:
    target = tmp_path / "qs"
    bqd.write(target)
    assert bqd.drift(target) == []
    (target / "rag.yaml").write_text("changed\n", encoding="utf-8")
    (target / "dataset" / "extra.jsonl").write_text("{}\n", encoding="utf-8")
    (target / "corpus" / "canaries.public.json").unlink()
    assert sorted(bqd.drift(target)) == [
        "differs: rag.yaml",
        "extra: dataset/extra.jsonl",
        "missing: corpus/canaries.public.json",
    ]


def test_quickstart_config_points_at_the_bundled_dataset() -> None:
    text = bqd.quickstart_config((REPO / bqd.CONFIG_SOURCE).read_text(encoding="utf-8"))
    assert re.search(r"^dataset: dataset\b", text, re.MULTILINE)
    assert re.search(r"^  path: baselines$", text, re.MULTILINE)
    assert "yaml-language-server" not in text
    with pytest.raises(ValueError, match="dataset"):
        bqd.quickstart_config("version: 1\n")


def test_quickstart_backing_images_equal_the_root_compose_pins() -> None:
    """The quickstart compose repeats the root pins of qdrant, llama.cpp and TEI; they must not drift."""
    image = re.compile(r"^\s*image:\s*(\S+)", re.MULTILINE)
    quick = REPO / "packages/pruefstand/src/pruefstand/examples/quickstart/docker-compose.yml"
    root = set(image.findall((REPO / "docker-compose.yml").read_text(encoding="utf-8")))
    backing = {
        ref
        for ref in image.findall(quick.read_text(encoding="utf-8"))
        if not ref.startswith("ghcr.io/dheena18/")
    }
    assert backing, "no backing images found"
    assert backing <= root, sorted(backing - root)
