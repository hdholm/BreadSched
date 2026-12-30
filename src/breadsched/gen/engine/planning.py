"""Event-domain planning: expected occurrences, actualization, and matching.

Book schedules and scenario-specific schedule estimates are the authoritative
sources of recurring plan events. A ``PlannedEvent`` preserves the estimate
that was in force for an occurrence while
also linking an actual ledger transaction when one has been posted or matched.
Reporting periods are deliberately absent from this module: callers may group the
chronological stream by month, quarter, year, or any other display period without
changing the dates on which financial state changes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum

from ..db.sqlite import DbSQLite
from ..lib.account import Account, AccountClass
from ..lib.formula import FormulaError
from ..lib.money import Money, money_sum
from ..lib.recurrence import add_months
from ..lib.savings_goal import goal_key
from ..lib.scenario import OneOff, Scenario, ScenarioSchedule, item_key
from ..lib.scheduled import ScheduledTransaction
from ..lib.transaction import (
    InvestmentActivityKind,
    PlanningFlowKind,
    PlanningResolution,
    Transaction,
)
from .currency import reporting_currency_handle
from .goal_spending import GoalPayment, goal_payments
from .plan_allocations import (
    OccurrenceActual,
    account_classes,
    allocate_whole,
    clear_allocations,
    occurrence_actuals,
)
from .reimbursement_outlook import scenario_receipts

__all__ = [
    "EstimateShare",
    "EventSource",
    "EventStatus",
    "MatchCandidate",
    "PlannedEvent",
    "PlannedSplit",
    "actualize_transaction",
    "event_by_key",
    "linked_actuals",
    "mark_unexpected",
    "description_words",
    "match_candidates",
    "goal_payment_events",
    "occurrence_actuals",
    "period_end",
    "remainder_event",
    "schedule_occurrence",
    "reject_candidate",
    "skip_occurrence",
    "unresolved_events",
    "scenario_events",
    "scheduled_events",
    "plan_events",
]


class EventSource(str, Enum):
    """Where a planned event came from."""

    SCHEDULED = "scheduled"
    ONE_OFF = "one_off"
    SCENARIO_SCHEDULE = "scenario_schedule"
    #: A card's payment, generated from its payment settings (not a schedule).
    CARD_PAYMENT = "card_payment"
    #: A transaction already in the ledger that no plan occurrence counts, such as
    #: a loan paid off by hand: the Projection counts it on its date.
    RECORDED = "recorded"
    #: A payment matched to a savings goal, planned where it was paid.
    GOAL = "goal"


class EventStatus(str, Enum):
    """Whether an expectation is still prospective or has a ledger actual."""

    EXPECTED = "expected"
    ACTUALIZED = "actualized"


@dataclass(frozen=True, slots=True)
class PlannedSplit:
    """One expected or actual leg of a planning event."""

    account: str
    amount: Money
    planning_flow: PlanningFlowKind | None = None
    investment_activity: InvestmentActivityKind | None = None
    amount_source: str = ""
    #: Whether a formula computes the amount (a loan's ``ipmt`` or ``ppmt``), so
    #: Projection grows only the fixed legs beside it (an escrow payment).
    formula: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "account": self.account,
            "amount": self.amount,
            "planning_flow": (self.planning_flow.value if self.planning_flow is not None else None),
            "investment_activity": (
                self.investment_activity.value if self.investment_activity is not None else None
            ),
            "amount_source": self.amount_source,
        }


@dataclass(frozen=True, slots=True)
class EstimateShare:
    """Which equal part of an estimate a Plan period shows (``estimate_spread``)."""

    #: This part, from 1, of how many.
    part: int
    parts: int
    #: The whole estimate, in its own currency.
    whole: Money
    #: The days the estimate is spread over.
    begins: date
    ends: date
    #: "monthly", "weekly": the periods it is spread over.
    adjective: str
    #: Whether anything is matched to the estimate, in this period or another.
    matched: bool = False


@dataclass(frozen=True, slots=True)
class PlannedEvent:
    """One dated financial expectation, optionally resolved to an actual.

    ``planned_date`` never changes, even when the actual transaction lands on a
    nearby day.  ``when`` is the date on which projection state should change:
    the actual posting date when resolved, otherwise the planned date.
    """

    key: str
    planned_date: date
    source: EventSource
    description: str
    expected_splits: tuple[PlannedSplit, ...]
    expected_amount: Money
    source_handle: str | None = None
    placeholder: bool = False
    funded_from_cash: bool = False
    actual_transaction: str | None = None
    actual_date: date | None = None
    actual_splits: tuple[PlannedSplit, ...] = ()
    actual_amount: Money | None = None
    expected_currency: str | None = None
    actual_currency: str | None = None
    # Original currency when a report converted the expected values for display.
    converted_from: str | None = None
    #: Every transaction counting toward this occurrence; the
    #: ``actual_*`` fields above describe the first of them.
    actuals: tuple[OccurrenceActual, ...] = ()
    #: No more is expected: a commitment paid or matched as a whole, an estimate
    #: whose period has ended, or one closed early.
    closed: bool = False
    #: Closed early by the user (Close occurrence), not by being met or lapsing.
    closed_early: bool = False
    #: For a remainder event: the occurrence it is what is left of.
    remainder_of: str | None = None
    #: For an estimate the Plan spread: the part of it these legs are.
    share: EstimateShare | None = None

    @property
    def matchable(self) -> bool:
        """Whether an actual may still be matched to it: any open occurrence, and an
        estimate whose period has ended, for a late purchase."""
        return not self.closed or (self.placeholder and not self.closed_early)

    @property
    def applied_amount(self) -> Money:
        """What the actuals counting toward it add up to."""
        return self.actual_amount if self.actual_amount is not None else Money(0)

    @property
    def remaining_amount(self) -> Money:
        """Expected less applied: negative when more was spent than planned."""
        return self.expected_amount - self.applied_amount

    @property
    def status(self) -> EventStatus:
        return (
            EventStatus.ACTUALIZED if self.actual_transaction is not None else EventStatus.EXPECTED
        )

    @property
    def when(self) -> date:
        return self.actual_date or self.planned_date

    @property
    def splits(self) -> tuple[PlannedSplit, ...]:
        return self.actual_splits or self.expected_splits

    @property
    def amount(self) -> Money:
        return self.actual_amount if self.actual_amount is not None else self.expected_amount

    @property
    def variance(self) -> Money | None:
        if self.actual_amount is None or (
            self.expected_currency is not None
            and self.actual_currency is not None
            and self.expected_currency != self.actual_currency
        ):
            return None
        return self.actual_amount - self.expected_amount

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "planned_date": self.planned_date,
            "when": self.when,
            "source": self.source.value,
            "source_handle": self.source_handle,
            "description": self.description,
            "status": self.status.value,
            "expected_amount": self.expected_amount,
            "actual_amount": self.actual_amount,
            "expected_currency": self.expected_currency,
            "actual_currency": self.actual_currency,
            "converted_from": self.converted_from,
            "variance": self.variance,
            "expected_splits": [split.as_dict() for split in self.expected_splits],
            "actual_splits": [split.as_dict() for split in self.actual_splits],
            "amount_explanations": [
                {
                    "account": split.account,
                    "amount": split.amount,
                    "source": split.amount_source,
                }
                for split in self.expected_splits
            ],
            "actual_transaction": self.actual_transaction,
            "actual_transactions": [item.transaction.handle for item in self.actuals],
            "applied_amount": self.applied_amount,
            "remaining_amount": self.remaining_amount,
            "closed": self.closed,
            "placeholder": self.placeholder,
        }


@dataclass(frozen=True, slots=True)
class MatchCandidate:
    """A deterministic possible resolution of a real transaction to a planned occurrence.

    Ranked by these rules, in order: the same category (an income or
    expense account the occurrence plans, or the same planning purpose on the same
    account), an estimate before a commitment, the actual's date within the
    occurrence's period, an amount that fits what remains of it (then the closer the
    better), the same funding account, and words the descriptions share. Date
    distance and the planned date settle what is left.
    """

    event: PlannedEvent
    date_distance: int
    amount_difference: Money
    common_accounts: int
    #: Shares a category account (or a planning purpose on the same account).
    same_category: bool = False
    #: Shares a funding (non-category) account.
    same_funding: bool = False
    #: The actual falls in the occurrence's period: an estimate's, from its date to
    #: the day before its next; a commitment's, within the matching window.
    in_period: bool = False
    #: The actual's amount is no more than what remains of the occurrence.
    fits: bool = False
    #: How far the actual's amount is from what remains.
    remaining_difference: Money = field(default_factory=lambda: Money(0))
    #: Description words in common.
    shared_words: int = 0
    #: The last day of the occurrence's period (estimates).
    period_end: date | None = None

    @property
    def sort_key(self) -> tuple[object, ...]:
        return (
            not self.same_category,
            not self.event.placeholder,
            not self.in_period,
            not self.fits,
            self.remaining_difference,
            not self.same_funding,
            -self.shared_words,
            self.date_distance,
            self.event.planned_date,
            self.event.key,
        )


def _positive_total(splits: tuple[PlannedSplit, ...]) -> Money:
    total = Money(0)
    for split in splits:
        if split.amount > 0:
            total = total + split.amount
    return total


def _transaction_splits(transaction: Transaction) -> tuple[PlannedSplit, ...]:
    return tuple(
        PlannedSplit(
            split.account,
            split.value,
            split.planning_flow,
            split.investment_activity,
            "actual ledger split",
        )
        for split in transaction.splits
    )


def period_end(schedule: ScheduledTransaction, when: date) -> date:
    """The last day of an estimate's period: the day before its next occurrence, or
    for a last occurrence its end date (its own date when it has none)."""
    following = schedule.recurrence.next_after(when)
    while following is not None and following in schedule.skipped:
        following = schedule.recurrence.next_after(following)
    if following is not None:
        return following - timedelta(days=1)
    end = schedule.recurrence.end
    return end if end is not None and end >= when else when


def _closed(
    schedule: ScheduledTransaction,
    when: date,
    actuals: tuple[OccurrenceActual, ...],
    expected_amount: Money,
    applied: Money,
    today: date,
) -> bool:
    """Whether an occurrence expects no more (section 2)."""
    if when in schedule.closed_occurrences:
        return True
    if schedule.placeholder:
        return period_end(schedule, when) < today
    return bool(actuals) and (
        any(item.whole for item in actuals) or (expected_amount > 0 and applied >= expected_amount)
    )


def _scheduled_event(
    schedule: ScheduledTransaction,
    when: date,
    actuals: tuple[OccurrenceActual, ...],
    reporting_currency: str,
    today: date | None = None,
) -> PlannedEvent:
    # The legs of this occurrence, versions applied: a version may add or drop a
    # leg, so they are not the template's splits one for one.
    expected = tuple(
        PlannedSplit(
            leg.account,
            leg.value,
            leg.split.planning_flow,
            leg.split.investment_activity,
            leg.source,
            bool(leg.split.formula),
        )
        for leg in schedule.legs_at(when)
    )
    expected_amount = _positive_total(expected)
    on = today or date.today()
    if not actuals:
        return PlannedEvent(
            key=schedule.occurrence_key(when),
            planned_date=when,
            source=EventSource.SCHEDULED,
            source_handle=schedule.handle,
            description=schedule.description,
            expected_splits=expected,
            expected_amount=expected_amount,
            expected_currency=schedule.currency or reporting_currency,
            placeholder=schedule.placeholder,
            closed=_closed(schedule, when, (), expected_amount, Money(0), on),
            closed_early=when in schedule.closed_occurrences,
        )

    first = actuals[0]
    actual = first.transaction
    if first.planned_amount is not None:
        expected_amount = first.planned_amount
    actual_splits = tuple(
        PlannedSplit(
            split.account,
            split.value * item.share,
            split.planning_flow,
            split.investment_activity,
            "actual ledger split",
        )
        for item in actuals
        for split in item.transaction.splits
    )
    applied = sum((item.amount for item in actuals), Money(0))
    return PlannedEvent(
        key=schedule.occurrence_key(when),
        planned_date=when,
        source=EventSource.SCHEDULED,
        source_handle=schedule.handle,
        description=schedule.description,
        expected_splits=expected,
        expected_amount=expected_amount,
        placeholder=schedule.placeholder,
        actual_transaction=actual.handle,
        actual_date=actual.post_date,
        actual_splits=actual_splits,
        actual_amount=applied,
        expected_currency=schedule.currency or reporting_currency,
        actual_currency=actual.currency or reporting_currency,
        actuals=actuals,
        closed=_closed(schedule, when, actuals, expected_amount, applied, on),
        closed_early=when in schedule.closed_occurrences,
    )


def remainder_event(event: PlannedEvent) -> PlannedEvent | None:
    """What is still expected of a partly met, open occurrence, as an expected event.

    Projection counts it where it would otherwise count the whole estimate or
    nothing: an estimate half spent mid-month still expects its other half. It is
    dated on the occurrence's date, or its latest actual's when that is later, and
    its legs are the expected legs scaled to what remains.
    """
    if (
        not event.actuals
        or event.closed
        or event.expected_amount <= 0
        or event.remaining_amount <= 0
        or event.variance is None
    ):
        return None
    share = event.remaining_amount / event.expected_amount
    latest = max(item.transaction.post_date for item in event.actuals)
    return PlannedEvent(
        key=f"{event.key}#remaining",
        planned_date=max(event.planned_date, latest),
        source=event.source,
        source_handle=event.source_handle,
        description=event.description,
        expected_splits=tuple(
            PlannedSplit(
                split.account,
                split.amount * share,
                split.planning_flow,
                split.investment_activity,
                "what remains of the occurrence",
                split.formula,
            )
            for split in event.expected_splits
        ),
        expected_amount=event.remaining_amount,
        expected_currency=event.expected_currency,
        placeholder=event.placeholder,
        funded_from_cash=event.funded_from_cash,
        remainder_of=event.key,
    )


def scheduled_events(
    db: DbSQLite,
    start: date,
    end: date,
    *,
    include_disabled: bool = False,
    include_actualized: bool = True,
    exclude_handles: set[str] | None = None,
    remainders: bool = False,
    today: date | None = None,
) -> list[PlannedEvent]:
    """Generate recurring plan events in chronological order.

    Skipped dates are deliberately absent from the plan.  Posted/matched dates are
    retained as actualized events so historical plan-vs-actual reporting can
    preserve both the original estimate and the ledger fact. ``remainders`` adds,
    after each partly met open occurrence, what is still expected of it
    (:func:`remainder_event`), for Projection; ``today`` decides which estimates'
    periods have ended.
    """
    linked = occurrence_actuals(db) if include_actualized else {}
    reporting = reporting_currency_handle(db)
    found: list[PlannedEvent] = []
    excluded = exclude_handles or set()
    for schedule in db.iter_scheduled():
        if schedule.handle in excluded:
            continue
        if not schedule.usable:
            continue
        if not schedule.enabled and not include_disabled:
            continue
        for when in schedule.recurrence.occurrences(end, since=start):
            if when in schedule.skipped:
                continue
            key = schedule.occurrence_key(when)
            event = _scheduled_event(schedule, when, tuple(linked.get(key, ())), reporting, today)
            found.append(event)
            if remainders and (rest := remainder_event(event)) is not None:
                found.append(rest)
    return sorted(found, key=lambda item: (item.when, item.planned_date, item.key))


def _scenario_schedule_event(
    scenario: Scenario,
    schedule: ScenarioSchedule,
    when: date,
    actual: Transaction | None,
) -> PlannedEvent:
    # The legs of this occurrence, versions applied: a version may add or drop a
    # leg, so they are not the template's splits one for one.
    expected = tuple(
        PlannedSplit(
            leg.account,
            leg.value,
            leg.split.planning_flow,
            leg.split.investment_activity,
            leg.source,
            bool(leg.split.formula),
        )
        for leg in schedule.legs_at(when)
    )
    expected_amount = _positive_total(expected)
    key = schedule.occurrence_key(scenario.handle, when)
    if actual is None:
        return PlannedEvent(
            key=key,
            planned_date=when,
            source=EventSource.SCENARIO_SCHEDULE,
            source_handle=schedule.handle,
            description=schedule.description,
            expected_splits=expected,
            expected_amount=expected_amount,
            placeholder=schedule.placeholder,
        )

    actual_splits = _transaction_splits(actual)
    return PlannedEvent(
        key=key,
        planned_date=when,
        source=EventSource.SCENARIO_SCHEDULE,
        source_handle=schedule.handle,
        description=schedule.description,
        expected_splits=expected,
        expected_amount=(
            actual.planned_amount if actual.planned_amount is not None else expected_amount
        ),
        placeholder=schedule.placeholder,
        actual_transaction=actual.handle,
        actual_date=actual.post_date,
        actual_splits=actual_splits,
        actual_amount=_positive_total(actual_splits),
    )


def schedule_occurrence(
    scenario: Scenario | None,
    schedule: ScheduledTransaction | ScenarioSchedule,
    when: date,
    linked: dict[str, list[OccurrenceActual]],
    reporting_currency: str,
    today: date,
) -> PlannedEvent:
    """One occurrence of a book schedule, or of one that belongs to ``scenario``."""
    if isinstance(schedule, ScheduledTransaction):
        parts = tuple(linked.get(schedule.occurrence_key(when), ()))
        return _scheduled_event(schedule, when, parts, reporting_currency, today)
    assert scenario is not None
    found = linked.get(schedule.occurrence_key(scenario.handle, when))
    return _scenario_schedule_event(
        scenario, schedule, when, found[0].transaction if found else None
    )


def _scenario_scheduled_events(
    db: DbSQLite,
    scenario: Scenario,
    start: date,
    end: date,
) -> list[PlannedEvent]:
    linked = occurrence_actuals(db)
    found: list[PlannedEvent] = []
    for schedule in scenario.effective_schedule_overrides:
        if not schedule.enabled:
            continue
        for when in schedule.recurrence.occurrences(end, since=start):
            if when in schedule.skipped:
                continue
            key = schedule.occurrence_key(scenario.handle, when)
            parts = linked.get(key)
            try:
                event = _scenario_schedule_event(
                    scenario, schedule, when, parts[0].transaction if parts else None
                )
            except (FormulaError, ArithmeticError):
                # A formula that cannot be read here, such as one using ``price`` for
                # a security without a quote, plans nothing rather than failing.
                break
            found.append(event)
    return found


def _one_off_event(item: OneOff, index: int) -> PlannedEvent:
    split = PlannedSplit(item.account, item.amount)
    return PlannedEvent(
        key=f"one-off:{index}:{item.when.isoformat()}:{item.account}",
        planned_date=item.when,
        source=EventSource.ONE_OFF,
        source_handle=None,
        description=item.description or "One-off event",
        expected_splits=(split,),
        expected_amount=abs(item.amount),
        funded_from_cash=True,
    )


def scenario_events(
    db: DbSQLite,
    scenario: Scenario,
    start: date,
    end: date,
    *,
    remainders: bool = False,
) -> list[PlannedEvent]:
    """All transaction-like planning events for a scenario, in event-date order.

    ``remainders`` adds what is still expected of partly met occurrences
    (:func:`scheduled_events`), as Projection counts it.
    """
    replaced = {
        item.source_schedule
        for item in scenario.effective_schedule_overrides
        if item.source_schedule is not None
    }
    events = scheduled_events(
        db,
        start,
        end,
        exclude_handles=replaced,
        remainders=remainders,
    )
    events.extend(_scenario_scheduled_events(db, scenario, start, end))
    events.extend(
        _one_off_event(item, index)
        for index, item in enumerate(scenario.effective_one_offs)
        if start <= item.when <= end
    )
    events.extend(goal_purchase_events(db, scenario, start, end))
    events.extend(receivable_receipt_events(db, start, end, scenario))
    return sorted(events, key=lambda item: (item.when, item.planned_date, item.key))


def card_payment_event(card: Account, when: date, amount: Money, name: str) -> PlannedEvent:
    """A generated card payment: ``amount`` from the card's payment account."""
    payment_account = card.card.payment_account
    assert payment_account is not None
    return PlannedEvent(
        key=f"card-payment:{card.handle}:{when.isoformat()}",
        planned_date=when,
        source=EventSource.CARD_PAYMENT,
        description=f"{name} payment",
        expected_splits=(
            PlannedSplit(card.handle, amount),
            PlannedSplit(payment_account, -amount),
        ),
        expected_amount=amount,
        source_handle=card.handle,
    )


def recorded_event(transaction: Transaction) -> PlannedEvent:
    """A transaction already in the ledger, as the event the Projection counts."""
    splits = tuple(
        PlannedSplit(split.account, split.value, split.planning_flow, split.investment_activity)
        for split in transaction.splits
    )
    amount = _positive_total(splits)
    return PlannedEvent(
        key=f"recorded:{transaction.handle}",
        planned_date=transaction.post_date,
        source=EventSource.RECORDED,
        source_handle=None,
        description=transaction.description or "Recorded transaction",
        expected_splits=splits,
        expected_amount=amount,
        actual_transaction=transaction.handle,
        actual_date=transaction.post_date,
        actual_splits=splits,
        actual_amount=amount,
        expected_currency=transaction.currency,
        actual_currency=transaction.currency,
    )


def card_payment_dates(card: Account, start: date, end: date) -> list[date]:
    """Each of a card's payment days from ``start`` through ``end``."""
    day = card.card.payment_day
    if day is None:
        return []
    found = []
    month = date(start.year, start.month, 1)
    while month <= end:
        when = add_months(month, 0, day=day)
        if start <= when <= end:
            found.append(when)
        month = add_months(month, 1, day=1)
    return found


def plan_events(
    db: DbSQLite,
    scenario: Scenario | None,
    start: date,
    end: date,
    *,
    today: date | None = None,
) -> list[PlannedEvent]:
    """What the Plan counts from ``start`` through ``end``: the scenario's events (or
    the book's schedules), the card payments they lead to, and its drawdowns.

    They are the Projection's own planned events (``projection.plan_timeline``), from
    a run with no growth, inflation, interest, or return, so the Plan and the
    Projection never count different things."""
    from .projection import plan_timeline

    events = plan_timeline(db, scenario, start, end, today=today)
    paid = goal_payment_events(db, start, end)
    return sorted([*events, *paid], key=_in_order) if paid else events


def _in_order(event: PlannedEvent) -> tuple[date, date, str]:
    return (event.when, event.planned_date, event.key)


def goal_payment_events(db: DbSQLite, start: date, end: date) -> list[PlannedEvent]:
    """The payments matched to savings goals, as the Plan counts them: the goal was the
    plan for that spending, so each is planned on the day it was paid, up to the goal's
    target. The Projection counts the ledger's own transactions instead."""
    names = {goal.handle: goal.name for goal in db.iter_savings_goals()}
    reporting = reporting_currency_handle(db)
    found: list[PlannedEvent] = []
    for handle, payments in goal_payments(db).items():
        for item in payments:
            if not start <= item.when <= end or not item.amount:
                continue
            found.append(
                PlannedEvent(
                    key=f"{goal_key(handle)}:{item.transaction.handle}",
                    planned_date=item.when,
                    source=EventSource.GOAL,
                    source_handle=handle,
                    description=names[handle],
                    expected_splits=_goal_legs(item, item.covered),
                    expected_amount=item.covered,
                    actual_transaction=item.transaction.handle,
                    actual_date=item.when,
                    actual_splits=_goal_legs(item, item.amount),
                    actual_amount=item.amount,
                    expected_currency=reporting,
                    actual_currency=item.transaction.currency or reporting,
                    closed=True,
                )
            )
    return found


def _goal_legs(payment: GoalPayment, amount: Money) -> tuple[PlannedSplit, ...]:
    flows = {split.account: split.planning_flow for split in payment.transaction.splits}
    return tuple(
        PlannedSplit(account, value, flows.get(account))
        for account, value in payment.splits(amount)
    )


def receivable_receipt_events(
    db: DbSQLite, start: date, end: date, scenario: Scenario | None = None
) -> list[PlannedEvent]:
    """Reimbursements still expected, as one-off receipts on their expected dates.

    Each moves what the payer sends out of the receivable account into the cash
    account that paid the expense (``receivables.expected_receipt``), so the
    expected money counts as cash only from the day it is due. A disputed or overdue
    receivable is not counted on. A scenario may expect less, nothing, or another
    date (``reimbursement_outlook.scenario_receipts``); what it does not expect is
    written off on that date back into the expense, so the receivable still empties
    and the shortfall is a projected expense. These are expectations: they never
    post, and the actual reimbursement, once recorded, settles the receivable instead.
    """
    found: list[PlannedEvent] = []
    for item in scenario_receipts(db, scenario, start, end):
        receipt, receivable = item.receipt, item.receivable
        if receipt.expense_account is None:
            # A direct receivable (#378) has no expense to write off into: what a
            # scenario does not expect simply stays owed.
            if item.amount <= 0:
                continue
            splits = [
                PlannedSplit(receipt.cash_account, item.amount),
                PlannedSplit(receipt.account, -item.amount),
            ]
        else:
            splits = [PlannedSplit(receipt.account, -receipt.amount)]
            if item.amount > 0:
                splits.insert(0, PlannedSplit(receipt.cash_account, item.amount))
            if item.shortfall > 0:
                splits.append(PlannedSplit(receipt.expense_account, item.shortfall))
        description = (
            f"Expected from {receivable.payer}: {receivable.description}"
            if item.amount > 0
            else f"Not expected from {receivable.payer}: {receivable.description}"
        )
        found.append(
            PlannedEvent(
                key=f"receivable:{receivable.handle}:{item.when.isoformat()}",
                planned_date=item.when,
                source=EventSource.ONE_OFF,
                source_handle=None,
                description=description,
                expected_splits=tuple(splits),
                expected_amount=receipt.amount if receipt.expense_account else item.amount,
                placeholder=True,
            )
        )
    return found


def goal_purchase_events(
    db: DbSQLite, scenario: Scenario, start: date, end: date
) -> list[PlannedEvent]:
    """The purchases a scenario models for its savings goals, as one-off events.

    Each moves the goal's target (as the scenario sets it) out of the goal's account
    into the purchase account on the purchase date. It is a scenario estimate: it
    never posts, and like other one-offs its amount is not escalated.
    """
    found: list[PlannedEvent] = []
    paid = goal_payments(db) if scenario.effective_goal_overrides else {}
    for handle, override in scenario.effective_goal_overrides.items():
        if override.excluded or not override.purchases:
            continue
        assert override.purchase_on is not None and override.purchase_account is not None
        goal = db.get_savings_goal(handle)
        if goal is None or not goal.is_open(override.purchase_on):
            continue
        if not start <= override.purchase_on <= end:
            continue
        # What was already paid from the goal is in the ledger.
        spent = max(Money(0), money_sum(item.amount for item in paid.get(handle, ())))
        amount = (override.target_amount or goal.target_amount) - spent
        if amount <= 0:
            continue
        splits = (
            PlannedSplit(override.purchase_account, amount),
            PlannedSplit(goal.account, -amount),
        )
        found.append(
            PlannedEvent(
                key=f"goal-purchase:{scenario.handle}:{goal.handle}:{override.purchase_on}",
                planned_date=override.purchase_on,
                source=EventSource.ONE_OFF,
                source_handle=None,
                description=f"Buy: {goal.name}",
                expected_splits=splits,
                expected_amount=amount,
                placeholder=True,
            )
        )
    return found


def linked_actuals(db: DbSQLite) -> dict[str, list[OccurrenceActual]]:
    """Every transaction counting toward a scheduled occurrence, by occurrence key.

    Reading them scans the ledger, so a caller resolving many keys reads them once
    and passes the result to :func:`event_by_key`.
    """
    return occurrence_actuals(db)


def event_by_key(
    db: DbSQLite,
    key: str,
    linked: dict[str, list[OccurrenceActual]] | None = None,
    today: date | None = None,
) -> PlannedEvent | None:
    """Resolve a stable scheduled-occurrence key without scanning an arbitrary horizon.

    ``linked`` is :func:`linked_actuals` already read; without it the ledger is
    scanned for this one key.
    """
    prefix = "scheduled:"
    if not key.startswith(prefix):
        return None
    payload = key[len(prefix) :]
    try:
        handle, raw_date = payload.rsplit(":", 1)
        when = date.fromisoformat(raw_date)
    except ValueError:
        return None
    schedule = db.get_scheduled(handle)
    if schedule is None or when in schedule.skipped:
        return None
    if when not in schedule.recurrence.occurrences(when, since=when):
        return None
    parts = (linked if linked is not None else occurrence_actuals(db)).get(key, ())
    return _scheduled_event(schedule, when, tuple(parts), reporting_currency_handle(db), today)


def unresolved_events(
    db: DbSQLite,
    start: date,
    end: date,
) -> list[PlannedEvent]:
    """Scheduled occurrences that still expect something: not met, lapsed, or closed."""
    return [event for event in scheduled_events(db, start, end) if not event.closed]


def actualize_transaction(
    transaction: Transaction,
    event: PlannedEvent,
    class_of: Callable[[str], AccountClass | None] | None = None,
) -> Transaction:
    """Attach an actual transaction to one planned occurrence without losing estimate.

    The caller remains responsible for committing ``transaction``.  Snapshotting
    the expected amount means later edits to the schedule cannot rewrite history.
    Its plan legs are allocated to the occurrence in full;
    ``class_of`` (:func:`plan_allocations.account_classes`) says which legs are on
    income and expense accounts.
    """
    allocate_whole(
        transaction,
        event.key,
        event.planned_date,
        event.expected_amount,
        class_of or (lambda _handle: None),
    )
    transaction.planned_occurrence = event.key
    transaction.planned_for = event.planned_date
    transaction.planned_amount = event.expected_amount
    transaction.planning_resolution = PlanningResolution.MATCHED
    transaction.rejected_plan_occurrences.clear()
    planned_flows = {
        split.account: split.planning_flow
        for split in event.expected_splits
        if split.planning_flow is not None
    }
    planned_investment_activities = {
        split.account: split.investment_activity
        for split in event.expected_splits
        if split.investment_activity is not None
    }
    for split in transaction.splits:
        if split.planning_flow is None and split.account in planned_flows:
            split.planning_flow = planned_flows[split.account]
        if split.investment_activity is None and split.account in planned_investment_activities:
            split.investment_activity = planned_investment_activities[split.account]
    if event.source is EventSource.SCHEDULED:
        transaction.scheduled_from = event.source_handle
    return transaction


def reject_candidate(transaction: Transaction, event: PlannedEvent) -> Transaction:
    """Remember that ``event`` is not the plan occurrence resolved by ``transaction``."""
    if event.key not in transaction.rejected_plan_occurrences:
        transaction.rejected_plan_occurrences.append(event.key)
    return transaction


def skip_occurrence(db: DbSQLite, event: PlannedEvent) -> PlannedEvent:
    """Persist a per-occurrence skip on the event's owning schedule.

    Baseline scheduled events are updated in place. Scenario events are resolved
    by scenario and schedule handle so an alternate never mutates Base.
    """
    when = event.planned_date
    if event.source is EventSource.SCHEDULED:
        if event.source_handle is None:
            raise ValueError("scheduled event has no source handle")
        baseline_schedule = db.get_scheduled(event.source_handle)
        if baseline_schedule is None:
            raise ValueError("scheduled transaction no longer exists")
        baseline_schedule.skip(when)
        with db.transaction("Skip scheduled occurrence") as txn:
            db.commit_scheduled(baseline_schedule, txn)
        return event

    if event.source is EventSource.SCENARIO_SCHEDULE:
        # The event's key names the scenario it was planned in: the skip belongs to
        # that scenario, never to the parent it may inherit the estimate from.
        parts = event.key.split(":")
        planned_in = parts[1] if len(parts) > 2 and parts[0] == "scenario" else None
        scenarios = (
            [found] if planned_in and (found := db.get_scenario(planned_in)) else []
        ) or list(db.iter_scenarios())
        for scenario in scenarios:
            for scenario_schedule in scenario.effective_schedule_overrides:
                if scenario_schedule.handle != event.source_handle:
                    continue
                if scenario.is_inherited(
                    "schedule_overrides", item_key("schedule_overrides", scenario_schedule)
                ):
                    # Skipped here only: this scenario's own copy, skip and all.
                    scenario_schedule = ScenarioSchedule.from_dict(scenario_schedule.serialize())
                    scenario.schedule_overrides.append(scenario_schedule)
                if when not in scenario_schedule.skipped:
                    scenario_schedule.skipped.append(when)
                    scenario_schedule.skipped.sort()
                with db.transaction("Skip scenario scheduled occurrence") as txn:
                    db.commit_scenario(scenario, txn)
                return event
        raise ValueError("scenario scheduled transaction no longer exists")

    raise ValueError("this planned event cannot be skipped")


def mark_unexpected(transaction: Transaction) -> Transaction:
    """Explicitly classify an actual transaction as having no planned occurrence."""
    transaction.scheduled_from = None
    transaction.planned_occurrence = None
    transaction.planned_for = None
    transaction.planned_amount = None
    clear_allocations(transaction)
    transaction.planning_resolution = PlanningResolution.UNEXPECTED
    transaction.rejected_plan_occurrences.clear()
    return transaction


_WORD = re.compile(r"[a-z0-9]+")
_IGNORED_WORDS = frozenset({"the", "and", "for", "of", "to", "a", "an", "payment", "pay"})


def description_words(text: str) -> set[str]:
    """The words of a description that say something: three letters or more, and not
    one of the few that every payment shares."""
    return {
        word for word in _WORD.findall(text.lower()) if len(word) > 2 and word not in _IGNORED_WORDS
    }


def _category_keys(
    splits: Iterable[tuple[str, PlanningFlowKind | None]],
    class_of: Callable[[str], AccountClass | None],
) -> set[tuple[str, PlanningFlowKind | None]]:
    """What a set of legs is *for*: each income or expense account, and each planning
    purpose with the account it is on."""
    keys: set[tuple[str, PlanningFlowKind | None]] = set()
    for account, flow in splits:
        if class_of(account) in (AccountClass.INCOME, AccountClass.EXPENSE):
            keys.add((account, None))
        elif flow is not None:
            keys.add((account, flow))
    return keys


#: How far back an estimate's period may begin: a yearly estimate covers a year.
_LONGEST_PERIOD_DAYS = 366


def match_candidates(
    db: DbSQLite,
    transaction: Transaction,
    *,
    window_days: int = 7,
) -> list[MatchCandidate]:
    """Rank the open occurrences ``transaction`` could count toward.

    A commitment is a candidate within ``window_days`` of its date; an estimate
    whose period holds the transaction's date, or within the window of its date.
    An occurrence that shares no account at all, category or funding, is never one.
    Ranking is :attr:`MatchCandidate.sort_key`: deterministic and explainable, never
    fuzzy or learned.
    """
    if transaction.planning_resolution is PlanningResolution.UNEXPECTED:
        return []
    reporting_currency = reporting_currency_handle(db)
    actual_currency = transaction.currency or reporting_currency
    when = transaction.post_date
    start = when - timedelta(days=_LONGEST_PERIOD_DAYS)
    end = when + timedelta(days=window_days)
    actual_splits = _transaction_splits(transaction)
    actual_amount = _positive_total(actual_splits)
    actual_accounts = {split.account for split in actual_splits}
    class_of = account_classes(db)
    actual_categories = _category_keys(
        ((split.account, split.planning_flow) for split in actual_splits), class_of
    )
    category_accounts = {account for account, _flow in actual_categories}
    words = description_words(transaction.description)
    schedules = {schedule.handle: schedule for schedule in db.iter_scheduled()}
    candidates: list[MatchCandidate] = []
    for event in scheduled_events(db, start, end, include_actualized=True):
        # A transaction counting toward it in part may still count the rest.
        if not event.matchable or any(
            item.transaction.handle == transaction.handle and item.whole for item in event.actuals
        ):
            continue
        if event.expected_currency != actual_currency:
            continue
        if event.key in transaction.rejected_plan_occurrences:
            continue
        expected_accounts = {split.account for split in event.expected_splits}
        common = len(actual_accounts & expected_accounts)
        if common == 0:
            continue
        distance = abs((when - event.planned_date).days)
        schedule = schedules.get(event.source_handle or "")
        last = (
            period_end(schedule, event.planned_date)
            if event.placeholder and schedule is not None
            else None
        )
        inside = (last is not None and event.planned_date <= when <= last) or (
            not event.placeholder and distance <= window_days
        )
        if distance > window_days and not inside:
            continue
        expected_categories = _category_keys(
            ((split.account, split.planning_flow) for split in event.expected_splits), class_of
        )
        remaining = event.remaining_amount
        candidates.append(
            MatchCandidate(
                event=event,
                date_distance=distance,
                amount_difference=abs(actual_amount - event.expected_amount),
                common_accounts=common,
                same_category=bool(actual_categories & expected_categories),
                same_funding=bool(
                    (actual_accounts - category_accounts)
                    & (expected_accounts - {account for account, _ in expected_categories})
                ),
                in_period=inside,
                fits=actual_amount <= remaining,
                remaining_difference=abs(remaining - actual_amount),
                shared_words=len(words & description_words(event.description)),
                period_end=last,
            )
        )
    return sorted(candidates, key=lambda candidate: candidate.sort_key)
