"""A projection that starts in the past counts what was recorded since.

The desktop Base scenario starts on 1 January, so its opening balances are those
of the year before. A transaction recorded since then that no schedule or plan
occurrence covers, such as paying off a loan, still moved money: the projection
counts it on its date, so an account reaches its ledger balance by today and is
projected from there. A recorded transaction that a plan occurrence already
counts is not counted twice.
"""

from __future__ import annotations

from datetime import date

from breadsched.gen.engine import projection
from breadsched.gen.lib import (
    Account,
    AccountType,
    Assumptions,
    Money,
    PeriodType,
    Recurrence,
    Scenario,
    ScheduledSplit,
    ScheduledTransaction,
    Transaction,
)

FLAT = Assumptions(
    income_growth="0",
    expense_inflation="0",
    investment_return="0",
    cash_interest="0",
    liability_interest="0",
)


def _loan(db, book):
    with db.transaction("Loan") as txn:
        loan = Account(name="Car loan", atype=AccountType.LIABILITY, parent=book.liabilities)
        db.add_account(loan, txn)
        db.add_transaction(
            Transaction.simple(date(2025, 6, 1), "Opening", book.checking, book.opening, "9000"),
            txn,
        )
        db.add_transaction(
            Transaction.simple(date(2025, 6, 1), "Loan", book.opening, loan.handle, "4000"), txn
        )
    return loan


def _month(result, year, month):
    return next(row for row in result.rows if (row.month.year, row.month.month) == (year, month))


def test_a_payoff_recorded_after_the_start_reaches_the_projection(db, book):
    loan = _loan(db, book)
    with db.transaction("Payoff") as txn:
        db.add_transaction(
            Transaction.simple(date(2026, 3, 10), "Payoff", loan.handle, book.checking, "4000"),
            txn,
        )
    scenario = Scenario(name="Year", start=date(2026, 1, 1), years=1, assumptions=FLAT)
    result = projection.project(db, scenario)

    february = _month(result, 2026, 2)
    assert february.ledger.closing_liabilities[loan.handle] == Money("4000")
    march = _month(result, 2026, 3)
    assert march.ledger.closing_liabilities.get(loan.handle, Money(0)) == Money(0)
    assert march.cash_close == Money("5000")
    december = _month(result, 2026, 12)
    assert december.ledger.closing_liabilities.get(loan.handle, Money(0)) == Money(0)
    assert december.cash_close == Money("5000")


def test_a_recorded_occurrence_of_a_schedule_counts_once(db, book):
    """A posted occurrence is the schedule's actual: counted as that occurrence,
    not again as a recorded transaction."""
    with db.transaction("Cash") as txn:
        db.add_transaction(
            Transaction.simple(date(2025, 12, 1), "Opening", book.checking, book.opening, "3000"),
            txn,
        )
        rent = ScheduledTransaction(
            name="Rent",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 5)),
            splits=[
                ScheduledSplit(book.rent, Money("1000")),
                ScheduledSplit(book.checking, Money("-1000")),
            ],
        )
        db.add_scheduled(rent, txn)
        posted = rent.instantiate(date(2026, 1, 5))
        db.add_transaction(posted, txn)
        rent.last_posted = date(2026, 1, 5)
        db.commit_scheduled(rent, txn)
    scenario = Scenario(name="Year", start=date(2026, 1, 1), years=1, assumptions=FLAT)
    result = projection.project(db, scenario)
    assert _month(result, 2026, 1).cash_close == Money("2000")
    assert _month(result, 2026, 2).cash_close == Money("1000")


def test_a_transaction_entered_ahead_counts_on_its_date_and_history_once(db, book):
    """A payment already entered for a later date counts on that date; what was
    recorded before the start is in the opening balance, not counted again."""
    loan = _loan(db, book)
    with db.transaction("Ahead") as txn:
        db.add_transaction(
            Transaction.simple(date(2026, 9, 1), "Ahead", loan.handle, book.checking, "1000"),
            txn,
        )
    scenario = Scenario(name="Year", start=date(2026, 1, 1), years=1, assumptions=FLAT)
    result = projection.project(db, scenario)
    assert _month(result, 2026, 1).ledger.opening_liabilities[loan.handle] == Money("4000")
    assert _month(result, 2026, 8).ledger.closing_liabilities[loan.handle] == Money("4000")
    assert _month(result, 2026, 9).ledger.closing_liabilities[loan.handle] == Money("3000")
