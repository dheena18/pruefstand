r"""No hand-typed number in the report prose (T9.3 S5; D1405).

Every number in ``docs/report/**/*.tex`` comes from a ``numbers.tex`` macro. This check strips
comments, the arguments of structural commands (``\label``, ``\ref``, ``\cite``, ``\input``,
``\includegraphics``, ``\url``, the target of ``\href`` (its link text stays prose),
``\begin``/``\end``, lengths in ``[...]`` options) and flags every remaining digit group,
including a leading-dot decimal such as ``.62``, that is not allowed:

* a year 1900-2099, but only after ``in``, ``since``, ``until``, ``from``, ``before``, ``after``,
  a month, ``im``, ``seit``, ``bis``, ``ab`` or an opening parenthesis/comma, or when followed by
  punctuation or the line end ("in 2026", "(Zheng et al., 2023)"); "1984 questions" is flagged;
* a number right after ``Section``, ``Sec.``, ``Table``, ``Figure``, ``Fig.``, ``Appendix``,
  ``Step``, ``§`` or ``Art.`` (references and legal citations);
* digits inside a word (``RQ1``, ``M19``, ``gemma3``, ``A40``, ``e5``) never match.

Usage: ``python scripts/report/check_numbers_in_prose.py [paths ...]`` (default ``docs/report``;
``numbers.tex`` itself is skipped). Exit 0 clean, 1 findings (``file:line: "<number>" in
"<context>"``), 2 no such path.
"""

import argparse
import re
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

STRUCTURAL = re.compile(
    r"\\(?:label|ref|eqref|autoref|cref|Cref|cite[a-z]*|input|include|includegraphics|url"
    r"|begin|end|bibliography|bibliographystyle|documentclass|usepackage|setlength|vspace|hspace)"
    r"\*?(?:\[[^\]]*\])?(?:\{[^{}]*\})+"
)
HREF_TARGET = re.compile(r"\\href\{[^{}]*\}")
OPTIONS = re.compile(r"\[[^\]]*\d[^\]]*\]")
NUMBER = re.compile(r"(?<![\w.\\])(?:\d+(?:[.,]\d+)*|\.\d+)(?!\w)")
MONTHS = (
    "January|February|March|April|May|June|July|August|September|October|November|December"
    "|Januar|Februar|März|Mai|Juni|Juli|Oktober|Dezember"
)
YEAR_BEFORE = re.compile(
    rf"(?:\b(?:in|In|since|Since|until|from|From|before|after|im|seit|bis|ab|{MONTHS})\s+|[(,]\s*)$"
)
YEAR_AFTER = re.compile(r"\s*(?:[).,;:!?]|--|$)")
PREFIX = re.compile(r"(?:Section|Sec\.|Table|Figure|Fig\.|Appendix|Step|§|Art\.)\s*~?$")
SKIP = frozenset({"numbers.tex"})


def _strip(line: str) -> str:
    line = re.sub(r"(?<!\\)%.*", "", line)
    line = HREF_TARGET.sub(" ", line)
    line = STRUCTURAL.sub(" ", line)
    return OPTIONS.sub(" ", line)


def _allowed(text: str, match: re.Match[str]) -> bool:
    token = match.group()
    if re.fullmatch(r"(19|20)\d\d", token):
        before, after = text[: match.start()], text[match.end() :]
        return bool(YEAR_BEFORE.search(before) or YEAR_AFTER.match(after))
    return bool(PREFIX.search(text[: match.start()]))


def findings_in(text: str) -> Iterator[tuple[int, str, str]]:
    """``(line number, number, context)`` for every hand-typed number in ``text``.

    >>> list(findings_in("Prüfstand detects 18 of 19 mutations (Section 3, 2026)."))
    [(1, '18', 'Prüfstand detects 18 of 19 mutations (Section 3, 2026).'), \
(1, '19', 'Prüfstand detects 18 of 19 mutations (Section 3, 2026).')]
    """
    for number, raw in enumerate(text.splitlines(), start=1):
        line = _strip(raw)
        for match in NUMBER.finditer(line):
            if not _allowed(line, match):
                yield number, match.group(), raw.strip()


def _files(paths: Sequence[Path]) -> Iterator[Path]:
    for path in paths:
        found = sorted(path.rglob("*.tex")) if path.is_dir() else [path]
        yield from (f for f in found if f.name not in SKIP)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: 0 clean, 1 findings, 2 a path does not exist."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("paths", nargs="*", type=Path, default=[Path("docs/report")])
    args = parser.parse_args(argv)
    absent = [p for p in args.paths if not p.exists()]
    if absent:
        print(f"check_numbers_in_prose: no such path {absent[0]}", file=sys.stderr)
        return 2
    count = 0
    for file in _files(args.paths):
        for line, token, context in findings_in(file.read_text(encoding="utf-8")):
            print(f'{file}:{line}: "{token}" in "{context}" (use a numbers.tex macro)')
            count += 1
    if count:
        print(f"check_numbers_in_prose: {count} hand-typed number(s)", file=sys.stderr)
        return 1
    print("check_numbers_in_prose: no hand-typed numbers")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
