r"""Rows of ``results/`` turned into report macros (T9.3 S2; D1405).

Every function here is pure: it gets parsed input (CSV rows as dicts, a YAML mapping) and
returns ``{macro_name: value}``. Names are stable TeX control words (letters only): digits become
words digit by digit (``gemma3:12b`` → ``GemmaThreeOneTwoB``); the provider prefix is dropped.

Inputs:

* ``results/rq2/calibration.csv`` (T5.4/T7.4): stratum ``all`` →
  ``\rqTwoKappa<Judge><Metric><LabelSet>`` (κ with its CI); every other stratum (``hard_negative``, ``memerag_not_supported``) →
  ``\rqTwoSpecificity...`` and ``\rqTwoSpecificityLow...`` (Wilson lower bound). There is no
  hard-negative κ macro (X1.1). A row with ``evaluated`` false gives ``n/a``.
* ``results/rq2/calibration_status.yaml`` → ``\rqTwoJudgePassed`` = ``yes``/``no``.
* ``results/rq3/summary.csv`` (T7.2/T7.4; **provisional schema**, D1405: columns ``table``
  (``detection``/``false_block``/``false_warn``), ``tier`` (``pr``/``nightly``), ``stratum``,
  ``variant`` (``pruefstand``/``naive``/``no_slices``), ``arm`` (``real``/``replay_noop``/
  ``replay_churn``), ``rate``, ``ci_low``, ``ci_high``).
"""

import math
import re
from collections.abc import Iterable, Mapping

NOT_EVALUATED = "n/a"  # a row with evaluated == false (no labelled items yet)
DIGITS = ("Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine")
Row = Mapping[str, str]


class MacroError(Exception):
    """A row cannot become a macro (bad number, duplicate name, missing column)."""


def camel(*parts: str) -> str:
    """Letters-only CamelCase of ``parts``; digits become words.

    >>> camel("ollama/gemma3:12b", "legal_hard")
    'GemmaThreeOneTwoBLegalHard'
    """
    out = []
    for part in parts:
        text = part.rsplit("/", 1)[-1]
        text = re.sub(r"\d", lambda m: f" {DIGITS[int(m.group())]} ", text)
        out += [w[:1].upper() + w[1:] for w in re.split(r"[^A-Za-z]+", text) if w]
    return "".join(out)


def number(raw: str, column: str) -> float:
    """Parse a finite float.

    Raises:
        MacroError: empty or not a finite number.
    """
    try:
        value = float(raw)
    except ValueError as exc:
        msg = f"column {column}: {raw!r} is not a number"
        raise MacroError(msg) from exc
    if not math.isfinite(value):
        msg = f"column {column}: {raw!r} is not finite"
        raise MacroError(msg)
    return value


def fmt(value: float) -> str:
    """Two decimals.

    >>> fmt(0.6249)
    '0.62'
    """
    return f"{value:.2f}"


def with_ci(row: Row, value: str, low: str, high: str) -> str:
    """``"0.62 [0.55, 0.69]"`` from three columns of ``row``.

    >>> with_ci({"k": "0.6249", "l": "0.55", "h": "0.691"}, "k", "l", "h")
    '0.62 [0.55, 0.69]'

    Raises:
        MacroError: a column is missing or not a number.
    """
    try:
        parts = [number(row[c], c) for c in (value, low, high)]
    except KeyError as exc:
        msg = f"missing column {exc.args[0]}"
        raise MacroError(msg) from exc
    return f"{fmt(parts[0])} [{fmt(parts[1])}, {fmt(parts[2])}]"


def _put(out: dict[str, str], name: str, value: str) -> None:
    if name in out:
        msg = f"duplicate macro \\{name}"
        raise MacroError(msg)
    out[name] = value


def calibration(rows: Iterable[Row]) -> dict[str, str]:
    """RQ2 calibration macros (see the module docstring).

    Raises:
        MacroError: bad number, missing column or a duplicate name.
    """
    out: dict[str, str] = {}
    for row in rows:
        key = camel(row["judge"], row["metric"], row["label_set"])
        done = row.get("evaluated", "true").strip().lower() == "true"
        if row["stratum"] == "all":
            kappa = NOT_EVALUATED
            if done:
                kappa = with_ci(row, "kappa", "kappa_ci_low", "kappa_ci_high")
            _put(out, f"rqTwoKappa{key}", kappa)
            continue
        suffix = "" if row["stratum"] == "hard_negative" else camel(row["stratum"])
        spec = fmt(number(row["specificity"], "specificity")) if done else NOT_EVALUATED
        low_raw = row["specificity_ci_low"]
        low = fmt(number(low_raw, "specificity_ci_low")) if done else NOT_EVALUATED
        _put(out, f"rqTwoSpecificity{key}{suffix}", spec)
        _put(out, f"rqTwoSpecificityLow{key}{suffix}", low)
    return out


def calibration_status(status: Mapping[str, object]) -> dict[str, str]:
    r"""``\rqTwoJudgePassed`` = ``yes`` or ``no``.

    Raises:
        MacroError: ``passed`` is not a boolean.
    """
    passed = status.get("passed")
    if not isinstance(passed, bool):
        msg = "calibration_status.yaml: passed must be true or false"
        raise MacroError(msg)
    return {"rqTwoJudgePassed": "yes" if passed else "no"}


def _rq3_name(row: Row) -> list[str]:
    variant = "" if row["variant"] == "pruefstand" else camel(row["variant"])
    if row["table"] == "detection":
        stratum = camel(row["stratum"])
        if row["tier"] == "nightly":
            return [f"rqThreeNightlyDetection{variant}{stratum}"]
        names = [f"rqThreeDetection{variant}Pr{stratum}"]
        alias = "" if row["stratum"] == "pooled" else stratum
        return [*names, f"rqThreeDetection{variant}{alias}"]
    arm = camel(row["arm"])
    tier = "" if row["tier"] == "pr" else "Nightly"
    return [f"rqThree{tier}{camel(row['table'])}{variant}{arm}"]


def rq3_summary(rows: Iterable[Row]) -> dict[str, str]:
    """RQ3 macros: detection per tier and stratum (PR tier also per stratum alone), false block/warn.

    Only ``arm == real`` rows give detection macros.

    Raises:
        MacroError: bad number, missing column or a duplicate name.
    """
    out: dict[str, str] = {}
    for row in rows:
        if row["table"] == "detection" and row["arm"] != "real":
            continue
        value = with_ci(row, "rate", "ci_low", "ci_high")
        for name in _rq3_name(row):
            _put(out, name, value)
    return out
