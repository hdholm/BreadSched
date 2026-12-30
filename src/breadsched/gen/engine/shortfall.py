"""Covering a projected month whose cash would fall below the household's minimum.

``projection`` plays a month, and when it ends short plays it again without the
contributions the household makes from cash (``pausable``). What is still missing is
raised by selling investments (``sale_order``, ``gross_sale``), and the rest is
unfunded. The rule itself is ``lib.shortfall.ShortfallRule``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from fractions import Fraction

from ..db.sqlite import DbSQLite
from ..lib.account import Account
from ..lib.money import Money, Rate
from ..lib.shortfall import ShortfallRule
from . import investment, planning

__all__ = ["gross_sale", "largest_payments", "pausable", "paused", "sale_order", "sale_tax"]


def pausable(event: planning.PlannedEvent, accounts: dict[str, Account]) -> bool:
    """Whether ``event`` only moves the household's cash into investments.

    A paycheck's contribution comes with the pay, so an event with any other leg
    goes ahead, as does one already recorded.
    """
    if (
        event.actual_transaction is not None
        or event.source is planning.EventSource.RECORDED
        or not event.splits
    ):
        return False
    invested = False
    for split in event.splits:
        account = accounts.get(split.account)
        if account is None:
            return False
        if account.atype.is_investment and split.amount > 0:
            invested = True
        elif not (account.is_spendable_cash and split.amount < 0):
            return False
    return invested


def paused(event: planning.PlannedEvent) -> planning.PlannedEvent:
    """``event`` as a month's detail lists it when it was skipped."""
    return replace(
        event,
        description=f"{event.description} (paused: cash is short)",
        expected_splits=(),
        expected_amount=Money(0),
    )


def sale_tax(db: DbSQLite, rule: ShortfallRule, account: Account) -> Rate:
    """The part of a sale from ``account`` that goes in tax."""
    return (
        rule.retirement_tax if investment.retirement_context(db, account) else rule.investment_tax
    )


def sale_order(
    db: DbSQLite,
    rule: ShortfallRule,
    accounts: dict[str, Account],
    holdings: dict[str, Money],
    when: date,
) -> tuple[list[Account], list[Account]]:
    """The accounts to sell from on ``when``, in order, and the retirement accounts that
    hold money but may not be sold from yet. Taxable accounts come before retirement
    accounts, each kind largest first."""
    ordinary: list[Account] = []
    retirement: list[Account] = []
    for handle, held in holdings.items():
        account = accounts.get(handle)
        if account is None or not account.atype.is_investment or held <= 0:
            continue
        (retirement if investment.retirement_context(db, account) else ordinary).append(account)
    for group in (ordinary, retirement):
        group.sort(key=lambda account: (-holdings[account.handle], account.name, account.handle))
    if rule.retirement_from is not None and when >= rule.retirement_from:
        return [*ordinary, *retirement], []
    return ordinary, retirement


def gross_sale(needed: Money, tax: Rate, fraction: int) -> Money:
    """What to sell so that ``needed`` is left after ``tax``, rounded up."""
    gross = Fraction(needed.numerator, needed.denominator) / (1 - Fraction(tax.decimal))
    return Money(-(-gross.numerator * fraction // gross.denominator), fraction)


def largest_payments(
    moves: Iterable[tuple[str, Money]], count: int = 3
) -> tuple[tuple[str, Money], ...]:
    """The descriptions that took the most cash, with how much, largest first."""
    totals: dict[str, Money] = {}
    for description, moved in moves:
        totals[description] = totals.get(description, Money(0)) + moved
    paid = sorted((moved, description) for description, moved in totals.items() if moved < 0)
    return tuple((description, -moved) for moved, description in paid[:count])
