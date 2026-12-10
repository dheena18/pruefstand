"""Private demo-nightly.yml (T8.5 S6, N5.3, P5.3, UI13-03, UI13-11, D1402): rules and mutants."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from workflow_private import check_private_text

NAME = "demo-nightly.yml"
FILE = Path(__file__).resolve().parents[2] / "infra" / "gate-executor" / "workflows" / NAME


def _text() -> str:
    return FILE.read_text(encoding="utf-8")


def _doc() -> dict[Any, Any]:
    doc: dict[Any, Any] = yaml.safe_load(_text())
    return doc


def test_the_committed_file_passes() -> None:
    assert check_private_text(NAME, _text()) == []


def test_triggers_inputs_and_jobs() -> None:
    doc = _doc()
    on = doc[True]  # YAML 1.1 reads `on` as True
    assert set(on) == {"schedule", "workflow_dispatch"}
    assert {e["cron"] for e in on["schedule"]} == {"17 4 * * *", "17 5 * * *"}
    inputs = on["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"mode", "tag"}  # no deploy_run_id
    assert inputs["mode"]["options"] == ["deploy", "pin", "unpin", "disable", "enable"]
    assert set(doc["jobs"]) == {"demo-deploy", "demo-e2e"}
    e2e = doc["jobs"]["demo-e2e"]
    assert (e2e["needs"], e2e["timeout-minutes"]) == ("demo-deploy", 45)


def test_demo_deploy_is_anonymous_and_verifies_before_the_swap() -> None:
    job = yaml.safe_dump(_doc()["jobs"]["demo-deploy"])
    for word in ("GH_TOKEN", "secrets.", "/actions/", "gh run download", "download-artifact"):
        assert word not in job, word
    runs = [str(s.get("run", "")) for s in _doc()["jobs"]["demo-deploy"]["steps"]]
    verify = next(i for i, r in enumerate(runs) if "cosign verify" in r)
    swap = next(i for i, r in enumerate(runs) if "up -d" in r)
    assert verify < swap
    assert '"$IMAGE@$DIGEST"' in runs[verify]
    assert "release.yml@refs/tags/$TAG" in runs[verify]
    assert 'docker pull "$IMAGE@$DIGEST"' in runs[verify]
    assert 'export DEMO_IMAGE="$IMAGE@$DIGEST"' in runs[swap]
    assert "infra/deploy/smoke.sh" in runs[swap]


def test_both_jobs_check_out_public_main_without_credentials() -> None:
    for job in _doc()["jobs"].values():
        checkout = job["steps"][0]
        assert checkout["uses"].startswith("actions/checkout@")
        assert checkout["with"] == {
            "repository": "dheena18/pruefstand",
            "ref": "main",
            "persist-credentials": False,
        }


@pytest.mark.parametrize(
    ("old", "new", "needle"),
    [
        ('cron: "17 4 * * *"', 'cron: "15 4 * * *"', "0/15/30/45"),
        ('cron: "17 5 * * *"', 'cron: "19 5 * * *"', "demo-nightly crons"),
        ("      tag:\n", "      deploy_run_id:\n", "exactly mode and tag"),
        ("timeout-minutes: 45", "timeout-minutes: 60", "timeout-minutes 45"),
        ("run: scripts/demo/try_e2e.sh", "run: echo skip", "try_e2e.sh"),
        ("          MODE: ${{ inputs.mode }}", "          GH_TOKEN: ${{ github.token }}", "GH_"),
        (
            "          TAG: ${{ inputs.tag }}",
            "          TAG: ${{ secrets.DEMO_TAG }}",
            "uses a secret",
        ),
        ("--certificate-identity ", "--certificate-identity-regexp ", "certificate-identity"),
        ("exec -T rag-demo touch /run/demo/disabled", "restart rag-demo", "/run/demo/disabled"),
        ("python3 -m demo_cli guard", "python3 -m demo_cli resolve", "demo-guard"),
        (
            "if: always() && steps.guard.outputs.run == 'true'",
            "if: steps.guard.outputs.run == 'true'",
            "re-apply the kill switch",
        ),
        ("demo_cli status --state-dir", "demo_cli unpin --state-dir", "re-apply the kill switch"),
        ("runs-on: [self-hosted, linux, a40]", "runs-on: ubuntu-24.04", "runs-on must include a40"),
    ],
)
def test_mutant_fails(old: str, new: str, needle: str) -> None:
    text = _text()
    assert old in text, old
    found = check_private_text(NAME, text.replace(old, new, 1))
    assert any(needle in f for f in found), found


def test_verify_after_the_swap_fails() -> None:
    doc = _doc()
    steps = doc["jobs"]["demo-deploy"]["steps"]
    verify = next(i for i, s in enumerate(steps) if "cosign verify" in str(s.get("run", "")))
    swap = next(i for i, s in enumerate(steps) if "up -d" in str(s.get("run", "")))
    steps[verify], steps[swap] = steps[swap], steps[verify]
    text = yaml.safe_dump(doc, sort_keys=False).replace("true:", "on:", 1)
    found = check_private_text(NAME, text)
    assert any("must precede the image swap" in f for f in found), found


def test_the_kill_switch_is_recorded_before_the_flag_and_re_applied_last() -> None:
    steps = _doc()["jobs"]["demo-deploy"]["steps"]
    switch = next(s for s in steps if s.get("name") == "Kill switch")["run"]
    assert switch.index('demo_cli "$MODE"') < switch.index("touch /run/demo/disabled")
    last = steps[-1]
    assert last["if"].startswith("always()")
    assert "DEMO_ENABLED=false recreate" in last["run"]
    assert "--no-deps rag-demo" in last["run"]
