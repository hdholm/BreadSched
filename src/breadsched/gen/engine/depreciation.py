"""What a car, furniture, or an appliance is worth now, from what it cost.

An ordinary asset account may lose a percentage of its value each year
(``Account.depreciation``). Nothing is posted: the ledger keeps what was paid, and
``valuation.account_value`` asks this module for the value on a date, so the Dashboard,
net worth, and the Projection's opening balances agree. The rules:

* Each amount added to the account declines from its own date, by the same share of
  what is left every year (15% a year leaves 85%, then 72.25%). A year is 365 days, as
  the Projection accrues every other rate, so its months continue the same curve.
* Removing part of the recorded cost removes the same part of the value. An account
  whose cost is taken out in full (a sold car) is worth nothing, whatever it had left.
* A value stated for a date replaces the calculated one at the end of that date, and
  declines from there.
* A cost at or below zero has nothing to decline: its value is the ledger balance.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from itertools import groupby

from ..db.sqlite import DbSQLite
from ..lib.account import Account
from ..lib.money import Money, Rate, money_sum

__all__ = ["after_posting", "declined", "value_on"]

_ZERO = Money(0)


def declined(value: Money, annual_rate: Decimal, days: int) -> Money:
    """``value`` after losing ``annual_rate`` of itself a year for ``days`` (unrounded)."""
    if days <= 0 or value <= 0:
        return value
    return value * Rate((Decimal(1) - annual_rate) ** (Decimal(days) / Decimal(365)))


def after_posting(value: Money, cost: Money, amount: Money) -> Money:
    """The value once ``amount`` is added to, or taken from, a recorded ``cost``."""
    if amount >= 0 or cost <= 0:
        return value + amount
    removed = min(-amount, cost)
    left = value * ((cost - removed) / cost)
    return left - (-amount - removed)


def value_on(db: DbSQLite, account: Account, when: date, *, every_entry: bool = False) -> Money:
    """What a depreciating account's holdings are worth on ``when``, unrounded and in
    the currency its entries are recorded in.

    ``every_entry`` also counts those dated after ``when``, at their cost, as a balance
    asked for without a date does."""
    terms = account.depreciation
    value = cost = _ZERO
    last: date | None = None
    stated = terms.valued_on

    def advance(until: date) -> None:
        nonlocal value, last
        if last is not None:
            value = declined(value, terms.annual_rate, (min(until, when) - last).days)
        last = min(until, when)

    def state() -> None:
        nonlocal value, stated
        assert stated is not None
        advance(stated)
        if cost > 0 and terms.stated_value is not None:
            value = terms.stated_value
        stated = None

    rows = db.split_rows(account.handle, end=None if every_entry else when)
    for posted, group in groupby(rows, key=lambda row: str(row["post_date"])):
        on = date.fromisoformat(posted)
        if stated is not None and stated <= when and stated < on:
            state()
        advance(on)
        amounts = [Money(row["value_num"], row["value_den"]) for row in group]
        # A trade-in and its replacement on one day: the old one goes out first.
        for amount in (
            money_sum(item for item in amounts if item < 0),
            money_sum(item for item in amounts if item > 0),
        ):
            value, cost = after_posting(value, cost, amount), cost + amount
            if cost <= 0:
                value = cost
    if stated is not None and stated <= when:
        state()
    advance(when)
    return value
