"""Estimates spread over the Plan's periods, and what each period still expects."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from breadsched.gen.engine.activity import CashBridgeKind, PlanMeasure, build_activity_report
from breadsched.gen.engine.category_report import build_category_report
from breadsched.gen.engine.periods import ReportingPeriod
from breadsched.gen.engine.plan_detail import (
    explain_cash_bridge_period,
    explain_category_period,
)
from breadsched.gen.engine.planning import (
    actualize_transaction,
    event_by_key,
    scheduled_events,
)
from breadsched.gen.lib import (
    Account,
    AccountType,
    Money,
    PeriodType,
    Recurrence,
    Scenario,
    ScenarioSchedule,
    ScheduledSplit,
    ScheduledTransaction,
    Split,
    Transaction,
)

YEAR = (date(2027, 1, 1), date(2027, 12, 31))
QUARTER = (date(2027, 1, 1), date(2027, 3, 31))


def schedule(
    db,
    account,
    funding,
    amount,
    *,
    start=date(2027, 1, 1),
    every=3,
    unit=PeriodType.MONTH,
    estimate=True,
    name="Estimate",
    **rule,
):
    item = ScheduledTransaction(
        name=name,
        recurrence=Recurrence(unit, every, start=start, **rule),
        splits=[ScheduledSplit(account, amount), ScheduledSplit(funding, f"-{amount}")],
    )
    item.placeholder = estimate
    with db.transaction("schedule") as txn:
        db.add_scheduled(item, txn)
    return item


def spend(db, book, when, amount, account="groceries", match=None):
    item = Transaction(post_date=when, description="Spent")
    item.add_split(Split(getattr(book, account), Money(amount)))
    item.add_split(
        Split(book.checking, Money(f"-{amount}") if amount[0] != "-" else Money(amount[1:]))
    )
    if match is not None:
        event = event_by_key(db, match)
        assert event is not None
        classes = {a.handle: a.account_class for a in db.iter_accounts()}
        actualize_transaction(item, event, classes.get)
    with db.transaction("spend") as txn:
        db.add_transaction(item, txn)
    return item


def report(db, today, period="month", dates=YEAR, scenario=None):
    return build_category_report(db, *dates, period=period, as_of=today, scenario=scenario)


def row(found, book, account="groceries"):
    return next(item for item in found.categories if item.account == getattr(book, account))


def money(*values):
    return [None if value is None else Money(str(value)) for value in values]


@pytest.fixture
def quarterly(db, book):
    """$300 of groceries every three months, from January."""
    return schedule(db, book.groceries, book.checking, "300")


class TestPlanned:
    def test_an_estimate_is_shared_equally_by_the_periods_it_covers(self, db, book, quarterly):
        today = date(2027, 1, 1)
        assert row(report(db, today), book).planned == money(*[100] * 12)
        assert row(report(db, today, "quarter"), book).planned == money(*[300] * 4)
        assert row(report(db, today, "year"), book).planned == money(1200)

    def test_a_scheduled_payment_stays_on_its_date(self, db, book):
        schedule(db, book.rent, book.checking, "300", estimate=False)
        found = row(report(db, date(2027, 1, 1), dates=QUARTER), book, "rent")
        assert found.planned == money(300, 0, 0)
        assert found.expected == money(300, 0, 0)

    def test_the_shares_are_whole_cents_that_add_to_the_estimate(self, db, book):
        schedule(db, book.groceries, book.checking, "100")
        found = row(report(db, date(2027, 1, 1), dates=QUARTER), book)
        assert found.planned == money("33.34", "33.33", "33.33")

    def test_an_estimate_mid_month_starts_with_the_month_of_its_date(self, db, book):
        schedule(db, book.groceries, book.checking, "300", start=date(2027, 1, 15))
        found = row(report(db, date(2027, 1, 1)), book)
        assert found.planned == money(*[100] * 12)

    def test_a_window_begun_before_the_range_still_shows_its_shares(self, db, book, quarterly):
        found = report(db, date(2027, 2, 1), dates=(date(2027, 2, 1), date(2027, 4, 30)))
        assert row(found, book).planned == money(100, 100, 100)

    def test_one_that_repeats_as_often_as_the_periods_is_left_alone(self, db, book):
        # The last day of each month, moved off weekends: never two months' worth.
        schedule(
            db,
            book.groceries,
            book.checking,
            "80",
            start=date(2027, 1, 31),
            every=1,
            day_of_month=-1,
            weekend_adjust="next",
        )
        found = build_activity_report(db, *YEAR, as_of=date(2027, 1, 1))
        spread = build_activity_report(db, *YEAR, as_of=date(2027, 1, 1), spread=True)
        assert [p.planned_expense for p in spread.periods] == [
            p.planned_expense for p in found.periods
        ]

    def test_a_weekend_adjusted_estimate_keeps_its_own_months(self, db, book):
        # 1 May 2027 is a Saturday, so its cash date is 30 April.
        schedule(
            db,
            book.groceries,
            book.checking,
            "200",
            start=date(2027, 1, 1),
            every=2,
            weekend_adjust="previous",
        )
        found = row(report(db, date(2027, 1, 1)), book)
        assert found.planned == money(*[100] * 12)

    def test_the_last_occurrence_covers_as_long_as_the_others(self, db, book):
        schedule(db, book.groceries, book.checking, "300", count=2)
        found = row(report(db, date(2027, 1, 1)), book)
        assert found.planned == money(*[100] * 6, *[0] * 6)

    def test_an_end_date_ends_the_last_share(self, db, book):
        schedule(db, book.groceries, book.checking, "300", end=date(2027, 5, 20))
        found = row(report(db, date(2027, 1, 1)), book)
        assert found.planned == money(100, 100, 100, 150, 150, *[0] * 7)

    def test_a_one_time_estimate_stays_in_its_month(self, db, book):
        schedule(db, book.groceries, book.checking, "300", unit=PeriodType.ONCE, every=1)
        found = row(report(db, date(2027, 1, 1), dates=QUARTER), book)
        assert found.planned == money(300, 0, 0)

    def test_saving_and_loan_payments_are_not_spread(self, db, book):
        schedule(db, book.brokerage, book.checking, "300")
        found = report(db, date(2027, 1, 1), dates=QUARTER)
        assert found.cash_totals(PlanMeasure.PLANNED) == money(-300, 0, 0)

    def test_an_income_estimate_is_spread(self, db, book):
        item = ScheduledTransaction(
            name="Side work",
            recurrence=Recurrence(PeriodType.MONTH, 3, start=date(2027, 1, 1)),
            splits=[
                ScheduledSplit(book.checking, "600"),
                ScheduledSplit(book.salary, "-600"),
            ],
        )
        item.placeholder = True
        with db.transaction("income") as txn:
            db.add_scheduled(item, txn)
        found = report(db, date(2027, 1, 1), dates=QUARTER)
        assert row(found, book, "salary").planned == money(200, 200, 200)
        assert found.cash_totals(PlanMeasure.PLANNED) == money(200, 200, 200)

    def test_a_scenario_s_own_estimate_is_spread_from_before_the_range(self, db, book, quarterly):
        scenario = Scenario(name="Leaner", start=date(2027, 1, 1), years=1)
        own = ScenarioSchedule.from_scheduled(quarterly)
        own.splits = [
            ScheduledSplit(book.groceries, "150"),
            ScheduledSplit(book.checking, "-150"),
        ]
        scenario.schedule_overrides.append(own)
        found = report(
            db, date(2027, 2, 1), dates=(date(2027, 2, 1), date(2027, 4, 30)), scenario=scenario
        )
        assert row(found, book).planned == money(50, 50, 50)


class TestExpected:
    @pytest.fixture
    def february(self, db, book, quarterly):
        spend(db, book, date(2027, 1, 12), "160")
        spend(db, book, date(2027, 2, 3), "20")
        return report(db, date(2027, 2, 14), dates=QUARTER)

    def test_the_user_guide_s_example(self, february, book):
        found = row(february, book)
        assert found.planned == money(100, 100, 100)
        assert found.actual == money(160, 20, 0)
        assert found.variance == money(60, -80, None)
        assert found.expected == money(160, 70, 70)
        assert found.total(PlanMeasure.EXPECTED) == Money(300)

    def test_the_cash_rows_follow_the_table(self, february):
        assert february.cash_totals(PlanMeasure.PLANNED) == money(-100, -100, -100)
        assert february.cash_totals(PlanMeasure.EXPECTED) == money(-160, -70, -70)
        bridge = {item.kind: item for item in february.cash_bridge}
        assert bridge[CashBridgeKind.EXPENSE].expected == money(-160, -70, -70)

    def test_the_cash_position_counts_what_is_left_of_a_begun_estimate_today(self, february):
        activity = february.activity
        position = february.cash_position
        assert (position.minimum_date, position.closing - position.opening) == (
            date(2027, 2, 14),
            Money(-300),
        )
        assert activity.dated_cash_change == Money(-300)
        assert activity.planned_cash_through_as_of == Money(-300)
        assert activity.unresolved_count == 1

    def test_the_cash_position_does_not_depend_on_the_grouping(self, db, book, quarterly):
        spend(db, book, date(2027, 1, 12), "160")
        found = [
            report(db, date(2027, 2, 14), period=period, dates=QUARTER).cash_position
            for period in ("week", "month", "quarter", "year")
        ]
        # Only the chart's figures for each period follow the grouping.
        assert len({replace(item, period_closes=(), period_lows=()) for item in found}) == 1
        assert {item.period_closes[-1] for item in found} == {found[0].closing}

    def test_the_cash_position_keeps_a_coming_estimate_whole_on_its_date(self, db, book, quarterly):
        position = report(db, date(2027, 1, 20), dates=YEAR).cash_position
        assert (position.minimum_date, position.minimum) == (date(2027, 10, 1), Money(-1200))

    def test_spending_the_whole_estimate_expects_no_more(self, db, book, quarterly):
        spend(db, book, date(2027, 1, 12), "320")
        for today in (date(2027, 1, 20), date(2027, 2, 14)):
            found = row(report(db, today, dates=QUARTER), book)
            assert found.expected == money(320, 0, 0)
            assert found.variance[0] == Money(220)

    def test_what_a_finished_period_did_not_spend_moves_on(self, db, book, quarterly):
        spend(db, book, date(2027, 1, 12), "40")
        during = row(report(db, date(2027, 1, 31), dates=QUARTER), book)
        after = row(report(db, date(2027, 2, 1), dates=QUARTER), book)
        assert during.expected == money(100, 100, 100)
        assert after.expected == money(40, 130, 130)

    def test_a_finished_estimate_expects_nothing(self, db, book, quarterly):
        spend(db, book, date(2027, 1, 12), "40")
        found = row(report(db, date(2027, 4, 1), dates=QUARTER), book)
        assert found.expected == found.actual == money(40, 0, 0)

    def test_a_closed_estimate_expects_nothing(self, db, book, quarterly):
        quarterly.closed_occurrences = [date(2027, 1, 1)]
        with db.transaction("close") as txn:
            db.commit_scheduled(quarterly, txn)
        found = row(report(db, date(2027, 1, 20), dates=QUARTER), book)
        assert found.expected == money(0, 0, 0)

    def test_a_payment_matched_to_a_bill_leaves_the_estimate_alone(self, db, book, quarterly):
        bill = schedule(
            db, book.groceries, book.checking, "50", every=1, estimate=False, name="Box"
        )
        spend(db, book, date(2027, 1, 5), "50", match=bill.occurrence_key(date(2027, 1, 1)))
        found = row(report(db, date(2027, 1, 20), dates=QUARTER), book)
        assert found.planned == money(150, 150, 150)
        assert found.expected == money(150, 150, 150)

    def test_a_due_bill_in_the_ledger_unmatched_is_not_counted_twice(self, db, book):
        schedule(db, book.rent, book.checking, "1000", every=1, estimate=False)
        spend(db, book, date(2027, 1, 2), "1000", "rent")
        found = row(report(db, date(2027, 1, 20), dates=QUARTER), book, "rent")
        assert found.expected == money(1000, 1000, 1000)

    def test_a_partly_paid_bill_expects_the_rest(self, db, book):
        from breadsched.gen.lib.transaction import PlanAllocation

        bill = schedule(db, book.rent, book.checking, "1000", every=1, estimate=False)
        paid = Transaction(post_date=date(2027, 1, 2), description="Half")
        paid.add_split(Split(book.rent, Money(400)))
        paid.add_split(Split(book.checking, Money(-400)))
        paid.splits[0].plan_allocations.append(
            PlanAllocation(
                bill.occurrence_key(date(2027, 1, 1)), Money(400), date(2027, 1, 1), Money(1000)
            )
        )
        with db.transaction("half") as txn:
            db.add_transaction(paid, txn)
        found = row(report(db, date(2027, 1, 20), dates=QUARTER), book, "rent")
        assert found.expected == money(1000, 1000, 1000)

    def test_a_purchase_below_the_category_counts_against_its_parent_s_estimate(self, db, book):
        parent = db.get_account(book.groceries)
        snacks = Account(name="Snacks", atype=AccountType.EXPENSE, parent=parent.handle)
        with db.transaction("child") as txn:
            db.add_account(snacks, txn)
        schedule(db, book.groceries, book.checking, "300")
        item = Transaction(post_date=date(2027, 1, 5), description="Snacks")
        item.add_split(Split(snacks.handle, Money(160)))
        item.add_split(Split(book.checking, Money(-160)))
        with db.transaction("snack") as txn:
            db.add_transaction(item, txn)
        found = report(db, date(2027, 1, 20), dates=QUARTER)
        assert row(found, book).expected == money(160, 70, 70)
        child = next(r for r in found.categories if r.account == snacks.handle)
        assert child.expected == money(160, 0, 0)

    def test_two_estimates_of_a_category_share_its_spending(self, db, book, quarterly):
        schedule(db, book.groceries, book.checking, "50", every=1, name="Monthly")
        spend(db, book, date(2027, 1, 5), "80")
        found = row(report(db, date(2027, 1, 20), dates=QUARTER), book)
        assert found.planned == money(150, 150, 150)
        # The monthly estimate takes 50 of it, the quarterly one the other 30.
        assert found.expected == money(150, 150, 150)

    def test_a_late_purchase_counts_against_the_estimate_it_was_matched_to(
        self, db, book, quarterly
    ):
        spend(db, book, date(2027, 4, 2), "90", match=quarterly.occurrence_key(date(2027, 1, 1)))
        found = row(report(db, date(2027, 4, 10), dates=YEAR), book)
        assert found.expected[3:6] == money(190, 100, 100)
        # The same from a range that does not reach the first estimate.
        later = row(
            report(db, date(2027, 4, 10), dates=(date(2027, 4, 1), date(2027, 6, 30))), book
        )
        assert later.expected == money(190, 100, 100)

    def test_spending_before_the_range_counts(self, db, book, quarterly):
        spend(db, book, date(2027, 1, 12), "160")
        found = report(db, date(2027, 2, 14), dates=(date(2027, 2, 1), date(2027, 3, 31)))
        assert row(found, book).expected == money(70, 70)

    def test_a_refund_leaves_more_to_spend(self, db, book, quarterly):
        spend(db, book, date(2027, 1, 12), "-30")
        found = row(report(db, date(2027, 2, 14), dates=QUARTER), book)
        assert found.expected == money(-30, 165, 165)

    def test_estimates_grouped_whole_expect_the_rest_of_the_period(self, db, book, quarterly):
        spend(db, book, date(2027, 1, 12), "160")
        found = row(report(db, date(2027, 2, 14), "quarter"), book)
        assert found.expected == money(300, 300, 300, 300)


class TestWeeks:
    def test_weeks_run_monday_through_sunday_and_two_weeks_never_move(self):
        week, two = ReportingPeriod.WEEK, ReportingPeriod.BIWEEK
        for period, days in ((week, 7), (two, 14)):
            for when in (date(2027, 1, 1), date(2028, 2, 29), date(1999, 12, 31)):
                number = period.number(when)
                assert period.start(number).weekday() == 0
                assert period.start(number) <= when <= period.end(number)
                assert (period.end(number) - period.start(number)).days == days - 1
        early = build_activity_report_starts(two, date(2027, 1, 1))
        late = build_activity_report_starts(two, date(2027, 1, 20))
        assert set(late[1:]) <= set(early)

    def test_a_monthly_estimate_is_shared_by_the_weeks_of_its_month(self, db, book):
        schedule(db, book.groceries, book.checking, "400", every=1)
        found = report(db, date(2027, 1, 1), "week", (date(2027, 1, 1), date(2027, 2, 28)))
        labels = [p.label for p in found.activity.periods]
        assert labels[:3] == ["Jan 1, 2027", "Jan 4, 2027", "Jan 11, 2027"]
        # 1 January is in the week of 28 December, and 1 February is a Monday.
        assert row(found, book).planned == money(*[80] * 5, *[100] * 4)

    def test_a_week_the_range_cuts_shows_its_days_of_the_share(self, db, book):
        # Weeks of 7 December through 1 February (its next date): 8, the fourth cut by
        # the range to three of its seven days.
        schedule(db, book.groceries, book.checking, "560", start=date(2026, 12, 7), every=2)
        found = report(db, date(2027, 1, 1), "week", (date(2027, 1, 1), date(2027, 1, 31)))
        assert row(found, book).planned == money(30, 70, 70, 70, 70)

    def test_a_scheduled_payment_shows_in_its_week(self, db, book):
        schedule(db, book.rent, book.checking, "900", every=1, estimate=False)
        found = row(
            report(db, date(2027, 1, 1), "biweek", (date(2027, 1, 1), date(2027, 2, 28))),
            book,
            "rent",
        )
        assert sorted(value for value in found.planned if value) == money(900, 900)


def build_activity_report_starts(period, start):
    from breadsched.gen.engine.activity import reporting_periods

    return [first for first, _last, _label in reporting_periods(start, date(2027, 6, 30), period)]


class TestExplanation:
    @pytest.mark.parametrize("period", list(ReportingPeriod))
    def test_every_cell_explains_what_the_table_shows(self, db, book, quarterly, period):
        schedule(db, book.groceries, book.checking, "50", every=1, name="Monthly")
        spend(db, book, date(2027, 1, 12), "160")
        spend(db, book, date(2027, 2, 3), "20", match=quarterly.occurrence_key(date(2027, 1, 1)))
        today = date(2027, 2, 14)
        dates = (date(2027, 1, 1), date(2027, 5, 31))
        found = report(db, today, period, dates)
        category = row(found, book)
        bridge = next(b for b in found.cash_bridge if b.kind is CashBridgeKind.EXPENSE)
        for index, bucket in enumerate(found.activity.periods):
            detail = explain_category_period(
                db, book.groceries, bucket.start, bucket.end, period=period, as_of=today
            )
            assert (detail.planned, detail.actual, detail.variance, detail.expected) == (
                category.planned[index],
                category.actual[index],
                category.variance[index],
                category.expected[index],
            )
            cash = explain_cash_bridge_period(
                db, CashBridgeKind.EXPENSE, bucket.start, bucket.end, period=period, as_of=today
            )
            assert (cash.planned, cash.expected) == (
                bridge.planned[index],
                bridge.expected[index],
            )

    def test_a_share_says_what_it_is_a_part_of(self, db, book, quarterly):
        spend(db, book, date(2027, 1, 12), "160")
        detail = explain_category_period(
            db,
            book.groceries,
            date(2027, 2, 1),
            date(2027, 2, 28),
            period=ReportingPeriod.MONTH,
            as_of=date(2027, 2, 14),
        )
        (planned,) = detail.planned_events
        assert planned.still_expected == Money(70)
        assert planned.explanation[0] == (
            "Estimate of 300.00 for 2027-01-01 through 2027-03-31, spread evenly: "
            "monthly share 2 of 3."
        )


def test_the_projection_keeps_each_estimate_on_its_date(db, book, quarterly):
    dates = [event.planned_date for event in scheduled_events(db, *YEAR)]
    assert dates == [date(2027, month, 1) for month in (1, 4, 7, 10)]
    plain = build_activity_report(db, *YEAR, as_of=date(2027, 1, 1))
    assert [p.planned_expense for p in plain.periods][:3] == money(300, 0, 0)


def test_the_printed_plan_shows_expected_and_says_how_estimates_are_spread(db, book, quarterly):
    from breadsched.plugins.export.html_report import plan_report

    spend(db, book, date(2027, 1, 12), "160")
    built = report(db, date(2027, 2, 14), dates=QUARTER)
    printed = plan_report(built, PlanMeasure.EXPECTED, scenario_name="Base scenario")
    assert "spread evenly over the periods it covers" in printed
    assert "160.00" in printed and "70.00" in printed
