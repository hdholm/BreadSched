"""Transactions and splits.

A transaction owns its splits, the way GnuCash does, rather than splits pointing at
a transaction from the outside.  That ownership is what makes "a transaction is
atomic and always balances" enforceable: the whole thing is written or none of it is.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any

from .base import PrimaryObject, create_handle
from .money import Money
from .notes import merge_legacy_notes

__all__ = [
    "InvestmentActivityKind",
    "LotPick",
    "PlanAllocation",
    "PlanningFlowKind",
    "PlanningResolution",
    "ReconcileState",
    "Split",
    "Transaction",
    "UnbalancedError",
    "fitting_allocations",
]


class UnbalancedError(ValueError):
    """Raised when a transaction's split values do not sum to zero."""


class PlanningFlowKind(str, Enum):
    """Economic purpose for a balance-sheet split shown separately in Plan.

    Ledger account type still controls accounting.  This optional classification
    only says that an asset/liability movement is meaningful to the financial plan
    rather than an ordinary transfer.
    """

    RETIREMENT_SAVING = "retirement_saving"
    BENEFIT_FUNDING = "benefit_funding"
    DEBT_PRINCIPAL = "debt_principal"
    RETIREMENT_INCOME = "retirement_income"
    ESCROW_FUNDING = "escrow_funding"

    @property
    def label(self) -> str:
        return {
            PlanningFlowKind.RETIREMENT_SAVING: "Retirement saving",
            PlanningFlowKind.BENEFIT_FUNDING: "Benefit / FSA funding",
            PlanningFlowKind.DEBT_PRINCIPAL: "Debt principal",
            PlanningFlowKind.RETIREMENT_INCOME: "Retirement distributions",
            PlanningFlowKind.ESCROW_FUNDING: "Escrow funding",
        }[self]

    def plan_amount(self, value: Money) -> Money:
        """Return the amount in the positive economic direction used by Plan."""
        if self is PlanningFlowKind.RETIREMENT_INCOME:
            return -value
        return value

    def ledger_amount(self, amount: Money) -> Money:
        """Return the ledger split for a positive amount of this planning purpose."""
        if amount < 0:
            raise ValueError("planning-purpose amount must not be negative")
        if self is PlanningFlowKind.RETIREMENT_INCOME:
            return -amount
        return amount


class PlanningResolution(str, Enum):
    """How an actual transaction relates to the event-driven plan."""

    UNRESOLVED = "unresolved"
    MATCHED = "matched"
    UNEXPECTED = "unexpected"
    HISTORICAL = "historical"


class ReconcileState(str, Enum):
    NOT_RECONCILED = "n"
    CLEARED = "c"
    RECONCILED = "y"
    FROZEN = "f"
    VOID = "v"


class InvestmentActivityKind(str, Enum):
    """Economic meaning of a movement through an investment holding."""

    CONTRIBUTION = "contribution"
    WITHDRAWAL = "withdrawal"
    RETIREMENT_DISTRIBUTION = "retirement_distribution"
    DIVIDEND = "dividend"
    INTEREST = "interest"
    FEE = "fee"
    ROLLOVER = "rollover"

    @property
    def label(self) -> str:
        return {
            InvestmentActivityKind.CONTRIBUTION: "Contribution",
            InvestmentActivityKind.WITHDRAWAL: "Taxable withdrawal",
            InvestmentActivityKind.RETIREMENT_DISTRIBUTION: "Retirement distribution",
            InvestmentActivityKind.DIVIDEND: "Reinvested dividend",
            InvestmentActivityKind.INTEREST: "Reinvested interest",
            InvestmentActivityKind.FEE: "Investment fee",
            InvestmentActivityKind.ROLLOVER: "Retirement rollover",
        }[self]

    @property
    def direction(self) -> int:
        """Required holding-value direction; zero means either rollover leg."""
        if self in {
            InvestmentActivityKind.CONTRIBUTION,
            InvestmentActivityKind.DIVIDEND,
            InvestmentActivityKind.INTEREST,
        }:
            return 1
        if self in {
            InvestmentActivityKind.WITHDRAWAL,
            InvestmentActivityKind.RETIREMENT_DISTRIBUTION,
            InvestmentActivityKind.FEE,
        }:
            return -1
        return 0


@dataclass(frozen=True, slots=True)
class LotPick:
    """Shares a sale takes from one named lot (specific identification).

    A lot is named by the transaction that acquired it, which it keeps through
    later sales, share splits, and transfers between accounts. The quantity is in
    shares as held at the sale, after any share split.
    """

    lot: str
    quantity: Money

    def serialize(self) -> dict[str, Any]:
        return {"lot": self.lot, "quantity": [self.quantity.numerator, self.quantity.denominator]}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LotPick:
        return cls(str(data["lot"]), Money(*data["quantity"]))


@dataclass(frozen=True, slots=True)
class PlanAllocation:
    """A split's claim on one planned occurrence, for an amount.

    ``amount`` is in the split's own sign and its transaction's currency, never more
    than the split's value. ``planned_for`` and ``planned_amount`` are the
    occurrence's date and expected amount when it was matched, so a later schedule
    edit cannot rewrite its variance.
    """

    occurrence: str
    amount: Money
    planned_for: date | None = None
    planned_amount: Money | None = None

    def serialize(self) -> dict[str, Any]:
        return {
            "occurrence": self.occurrence,
            "amount": [self.amount.numerator, self.amount.denominator],
            "planned_for": self.planned_for.isoformat() if self.planned_for else None,
            "planned_amount": (
                None
                if self.planned_amount is None
                else [self.planned_amount.numerator, self.planned_amount.denominator]
            ),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlanAllocation:
        raw_for = data.get("planned_for")
        raw_amount = data.get("planned_amount")
        return cls(
            str(data["occurrence"]),
            Money(*data["amount"]),
            date.fromisoformat(raw_for) if raw_for else None,
            Money(*raw_amount) if raw_amount is not None else None,
        )


def fitting_allocations(
    allocations: Iterable[PlanAllocation], value: Money
) -> list[PlanAllocation]:
    """``allocations`` cut to fit a split of ``value``, in order.

    An allocation is in its split's sign and never more than its value: one of the
    other sign is dropped, and the last that would pass the value is cut to what is
    left, so an edit or re-import that lowers a split keeps what still fits.
    """
    room = abs(value)
    fitted: list[PlanAllocation] = []
    for item in allocations:
        if room <= 0 or item.amount == 0 or (item.amount > 0) != (value > 0):
            continue
        amount = item.amount if abs(item.amount) <= room else (room if value > 0 else -room)
        room = room - abs(amount)
        fitted.append(
            item
            if amount == item.amount
            else PlanAllocation(item.occurrence, amount, item.planned_for, item.planned_amount)
        )
    return fitted


class Split:
    """One leg of a transaction: an amount posted against one account."""

    __slots__ = (
        "handle",
        "account",
        "value",
        "quantity",
        "memo",
        "action",
        "reconcile",
        "reconcile_date",
        "planning_flow",
        "investment_activity",
        "fsa_year_start",
        "importer_added",
        "lot_picks",
        "plan_allocations",
        "not_planned",
    )

    def __init__(
        self,
        account: str,
        value: Money | str | int,
        quantity: Money | None = None,
        memo: str = "",
        action: str = "",
        reconcile: ReconcileState = ReconcileState.NOT_RECONCILED,
        handle: str | None = None,
        planning_flow: PlanningFlowKind | str | None = None,
        investment_activity: InvestmentActivityKind | str | None = None,
        fsa_year_start: date | str | None = None,
        importer_added: bool = False,
        lot_picks: Iterable[LotPick] = (),
        plan_allocations: Iterable[PlanAllocation] = (),
        not_planned: bool = False,
    ) -> None:
        self.handle = handle or create_handle()
        #: The planned occurrences this split counts toward, each for an amount
        #:. Empty when it counts toward none.
        self.plan_allocations: list[PlanAllocation] = list(plan_allocations)
        #: Chosen as needing no plan: taken out of what still needs
        #: matching, as *unexpected* is for a whole transaction.
        self.not_planned = not_planned
        #: For a sale of shares: the lots it sells, instead of the account's
        #: first-in, first-out or average-cost method. BreadSched-owned.
        self.lot_picks: tuple[LotPick, ...] = tuple(lot_picks)
        self.account = account
        #: A split the importer added for BreadSched's own bookkeeping (a share
        #: split's zero-value balancing leg); GnuCash write-back never sends it.
        self.importer_added = importer_added
        #: Amount in the *transaction's* currency. Splits must sum to zero on this.
        self.value = value if isinstance(value, Money) else Money(value)
        #: Amount in the *account's* commodity (shares, foreign currency units).
        self.quantity = quantity if quantity is not None else self.value
        self.memo = memo
        self.action = action
        self.reconcile = reconcile
        self.reconcile_date: date | None = None
        self.fsa_year_start = (
            date.fromisoformat(fsa_year_start)
            if isinstance(fsa_year_start, str)
            else fsa_year_start
        )
        self.planning_flow = (
            None
            if planning_flow is None
            else planning_flow
            if isinstance(planning_flow, PlanningFlowKind)
            else PlanningFlowKind(planning_flow)
        )
        self.investment_activity = (
            None
            if investment_activity is None
            else investment_activity
            if isinstance(investment_activity, InvestmentActivityKind)
            else InvestmentActivityKind(investment_activity)
        )

    @property
    def is_debit(self) -> bool:
        return self.value > 0

    def serialize(self) -> dict[str, Any]:
        return {
            "handle": self.handle,
            "account": self.account,
            "value": [self.value.numerator, self.value.denominator],
            "quantity": [self.quantity.numerator, self.quantity.denominator],
            "memo": self.memo,
            "action": self.action,
            "reconcile": self.reconcile.value,
            "reconcile_date": self.reconcile_date.isoformat() if self.reconcile_date else None,
            "planning_flow": self.planning_flow.value if self.planning_flow else None,
            "investment_activity": (
                self.investment_activity.value if self.investment_activity else None
            ),
            "fsa_year_start": (self.fsa_year_start.isoformat() if self.fsa_year_start else None),
            # Written only when set, so every other split's stored form is unchanged.
            **({"importer_added": True} if self.importer_added else {}),
            **(
                {"lot_picks": [pick.serialize() for pick in self.lot_picks]}
                if self.lot_picks
                else {}
            ),
            **(
                {"plan_allocations": [item.serialize() for item in self.plan_allocations]}
                if self.plan_allocations
                else {}
            ),
            **({"not_planned": True} if self.not_planned else {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Split:
        split = cls(
            account=data["account"],
            value=Money(*data["value"]),
            quantity=Money(*data["quantity"]),
            memo=data.get("memo", ""),
            action=data.get("action", ""),
            reconcile=ReconcileState(data.get("reconcile", "n")),
            handle=data["handle"],
            planning_flow=data.get("planning_flow"),
            investment_activity=data.get("investment_activity"),
            fsa_year_start=data.get("fsa_year_start"),
            importer_added=bool(data.get("importer_added", False)),
            lot_picks=[LotPick.from_dict(item) for item in data.get("lot_picks", ())],
            plan_allocations=[
                PlanAllocation.from_dict(item) for item in data.get("plan_allocations", ())
            ],
            not_planned=bool(data.get("not_planned", False)),
        )
        raw = data.get("reconcile_date")
        split.reconcile_date = date.fromisoformat(raw) if raw else None
        return split

    def __repr__(self) -> str:
        return f"<Split {self.account[:8]} {self.value}>"


class Transaction(PrimaryObject):
    """A balanced set of splits posted on one date."""

    TABLE = "txn"

    def __init__(
        self,
        handle: str | None = None,
        post_date: date | None = None,
        description: str = "",
        currency: str | None = None,
        num: str = "",
        splits: Iterable[Split] | None = None,
    ) -> None:
        super().__init__(handle)
        self.post_date = post_date or date.today()
        self.enter_date = datetime.now()
        self.description = description
        self.currency = currency
        self.num = num
        #: The transaction's one note, owned by BreadSched. An import seeds it and
        #: refreshes it only while it is unchanged (#385, see ``lib.notes``).
        self.notes = ""
        #: Fingerprint of the source's notes as last imported (``lib.notes``).
        self.imported_notes_digest = ""
        self.scheduled_from: str | None = None  # handle of the originating schedule
        #: Stable identity of the plan occurrence this transaction resolved.
        self.planned_occurrence: str | None = None
        #: Original expected date, retained when an actual posts on a nearby date.
        self.planned_for: date | None = None
        #: Expected gross amount at resolution time; schedule edits cannot rewrite it.
        self.planned_amount: Money | None = None
        #: Explicit resolution state for plan-vs-actual workflow.
        self.planning_resolution = PlanningResolution.UNRESOLVED
        #: Occurrence keys the user has explicitly rejected as matches.
        self.rejected_plan_occurrences: list[str] = []
        #: Linked documents owned by BreadSched: a path relative to the book's
        #: attachment folder, an absolute path or ``file:`` URI, or a web address.
        self.attachments: list[str] = []
        #: The document linked in the import source (GnuCash "Linked Document"),
        #: read-only and refreshed on re-import.
        self.source_link = ""
        self.splits: list[Split] = list(splits or [])

    # ------------------------------------------------------------------ splits

    def add_split(self, split: Split) -> Split:
        self.splits.append(split)
        return split

    def imbalance(self) -> Money:
        total = Money(0)
        for split in self.splits:
            total = total + split.value
        return total

    def gross(self) -> Money:
        """What the transaction moves: the total of its positive split values (a
        balanced transaction's debits). The plan's matching, review, and the
        explanations of a candidate all measure an actual by it."""
        total = Money(0)
        for split in self.splits:
            if split.value > 0:
                total = total + split.value
        return total

    def is_balanced(self) -> bool:
        return not self.imbalance()

    def describe(self) -> str:
        """Short identification for error messages and logs.

        An error that says only "a transaction needs at least two splits" cannot be
        acted on: with tens of thousands of transactions in a book, the user needs
        to know *which* one before they can go and look at it.
        """
        label = self.description or "(no description)"
        return f"{self.post_date.isoformat()} {label!r} [{self.handle[:8]}]"

    def validate(self) -> None:
        if len(self.splits) < 2:
            raise UnbalancedError(
                f"{self.describe()}: a transaction needs at least two splits, "
                f"found {len(self.splits)}"
            )
        residual = self.imbalance()
        if residual:
            raise UnbalancedError(
                f"{self.describe()}: splits do not balance; residual {residual} "
                f"across {len(self.splits)} splits"
            )

    def accounts(self) -> list[str]:
        seen: list[str] = []
        for split in self.splits:
            if split.account not in seen:
                seen.append(split.account)
        return seen

    def split_for(self, account: str) -> Split | None:
        for split in self.splits:
            if split.account == account:
                return split
        return None

    def value_for(self, account: str) -> Money:
        total = Money(0)
        for split in self.splits:
            if split.account == account:
                total = total + split.value
        return total

    @classmethod
    def simple(
        cls,
        post_date: date,
        description: str,
        debit_account: str,
        credit_account: str,
        amount: Money | str | int,
        currency: str | None = None,
        memo: str = "",
    ) -> Transaction:
        """Two-split helper: money moves *from* credit_account *to* debit_account."""
        value = amount if isinstance(amount, Money) else Money(amount)
        txn = cls(post_date=post_date, description=description, currency=currency)
        txn.add_split(Split(debit_account, value, memo=memo))
        txn.add_split(Split(credit_account, -value, memo=memo))
        return txn

    # ------------------------------------------------------------ serialisation

    def _serialize(self) -> dict[str, Any]:
        return {
            "post_date": self.post_date.isoformat(),
            "enter_date": self.enter_date.isoformat(),
            "description": self.description,
            "currency": self.currency,
            "num": self.num,
            "notes": self.notes,
            "imported_notes_digest": self.imported_notes_digest,
            "scheduled_from": self.scheduled_from,
            "planned_occurrence": self.planned_occurrence,
            "planned_for": self.planned_for.isoformat() if self.planned_for else None,
            "planned_amount": None
            if self.planned_amount is None
            else [self.planned_amount.numerator, self.planned_amount.denominator],
            "planning_resolution": self.planning_resolution.value,
            "rejected_plan_occurrences": list(self.rejected_plan_occurrences),
            "attachments": list(self.attachments),
            "source_link": self.source_link,
            "splits": [s.serialize() for s in self.splits],
        }

    def _unserialize(self, data: dict[str, Any]) -> None:
        self.post_date = date.fromisoformat(data["post_date"])
        self.enter_date = datetime.fromisoformat(data["enter_date"])
        self.description = data.get("description", "")
        self.currency = data.get("currency")
        self.num = data.get("num", "")
        if "source_notes" in data:
            # Two notes before schema 13 (#385): merged into one, as the migration does.
            self.notes, self.imported_notes_digest = merge_legacy_notes(
                str(data.get("source_notes") or ""), str(data.get("notes") or "")
            )
        else:
            self.notes = data.get("notes", "")
            self.imported_notes_digest = str(data.get("imported_notes_digest") or "")
        self.scheduled_from = data.get("scheduled_from")
        self.planned_occurrence = data.get("planned_occurrence")
        raw_planned_for = data.get("planned_for")
        self.planned_for = date.fromisoformat(raw_planned_for) if raw_planned_for else None
        raw_planned_amount = data.get("planned_amount")
        self.planned_amount = Money(*raw_planned_amount) if raw_planned_amount is not None else None
        default_resolution = (
            PlanningResolution.MATCHED
            if self.planned_occurrence is not None or self.scheduled_from is not None
            else PlanningResolution.UNRESOLVED
        )
        self.planning_resolution = PlanningResolution(
            data.get("planning_resolution", default_resolution.value)
        )
        self.rejected_plan_occurrences = list(data.get("rejected_plan_occurrences", []))
        self.attachments = [str(item) for item in data.get("attachments", [])]
        self.source_link = str(data.get("source_link", ""))
        self.splits = [Split.from_dict(s) for s in data.get("splits", [])]

    def __repr__(self) -> str:
        return f"<Transaction {self.post_date} {self.description!r}>"
