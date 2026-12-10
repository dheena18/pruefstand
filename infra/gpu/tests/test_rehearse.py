"""B1 (D1522): the dry-run harness that rehearses a GPU block against the CPU stand-in."""

import json
import sys
from pathlib import Path

import gpu_catalogue as cat
import pytest
import rehearse as rh
import standin_plan as sp
import yaml

CFG = sp.load()
URL = f"http://127.0.0.1:{CFG.port}"
BLOCKS = sorted((Path(rh.__file__).parent / "standin" / "blocks").glob("block*.yaml"))
PY = sys.executable


def _tags(*, standin: bool) -> str:
    rows = [(str(e["tag"]), CFG.stand_ins[str(e["role"])][1]) for e in cat.ollama_entries()]
    if standin:
        rows += [(t, d) for t, d in sp.pulls(CFG)] + [(CFG.sentinel, CFG.stand_ins["generator"][1])]
    return json.dumps({"models": [{"name": n, "model": n, "digest": d} for n, d in rows]})


def _block(tmp: Path, steps: list[dict[str, object]]) -> rh.Block:
    path = tmp / "block.yaml"
    body = {"block": 9, "title": "test", "estimate_min": 1, "steps": steps}
    path.write_text(yaml.safe_dump(body), encoding="utf-8")
    return rh.load_block(path)


def _py(code: str) -> list[str]:
    return [PY, "-c", code]


@pytest.mark.parametrize("path", BLOCKS, ids=lambda p: p.stem)
def test_the_committed_blocks_load(path: Path) -> None:
    block = rh.load_block(path)
    assert block.steps
    assert all(s.run or s.needs for s in block.steps)


def test_there_is_a_rehearsal_for_blocks_1_and_2() -> None:
    assert [p.stem for p in BLOCKS] == ["block1", "block2"]


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        ([{"name": "a", "run": ["true"]}, {"name": "a", "run": ["true"]}], "duplicate step"),
        ([{"name": "Bad Name", "run": ["true"]}], "step name"),
        ([{"name": "a"}], "run or needs"),
        ([{"name": "a", "run": ["true"], "shell": "x"}], "unknown keys"),
        ([{"name": "a", "run": "true"}], "list of strings"),
        ([{"name": "a", "run": ["true"], "timeout_min": 0}], "timeout_min"),
        ([{"name": "a", "run": ["true"], "env": {"OLLAMA_GPU0_URL": "http://x"}}], "must not set"),
        ([{"name": "a", "run": ["true"], "env": {"OLLAMA_GPU1_URL": "{url}"}}], "must not set"),
    ],
)
def test_a_bad_block_is_refused(
    tmp_path: Path, steps: list[dict[str, object]], message: str
) -> None:
    with pytest.raises(rh.BlockError, match=message):
        _block(tmp_path, steps)


def test_preflight_refuses_anything_but_the_loopback_stand_in() -> None:
    assert rh.preflight(URL, _tags(standin=True), CFG) is None
    assert "11434" in str(rh.preflight("http://127.0.0.1:11434", _tags(standin=True), CFG))
    assert "loopback" in str(rh.preflight("https://gpu.example.org", _tags(standin=True), CFG))
    assert "not the CPU stand-in" in str(rh.preflight(URL, _tags(standin=False), CFG))


def test_steps_run_in_order_with_the_stand_in_env_and_report_each_outcome(tmp_path: Path) -> None:
    write = "import os,pathlib; pathlib.Path(os.environ['REHEARSE_OUT'],'x.txt')"
    block = _block(
        tmp_path,
        [
            {
                "name": "ok",
                "run": _py(f"{write}.write_text(os.environ['OLLAMA_GPU1_URL'])"),
                "produces": ["x.txt"],
            },
            {
                "name": "arg",
                "run": [*_py("import sys; assert sys.argv[1].endswith('/out/a')"), "{out}/a"],
            },
            {"name": "fails", "run": _py("raise SystemExit(3)")},
            {"name": "slow", "run": _py("import time; time.sleep(5)"), "timeout_min": 0.02},
            {"name": "nothing", "run": _py("pass"), "produces": ["missing/*.csv"]},
            {"name": "later", "needs": "#259 (shared index)"},
        ],
    )
    out = tmp_path / "out"
    got = {o.name: o for o in rh.run_block(block, out, URL)}
    assert (out / "x.txt").read_text(encoding="utf-8") == URL
    assert [got[n].status for n in ("ok", "arg", "fails", "slow", "nothing", "later")] == [
        "ok",
        "ok",
        "failed",
        "timeout",
        "missing-output",
        "skipped",
    ]
    assert got["fails"].detail == "exit 3"
    assert got["later"].detail == "needs #259 (shared index)"
    assert "missing/*.csv" in got["nothing"].detail
    assert (out / "logs" / "fails.log").exists()


def test_report_and_exit_code(tmp_path: Path) -> None:
    block = _block(tmp_path, [{"name": "ok", "run": ["true"]}, {"name": "x", "needs": "#1"}])
    outcomes = rh.run_block(block, tmp_path / "out", URL)
    text = rh.report(block, outcomes)
    assert "| ok | ok |" in text
    assert "| x | skipped | needs #1 |" in text
    assert "1 ok, 0 failed, 1 skipped" in text
    assert rh.exit_code(outcomes) == 0


def test_main_writes_json_and_markdown_and_refuses_a_real_server(tmp_path: Path) -> None:
    path = tmp_path / "b.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "block": 9,
                "title": "t",
                "estimate_min": 1,
                "steps": [{"name": "fails", "run": ["false"]}],
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    args = [str(path), "--out", str(out), "--url", URL]
    assert rh.main(args, tags=lambda _url: _tags(standin=True)) == 1
    assert json.loads((out / "rehearsal.json").read_text(encoding="utf-8"))["steps"][0][
        "status"
    ] == ("failed")
    assert "| fails | failed | exit 1 |" in (out / "rehearsal.md").read_text(encoding="utf-8")
    assert rh.main(args, tags=lambda _url: _tags(standin=False)) == 3
    assert rh.main([str(path)]) == 64
