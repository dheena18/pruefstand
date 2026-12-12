"""``derive_fixtures.mjs`` keeps an adopted real tier-2 run and synthesises only the rest (D1526).

Exports the real raw fixture runs into ``tmp_path`` with ``pruefstand export-dashboard`` and runs
``deriveExported`` on that copy twice: without real tier-2 roles, and with ``F-PASS`` mapped to the
real F-T1 export (a stand-in id until a T6.5 run exists). Nothing in the repository is written.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
RAW = REPO / "apps" / "dashboard" / "fixtures" / "raw"
ROLES = json.loads((RAW / "roles.json").read_text(encoding="utf-8"))["roles"]
NODE = shutil.which("node")
SCRIPT = """
import { deriveExported } from "%s";
const [dir, roles] = process.argv.slice(1);
const { ids, entries } = deriveExported(dir, JSON.parse(roles));
console.log(JSON.stringify({ ids, runs: entries.length }));
"""


def derive(tmp: Path, roles: dict[str, str]) -> dict[str, object]:
    out = tmp / "populated"
    export = ["uv", "run", "pruefstand", "export-dashboard", "--runs", str(RAW), "--out", str(out)]
    subprocess.run(export, cwd=REPO, check=True, capture_output=True)  # noqa: S603 - fixed argv
    module = (REPO / "scripts/dashboard/derive_fixtures.mjs").as_uri()
    done = subprocess.run(  # noqa: S603 - fixed argv
        [str(NODE), "--input-type=module", "-e", SCRIPT % module, str(out), json.dumps(roles)],
        cwd=REPO, check=True, capture_output=True, text=True,
    )  # fmt: skip
    result: dict[str, object] = json.loads(done.stdout.strip().splitlines()[-1])
    return result


@pytest.mark.slow
@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_real_role_is_kept_and_the_other_tier2_rows_stay_synthetic(tmp_path: Path) -> None:
    synthetic = derive(tmp_path / "a", ROLES)
    real = derive(tmp_path / "b", {**ROLES, "F-PASS": ROLES["F-T1"]})
    ids_a, ids_b = synthetic["ids"], real["ids"]
    assert isinstance(ids_a, dict)
    assert isinstance(ids_b, dict)
    assert ids_b["F-PASS"] == ROLES["F-T1"]
    assert ids_a["F-PASS"] != ROLES["F-T1"]
    assert ids_b["F-WARN"] == ids_a["F-WARN"]  # the other rows are derived as before
    assert synthetic["runs"] == real["runs"]  # the filler clones make up the total either way
