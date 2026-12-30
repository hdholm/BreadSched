"""Payments matched to a savings goal spend what it set aside."""

from __future__ import annotations

from contextlib import closing
from datetime import date
from types import SimpleNamespace

import pytest

from breadsched.gen.engine import dashboard, savings_goals
from breadsched.gen.engine.activity import PlanMeasure, build_activity_report
from breadsched.gen.engine.budget_jars import JarKind, budget_jars
from breadsched.gen.engine.category_report import build_category_report
from breadsched.gen.engine.goal_projection import project_goals
from breadsched.gen.engine.goal_spending import goal_payments
from breadsched.gen.engine.periods import ReportingPeriod
from breadsched.gen.engine.plan_detail import explain_category_period
from breadsched.gen.engine.planning import goal_purchase_events
from breadsched.gen.lib import (
    Account,
    AccountType,
    GoalAllocation,
    Money,
    PeriodType,
    Recurrence,
    SavingsGoal,
    Scenario,
    ScheduledSplit,
    ScheduledTransaction,
    Split,
    Transaction,
)
from breadsched.gen.lib.savings_goal import goal_key
from breadsched.gen.lib.scenario import GoalOverride
from breadsched.gen.lib.transaction import PlanningResolution
from breadsched.gen.services.plan_matching import (
    AllocateSplit,
    allocate,
    occurrence_matching,
    transaction_matching,
)
from breadsched.gen.services.savings_goals import (
    SaveSavingsGoal,
    close_savings_goal,
    delete_savings_goal,
    query_savings_goals,
    save_savings_goal,
)

TODAY = date(2026, 6, 15)


@pytest.fixture
def home(db, book):
    """A $6,000 roof goal, its target date just past, and an account for roof repairs."""
    parent = db.get_account(book.groceries).parent
    with db.transaction("home") as txn:
        roof = Account(name="Roof repair", atype=AccountType.EXPENSE, parent=parent)
        db.add_account(roof, txn)
        car = Account(
            name="Car", atype=AccountType.ASSET, parent=db.get_account(book.checking).parent
        )
        db.add_account(car, txn)
        goal = SavingsGoal(
            "Roof",
            book.savings,
            Money(6000),
            date(2026, 6, 1),
            date(2026, 1, 1),
            purchase_account=roof.handle,
        )
        db.add_savings_goal(goal, txn)
    return SimpleNamespace(goal=goal, roof=roof.handle, car=car.handle)


def pay(db, account, funding, amount, when):
    item = Transaction.simple(when, "Roofer", account, funding, amount)
    with db.transaction("pay") as txn:
        db.add_transaction(item, txn)
    return item


def match(db, goal, transaction, amount=None, leg=0):
    return allocate(
        db,
        AllocateSplit(
            transaction.handle, transaction.splits[leg].handle, goal_key(goal.handle), amount
        ),
    )


def spend(db, book, home, amount, when, funding=None):
    item = pay(db, home.roof, funding or book.checking, amount, when)
    result = match(db, home.goal, item)
    assert result.ok, result.errors
    return item


def progress(db, home, as_of=TODAY):
    return savings_goals.goal_progress(db, db.get_savings_goal(home.goal.handle), as_of)


class TestThePlansCash:
    def test_a_payment_from_a_goal_leaves_cash_once(self, db, book, home):
        """One already made is in today's cash; one dated later still has to leave it."""
        spend(db, book, home, "2000", date(2026, 6, 5))
        spend(db, book, home, "4500", date(2026, 6, 25))
        position = build_category_report(
            db, date(2026, 6, 1), date(2026, 6, 30), as_of=TODAY
        ).cash_position
        assert position.closing - position.opening == Money(-6500)
        assert position.minimum_date == date(2026, 6, 25)


class TestTheJar:
    def test_payments_draw_what_was_saved(self, db, book, home):
        """The guide's example: 6,000 saved, 2,000 and 3,600 paid, 400 left to release."""
        assert progress(db, home).set_aside == Money(6000)
        spend(db, book, home, "2000", date(2026, 6, 5))
        now = progress(db, home)
        assert (now.set_aside, now.remaining, now.spent) == (Money(4000), Money(0), Money(2000))
        assert (now.status, now.payments) == ("reached", 1)
        spend(db, book, home, "3600", date(2026, 6, 10))
        assert progress(db, home).set_aside == Money(400)
        assert close_savings_goal(db, home.goal.handle, TODAY).ok
        assert progress(db, home).set_aside == Money(0)

    def test_available_does_not_move_when_a_goal_pays(self, db, book, home):
        def available():
            return dashboard.build(db, as_of=TODAY).available

        pay(db, book.checking, book.salary, "9000", date(2026, 5, 1))
        before = available()
        item = pay(db, home.roof, book.checking, "2000", date(2026, 6, 5))
        assert available() == before - Money(2000)  # paid, but still held for the roof
        assert match(db, home.goal, item).ok
        assert available() == before

    def test_paying_before_it_is_saved_leaves_less_to_save(self, db, book, home):
        """1,000 saved and a 2,500 deposit: the jar empties, 1,500 comes from other
        money, and 3,500 is still to save, so the total stays 6,000."""
        home.goal.target_date = date(2026, 12, 31)
        home.goal.allocations = [GoalAllocation(date(2026, 1, 1), Money(1000))]
        with db.transaction("goal") as txn:
            db.commit_savings_goal(home.goal, txn)
            schedule = ScheduledTransaction(
                name="Pay",
                recurrence=Recurrence(PeriodType.ONCE, start=date(2026, 7, 1)),
                splits=[ScheduledSplit(book.checking, 5000), ScheduledSplit(book.salary, -5000)],
            )
            db.add_scheduled(schedule, txn)
        spend(db, book, home, "2500", date(2026, 3, 1))
        now = progress(db, home)
        assert (now.set_aside, now.remaining) == (Money(0), Money(3500))
        assert (now.advanced, now.allocated) == (Money(1500), Money(1000))
        at_target = progress(db, home, date(2026, 12, 31))
        assert (at_target.set_aside, at_target.spent) == (Money(3500), Money(2500))

    def test_going_over_the_target_and_a_refund(self, db, book, home):
        spend(db, book, home, "6500", date(2026, 6, 5))
        now = progress(db, home)
        assert (now.set_aside, now.over, now.status) == (Money(0), Money(500), "spent")
        spend(db, book, home, "-1200", date(2026, 6, 8))
        now = progress(db, home)
        assert (now.set_aside, now.spent, now.over) == (Money(700), Money(5300), Money(0))

    def test_what_was_spent_is_dated(self, db, book, home):
        spend(db, book, home, "2000", date(2026, 6, 5))
        assert progress(db, home, date(2026, 6, 4)).set_aside == Money(6000)
        assert progress(db, home, date(2026, 6, 5)).set_aside == Money(4000)


class TestMatching:
    def test_a_goal_is_offered_for_its_account_first_and_named_as_a_goal(self, db, book, home):
        with db.transaction("other") as txn:
            db.add_savings_goal(
                SavingsGoal("Car", book.savings, Money(9), date(2026, 3, 1), date(2026, 1, 1)), txn
            )
        item = pay(db, home.roof, book.checking, "2000", date(2026, 6, 5))
        view = transaction_matching(db, item.handle).value
        (leg,) = view.legs
        assert [(offer.description, offer.goal) for offer in leg.candidates] == [
            ("Roof", True),
            ("Car", True),
        ]
        assert leg.candidates[0].reasons and not leg.candidates[1].reasons
        after = match(db, home.goal, item).value
        assert after.resolution is PlanningResolution.MATCHED
        assert after.legs[0].unallocated == Money(0)

    def test_from_the_goal_its_accounts_payments_are_offered(self, db, book, home):
        item = pay(db, home.roof, book.checking, "2000", date(2026, 6, 5))
        view = occurrence_matching(db, goal_key(home.goal.handle)).value
        assert [row.transaction for row in view.candidates] == [item.handle]
        assert (view.expected, view.applied, view.jar) == (Money(6000), Money(0), Money(6000))
        match(db, home.goal, item)
        view = occurrence_matching(db, goal_key(home.goal.handle)).value
        assert view.applied == Money(2000) and view.jar == Money(4000)
        assert view.candidates[0].allocated == Money(2000)

    def test_moving_money_spends_nothing(self, db, book, home):
        """A transfer out of savings, or a card payment, would draw the goal twice."""
        transfer = pay(db, book.checking, book.savings, "2000", date(2026, 6, 5))
        for leg in (0, 1):
            result = match(db, home.goal, transfer, leg=leg)
            assert [e.code for e in result.errors] == ["matching.goal.not_spending"]
        card = pay(db, book.card, book.checking, "300", date(2026, 6, 6))
        assert not match(db, home.goal, card).ok
        assert not goal_payments(db)

    def test_an_asset_can_be_what_the_goal_buys(self, db, book, home):
        """A car bought with a registration fee: both legs can be matched."""
        item = Transaction(post_date=date(2026, 6, 5), description="Dealer")
        for account, amount in ((book.utilities, 200), (home.car, 3000), (book.checking, -3200)):
            item.add_split(Split(account, Money(amount)))
        with db.transaction("car") as txn:
            db.add_transaction(item, txn)
        view = transaction_matching(db, item.handle).value
        assert [leg.amount for leg in view.legs] == [Money(200), Money(3000)]
        assert match(db, home.goal, item, leg=1).ok
        assert progress(db, home).set_aside == Money(3000)

    def test_one_payment_split_between_a_goal_and_the_rest(self, db, book, home):
        item = pay(db, home.roof, book.checking, "2000", date(2026, 6, 5))
        view = match(db, home.goal, item, Money(1500)).value
        assert view.resolution is PlanningResolution.UNRESOLVED
        assert view.legs[0].unallocated == Money(500)
        assert progress(db, home).spent == Money(1500)
        assert match(db, home.goal, item, Money(0)).ok
        assert progress(db, home).spent == Money(0)

    def test_a_closed_goal_takes_only_payments_from_before_it_closed(self, db, book, home):
        early = pay(db, home.roof, book.checking, "100", date(2026, 6, 2))
        late = pay(db, home.roof, book.checking, "100", date(2026, 6, 20))
        assert close_savings_goal(db, home.goal.handle, date(2026, 6, 10)).ok
        assert match(db, home.goal, early).ok
        assert [e.code for e in match(db, home.goal, late).errors] == ["savings_goal.closed"]

    def test_a_goal_cannot_close_before_a_payment(self, db, book, home):
        spend(db, book, home, "100", date(2026, 6, 10))
        result = close_savings_goal(db, home.goal.handle, date(2026, 6, 9))
        assert [e.code for e in result.errors] == ["savings_goal.close.before_payment"]

    def test_deleting_a_goal_leaves_its_payments_to_match_again(self, db, book, home):
        item = spend(db, book, home, "2000", date(2026, 6, 5))
        assert delete_savings_goal(db, home.goal.handle).ok
        kept = db.get_transaction(item.handle)
        assert kept.planning_resolution is PlanningResolution.UNRESOLVED
        assert not any(split.plan_allocations for split in kept.splits)
        db.undo()
        assert progress(db, home).spent == Money(2000)

    def test_what_a_goal_is_for_must_be_something_bought(self, db, book, home):
        def save(account):
            return save_savings_goal(
                db,
                SaveSavingsGoal(
                    "Roof",
                    book.savings,
                    Money(6000),
                    date(2026, 6, 1),
                    date(2026, 1, 1),
                    handle=home.goal.handle,
                    purchase_account=account,
                ),
            )

        for wrong in (book.savings, book.salary, "missing"):
            assert [e.code for e in save(wrong).errors] == ["savings_goal.purchase.account"]
        assert db.get_savings_goal(home.goal.handle).purchase_account == home.roof
        assert save(None).ok
        assert db.get_savings_goal(home.goal.handle).purchase_account is None


class TestThePlan:
    def plan(self, db, today=TODAY):
        return build_category_report(
            db, date(2026, 4, 1), date(2026, 6, 30), period=ReportingPeriod.MONTH, as_of=today
        )

    def test_spending_a_goal_is_planned_up_to_its_target(self, db, book, home):
        spend(db, book, home, "6500", date(2026, 6, 5))
        report = self.plan(db)
        (row,) = [item for item in report.categories if item.account == home.roof]
        assert row.planned[2] == Money(6000)
        assert row.actual[2] == row.expected[2] == Money(6500)
        assert row.variance[2] == Money(500)
        # Cash agrees: planned to leave, and the bridge explains it.
        assert report.cash_totals(PlanMeasure.PLANNED)[2] == Money(-6000)
        detail = explain_category_period(
            db,
            home.roof,
            date(2026, 6, 1),
            date(2026, 6, 30),
            period=ReportingPeriod.MONTH,
            as_of=TODAY,
        )
        (planned,), (actual,) = detail.planned_events, detail.actual_transactions
        assert (planned.source, planned.expected, planned.actual) == (
            "goal",
            Money(6000),
            Money(6500),
        )
        assert "500.00 beyond its target is over plan" in planned.explanation[0]
        assert "Savings goal Roof" in actual.explanation[0]

    def test_a_goals_spending_does_not_use_up_an_estimate(self, db, book, home):
        with db.transaction("estimate") as txn:
            estimate = ScheduledTransaction(
                name="Repairs",
                recurrence=Recurrence(PeriodType.MONTH, 3, start=date(2026, 4, 1)),
                splits=[ScheduledSplit(home.roof, 300), ScheduledSplit(book.checking, -300)],
            )
            estimate.placeholder = True
            db.add_scheduled(estimate, txn)
        item = pay(db, home.roof, book.checking, "6000", date(2026, 4, 5))

        def expected():
            report = self.plan(db, date(2026, 5, 10))
            (row,) = [r for r in report.categories if r.account == home.roof]
            return row.expected

        assert expected() == [Money(6000), Money(0), Money(0)]
        assert match(db, home.goal, item).ok
        assert expected() == [Money(6000), Money(150), Money(150)]

    def test_a_refund_lowers_what_was_planned(self, db, book, home):
        spend(db, book, home, "6500", date(2026, 5, 5))
        spend(db, book, home, "-1200", date(2026, 6, 5))
        (row,) = [item for item in self.plan(db).categories if item.account == home.roof]
        assert row.planned == [Money(0), Money(6000), Money(-700)]


def test_the_goals_jar_is_drawn_and_not_the_categorys(db, book, home):
    with db.transaction("estimate") as txn:
        estimate = ScheduledTransaction(
            name="Repairs",
            recurrence=Recurrence(PeriodType.MONTH, 1, start=date(2026, 5, 1)),
            splits=[ScheduledSplit(home.roof, 100), ScheduledSplit(book.checking, -100)],
        )
        estimate.placeholder = True
        db.add_scheduled(estimate, txn)
    spend(db, book, home, "6500", date(2026, 6, 5))
    pay(db, home.roof, book.checking, "30", date(2026, 6, 6))
    report = budget_jars(db, date(2026, 6, 1), date(2026, 6, 30), today=TODAY)
    goal = next(jar for jar in report.jars if jar.kind is JarKind.GOAL)
    (june,) = goal.periods
    # 6,500 drawn from 6,000, and the 500 beyond the target brought back to zero.
    assert (june.actual, june.lapsed, june.level) == (Money(6500), Money(-500), Money(0))
    repairs = next(jar for jar in report.jars if jar.kind is JarKind.ESTIMATE)
    assert repairs.periods[0].actual == Money(30)


def test_closing_a_partly_spent_goal_releases_the_rest(db, book, home):
    spend(db, book, home, "5600", date(2026, 6, 5))
    assert close_savings_goal(db, home.goal.handle, date(2026, 6, 10)).ok
    report = budget_jars(db, date(2026, 6, 1), date(2026, 6, 30), today=TODAY)
    ((june,),) = [jar.periods for jar in report.jars if jar.kind is JarKind.GOAL]
    assert (june.actual, june.lapsed, june.level) == (Money(5600), Money(400), Money(0))


def test_the_projection_holds_and_buys_only_what_is_left(db, book, home):
    spend(db, book, home, "2000", date(2026, 6, 5))
    scenario = Scenario(name="Later", start=date(2026, 7, 1), years=1)
    months = [date(2026, 7, 1), date(2026, 8, 1)]
    none = [Money(0)] * 2
    rows, (milestone,) = project_goals(db, scenario, months, none, none)
    assert [row.set_aside for row in rows] == [Money(4000), Money(4000)]
    scenario.goal_overrides[home.goal.handle] = GoalOverride(
        purchase_on=date(2026, 8, 5), purchase_account=home.roof
    )
    (event,) = goal_purchase_events(db, scenario, date(2026, 7, 1), date(2026, 12, 31))
    assert event.expected_amount == Money(4000)


def test_the_activity_report_and_goals_list_agree(db, book, home):
    spend(db, book, home, "2000", date(2026, 6, 5))
    report = query_savings_goals(db, TODAY).value
    assert report.set_aside == report.held == Money(4000)
    (june,) = build_activity_report(db, date(2026, 6, 1), date(2026, 6, 30), as_of=TODAY).periods
    assert june.planned_expense == june.actual_expense == Money(2000)
    chart = savings_goals.goals_chart(report.goals)
    assert [series.key for series in chart.series] == ["set_aside", "remaining", "spent"]


def test_a_schema_16_book_opens_with_its_goals_and_older_versions_refuse_the_result(tmp_path):
    import sqlite3

    from breadsched.gen.db.sqlite import SCHEMA_VERSION, DbSQLite

    path = tmp_path / "older.breadsched"
    db = DbSQLite()
    db.load(str(path))
    with db.transaction("goal") as txn:
        root = Account(name="Root", atype=AccountType.ROOT)
        db.add_account(root, txn)
        savings = Account(name="Savings", atype=AccountType.BANK, parent=root.handle)
        db.add_account(savings, txn)
        goal = SavingsGoal("Roof", savings.handle, Money(6), date(2026, 6, 1), date(2026, 1, 1))
        db.add_savings_goal(goal, txn)
    db.close()
    with closing(sqlite3.connect(path)) as raw, raw:
        raw.execute("UPDATE metadata SET value = '16' WHERE key = 'schema_version'")
    db = DbSQLite()
    db.load(str(path))
    try:
        assert db.get_metadata("schema_version") == SCHEMA_VERSION >= 17
        assert db.get_savings_goal(goal.handle).serialize() == goal.serialize()
    finally:
        db.close()
    assert list(tmp_path.glob("*pre-migration-v16*"))


def test_the_book_server_carries_a_goals_payments(db, book, home):
    """Over HTTP the same view, the account a goal is for, and a goal's matching."""
    from breadsched.api.local import book_server
    from breadsched.api.views import savings_goals_from_json, savings_goals_json

    item = spend(db, book, home, "2000", date(2026, 6, 5))
    server = book_server(db)
    view = server.savings_goals(TODAY)
    (row,) = savings_goals_from_json(savings_goals_json(view)).report.goals
    assert row == view.report.goals[0]
    assert (row.spent, row.payments) == (Money(2000), 1)
    assert row.goal.purchase_account == home.roof
    matching = server.occurrence_matching(goal_key(home.goal.handle))
    assert matching.jar == Money(4000)
    assert [entry.transaction for entry in matching.allocated] == [item.handle]
