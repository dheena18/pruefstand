"""gate-router.yml (T6.2b S1b, D1088, D1524): inlined rules = generator; Python and JS agree."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from ci.gate_router_cases import CASES
from ci.gate_router_regex import (
    NOT_GATED,
    classify,
    gated_regex,
    load_patterns,
    release_rules_json,
)

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/gate-router.yml"
RECORD = ROOT / ".github/workflows/gate-router-record.yml"
DOC: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
STEPS = DOC["jobs"]["route"]["steps"]
CLASSIFY = next(s for s in STEPS if s.get("id") == "classify")
GATED = gated_regex(load_patterns())


def test_workflow_inlines_exactly_the_generated_rules() -> None:
    env = CLASSIFY["env"]
    assert env["GATED_RE"] == GATED
    assert env["RELEASE_RULES"] == release_rules_json()


@pytest.mark.parametrize(
    "path",
    [
        "apps/rag-demo/src/x.py",
        "apps/rag-demo/configs/rag.gpu.yaml",
        "uv.lock",
        "pyproject.toml",
        "infra/gpu/models.yaml",
        "packages/pruefstand/src/pruefstand/gate/stats.py",
        "datasets/x/v1/core.jsonl",
    ],
)
def test_gated_paths_match(path: str) -> None:
    assert classify([{"filename": path, "patch": "+x"}], author="a", head_ref="b", gated=GATED)[
        0
    ] == ("pending")


@pytest.mark.parametrize(
    "path",
    [
        "docs/x.md",
        "packages/pruefstand/pyproject.toml",
        "packages/pruefstand/src/pruefstand/report/x.py",
        ".github/workflows/x.yml",
        "apps/dashboard/x.ts",
        "apps/rag-demo-old/x.py",
        "xuv.lock",
    ],
)
def test_other_paths_do_not_match(path: str) -> None:
    files = [{"filename": path, "patch": "+x"}]
    assert classify(files, author="a", head_ref="b", gated=GATED) == ("success", NOT_GATED)


@pytest.mark.parametrize(
    ("name", "files", "author", "ref", "expected"), CASES, ids=[c[0] for c in CASES]
)
def test_python_decision(
    name: str, files: list[dict[str, Any]], author: str, ref: str, expected: tuple[str, str]
) -> None:
    got = classify(files, author=author, head_ref=ref, gated=GATED, changed_files=len(files))
    assert got == expected


def test_pending_replaces_a_not_gated_success_but_no_executor_result() -> None:
    script = STEPS[-1]["with"]["script"]
    assert "current.description.startsWith('not gated')" in script


def test_status_step_uses_the_app_token_and_never_overwrites_a_result() -> None:
    post = STEPS[-1]
    assert post["with"]["github-token"] == "${{ steps.app.outputs.token }}"
    assert "getCombinedStatusForRef" in post["with"]["script"]
    assert "current.state !== 'pending'" in post["with"]["script"]
    app = next(s for s in STEPS if s.get("id") == "app")
    assert app["uses"].startswith("actions/create-github-app-token@")
    assert app["with"]["permission-statuses"] == "write"


def test_token_and_post_steps_run_only_when_there_is_something_to_post() -> None:
    for step in STEPS[1:]:
        assert step["if"] == "steps.classify.outputs.post == 'true'"
    assert STEPS[-1]["env"]["SHA"] == "${{ steps.classify.outputs.sha }}"
    assert "[0-9a-f]{40}" in STEPS[-1]["with"]["script"]


def test_trigger_is_workflow_run_on_the_recorder_and_never_pull_request_target() -> None:
    on: dict[str, Any] = DOC["on"] if "on" in DOC else DOC[True]
    assert set(on) == {"workflow_run"}
    assert on["workflow_run"] == {"workflows": ["gate-router-record"], "types": ["completed"]}
    assert DOC["permissions"] == {}
    assert DOC["jobs"]["route"]["permissions"] == {"actions": "read", "pull-requests": "read"}
    assert DOC["jobs"]["route"]["environment"] == "gate-router"
    assert "workflow_run.conclusion == 'success'" in DOC["jobs"]["route"]["if"]
    assert not any("checkout" in str(s.get("uses", "")) for s in STEPS)


def test_recorder_is_secret_free_and_checkout_free() -> None:
    text = RECORD.read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    on = doc.get("on", doc.get(True))
    assert set(on) == {"pull_request"}
    assert doc["permissions"] == {}
    assert doc["jobs"]["record"]["permissions"] == {}
    steps = doc["jobs"]["record"]["steps"]
    body = yaml.safe_dump(doc)
    assert "secrets." not in body
    assert "checkout" not in body
    uses = re.findall(r"^\s*uses: (\S+)(.*)$", text, flags=re.MULTILINE)
    assert uses
    assert all(re.fullmatch(r".+@[0-9a-f]{40}", u) and c.startswith(" # v") for u, c in uses)
    # the PR number reaches the shell only through an env var, and is validated there
    assert "${{" not in steps[0]["run"]
    assert "*[!0-9]*" in steps[0]["run"]
    assert steps[1]["with"]["name"] == "gate-router-pr-${{ github.event.pull_request.number }}"


def test_no_pr_text_is_interpolated() -> None:
    for text in (WORKFLOW.read_text(encoding="utf-8"), RECORD.read_text(encoding="utf-8")):
        for field in ("title", "body", "head.ref", "head.label", "head_branch", "display_title"):
            assert f"github.event.pull_request.{field}" not in text
            assert f"github.event.workflow_run.{field}" not in text
