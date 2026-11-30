"""Schedules that sell shares, priced by the scenario rather than set in advance.

A schedule's leg in a security account may use ``price`` (the security's price per
share) and ``shares`` (the shares held): ``10 * price`` sells ten shares, and
``0.1 * shares * price`` a tenth of the holding. Entering an occurrence and the
Plan use the latest quote (the Plan does not grow it); the Projection uses the
scenario's modeled price, which starts at the latest quote and grows at the
account's projected return, and tracks the shares each holding has. A drawdown
stays in money, and the Projection shows the shares it sells.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction

import pytest

from breadsched.gen.engine import planning, projection
from breadsched.gen.engine import schedule as schedule_engine
from breadsched.gen.lib import (
    Account,
    AccountType,
    Assumptions,
    Commodity,
    CommodityPrice,
    Drawdown,
    Money,
    PeriodType,
    Recurrence,
    Scenario,
    ScheduledSplit,
    ScheduledTransaction,
    Split,
    Transaction,
)
from breadsched.gen.services import SaveSchedule, save_schedule

START = date(2026, 1, 1)


@pytest.fixture
def fund(db, book):
    """An IRA holding 100 shares of a fund quoted at 150, and 1,000 in checking."""
    usd = db.get_commodity_by_mnemonic("USD")
    commodity = Commodity(namespace="FUND", mnemonic="IDX", fullname="Index fund", fraction=1000)
    with db.transaction("Fund") as txn:
        db.add_commodity(commodity, txn)
        ira = Account(
            name="IRA", atype=AccountType.RETIREMENT, parent=book.assets, commodity=commodity.handle
        )
        db.add_account(ira, txn)
        bought = Transaction(post_date=date(2025, 12, 1), description="Buy")
        bought.add_split(Split(ira.handle, Money("15000"), quantity=Money("100")))
        bought.add_split(Split(book.opening, Money("-15000")))
        db.add_transaction(bought, txn)
        db.add_transaction(
            Transaction.simple(date(2025, 12, 1), "Opening", book.checking, book.opening, "1000"),
            txn,
        )
        db.add_price(
            CommodityPrice(
                commodity=commodity.handle,
                currency=usd.handle,
                quote_date=date(2025, 12, 1),
                value=Money("150"),
                source="breadsched",
            ),
            txn,
        )
    book.ira = ira.handle
    return book


def _sell(db, book, formula: str, *, start=date(2026, 1, 15)) -> ScheduledTransaction:
    schedule = ScheduledTransaction(
        name="Sell shares",
        recurrence=Recurrence(PeriodType.MONTH, start=start),
        splits=[
            ScheduledSplit(book.checking, formula=formula),
            ScheduledSplit(
                book.ira,
                formula=formula,
                direction=-1,
                investment_activity="retirement_distribution",
            ),
        ],
    )
    schedule.placeholder = True
    saved = save_schedule(db, SaveSchedule(schedule))
    assert saved.ok, saved.errors
    return db.get_scheduled(schedule.handle)


def _scenario(db, rate="0.12", *drawdowns) -> Scenario:
    scenario = Scenario(
        name="Retire",
        start=START,
        years=1,
        assumptions=Assumptions(
            income_growth="0",
            expense_inflation="0",
            investment_return=rate,
            cash_interest="0",
            liability_interest="0",
        ),
    )
    scenario.drawdowns = list(drawdowns)
    with db.transaction("Scenario") as txn:
        db.add_scenario(scenario, txn)
    return db.get_scenario(scenario.handle)


def _ira(detail, handle):
    return next(item for item in detail.holdings if item.handle == handle)


class TestPlanAndEntering:
    def test_the_plan_sells_at_the_latest_quote_without_growth(self, db, fund):
        _sell(db, fund, "10 * price")
        events = [
            event
            for event in planning.scheduled_events(db, date(2026, 1, 1), date(2026, 3, 31))
            if event.description == "Sell shares"
        ]
        assert [event.expected_amount for event in events] == [Money("1500")] * 3

    def test_shares_sells_a_share_of_the_holding(self, db, fund):
        _sell(db, fund, "0.1 * shares * price")
        (first,) = [
            event
            for event in planning.scheduled_events(db, date(2026, 1, 1), date(2026, 1, 31))
            if event.description == "Sell shares"
        ]
        assert first.expected_amount == Money("1500")

    def test_entering_sells_the_shares_at_that_days_quote(self, db, fund):
        schedule = _sell(db, fund, "10 * price", start=date(2025, 12, 15))
        schedule.placeholder = False
        entered = schedule_engine.entered_transaction(db, schedule, date(2025, 12, 15))
        ira = next(split for split in entered.splits if split.account == fund.ira)
        assert (ira.value, ira.quantity) == (Money("-1500"), Money("-10"))

    def test_a_schedule_naming_price_needs_one_security_leg(self, db, fund):
        bad = ScheduledTransaction(
            name="No security",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 15)),
            splits=[
                ScheduledSplit(fund.checking, formula="10 * price"),
                ScheduledSplit(fund.savings, formula="10 * price", direction=-1),
            ],
        )
        refused = save_schedule(db, SaveSchedule(bad))
        assert not refused.ok
        assert "schedule.price.account" in {error.code for error in refused.errors}
        assert db.get_scheduled(bad.handle) is None


class TestProjection:
    def test_the_projection_sells_shares_at_the_modeled_price(self, db, fund):
        _sell(db, fund, "10 * price")
        result = projection.project(db, _scenario(db), today=START)
        sold = [
            sum(
                (
                    split.amount
                    for event in row.ledger.events
                    if event.description == "Sell shares"
                    for split in event.expected_splits
                    if split.account == fund.checking
                ),
                Money(0),
            )
            for row in result.rows
        ]
        # Ten shares a month, at a price that grows with the 12% return, until the
        # hundred shares are sold: a sale takes no more than the holding has.
        assert sold[0] > Money("1500")
        assert all(later > earlier for earlier, later in zip(sold[:10], sold[1:10], strict=False))
        assert sold[10:] == [Money(0), Money(0)]
        for index, expected_shares in ((0, "90"), (5, "40")):
            detail = projection.explain_month(db, result, index)
            ira = _ira(detail, fund.ira)
            assert ira.shares == Money(expected_shares)
            assert ira.shares_moved == Money("-10")

            def exact(money):
                return Fraction(money.numerator, money.denominator)

            value = exact(ira.shares) * exact(ira.price)
            assert abs(value - exact(ira.closing)) < Fraction(5, 100)
        assert _ira(projection.explain_month(db, result, 0), fund.ira).price > Money("150")

    def test_the_modeled_price_stays_a_bounded_number_over_a_long_projection(self, db, fund):
        """The price is rounded as each step grows it, as values are, so it stays a
        short number: unrounded, its digits grew every step and each year of a long
        projection took longer than the last."""
        scenario = _scenario(db)
        scenario.years = 30
        result = projection.project(db, scenario, today=START)
        price = result.rows[-1].ledger.closing_prices[fund.ira]
        assert price.denominator <= 100_000_000
        # About 150 x 1.12^30 by then, the 12% return compounding for 30 years.
        assert Money("4400") < price < Money("4600")

    def test_without_growth_the_modeled_price_stays_at_the_quote(self, db, fund):
        _sell(db, fund, "10 * price")
        result = projection.project(db, _scenario(db, "0"), today=START)
        detail = projection.explain_month(db, result, 2)
        assert _ira(detail, fund.ira).price == Money("150")
        assert _ira(detail, fund.ira).shares == Money("70")

    def test_a_drawdown_stays_in_money_and_shows_the_shares_it_sells(self, db, fund):
        rule = Drawdown(fund.ira, fund.checking, date(2026, 1, 15), annual_amount=Money("18000"))
        rule.escalate = False
        result = projection.project(db, _scenario(db, "0", rule), today=START)
        detail = projection.explain_month(db, result, 0)
        ira = _ira(detail, fund.ira)
        assert ira.closing == Money("13500")
        assert ira.shares_moved == Money("-10") and ira.shares == Money("90")
        assert ira.price == Money("150")


class TestPresentation:
    def test_the_browser_month_detail_carries_the_shares_at_the_modeled_price(self, db, fund):
        from breadsched.api.local import LocalBookServer
        from breadsched.web.projection_resource import projection_month_report

        _sell(db, fund, "10 * price")
        scenario = _scenario(db, "0")
        # The book server projects as of the real today; that year must be ahead.
        scenario.start = date.today().replace(day=1)
        report = projection_month_report(LocalBookServer(db), scenario, 0)
        (ira,) = [row for row in report["holdings"]["accounts"] if row["handle"] == fund.ira]
        assert ira["shares"] == Money("90") and ira["price"] == Money("150")
        assert ira["shares_moved"] == Money("-10")
        assert ira["shares_text"] == "90 shares at 150.00; sold 10"
