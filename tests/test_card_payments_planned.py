"""Plan and Projection pay the cards BreadSched pays from their payment settings.

Field report: in the Plan, spending charged to a card never left cash (the
remainder row added it back, making a negative budget look positive), and in the
Projection the card's debt grew without end. Neither counted the payments the
Dashboard expects from a card's payment day and payment account.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from breadsched.gen.engine import category_report, projection
from breadsched.gen.engine.activity import CashBridgeKind, PlanMeasure
from breadsched.gen.lib import (
    Assumptions,
    Money,
    PeriodType,
    Recurrence,
    Scenario,
    ScheduledSplit,
    ScheduledTransaction,
    Transaction,
)


def _flat() -> Assumptions:
    return Assumptions(
        income_growth="0",
        expense_inflation="0",
        investment_return="0",
        cash_interest="0",
        liability_interest="0",
    )


@pytest.fixture
def card_book(db, book):
    """5,000 in checking, groceries of 100 charged to the card on the 5th of each
    month, and the card paid in full from checking on the 20th."""
    card = db.get_account(book.card)
    card.card.payment_day = 20
    card.card.payment_account = book.checking
    card.card.pays_in_full = True
    groceries = ScheduledTransaction(
        name="Groceries on the card",
        recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 5)),
        splits=[
            ScheduledSplit(book.groceries, Money("100")),
            ScheduledSplit(book.card, Money("-100")),
        ],
    )
    with db.transaction("card book") as txn:
        db.commit_account(card, txn)
        db.add_transaction(
            Transaction.simple(date(2025, 12, 1), "Open", book.checking, book.opening, "5000"),
            txn,
        )
        db.add_scheduled(groceries, txn)
    return card


#: The day the projections in this file are made: their year is still to come.
TODAY = date(2026, 1, 1)


def _scenario() -> Scenario:
    return Scenario(name="Cards", start=date(2026, 1, 1), years=1, assumptions=_flat())


def test_the_projection_pays_a_card_in_full_instead_of_growing_its_debt(db, book, card_book):
    # The card's 18.99% rate stays: paid within the grace period, it accrues none.
    result = projection.project(db, _scenario(), today=TODAY)
    last = result.rows[-1]
    # Each month's 100 is paid on the 20th: the card owes nothing at the year's end.
    assert last.ledger.closing_liabilities.get(book.card, Money(0)) == Money(0)
    assert last.cash_close == Money("3800")  # 5,000 less twelve months of 100
    assert sum((row.debt_payments for row in result.rows), Money(0)) == Money("1200")
    assert sum((row.interest_charged for row in result.rows), Money(0)) == Money(0)


def test_a_card_carrying_a_balance_pays_its_usual_payment(db, book, card_book):
    card_book.card.pays_in_full = False
    card_book.card.usual_payment = Money("60")
    # Without its 18.99% interest, to see the payments alone (a carried balance
    # does accrue interest; a card paid in full does not).
    card_book.liability.annual_interest = Decimal("0")
    with db.transaction("carry") as txn:
        db.commit_account(card_book, txn)
    result = projection.project(db, _scenario(), today=TODAY)
    owed = result.rows[-1].ledger.closing_liabilities[book.card]
    assert owed == Money("480")  # 100 charged and 60 paid, twelve times
    assert result.rows[-1].cash_close == Money("4280")


def test_a_card_paid_by_its_own_schedule_is_not_paid_twice(db, book, card_book):
    payment = ScheduledTransaction(
        name="Card payment",
        recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 20)),
        splits=[
            ScheduledSplit(book.card, Money("100")),
            ScheduledSplit(book.checking, Money("-100")),
        ],
    )
    with db.transaction("payment schedule") as txn:
        db.add_scheduled(payment, txn)
    result = projection.project(db, _scenario(), today=TODAY)
    assert result.rows[-1].cash_close == Money("3800")
    assert sum((row.debt_payments for row in result.rows), Money(0)) == Money("1200")


def test_the_plan_takes_card_spending_out_of_cash_when_the_card_is_paid(db, book, card_book):
    report = category_report.build_category_report(
        db, date(2026, 1, 1), date(2026, 3, 31), as_of=date(2025, 12, 31)
    )
    bridge = {row.kind: row for row in report.cash_bridge}
    planned = report.cash_bridge_totals(PlanMeasure.PLANNED)
    # Each month's groceries leave cash on the 20th, when the card is paid.
    assert planned == [Money("-100")] * 3
    assert bridge[CashBridgeKind.EXPENSE].planned == [Money("-100")] * 3
    # The card's charges and its payments have rows of their own, and nothing is
    # left over in Other cash timing.
    assert bridge[CashBridgeKind.CARD_CHARGES].planned == [Money("100")] * 3
    assert bridge[CashBridgeKind.CARD_PAYMENTS].planned == [Money("-100")] * 3
    assert CashBridgeKind.OTHER not in bridge
    assert bridge[CashBridgeKind.CARD_CHARGES].name == "Charged to cards (paid later)"
    # So the remainder no longer adds the card spending back.
    other = sum(
        (
            sum(row.planned, Money(0))
            for kind, row in bridge.items()
            if kind not in (CashBridgeKind.INCOME, CashBridgeKind.EXPENSE)
        ),
        Money(0),
    )
    assert other == Money(0)


def test_a_transfer_to_another_account_has_its_own_row(db, book):
    """Money moved to a non-cash account with no planning purpose is a transfer,
    not hidden in Other cash timing."""
    from breadsched.gen.lib import Account, AccountType

    reserve = Account(name="House fund", atype=AccountType.ASSET, parent=book.assets)
    move = ScheduledTransaction(
        name="Into the house fund",
        recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 10)),
        splits=[
            ScheduledSplit(reserve.handle, Money("250")),
            ScheduledSplit(book.checking, Money("-250")),
        ],
    )
    with db.transaction("transfer") as txn:
        db.add_account(reserve, txn)
        db.add_scheduled(move, txn)
    report = category_report.build_category_report(
        db, date(2026, 1, 1), date(2026, 2, 28), as_of=date(2025, 12, 31)
    )
    bridge = {row.kind: row for row in report.cash_bridge}
    assert bridge[CashBridgeKind.TRANSFERS].planned == [Money("-250")] * 2
    assert CashBridgeKind.OTHER not in bridge
