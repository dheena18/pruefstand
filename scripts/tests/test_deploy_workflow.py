"""Structure of .github/workflows/deploy.yml (T8.5 S1: D243, N5.2, UI12-19, UI13-06, UI13-20)."""

import re
from pathlib import Path
from typing import Any

import yaml
from check_workflows import check_text

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
TEXT = (WORKFLOWS / "deploy.yml").read_text(encoding="utf-8")
DOC: dict[Any, Any] = yaml.safe_load(TEXT)
JOBS: dict[str, Any] = DOC["jobs"]
TRIGGERS: dict[str, Any] = DOC[True]  # PyYAML reads the bare key `on` as the boolean True


def _steps(job: str) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = JOBS[job]["steps"]
    return steps


def _uses(job: str, prefix: str) -> list[dict[str, Any]]:
    return [s for s in _steps(job) if str(s.get("uses", "")).startswith(prefix)]


def _runs(job: str) -> str:
    return "\n".join(str(s.get("run", "")) for s in _steps(job))


def test_guard_passes() -> None:
    assert check_text("deploy.yml", TEXT) == []


def test_name_and_jobs_are_dashboard_only() -> None:
    assert DOC["name"] == "deploy"  # docs.yml listens for `workflows: [deploy]`
    assert set(JOBS) == {"fetch-data", "build-dashboard"}
    assert JOBS["build-dashboard"]["needs"] == "fetch-data"


def test_triggers_push_main_dispatch_with_data_sha_and_daily_cron_only() -> None:
    assert set(TRIGGERS) == {"push", "workflow_dispatch", "schedule"}
    assert TRIGGERS["push"] == {"branches": ["main"]}
    assert set(TRIGGERS["workflow_dispatch"]["inputs"]) == {"data_sha"}
    assert TRIGGERS["schedule"] == [{"cron": "47 6 * * *"}]


def test_permissions_contents_read_only() -> None:
    assert DOC["permissions"] == {}
    for name, job in JOBS.items():
        assert job["permissions"] == {"contents": "read"}, name


def test_concurrency() -> None:
    assert DOC["concurrency"] == {"group": "deploy-dashboard", "cancel-in-progress": False}


def test_no_secrets_no_dispatch_no_pages() -> None:
    assert "secrets." not in TEXT
    runs = "\n".join(_runs(job) for job in JOBS)
    assert "gh workflow run" not in runs
    assert "createWorkflowDispatch" not in TEXT
    assert "deploy-pages" not in TEXT
    assert "upload-pages-artifact" not in TEXT
    assert "GH_TOKEN" not in TEXT


def test_data_is_pinned_once_and_fetched_anonymously() -> None:
    pin = next(s for s in _steps("fetch-data") if s.get("id") == "pin")
    assert pin["env"]["INPUT_SHA"] == "${{ inputs.data_sha }}"
    assert "[0-9a-f]{40}" in str(pin["run"])
    assert "GITHUB_STEP_SUMMARY" in str(pin["run"])
    runs = _runs("fetch-data")
    assert 'fetch -q --depth 1 "$DATA_REPO" "$DATA_SHA"' in runs
    assert DOC["env"]["DATA_REPO"] == "https://github.com/dheena18/pruefstand-dashboard-data"
    assert JOBS["fetch-data"]["outputs"]["data_sha"] == "${{ steps.pin.outputs.data_sha }}"


def test_verify_runs_before_the_handoff() -> None:
    steps = _steps("fetch-data")
    verify = next(
        i for i, s in enumerate(steps) if "verify_dashboard_export.py" in str(s.get("run"))
    )
    upload = next(
        i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith("actions/upload-art")
    )
    assert verify < upload
    assert "--chunk-texts" in str(steps[verify]["run"])


def test_build_uses_the_tree_as_is_and_the_demo_url_variable() -> None:
    build = next(s for s in _steps("build-dashboard") if "build_dashboard.sh" in str(s.get("run")))
    env = build["env"]
    assert env["NEXT_PUBLIC_DEMO_API_URL"] == "${{ vars.DEMO_API_URL }}"
    assert env["DATA_SHA"] == "${{ needs.fetch-data.outputs.data_sha }}"
    assert env["DEPLOY_RUN_ID"] == "${{ github.run_id }}"
    # no pruning or filtering in the build (UI13-20)
    assert not re.search(r"\b(rm|prune|find)\b", _runs("build-dashboard"))


def test_dashboard_site_artifact() -> None:
    (upload,) = _uses("build-dashboard", "actions/upload-artifact@")
    assert upload["with"]["name"] == "dashboard-site"
    assert upload["with"]["path"] == "apps/dashboard/out"
    assert upload["with"]["retention-days"] == 90


def test_no_workflow_references_vercel_fly_or_demo_environments() -> None:
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        text = path.read_text(encoding="utf-8").lower()
        assert "vercel" not in text, path.name
        assert "fly.io" not in text, path.name
        assert "flyctl" not in text, path.name
        assert "environment: demo" not in text, path.name
        assert "environment: preview" not in text, path.name


def test_docs_is_the_only_pages_writer() -> None:
    writers = [
        p.name for p in sorted(WORKFLOWS.glob("*.y*ml")) if "pages: write" in p.read_text("utf-8")
    ]
    assert writers == ["docs.yml"]
