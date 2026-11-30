"""A book's schedule and a scenario's resolve their legs with one implementation.

``ScheduledTransaction`` and ``ScenarioSchedule`` each had their own formula
context: on the start date the book's schedule counted period 1 (the weekend
rule may move that first cash date off the nominal anchor), the scenario's
copy asked the recurrence and refused it, so a loan altered in a scenario did
not compute as the original. Both now use ``ScheduleLegs``.
"""

from __future__ import annotations

from datetime import date

from breadsched.gen.lib import (
    Money,
    PeriodType,
    Recurrence,
    ScenarioSchedule,
    ScheduledSplit,
    ScheduledTransaction,
)
from breadsched.gen.lib.recurrence import WeekendAdjust
from breadsched.gen.lib.scheduled import ScheduleLegs

# A Saturday: the weekend rule moves the first payment to the Monday.
START = date(2026, 8, 1)


def _loan() -> ScheduledTransaction:
    return ScheduledTransaction(
        name="Loan",
        recurrence=Recurrence(PeriodType.MONTH, start=START, weekend_adjust=WeekendAdjust.NEXT),
        splits=[
            ScheduledSplit("expense", formula="100 + period"),
            ScheduledSplit("checking", formula="-(100 + period)"),
        ],
    )


def test_both_kinds_share_one_implementation():
    for name in ("context", "has_formulas", "legs_at", "resolved_splits", "resolved_split_sources"):
        assert getattr(ScheduledTransaction, name) is getattr(ScheduleLegs, name)
        assert getattr(ScenarioSchedule, name) is getattr(ScheduleLegs, name)


def test_a_scenario_copy_of_a_loan_computes_its_first_payment_as_the_original():
    book = _loan()
    copy = ScenarioSchedule.from_scheduled(book)
    assert book.context(START)["period"] == copy.context(START)["period"] == 1
    assert (
        copy.resolved_splits(START)
        == book.resolved_splits(START)
        == [
            ("expense", Money("101")),
            ("checking", Money("-101")),
        ]
    )
