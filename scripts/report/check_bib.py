"""Every reference of the report exists (T9.3 S6; D1405).

Parses ``docs/report/refs.bib`` (plain BibTeX: ``@type{key, field = {...} | "..." , ...}``) and
requires a ``doi`` or a ``url`` on every entry (offline rule). With network access (the default
run, ``[NET]``) it resolves each one: ``https://doi.org/<doi>`` or the ``url`` must answer below
400 after redirects (HEAD, falling back to GET when a server refuses HEAD). ``--offline`` checks
only the fields.

Usage: ``python scripts/report/check_bib.py [--bib docs/report/refs.bib] [--offline]``.
Exit 0 all resolve, 1 a finding (one line per entry), 2 no such file.
"""

import argparse
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_S = 20
HEADERS = {"User-Agent": "pruefstand-check-bib"}
ENTRY = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", re.IGNORECASE)
FIELD = re.compile(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\w+))", re.DOTALL)
DOI = re.compile(r"^10\.\d{4,9}/\S+$")

Resolve = Callable[[str], int]


class BibError(Exception):
    """The BibTeX file cannot be parsed."""


@dataclass(frozen=True)
class Entry:
    """One reference: its key and lower-cased fields."""

    key: str
    fields: dict[str, str]


def parse(text: str) -> list[Entry]:
    """The entries of a BibTeX text (``@comment``/``@string``/``@preamble`` skipped).

    >>> [e.key for e in parse('@article{a1, doi = {10.1/x}}  @misc{b, url = "https://e.x"}')]
    ['a1', 'b']

    Raises:
        BibError: a key repeats.
    """
    starts = list(ENTRY.finditer(text))
    entries: list[Entry] = []
    for i, match in enumerate(starts):
        if match.group(1).lower() in {"comment", "string", "preamble"}:
            continue
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        body = text[match.end() : end]
        fields = {
            m.group(1).lower(): " ".join(next(g for g in m.groups()[1:] if g is not None).split())
            for m in FIELD.finditer(body)
        }
        if any(e.key == match.group(2) for e in entries):
            msg = f"duplicate key {match.group(2)}"
            raise BibError(msg)
        entries.append(Entry(match.group(2), fields))
    return entries


def target(entry: Entry) -> str | None:
    """The URL to resolve: ``https://doi.org/<doi>`` if a valid DOI is given, else ``url``."""
    doi = entry.fields.get("doi", "").removeprefix("https://doi.org/")
    if doi:
        return f"https://doi.org/{doi}" if DOI.match(doi) else None
    url = entry.fields.get("url", "")
    return url if url.startswith(("https://", "http://")) else None


def http_status(url: str) -> int:
    """HTTP status of ``url`` after redirects (HEAD, then GET on 403/405); 0 on a network error."""
    for method in ("HEAD", "GET"):
        request = urllib.request.Request(url, method=method, headers=HEADERS)  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:  # noqa: S310
                return int(response.status)
        except urllib.error.HTTPError as exc:
            if exc.code not in {403, 405} or method == "GET":
                return int(exc.code)
        except (urllib.error.URLError, OSError):
            return 0
    return 0


def check(entries: Sequence[Entry], resolve: Resolve | None) -> list[str]:
    """One finding per entry without a DOI/URL, with a malformed DOI, or (if ``resolve``) unresolved."""
    out = []
    for entry in entries:
        url = target(entry)
        if url is None:
            out.append(f"{entry.key}: no valid doi or http(s) url")
            continue
        if resolve is not None:
            status = resolve(url)
            if not 200 <= status < 400:
                out.append(f"{entry.key}: {url} answered {status or 'no connection'}")
    return out


def main(argv: Sequence[str] | None = None, *, resolve: Resolve = http_status) -> int:
    """CLI: 0 all resolve, 1 findings, 2 no file or unparsable."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--bib", type=Path, default=Path("docs/report/refs.bib"))
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args(argv)
    if not args.bib.is_file():
        print(f"check_bib: no such file {args.bib}", file=sys.stderr)
        return 2
    try:
        entries = parse(args.bib.read_text(encoding="utf-8"))
    except BibError as exc:
        print(f"check_bib: {exc}", file=sys.stderr)
        return 2
    findings = check(entries, None if args.offline else resolve)
    for line in findings:
        print(line)
    if findings:
        return 1
    print(f"check_bib: {len(entries)} reference(s) ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
