"""vm-cpu-models.yaml and the `gpu` service embed-e5-cpu pin the same e5 model (D1263, D1328)."""

from pathlib import Path

import yaml
from models.tei_sums import snapshot_dir, tei_sums

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = ROOT / "infra" / "gpu" / "vm-cpu-models.yaml"
PINS = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
GPU = yaml.safe_load((ROOT / "infra" / "gpu" / "compose.gpu.yml").read_text(encoding="utf-8"))
ROOT_COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
SERVICE = GPU["services"]["embed-e5-cpu"]


def _e5() -> dict[str, object]:
    (emb,) = PINS["embeddings"]
    assert isinstance(emb, dict)
    return emb


def test_the_service_runs_the_pinned_model_and_revision() -> None:
    emb = _e5()
    command = str(SERVICE["command"]).split()
    assert command[command.index("--model-id") + 1] == emb["repo"]
    assert command[command.index("--revision") + 1] == emb["revision"]
    assert emb["service"] == "embed-e5-cpu"


def test_the_service_uses_the_root_tei_image_and_no_host_port() -> None:
    assert SERVICE["image"] == ROOT_COMPOSE["services"]["embed"]["image"]  # one TEI pin (D1263)
    assert SERVICE["profiles"] == ["gpu"]
    assert "ports" not in SERVICE  # reached by name only; checks use `docker compose exec`


def test_the_pin_names_the_served_onnx_files_with_hashes() -> None:
    emb = _e5()
    files = emb["weights"]
    assert isinstance(files, list)
    by_path = {str(f["path"]): f for f in files}
    assert set(by_path) == {"onnx/model.onnx", "onnx/model.onnx_data", "tokenizer.json"}
    for entry in files:
        assert len(str(entry["sha256"])) == 64
        assert int(entry["size_bytes"]) > 0
    assert emb["license"] == "MIT"
    assert len(str(emb["revision"])) == 40


def test_the_instruct_prefixes_follow_the_model_card() -> None:
    emb = _e5()
    assert str(emb["query_prefix"]).startswith("Instruct: ")
    assert str(emb["query_prefix"]).endswith("\nQuery: ")
    assert emb["doc_prefix"] == ""
    assert emb["max_input_tokens"] == 512
    assert emb["dim"] == 1024


def test_every_manifest_ci_feeds_to_fetch_has_a_models_key() -> None:
    # ci.yml loops over infra/models/*.yaml into scripts/models/fetch.py, which needs a `models` key
    manifests = sorted((ROOT / "infra" / "models").glob("*.yaml"))
    assert manifests
    for path in manifests:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict), path.name
        assert "models" in data, path.name
    assert not (ROOT / "infra" / "models" / "vm-cpu-models.yaml").exists()


def test_the_offline_switch_defaults_to_online_for_the_first_start() -> None:
    assert SERVICE["environment"]["HF_HUB_OFFLINE"] == "${E5_OFFLINE:-0}"


def test_the_check_lines_cover_every_pinned_file() -> None:
    lines = tei_sums(MANIFEST, "embed-e5-cpu")
    assert len(lines) == 3
    assert lines[0] == (
        "e3aeea5355352d826bd952a9a96fab206c6c72d1a429c8773c9da5ac16e44af5  onnx/model.onnx"
    )
    assert snapshot_dir(MANIFEST, "embed-e5-cpu") == (
        "/data/models--intfloat--multilingual-e5-large-instruct/snapshots/"
        "274baa43b0e13e37fafa6428dbc7938e62e5c439"
    )
