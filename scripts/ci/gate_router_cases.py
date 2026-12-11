"""Release-bump and gated-path cases shared by the gate-router tests (T6.2b, D1088, D1524)."""

from typing import Any

from ci.gate_router_regex import AWAITING, NOT_GATED, RELEASE_BUMP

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
