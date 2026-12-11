"""gate-router.yml classifier script run in node against stubbed REST endpoints (T6.2b, D1524)."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from ci.gate_router_cases import CASES, GATE, SRC
from ci.gate_router_regex import NOT_GATED, classify, gated_regex, load_patterns

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/gate-router.yml"
DOC: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
STEPS = DOC["jobs"]["route"]["steps"]
GATED = gated_regex(load_patterns())
CLASSIFY = next(s for s in STEPS if s.get("id") == "classify")

SHA = "a" * 40
OTHER = "b" * 40
HARNESS = """
// stubs: paginate dispatches on the endpoint function; pulls.get returns the queued heads
const script = require('fs').readFileSync(process.argv[2], 'utf8');
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = {};
const core = { setOutput: (k, v) => { out[k] = v; }, info: () => {} };
const queues = {};
for (const [n, pr] of Object.entries(input.prs)) queues[n] = [...pr.heads];
const listFiles = () => {}, listArtifacts = () => {}, listAssoc = () => {};
const github = {
  paginate: async (fn, params) => {
    if (fn === listArtifacts) return input.artifacts.map((name) => ({ name }));
    if (fn === listAssoc) {
      if (input.assocFails) throw Object.assign(new Error('x'), { status: 500 });
      return input.assoc.map((number) => ({ number }));
    }
    return input.prs[params.pull_number].files;
  },
  rest: {
    actions: { listWorkflowRunArtifacts: listArtifacts },
    repos: { listPullRequestsAssociatedWithCommit: listAssoc },
    pulls: { listFiles, get: async ({ pull_number }) => {
      const pr = input.prs[pull_number];
      if (!pr) throw Object.assign(new Error('nf'), { status: 404 });
      const q = queues[pull_number];
      return { data: { state: pr.state || 'open', user: { login: pr.author },
        head: { ref: pr.ref, sha: q.length > 1 ? q.shift() : q[0] }, changed_files: pr.changed } };
    } },
  },
};
const context = { repo: { owner: 'o', repo: 'r' }, payload: { workflow_run: input.run } };
const fn = new (Object.getPrototypeOf(async function () {}).constructor)(
  'github', 'context', 'core', 'process', script);
fn(github, context, core, { env: input.env }).then(() => console.log(JSON.stringify(out)));
"""
NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
DOCS = [{"filename": "docs/x.md", "patch": "+x"}]


def _pr(
    files: list[dict[str, Any]], author: str = "a", ref: str = "b", *, changed: int | None = None,
    heads: tuple[str, ...] = (SHA,), state: str = "open",
) -> dict[str, Any]:  # fmt: skip
    return {
        "files": files, "author": author, "ref": ref, "heads": list(heads), "state": state,
        "changed": len(files) if changed is None else changed,
    }  # fmt: skip


def _payload(
    prs: dict[int, dict[str, Any]], *, artifacts: tuple[str, ...] = (), assoc: tuple[int, ...] = (),
    run: dict[str, Any] | None = None, assoc_fails: bool = False,
) -> dict[str, Any]:  # fmt: skip
    base = {"id": 9, "head_sha": SHA, "event": "pull_request", "conclusion": "success"}
    return {
        "prs": {str(n): v for n, v in prs.items()}, "artifacts": list(artifacts),
        "assoc": list(assoc), "run": {**base, **(run or {})}, "env": CLASSIFY["env"],
        "assocFails": assoc_fails,
    }  # fmt: skip


def _run_js(tmp_path: Path, payload: dict[str, Any]) -> dict[str, str]:
    script = tmp_path / "classify.js"
    script.write_text(CLASSIFY["with"]["script"], encoding="utf-8")
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    done = subprocess.run(  # noqa: S603 - fixed argv
        [shutil.which("node") or "node", str(harness), str(script)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
    )
    out: dict[str, str] = json.loads(done.stdout)
    return out


def _posted(tmp_path: Path, payload: dict[str, Any]) -> tuple[str, str]:
    out = _run_js(tmp_path, payload)
    assert out["post"] == "true"
    assert out["sha"] == SHA
    return out["state"], out["description"]


@NODE
@pytest.mark.parametrize(
    ("name", "files", "author", "ref", "expected"), CASES, ids=[c[0] for c in CASES]
)
def test_workflow_script_decides_like_python(  # noqa: PLR0917 - parametrized table
    tmp_path: Path, name: str, files: list[dict[str, Any]], author: str, ref: str,
    expected: tuple[str, str],
) -> None:  # fmt: skip
    got = _posted(tmp_path, _payload({7: _pr(files, author, ref)}, assoc=(7,)))
    assert got == expected


@NODE
def test_truncated_file_list_fails_closed(tmp_path: Path) -> None:
    # listFiles stops at 3000 files: fewer listed than changed_files means unseen files
    assert _posted(tmp_path, _payload({7: _pr(DOCS, changed=4000)}, assoc=(7,))) == GATE
    assert classify(DOCS, author="a", head_ref="b", gated=GATED, changed_files=4000) == GATE


@NODE
def test_three_thousand_files_fail_closed(tmp_path: Path) -> None:
    many = [{"filename": f"docs/{i}.md", "patch": "+x"} for i in range(3000)]
    assert _posted(tmp_path, _payload({7: _pr(many)}, assoc=(7,))) == GATE
    assert classify(many, author="a", head_ref="b", gated=GATED, changed_files=3000) == GATE


@NODE
def test_head_moved_during_listing_fails_closed(tmp_path: Path) -> None:
    # the files may belong to another SHA than the one the status goes to: never "not gated"
    got = _posted(tmp_path, _payload({7: _pr(DOCS, heads=(SHA, OTHER))}, assoc=(7,)))
    assert got == GATE
    got = classify(DOCS, author="a", head_ref="b", gated=GATED, changed_files=1, head_stable=False)
    assert got == GATE


@NODE
@pytest.mark.parametrize("state", ["closed"])
def test_stale_or_closed_pr_posts_nothing(tmp_path: Path, state: str) -> None:
    # the PR moved on (a new push starts its own run) or closed: nothing for the old SHA
    assert (
        _run_js(tmp_path, _payload({7: _pr(DOCS, heads=(OTHER,))}, assoc=(7,)))["post"] == "false"
    )
    assert _run_js(tmp_path, _payload({7: _pr(DOCS, state=state)}, assoc=(7,)))["post"] == "false"


@NODE
def test_fork_pr_is_found_by_the_artifact_name_alone(tmp_path: Path) -> None:
    # no commit-to-PR lookup result (or it failed): the validated artifact hint still works
    prs = {7: _pr(DOCS)}
    assert _posted(tmp_path, _payload(prs, artifacts=("gate-router-pr-7",))) == (
        "success",
        NOT_GATED,
    )
    assert _posted(tmp_path, _payload(prs, artifacts=("gate-router-pr-7",), assoc_fails=True))[
        0
    ] == ("success")


@NODE
@pytest.mark.parametrize(
    "name",
    [
        "pr-7",
        "gate-router-pr-0",
        "gate-router-pr-07",
        "gate-router-pr-7;id",
        "x-gate-router-pr-7",
        "gate-router-pr-1234567890",
        "gate-router-pr--7",
    ],
)
def test_malformed_artifact_names_are_ignored(tmp_path: Path, name: str) -> None:
    assert _run_js(tmp_path, _payload({7: _pr(DOCS)}, artifacts=(name,)))["post"] == "false"


@NODE
def test_claimed_pr_with_another_head_cannot_set_the_status(tmp_path: Path) -> None:
    # a PR workflow may claim any number; a PR whose head is not the run SHA takes no part
    prs = {7: _pr(DOCS, heads=(OTHER,)), 8: _pr([SRC])}
    got = _posted(tmp_path, _payload(prs, artifacts=("gate-router-pr-7",), assoc=(8,)))
    assert got == GATE


@NODE
def test_prs_sharing_one_sha_take_the_worst_case(tmp_path: Path) -> None:
    prs = {7: _pr(DOCS), 8: _pr([SRC])}
    assert _posted(tmp_path, _payload(prs, assoc=(7, 8))) == GATE
    assert _posted(tmp_path, _payload(prs, artifacts=("gate-router-pr-7",), assoc=(8,))) == GATE


@NODE
def test_lookup_error_fails_closed_pending(tmp_path: Path) -> None:
    # PR 99 does not resolve (stub 404): the SHA gets "gated", never a silent success
    assert _posted(tmp_path, _payload({7: _pr(DOCS)}, assoc=(7, 99))) == GATE


@NODE
@pytest.mark.parametrize(
    "run",
    [
        {"event": "push"},
        {"conclusion": "failure"},
        {"conclusion": "action_required"},
        {"head_sha": "A" * 40},
        {"head_sha": "a" * 39},
        {"head_sha": "a" * 40 + "; echo"},
    ],
)
def test_wrong_run_posts_nothing(tmp_path: Path, run: dict[str, Any]) -> None:
    assert _run_js(tmp_path, _payload({7: _pr(DOCS)}, assoc=(7,), run=run))["post"] == "false"


@NODE
def test_no_pr_for_the_sha_posts_nothing(tmp_path: Path) -> None:
    assert _run_js(tmp_path, _payload({}, assoc=()))["post"] == "false"
