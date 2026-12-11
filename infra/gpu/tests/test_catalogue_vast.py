"""ADR-0022 CPU tests: the ``hf.co`` generator candidates for the on-demand 2 x RTX 3090 instances.

D1506: the bake-off set is the Q4_K_M default, the Q5_K_M alternative and a second
publisher's Q4_K_M of the same base model; never an uncensored, abliterated, merged or
fine-tuned repo. The judge keeps the digest behind the T5.4 calibration (owner decision
2026-12-10). Digests are the sha256 of the manifest that huggingface.co serves to Ollama
(what ``/api/tags`` reports after a pull), read on 2026-12-10.
"""

from typing import Any

import pytest
import yaml
from catalogue_schema import load_catalogue
from gpu_testkit import GPU_DIR

Q4 = "hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q4_K_M"
Q5 = "hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q5_K_M"
ALT = "hf.co/bartowski/Qwen3.8-27B-GGUF:Q4_K_M"
Q4_DIGEST = "92e2e5fef6a530927ce105d1733940fe74be465eeca95c44c3267f7c917c35e3"
Q5_DIGEST = "1e97679fe3c99284d046267642235fff61cd46a14eb7a41a48e27bd5c5f6ca62"
ALT_DIGEST = "76c1fd6cf3a23622de0040383af32f0449032529db83315df346fb041d1d7107"
EXPECTED = {
    Q4: (Q4_DIGEST, 17495407282, "Q4_K_M"),
    Q5: (Q5_DIGEST, 20802026162, "Q5_K_M"),
    ALT: (ALT_DIGEST, 18370007457, "Q4_K_M"),
}
PUBLISHER_REPOS = frozenset({"unsloth/Qwen3.8-27B-GGUF", "bartowski/Qwen3.8-27B-GGUF"})
FORBIDDEN = (
    "uncensored", "abliterat", "heretic", "merge", "distill", "fusion", "nsfw", "sft", "draft",
)  # fmt: skip
JUDGE_DIGEST = "b92b218582c521ba287f38f1d6057dcd3c6cbff036f13cac97b5d861f5e58ec3"
BASE_TAG = "qwen3.8:27b-q8_0"
Entries = dict[str, dict[str, Any]]


@pytest.fixture(scope="module")
def entries() -> Entries:
    data = yaml.safe_load((GPU_DIR / "models.yaml").read_text(encoding="utf-8"))
    return {e["tag"]: e for e in data["models"]}


def _hf(entries: Entries) -> Entries:
    return {t: e for t, e in entries.items() if t.startswith("hf.co/")}


def test_the_three_bake_off_candidates_carry_the_recorded_pins(entries: Entries) -> None:
    assert set(_hf(entries)) == set(EXPECTED)
    for tag, (digest, size, quant) in EXPECTED.items():
        entry = entries[tag]
        assert entry["id"] == f"ollama/{tag}"
        pins = (entry["digest"], entry["disk_bytes"], entry["quantization"])
        assert pins == (digest, size, quant)


def test_candidates_are_plain_quants_of_the_same_base_model(entries: Entries) -> None:
    base = entries[BASE_TAG]
    for tag, entry in _hf(entries).items():
        repo = tag.removeprefix("hf.co/").split(":", 1)[0]
        assert repo in PUBLISHER_REPOS
        assert not any(word in tag.lower() for word in FORBIDDEN)
        assert entry["tokenizer"] == base["tokenizer"]  # same base model revision
        kind = (entry["family"], entry["ollama_family"], entry["role"])
        assert kind == ("qwen", "qwen35", "generator")


def test_candidates_stay_swap_entries_until_the_bake_off_freezes_one(
    entries: Entries,
) -> None:
    assert all(entry["standard"] is False for entry in _hf(entries).values())
    assert entries[BASE_TAG]["standard"] is True


def test_candidates_keep_thinking_off_and_the_call_caps(entries: Entries) -> None:
    base = entries[BASE_TAG]
    for entry in _hf(entries).values():
        assert entry["think"] is False  # D95
        assert entry["options"] == base["options"]  # num_predict 512 (D1503: < 90 s)
        assert entry["option_bounds"] == base["option_bounds"]
        assert entry["kv_bytes_per_token"] == base["kv_bytes_per_token"]  # same architecture


def test_the_judge_keeps_the_calibrated_digest(entries: Entries) -> None:
    assert entries["gemma3:12b"]["digest"] == JUDGE_DIGEST


def test_the_catalogue_with_the_candidates_still_validates() -> None:
    cat = load_catalogue(GPU_DIR / "models.yaml")
    assert cat.by_id(f"ollama/{Q4}").digest == EXPECTED[Q4][0]
