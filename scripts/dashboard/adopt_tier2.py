r"""Adopt real tier-2 run directories as dashboard fixture roles (T8.3 snapshot, D1526).

Usage::

    uv run python scripts/dashboard/adopt_tier2.py \\
        --heldout <private registry>.json \\
        F-PASS=<whitespace run dir> F-FAIL=<reranker run dir> D-T2-HARD-FAIL=<tenant run dir>

The T6.5 demo runs (``docs/mvp/README.md``) replace the synthetic tier-2 clones of
``derive_tier2.mjs`` role by role: each run is checked against its role (with a tier-2 ``stack``,
``TIER2_STACKS``), then copied into ``apps/dashboard/fixtures/raw/<run_id>/`` and recorded in
``raw/roles.json`` (``roles`` and ``sources``). ``refresh_snapshot.sh`` exports and derives the
rest; a role without a real run stays synthetic. A run that contains any held-out canary value or
document id is refused: the fixtures are public. Exit 1 on a refused run, 2 on bad arguments.
"""

import argparse
import json
import shutil
import sys
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import get_args

from pruefstand.core.models.run import RunManifest

if __package__ in (None, ""):  # run as `python scripts/dashboard/adopt_tier2.py`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dashboard.heldout_scan import leaked_files  # needs the sys.path line above

REPO = Path(__file__).resolve().parents[2]
RAW = REPO / "apps" / "dashboard" / "fixtures" / "raw"
ROLES_FILE = "roles.json"
TIER1_STACK = "live"
# Every stack value RunManifest allows except tier 1. Today that is {"a40"}: ADR-0022 moved
# tier 2 to the Vast 2 x 3090 instances without a new value, and PRUEFSTAND_STACK=a40 still
# marks a tier-2 run. A new tier-2 value added to RunManifest.stack is accepted without an edit.
TIER2_STACKS: frozenset[str] = frozenset(
    str(v) for v in get_args(RunManifest.model_fields["stack"].annotation)
) - {TIER1_STACK}
# role -> (gate status, has hard fails, T6.5 demo)
ROLES: Mapping[str, tuple[str, bool, str]] = {
    "F-PASS": ("pass", False, "whitespace"),
    "F-FAIL": ("fail", False, "no-reranker"),
    "D-T2-HARD-FAIL": ("fail", True, "tenant-filter-bug"),
}


class AdoptError(Exception):
    """A run does not fit its role or must not become a public fixture."""


def _json(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        msg = f"{path.parent.name}: no readable {path.name}"
        raise AdoptError(msg) from err
    if not isinstance(data, dict):
        msg = f"{path.parent.name}: {path.name} is not an object"
        raise AdoptError(msg)
    return data


def heldout_values(registry: Path) -> set[str]:
    """The secret strings of a canary registry (``canaries.json`` shape): values, doc ids."""
    data = _json(registry)
    entries = data.get("canaries")
    if not isinstance(entries, list):
        msg = f"{registry.name}: no canaries list"
        raise AdoptError(msg)
    keys = ("forbidden_answer", "token", "doc_id")
    values = {str(e[k]) for e in entries if isinstance(e, dict) for k in keys if e.get(k)}
    if not values:
        msg = f"{registry.name}: no held-out values"
        raise AdoptError(msg)
    return values


def problems(
    role: str, run_dir: Path, *, stacks: Collection[str], heldout: Collection[str]
) -> list[str]:
    """Why ``run_dir`` cannot be ``role`` (empty: it can)."""
    status, hard, _ = ROLES[role]
    run, gate = _json(run_dir / "run.json"), _json(run_dir / "gate.json")
    found = []
    if run.get("stack") not in stacks:
        found.append(f"stack {run.get('stack')!r}, expected one of {sorted(stacks)}")
    if run.get("complete") is not True:
        found.append(f"incomplete run (stop_reason {run.get('stop_reason')!r})")
    if run.get("infra_error"):
        found.append("infra_error set: an infra failure is never evidence")
    if gate.get("status") != status:
        found.append(f"gate status {gate.get('status')!r}, expected {status!r}")
    listed = gate.get("hard_fails")
    hard_fails = listed if isinstance(listed, list) else []
    if bool(hard_fails) != hard:
        found.append(f"{len(hard_fails)} hard fails, expected {'some' if hard else 'none'}")
    found += [f"held-out canary in {name}" for name in leaked_files(run_dir, heldout)]
    return found


def adopt(
    raw: Path,
    role: str,
    run_dir: Path,
    *,
    heldout: Collection[str],
    stacks: Collection[str] = TIER2_STACKS,
) -> str:
    """Check ``run_dir`` for ``role``, copy it into ``raw`` and record it; return its run id.

    ``heldout`` is the non-empty set of held-out values (``heldout_values``) that must not occur.

    Raises:
        AdoptError: an unknown role, an empty ``heldout``, or the run does not fit the role (all
            reasons in the message; file names only, never a value).
    """
    if not any(heldout):
        msg = "empty held-out value set: refusing to adopt without a canary check"
        raise AdoptError(msg)
    if role not in ROLES:
        msg = f"unknown role {role!r}; known: {sorted(ROLES)}"
        raise AdoptError(msg)
    found = problems(role, run_dir, stacks=stacks, heldout=heldout)
    if found:
        msg = f"{role} <- {run_dir.name}: " + "; ".join(found)
        raise AdoptError(msg)
    run_id = str(_json(run_dir / "run.json")["run_id"])
    target = raw / run_id
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(run_dir, target)
    record = _json(raw / ROLES_FILE)
    roles = _object(record.get("roles"))
    sources = _object(record.get("sources"))
    roles[role] = run_id
    sources[role] = {"tier2_run": run_id, "demo": ROLES[role][2]}
    record.update(roles=roles, sources=sources)
    (raw / ROLES_FILE).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return run_id


def _object(value: object) -> dict[str, object]:
    return {str(k): v for k, v in value.items()} if isinstance(value, dict) else {}


def _pairs(items: Sequence[str]) -> list[tuple[str, Path]]:
    out = []
    for item in items:
        role, sep, where = item.partition("=")
        if not sep:
            msg = f"expected ROLE=RUN_DIR, got {item!r}"
            raise AdoptError(msg)
        out.append((role, Path(where)))
    return out


def main(argv: Sequence[str] | None = None) -> int:
    """Adopt every ``ROLE=RUN_DIR``; 1 if one is refused (nothing after it is adopted)."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("runs", nargs="+", metavar="ROLE=RUN_DIR")
    parser.add_argument("--heldout", type=Path, action="append", default=[], required=True,
                        help="private held-out canary registry (repeatable)")  # fmt: skip
    parser.add_argument("--raw", type=Path, default=RAW)
    args = parser.parse_args(argv)
    try:
        secrets: set[str] = set()
        for registry in args.heldout:
            secrets |= heldout_values(registry)
        for role, run_dir in _pairs(args.runs):
            print(f"adopted {role} = {adopt(args.raw, role, run_dir, heldout=secrets)}")
    except AdoptError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
