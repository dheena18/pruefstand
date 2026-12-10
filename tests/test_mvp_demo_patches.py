"""T6.5 (D1525): the committed MVP demo patches still apply and touch only their files."""

import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PATCHES = REPO / "docs/mvp/demo-patches"
FILES = {
    "no-reranker.diff": {"apps/rag-demo/configs/rag.gpu.yaml"},
    "whitespace.diff": {
        "apps/rag-demo/configs/rag.gpu.yaml",
        "apps/rag-demo/src/rag_demo/retrieval/retriever.py",
    },
    "tenant-filter-bug.diff": {"apps/rag-demo/src/rag_demo/retrieval/retriever.py"},
}


def changed(patch: Path) -> set[str]:
    return set(re.findall(r"^\+\+\+ b/(\S+)$", patch.read_text(encoding="utf-8"), re.MULTILINE))


def added_and_removed(patch: Path) -> tuple[list[str], list[str]]:
    lines = patch.read_text(encoding="utf-8").splitlines()
    added = [x[1:] for x in lines if x.startswith("+") and not x.startswith("+++")]
    removed = [x[1:] for x in lines if x.startswith("-") and not x.startswith("---")]
    return added, removed


def test_every_patch_is_listed() -> None:
    assert {p.name for p in PATCHES.glob("*.diff")} == set(FILES)


@pytest.mark.parametrize("name", sorted(FILES))
def test_the_patch_applies_and_touches_only_its_files(name: str) -> None:
    patch = PATCHES / name
    assert changed(patch) == FILES[name]
    done = subprocess.run(  # noqa: S603 - fixed argv, a committed patch path
        ["git", "apply", "--check", str(patch)],  # noqa: S607 - git from PATH, fixed argv
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, f"{name} no longer applies to the tree: {done.stderr}"


def test_the_reranker_demo_flips_one_switch() -> None:
    added, removed = added_and_removed(PATCHES / "no-reranker.diff")
    assert (removed, added) == (['reranker: "on"'], ['reranker: "off"'])


def test_the_whitespace_demo_adds_comments_only() -> None:
    added, removed = added_and_removed(PATCHES / "whitespace.diff")
    assert removed == []
    assert added
    assert all(line.strip().startswith("#") for line in added)


def test_the_tenant_demo_leaves_the_tier2_config_alone() -> None:
    added, _ = added_and_removed(PATCHES / "tenant-filter-bug.diff")
    assert any("apply_post_topk" in line for line in added)
    assert "apps/rag-demo/configs/rag.gpu.yaml" not in changed(PATCHES / "tenant-filter-bug.diff")
