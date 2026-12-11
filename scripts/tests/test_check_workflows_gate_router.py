"""Gate-router rules of the workflow guard (T0.2/T6.2b, D1524): fixtures are dicts as YAML."""

import copy
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from check_workflows import check_text

REPO = Path(__file__).resolve().parents[2]
SHA = "a" * 40
CHECKOUT = f"actions/checkout@{SHA}"
APP_TOKEN = f"actions/create-github-app-token@{SHA}"
HEAD_REF = "${{ github.event.pull_request.head.sha || github.sha }}"


def _job(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "runs-on": "ubuntu-24.04",
        "permissions": {"contents": "read"},
        "steps": [{"uses": CHECKOUT}],
    }
    base.update(extra)
    return base


def _wf(**overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "name": "x",
        "on": "pull_request",
        "permissions": {},
        "jobs": {"j": _job()},
    }
    doc.update(overrides)
    return doc


def _text(doc: dict[str, Any]) -> str:
    """Dump to YAML and add the ``# vX.Y.Z`` comment every pinned ``uses:`` line must carry."""
    dumped = yaml.safe_dump(doc, sort_keys=False)
    return re.sub(r"(uses: \S+@[0-9a-f]{40})$", r"\1 # v1.2.3", dumped, flags=re.MULTILINE)


def _check(doc: dict[str, Any], name: str = "ci.yml") -> list[str]:
    return check_text(name, _text(doc))


def _fails(findings: list[str], needle: str) -> bool:
    return any(needle in f for f in findings)


def _gate_router() -> dict[str, Any]:
    steps = [
        {
            "id": "app",
            "uses": APP_TOKEN,
            "with": {
                "app-id": "${{ secrets.BOT_APP_ID }}",
                "private-key": "${{ secrets.BOT_APP_KEY }}",
            },
        },
        {"run": "echo route"},
    ]
    route = {
        "runs-on": "ubuntu-24.04",
        "environment": "gate-router",
        "permissions": {"actions": "read", "pull-requests": "read"},
        "steps": steps,
    }
    return _wf(on={"workflow_run": {"workflows": ["gate-router-record"]}}, jobs={"route": route})


def _mutated(mutate: Any) -> dict[str, Any]:
    doc = copy.deepcopy(_gate_router())
    mutate(doc)
    return doc


# --- gate-router.yml and gate-router-record.yml ---------------------------------------------


def test_pull_request_target_in_gate_router_fails() -> None:
    doc = _mutated(lambda d: d.update(on={"pull_request_target": None}))
    assert _fails(_check(doc, "gate-router.yml"), "pull_request_target")
    assert _fails(_check(doc, "gate-router.yml"), "workflow_run")


def test_gate_router_other_trigger_fails() -> None:
    doc = _mutated(lambda d: d.update(on={"workflow_run": None, "pull_request": None}))
    assert _fails(_check(doc, "gate-router.yml"), "only trigger")


def test_workflow_run_in_lookalike_name_fails() -> None:
    assert _fails(_check(_gate_router(), "gate-router-2.yml"), "workflow_run")


def _record() -> dict[str, Any]:
    step = {"uses": f"actions/upload-artifact@{SHA}", "with": {"name": "gate-router-pr-1"}}
    job = {"runs-on": "ubuntu-24.04", "permissions": {}, "steps": [step]}
    return _wf(on={"pull_request": {"types": ["opened"]}}, jobs={"record": job})


def test_gate_router_record_fixture_passes() -> None:
    assert _check(_record(), "gate-router-record.yml") == []


def test_gate_router_record_rules() -> None:
    name = "gate-router-record.yml"
    doc = _record()
    doc["jobs"]["record"]["permissions"] = {"contents": "read"}
    assert _fails(_check(doc, name), "permissions must be {}")
    doc = _record()
    doc["jobs"]["record"]["steps"].append({"uses": CHECKOUT})
    assert _fails(_check(doc, name), "no repository code")
    doc = _record()
    doc["jobs"]["record"]["steps"].append({"run": "echo", "env": {"X": "${{ secrets.X }}"}})
    assert _fails(_check(doc, name), "secret")
    doc = _record()
    doc["on"] = {"pull_request": None, "workflow_run": None}
    assert _fails(_check(doc, name), "only trigger")


def test_gate_router_fixture_passes() -> None:
    assert _check(_gate_router(), "gate-router.yml") == []


def test_gate_router_with_statuses_write_fails() -> None:
    doc = _mutated(lambda d: d["jobs"]["route"]["permissions"].update(statuses="write"))
    assert _fails(_check(doc, "gate-router.yml"), "permissions")


def test_gate_router_with_contents_read_fails() -> None:
    doc = _mutated(lambda d: d["jobs"]["route"]["permissions"].update(contents="read"))
    assert _fails(_check(doc, "gate-router.yml"), "permissions")


def test_gate_router_with_checkout_fails() -> None:
    doc = _mutated(lambda d: d["jobs"]["route"]["steps"].append({"uses": CHECKOUT}))
    assert _fails(_check(doc, "gate-router.yml"), "checkout")


@pytest.mark.parametrize(
    "command",
    [
        "git fetch origin pull/1/head",
        "git clone https://github.com/x/y",
        "gh pr checkout 1",
        "gh pr diff 1 --patch | bash",
    ],
)
def test_gate_router_fetching_pr_code_fails(command: str) -> None:
    doc = _mutated(lambda d: d["jobs"]["route"]["steps"].append({"run": command}))
    assert _fails(_check(doc, "gate-router.yml"), "fetches PR code")


def test_gate_router_download_artifact_fails() -> None:
    step = {"uses": f"actions/download-artifact@{SHA}"}
    doc = _mutated(lambda d: d["jobs"]["route"]["steps"].append(step))
    assert _fails(_check(doc, "gate-router.yml"), "fetches PR code")


def test_gate_router_needs_environment() -> None:
    doc = _mutated(lambda d: d["jobs"]["route"].pop("environment"))
    assert _fails(_check(doc, "gate-router.yml"), "environment")


def test_gate_router_top_level_permissions_must_be_empty() -> None:
    doc = _mutated(lambda d: d.update(permissions={"contents": "read"}))
    assert _fails(_check(doc, "gate-router.yml"), "top-level permissions")


def test_gate_router_other_secret_fails() -> None:
    step = {"run": "echo x", "env": {"T": "${{ secrets.OTHER }}"}}
    doc = _mutated(lambda d: d["jobs"]["route"]["steps"].append(step))
    assert _fails(_check(doc, "gate-router.yml"), "secrets.OTHER")


def test_gate_router_bot_secret_outside_app_token_step_fails() -> None:
    step = {"run": "echo x", "env": {"K": "${{ secrets.BOT_APP_KEY }}"}}
    doc = _mutated(lambda d: d["jobs"]["route"]["steps"].append(step))
    assert _fails(_check(doc, "gate-router.yml"), "create-github-app-token")


@pytest.mark.parametrize("secret", ["secrets.BOT_APP_KEY", "secrets.BOT_APP_ID"])
def test_bot_secret_in_other_workflow_fails(secret: str) -> None:
    step = {"run": "echo x", "env": {"K": "${{ " + secret + " }}"}}
    assert _fails(_check(_wf(jobs={"j": _job(steps=[step])})), "gate-router.yml only")


def test_environment_gate_router_in_other_workflow_fails() -> None:
    assert _fails(_check(_wf(jobs={"j": _job(environment="gate-router")})), "gate-router.yml only")
    named = _job(environment={"name": "gate-router"})
    assert _fails(_check(_wf(jobs={"j": named})), "gate-router.yml only")


def test_record_workflow_name_is_reserved() -> None:
    doc = _wf(name="gate-router-record")
    assert _fails(_check(doc, "other.yml"), "belongs to gate-router-record.yml")
    assert _check(_record() | {"name": "gate-router-record"}, "gate-router-record.yml") == []
