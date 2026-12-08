"""Dates as the desktop reads and writes them, without GTK.

Every desktop field that takes a date, the register's included, reads it with
:func:`~breadsched.gen.engine.entry_input.parse_entry_date`, the register's rules:
``2026-03-15``, ``3/15/26``, ``3/15`` (the nearest such date), ``15`` (this month),
and the single-key shortcuts (``t`` today, ``+``/``-`` a day, ``]``/``[`` a month,
``m``/``h`` the month's first and last day, ``y``/``r`` the year's). The register
(``gui.register_sheet``, which imports no GTK) and every other date field
(``gui.widgets.date_entry``) apply a shortcut through the one :func:`date_key`.

The desktop writes every date in one style, chosen in Edit → Preferences and
following the computer's locale by default (``gen.utils.date_format``):
:func:`shown_date` writes a date in it, :func:`shown_text` rewrites the ISO dates in
text a shared report or note wrote, and :func:`date_hint` is a field's hint. The
style also sets the order a typed ``3/4`` is read in, so a date can be typed back
as it is shown; ``YYYY-MM-DD`` is always read too.
"""

from __future__ import annotations

from dataclasses import fields, is_dataclass, replace
from datetime import date
from typing import Any

from ..gen.engine.entry_input import DATE_KEYS, EntryInputError, parse_entry_date
from ..gen.utils import date_format

__all__ = [
    "SETTING",
    "date_examples",
    "date_hint",
    "date_key",
    "date_style",
    "parse_date_text",
    "set_date_style",
    "shown_date",
    "shown_document",
    "shown_text",
]


#: Fields of a report document that are not words for people: where a row goes,
#: what it sorts by, and names that identify rather than describe.
_NOT_SHOWN = frozenset({"link", "sort", "kind", "key", "name", "id"})

#: The settings key holding the chosen style (``general`` section).
SETTING = ("general", "date_format")


def set_date_style(style: str | None) -> None:
    """Show every desktop date in ``style`` (one of ``date_format.STYLES``) from now on."""
    date_format.set_current(style)


def date_style() -> str:
    """The style chosen in Preferences, as stored (``locale`` by default)."""
    return date_format.current()


def shown_date(value: date | None, empty: str = "") -> str:
    """``value`` as the desktop shows a date; ``empty`` for none."""
    return date_format.format_date(value, date_format.current()) if value is not None else empty


def shown_text(text: str) -> str:
    """``text`` with each ISO date in it shown as the desktop shows dates."""
    return date_format.rewrite_iso_dates(text, date_format.current())


def shown_document[T](document: T) -> T:
    """``document`` (a report or Dashboard document, or any part of one) with every
    ISO date in its words shown as the desktop shows dates.

    Shared reports write ISO dates; the desktop draws and prints them in the chosen
    style. A cell whose text changes keeps sorting by its ISO text, so a date column
    still sorts by date whatever order its day and month are shown in. Links, sort
    keys, and identifying names are left as they are.
    """
    if date_format.resolve(date_format.current()) == "iso":
        return document
    return _restyled(document)


def _restyled(value: Any) -> Any:
    if isinstance(value, str):
        return shown_text(value)
    if isinstance(value, tuple):
        items = tuple(_restyled(item) for item in value)
        return value if items == value else items
    if isinstance(value, list):
        return [_restyled(item) for item in value]
    if not is_dataclass(value) or isinstance(value, type):
        return value
    changes: dict[str, Any] = {}
    for field in fields(value):
        if not field.init or field.name in _NOT_SHOWN:
            continue
        before = getattr(value, field.name)
        after = _restyled(before)
        if after != before:
            changes[field.name] = after
    if not changes:
        return value
    cell: Any = value  # a table cell has both
    if "text" in changes and hasattr(cell, "sort") and cell.sort is None:
        changes["sort"] = cell.text
    return replace(value, **changes)


def date_examples() -> str:
    """Dates a field reads, for an error message: ``03/15/2026, 3/15, 15, or t``."""
    return date_format.entry_examples(date_format.current())


def date_hint(prefix: str = "") -> str:
    """A date field's placeholder: how a date is typed, after ``prefix`` if given."""
    hint = date_format.pattern(date_format.current())
    return f"{prefix} {hint}" if prefix else hint


def parse_date_text(text: str, base: date | None = None) -> date:
    """``text`` read as the register reads a date, relative to ``base`` (today by
    default) for a shortcut or a partial date; ``EntryInputError`` (a ``ValueError``)
    if it is none."""
    return parse_entry_date(
        text, base or date.today(), day_first=date_format.day_first(date_format.current())
    )


def date_key(text: str, key: str, base: date | None = None) -> str | None:
    """The date shortcut ``key`` applied to the date ``text`` holds, as shown; None
    when ``key`` is no shortcut or ``text`` is only partly a date, so the key is
    typed like any other.

    An empty field starts from ``base`` (today by default), which also completes a
    partial date such as ``15``.
    """
    if key not in DATE_KEYS:
        return None
    try:
        held = parse_date_text(text, base) if text.strip() else (base or date.today())
        return shown_date(parse_date_text(key, held))
    except EntryInputError:
        return None
