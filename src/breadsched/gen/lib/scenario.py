"""Saved projection scenarios.

A scenario is the set of *assumptions* a forecast rests on, saved under a name so
two forecasts can be put side by side and the difference attributed to a specific
belief rather than to a forgotten setting.  A scenario stores no results: results
are recomputed from the current ledger, so a saved scenario stays honest as new
actual transactions arrive.

The rates here are annual and nominal.  The engine converts them to a monthly
factor by taking the twelfth root, not by dividing by twelve, so a 6% assumption
compounds to 6% over the year rather than to 6.17%.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from .base import PrimaryObject, create_handle
from .money import Money, Rate
from .recurrence import Recurrence
from .schedule_versions import ResolvedLeg, ScheduledVersion, layered_legs, sorted_versions
from .scheduled import (
    ScheduledSplit,
    ScheduledTransaction,
    ScheduleGrowthPolicy,
    ShareValues,
    uses_share_names,
    versions_of,
)

__all__ = [
    "ASSUMPTION_FIELDS",
    "Drawdown",
    "GoalOverride",
    "OneOff",
    "ReimbursementOverride",
    "ScenarioSchedule",
    "Assumptions",
    "AssumptionPeriod",
    "Scenario",
    "INHERITED_ITEM_KINDS",
    "item_key",
]

ASSUMPTION_FIELDS = (
    "income_growth",
    "expense_inflation",
    "investment_return",
    "cash_interest",
    "liability_interest",
)


class OneOff:
    """A single dated cash movement layered on top of the recurring model."""

    __slots__ = ("when", "account", "amount", "description")

    def __init__(
        self,
        when: date,
        account: str,
        amount: Money | str | int,
        description: str = "",
    ) -> None:
        self.when = when
        self.account = account
        self.amount = amount if isinstance(amount, Money) else Money(amount)
        self.description = description

    def serialize(self) -> dict[str, Any]:
        return {
            "when": self.when.isoformat(),
            "account": self.account,
            "amount": [self.amount.numerator, self.amount.denominator],
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OneOff:
        return cls(
            when=date.fromisoformat(data["when"]),
            account=data["account"],
            amount=Money(*data["amount"]),
            description=data.get("description", ""),
        )


class Drawdown:
    """A scenario's monthly withdrawals from a holding account into spendable cash.

    From ``start`` (and until ``end``, if given) the projection withdraws, on the
    start date's day of every month, either a fixed ``annual_amount`` / 12 that
    grows with the scenario's expense inflation on each anniversary of ``start``
    (when ``escalate``), or ``annual_rate`` / 12 of the account's projected
    balance on that day. A withdrawal never takes the account below zero. The
    amounts depend on projected balances, so they are sized as the projection runs
    (the Plan is that run without growth): they never post.
    """

    __slots__ = (
        "account",
        "annual_amount",
        "annual_rate",
        "end",
        "escalate",
        "handle",
        "into",
        "start",
    )

    def __init__(
        self,
        account: str,
        into: str,
        start: date,
        *,
        annual_amount: Money | None = None,
        annual_rate: Decimal | None = None,
        end: date | None = None,
        escalate: bool = True,
        handle: str | None = None,
    ) -> None:
        self.handle = handle or create_handle()
        self.account = account
        self.into = into
        self.start = start
        self.end = end
        self.annual_amount = annual_amount
        self.annual_rate = annual_rate
        self.escalate = escalate

    def active(self, when: date) -> bool:
        return when >= self.start and (self.end is None or when <= self.end)

    def serialize(self) -> dict[str, Any]:
        return {
            "handle": self.handle,
            "account": self.account,
            "into": self.into,
            "start": self.start.isoformat(),
            "end": self.end.isoformat() if self.end else None,
            "annual_amount": (
                [self.annual_amount.numerator, self.annual_amount.denominator]
                if self.annual_amount is not None
                else None
            ),
            "annual_rate": str(self.annual_rate) if self.annual_rate is not None else None,
            "escalate": self.escalate,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Drawdown:
        amount = data.get("annual_amount")
        rate = data.get("annual_rate")
        end = data.get("end")
        return cls(
            str(data["account"]),
            str(data["into"]),
            date.fromisoformat(data["start"]),
            annual_amount=Money(*amount) if amount is not None else None,
            annual_rate=Decimal(rate) if rate is not None else None,
            end=date.fromisoformat(end) if end else None,
            escalate=bool(data.get("escalate", True)),
            handle=str(data["handle"]),
        )


class GoalOverride:
    """How one scenario changes a savings goal that otherwise applies to every scenario.

    Goals are pinned: each scenario inherits every goal unchanged unless it
    overrides the target amount or date, or leaves the goal out. A scenario may
    also model the purchase the goal saves for: on ``purchase_on`` (on or after the
    target date) the target leaves the goal's account for ``purchase_account``.
    """

    __slots__ = ("excluded", "purchase_account", "purchase_on", "target_amount", "target_date")

    def __init__(
        self,
        target_amount: Money | None = None,
        target_date: date | None = None,
        excluded: bool = False,
        purchase_on: date | None = None,
        purchase_account: str | None = None,
    ) -> None:
        self.target_amount = target_amount
        self.target_date = target_date
        self.excluded = excluded
        self.purchase_on = purchase_on
        self.purchase_account = purchase_account

    @property
    def purchases(self) -> bool:
        return self.purchase_on is not None and self.purchase_account is not None

    def serialize(self) -> dict[str, Any]:
        return {
            "target_amount": (
                [self.target_amount.numerator, self.target_amount.denominator]
                if self.target_amount is not None
                else None
            ),
            "target_date": self.target_date.isoformat() if self.target_date else None,
            "excluded": self.excluded,
            "purchase_on": self.purchase_on.isoformat() if self.purchase_on else None,
            "purchase_account": self.purchase_account,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GoalOverride:
        amount = data.get("target_amount")
        when = data.get("target_date")
        bought = data.get("purchase_on")
        return cls(
            target_amount=Money(*amount) if amount is not None else None,
            target_date=date.fromisoformat(when) if when else None,
            excluded=bool(data.get("excluded", False)),
            purchase_on=date.fromisoformat(bought) if bought else None,
            purchase_account=data.get("purchase_account"),
        )

    def __eq__(self, other: object) -> bool:
        return isinstance(other, GoalOverride) and self.serialize() == other.serialize()


class ReimbursementOverride:
    """How one scenario changes a reimbursement a payer is still expected to send.

    ``amount`` is what the payer pays in this scenario (zero for nothing), never more
    than what is still owed; the rest is projected as written off on the receipt
    date, back into the expense. ``on`` moves the expected date. ``None`` keeps the
    receivable's own value.
    """

    __slots__ = ("amount", "on")

    def __init__(self, amount: Money | None = None, on: date | None = None) -> None:
        self.amount = amount
        self.on = on

    def serialize(self) -> dict[str, Any]:
        return {
            "amount": (
                [self.amount.numerator, self.amount.denominator]
                if self.amount is not None
                else None
            ),
            "on": self.on.isoformat() if self.on else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReimbursementOverride:
        amount = data.get("amount")
        on = data.get("on")
        return cls(
            amount=Money(*amount) if amount is not None else None,
            on=date.fromisoformat(on) if on else None,
        )

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ReimbursementOverride) and self.serialize() == other.serialize()


class ScenarioSchedule:
    """A recurring transaction estimate that belongs to one scenario.

    ``source_schedule`` identifies a book-level schedule this entry replaces.
    Replacement is whole-template rather than a partial mutation: this keeps the
    baseline schedule untouched while allowing a scenario to change amount,
    recurrence, accounts, or to suppress the baseline entirely.
    """

    def __init__(
        self,
        *,
        handle: str | None = None,
        name: str = "",
        description: str = "",
        recurrence: Recurrence | None = None,
        splits: list[ScheduledSplit] | None = None,
        source_schedule: str | None = None,
        enabled: bool = True,
        placeholder: bool = True,
        variables: dict[str, str] | None = None,
        versions: list[ScheduledVersion] | None = None,
        skipped: list[date] | None = None,
        growth_policy: ScheduleGrowthPolicy | str = ScheduleGrowthPolicy.AUTO,
        estimate_evidence: dict[str, Any] | None = None,
    ) -> None:
        self.handle = handle or create_handle()
        self.name = name
        self.description = description or name
        self.recurrence = recurrence or Recurrence()
        self.splits = list(splits or [])
        self.source_schedule = source_schedule
        self.enabled = enabled
        self.placeholder = placeholder
        self.growth_policy = ScheduleGrowthPolicy(growth_policy)
        self.variables = dict(variables or {})
        #: The whole transaction from a date on, on one date, or in a month every
        #: year, layered on the template (``schedule_versions``).
        self.versions: list[ScheduledVersion] = sorted_versions(versions or [])
        self.skipped = sorted(set(skipped or []))
        self.estimate_evidence = estimate_evidence
        #: ``price`` and ``shares`` for its formulas (``engine.share_prices``).
        self.share_values: ShareValues | None = None

    @classmethod
    def from_scheduled(
        cls,
        schedule: ScheduledTransaction,
        *,
        enabled: bool = True,
    ) -> ScenarioSchedule:
        """Copy a book schedule into a scenario without linking mutable objects."""
        return cls(
            name=schedule.name,
            description=schedule.description,
            recurrence=Recurrence.from_dict(schedule.recurrence.serialize()),
            splits=[ScheduledSplit.from_dict(split.serialize()) for split in schedule.splits],
            source_schedule=schedule.handle,
            enabled=enabled,
            placeholder=schedule.placeholder,
            growth_policy=schedule.growth_policy,
            variables=dict(schedule.variables),
            versions=[item.copy() for item in schedule.versions],
            skipped=list(schedule.skipped),
            estimate_evidence=schedule.estimate_evidence,
        )

    def context(self, when: date, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        context: dict[str, Any] = dict(self.variables)
        if self.share_values is not None and uses_share_names(self.splits, self.versions):
            context.update(self.share_values(when))
        if self.has_formulas():
            try:
                index = self.recurrence.index_of(when)
            except ValueError:
                # Only the template's formulas need the period, on occurrences.
                if any(split.formula for split in self.splits):
                    raise
                context.update(variables or {})
                return context
            context["period"] = index
            context.setdefault("i", index)
        context.update(variables or {})
        return context

    def has_formulas(self) -> bool:
        return any(split.formula for split in self.splits) or any(
            split.formula for version in self.versions for split in version.splits
        )

    def legs_at(self, when: date, variables: dict[str, Any] | None = None) -> list[ResolvedLeg]:
        """The occurrence's legs, versions layered on the template."""
        return layered_legs(self.splits, self.versions, self.context(when, variables), when)

    def resolved_splits(self, when: date) -> list[tuple[str, Money]]:
        return [(leg.account, leg.value) for leg in self.legs_at(when)]

    def resolved_split_sources(self, when: date) -> list[str]:
        """Where each resolved leg's amount comes from, in the same order."""
        return [leg.source for leg in self.legs_at(when)]

    def occurrence_key(self, scenario_handle: str, when: date) -> str:
        return f"scenario:{scenario_handle}:{self.handle}:{when.isoformat()}"

    def serialize(self) -> dict[str, Any]:
        return {
            "handle": self.handle,
            "name": self.name,
            "description": self.description,
            "recurrence": self.recurrence.serialize(),
            "splits": [split.serialize() for split in self.splits],
            "source_schedule": self.source_schedule,
            "enabled": self.enabled,
            "placeholder": self.placeholder,
            "growth_policy": self.growth_policy.value,
            "variables": dict(self.variables),
            "versions": [item.serialize() for item in self.versions],
            "skipped": [when.isoformat() for when in self.skipped],
            "estimate_evidence": self.estimate_evidence,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScenarioSchedule:
        return cls(
            handle=data.get("handle"),
            name=data.get("name", ""),
            description=data.get("description", ""),
            recurrence=Recurrence.from_dict(data["recurrence"]),
            splits=[ScheduledSplit.from_dict(item) for item in data.get("splits", [])],
            source_schedule=data.get("source_schedule"),
            enabled=data.get("enabled", True),
            placeholder=data.get("placeholder", True),
            growth_policy=data.get("growth_policy", "auto"),
            variables=data.get("variables", {}),
            versions=versions_of(data),
            skipped=[date.fromisoformat(item) for item in data.get("skipped", [])],
            estimate_evidence=data.get("estimate_evidence"),
        )


class Assumptions:
    """Annual nominal rates, with optional per-account overrides."""

    def __init__(
        self,
        income_growth: Rate | Decimal | str = "0.03",
        expense_inflation: Rate | Decimal | str = "0.025",
        investment_return: Rate | Decimal | str = "0.06",
        cash_interest: Rate | Decimal | str = "0.01",
        liability_interest: Rate | Decimal | str = "0.0",
        per_account: Mapping[str, Rate | Decimal | str] | None = None,
    ) -> None:
        self.income_growth = income_growth
        self.expense_inflation = expense_inflation
        self.investment_return = investment_return
        self.cash_interest = cash_interest
        self.liability_interest = liability_interest
        #: Account handle -> rate, overriding whichever global rate applies.
        self.per_account: dict[str, Rate] = {
            handle: Rate(rate) for handle, rate in (per_account or {}).items()
        }

    @staticmethod
    def _rate(value: Rate | Decimal | str) -> Rate:
        return value if isinstance(value, Rate) else Rate(value)

    @property
    def income_growth(self) -> Rate:
        return self._income_growth

    @income_growth.setter
    def income_growth(self, value: Rate | Decimal | str) -> None:
        self._income_growth = self._rate(value)

    @property
    def expense_inflation(self) -> Rate:
        return self._expense_inflation

    @expense_inflation.setter
    def expense_inflation(self, value: Rate | Decimal | str) -> None:
        self._expense_inflation = self._rate(value)

    @property
    def investment_return(self) -> Rate:
        return self._investment_return

    @investment_return.setter
    def investment_return(self, value: Rate | Decimal | str) -> None:
        self._investment_return = self._rate(value)

    @property
    def cash_interest(self) -> Rate:
        return self._cash_interest

    @cash_interest.setter
    def cash_interest(self, value: Rate | Decimal | str) -> None:
        self._cash_interest = self._rate(value)

    @property
    def liability_interest(self) -> Rate:
        return self._liability_interest

    @liability_interest.setter
    def liability_interest(self, value: Rate | Decimal | str) -> None:
        self._liability_interest = self._rate(value)

    def rate_for(self, account_handle: str, default: Rate) -> Rate:
        return self.per_account.get(account_handle, default)

    def serialize(self) -> dict[str, Any]:
        return {
            "income_growth": str(self.income_growth),
            "expense_inflation": str(self.expense_inflation),
            "investment_return": str(self.investment_return),
            "cash_interest": str(self.cash_interest),
            "liability_interest": str(self.liability_interest),
            "per_account": {k: str(v) for k, v in self.per_account.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Assumptions:
        return cls(
            income_growth=data.get("income_growth", "0"),
            expense_inflation=data.get("expense_inflation", "0"),
            investment_return=data.get("investment_return", "0"),
            cash_interest=data.get("cash_interest", "0"),
            liability_interest=data.get("liability_interest", "0"),
            per_account=data.get("per_account", {}),
        )

    def __repr__(self) -> str:
        return (
            f"<Assumptions income+{self.income_growth} "
            f"expense+{self.expense_inflation} return {self.investment_return}>"
        )


class AssumptionPeriod:
    """Dated overrides layered on top of a scenario's base assumptions.

    ``start`` is inclusive and ``end`` is inclusive when present. Fields left as
    ``None`` inherit the value already in force. Overlapping periods are applied
    in chronological order, so a later-starting period wins for values it names.
    """

    def __init__(
        self,
        start: date,
        end: date | None = None,
        *,
        income_growth: Rate | Decimal | str | None = None,
        expense_inflation: Rate | Decimal | str | None = None,
        investment_return: Rate | Decimal | str | None = None,
        cash_interest: Rate | Decimal | str | None = None,
        liability_interest: Rate | Decimal | str | None = None,
        per_account: Mapping[str, Rate | Decimal | str] | None = None,
        description: str = "",
    ) -> None:
        if end is not None and end < start:
            raise ValueError("assumption period end must not precede its start")
        self.start = start
        self.end = end
        self.description = description
        self.income_growth = None if income_growth is None else Rate(income_growth)
        self.expense_inflation = None if expense_inflation is None else Rate(expense_inflation)
        self.investment_return = None if investment_return is None else Rate(investment_return)
        self.cash_interest = None if cash_interest is None else Rate(cash_interest)
        self.liability_interest = None if liability_interest is None else Rate(liability_interest)
        self.per_account: dict[str, Rate] = {
            handle: Rate(rate) for handle, rate in (per_account or {}).items()
        }

    def applies(self, when: date) -> bool:
        return self.start <= when and (self.end is None or when <= self.end)

    def apply_to(self, base: Assumptions) -> Assumptions:
        per_account = dict(base.per_account)
        per_account.update(self.per_account)
        return Assumptions(
            income_growth=self.income_growth
            if self.income_growth is not None
            else base.income_growth,
            expense_inflation=self.expense_inflation
            if self.expense_inflation is not None
            else base.expense_inflation,
            investment_return=self.investment_return
            if self.investment_return is not None
            else base.investment_return,
            cash_interest=self.cash_interest
            if self.cash_interest is not None
            else base.cash_interest,
            liability_interest=self.liability_interest
            if self.liability_interest is not None
            else base.liability_interest,
            per_account=per_account,
        )

    def serialize(self) -> dict[str, Any]:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat() if self.end else None,
            "description": self.description,
            "income_growth": None if self.income_growth is None else str(self.income_growth),
            "expense_inflation": None
            if self.expense_inflation is None
            else str(self.expense_inflation),
            "investment_return": None
            if self.investment_return is None
            else str(self.investment_return),
            "cash_interest": None if self.cash_interest is None else str(self.cash_interest),
            "liability_interest": None
            if self.liability_interest is None
            else str(self.liability_interest),
            "per_account": {k: str(v) for k, v in self.per_account.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AssumptionPeriod:
        return cls(
            start=date.fromisoformat(data["start"]),
            end=date.fromisoformat(data["end"]) if data.get("end") else None,
            income_growth=data.get("income_growth"),
            expense_inflation=data.get("expense_inflation"),
            investment_return=data.get("investment_return"),
            cash_interest=data.get("cash_interest"),
            liability_interest=data.get("liability_interest"),
            per_account=data.get("per_account", {}),
            description=data.get("description", ""),
        )


#: The scenario items a child inherits from its parent, alongside its assumptions:
#: each is followed live, a child's own item with the same identity replaces the
#: parent's, and a child may remove an inherited item for itself only.
INHERITED_ITEM_KINDS = (
    "assumption_periods",
    "schedule_overrides",
    "one_offs",
    "opening_overrides",
    "goal_overrides",
    "reimbursement_overrides",
    "drawdowns",
)
_DICT_ITEM_KINDS = frozenset({"opening_overrides", "goal_overrides", "reimbursement_overrides"})


def item_key(kind: str, item: Any) -> str:
    """The identity of one list item of ``kind`` (a dict kind's key is its own)."""
    if kind == "assumption_periods":
        return f"{item.start.isoformat()}:{item.end.isoformat() if item.end else ''}"
    if kind == "schedule_overrides":
        # An alteration or suppression is of a baseline schedule; an estimate is itself.
        return f"source:{item.source_schedule}" if item.source_schedule else item.handle
    if kind == "one_offs":
        return f"{item.when.isoformat()}:{item.account}:{item.amount}:{item.description}"
    if kind == "drawdowns":
        return item.handle
    raise ValueError(f"not a list item kind: {kind}")


class Scenario(PrimaryObject):
    """A named, saveable set of forecasting assumptions."""

    TABLE = "scenario"

    def __init__(
        self,
        handle: str | None = None,
        name: str = "",
        description: str = "",
        start: date | None = None,
        years: int = 5,
        assumptions: Assumptions | None = None,
        assumption_periods: list[AssumptionPeriod] | None = None,
        schedule_overrides: list[ScenarioSchedule] | None = None,
        inherits_base_assumptions: bool = False,
        parent_handle: str | None = None,
        assumption_overrides: set[str] | None = None,
        account_assumption_overrides: set[str] | None = None,
        account_assumption_suppressions: set[str] | None = None,
    ) -> None:
        super().__init__(handle)
        self.name = name
        self.description = description
        self.start = start or date.today().replace(day=1)
        self.years = years
        self.assumptions = assumptions or Assumptions()
        self.inherits_base_assumptions = inherits_base_assumptions
        self.parent_handle = parent_handle
        self.assumption_overrides = set(
            assumption_overrides
            if assumption_overrides is not None
            else (() if inherits_base_assumptions else ASSUMPTION_FIELDS)
        )
        unknown = self.assumption_overrides - set(ASSUMPTION_FIELDS)
        if unknown:
            raise ValueError(f"unknown assumption override(s): {', '.join(sorted(unknown))}")
        self.account_assumption_overrides = set(
            account_assumption_overrides
            if account_assumption_overrides is not None
            else (() if inherits_base_assumptions else self.assumptions.per_account)
        )
        self.account_assumption_suppressions = set(account_assumption_suppressions or ())
        self._base_assumptions: Assumptions | None = None
        self._parent_assumption_sources: dict[str, str] = {}
        self._parent_account_assumption_sources: dict[str, str] = {}
        self._parent_name = "Base"
        self.assumption_periods = list(assumption_periods or [])
        self.schedule_overrides = list(schedule_overrides or [])
        #: Pretend an account starts at this balance instead of its ledger balance.
        self.opening_overrides: dict[str, Money] = {}
        self.one_offs: list[OneOff] = []
        #: Savings-goal changes by goal handle; every other goal applies unchanged.
        self.goal_overrides: dict[str, GoalOverride] = {}
        #: Expected-reimbursement changes by receivable handle (projection only).
        self.reimbursement_overrides: dict[str, ReimbursementOverride] = {}
        #: Balance-dependent withdrawals this scenario models (Projection and Plan).
        self.drawdowns: list[Drawdown] = []
        #: Inherited items this scenario leaves out, by kind and item key.
        self.inherited_removals: dict[str, set[str]] = {}
        #: The parent's effective items by kind, attached when the scenario is loaded
        #: (never stored), and the scenario each came from, by kind and key.
        self._parent_items: dict[str, Any] = {}
        self._parent_item_sources: dict[tuple[str, str], str] = {}

    @classmethod
    def derived_from_base(cls, base: Assumptions, **kwargs: Any) -> Scenario:
        """Create a scenario whose untouched assumptions continue to follow Base."""
        scenario = cls(
            assumptions=Assumptions.from_dict(base.serialize()),
            inherits_base_assumptions=True,
            assumption_overrides=set(),
            account_assumption_overrides=set(),
            **kwargs,
        )
        scenario.attach_base_assumptions(base)
        return scenario

    def attach_base_assumptions(self, base: Assumptions) -> None:
        """Attach the current book-level Base values used to resolve inheritance."""
        self.attach_parent_assumptions(base, parent_name="Base")

    def attach_parent_assumptions(
        self,
        parent: Assumptions,
        *,
        parent_name: str,
        assumption_sources: dict[str, str] | None = None,
        account_assumption_sources: dict[str, str] | None = None,
    ) -> None:
        """Attach one resolved parent while retaining its original provenance."""
        self._base_assumptions = Assumptions.from_dict(parent.serialize())
        self._parent_name = parent_name
        self._parent_assumption_sources = dict(assumption_sources or {})
        self._parent_account_assumption_sources = dict(account_assumption_sources or {})

    def clone(self) -> Scenario:
        """Return a detached copy while retaining its current Base resolution context."""
        clone = Scenario.from_dict(self.serialize())
        if self._base_assumptions is not None:
            clone.attach_parent_assumptions(
                self._base_assumptions,
                parent_name=self._parent_name,
                assumption_sources=self._parent_assumption_sources,
                account_assumption_sources=self._parent_account_assumption_sources,
            )
        clone._parent_items = dict(self._parent_items)
        clone._parent_item_sources = dict(self._parent_item_sources)
        return clone

    def wire_serialize(self) -> dict[str, Any]:
        """The stored form plus what was resolved on loading, for a remote client."""
        data = self.serialize()
        resolved: dict[str, Any] = {
            "parent_name": self._parent_name,
            "assumption_sources": self._parent_assumption_sources,
            "account_assumption_sources": self._parent_account_assumption_sources,
            "item_sources": [
                [kind, key, source] for (kind, key), source in self._parent_item_sources.items()
            ],
            "items": {
                kind: (
                    {key: _wire_item(kind, value) for key, value in items.items()}
                    if kind in _DICT_ITEM_KINDS
                    else [item.serialize() for item in items]
                )
                for kind, items in self._parent_items.items()
            },
        }
        if self._base_assumptions is not None:
            resolved["assumptions"] = self._base_assumptions.serialize()
        data["resolved_parent"] = resolved
        return data

    @classmethod
    def from_wire(cls, data: dict[str, Any]) -> Scenario:
        """Read :meth:`wire_serialize`'s form (or a stored form, with nothing resolved)."""
        scenario = cls.from_dict(data)
        resolved = data.get("resolved_parent")
        if not isinstance(resolved, dict):
            return scenario
        if isinstance(resolved.get("assumptions"), dict):
            scenario.attach_parent_assumptions(
                Assumptions.from_dict(resolved["assumptions"]),
                parent_name=str(resolved.get("parent_name") or "Base"),
                assumption_sources=resolved.get("assumption_sources") or {},
                account_assumption_sources=resolved.get("account_assumption_sources") or {},
            )
        else:
            scenario._parent_name = str(resolved.get("parent_name") or "Base")
        scenario._parent_items = {
            kind: (
                {key: _read_wire_item(kind, value) for key, value in items.items()}
                if kind in _DICT_ITEM_KINDS
                else [_LIST_ITEM_TYPES[kind].from_dict(item) for item in items]
            )
            for kind, items in (resolved.get("items") or {}).items()
            if kind in INHERITED_ITEM_KINDS
        }
        scenario._parent_item_sources = {
            (str(kind), str(key)): str(source)
            for kind, key, source in resolved.get("item_sources") or []
        }
        return scenario

    # ------------------------------------------------------- inherited items

    def attach_parent_items(self, parent: Scenario) -> None:
        """Attach a resolved parent's effective items, which this scenario inherits."""
        self._parent_items = {}
        self._parent_item_sources = {}
        for kind in INHERITED_ITEM_KINDS:
            items = parent.effective_items(kind)
            self._parent_items[kind] = items
            keys = items if kind in _DICT_ITEM_KINDS else [item_key(kind, i) for i in items]
            for key in keys:
                self._parent_item_sources[(kind, key)] = parent.item_source(kind, key)

    def effective_items(self, kind: str) -> Any:
        """This scenario's items of ``kind`` with every inherited one it keeps: the
        parent's (less those removed or replaced here), then its own."""
        own = getattr(self, kind)
        removed = self.inherited_removals.get(kind, set())
        inherited = self._parent_items.get(kind)
        if kind in _DICT_ITEM_KINDS:
            merged = {
                key: value
                for key, value in (inherited or {}).items()
                if key not in removed and key not in own
            }
            merged.update(own)
            return merged
        own_keys = {item_key(kind, item) for item in own}
        kept = [
            item
            for item in inherited or []
            if (key := item_key(kind, item)) not in removed and key not in own_keys
        ]
        return [*kept, *own]

    def item_source(self, kind: str, key: str) -> str:
        """The scenario an effective item comes from: this one for its own items."""
        own = getattr(self, kind)
        mine = (
            key in own
            if kind in _DICT_ITEM_KINDS
            else any(item_key(kind, item) == key for item in own)
        )
        if mine:
            return self.name or "Scenario"
        return self._parent_item_sources.get((kind, key), self._parent_name)

    def name_for(self, kind: str, key: str) -> str:
        """This scenario's name as a list of changes shows it: "Child (from Parent)"
        for a change it inherits."""
        if self.is_inherited(kind, key):
            return f"{self.name} (from {self.item_source(kind, key)})"
        return self.name

    def inherited_source(self, kind: str, key: str) -> str | None:
        """The scenario the parent's item of this identity comes from, if it has one."""
        return self._parent_item_sources.get((kind, key))

    def is_inherited(self, kind: str, key: str) -> bool:
        """Whether an effective item comes from the parent rather than this scenario."""
        own = getattr(self, kind)
        if kind in _DICT_ITEM_KINDS:
            return key not in own and key in (self._parent_items.get(kind) or {})
        return not any(item_key(kind, item) == key for item in own) and any(
            item_key(kind, item) == key for item in self._parent_items.get(kind) or []
        )

    def inherited_items(self, kind: str) -> Any:
        """The parent's effective items of ``kind``, before removals and replacements."""
        items = self._parent_items.get(kind)
        if kind in _DICT_ITEM_KINDS:
            return dict(items or {})
        return list(items or [])

    def remove_inherited(self, kind: str, key: str) -> None:
        """Leave an inherited item out of this scenario only."""
        self.inherited_removals.setdefault(kind, set()).add(key)

    def restore_inherited(self, kind: str, key: str) -> None:
        """Inherit again an item this scenario had left out."""
        removed = self.inherited_removals.get(kind)
        if removed is not None:
            removed.discard(key)
            if not removed:
                del self.inherited_removals[kind]

    @property
    def effective_assumption_periods(self) -> list[AssumptionPeriod]:
        return self.effective_items("assumption_periods")

    @property
    def effective_schedule_overrides(self) -> list[ScenarioSchedule]:
        return self.effective_items("schedule_overrides")

    @property
    def effective_one_offs(self) -> list[OneOff]:
        return self.effective_items("one_offs")

    @property
    def effective_opening_overrides(self) -> dict[str, Money]:
        return self.effective_items("opening_overrides")

    @property
    def effective_goal_overrides(self) -> dict[str, GoalOverride]:
        return self.effective_items("goal_overrides")

    @property
    def effective_reimbursement_overrides(self) -> dict[str, ReimbursementOverride]:
        return self.effective_items("reimbursement_overrides")

    @property
    def effective_drawdowns(self) -> list[Drawdown]:
        return self.effective_items("drawdowns")

    def effective_assumptions(self) -> Assumptions:
        """Resolve Base inheritance and local overrides before dated periods."""
        if not self.inherits_base_assumptions:
            return Assumptions.from_dict(self.assumptions.serialize())
        if self._base_assumptions is None:
            raise ValueError("Base assumptions must be attached before resolving this scenario")
        base = self._base_assumptions
        current = Assumptions.from_dict(base.serialize())
        for field in self.assumption_overrides:
            setattr(current, field, getattr(self.assumptions, field))
        for handle in self.account_assumption_overrides:
            if handle in self.assumptions.per_account:
                current.per_account[handle] = self.assumptions.per_account[handle]
        for handle in self.account_assumption_suppressions:
            current.per_account.pop(handle, None)
        return current

    def assumption_sources(self, when: date | None = None) -> dict[str, str]:
        """Explain which scenario in the parent chain supplied each effective value."""
        scenario_source = self.name or "Scenario"
        sources = {
            field: (
                scenario_source
                if not self.inherits_base_assumptions or field in self.assumption_overrides
                else self._parent_assumption_sources.get(field, self._parent_name)
            )
            for field in ASSUMPTION_FIELDS
        }
        if when is not None:
            for period in sorted(self.effective_assumption_periods, key=lambda item: item.start):
                if not period.applies(when):
                    continue
                source = self.item_source(
                    "assumption_periods", item_key("assumption_periods", period)
                )
                for field in ASSUMPTION_FIELDS:
                    if getattr(period, field) is not None:
                        sources[field] = source
        return sources

    def account_assumption_sources(self, when: date | None = None) -> dict[str, str]:
        """Explain the source of every effective account-specific rate."""
        scenario_source = self.name or "Scenario"
        effective = self.effective_assumptions()
        sources = {
            handle: (
                scenario_source
                if not self.inherits_base_assumptions or handle in self.account_assumption_overrides
                else self._parent_account_assumption_sources.get(handle, self._parent_name)
            )
            for handle in effective.per_account
        }
        if when is not None:
            for period in sorted(self.effective_assumption_periods, key=lambda item: item.start):
                if period.applies(when):
                    source = self.item_source(
                        "assumption_periods", item_key("assumption_periods", period)
                    )
                    for handle in period.per_account:
                        sources[handle] = source
        return sources

    def set_assumption_override(self, field: str, value: Rate | Decimal | str) -> None:
        if field not in ASSUMPTION_FIELDS:
            raise ValueError(f"unknown assumption: {field}")
        setattr(self.assumptions, field, value)
        self.assumption_overrides.add(field)

    def inherit_assumption(self, field: str) -> None:
        if field not in ASSUMPTION_FIELDS:
            raise ValueError(f"unknown assumption: {field}")
        self.assumption_overrides.discard(field)

    def set_account_assumption_override(
        self, account_handle: str, value: Rate | Decimal | str
    ) -> None:
        self.assumptions.per_account[account_handle] = Rate(value)
        self.account_assumption_overrides.add(account_handle)
        self.account_assumption_suppressions.discard(account_handle)

    def inherit_account_assumption(self, account_handle: str) -> None:
        self.account_assumption_overrides.discard(account_handle)
        self.account_assumption_suppressions.discard(account_handle)

    def suppress_account_assumption(self, account_handle: str) -> None:
        """Override an inherited account rate by falling back to its normal default."""
        self.account_assumption_overrides.discard(account_handle)
        self.account_assumption_suppressions.add(account_handle)

    def assumptions_for(self, when: date) -> Assumptions:
        """Return the assumptions in force on ``when``.

        The base assumptions are copied, then every matching dated period is
        overlaid from oldest to newest. This makes overlaps deterministic while
        keeping scenarios without periods exactly backward compatible.
        """
        current = self.effective_assumptions()
        # Sorted is stable: on one start date the parent's periods apply first.
        for period in sorted(self.effective_assumption_periods, key=lambda item: item.start):
            if period.applies(when):
                current = period.apply_to(current)
        return current

    @property
    def months(self) -> int:
        return self.years * 12

    def add_one_off(
        self, when: date, account: str, amount: Money | str | int, description: str = ""
    ) -> OneOff:
        item = OneOff(when, account, amount, description)
        self.one_offs.append(item)
        return item

    def _serialize(self) -> dict[str, Any]:
        serialized_assumptions = self.assumptions.serialize()
        if self.inherits_base_assumptions:
            serialized_assumptions = {
                field: str(getattr(self.assumptions, field)) for field in self.assumption_overrides
            }
            serialized_assumptions["per_account"] = {
                handle: str(self.assumptions.per_account[handle])
                for handle in self.account_assumption_overrides
                if handle in self.assumptions.per_account
            }
        return {
            "name": self.name,
            "description": self.description,
            "start": self.start.isoformat(),
            "years": self.years,
            "assumptions": serialized_assumptions,
            "assumption_inheritance": {
                "base": self.inherits_base_assumptions,
                "parent": self.parent_handle,
                "overrides": sorted(self.assumption_overrides),
                "account_overrides": sorted(self.account_assumption_overrides),
                "account_suppressions": sorted(self.account_assumption_suppressions),
            },
            "assumption_periods": [p.serialize() for p in self.assumption_periods],
            "schedule_overrides": [item.serialize() for item in self.schedule_overrides],
            "opening_overrides": {
                k: [v.numerator, v.denominator] for k, v in self.opening_overrides.items()
            },
            "one_offs": [o.serialize() for o in self.one_offs],
            "goal_overrides": {
                handle: item.serialize() for handle, item in sorted(self.goal_overrides.items())
            },
            "drawdowns": [item.serialize() for item in self.drawdowns],
            "reimbursement_overrides": {
                handle: item.serialize()
                for handle, item in sorted(self.reimbursement_overrides.items())
            },
            "inherited_removals": {
                kind: sorted(keys) for kind, keys in sorted(self.inherited_removals.items()) if keys
            },
        }

    def _unserialize(self, data: dict[str, Any]) -> None:
        self.name = data["name"]
        self.description = data.get("description", "")
        self.start = date.fromisoformat(data["start"])
        self.years = data.get("years", 5)
        self.assumptions = Assumptions.from_dict(data.get("assumptions", {}))
        inheritance = data.get("assumption_inheritance")
        if isinstance(inheritance, dict):
            self.inherits_base_assumptions = bool(inheritance.get("base", False))
            parent = inheritance.get("parent")
            self.parent_handle = str(parent) if parent else None
            defaults = () if self.inherits_base_assumptions else ASSUMPTION_FIELDS
            self.assumption_overrides = set(inheritance.get("overrides", defaults))
            account_defaults = (
                () if self.inherits_base_assumptions else self.assumptions.per_account
            )
            self.account_assumption_overrides = set(
                inheritance.get("account_overrides", account_defaults)
            )
            self.account_assumption_suppressions = set(inheritance.get("account_suppressions", ()))
        else:
            # The immediately preceding alpha stored complete snapshots. Preserve
            # every old value as a deliberate override while adopting the new model.
            self.inherits_base_assumptions = True
            self.parent_handle = None
            self.assumption_overrides = set(ASSUMPTION_FIELDS)
            self.account_assumption_overrides = set(self.assumptions.per_account)
            self.account_assumption_suppressions = set()
        unknown = self.assumption_overrides - set(ASSUMPTION_FIELDS)
        if unknown:
            raise ValueError(f"unknown assumption override(s): {', '.join(sorted(unknown))}")
        self._base_assumptions = None
        self._parent_assumption_sources = {}
        self._parent_account_assumption_sources = {}
        self._parent_name = "Base"
        self.assumption_periods = [
            AssumptionPeriod.from_dict(item) for item in data.get("assumption_periods", [])
        ]
        self.schedule_overrides = [
            ScenarioSchedule.from_dict(item) for item in data.get("schedule_overrides", [])
        ]
        self.opening_overrides = {
            k: Money(*v) for k, v in data.get("opening_overrides", {}).items()
        }
        self.one_offs = [OneOff.from_dict(o) for o in data.get("one_offs", [])]
        self.goal_overrides = {
            handle: GoalOverride.from_dict(item)
            for handle, item in data.get("goal_overrides", {}).items()
        }
        self.drawdowns = [Drawdown.from_dict(item) for item in data.get("drawdowns", [])]
        self.reimbursement_overrides = {
            handle: ReimbursementOverride.from_dict(item)
            for handle, item in data.get("reimbursement_overrides", {}).items()
        }
        self.inherited_removals = {
            kind: set(keys)
            for kind, keys in data.get("inherited_removals", {}).items()
            if kind in INHERITED_ITEM_KINDS and keys
        }
        self._parent_items = {}
        self._parent_item_sources = {}

    def account_references(self) -> set[str]:
        """Every account this scenario names, which must exist while it is saved."""
        refs = set(self.assumptions.per_account) | set(self.opening_overrides)
        refs.update(item.account for item in self.one_offs)
        for period in self.assumption_periods:
            refs.update(period.per_account)
        refs.update(
            item.purchase_account
            for item in self.goal_overrides.values()
            if item.purchase_account is not None
        )
        for drawdown in self.drawdowns:
            refs.update((drawdown.account, drawdown.into))
        return refs

    def __repr__(self) -> str:
        return f"<Scenario {self.name!r} {self.years}y>"


_LIST_ITEM_TYPES: dict[str, Any] = {
    "assumption_periods": AssumptionPeriod,
    "schedule_overrides": ScenarioSchedule,
    "one_offs": OneOff,
    "drawdowns": Drawdown,
}


def _wire_item(kind: str, value: Any) -> Any:
    if kind == "opening_overrides":
        return [value.numerator, value.denominator]
    return value.serialize()


def _read_wire_item(kind: str, value: Any) -> Any:
    if kind == "opening_overrides":
        return Money(*value)
    if kind == "goal_overrides":
        return GoalOverride.from_dict(value)
    return ReimbursementOverride.from_dict(value)
