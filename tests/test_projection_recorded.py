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
    ShortfallRule,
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


class TestPlanAndProjectionCountTheSame:
    """The Plan is the Projection's own run with no growth, inflation, interest, or
    return (``projection.plan_timeline``): both count the same occurrences, card
    payments, and drawdowns."""

    def test_a_drawdown_shows_in_the_plan(self, db, book):
        from breadsched.gen.engine.activity import ReportingPeriod, build_activity_report
        from breadsched.gen.lib import Drawdown

        with db.transaction("Savings") as txn:
            db.add_transaction(
                Transaction.simple(
                    date(2025, 12, 1), "Open", book.brokerage, book.opening, "120000"
                ),
                txn,
            )
        rule = Drawdown(
            book.brokerage, book.checking, date(2027, 1, 15), annual_amount=Money("24000")
        )
        rule.escalate = False
        scenario = Scenario(name="Retire", start=date(2027, 1, 1), years=1, assumptions=FLAT)
        scenario.drawdowns = [rule]
        with db.transaction("Scenario") as txn:
            db.add_scenario(scenario, txn)
        report = build_activity_report(
            db,
            date(2027, 1, 1),
            date(2027, 3, 31),
            period=ReportingPeriod.MONTH,
            scenario=db.get_scenario(scenario.handle),
            as_of=date(2026, 12, 1),
        )
        assert [period.planned_cash_change for period in report.periods] == [Money("2000")] * 3

    def test_future_months_move_cash_alike_in_both(self, db, book):
        from breadsched.gen.engine.activity import ReportingPeriod, build_activity_report

        with db.transaction("Card") as txn:
            card = db.get_account(book.card)
            card.card.payment_day = 20
            card.card.payment_account = book.checking
            card.card.pays_in_full = True
            db.commit_account(card, txn)
            for name, account, amount, day in (
                ("Groceries", book.card, "300", 3),
                ("Rent", book.checking, "1200", 1),
            ):
                category = book.groceries if name == "Groceries" else book.rent
                estimate = ScheduledTransaction(
                    name=name,
                    recurrence=Recurrence(PeriodType.MONTH, start=date(2027, 1, day)),
                    splits=[
                        ScheduledSplit(category, Money(amount)),
                        ScheduledSplit(account, -Money(amount)),
                    ],
                )
                estimate.placeholder = True
                db.add_scheduled(estimate, txn)
        scenario = Scenario(name="Year", start=date(2027, 1, 1), years=1, assumptions=FLAT)
        scenario.assumptions = Assumptions.from_dict(FLAT.serialize())
        # The Plan shows a shortfall; so does a projection that does not cover it.
        scenario.assumptions.shortfall = ShortfallRule(enabled=False)
        result = projection.project(db, scenario, today=date(2026, 12, 1))
        report = build_activity_report(
            db,
            date(2027, 1, 1),
            date(2027, 6, 30),
            period=ReportingPeriod.MONTH,
            as_of=date(2026, 12, 1),
        )
        projected = [row.cash_close - row.cash_open for row in result.rows[:6]]
        assert [period.planned_cash_change for period in report.periods] == projected
        assert projected == [Money("-1500")] * 6


class TestReturnsOnlyGrowWhatIsHeld:
    def test_a_higher_return_never_lowers_investments_or_net_worth(self, db, book):
        """An investment account below zero (a withdrawal entered the wrong way, or
        shares sold that were never recorded as bought) earns no return: compounded,
        it fell faster the higher the return, so a higher return lowered net worth.
        The projection says which account it left alone."""
        with db.transaction("Accounts") as txn:
            db.add_transaction(
                Transaction.simple(
                    date(2025, 12, 1), "Open", book.brokerage, book.opening, "10000"
                ),
                txn,
            )
            overdrawn = Account(name="IRA", atype=AccountType.RETIREMENT, parent=book.assets)
            db.add_account(overdrawn, txn)
            db.add_transaction(
                Transaction.simple(
                    date(2025, 12, 1), "Wrong way", book.checking, overdrawn.handle, "50000"
                ),
                txn,
            )
            brokerage = db.get_account(book.brokerage)
            brokerage.investment.annual_return = 0
            db.commit_account(brokerage, txn)

        def ending(rate):
            assumptions = Assumptions(
                income_growth="0",
                expense_inflation="0",
                investment_return=rate,
                cash_interest="0",
                liability_interest="0",
            )
            scenario = Scenario(name="R", start=date(2026, 1, 1), years=5, assumptions=assumptions)
            result = projection.project(db, scenario, today=date(2026, 1, 1))
            last = result.rows[-1]
            return last.holdings, last.cash_close + last.holdings - last.liabilities, result

        low_holdings, low_worth, _ = ending("0.02")
        high_holdings, high_worth, result = ending("0.10")
        assert high_holdings >= low_holdings
        assert high_worth >= low_worth
        assert result.rows[-1].ledger.closing_holdings[overdrawn.handle] == Money("-50000")
        assert any("IRA" in warning and "below zero" in warning for warning in result.warnings)


class TestWithdrawalsStopWhenAnInvestmentIsEmpty:
    """A planned withdrawal cannot take money an investment account no longer has:
    the one that empties it takes what is left, later ones move nothing, and what
    reaches cash shrinks with them. Recorded transactions count as entered."""

    @staticmethod
    def _no_return(db, book, txn):
        brokerage = db.get_account(book.brokerage)
        brokerage.investment.annual_return = 0
        db.commit_account(brokerage, txn)

    def _sell(self, db, book, amount="600"):
        with db.transaction("Savings and sales") as txn:
            self._no_return(db, book, txn)
            db.add_transaction(
                Transaction.simple(date(2025, 12, 1), "Open", book.brokerage, book.opening, "1000"),
                txn,
            )
            sale = ScheduledTransaction(
                name="Sell",
                recurrence=Recurrence(PeriodType.MONTH, start=date(2027, 1, 10)),
                splits=[
                    ScheduledSplit(book.checking, Money(amount)),
                    ScheduledSplit(book.brokerage, -Money(amount)),
                ],
            )
            sale.placeholder = True
            db.add_scheduled(sale, txn)
        return Scenario(name="Sell", start=date(2027, 1, 1), years=1, assumptions=FLAT)

    def test_the_projection_never_draws_an_investment_below_zero(self, db, book):
        scenario = self._sell(db, book)
        result = projection.project(db, scenario, today=date(2026, 12, 1))
        held = [row.ledger.closing_holdings[book.brokerage] for row in result.rows[:4]]
        assert held == [Money("400"), Money("0"), Money("0"), Money("0")]
        cash_in = [row.cash_close - row.cash_open for row in result.rows[:4]]
        assert cash_in == [Money("600"), Money("400"), Money("0"), Money("0")]
        assert not any("below zero" in warning for warning in result.warnings)
        (warning,) = [item for item in result.warnings if "runs out" in item]
        assert "Brokerage" in warning and "2027-02-10" in warning
        assert result.depletions == [("Brokerage", date(2027, 2, 10))]

    def test_the_plan_shows_what_the_withdrawals_can_take(self, db, book):
        from breadsched.gen.engine import planning

        scenario = self._sell(db, book)
        events = [
            event
            for event in planning.plan_events(
                db, scenario, date(2027, 1, 1), date(2027, 4, 30), today=date(2026, 12, 1)
            )
            if event.description == "Sell"
        ]
        assert [event.expected_amount for event in events] == [
            Money("600"),
            Money("400"),
            Money("0"),
            Money("0"),
        ]

    def test_a_recorded_withdrawal_counts_as_entered(self, db, book):
        with db.transaction("Savings and sale") as txn:
            self._no_return(db, book, txn)
            db.add_transaction(
                Transaction.simple(date(2025, 12, 1), "Open", book.brokerage, book.opening, "1000"),
                txn,
            )
            db.add_transaction(
                Transaction.simple(date(2026, 3, 1), "Sold", book.checking, book.brokerage, "1500"),
                txn,
            )
        scenario = Scenario(name="Year", start=date(2026, 1, 1), years=1, assumptions=FLAT)
        result = projection.project(db, scenario, today=date(2026, 6, 1))
        assert _month(result, 2026, 3).ledger.closing_holdings[book.brokerage] == Money("-500")
