"""Interpret what a person types into a register: dates, amounts, accounts, numbers.

GTK and web registers share these rules, so a shortcut means the same thing in
both. The functions are pure: they take the text, the value the field held, and
any context they need, and return the interpreted value or raise
:class:`EntryInputError`. Nothing here writes to a book.

Dates follow GnuCash's register shortcuts. Typed relative to the date the field
holds: ``+`` and ``-`` move a day (``+7``, ``--``), ``]`` and ``[`` a month,
``t`` is today, ``m``/``h`` the month's first and last day, and ``y``/``r`` the
year's. A bare day (``15``) stays in the field's month, a month/day (``3/15``) in
its year, and ``3/15/26`` or ``2026-03-15`` name a full date.

Amounts accept arithmetic (``12.50+3*2``, ``(100-20)/4``) through the safe formula
language. Each number is read with the entry's decimal convention before the
expression is evaluated, and a computed result is rounded half up to the
currency's smallest unit. A plain amount is read exactly as before.

In a security account a trade is shares, a price, and an amount, and any two give
the third (:func:`fill_trade`): changing the shares or the price recomputes the
amount, and changing the amount recomputes the price (or, with no shares yet,
the shares). Computed amounts round half up to the currency's smallest unit,
shares to the security's, and prices to :data:`PRICE_PLACES` places.

Accounts complete segment by segment: ``Ex:Gr`` matches ``Expenses:Groceries``
because each typed segment begins the account's segment at the same depth. As in
GnuCash's register, typing quick-fills the segment being typed from the best match
(``Ex`` shows ``Expenses``, the added letters selected) and ``:`` accepts it and
moves to the next level. Descriptions quick-fill from earlier ones the same way.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from fractions import Fraction
from typing import Literal

from ..lib.formula import FormulaError, evaluate
from ..utils.amount_input import NumberFormat, detect_number_format, parse_user_amount

__all__ = [
    "DATE_KEYS",
    "PRICE_PLACES",
    "EntryInputError",
    "parse_amount_text",
    "TradeFill",
    "fill_trade",
    "trade_price",
    "complete_account",
    "is_arithmetic",
    "parse_entry_amount",
    "quickfill_account",
    "ENTRY_CHOICES",
    "matching_entries",
    "quickfill_text",
    "parse_entry_date",
    "step_num",
]

#: Single keys that change a date field in place rather than being typed.
DATE_KEYS = frozenset("+-=_[]tTmMhHyYrR")
_ACCOUNT_SEPARATOR = ":"
_MAX_TEXT = 200


class EntryInputError(ValueError):
    """Typed text that cannot be read as the field's value."""


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    if not 1 <= year <= 9999:
        raise EntryInputError("date out of range")
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last))


def _repeat(text: str, symbol: str) -> int | None:
    """``+`` → 1, ``+++`` → 3, ``+7`` → 7; ``None`` when ``text`` is not that form."""
    if text and set(text) == {symbol}:
        return len(text)
    if len(text) > 1 and text[0] == symbol and text[1:].isdigit():
        return int(text[1:])
    return None


def _full_year(text: str, base: date) -> int:
    year = int(text)
    if len(text) <= 2:
        # A two-digit year is the one in the century nearest the field's date.
        century = base.year - base.year % 100
        year += century
        if year > base.year + 50:
            year -= 100
        elif year < base.year - 50:
            year += 100
    return year


def _nearest(month: int, day: int, base: date) -> date:
    """The ``month``/``day`` nearest ``base``: in its year, the year before, or the
    year after (#496). In December a January date is next year's; halfway, ``base``'s
    own year is chosen."""
    dates = []
    for year in (base.year, base.year - 1, base.year + 1):
        try:
            dates.append(date(year, month, day))
        except ValueError:
            continue
    if not dates:
        raise ValueError(f"no {month}/{day} near {base}")
    return min(dates, key=lambda when: abs((when - base).days))


def parse_entry_date(
    text: str, base: date, today: date | None = None, *, day_first: bool = False
) -> date:
    """Read ``text`` as a date, relative to ``base`` (the date the field held).

    ``day_first`` reads ``15/3``, ``15.3.26`` and ``15/03/2026`` day before month,
    as a desktop showing dates as DD/MM/YYYY or DD.MM.YYYY writes them
    (``utils.date_format.day_first``); ``YYYY-MM-DD`` is read the same either way.
    """
    today = today or date.today()
    raw = text.strip()
    if not raw:
        raise EntryInputError("enter a date")
    if len(raw) > _MAX_TEXT:
        raise EntryInputError("date text is too long")
    key = raw.lower()
    try:
        if key == "t":
            return today
        if key == "m":
            return base.replace(day=1)
        if key == "h":
            return base.replace(day=calendar.monthrange(base.year, base.month)[1])
        if key == "y":
            return base.replace(month=1, day=1)
        if key == "r":
            return base.replace(month=12, day=31)
        for symbols, unit in (("+=", 1), ("-_", -1)):
            for symbol in symbols:
                count = _repeat(raw, symbol)
                if count is not None:
                    return base + timedelta(days=unit * count)
        for symbol, unit in (("]", 1), ("[", -1)):
            count = _repeat(raw, symbol)
            if count is not None:
                return _add_months(base, unit * count)
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", raw):
            year, month, day = (int(part) for part in raw.split("-"))
            return date(year, month, day)
        if re.fullmatch(r"\d{1,2}", raw):
            return base.replace(day=int(raw))
        parts = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2}|\d{4}))?", raw)
        if parts:
            first, second = int(parts[1]), int(parts[2])
            month, day = (second, first) if day_first else (first, second)
            if not parts[3]:
                return _nearest(month, day, base)
            return date(_full_year(parts[3], base), month, day)
    except (OverflowError, ValueError) as exc:
        if isinstance(exc, EntryInputError):
            raise
        raise EntryInputError(f"no such date: {raw}") from exc
    raise EntryInputError(f"not a date: {raw}")


_NUMBER = re.compile(r"\d[\d.,]*|[.,]\d+")
_OPERATORS = set("+-*/() ")


def _is_plain(text: str) -> bool:
    """A single signed or parenthesised number, read exactly without the formula."""
    inner = text
    if inner.startswith("(") and inner.endswith(")"):
        inner = inner[1:-1].strip()
    if inner[:1] in "+-":
        inner = inner[1:].strip()
    return _NUMBER.fullmatch(inner.replace(" ", "")) is not None


def is_arithmetic(text: str) -> bool:
    """Whether ``text`` is a calculation rather than one typed number."""
    raw = text.strip().replace("$", "")
    return bool(raw) and not _is_plain(raw)


def parse_entry_amount(
    text: str,
    number_format: NumberFormat | Literal["auto"] = "auto",
    fraction: int = 100,
) -> Decimal | None:
    """Read an amount, evaluating arithmetic; ``None`` for a blank field.

    A computed result is rounded half up to ``1/fraction`` (the currency's
    smallest unit); a single typed number keeps every digit given.
    """
    raw = text.strip().replace("$", "")
    if not raw:
        return None
    if len(raw) > _MAX_TEXT:
        raise EntryInputError("amount text is too long")
    try:
        if _is_plain(raw):
            return parse_user_amount(raw, number_format)
        numbers = _NUMBER.findall(raw)
        if not numbers or set(_NUMBER.sub("", raw)) - _OPERATORS:
            raise EntryInputError(f"not an amount: {text.strip()}")
        selected = number_format
        if selected == "auto":
            try:
                selected = detect_number_format(numbers) or "auto"
            except ValueError as exc:
                raise EntryInputError("mixed decimal separators") from exc
        expression = _NUMBER.sub(lambda m: str(parse_user_amount(m[0], selected)), raw)
        result = evaluate(expression)
    except FormulaError as exc:
        raise EntryInputError(f"cannot calculate {text.strip()}") from exc
    except EntryInputError:
        raise
    except ValueError as exc:
        raise EntryInputError(f"not an amount: {text.strip()}") from exc
    if not result.is_finite():
        raise EntryInputError(f"cannot calculate {text.strip()}")
    try:
        # A large result needs more digits than the default context to round.
        with localcontext() as context:
            context.prec = 64
            unit = Decimal(1) / Decimal(max(1, fraction))
            return (result / unit).quantize(Decimal(1), rounding=ROUND_HALF_UP) * unit
    except ArithmeticError as exc:
        raise EntryInputError(f"cannot calculate {text.strip()}") from exc


def parse_amount_text(
    text: str,
    number_format: NumberFormat | Literal["auto"] = "auto",
    fraction: int = 100,
) -> Decimal:
    """An amount from any form field, arithmetic evaluated (``76.84*1.06``).

    The schedule editors read their amounts this way, as the register does (#370);
    a blank field is an error here, since these fields have no default.
    """
    value = parse_entry_amount(text, number_format, fraction)
    if value is None:
        raise EntryInputError("enter an amount")
    return value


def complete_account(text: str, names: Iterable[str]) -> list[str]:
    """Full account names that ``text`` completes to, best first.

    Every ``:``-separated segment typed must begin (ignoring case) the account's
    segment at the same depth. Accounts exactly as deep as the text come first,
    then deeper ones; each group is in name order. Text without a ``:`` also
    matches anywhere in the full name (``groc`` finds ``Expenses:Groceries``),
    listed after the segment matches (#325).
    """
    names = list(names)
    found = _segment_matches(text, names)
    if text.strip() and _ACCOUNT_SEPARATOR not in text:
        needle = text.strip().casefold()
        listed = set(found)
        found += sorted(
            (name for name in names if name not in listed and needle in name.casefold()),
            key=str.casefold,
        )
    return found


def _segment_matches(text: str, names: Iterable[str]) -> list[str]:
    typed = [segment.strip().casefold() for segment in text.split(_ACCOUNT_SEPARATOR)]
    if not text.strip():
        return []
    found: list[tuple[int, str, str]] = []
    for name in names:
        segments = name.split(_ACCOUNT_SEPARATOR)
        if len(segments) < len(typed):
            continue
        if all(segments[index].casefold().startswith(part) for index, part in enumerate(typed)):
            found.append((len(segments) != len(typed), name.casefold(), name))
    return [name for *_key, name in sorted(found)]


def quickfill_account(text: str, names: Iterable[str]) -> tuple[str, list[str]]:
    """What an account cell shows for ``text``, and every account it may mean.

    The shown text completes the segment being typed to the best match's segment
    (earlier segments take the match's spelling), so the caller can select what
    was added. A trailing ``:`` accepts the segments typed so far and lists the
    accounts below them; it stays only when such an account exists. With no
    match, or matches only inside names, the text is returned as typed.
    """
    accepting = text.endswith(_ACCOUNT_SEPARATOR)
    typed = text.split(_ACCOUNT_SEPARATOR)
    names = list(names)
    matches = complete_account(text[:-1] if accepting else text, names)
    if not matches:
        return text, []
    if not _segment_matches(text[:-1] if accepting else text, names):
        # Found only inside names: list them, but complete nothing in the cell.
        return text, matches
    if accepting:
        depth = len(typed) - 1
        deeper = [name for name in matches if name.count(_ACCOUNT_SEPARATOR) >= depth]
        if deeper:
            accepted = deeper[0].split(_ACCOUNT_SEPARATOR)[:depth]
            return _ACCOUNT_SEPARATOR.join(accepted) + _ACCOUNT_SEPARATOR, deeper
        return _ACCOUNT_SEPARATOR.join(matches[0].split(_ACCOUNT_SEPARATOR)[:depth]), matches
    best = matches[0].split(_ACCOUNT_SEPARATOR)
    return _ACCOUNT_SEPARATOR.join(best[: len(typed)]), matches


#: At most this many earlier entries are listed under a field being typed in.
ENTRY_CHOICES = 30


def matching_entries(typed: str, entries: Iterable[str], limit: int = ENTRY_CHOICES) -> list[str]:
    """The earlier entries (most recent first) a running search lists for ``typed``:
    those that begin with it, then those with a word that begins with it, then any
    that contain it, each group in the order given. Case is ignored and each entry
    keeps its own spelling; blank ``typed`` lists nothing.

    A word begins at the start or after a space or punctuation, so ``ch`` finds
    "Christmas" and "Gifts for Christmas" before "which". This is the one search
    behind every description, note and memo list, on the desktop and in the browser.
    """
    key = typed.casefold().strip()
    if not key:
        return []
    starts: list[str] = []
    words: list[str] = []
    within: list[str] = []
    word = re.compile(r"(?:^|\W)" + re.escape(key))
    for entry in entries:
        folded = entry.casefold()
        if folded.startswith(key):
            starts.append(entry)
        elif word.search(folded):
            words.append(entry)
        elif key in folded:
            within.append(entry)
    return [*starts, *words, *within][:limit]


def quickfill_text(typed: str, choices: Iterable[str]) -> str | None:
    """The first of ``choices`` longer than ``typed`` that begins with it (case
    ignored, keeping the choice's spelling): the completion a field shows in place
    while its list (:func:`matching_entries`) offers the rest. ``None`` for none."""
    key = typed.casefold()
    if not key.strip():
        return None
    for choice in choices:
        if len(choice) > len(typed) and choice.casefold().startswith(key):
            return choice
    return None


def step_num(text: str, step: int, latest: str = "") -> str:
    """The check number ``step`` away: ``101`` → ``102``, keeping leading zeros.

    An empty field steps from ``latest`` (the register's last number). Text with
    no trailing digits is returned unchanged, and a number never goes below zero.
    """
    current = text.strip() or latest.strip()
    match = re.fullmatch(r"(.*?)(\d+)", current)
    if match is None:
        return text
    prefix, digits = match.groups()
    value = max(0, int(digits) + step)
    return f"{prefix}{value:0{len(digits)}d}"


#: Decimal places a computed price keeps.
PRICE_PLACES = 6


def _round(value: Decimal | Fraction, fraction: int) -> Decimal:
    """``value`` rounded half up to ``1/fraction``."""
    with localcontext() as context:
        context.prec = 64
        if isinstance(value, Fraction):
            value = Decimal(value.numerator) / Decimal(value.denominator)
        unit = Decimal(1) / Decimal(max(1, fraction))
        return (value / unit).quantize(Decimal(1), rounding=ROUND_HALF_UP) * unit


def trade_price(amount: Fraction | Decimal, shares: Fraction | Decimal) -> Decimal | None:
    """The price per share a trade implies, or ``None`` when it has no shares or amount."""
    if not shares or not amount:
        return None
    return _round(abs(Fraction(amount) / Fraction(shares)), 10**PRICE_PLACES).normalize()


@dataclass(frozen=True, slots=True)
class TradeFill:
    """A trade's shares, price, and amount after filling the missing one (all >= 0)."""

    shares: Decimal | None
    price: Decimal | None
    amount: Decimal | None


def fill_trade(
    shares: Decimal | None,
    price: Decimal | None,
    amount: Decimal | None,
    changed: Literal["shares", "price", "amount"],
    *,
    share_fraction: int,
    currency_fraction: int,
    recompute: Literal["shares", "price", "amount"] | None = None,
) -> TradeFill:
    """Shares, price, and amount with the third worked out from the two just typed.

    ``changed`` is the field just left. Shares or a price recompute the amount
    when the other is known; an amount recomputes the price when shares are
    known, else the shares from the price. With all three already filled the
    caller asks which to change and names it in ``recompute`` (#407), and that
    one is worked out from the other two. An amount cleared while shares and price
    stay is worked out again from them. Signs are the caller's: every value
    here is a size. A value that cannot be worked out (no shares to divide by)
    is left as it was.
    """
    shares = abs(shares) if shares is not None else None
    price = abs(price) if price is not None else None
    amount = abs(amount) if amount is not None else None
    if recompute is not None and recompute != changed:
        if recompute == "amount" and shares is not None and price is not None:
            amount = _round(Fraction(shares) * Fraction(price), currency_fraction)
        elif recompute == "price" and shares and amount is not None:
            price = trade_price(amount, shares)
        elif recompute == "shares" and price and amount is not None:
            shares = _round(Fraction(amount) / Fraction(price), share_fraction)
        return TradeFill(shares, price, amount)
    if changed in ("shares", "price"):
        if shares is not None and price is not None:
            amount = _round(Fraction(shares) * Fraction(price), currency_fraction)
        elif changed == "shares" and shares and amount is not None:
            price = trade_price(amount, shares)
        elif changed == "price" and price and amount is not None:
            shares = _round(Fraction(amount) / Fraction(price), share_fraction)
    elif amount is not None:
        if shares:
            price = trade_price(amount, shares)
        elif price:
            shares = _round(Fraction(amount) / Fraction(price), share_fraction)
    elif shares and price:
        amount = _round(Fraction(shares) * Fraction(price), currency_fraction)
    return TradeFill(shares, price, amount)
