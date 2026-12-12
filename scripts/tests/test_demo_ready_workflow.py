"""demo-ready.yml (T8.5 S6, D318): tag releases only, main code only, no secret."""

import re
from pathlib import Path
from typing import Any

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "demo-ready.yml"
CONDITION = (
    "github.event.workflow_run.conclusion == 'success' && "
    "github.event.workflow_run.event == 'push' && "
    "startsWith(github.event.workflow_run.head_branch, 'v')"
)


def _doc() -> dict[Any, Any]:
    doc: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return doc


def _jobs() -> dict[str, dict[str, Any]]:
    jobs: dict[str, dict[str, Any]] = _doc()["jobs"]
    return jobs


def test_it_runs_after_release_only_and_has_no_default_permissions() -> None:
    doc = _doc()
    trigger = doc[True]  # YAML 1.1 reads the key `on` as True
    assert list(trigger) == ["workflow_run"]
    assert trigger["workflow_run"] == {"workflows": ["release"], "types": ["completed"]}
    assert doc["permissions"] == {}
    assert doc["concurrency"] == {"group": "demo-ready", "cancel-in-progress": False}


def test_every_job_marks_tag_releases_only() -> None:
    assert set(_jobs()) == {"fetch-artefacts", "pre-deploy-leak-probes", "release-demo-ready"}
    for name, job in _jobs().items():
        assert job["if"] == CONDITION, name


def test_permissions_are_exactly_the_documented_ones() -> None:
    perms = {name: job["permissions"] for name, job in _jobs().items()}
    assert perms == {
        "fetch-artefacts": {"contents": "read", "actions": "read"},
        "pre-deploy-leak-probes": {"contents": "read"},
        "release-demo-ready": {"contents": "write"},
    }


def test_the_upload_job_runs_no_repository_code() -> None:
    job = _jobs()["release-demo-ready"]
    assert job["needs"] == ["fetch-artefacts", "pre-deploy-leak-probes"]
    assert not [s for s in job["steps"] if "uses" in s]  # no checkout, no action, no image
    assert "gh release upload" in job["steps"][0]["run"]
    assert "--clobber" not in job["steps"][0]["run"]


def test_no_secret_and_the_tag_is_validated_before_use() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert not re.search(r"secrets\.", text)
    verify = next(s for s in _jobs()["fetch-artefacts"]["steps"] if s.get("id") == "verify")
    run = verify["run"]
    assert run.index("not a release tag") < run.index("cosign verify")
    assert "release.yml@refs/tags/$TAG" in run
    issuer = r"--certificate-oidc-issuer https://token\.actions\.githubusercontent\.com\s"
    assert re.search(issuer, run)


def test_the_probe_uses_the_verified_digest_and_the_probe_project() -> None:
    job = _jobs()["pre-deploy-leak-probes"]
    assert job["env"]["DIGEST"] == "${{ needs.fetch-artefacts.outputs.digest }}"
    assert job["env"]["COMPOSE_PROJECT_NAME"] == "pruefstand-demo-probe"
    runs = "\n".join(s.get("run", "") for s in job["steps"])
    assert "--profile demo" in runs
    assert "cloudflared" not in runs
    assert "--no-build" in runs
    assert "check_leak_probes.py" in runs


def test_the_digest_file_is_the_flat_release_shape_and_matches_the_tag() -> None:
    verify = next(s for s in _jobs()["fetch-artefacts"]["steps"] if s.get("id") == "verify")
    run = verify["run"]
    assert "'.tag // empty'" in run
    assert "'.\"rag-demo\" // empty'" in run
    assert run.index('[ "$file_tag" = "$TAG" ]') < run.index("cosign verify")
    assert "^sha256:[0-9a-f]{64}$" in run


def _provenance() -> dict[str, Any]:
    step: dict[str, Any] = _jobs()["fetch-artefacts"]["steps"][0]
    return step


def _jq_program(run: str) -> str:
    """The jq filter between `jq -r ... '` and the closing `')` of the provenance step."""
    match = re.search(r"--arg sha \"\$HEAD_SHA\" '\n(.*?)'\)", run, re.DOTALL)
    assert match, "provenance jq program not found"
    return match.group(1)


def test_provenance_check_is_the_first_step_and_pins_the_release_run() -> None:
    step = _provenance()
    assert step["name"].startswith("Provenance check")
    assert step["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "RUN_ID": "${{ github.event.workflow_run.id }}",
        "HEAD_SHA": "${{ github.event.workflow_run.head_sha }}",
    }
    run = step["run"]
    assert 'gh api "repos/${GITHUB_REPOSITORY}/actions/runs/${RUN_ID}"' in run
    program = _jq_program(run)
    for rule in (
        'if .path != ".github/workflows/release.yml"',
        "elif .head_repository.full_name != $repo",
        'elif .event != "push"',
        'elif .conclusion != "success"',
        r'elif (.head_branch | test("^v[0-9]+\\.[0-9]+\\.[0-9]+$") | not)',
        "elif .head_sha != $sha",
    ):
        assert rule in program, rule
    assert 'merge-base --is-ancestor "$HEAD_SHA" refs/remotes/origin/main' in run
    assert "main:refs/remotes/origin/main" in run
    assert "FETCH_HEAD" not in run


def test_cloudflared_reads_its_token_from_a_file_not_the_environment() -> None:
    compose_file = WORKFLOW.parents[2] / "infra" / "deploy" / "demo" / "compose.yml"
    compose: dict[str, Any] = yaml.safe_load(compose_file.read_text(encoding="utf-8"))
    tunnel = compose["services"]["cloudflared"]
    assert "environment" not in tunnel
    assert tunnel["command"][-2:] == ["--token-file", "/run/secrets/tunnel_token"]
    assert tunnel["secrets"] == ["tunnel_token"]
    assert compose["secrets"] == {
        "tunnel_token": {"file": "${CLOUDFLARE_TUNNEL_TOKEN_FILE:-/dev/null}"}
    }
