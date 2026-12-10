"""check_blog (T9.4 S4; D1406): placeholders resolve, pooled RQ3 only with the stratum, limits."""

import json
from pathlib import Path

import pytest
from docs.check_blog import check_linkedin, check_text, main

NUMBERS = {
    "rq3_detection_statistical": "0.91 [0.62, 0.98]",
    "rq3_detection": "0.95 [0.75, 0.99]",
    "rq2_judge_passed": "no",
    "rq3_false_block_real": None,
}
VALID = (
    "# Prüfstand\n\n"
    "On the statistical stratum the gate detected {{rq3_detection_statistical}} of the seeded\n"
    "regressions (pooled over all strata: {{rq3_detection}}).\n\n"
    "It supports documentation for reviews; see https://github.com/dheena18/pruefstand.\n"
)


def _blog(
    tmp_path: Path, post: str, linkedin: str = "One number: {{rq3_detection_statistical}}."
) -> Path:
    (tmp_path / "numbers.json").write_text(json.dumps(NUMBERS), encoding="utf-8")
    (tmp_path / "2026-xx-pruefstand.md").write_text(post, encoding="utf-8")
    (tmp_path / "linkedin.txt").write_text(linkedin, encoding="utf-8")
    return tmp_path


def test_valid_draft_passes(tmp_path: Path) -> None:
    assert main([str(_blog(tmp_path, VALID))]) == 0


def test_unresolved_headline_placeholder_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    numbers = {**NUMBERS, "rq3_detection_statistical": None}
    found = check_text("post.md", VALID, numbers)
    assert any("unresolved placeholder {{rq3_detection_statistical}}" in f for f in found)
    assert check_text("post.md", "{{rq9_made_up}}", NUMBERS) == [
        "post.md: unknown placeholder {{rq9_made_up}}"
    ]
    assert main([str(_blog(tmp_path, VALID + "\nFalse blocks: {{rq3_false_block_real}}.\n"))]) == 1
    assert "unresolved placeholder {{rq3_false_block_real}}" in capsys.readouterr().out


def test_bare_pooled_number_without_the_stratum_in_the_paragraph_fails() -> None:
    text = (
        "Intro {{rq3_detection_statistical}}.\n\nIt detects {{rq3_detection}} of all mutations.\n"
    )
    assert check_text("post.md", text, NUMBERS) == [
        "post.md: pooled {{rq3_detection}} without {{rq3_detection_statistical}} in the paragraph"
    ]


@pytest.mark.parametrize(
    "word",
    [
        "compliant",
        "GDPR compliance",
        "guarantees",
        "Guarantee",
        "DSGVO-konform",
        "konforme",
        "Konformität",
        "eine Garantie",
        "garantiert",
    ],
)
def test_banned_words_fail(word: str) -> None:
    assert any("banned word" in f for f in check_text("post.md", f"Prüfstand is {word}.", NUMBERS))


def test_linkedin_of_1301_characters_fails_and_1300_passes() -> None:
    assert check_linkedin("x" * 1300, NUMBERS) == []
    assert check_linkedin("x" * 1301, NUMBERS) == ["linkedin.txt: 1301 characters > 1300"]
    placeholder = "{{rq3_detection_statistical}}"  # rendered length counts, not the placeholder
    rendered = len(NUMBERS["rq3_detection_statistical"] or "")
    assert check_linkedin(placeholder + "x" * (1300 - rendered), NUMBERS) == []


def test_linkedin_limits_on_numbers_links_and_hashtags() -> None:
    text = (
        "{{rq3_detection}} {{rq3_detection}} {{rq3_detection}} {{rq3_detection}} "
        "https://a.example https://b.example #RAG #LLM #CI #Testing #German"
    )
    assert check_linkedin(text, NUMBERS) == [
        "linkedin.txt: 4 numbers > 3",
        "linkedin.txt: 2 links > 1",
        "linkedin.txt: 5 hashtags > 4",
    ]


def test_links_are_checked_only_with_links(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _blog(tmp_path, VALID)
    assert main([str(folder), "--links"], status=lambda url: 200) == 0
    assert main([str(folder), "--links"], status=lambda url: 404) == 1
    assert "answered 404" in capsys.readouterr().out
    assert main([str(folder)], status=lambda url: 404) == 0


def test_missing_numbers_json_exits_2(tmp_path: Path) -> None:
    assert main([str(tmp_path)]) == 2


def test_a_not_evaluated_n_a_is_unresolved() -> None:
    numbers = {**NUMBERS, "rq2_judge_passed": "n/a"}
    assert check_text("post.md", "Judge passed: {{rq2_judge_passed}}.", numbers) == [
        "post.md: unresolved placeholder {{rq2_judge_passed}} (not evaluated)"
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The gate caught 18 of 19 regressions.", ["18", "19"]),
        ("Agreement reached .62 and 95% coverage.", [".62", "95"]),
        ("We wrote 1984 questions.", ["1984"]),
        ("Since 2024 we test {{rq3_detection_statistical}} https://x.test/r2 #RAG2026 #A40.", []),
        ("Released in 2026, open source.", []),
    ],
)
def test_linkedin_hand_typed_numbers_fail(text: str, expected: list[str]) -> None:
    found = check_linkedin(text, NUMBERS)
    assert found == [f"linkedin.txt: hand-typed number {n!r} (use a placeholder)" for n in expected]
