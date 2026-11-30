"""What the statement importers (OFX, QIF, CSV) read alike.

Each importer splits its own dates (QIF writes ``1/2'26``, a CSV may use dots) and
names its own source, but builds handles, numeric dates, and amounts here, so a
file reads the same however it arrived.
"""

from __future__ import annotations

from datetime import date
from uuid import NAMESPACE_URL, uuid5

from ...gen.lib.money import Money
from ...gen.utils.amount_input import NumberFormat, parse_decimal_amount

__all__ = ["numeric_date", "parse_amount", "stable_handle"]


def stable_handle(source: str, kind: str, *parts: object) -> str:
    """A handle that is the same every time the same file is read, so importing it
    again finds what the first import made. ``source`` (``ofx``, ``qif``, ``csv``)
    keeps each format's handles apart; changing any of this text would make every
    earlier import look new."""
    text = "|".join(str(part) for part in parts)
    return uuid5(NAMESPACE_URL, f"breadsched:{source}:{kind}:{text}").hex


def numeric_date(
    first: str, second: str, third: str, *, day_first: bool, raw: str, label: str
) -> date:
    """A date from its three numbers: year first (``2026/03/14``), else day and
    month in the order the file uses, then the year, a two-digit one in 1970-2069."""
    try:
        if len(first) == 4:
            year, month, day = int(first), int(second), int(third)
        else:
            day, month = (int(first), int(second)) if day_first else (int(second), int(first))
            year = int(third)
            if year < 100:
                year += 2000 if year < 70 else 1900
        return date(year, month, day)
    except ValueError as exc:
        raise ValueError(f"unrecognised {label} {raw!r}") from exc


def parse_amount(raw: str, number_format: NumberFormat, label: str) -> Money:
    """An amount written with the file's decimal and grouping marks."""
    try:
        return Money(parse_decimal_amount(raw, number_format))
    except ValueError as exc:
        raise ValueError(f"unrecognised {label} {raw!r}") from exc
