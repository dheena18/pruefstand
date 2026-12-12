r"""Find held-out canary values in a run directory before it becomes a public fixture (D1526).

Three views of every file, so a value hidden by an encoding is still found:

- the raw bytes (any file);
- for ``*.parquet``: every string cell, also inside lists, arrays and structs, read with polars
  (the files are zstd-compressed, so a value is not visible as bytes); a parquet file that cannot be
  decoded is reported as unreadable, never passed;
- for ``*.json`` / ``*.jsonl``: every string and key after JSON decoding (``\u00fc`` escapes).

Only file names are returned, never a value.
"""

import json
from collections.abc import Iterable, Iterator
from pathlib import Path

import polars as pl

UNREADABLE = " (unreadable parquet)"


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


def _json_strings(path: Path) -> Iterator[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    docs = text.splitlines() if path.suffix == ".jsonl" else [text]
    for doc in docs:
        if doc.strip():
            try:
                yield from _strings(json.loads(doc))
            except ValueError:
                yield doc  # not JSON after all: the byte view covers it


def _string_columns(frame: pl.DataFrame) -> list[pl.Series]:
    out: list[pl.Series] = []
    todo = list(frame.iter_columns())
    while todo:
        series = todo.pop()
        dtype = series.dtype
        if dtype in (pl.String, pl.Categorical, pl.Enum):
            out.append(series.cast(pl.String))
        elif dtype == pl.Binary:
            out.append(series.cast(pl.String, strict=False))
        elif isinstance(dtype, pl.List | pl.Array):
            todo.append(series.explode() if isinstance(dtype, pl.List) else series.arr.explode())
        elif isinstance(dtype, pl.Struct):
            todo.extend(series.struct.unnest().iter_columns())
    return out


def _parquet_hit(path: Path, values: list[str]) -> bool:
    frame = pl.read_parquet(path)
    for column in _string_columns(frame):
        cells = column.drop_nulls()
        if any(cells.str.contains(v, literal=True).any() for v in values):
            return True
    return False


def _hit(path: Path, values: list[str]) -> str | None:
    if any(v.encode() in path.read_bytes() for v in values):
        return path.name
    if path.suffix == ".parquet":
        try:
            return path.name if _parquet_hit(path, values) else None
        except Exception:  # any decode failure refuses the file
            return path.name + UNREADABLE
    if path.suffix in (".json", ".jsonl"):
        return path.name if any(v in s for s in _json_strings(path) for v in values) else None
    return None


def leaked_files(run_dir: Path, values: Iterable[str]) -> list[str]:
    """Relative paths of the files of ``run_dir`` that hold a value (or cannot be read).

    Args:
        run_dir: the run directory to scan, recursively.
        values: the held-out strings (canary values, tokens, document ids).

    Returns:
        Sorted relative paths; an unreadable parquet file carries the ``UNREADABLE`` suffix.

    Raises:
        ValueError: ``values`` is empty (a scan for nothing proves nothing).
    """
    wanted = sorted({v for v in values if v})
    if not wanted:
        msg = "empty held-out value set"
        raise ValueError(msg)
    found = []
    for path in sorted(p for p in run_dir.rglob("*") if p.is_file()):
        hit = _hit(path, wanted)
        if hit is not None:
            found.append(str(path.relative_to(run_dir).with_name(hit)))
    return found
