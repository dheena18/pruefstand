"""Checks of the blog and LinkedIn drafts (T9.4 S4; D1406).

Drafts in ``docs/blog/`` (``*.md`` and ``linkedin.txt``) carry every number as a ``{{name}}``
placeholder resolved from ``docs/blog/numbers.json`` (``gen_macros.py --format md``). Rules:

* every placeholder exists in ``numbers.json`` with a value (``null`` = T7.4 not yet run, ``n/a`` =
  not evaluated → fail);
* the pooled RQ3 number ``{{rq3_detection}}`` only in a paragraph that also gives the headline
  ``{{rq3_detection_statistical}}`` (round 8: the headline is the ``statistical`` stratum);
* no banned word (``compliant``, ``compliance``, ``guarantee...``, ``konform...``,
  ``Konformität``, ``Garantie``/``garantiert``): Prüfstand supports documentation, it certifies
  nothing;
* ``linkedin.txt`` rendered: at most 1,300 characters, 3 numbers (placeholders), 1 link, 4 hashtags,
  and no hand-typed number outside placeholders, links and hashtags (a year only after ``in``,
  ``since``, ``seit``, ``im``, ``bis`` or before punctuation, as in the report check).

``--links`` (``[NET]``) also requires every ``http(s)`` link of the drafts to answer below 400.
Usage: ``python scripts/docs/check_blog.py [--links] [docs/blog/]``. Exit 0 ok, 1 findings, 2 no
such directory or no ``numbers.json``.
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

PLACEHOLDER = re.compile(r"\{\{\s*([a-z0-9_]+)\s*\}\}")
BANNED = re.compile(r"\b(compliant|compliance|guarante\w*|konform\w*|garanti\w*)", re.IGNORECASE)
DIGITS = re.compile(r"(?<![\w.])(?:\d+(?:[.,]\d+)*|\.\d+)(?!\w)")
YEAR = re.compile(r"(19|20)\d\d")
YEAR_BEFORE = re.compile(r"\b(?:in|In|since|Since|seit|Seit|im|Im|bis|until)\s+$")
YEAR_AFTER = re.compile(r"\s*(?:[).,;:!?]|$)")
LINK = re.compile(r"https?://[^\s)\]>\"']+")
HASHTAG = re.compile(r"(?<![\w#])#\w+")
POOLED, HEADLINE = "rq3_detection", "rq3_detection_statistical"
LINKEDIN = "linkedin.txt"
MAX_CHARS, MAX_NUMBERS, MAX_LINKS, MAX_HASHTAGS = 1300, 3, 1, 4
TIMEOUT_S = 20

Numbers = Mapping[str, str | None]
Status = Callable[[str], int]


def render(text: str, numbers: Numbers) -> str:
    """``text`` with every resolvable placeholder replaced (unresolved ones stay as they are).

    >>> render("Detects {{a}} of {{b}}.", {"a": "0.91", "b": None})
    'Detects 0.91 of {{b}}.'
    """

    def value(match: re.Match[str]) -> str:
        got = numbers.get(match.group(1))
        return got if got is not None else match.group(0)

    return PLACEHOLDER.sub(value, text)


def check_text(name: str, text: str, numbers: Numbers) -> list[str]:
    """Placeholder, pooled-number and banned-word findings of one draft."""
    out = []
    for match in PLACEHOLDER.finditer(text):
        key = match.group(1)
        if key not in numbers:
            out.append(f"{name}: unknown placeholder {{{{{key}}}}}")
        elif numbers[key] is None:
            out.append(f"{name}: unresolved placeholder {{{{{key}}}}} (run make experiments)")
        elif str(numbers[key]).strip() == "n/a":
            out.append(f"{name}: unresolved placeholder {{{{{key}}}}} (not evaluated)")
    for paragraph in re.split(r"\n\s*\n", text):
        keys = set(PLACEHOLDER.findall(paragraph))
        if POOLED in keys and HEADLINE not in keys:
            out.append(
                f"{name}: pooled {{{{{POOLED}}}}} without {{{{{HEADLINE}}}}} in the paragraph"
            )
    out += [f"{name}: banned word {m.group()!r}" for m in BANNED.finditer(text)]
    return out


def hand_typed(text: str) -> list[str]:
    """Digit groups outside placeholders, links and hashtags, except a year in a date phrase.

    >>> hand_typed("In 2026 it caught 18 of {{n}} at https://x.test/r2 #RAG2026.")
    ['18']
    """
    bare = HASHTAG.sub(" ", LINK.sub(" ", PLACEHOLDER.sub(" ", text)))
    out = []
    for match in DIGITS.finditer(bare):
        before, after = bare[: match.start()], bare[match.end() :]
        year = YEAR.fullmatch(match.group()) is not None
        if not (year and (YEAR_BEFORE.search(before) or YEAR_AFTER.match(after))):
            out.append(match.group())
    return out


def check_linkedin(text: str, numbers: Numbers) -> list[str]:
    """Length (rendered), number, link and hashtag limits and hand-typed digits of the post."""
    out = []
    length = len(render(text, numbers).rstrip("\n"))
    if length > MAX_CHARS:
        out.append(f"{LINKEDIN}: {length} characters > {MAX_CHARS}")
    counts = (
        ("numbers", len(PLACEHOLDER.findall(text)), MAX_NUMBERS),
        ("links", len(LINK.findall(text)), MAX_LINKS),
        ("hashtags", len(HASHTAG.findall(text)), MAX_HASHTAGS),
    )
    out += [f"{LINKEDIN}: {n} {what} > {limit}" for what, n, limit in counts if n > limit]
    out += [f"{LINKEDIN}: hand-typed number {n!r} (use a placeholder)" for n in hand_typed(text)]
    return out


def http_status(url: str) -> int:
    """HTTP status after redirects (HEAD, GET on 403/405); 0 on a network error."""
    for method in ("HEAD", "GET"):
        request = urllib.request.Request(url, method=method, headers={"User-Agent": "check-blog"})  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:  # noqa: S310
                return int(response.status)
        except urllib.error.HTTPError as exc:
            if exc.code not in {403, 405} or method == "GET":
                return int(exc.code)
        except (urllib.error.URLError, OSError):
            return 0
    return 0


def _dead_links(name: str, text: str, status: Status) -> list[str]:
    out = []
    for url in LINK.findall(text):
        code = status(url)
        if not 200 <= code < 400:
            out.append(f"{name}: {url} answered {code or 'no connection'}")
    return out


def check_dir(folder: Path, numbers: Numbers, status: Status | None = None) -> list[str]:
    """All findings for the drafts in ``folder`` (links only with ``status``)."""
    out: list[str] = []
    drafts = sorted(folder.glob("*.md")) + sorted(folder.glob(LINKEDIN))
    for path in drafts:
        text = path.read_text(encoding="utf-8")
        out += check_text(path.name, text, numbers)
        if path.name == LINKEDIN:
            out += check_linkedin(text, numbers)
        if status is not None:
            out += _dead_links(path.name, text, status)
    if not drafts:
        out.append(f"{folder}: no drafts (*.md, {LINKEDIN})")
    return out


def main(argv: Sequence[str] | None = None, *, status: Status = http_status) -> int:
    """CLI: 0 ok, 1 findings, 2 no directory or no ``numbers.json``."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("folder", nargs="?", type=Path, default=Path("docs/blog"))
    parser.add_argument("--links", action="store_true")
    args = parser.parse_args(argv)
    numbers_file = args.folder / "numbers.json"
    if not numbers_file.is_file():
        print(f"check_blog: no {numbers_file} (gen_macros.py --format md)", file=sys.stderr)
        return 2
    numbers = json.loads(numbers_file.read_text(encoding="utf-8"))
    findings = check_dir(args.folder, numbers, status if args.links else None)
    for line in findings:
        print(line)
    if findings:
        return 1
    print(f"check_blog: {args.folder} ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
