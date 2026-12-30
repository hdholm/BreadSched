"""Multi-year cash-flow projection over a chronological planning-event stream.

Scheduled transactions and one-off plan items change state on their actual planned
dates; interest and investment assumptions accrue over the exact interval between
events. Months remain reporting buckets only.
"""

from __future__ import annotations

import json
import weakref
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Literal

from ..db.sqlite import DbSQLite
from ..lib.account import Account, AccountClass, AccountType, Depreciation
from ..lib.formula import FormulaError
from ..lib.money import Money, Rate, money_sum
from ..lib.recurrence import add_months
from ..lib.scenario import Assumptions, Drawdown, Scenario, ScenarioSchedule
from ..lib.schedule_versions import ScheduledVersion, VersionKind, amount_change_dates
from ..lib.scheduled import ScheduledTransaction, ScheduleGrowthPolicy
from ..lib.transaction import InvestmentActivityKind
from . import depreciation, investment, planning, share_prices, valuation
from . import schedule as schedule_engine
from .conversion import (
    ReportingConverter,
    UnconvertedActivity,
    conversion_notes,
    excluded_activity,
)
from .currency import commodity_fraction, reporting_fraction
from .escrow import recognition as escrow_recognition
from .goal_projection import project_goals
from .projection_result import (
    CashRunway,
    ComparisonRow,
    MonthLedger,
    MonthRow,
    Projection,
    ProjectionAccountDetail,
    ProjectionMonthDetail,
    ProjectionProgress,
    compare,
    projection_balances_chart,
    projection_chart,
    projection_events,
)
from .reimbursement_outlook import reimbursement_outlook

__all__ = [
    "CashRunway",
    "ComparisonRow",
    "MonthLedger",
    "MonthRow",
    "Projection",
    "ProjectionProgress",
    "ProjectionAccountDetail",
    "ProjectionMonthDetail",
    "compare",
    "explain_month",
    "project",
    "projected_account_names",
    "projection_balances_chart",
    "projection_chart",
    "projection_events",
]


def projected_account_names(db: DbSQLite, result: Projection) -> dict[str, str]:
    """Each projected investment and debt account's full name, for charts and tables."""
    handles = {
        handle
        for row in result.rows
        for handle in (*row.ledger.closing_holdings, *row.ledger.closing_liabilities)
    }
    return {handle: db.full_name(handle) for handle in handles}


_ONE = Decimal(1)
# Projection growth rates originate as finite-precision Decimals. Converting them
# directly to exact Money rationals and compounding forever lets denominators grow
# without bound, eventually making bigint gcd/multiplication dominate runtime.
# Keep eight decimal places of a currency unit internally (one hundred-thousandth
# of a cent) after each accrual step. This is far below display precision while
# bounding rational sizes for long event streams.
_PROJECTION_MONEY_DENOMINATOR = 100_000_000


ProgressCallback = Callable[[ProjectionProgress], None]


@dataclass(slots=True)
class _AssumptionTimeline:
    """Projection-local cache for dated assumptions and annual escalation.

    Scenario.assumptions_for() intentionally favors a simple domain API, but a
    projection can ask for assumptions thousands of times.  Build the change
    points once, then use binary search for O(log changes) lookups and O(1) annual
    escalation factors.
    """

    scenario: Scenario
    start: date
    end: date
    _points: list[date] = field(init=False, default_factory=list)
    _values: list[Assumptions] = field(init=False, default_factory=list)
    _income_factors: list[Decimal] = field(init=False, default_factory=list)
    _expense_factors: list[Decimal] = field(init=False, default_factory=list)
    _since: dict[tuple[str, date, int], Decimal] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        points = {self.start}
        for period in self.scenario.effective_assumption_periods:
            if self.start < period.start <= self.end:
                points.add(period.start)
            if period.end is not None:
                after = period.end + timedelta(days=1)
                if self.start < after <= self.end:
                    points.add(after)
        self._points = sorted(points)
        # The expensive overlay/sort happens once per actual change point, not once
        # per event or balance-accrual interval.
        self._values = [self.scenario.assumptions_for(point) for point in self._points]

        months = (self.end.year - self.start.year) * 12 + self.end.month - self.start.month
        max_years = max(0, months // 12)
        self._income_factors = [_ONE]
        self._expense_factors = [_ONE]
        for year in range(1, max_years + 1):
            anniversary = add_months(self.start.replace(day=1), year * 12, day=1)
            assumptions = self.at(anniversary)
            self._income_factors.append(
                self._income_factors[-1] * (_ONE + assumptions.income_growth.decimal)
            )
            self._expense_factors.append(
                self._expense_factors[-1] * (_ONE + assumptions.expense_inflation.decimal)
            )

    def at(self, when: date) -> Assumptions:
        index = bisect_right(self._points, when) - 1
        return self._values[max(0, index)]

    def boundaries_between(self, start: date, end: date) -> list[date]:
        left = bisect_right(self._points, start)
        right = bisect_right(self._points, end - timedelta(days=1))
        return self._points[left:right]

    def escalation(
        self, field_name: Literal["income_growth", "expense_inflation"], completed_years: int
    ) -> Decimal:
        factors = self._income_factors if field_name == "income_growth" else self._expense_factors
        return factors[min(max(0, completed_years), len(factors) - 1)]

    def escalation_since(
        self,
        field_name: Literal["income_growth", "expense_inflation"],
        anchor: date,
        when: date,
    ) -> Decimal:
        """Growth from ``anchor``, the date an amount was stated for, to ``when``: one
        year's rate, as assumed then, on each anniversary of its month."""
        first = max(anchor, self.start).replace(day=1)
        years = max(0, ((when.year - first.year) * 12 + when.month - first.month) // 12)
        if first == self.start.replace(day=1):
            return self.escalation(field_name, years)
        key = (field_name, first, years)
        factor = self._since.get(key)
        if factor is None:
            factor = _ONE
            for year in range(1, years + 1):
                rate = getattr(self.at(add_months(first, year * 12, day=1)), field_name)
                factor *= _ONE + rate.decimal
            self._since[key] = factor
        return factor


def _report_progress(
    callback: ProgressCallback | None, current: date, start: date, end: date, phase: str
) -> None:
    if callback is None:
        return
    span = max(1, (end - start).days)
    elapsed = min(span, max(0, (current - start).days))
    callback(ProjectionProgress(current=current, end=end, fraction=elapsed / span, phase=phase))


def explain_month(db: DbSQLite, result: Projection, index: int) -> ProjectionMonthDetail:
    """Explain the exact events, accruals, and account changes behind one month."""
    if index < 0 or index >= len(result.rows):
        raise IndexError(index)
    row = result.rows[index]
    ledger = row.ledger
    assumptions = result.scenario.assumptions_for(row.month)
    assumption_sources = result.scenario.assumption_sources(row.month)
    account_sources = result.scenario.account_assumption_sources(row.month)

    def rate_source(account: Account) -> str:
        if account.handle in assumptions.per_account:
            return account_sources.get(account.handle, result.scenario.name or "Scenario")
        if account.account_class is AccountClass.LIABILITY:
            return (
                "Account"
                if account.liability.annual_interest
                else assumption_sources["liability_interest"]
            )
        if account.depreciates or account.investment.annual_return:
            return "Account"
        if account.atype.is_investment:
            return assumption_sources["investment_return"]
        return "Not applicable"

    def account_name(handle: str) -> str:
        account = db.get_account(handle)
        return db.full_name(account) if account is not None else handle

    holding_handles = sorted(
        set(ledger.opening_holdings)
        | set(ledger.holding_movements)
        | set(ledger.holding_contributions)
        | set(ledger.investment_growth)
        | set(ledger.depreciation)
        | set(ledger.closing_holdings),
        key=account_name,
    )
    holdings: list[ProjectionAccountDetail] = []
    for handle in holding_handles:
        account = db.get_account(handle)
        rate = _resolve_rate(assumptions, account).decimal if account is not None else Decimal(0)
        detail = ProjectionAccountDetail(
            handle=handle,
            name=account_name(handle),
            opening=ledger.opening_holdings.get(handle, Money(0)),
            movement=ledger.holding_movements.get(handle, Money(0)),
            accrual=ledger.investment_growth.get(handle, Money(0))
            + ledger.depreciation.get(handle, Money(0)),
            closing=ledger.closing_holdings.get(handle, Money(0)),
            annual_rate=rate,
            annual_rate_source=rate_source(account) if account is not None else "Unavailable",
            activities={
                "contributions": ledger.holding_contributions.get(handle, Money(0)),
                "withdrawals": ledger.holding_withdrawals.get(handle, Money(0)),
                "retirement_distributions": ledger.retirement_distributions.get(handle, Money(0)),
                "investment_income": ledger.investment_income.get(handle, Money(0)),
                "fees": ledger.investment_fees.get(handle, Money(0)),
                "rollovers": ledger.holding_rollovers.get(handle, Money(0)),
            },
            price=ledger.closing_prices.get(handle),
            shares=ledger.closing_shares.get(handle),
            shares_moved=(
                ledger.shares_moved.get(handle, Money(0))
                if handle in ledger.closing_prices
                else None
            ),
        )
        if any((detail.opening, detail.movement, detail.accrual, detail.closing)):
            holdings.append(detail)

    liability_handles = sorted(
        set(ledger.opening_liabilities)
        | set(ledger.liability_movements)
        | set(ledger.liability_interest)
        | set(ledger.closing_liabilities),
        key=account_name,
    )
    liabilities: list[ProjectionAccountDetail] = []
    for handle in liability_handles:
        account = db.get_account(handle)
        rate = _resolve_rate(assumptions, account).decimal if account is not None else Decimal(0)
        movement = ledger.liability_movements.get(handle)
        if movement is None:
            movement = -ledger.debt_payments.get(handle, Money(0))
        detail = ProjectionAccountDetail(
            handle=handle,
            name=account_name(handle),
            opening=ledger.opening_liabilities.get(handle, Money(0)),
            movement=movement,
            accrual=ledger.liability_interest.get(handle, Money(0)),
            closing=ledger.closing_liabilities.get(handle, Money(0)),
            annual_rate=rate,
            annual_rate_source=rate_source(account) if account is not None else "Unavailable",
        )
        if any((detail.opening, detail.movement, detail.accrual, detail.closing)):
            liabilities.append(detail)

    return ProjectionMonthDetail(
        index=index,
        month=row.month,
        label=row.label,
        cash_open=ledger.opening_cash,
        cash_flow=ledger.cash_flow,
        cash_interest=ledger.cash_interest,
        cash_close=ledger.closing_cash,
        income=row.income,
        expense=row.expense,
        holdings_open=ledger.holdings_open,
        holding_movements=money_sum(ledger.holding_movements.values()),
        holding_contributions=money_sum(ledger.holding_contributions.values()),
        holding_withdrawals=money_sum(ledger.holding_withdrawals.values()),
        retirement_distributions=money_sum(ledger.retirement_distributions.values()),
        investment_income=money_sum(ledger.investment_income.values()),
        investment_fees=money_sum(ledger.investment_fees.values()),
        holding_rollovers=money_sum(
            amount for amount in ledger.holding_rollovers.values() if amount > 0
        ),
        investment_growth=money_sum(ledger.investment_growth.values()),
        depreciation=money_sum(ledger.depreciation.values()),
        holdings_close=ledger.holdings_close,
        liabilities_open=ledger.liabilities_open,
        liability_movements=money_sum(item.movement for item in liabilities),
        liability_interest=money_sum(ledger.liability_interest.values()),
        liabilities_close=ledger.liabilities_close,
        net_worth=row.net_worth,
        assumptions=assumptions,
        assumption_sources=assumption_sources,
        events=tuple(ledger.events),
        holdings=tuple(holdings),
        liabilities=tuple(liabilities),
        escrow_explanations=tuple(ledger.escrow_explanations),
    )


# ---------------------------------------------------------------------- rates


def _resolve_rate(
    assumptions: Assumptions,
    account: Account,
    *,
    schedule_driven_liabilities: set[str] | None = None,
) -> Rate:
    """Resolve one account's projection rate.

    A liability whose interest is already represented by a formula schedule must
    not also accrue the scenario's generic liability rate.  This matters both for
    loans created by BreadSched and imported GnuCash loans.
    """
    if (
        account.account_class is AccountClass.LIABILITY
        and schedule_driven_liabilities
        and account.handle in schedule_driven_liabilities
    ):
        return Rate(0)
    if account.handle in assumptions.per_account:
        return assumptions.per_account[account.handle]
    if account.account_class is AccountClass.LIABILITY:
        return (
            Rate(account.liability.annual_interest)
            if account.liability.annual_interest
            else assumptions.liability_interest
        )
    if account.depreciates:
        return Rate(-account.depreciation.annual_rate)
    if account.investment.annual_return:
        return Rate(account.investment.annual_return)
    if account.atype.is_investment:
        return assumptions.investment_return
    return Rate(0)


@dataclass(slots=True)
class _EventMonthFlows:
    """Effects accumulated while exact dated events are processed."""

    income: Money = field(default_factory=lambda: Money(0))
    expense: Money = field(default_factory=lambda: Money(0))
    #: Holdings below zero, which earn no return (named once in the warnings).
    below_zero: set[str] = field(default_factory=set)
    #: Shares each security holding bought (positive) or sold this month.
    shares_moved: dict[str, Money] = field(default_factory=dict)
    cash_flow: Money = field(default_factory=lambda: Money(0))
    cash_interest: Money = field(default_factory=lambda: Money(0))
    holding_movements: dict[str, Money] = field(default_factory=dict)
    holding_contributions: dict[str, Money] = field(default_factory=dict)
    holding_withdrawals: dict[str, Money] = field(default_factory=dict)
    retirement_distributions: dict[str, Money] = field(default_factory=dict)
    investment_income: dict[str, Money] = field(default_factory=dict)
    investment_fees: dict[str, Money] = field(default_factory=dict)
    holding_rollovers: dict[str, Money] = field(default_factory=dict)
    investment_growth: dict[str, Money] = field(default_factory=dict)
    #: What assets that lose value over time lost (negative).
    depreciation: dict[str, Money] = field(default_factory=dict)
    liability_interest: dict[str, Money] = field(default_factory=dict)
    liability_movements: dict[str, Money] = field(default_factory=dict)
    debt_payments: dict[str, Money] = field(default_factory=dict)
    events: list[planning.PlannedEvent] = field(default_factory=list)
    escrow_explanations: list[str] = field(default_factory=list)


def _period_growth_rate(annual: Rate | Decimal, days: int) -> Rate:
    """Effective growth over ``days`` using an actual/365 convention."""
    value = annual.decimal if isinstance(annual, Rate) else annual
    if days <= 0 or value == 0:
        return Rate(0)
    if value <= -1:
        raise ValueError("annual rate must be greater than -100%")
    return Rate((_ONE + value) ** (Decimal(days) / Decimal(365)) - _ONE)


def _advance_event_state(
    timeline: _AssumptionTimeline,
    accounts: dict[str, Account],
    start: date,
    end: date,
    cash: Money,
    holdings: dict[str, Money],
    debts: dict[str, Money],
    flows: _EventMonthFlows,
    schedule_driven_liabilities: set[str],
    prices: dict[str, Money] | None = None,
) -> Money:
    """Accrue state from one event date to the next without inventing cash events.

    ``prices`` holds the modeled price of each security holding; it grows at the
    holding's own rate, so a holding's value stays its shares times that price."""
    points = [start, *timeline.boundaries_between(start, end), end]
    for left, right in zip(points, points[1:], strict=False):
        days = (right - left).days
        if days <= 0:
            continue
        assumptions = timeline.at(left)

        cash_rate = _period_growth_rate(assumptions.cash_interest, days)
        cash_growth = (
            (cash * cash_rate).quantize(_PROJECTION_MONEY_DENOMINATOR) if cash_rate else Money(0)
        )
        cash = cash + cash_growth
        flows.cash_interest = flows.cash_interest + cash_growth

        for handle, balance in list(holdings.items()):
            account = accounts[handle]
            rate = _period_growth_rate(
                _resolve_rate(
                    assumptions,
                    account,
                    schedule_driven_liabilities=schedule_driven_liabilities,
                ),
                days,
            )
            # A security's modeled price grows with the market, whatever is held.
            price_rate = rate
            if rate and balance < 0:
                # Below zero, a holding has nothing invested to earn on: compounding
                # it would make a higher return lower the projection.
                if not account.depreciates:
                    flows.below_zero.add(handle)
                rate = Rate(0)
            growth = (balance * rate).quantize(_PROJECTION_MONEY_DENOMINATOR) if rate else Money(0)
            holdings[handle] = balance + growth
            accrued = flows.depreciation if account.depreciates else flows.investment_growth
            accrued[handle] = accrued.get(handle, Money(0)) + growth
            if prices is not None and handle in prices and price_rate:
                prices[handle] = (prices[handle] + prices[handle] * price_rate).quantize(
                    _PROJECTION_MONEY_DENOMINATOR
                )

        for handle, owed in list(debts.items()):
            account = accounts[handle]
            rate = _period_growth_rate(
                _resolve_rate(
                    assumptions,
                    account,
                    schedule_driven_liabilities=schedule_driven_liabilities,
                ),
                days,
            )
            charge = (
                (owed * rate).quantize(_PROJECTION_MONEY_DENOMINATOR)
                if (rate and owed > 0)
                else Money(0)
            )
            debts[handle] = owed + charge
            flows.liability_interest[handle] = (
                flows.liability_interest.get(handle, Money(0)) + charge
            )
    return cash


@dataclass(frozen=True, slots=True)
class _ScheduleGrowth:
    """How one schedule's amounts grow, and when its planned changes restate them."""

    policy: ScheduleGrowthPolicy
    versions: tuple[ScheduledVersion, ...]
    #: When its ``from`` versions change its amounts (``amount_change_dates``).
    changes: tuple[date, ...]

    def anchor(self, planned: date) -> date | None:
        """The last change of its amounts going forward by ``planned``, if any."""
        return max((start for start in self.changes if start <= planned), default=None)

    def stated(self, planned: date) -> bool:
        """Whether a ``once`` version states the amounts of the occurrence on ``planned``."""
        return any(
            item.kind is VersionKind.ONCE and item.applies(planned) and item.states_amounts
            for item in self.versions
        )


def _event_escalation_factor(
    scenario: Scenario,
    timeline: _AssumptionTimeline,
    event: planning.PlannedEvent,
    accounts: dict[str, Account],
    schedule_growth: dict[str, _ScheduleGrowth],
    formula_schedule_handles: set[str],
) -> Decimal:
    """Return the scenario escalation applied to one unresolved schedule event.

    Scheduled transactions are balanced financial events, so income growth or
    expense inflation must scale the whole transaction rather than only the
    category leg.  Actualized events are ledger facts and one-off scenario events
    already state their intended amount, so neither is escalated.

    A schedule with formula legs, such as an imported loan payment, grows only its
    fixed legs (:func:`_escalated_amounts`): its escrow grows, its ``ipmt`` and
    ``ppmt`` legs stay as the loan computes them. Automatically, its fixed legs
    grow with income if one is income and with expense inflation otherwise.

    A planned change states the amounts from its date, so growth stops there and
    starts again: a schedule's ``from`` version applies as written on its date and
    grows on that date's anniversaries, not the projection's. One that leaves the
    amounts alone (another account, a memo) does not interrupt growth. A ``once`` version that
    states its amounts is that occurrence exactly, never grown; the next occurrence grows
    as if it had not been there. A ``month`` version adjusts whatever is in force.
    """
    if (
        event.source not in (planning.EventSource.SCHEDULED, planning.EventSource.SCENARIO_SCHEDULE)
        or event.status is planning.EventStatus.ACTUALIZED
    ):
        return _ONE

    source_handle = event.source_handle
    if source_handle is None:
        return _ONE

    growth = schedule_growth.get(source_handle)
    policy = growth.policy if growth is not None else ScheduleGrowthPolicy.AUTO
    if policy is ScheduleGrowthPolicy.NONE:
        return _ONE
    if growth is not None and growth.stated(event.planned_date):
        return _ONE
    formula = source_handle in formula_schedule_handles
    legs = event.expected_splits
    if formula:
        growing = _growing_legs(legs, accounts)
        if not growing:
            return _ONE
        legs = tuple(legs[index] for index in growing)
    classes = {
        account.account_class
        for split in legs
        if (account := accounts.get(split.account)) is not None
    }
    if policy is ScheduleGrowthPolicy.INCOME:
        field: Literal["income_growth", "expense_inflation"] = "income_growth"
    elif policy is ScheduleGrowthPolicy.INFLATION:
        field = "expense_inflation"
    elif AccountClass.INCOME in classes:
        # Gross-to-net payroll has both income and expense legs.  In automatic
        # mode the presence of income makes the whole balanced event grow with
        # income, including withholding and the net deposit.
        field = "income_growth"
    elif AccountClass.EXPENSE in classes or formula:
        # A formula schedule's fixed legs beside its loan legs are costs: escrow
        # for taxes and insurance, a fee.
        field = "expense_inflation"
    else:
        return _ONE

    changed = growth.anchor(event.planned_date) if growth is not None else None
    anchor = scenario.start if changed is None else max(changed, scenario.start)
    return timeline.escalation_since(field, anchor, event.when)


def _paying_leg(
    splits: Sequence[planning.PlannedSplit], accounts: dict[str, Account]
) -> int | None:
    """The leg that pays a formula schedule: its spendable-cash leg (the largest, if
    it has several), else a fixed leg in a liability account (the card it is
    charged to); None when it has neither."""
    best: int | None = None
    best_key: tuple[int, Money] | None = None
    for index, split in enumerate(splits):
        account = accounts.get(split.account)
        if account is None:
            continue
        if account.is_spendable_cash:
            rank = 2
        elif account.account_class is AccountClass.LIABILITY and not split.formula:
            rank = 1
        else:
            continue
        key = (rank, abs(split.amount))
        if best_key is None or key > best_key:
            best, best_key = index, key
    return best


def _growing_legs(
    splits: Sequence[planning.PlannedSplit], accounts: dict[str, Account]
) -> list[int]:
    """The legs of a formula schedule that growth scales: its fixed amounts, other
    than its paying leg (:func:`_paying_leg`) and any loan's; none without a
    paying leg to pay what they grow by."""
    payer = _paying_leg(splits, accounts)
    if payer is None:
        return []
    return [
        index
        for index, split in enumerate(splits)
        if index != payer
        and not split.formula
        and (account := accounts.get(split.account)) is not None
        and account.account_class is not AccountClass.LIABILITY
    ]


def _escalated_amounts(
    event: planning.PlannedEvent,
    factor: Decimal,
    accounts: dict[str, Account],
    formula_schedule_handles: set[str],
) -> list[Money]:
    """Each of ``event``'s legs with the scenario's growth applied (unrounded).

    Every leg of an ordinary schedule scales alike. A formula schedule's fixed legs
    scale (:func:`_growing_legs`) and its paying leg pays the difference, so the
    payment stays balanced while its loan legs stay as the loan computes them.
    """
    splits = event.splits
    amounts = [split.amount for split in splits]
    if factor == _ONE:
        return amounts
    if event.source_handle not in formula_schedule_handles:
        return [amount * factor for amount in amounts]
    payer = _paying_leg(splits, accounts)
    for index in _growing_legs(splits, accounts):
        assert payer is not None
        grown = amounts[index] * factor
        amounts[payer] = amounts[payer] - (grown - amounts[index])
        amounts[index] = grown
    return amounts


def _record_holding_activity(
    db: DbSQLite,
    account: Account,
    amount: Money,
    kind: InvestmentActivityKind | None,
    flows: _EventMonthFlows,
) -> None:
    """Attribute a signed holding movement without changing its ledger effect."""
    flows.holding_movements[account.handle] = (
        flows.holding_movements.get(account.handle, Money(0)) + amount
    )
    if not account.atype.is_investment:
        return
    if kind is None:
        if amount > 0:
            kind = InvestmentActivityKind.CONTRIBUTION
        elif investment.retirement_context(db, account):
            kind = InvestmentActivityKind.RETIREMENT_DISTRIBUTION
        else:
            kind = InvestmentActivityKind.WITHDRAWAL

    if kind is InvestmentActivityKind.CONTRIBUTION:
        target, reported = flows.holding_contributions, amount
    elif kind is InvestmentActivityKind.WITHDRAWAL:
        target, reported = flows.holding_withdrawals, -amount
    elif kind is InvestmentActivityKind.RETIREMENT_DISTRIBUTION:
        target, reported = flows.retirement_distributions, -amount
    elif kind in {InvestmentActivityKind.DIVIDEND, InvestmentActivityKind.INTEREST}:
        target, reported = flows.investment_income, amount
    elif kind is InvestmentActivityKind.FEE:
        target, reported = flows.investment_fees, -amount
    else:
        target, reported = flows.holding_rollovers, amount
    target[account.handle] = target.get(account.handle, Money(0)) + reported


def _apply_event(
    db: DbSQLite,
    result: Projection,
    scenario: Scenario,
    timeline: _AssumptionTimeline,
    event: planning.PlannedEvent,
    accounts: dict[str, Account],
    cash: Money,
    holdings: dict[str, Money],
    costs: dict[str, Money],
    debts: dict[str, Money],
    flows: _EventMonthFlows,
    schedule_growth: dict[str, _ScheduleGrowth],
    formula_schedule_handles: set[str],
    fraction: int,
) -> Money:
    """Apply one event's effective splits to financial state on its exact date."""
    flows.events.append(event)
    factor = _event_escalation_factor(
        scenario, timeline, event, accounts, schedule_growth, formula_schedule_handles
    )
    amounts = _escalated_amounts(event, factor, accounts, formula_schedule_handles)
    escrow_before = {
        split.account: holdings.get(split.account, Money(0))
        for split in event.splits
        if (account := accounts.get(split.account)) is not None
        and account.atype is AccountType.ESCROW
    }
    for planned_split, escalated in zip(event.splits, amounts, strict=True):
        account = accounts.get(planned_split.account)
        if account is None or account.planning.exclude_from_projection:
            continue
        amount = escalated.quantize(fraction)
        cls = account.account_class

        if cls is AccountClass.INCOME:
            flows.income = flows.income + (amount if event.funded_from_cash else -amount)
            if event.funded_from_cash:
                cash = cash + amount
                flows.cash_flow = flows.cash_flow + amount
        elif cls is AccountClass.EXPENSE:
            flows.expense = flows.expense + amount
            if event.funded_from_cash:
                cash = cash - amount
                flows.cash_flow = flows.cash_flow - amount
        elif account.is_spendable_cash:
            cash = cash + amount
            flows.cash_flow = flows.cash_flow + amount
        elif cls is AccountClass.ASSET:
            held = holdings.get(account.handle, Money(0))
            holdings[account.handle] = held + amount
            if account.depreciates:
                # Taking out part of what it cost takes out that part of its value: the
                # rest of the cost was already lost to depreciation, so it is given back.
                cost = costs.get(account.handle, Money(0))
                left = depreciation.after_posting(held, cost, amount).quantize(fraction)
                costs[account.handle] = cost + amount
                holdings[account.handle] = left
                if given_back := left - held - amount:
                    flows.depreciation[account.handle] = (
                        flows.depreciation.get(account.handle, Money(0)) + given_back
                    )
            _record_holding_activity(
                db,
                account,
                amount,
                planned_split.investment_activity,
                flows,
            )
            if event.funded_from_cash:
                cash = cash - amount
                flows.cash_flow = flows.cash_flow - amount
        elif cls is AccountClass.LIABILITY:
            # Ledger split sign is opposite the natural debt balance: a positive
            # split pays principal down; a negative split borrows more.
            movement = -amount
            debts[account.handle] = debts.get(account.handle, Money(0)) + movement
            flows.liability_movements[account.handle] = (
                flows.liability_movements.get(account.handle, Money(0)) + movement
            )
            if amount > 0:
                flows.debt_payments[account.handle] = (
                    flows.debt_payments.get(account.handle, Money(0)) + amount
                )
            if event.funded_from_cash:
                cash = cash - amount
                flows.cash_flow = flows.cash_flow - amount
    effective_legs = (
        (split.account, escalated.quantize(fraction))
        for split, escalated in zip(event.splits, amounts, strict=True)
    )
    escrow = escrow_recognition(effective_legs, accounts)
    flows.expense = flows.expense + escrow.planning_expense_adjustment
    for message in escrow.explanations(accounts):
        if message not in flows.escrow_explanations:
            flows.escrow_explanations.append(message)
    for handle in escrow.movements:
        balance = holdings.get(handle, Money(0))
        before = escrow_before.get(handle, Money(0))
        if balance < 0 and (before >= 0 or balance < before):
            account = accounts[handle]
            _warn_once(
                result,
                f"escrow account {account.name!r} falls below zero by "
                f"{(-balance).format()} after {event.description!r} on "
                f"{event.when:%Y-%m-%d}; the event remains included and the "
                "shortfall is visible in projected holdings",
            )
    return cash


def _whole(amount: Money, fraction: int) -> Money:
    """``amount`` in whole units of ``fraction``, rounded down; never below zero."""
    return Money(max(amount.numerator * fraction // amount.denominator, 0), fraction)


def _within_holdings(
    event: planning.PlannedEvent,
    amounts: list[Money],
    accounts: dict[str, Account],
    holdings: dict[str, Money],
    fraction: int,
) -> tuple[planning.PlannedEvent, Account] | None:
    """``event`` scaled down to withdraw no more than an investment account holds.

    A planned withdrawal cannot take money an investment or retirement account no
    longer has: the one that empties it takes what is left, and later ones move
    nothing. Every leg is scaled alike, so what reaches cash shrinks with it.
    Returns the scaled event and the account that limits it, or ``None`` when the
    event fits (recorded transactions are never passed here). The limit is in
    whole units of ``fraction``, as each leg is applied. ``amounts`` are its legs
    with growth applied (:func:`_escalated_amounts`).
    """
    ratio: Fraction | None = None
    limiting: Account | None = None
    for split, escalated in zip(event.splits, amounts, strict=True):
        account = accounts.get(split.account)
        if (
            account is None
            or not account.atype.is_investment
            or account.planning.exclude_from_projection
        ):
            continue
        wanted = -escalated
        if wanted <= 0:
            continue
        # Whole units of ``fraction``, rounded down, so the leg as applied never
        # takes a fraction of a cent more than is held.
        available = _whole(holdings.get(account.handle, Money(0)), fraction)
        if available >= wanted:
            continue
        share = available / wanted
        if ratio is None or share < ratio:
            ratio, limiting = share, account
    if ratio is None or limiting is None:
        return None
    splits = tuple(replace(split, amount=split.amount * ratio) for split in event.splits)
    return (
        replace(
            event,
            expected_splits=splits,
            expected_amount=event.expected_amount * ratio,
        ),
        limiting,
    )


def _drawdown_date(drawdown: Drawdown, month: date) -> date | None:
    """The day in ``month`` a drawdown withdraws on, or ``None`` if it is inactive."""
    last = (add_months(month, 1, day=1) - timedelta(days=1)).day
    when = month.replace(day=min(drawdown.start.day, last))
    return when if drawdown.active(when) else None


class _Drawdowns:
    """Sizes each scenario drawdown from the projected state on its withdrawal date."""

    def __init__(
        self,
        db: DbSQLite,
        result: Projection,
        scenario: Scenario,
        timeline: _AssumptionTimeline,
        accounts: dict[str, Account],
        fraction: int,
    ) -> None:
        self.db = db
        self.result = result
        self.scenario = scenario
        self.timeline = timeline
        self.accounts = accounts
        self.fraction = fraction
        # Escalation applied so far: (anniversaries counted, factor).
        self._escalation: dict[str, tuple[int, Decimal]] = {}
        self._depleted: set[str] = set()
        self._started: set[str] = set()

    def due(self, month: date) -> list[tuple[date, Drawdown]]:
        found: list[tuple[date, Drawdown]] = []
        for drawdown in self.scenario.effective_drawdowns:
            when = _drawdown_date(drawdown, month)
            if when is not None:
                found.append((when, drawdown))
        return found

    def _factor(self, drawdown: Drawdown, when: date) -> Decimal:
        years = (when.year - drawdown.start.year) - (
            (when.month, when.day) < (drawdown.start.month, drawdown.start.day)
        )
        counted, factor = self._escalation.get(drawdown.handle, (0, _ONE))
        while counted < years:
            counted += 1
            anniversary = add_months(drawdown.start, counted * 12)
            rate = self.timeline.at(max(anniversary, self.timeline.start)).expense_inflation
            factor = factor * (_ONE + rate.decimal)
        self._escalation[drawdown.handle] = (counted, factor)
        return factor

    def event(
        self, drawdown: Drawdown, when: date, holdings: dict[str, Money]
    ) -> planning.PlannedEvent | None:
        account = self.accounts.get(drawdown.account)
        into = self.accounts.get(drawdown.into)
        if account is None or account.handle not in holdings:
            _warn_once(
                self.result,
                "a drawdown's account is not a projected holding; its withdrawals are left out",
            )
            return None
        if into is None or not into.is_spendable_cash:
            _warn_once(
                self.result,
                f"a drawdown from {account.name!r} pays into an account that is not "
                "projected spendable cash; its withdrawals are left out",
            )
            return None
        # What it holds, in whole cents, so the withdrawal applied never overdraws it.
        balance = _whole(holdings[account.handle], self.fraction)
        if drawdown.annual_rate is not None:
            wanted = balance * (drawdown.annual_rate / 12)
        elif drawdown.annual_amount is not None:
            factor = self._factor(drawdown, when) if drawdown.escalate else _ONE
            wanted = (drawdown.annual_amount / 12) * factor
        else:
            return None
        wanted = wanted.quantize(self.fraction)
        amount = min(wanted, balance) if balance > 0 else Money(0)
        if amount > 0 and drawdown.handle not in self._started:
            self._started.add(drawdown.handle)
            # One already under way when the projection opens does not start in it.
            if (when.year, when.month) == (drawdown.start.year, drawdown.start.month):
                self.result.withdrawals.append((account.name, when))
        if amount < wanted:
            if drawdown.handle not in self._depleted:
                self._depleted.add(drawdown.handle)
                self.result.depletions.append((account.name, when))
            _warn_once(
                self.result,
                f"the drawdown from {account.name!r} runs out of money on "
                f"{when:%Y-%m-%d}; later withdrawals take only what is left",
            )
        if amount <= 0:
            return None
        return planning.PlannedEvent(
            key=f"drawdown:{self.scenario.handle}:{drawdown.handle}:{when.isoformat()}",
            planned_date=when,
            source=planning.EventSource.ONE_OFF,
            description=f"Drawdown from {account.name}",
            expected_splits=(
                planning.PlannedSplit(into.handle, amount),
                planning.PlannedSplit(account.handle, -amount),
            ),
            expected_amount=amount,
            placeholder=True,
        )


def _project_events(
    db: DbSQLite,
    scenario: Scenario,
    progress: ProgressCallback | None = None,
    *,
    today: date | None = None,
    flat: bool = False,
) -> Projection:
    """Project scheduled/one-off events chronologically; months are display buckets.

    ``flat`` runs it with no growth, inflation, interest, or return at all, for the
    Plan (``plan_timeline``)."""
    result = Projection(scenario=scenario)
    start = scenario.start.replace(day=1)
    end_exclusive = add_months(start, scenario.months, day=1)
    end = end_exclusive - timedelta(days=1)
    day_before = start - timedelta(days=1)
    today = today or date.today()
    timeline = _AssumptionTimeline(_flat_scenario(scenario) if flat else scenario, start, end)
    fraction = reporting_fraction(db)
    # Foreign values use the quote known on the opening valuation date, once.
    converter = ReportingConverter(db, day_before)
    unconverted: list[UnconvertedActivity] = []

    cash = Money(0)
    holdings: dict[str, Money] = {}
    #: What each depreciating holding cost, for a sale to take out.
    costs: dict[str, Money] = {}
    debts: dict[str, Money] = {}
    accounts: dict[str, Account] = {}
    #: Each security holding's modeled price per share and the shares it holds.
    prices: dict[str, Money] = {}
    shares: dict[str, Money] = {}
    #: The smallest unit of each security, to which shares bought or sold round.
    share_units: dict[str, int] = {}
    for account in db.iter_accounts():
        if account.is_root or account.placeholder or account.planning.exclude_from_projection:
            continue
        accounts[account.handle] = _without_rates(account) if flat else account
        opening = scenario.effective_opening_overrides.get(account.handle)
        cost = opening
        if opening is None:
            valued = valuation.account_value(db, account, as_of=day_before)
            opening = valued.total
            cost = valued.cost
            if valued.missing_quote and valued.currency is not None:
                # A foreign-currency balance without a quote is not reporting money.
                unconverted.append(
                    UnconvertedActivity(
                        "balance",
                        day_before,
                        db.full_name(account),
                        opening,
                        valued.currency.handle,
                        (account.handle,),
                    )
                )
                opening = Money(0)
        if account.is_spendable_cash:
            cash = cash + opening
        elif account.account_class is AccountClass.ASSET:
            holdings[account.handle] = opening
            if account.atype.is_investment:
                result.investments.add(account.handle)
            costs[account.handle] = cost if cost is not None else opening
            opening_price = share_prices.share_values(db, account.handle, day_before)
            if opening_price.get("price"):
                # A security holding: its value is its shares at a modeled price,
                # which starts at the latest quote and grows with the holding.
                prices[account.handle] = opening_price["price"]
                share_units[account.handle] = (
                    commodity_fraction(db, account.commodity) if account.commodity else 1
                )
                shares[account.handle] = _div(opening, opening_price["price"]).quantize(
                    share_units[account.handle]
                )
        elif account.account_class is AccountClass.LIABILITY:
            debts[account.handle] = opening
            if account.atype is not AccountType.CREDIT:
                result.loans[account.handle] = account.name

    formula_schedule_handles: set[str] = set()
    schedule_growth: dict[str, _ScheduleGrowth] = {}
    schedule_driven_liabilities: set[str] = set()

    def record_formula_schedule(
        scheduled_tx: ScheduledTransaction | ScenarioSchedule,
    ) -> None:
        schedule_growth[scheduled_tx.handle] = _ScheduleGrowth(
            scheduled_tx.growth_policy,
            tuple(scheduled_tx.versions),
            amount_change_dates(scheduled_tx),
        )
        if not any(split.formula for split in scheduled_tx.splits):
            return
        formula_schedule_handles.add(scheduled_tx.handle)
        for split in scheduled_tx.splits:
            liability_account = accounts.get(split.account)
            if (
                liability_account is not None
                and liability_account.account_class is AccountClass.LIABILITY
            ):
                schedule_driven_liabilities.add(liability_account.handle)

    for scheduled_tx in db.iter_scheduled():
        if not scheduled_tx.usable:
            reason = scheduled_tx.unsupported_reason or scheduled_tx.formula_problem()
            _warn_once(
                result,
                f"scheduled transaction {scheduled_tx.name!r} is preserved but excluded "
                f"from projection: {reason}",
            )
            continue
        record_formula_schedule(scheduled_tx)
    for scenario_schedule in scenario.effective_schedule_overrides:
        record_formula_schedule(scenario_schedule)

    # Schedules whose amounts use ``price`` or ``shares``: each occurrence is
    # re-evaluated when it happens, at the modeled price and the shares then held.
    # The modeled price already grows, so the schedule is never escalated as well.
    priced: dict[str, tuple[ScheduledTransaction | ScenarioSchedule, str]] = {}
    replaced = {
        item.source_schedule
        for item in scenario.effective_schedule_overrides
        if item.source_schedule is not None
    }
    candidates: list[ScheduledTransaction | ScenarioSchedule] = [
        *(item for item in db.iter_scheduled() if item.handle not in replaced),
        *scenario.effective_schedule_overrides,
    ]
    for candidate in candidates:
        if not share_prices.uses_share_names(candidate.splits, candidate.versions):
            continue
        leg = share_prices.security_leg(db, candidate)
        if leg is not None and leg in prices:
            priced[candidate.handle] = (candidate, leg)
            formula_schedule_handles.add(candidate.handle)

    _report_progress(progress, start, start, end, "Preparing events")
    schedules_by_handle: dict[str, ScheduledTransaction | ScenarioSchedule] = {
        **{item.handle: item for item in db.iter_scheduled()},
        **{item.handle: item for item in scenario.effective_schedule_overrides},
    }
    scheduled_all = planning.scenario_events(db, scenario, start, end, remainders=True)
    # What the scenario plans, every estimate's occurrence included: the Plan.
    result.planned_events = [event for event in scheduled_all if event.remainder_of is None]
    listed = {event.key: index for index, event in enumerate(result.planned_events)}
    emptied: set[str] = set()
    planned = [
        event
        for event in scheduled_all
        if not _lapsed_estimate(event, scenario, schedules_by_handle, today)
    ]
    # What the ledger already holds after the opening date counts as it happened:
    # every transaction no planned event counts as its actual (a payment or a loan
    # paid off by hand, or one entered ahead for a later date). A projection that
    # starts in the past, as Base does on 1 January, then reaches each account's
    # ledger balance by today instead of carrying the opening balance forward.
    counted = {
        handle
        for event in planned
        for handle in (
            event.actual_transaction,
            *(actual.transaction.handle for actual in event.actuals),
        )
        if handle
    }
    recorded = [
        planning.recorded_event(transaction)
        for transaction in db.iter_transactions(start=start, end=end)
        if transaction.handle not in counted
    ]
    all_events = []
    for original in [*planned, *recorded]:
        event = converter.event(original)
        if event is not None and event.actual_transaction is not None:
            if not converter.reporting_actual(event):
                event = None
        if event is None:
            unconverted.append(
                UnconvertedActivity(
                    "planned",
                    original.when,
                    original.description,
                    original.amount,
                    (
                        original.actual_currency
                        if original.actual_transaction is not None
                        and converter.factor(original.actual_currency) is None
                        else original.expected_currency
                    )
                    or converter.target,
                    tuple(split.account for split in original.splits),
                )
            )
            continue
        all_events.append(event)
    for note in conversion_notes(
        db,
        (converter.used[key] for key in sorted(converter.used)),
        unconverted,
        day_before,
    ):
        _warn_once(result, note)
    result.excluded = excluded_activity(db, unconverted)
    for event in all_events:
        if event.source not in (
            planning.EventSource.SCHEDULED,
            planning.EventSource.SCENARIO_SCHEDULE,
        ):
            continue
        residual = money_sum(split.amount for split in event.expected_splits)
        if residual.quantize(fraction):
            _warn_once(
                result,
                f"scheduled transaction {event.description!r} does not balance: its "
                f"calculated legs differ by {residual}. The forecast uses them as "
                f"they stand, so its totals carry that difference.",
            )

    events_by_month: dict[tuple[int, int], list[planning.PlannedEvent]] = {}
    for event in all_events:
        if start <= event.when <= end:
            events_by_month.setdefault((event.when.year, event.when.month), []).append(event)

    drawdowns = _Drawdowns(db, result, scenario, timeline, accounts, fraction)
    # Cards BreadSched pays from their settings: each payment is sized from the
    # card's projected balance on its day, so planned spending on a card leaves
    # cash when the card is paid instead of growing the debt without end.
    paid_cards = schedule_engine.planned_card_accounts(db, start)
    card_names = {card.handle: db.full_name(card) or card.name for card in paid_cards}
    # A card paid in full each month pays its purchases within the grace period:
    # it accrues no interest, as a schedule-driven liability accrues none here.
    schedule_driven_liabilities.update(card.handle for card in paid_cards if card.card.pays_in_full)
    for index in range(scenario.months):
        month = add_months(start, index, day=1)
        next_month = add_months(start, index + 1, day=1)
        cash_open = cash
        holdings_open = dict(holdings)
        liabilities_open = dict(debts)
        flows = _EventMonthFlows()
        cursor = month

        # A drawdown is sized from the state on its own date, after that day's events.
        scheduled: list[tuple[date, int, planning.PlannedEvent | Drawdown | Account]] = [
            (event.when, 0, event) for event in events_by_month.get((month.year, month.month), [])
        ]
        scheduled.extend((when, 1, item) for when, item in drawdowns.due(month))
        last_day = next_month - timedelta(days=1)
        scheduled.extend(
            (when, 2, card)
            for card in paid_cards
            for when in planning.card_payment_dates(card, max(month, start), min(last_day, end))
        )
        scheduled.sort(key=lambda entry: (entry[0], entry[1]))
        for when, _order, item in scheduled:
            if isinstance(item, Account):
                cash = _advance_event_state(
                    timeline,
                    accounts,
                    cursor,
                    when,
                    cash,
                    holdings,
                    debts,
                    flows,
                    schedule_driven_liabilities,
                    prices,
                )
                cursor = when
                amount = schedule_engine.card_payment_amount(
                    item, debts.get(item.handle, Money(0)).quantize(fraction)
                )
                if amount <= 0:
                    continue
                event = planning.card_payment_event(item, when, amount, card_names[item.handle])
                result.planned_events.append(event)
                if when < today:
                    # Planned, but a card's payments before today are those recorded.
                    continue
            elif isinstance(item, Drawdown):
                cash = _advance_event_state(
                    timeline,
                    accounts,
                    cursor,
                    when,
                    cash,
                    holdings,
                    debts,
                    flows,
                    schedule_driven_liabilities,
                    prices,
                )
                cursor = when
                drawn = drawdowns.event(item, when, holdings)
                if drawn is None:
                    continue
                event = drawn
                result.planned_events.append(event)
            else:
                event = item
                if (
                    event.source_handle in priced
                    and event.actual_transaction is None
                    and event.remainder_of is None
                ):
                    cash = _advance_event_state(
                        timeline,
                        accounts,
                        cursor,
                        event.when,
                        cash,
                        holdings,
                        debts,
                        flows,
                        schedule_driven_liabilities,
                        prices,
                    )
                    cursor = event.when
                    event = _priced_event(event, *priced[event.source_handle], prices, shares)
            _report_progress(progress, event.when, start, end, "Applying scheduled events")
            cash = _advance_event_state(
                timeline,
                accounts,
                cursor,
                event.when,
                cash,
                holdings,
                debts,
                flows,
                schedule_driven_liabilities,
                prices,
            )
            # A drawdown is already sized to what its account holds.
            if (
                not isinstance(item, Drawdown)
                and event.actual_transaction is None
                and event.source is not planning.EventSource.RECORDED
            ):
                limited = _within_holdings(
                    event,
                    _escalated_amounts(
                        event,
                        _event_escalation_factor(
                            scenario,
                            timeline,
                            event,
                            accounts,
                            schedule_growth,
                            formula_schedule_handles,
                        ),
                        accounts,
                        formula_schedule_handles,
                    ),
                    accounts,
                    holdings,
                    fraction,
                )
                if limited is not None:
                    event, emptied_account = limited
                    if emptied_account.handle not in emptied:
                        emptied.add(emptied_account.handle)
                        result.depletions.append((emptied_account.name, event.when))
                        _warn_once(
                            result,
                            f"{emptied_account.name!r} runs out on {event.when:%Y-%m-%d}: "
                            "the planned withdrawals from it after that take only what is "
                            "left, so they move less money, or none, into cash",
                        )
                    if event.key in listed:
                        result.planned_events[listed[event.key]] = event
            held = {handle: holdings.get(handle, Money(0)) for handle in prices}
            cash = _apply_event(
                db,
                result,
                scenario,
                timeline,
                event,
                accounts,
                cash,
                holdings,
                costs,
                debts,
                flows,
                schedule_growth,
                formula_schedule_handles,
                fraction,
            )
            cursor = event.when
            for handle, before in held.items():
                moved = holdings.get(handle, Money(0)) - before
                if moved:
                    # Money in or out of a security buys or sells shares at its price.
                    bought = _div(moved, prices[handle]).quantize(share_units[handle])
                    shares[handle] = shares.get(handle, Money(0)) + bought
                    flows.shares_moved[handle] = flows.shares_moved.get(handle, Money(0)) + bought

        cash = _advance_event_state(
            timeline,
            accounts,
            cursor,
            next_month,
            cash,
            holdings,
            debts,
            flows,
            schedule_driven_liabilities,
            prices,
        )

        month_ledger = MonthLedger(
            opening_cash=cash_open,
            opening_holdings=holdings_open,
            opening_liabilities=liabilities_open,
            cash_flow=flows.cash_flow,
            cash_interest=flows.cash_interest,
            holding_movements=dict(flows.holding_movements),
            holding_contributions=dict(flows.holding_contributions),
            holding_withdrawals=dict(flows.holding_withdrawals),
            retirement_distributions=dict(flows.retirement_distributions),
            investment_income=dict(flows.investment_income),
            investment_fees=dict(flows.investment_fees),
            holding_rollovers=dict(flows.holding_rollovers),
            investment_growth=dict(flows.investment_growth),
            depreciation=dict(flows.depreciation),
            liability_interest=dict(flows.liability_interest),
            debt_payments=dict(flows.debt_payments),
            liability_movements=dict(flows.liability_movements),
            escrow_explanations=list(flows.escrow_explanations),
            events=list(flows.events),
            closing_cash=cash,
            closing_holdings=dict(holdings),
            closing_liabilities=dict(debts),
            closing_prices=dict(prices),
            closing_shares=dict(shares),
            shares_moved=dict(flows.shares_moved),
        )
        if not month_ledger.reconciles():
            raise RuntimeError(f"projection month {month:%Y-%m} does not reconcile")
        for handle in sorted(flows.below_zero):
            _warn_once(
                result,
                f"{db.full_name(accounts[handle]) or accounts[handle].name} is below zero, so "
                "it earns no return in the projection; a withdrawal entered the wrong way, "
                "or shares sold that were never recorded as bought, can cause it.",
            )

        _report_progress(
            progress,
            min(next_month - timedelta(days=1), end),
            start,
            end,
            "Closing reporting period",
        )
        result.rows.append(
            MonthRow(
                index=index,
                month=month,
                cash_open=cash_open,
                income=flows.income,
                expense=flows.expense,
                contributions=money_sum(flows.holding_contributions.values()),
                withdrawals=money_sum(flows.holding_withdrawals.values()),
                retirement_distributions=money_sum(flows.retirement_distributions.values()),
                investment_income=money_sum(flows.investment_income.values()),
                investment_fees=money_sum(flows.investment_fees.values()),
                rollovers=money_sum(
                    amount for amount in flows.holding_rollovers.values() if amount > 0
                ),
                debt_payments=money_sum(flows.debt_payments.values()),
                interest_earned=flows.cash_interest,
                investment_growth=money_sum(flows.investment_growth.values()),
                depreciation=money_sum(flows.depreciation.values()),
                interest_charged=money_sum(flows.liability_interest.values()),
                cash_close=cash,
                holdings=money_sum(holdings.values()),
                liabilities=money_sum(debts.values()),
                ledger=month_ledger,
            )
        )
    goal_months, result.goal_milestones = project_goals(
        db,
        scenario,
        [row.month for row in result.rows],
        [row.income for row in result.rows],
        [row.cash_close for row in result.rows],
        [row.ledger.closing_holdings for row in result.rows],
    )
    for row, goals in zip(result.rows, goal_months, strict=True):
        row.goals_set_aside = goals.set_aside
        row.goals_held = goals.held
    result.reimbursements = reimbursement_outlook(db, scenario, start, end)
    result.planned_events.sort(key=lambda item: (item.when, item.planned_date, item.key))
    _report_progress(progress, end, start, end, "Complete")
    return result


def project(
    db: DbSQLite,
    scenario: Scenario,
    progress: ProgressCallback | None = None,
    *,
    today: date | None = None,
) -> Projection:
    """Run a scenario, optionally reporting calendar progress through its horizon.

    ``today`` (default: today) divides what has happened from what is planned: before
    it the ledger's recorded transactions stand in for estimates whose period has
    ended and for the payments cards make."""
    return _project_events(db, scenario, progress, today=today)


def _warn_once(result: Projection, message: str) -> None:
    """Record a warning, without repeating it for every month it recurs in."""
    if message not in result.warnings:
        result.warnings.append(message)


_FLAT = Assumptions(
    income_growth="0",
    expense_inflation="0",
    investment_return="0",
    cash_interest="0",
    liability_interest="0",
)


def _flat_scenario(scenario: Scenario) -> Scenario:
    """The scenario's dates with no growth, inflation, interest, or return at all."""
    return Scenario(
        name=scenario.name, start=scenario.start, years=scenario.years, assumptions=_FLAT
    )


def _without_rates(account: Account) -> Account:
    """A copy of ``account`` that earns and charges nothing of its own."""
    copy = Account.from_dict(account.serialize())
    copy.handle = account.handle
    copy.investment.annual_return = Decimal(0)
    copy.liability.annual_interest = Decimal(0)
    copy.depreciation = Depreciation()
    return copy


#: Recent Plan runs per book: (revision, scenario, start, end, today) -> events.
_PLAN_RUNS: weakref.WeakKeyDictionary[DbSQLite, dict[tuple, list[planning.PlannedEvent]]] = (
    weakref.WeakKeyDictionary()
)


def plan_timeline(
    db: DbSQLite,
    scenario: Scenario | None,
    start: date,
    end: date,
    *,
    today: date | None = None,
) -> list[planning.PlannedEvent]:
    """What the Plan counts from ``start`` through ``end``: the planned events of the
    Projection's own run, with no growth, inflation, interest, or return, so the two
    count the same occurrences, card payments, and drawdowns.

    ``scenario`` None is the book's own schedules (Base). Card payments and
    drawdowns are sized from the balances the run projects on their dates.
    """
    day = today or date.today()
    key = (
        db.revision(),
        json.dumps(scenario.wire_serialize(), sort_keys=True, default=str) if scenario else None,
        start,
        end,
        day,
    )
    cached = _PLAN_RUNS.setdefault(db, {})
    if key in cached:
        return list(cached[key])
    first = start.replace(day=1)
    months = (end.year - first.year) * 12 + end.month - first.month + 1
    run = (
        scenario.clone()
        if scenario is not None
        else Scenario(name="Base", start=first, years=1, assumptions=_FLAT)
    )
    run.start = first
    run.years = max(1, -(-months // 12))
    result = _project_events(db, run, today=day, flat=True)
    events = [event for event in result.planned_events if start <= event.planned_date <= end]
    # One Plan asks for the same run more than once (its activity, its cash position,
    # each category); a book change is a new revision, so a stale run is never used.
    if len(cached) >= 8:
        cached.clear()
    cached[key] = events
    return list(events)


def _lapsed_estimate(
    event: planning.PlannedEvent,
    scenario: Scenario,
    schedules: dict[str, ScheduledTransaction | ScenarioSchedule],
    today: date,
) -> bool:
    """Whether an event is an estimate's occurrence whose period ended before today
    with nothing counted toward it: what was recorded then stands in for it."""
    if event.source not in (
        planning.EventSource.SCHEDULED,
        planning.EventSource.SCENARIO_SCHEDULE,
    ):
        return False
    if event.actual_transaction is not None or event.actuals or event.remainder_of:
        return False
    schedule = schedules.get(event.source_handle or "")
    if schedule is None or not schedule.placeholder:
        return False
    return planning.period_end(schedule, event.planned_date) < today  # type: ignore[arg-type]


def _div(amount: Money, by: Money) -> Money:
    """``amount / by`` as exact money (shares, or a price per share)."""
    return Money(amount.numerator * by.denominator, amount.denominator * by.numerator)


def _priced_event(
    event: planning.PlannedEvent,
    schedule: ScheduledTransaction | ScenarioSchedule,
    account: str,
    prices: dict[str, Money],
    shares: dict[str, Money],
) -> planning.PlannedEvent:
    """An occurrence of a schedule using ``price`` or ``shares``, its legs evaluated
    at the modeled price and the shares held on its date."""
    names = {"price": prices[account], "shares": shares.get(account, Money(0))}
    try:
        legs = schedule.legs_at(event.planned_date, names)
    except (FormulaError, ArithmeticError, ValueError):
        return event
    splits = tuple(
        planning.PlannedSplit(
            leg.account,
            leg.value,
            leg.split.planning_flow,
            leg.split.investment_activity,
            leg.source,
        )
        for leg in legs
    )
    amount = money_sum(split.amount for split in splits if split.amount > 0)
    return replace(event, expected_splits=splits, expected_amount=amount)
