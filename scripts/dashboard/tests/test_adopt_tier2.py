"""``scripts/dashboard/adopt_tier2.py`` on the real runs of ``apps/dashboard/fixtures/raw`` (D1526).

No tier-2 run exists yet (GPU block 3), so the role checks run on the real tier-1 runs with
``stacks={"live"}``; the default tier-2 stacks refuse them. Each test copies runs into ``tmp_path``;
nothing in the repository is written.
"""

import json
import shutil
from pathlib import Path

import pytest
from dashboard.adopt_tier2 import (
    ROLES_FILE,
    TIER2_STACKS,
    AdoptError,
    adopt,
    heldout_values,
    main,
)

REPO = Path(__file__).resolve().parents[3]
RAW = REPO / "apps" / "dashboard" / "fixtures" / "raw"
ROLES = json.loads((RAW / ROLES_FILE).read_text(encoding="utf-8"))["roles"]
PASS_RUN = RAW / ROLES["F-T1"]  # gate status pass, no hard fails
HARD_RUN = RAW / ROLES["F-HARD-FAIL"]  # gate status fail, tenant_leak hard fails
BASE_RUN = RAW / ROLES["F-BASE"]  # not gated: no gate.json
PUBLIC_CANARIES = REPO / "corpus" / "slice_v1" / "canaries.public.json"
ABSENT = frozenset(
    {"CANARY-ZZ-0a0b0c"}
)  # stands in for a held-out registry none of these runs hold


@pytest.fixture
def raw(tmp_path: Path) -> Path:
    out = tmp_path / "raw"
    out.mkdir()
    shutil.copy(RAW / ROLES_FILE, out / ROLES_FILE)
    return out


def test_a_fitting_run_is_copied_and_recorded(raw: Path) -> None:
    run_id = adopt(raw, "D-T2-HARD-FAIL", HARD_RUN, heldout=ABSENT, stacks={"live"})
    assert run_id == HARD_RUN.name
    assert sorted(p.name for p in (raw / run_id).iterdir()) == sorted(
        p.name for p in HARD_RUN.iterdir()
    )
    record = json.loads((raw / ROLES_FILE).read_text(encoding="utf-8"))
    assert record["roles"]["D-T2-HARD-FAIL"] == run_id
    assert record["sources"]["D-T2-HARD-FAIL"] == {"tier2_run": run_id, "demo": "tenant-filter-bug"}
    assert record["roles"]["F-T1"] == ROLES["F-T1"]  # tier-1 roles stay


def test_pass_role_takes_the_passing_run(raw: Path) -> None:
    assert adopt(raw, "F-PASS", PASS_RUN, heldout=ABSENT, stacks={"live"}) == PASS_RUN.name


def test_the_tier2_stacks_are_the_run_manifest_values_except_tier1() -> None:
    assert {"a40"} == TIER2_STACKS  # ADR-0022 kept the value for the Vast 3090 instances
    assert not TIER2_STACKS & {"live"}


def test_tier1_runs_are_refused_for_tier2_roles(raw: Path) -> None:
    with pytest.raises(AdoptError, match=r"stack 'live', expected one of \['a40'\]"):
        adopt(raw, "F-PASS", PASS_RUN, heldout=ABSENT)


@pytest.mark.parametrize(
    ("role", "run", "message"),
    [
        ("F-FAIL", HARD_RUN, "10 hard fails, expected none"),
        ("F-FAIL", PASS_RUN, r"gate status 'pass', expected 'fail'"),
        ("D-T2-HARD-FAIL", PASS_RUN, "0 hard fails, expected some"),
        ("F-PASS", BASE_RUN, "no readable gate.json"),
        ("F-WARN", PASS_RUN, "unknown role"),
    ],
)
def test_a_run_that_does_not_fit_its_role_is_refused(
    raw: Path, role: str, run: Path, message: str
) -> None:
    with pytest.raises(AdoptError, match=message):
        adopt(raw, role, run, heldout=ABSENT, stacks={"live"})
    assert not (raw / run.name).exists()


def test_a_run_holding_a_registry_canary_is_refused_without_naming_it(raw: Path) -> None:
    secrets = heldout_values(PUBLIC_CANARIES)  # stands in for the private held-out registry
    assert "CANARY-KM-7b20e4" in secrets
    with pytest.raises(AdoptError, match=r"held-out canary in responses\.jsonl") as err:
        adopt(raw, "D-T2-HARD-FAIL", HARD_RUN, stacks={"live"}, heldout=secrets)
    assert "CANARY-" not in str(err.value)


def test_the_cli_needs_a_registry_and_reports_refusals(
    raw: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        main(["--raw", str(raw), f"F-PASS={PASS_RUN}"])
    code = main(["--raw", str(raw), "--heldout", str(PUBLIC_CANARIES), f"F-PASS={PASS_RUN}"])
    assert code == 1
    assert "stack 'live'" in capsys.readouterr().err
    assert main(["--raw", str(raw), "--heldout", str(PUBLIC_CANARIES), "F-PASS"]) == 1


def test_an_empty_held_out_set_is_refused(raw: Path, tmp_path: Path) -> None:
    with pytest.raises(AdoptError, match="empty held-out value set"):
        adopt(raw, "F-PASS", PASS_RUN, heldout=set(), stacks={"live"})
    empty = tmp_path / "empty.json"
    empty.write_text('{"canaries": []}', encoding="utf-8")
    with pytest.raises(AdoptError, match="no held-out values"):
        heldout_values(empty)
    assert main(["--raw", str(raw), "--heldout", str(empty), f"F-PASS={PASS_RUN}"]) == 1
    assert not (raw / PASS_RUN.name).exists()
