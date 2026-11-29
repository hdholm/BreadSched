"""A child scenario inherits every scenario item from its parent, live.

Its dated assumption periods, estimates and changes to baseline schedules, one-off
events, opening balances, savings-goal and reimbursement changes, and retirement
drawdowns are the parent's (including what the parent inherits), unless the child
replaces an item with its own of the same identity or removes it for itself. A
later change to the parent reaches the child. Assumptions already inherit this way
(``test_projection``).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from breadsched.gen.engine import planning, projection
from breadsched.gen.lib import (
    AssumptionPeriod,
    Assumptions,
    Drawdown,
    Money,
    OneOff,
    PeriodType,
    Recurrence,
    Scenario,
    ScenarioSchedule,
    ScheduledSplit,
    Transaction,
)
from breadsched.gen.lib.scenario import GoalOverride, ReimbursementOverride, item_key

FLAT = Assumptions(
    income_growth="0",
    expense_inflation="0",
    investment_return="0",
    cash_interest="0",
    liability_interest="0",
)


@pytest.fixture
def family(db, book):
    """Base → Parent → Child → Grandchild, with 120,000 in the brokerage account."""
    with db.transaction("Opening") as txn:
        db.add_transaction(
            Transaction.simple(
                date(2025, 12, 1), "Opening", book.brokerage, book.opening, "120000"
            ),
            txn,
        )
        db.add_transaction(
            Transaction.simple(date(2025, 12, 1), "Opening", book.checking, book.opening, "5000"),
            txn,
        )
    db.set_metadata("planning.base_assumptions", FLAT.serialize())
    parent = Scenario.derived_from_base(FLAT, name="Parent", start=date(2026, 1, 1), years=1)
    with db.transaction("Parent") as txn:
        db.add_scenario(parent, txn)
    child = Scenario.derived_from_base(
        FLAT, name="Child", start=date(2026, 1, 1), years=1, parent_handle=parent.handle
    )
    with db.transaction("Child") as txn:
        db.add_scenario(child, txn)
    grandchild = Scenario.derived_from_base(
        FLAT, name="Grandchild", start=date(2026, 1, 1), years=1, parent_handle=child.handle
    )
    with db.transaction("Grandchild") as txn:
        db.add_scenario(grandchild, txn)
    book.parent, book.child, book.grandchild = parent.handle, child.handle, grandchild.handle
    return book


def _edit(db, handle, change):
    scenario = db.get_scenario(handle)
    change(scenario)
    with db.transaction("Edit scenario") as txn:
        db.commit_scenario(scenario, txn)


def _drawn(db, handle, account):
    result = projection.project(db, db.get_scenario(handle))
    return sum(
        (
            -split.amount
            for row in result.rows
            for event in row.ledger.events
            if event.key.startswith("drawdown:")
            for split in event.expected_splits
            if split.account == account
        ),
        Money(0),
    )


def _estimate(book, amount: str, name: str = "Travel") -> ScenarioSchedule:
    return ScenarioSchedule(
        name=name,
        recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 10)),
        splits=[
            ScheduledSplit(book.groceries, Money(amount)),
            ScheduledSplit(book.checking, -Money(amount)),
        ],
    )


def _planned(db, handle, name):
    return [
        event.expected_amount
        for event in planning.scenario_events(
            db, db.get_scenario(handle), date(2026, 1, 1), date(2026, 3, 31)
        )
        if event.description == name
    ]


class TestDrawdowns:
    def test_a_child_and_grandchild_project_the_parents_drawdown(self, db, family):
        rule = Drawdown(
            family.brokerage, family.checking, date(2026, 1, 15), annual_amount=Money("12000")
        )
        rule.escalate = False
        _edit(db, family.parent, lambda s: s.drawdowns.append(rule))
        for handle in (family.parent, family.child, family.grandchild):
            assert _drawn(db, handle, family.brokerage) == Money("12000"), handle
        child = db.get_scenario(family.child)
        assert child.drawdowns == []  # inherited, not copied
        assert child.item_source("drawdowns", rule.handle) == "Parent"
        assert db.get_scenario(family.grandchild).item_source("drawdowns", rule.handle) == "Parent"

    def test_a_later_parent_change_reaches_the_child(self, db, family):
        rule = Drawdown(
            family.brokerage, family.checking, date(2026, 1, 15), annual_amount=Money("12000")
        )
        rule.escalate = False
        _edit(db, family.parent, lambda s: s.drawdowns.append(rule))

        def halve(scenario):
            scenario.drawdowns[0].annual_amount = Money("6000")

        _edit(db, family.parent, halve)
        assert _drawn(db, family.child, family.brokerage) == Money("6000")

    def test_a_child_replaces_or_removes_an_inherited_drawdown(self, db, family):
        rule = Drawdown(
            family.brokerage, family.checking, date(2026, 1, 15), annual_amount=Money("12000")
        )
        rule.escalate = False
        _edit(db, family.parent, lambda s: s.drawdowns.append(rule))

        def replace(scenario):
            own = Drawdown.from_dict(rule.serialize())
            own.annual_amount = Money("24000")
            scenario.drawdowns.append(own)

        _edit(db, family.child, replace)
        assert _drawn(db, family.child, family.brokerage) == Money("24000")
        assert _drawn(db, family.grandchild, family.brokerage) == Money("24000")
        assert _drawn(db, family.parent, family.brokerage) == Money("12000")

        _edit(db, family.child, lambda s: setattr(s, "drawdowns", []))
        _edit(db, family.child, lambda s: s.remove_inherited("drawdowns", rule.handle))
        assert _drawn(db, family.child, family.brokerage) == Money(0)
        assert _drawn(db, family.grandchild, family.brokerage) == Money(0)
        assert _drawn(db, family.parent, family.brokerage) == Money("12000")

        _edit(db, family.child, lambda s: s.restore_inherited("drawdowns", rule.handle))
        assert _drawn(db, family.child, family.brokerage) == Money("12000")


class TestScheduleChanges:
    def test_an_estimate_and_a_suppression_are_inherited(self, db, family):
        _edit(db, family.parent, lambda s: s.schedule_overrides.append(_estimate(family, "300")))
        assert _planned(db, family.child, "Travel") == [Money("300")] * 3
        assert _planned(db, family.grandchild, "Travel") == [Money("300")] * 3

    def test_a_child_replaces_or_removes_an_inherited_estimate(self, db, family):
        estimate = _estimate(family, "300")
        _edit(db, family.parent, lambda s: s.schedule_overrides.append(estimate))

        def replace(scenario):
            own = ScenarioSchedule.from_dict(estimate.serialize())
            own.splits = [
                ScheduledSplit(family.groceries, Money("450")),
                ScheduledSplit(family.checking, Money("-450")),
            ]
            scenario.schedule_overrides.append(own)

        _edit(db, family.child, replace)
        assert _planned(db, family.child, "Travel") == [Money("450")] * 3
        assert _planned(db, family.parent, "Travel") == [Money("300")] * 3

        _edit(db, family.child, lambda s: setattr(s, "schedule_overrides", []))
        _edit(db, family.child, lambda s: s.remove_inherited("schedule_overrides", estimate.handle))
        assert _planned(db, family.child, "Travel") == []
        assert _planned(db, family.parent, "Travel") == [Money("300")] * 3


class TestOtherItems:
    def test_periods_one_offs_and_opening_balances_are_inherited(self, db, family):
        period = AssumptionPeriod(date(2026, 6, 1), investment_return="0.05")

        def change(scenario):
            scenario.assumption_periods.append(period)
            scenario.one_offs.append(
                OneOff(date(2026, 2, 1), family.checking, Money("-700"), "Roof")
            )
            scenario.opening_overrides[family.savings] = Money("2500")

        _edit(db, family.parent, change)
        child = db.get_scenario(family.grandchild)
        assert child.assumptions_for(date(2026, 7, 1)).investment_return == Decimal("0.05")
        assert child.assumption_sources(date(2026, 7, 1))["investment_return"] == "Parent"
        assert [item.description for item in child.effective_one_offs] == ["Roof"]
        assert child.effective_opening_overrides == {family.savings: Money("2500")}
        assert any(
            event.description == "Roof"
            for event in planning.scenario_events(db, child, date(2026, 1, 1), date(2026, 3, 31))
        )
        # Checking's 5,000 plus the inherited opening balance of savings.
        assert projection.project(db, child).rows[0].cash_open == Money("7500")

        _edit(
            db,
            family.child,
            lambda s: s.remove_inherited(
                "assumption_periods", item_key("assumption_periods", period)
            ),
        )
        later = db.get_scenario(family.grandchild)
        assert later.assumptions_for(date(2026, 7, 1)).investment_return == Decimal("0")

    def test_goal_and_reimbursement_changes_are_inherited(self, db, family):
        def change(scenario):
            scenario.goal_overrides["goal-1"] = GoalOverride(excluded=True)
            scenario.reimbursement_overrides["claim-1"] = ReimbursementOverride(Money("0"))

        _edit(db, family.parent, change)
        child = db.get_scenario(family.child)
        assert child.goal_overrides == {} and child.reimbursement_overrides == {}
        assert child.effective_goal_overrides["goal-1"].excluded
        assert child.effective_reimbursement_overrides["claim-1"].amount == Money("0")
        assert child.item_source("goal_overrides", "goal-1") == "Parent"

        _edit(
            db,
            family.child,
            lambda s: s.goal_overrides.__setitem__("goal-1", GoalOverride(Money("10"))),
        )
        assert db.get_scenario(family.grandchild).effective_goal_overrides[
            "goal-1"
        ].target_amount == Money("10")
        _edit(db, family.child, lambda s: s.remove_inherited("reimbursement_overrides", "claim-1"))
        assert "claim-1" not in db.get_scenario(family.grandchild).effective_reimbursement_overrides

    def test_saving_a_child_never_copies_the_parents_items(self, db, family):
        rule = Drawdown(
            family.brokerage, family.checking, date(2026, 1, 15), annual_rate=Decimal("0.04")
        )
        _edit(db, family.parent, lambda s: s.drawdowns.append(rule))
        _edit(db, family.child, lambda s: setattr(s, "description", "Edited"))
        stored = db.get_scenario(family.child).serialize()
        assert stored["drawdowns"] == []
        assert "inherited_removals" not in stored or stored["inherited_removals"] == {}


class TestRemoteClients:
    def test_a_scenario_over_the_wire_keeps_what_it_inherits(self, db, family):
        """A desktop on a shared book receives the scenario as the server resolved it:
        its inherited assumptions and items, and where each came from."""
        from breadsched.api.typed_codec import from_data, to_data

        rule = Drawdown(
            family.brokerage, family.checking, date(2026, 1, 15), annual_rate=Decimal("0.04")
        )
        period = AssumptionPeriod(date(2026, 6, 1), investment_return="0.05")

        def change(scenario):
            scenario.drawdowns.append(rule)
            scenario.assumption_periods.append(period)
            scenario.opening_overrides[family.savings] = Money("2500")
            scenario.goal_overrides["goal-1"] = GoalOverride(excluded=True)
            scenario.set_assumption_override("income_growth", "0.02")

        _edit(db, family.parent, change)
        local = db.get_scenario(family.grandchild)
        remote = from_data(Scenario, to_data(local))
        assert remote.effective_assumptions().income_growth == Decimal("0.02")
        assert remote.assumption_sources()["income_growth"] == "Parent"
        assert [item.handle for item in remote.effective_drawdowns] == [rule.handle]
        assert remote.item_source("drawdowns", rule.handle) == "Parent"
        assert remote.effective_opening_overrides == {family.savings: Money("2500")}
        assert remote.effective_goal_overrides["goal-1"].excluded
        assert remote.assumptions_for(date(2026, 7, 1)).investment_return == Decimal("0.05")
        assert remote.serialize() == local.serialize()


class TestSkipping:
    def test_skipping_an_inherited_estimate_skips_it_in_the_child_only(self, db, family):
        estimate = _estimate(family, "300")
        _edit(db, family.parent, lambda s: s.schedule_overrides.append(estimate))
        child = db.get_scenario(family.child)
        (february,) = [
            event
            for event in planning.scenario_events(db, child, date(2026, 2, 1), date(2026, 2, 28))
            if event.description == "Travel"
        ]
        planning.skip_occurrence(db, february)
        assert _planned(db, family.child, "Travel") == [Money("300")] * 2
        assert _planned(db, family.grandchild, "Travel") == [Money("300")] * 2
        assert _planned(db, family.parent, "Travel") == [Money("300")] * 3
        assert db.get_scenario(family.parent).schedule_overrides[0].skipped == []
