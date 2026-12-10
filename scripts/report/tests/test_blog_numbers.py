"""gen_macros --format md (T9.4 S1; D1406): the same values as {snake_name: value} JSON."""

import json
import shutil
from pathlib import Path

from report.gen_macros import main, snake

FIXTURES = Path(__file__).parent / "fixtures" / "results"


def test_placeholder_names_follow_the_tex_macros() -> None:
    assert snake("rqThreeDetection") == "rq3_detection"
    assert snake("rqThreeDetectionStatistical") == "rq3_detection_statistical"
    assert snake("rqThreeFalseBlockReplayChurn") == "rq3_false_block_replay_churn"


def test_md_format_writes_numbers_json_with_null_for_pending(tmp_path: Path) -> None:
    results = tmp_path / "results"
    shutil.copytree(FIXTURES, results)
    out = tmp_path / "numbers.json"
    args = ["--results", str(results), "--format", "md", "--out", str(out)]
    assert main(args) == 0
    numbers = json.loads(out.read_text(encoding="utf-8"))
    assert numbers["rq3_detection_statistical"] == "0.91 [0.62, 0.98]"
    assert numbers["rq2_judge_passed"] == "no"
    assert main([*args, "--check"]) == 0
    (results / "rq3" / "summary.csv").unlink()
    assert main([*args, "--placeholders"]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["rq3_detection_statistical"] is None
