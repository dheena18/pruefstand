"""gate-router.yml (T6.2b S1b, D1088, D1520): inlined rules = generator; Python and JS agree."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from ci.gate_router_regex import (
    AWAITING,
    NOT_GATED,
    RELEASE_BUMP,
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
RELEASE = "pruefstand-release[bot]"
REF = "release-please--branches--main"

PYPROJECT = "\n".join(
    [
        "@@ -1,3 +1,3 @@",
        " [project]",
        ' name = "rag-demo"',
        '-version = "0.1.0"',
        '+version = "0.2.0"',
    ]
)


def _lock_hunk(name: str, old: str, new: str) -> str:
    lines = ["@@ -1,3 +1,3 @@", " [[package]]", f' name = "{name}"']
    return "\n".join([*lines, f'-version = "{old}"', f'+version = "{new}"'])


UV_MEMBERS = (
    _lock_hunk("pruefstand", "0.1.0", "0.2.0") + "\n" + _lock_hunk("rag-demo", "0.1.0", "0.2.0")
)
UV_OTHER = _lock_hunk("httpx", "0.27.0", "0.28.0")
# D1292: the virtual workspace root's version line is release-exempt; any other line of it is not
UV_ROOT = _lock_hunk("pruefstand-workspace", "0.1.0", "0.2.0")
UV_ROOT_OTHER = "\n".join(
    ["@@ -1,4 +1,4 @@", " [[package]]", ' name = "pruefstand-workspace"', ' version = "0.2.0"',
     '-source = { virtual = "." }', '+source = { virtual = "./x" }']
)  # fmt: skip
CHANGELOG = "@@ -1,1 +1,3 @@\n+## 0.2.0\n+- feat: x\n # Changelog"
ROOT_LOCK = {"filename": "uv.lock", "patch": UV_MEMBERS + "\n" + UV_ROOT}
ROOT_OTHER_LOCK = {"filename": "uv.lock", "patch": UV_ROOT_OTHER}
RELEASE_FILES = [
    {"filename": "apps/rag-demo/pyproject.toml", "patch": PYPROJECT},
    {"filename": "uv.lock", "patch": UV_MEMBERS},
    {"filename": "CHANGELOG.md", "patch": CHANGELOG},
]
OTHER_LOCK = {"filename": "uv.lock", "patch": UV_OTHER}
SRC = {"filename": "apps/rag-demo/src/x.py", "patch": "+x = 1"}
GATE = ("pending", AWAITING)
RENAMED_OUT = {"filename": "docs/x.py", "previous_filename": "apps/rag-demo/src/x.py", "patch": ""}
RENAMED_LOG = {"filename": "CHANGELOG.md", "previous_filename": "x.md", "patch": "+x"}
CASES: list[tuple[str, list[dict[str, Any]], str, str, tuple[str, str]]] = [
    (
        "docs-only",
        [{"filename": "docs/x.md", "patch": "+x"}],
        "a",
        "feat/x",
        ("success", NOT_GATED),
    ),
    ("release", RELEASE_FILES, RELEASE, REF, ("success", RELEASE_BUMP)),
    ("release+other-lock-line", [*RELEASE_FILES, OTHER_LOCK], RELEASE, REF, GATE),
    ("release+workspace-root-version", [*RELEASE_FILES[:1], ROOT_LOCK], RELEASE, REF,
     ("success", RELEASE_BUMP)),
    ("release+workspace-root-other-line", [*RELEASE_FILES[:1], ROOT_OTHER_LOCK], RELEASE, REF,
     GATE),
    ("release+src", [*RELEASE_FILES, SRC], RELEASE, REF, GATE),
    ("release-diff-other-author", RELEASE_FILES, "someone", REF, GATE),
    ("release-author-other-branch", RELEASE_FILES, RELEASE, "feat/x", GATE),
    ("lock-without-patch", [{"filename": "uv.lock"}], RELEASE, REF, GATE),
    ("gated-src", [SRC], "someone", "feat/x", GATE),
    # D1088 review: a rename out of a gated path is gated (previous_filename counts too)
    ("rename-out-of-gated", [RENAMED_OUT], "someone", "feat/x", GATE),
    ("release-with-rename", [*RELEASE_FILES, RENAMED_LOG], RELEASE, REF, GATE),
]  # fmt: skip
IDS = [c[0] for c in CASES]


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
