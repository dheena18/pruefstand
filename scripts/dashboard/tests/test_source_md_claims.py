"""The provenance claims of ``populated/SOURCE.md`` match the fixture files (D1527).

Checked twice: on the committed ``SOURCE.md`` and on the text ``source_md.mjs`` writes now (needs
node). Claims checked against the files themselves, never against a copy of the expected wording:

- every field of the hash table exists in at least one of the files its row names;
- the tenants the sentence names are the request tenants of the raw runs;
- the canary token kinds it names are the public slice tokens that occur in ``raw/``.
"""

import json
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "apps" / "dashboard" / "fixtures"
RAW, POPULATED = FIXTURES / "raw", FIXTURES / "populated"
PUBLIC_CANARIES = REPO / "corpus" / "slice_v1" / "canaries.public.json"
NODE = shutil.which("node")
NUMBERS = ["one", "two", "three", "four", "five", "six", "seven", "eight"]
SCRIPT = """
import { sourceMd } from "%s";
process.stdout.write(sourceMd({ raw: "%s", populated: "%s", ids: {} }));
"""


def _json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _docs(where: str) -> Iterator[object]:
    runs = RAW if where.startswith("raw") else POPULATED / "runs"
    for name in re.findall(r"`([^`]+)`", where):
        if name == "manifest.json":
            yield _json(POPULATED / "manifest.json")
        elif name == "runs/index.json":
            index = _json(POPULATED / "runs" / "index.json")
            yield from index if isinstance(index, list) else _json_values(index)
        elif name in ("run.json", "gate.json"):
            yield from (_json(p) for p in sorted(runs.glob(f"*/{name}")))


def _json_values(index: object) -> list[object]:
    runs = index.get("runs") if isinstance(index, dict) else None
    return list(runs) if isinstance(runs, list) else []


def _has(doc: object, dotted: str) -> bool:
    for key in dotted.removesuffix(".*").split("."):
        if not isinstance(doc, dict) or key not in doc:
            return False
        doc = doc[key]
    return True


def hash_table(text: str) -> list[tuple[list[str], str]]:
    section = text.split("Fields that can hold a hash or digest", 1)[1].split("\n\n", 2)[1]
    rows = [r.split(" | ") for r in section.splitlines()[2:]]
    out = []
    for cells in rows:
        fields = [f for f in re.findall(r"`([^`]+)`", cells[0].lstrip("| ")) if " " not in f]
        out.append((fields, cells[1]))
    return out


def request_tenants() -> set[str]:
    tenants = set()
    for path in RAW.glob("*/responses.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            tenants.add(json.loads(line)["request"]["tenant_id"])
    return tenants


def raw_token_kinds() -> set[str]:
    data = _json(PUBLIC_CANARIES)
    assert isinstance(data, dict)
    tokens = {str(c["token"]) for c in data["canaries"] if c.get("token")}
    blob = b"".join(p.read_bytes() for p in sorted(RAW.rglob("*")) if p.is_file())
    kinds = (re.fullmatch(r"CANARY-([A-Z]+)-\w+", t) for t in tokens if t.encode() in blob)
    return {m.group(1) for m in kinds if m}


def generated() -> str:
    module = (REPO / "scripts/dashboard/source_md.mjs").as_uri()
    done = subprocess.run(  # noqa: S603 - fixed argv
        [str(NODE), "--input-type=module", "-e", SCRIPT % (module, RAW, POPULATED)],
        cwd=REPO, check=True, capture_output=True, text=True,
    )  # fmt: skip
    return done.stdout


def committed() -> str:
    return (POPULATED / "SOURCE.md").read_text(encoding="utf-8")


SOURCES = [
    pytest.param(committed, id="committed"),
    pytest.param(
        generated, id="source_md.mjs", marks=pytest.mark.skipif(NODE is None, reason="no node")
    ),
]


@pytest.mark.parametrize("source", SOURCES)
def test_every_hash_table_field_exists_where_the_row_says(source: object) -> None:
    assert callable(source)
    missing = [
        (field, where)
        for fields, where in hash_table(source())
        for field in fields
        if not any(_has(doc, field) for doc in _docs(where))
    ]
    assert missing == []


@pytest.mark.parametrize("source", SOURCES)
def test_the_named_tenants_are_the_request_tenants_of_the_raw_runs(source: object) -> None:
    assert callable(source)
    match = re.search(r"Tenant text: (.*?)\. `populated/`", source())
    assert match is not None
    sentence = match.group(1)
    named = set(re.findall(r"`([a-z]+_[a-z]+)`", sentence))
    assert named == request_tenants()
    counts = re.findall(r"\b(one|two|three|four|five|six|seven|eight)\b", sentence)
    assert all(NUMBERS.index(word) + 1 == len(named) for word in counts)


@pytest.mark.parametrize("source", SOURCES)
def test_the_named_canary_kinds_are_the_tokens_found_in_raw(source: object) -> None:
    assert callable(source)
    match = re.search(r"\(the ([A-Z]{2}(?:(?:, | and )[A-Z]{2})*) tokens? of", source())
    assert match is not None
    assert set(re.findall(r"[A-Z]{2}", match.group(1))) == raw_token_kinds()
