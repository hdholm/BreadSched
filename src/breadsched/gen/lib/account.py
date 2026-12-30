"""Accounts and their household-finance types.

An account has one BreadSched-owned type.  Its accounting class and planning
behaviour are derived from that type, so users never have to choose a potentially
contradictory ledger-type/account-kind pair.  Imported accounts separately retain
their exact GnuCash source type for re-import and diagnostics.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as _field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any

from .base import PrimaryObject
from .money import Money
from .notes import merge_legacy_notes, notes_digest

__all__ = [
    "Account",
    "AccountClass",
    "AccountType",
    "CardTerms",
    "FsaFundingYear",
    "FsaPlan",
    "GnuCashAccountField",
    "GnuCashAccountType",
    "DEFAULT_DEPRECIATION",
    "Depreciation",
    "InvestmentSettings",
    "LiabilityTerms",
    "PlanningChoices",
]


class AccountClass(str, Enum):
    ASSET = "asset"
    LIABILITY = "liability"
    INCOME = "income"
    EXPENSE = "expense"
    EQUITY = "equity"
    ROOT = "root"


@dataclass(frozen=True)
class FsaFundingYear:
    """One FSA election period, independent of the custodial ledger balance."""

    start: date
    through: date
    election: Money
    runout_through: date | None = None
    #: The most of the year's unused election the plan carries into the next plan
    #: year once the run-out ends; the rest is forfeited. ``None``: no carryover.
    carryover_limit: Money | None = None
    #: The last day of a grace period after the plan year: services up to it may
    #: still be claimed against this year. ``None``: no grace period.
    grace_through: date | None = None

    def __post_init__(self) -> None:
        if self.through < self.start:
            raise ValueError("FSA funding year through date cannot precede start")
        if self.election < 0:
            raise ValueError("FSA election cannot be negative")
        if self.runout_through is not None and self.runout_through < self.through:
            raise ValueError("FSA run-out date cannot precede funding-year end")
        if self.carryover_limit is not None and self.carryover_limit < 0:
            raise ValueError("FSA carryover limit cannot be negative")
        if self.grace_through is not None:
            if self.grace_through < self.through:
                raise ValueError("FSA grace period cannot end before the funding year")
            if self.runout_through is not None and self.grace_through > self.runout_through:
                raise ValueError("FSA grace period cannot end after the run-out date")

    @property
    def service_through(self) -> date:
        """The last service date this year can pay for, grace period included."""
        return self.grace_through or self.through

    def serialize(self) -> dict[str, object]:
        return {
            "start": self.start.isoformat(),
            "through": self.through.isoformat(),
            "election": [self.election.numerator, self.election.denominator],
            "runout_through": (self.runout_through.isoformat() if self.runout_through else None),
            "carryover_limit": (
                [self.carryover_limit.numerator, self.carryover_limit.denominator]
                if self.carryover_limit is not None
                else None
            ),
            "grace_through": self.grace_through.isoformat() if self.grace_through else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FsaFundingYear:
        raw_runout = data.get("runout_through")
        raw_carryover = data.get("carryover_limit")
        raw_grace = data.get("grace_through")
        return cls(
            start=date.fromisoformat(str(data["start"])),
            through=date.fromisoformat(str(data["through"])),
            election=Money(*data["election"]),
            runout_through=date.fromisoformat(str(raw_runout)) if raw_runout else None,
            carryover_limit=Money(*raw_carryover) if raw_carryover is not None else None,
            grace_through=date.fromisoformat(str(raw_grace)) if raw_grace else None,
        )


class AccountType(str, Enum):
    """The single user-visible classification of a BreadSched account."""

    ROOT = "ROOT"
    BANK = "BANK"
    CASH = "CASH"
    ASSET = "ASSET"
    INVESTMENT = "INVESTMENT"
    RETIREMENT = "RETIREMENT"
    FSA = "FSA"
    ESCROW = "ESCROW"
    RECEIVABLE = "RECEIVABLE"
    CREDIT = "CREDIT CARD"
    LOAN = "LOAN"
    LIABILITY = "LIABILITY"
    INCOME = "INCOME"
    EXPENSE = "EXPENSE"
    EQUITY = "EQUITY"
    TECHNICAL = "TECHNICAL"

    @classmethod
    def parse(cls, value: str) -> AccountType:
        normalized = str(value).strip().upper().replace("_", " ")
        return cls(normalized)

    @property
    def account_class(self) -> AccountClass:
        return _CLASS_OF[self]

    @property
    def is_debit_balance(self) -> bool:
        """True when a positive split value increases the account's balance.

        Assets and expenses carry debit balances; liabilities, income and equity
        carry credit balances and are displayed sign-flipped.
        """
        return self.account_class in (AccountClass.ASSET, AccountClass.EXPENSE)

    @property
    def is_flow(self) -> bool:
        """Income and expense accounts measure a rate, not a stock of value."""
        return self.account_class in (AccountClass.INCOME, AccountClass.EXPENSE)

    @property
    def is_cash_like(self) -> bool:
        """Money that can be spent this month without selling anything."""
        return self in (AccountType.BANK, AccountType.CASH)

    @property
    def is_investment(self) -> bool:
        """Balances that compound at an assumed rate of return."""
        return self in (AccountType.INVESTMENT, AccountType.RETIREMENT)

    @property
    def supports_emergency_fund(self) -> bool:
        """Whether this type can represent an expense retained after income stops."""
        return self in {
            AccountType.EXPENSE,
            AccountType.LOAN,
            AccountType.LIABILITY,
            AccountType.ESCROW,
            AccountType.CREDIT,
        }


class GnuCashAccountType(str, Enum):
    """Exact source classification retained only for GnuCash interoperability."""

    ROOT = "ROOT"
    BANK = "BANK"
    CASH = "CASH"
    ASSET = "ASSET"
    CREDIT = "CREDIT"
    LIABILITY = "LIABILITY"
    STOCK = "STOCK"
    MUTUAL = "MUTUAL"
    CURRENCY = "CURRENCY"
    INCOME = "INCOME"
    EXPENSE = "EXPENSE"
    EQUITY = "EQUITY"
    RECEIVABLE = "RECEIVABLE"
    PAYABLE = "PAYABLE"
    TRADING = "TRADING"
    CHECKING = "CHECKING"
    SAVINGS = "SAVINGS"
    MONEYMRKT = "MONEYMRKT"
    CREDITLINE = "CREDITLINE"
    CD = "CD"

    @classmethod
    def recognize(cls, value: str) -> GnuCashAccountType | None:
        """Return a known source type without normalizing an unknown one."""
        try:
            return cls(str(value).strip().upper())
        except ValueError:
            return None

    @classmethod
    def parse(cls, value: str) -> GnuCashAccountType:
        return cls.recognize(value) or cls.ASSET

    @property
    def account_class(self) -> AccountClass:
        return _GNUCASH_CLASS_OF[self]

    def to_account_type(self) -> AccountType:
        return _BREADSCHED_TYPE_FOR_SOURCE[self]


_CLASS_OF: dict[AccountType, AccountClass] = {
    AccountType.ROOT: AccountClass.ROOT,
    AccountType.BANK: AccountClass.ASSET,
    AccountType.CASH: AccountClass.ASSET,
    AccountType.ASSET: AccountClass.ASSET,
    AccountType.INVESTMENT: AccountClass.ASSET,
    AccountType.RETIREMENT: AccountClass.ASSET,
    AccountType.FSA: AccountClass.ASSET,
    AccountType.ESCROW: AccountClass.ASSET,
    AccountType.RECEIVABLE: AccountClass.ASSET,
    AccountType.CREDIT: AccountClass.LIABILITY,
    AccountType.LOAN: AccountClass.LIABILITY,
    AccountType.LIABILITY: AccountClass.LIABILITY,
    AccountType.INCOME: AccountClass.INCOME,
    AccountType.EXPENSE: AccountClass.EXPENSE,
    AccountType.EQUITY: AccountClass.EQUITY,
    AccountType.TECHNICAL: AccountClass.ASSET,
}

_GNUCASH_CLASS_OF: dict[GnuCashAccountType, AccountClass] = {
    GnuCashAccountType.ROOT: AccountClass.ROOT,
    GnuCashAccountType.BANK: AccountClass.ASSET,
    GnuCashAccountType.CASH: AccountClass.ASSET,
    GnuCashAccountType.ASSET: AccountClass.ASSET,
    GnuCashAccountType.STOCK: AccountClass.ASSET,
    GnuCashAccountType.MUTUAL: AccountClass.ASSET,
    GnuCashAccountType.CURRENCY: AccountClass.ASSET,
    GnuCashAccountType.RECEIVABLE: AccountClass.ASSET,
    GnuCashAccountType.TRADING: AccountClass.ASSET,
    GnuCashAccountType.CREDIT: AccountClass.LIABILITY,
    GnuCashAccountType.LIABILITY: AccountClass.LIABILITY,
    GnuCashAccountType.PAYABLE: AccountClass.LIABILITY,
    GnuCashAccountType.INCOME: AccountClass.INCOME,
    GnuCashAccountType.EXPENSE: AccountClass.EXPENSE,
    GnuCashAccountType.EQUITY: AccountClass.EQUITY,
    GnuCashAccountType.CHECKING: AccountClass.ASSET,
    GnuCashAccountType.SAVINGS: AccountClass.ASSET,
    GnuCashAccountType.MONEYMRKT: AccountClass.ASSET,
    GnuCashAccountType.CREDITLINE: AccountClass.LIABILITY,
    GnuCashAccountType.CD: AccountClass.ASSET,
}

_BREADSCHED_TYPE_FOR_SOURCE: dict[GnuCashAccountType, AccountType] = {
    GnuCashAccountType.ROOT: AccountType.ROOT,
    GnuCashAccountType.BANK: AccountType.BANK,
    GnuCashAccountType.CASH: AccountType.CASH,
    GnuCashAccountType.ASSET: AccountType.ASSET,
    GnuCashAccountType.STOCK: AccountType.INVESTMENT,
    GnuCashAccountType.MUTUAL: AccountType.INVESTMENT,
    GnuCashAccountType.CURRENCY: AccountType.ASSET,
    GnuCashAccountType.RECEIVABLE: AccountType.RECEIVABLE,
    GnuCashAccountType.TRADING: AccountType.TECHNICAL,
    GnuCashAccountType.CREDIT: AccountType.CREDIT,
    GnuCashAccountType.LIABILITY: AccountType.LIABILITY,
    GnuCashAccountType.PAYABLE: AccountType.LIABILITY,
    GnuCashAccountType.INCOME: AccountType.INCOME,
    GnuCashAccountType.EXPENSE: AccountType.EXPENSE,
    GnuCashAccountType.EQUITY: AccountType.EQUITY,
    GnuCashAccountType.CHECKING: AccountType.BANK,
    GnuCashAccountType.SAVINGS: AccountType.BANK,
    GnuCashAccountType.MONEYMRKT: AccountType.BANK,
    GnuCashAccountType.CREDITLINE: AccountType.CREDIT,
    GnuCashAccountType.CD: AccountType.ASSET,
}

SEPARATOR = ":"


@dataclass(frozen=True)
class GnuCashAccountField:
    """One source field not promoted into BreadSched semantics, kept as text."""

    name: str
    value_type: str
    value: str

    def serialize(self) -> dict[str, str]:
        return {"name": self.name, "value_type": self.value_type, "value": self.value}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GnuCashAccountField:
        return cls(
            name=str(data.get("name", "")),
            value_type=str(data.get("value_type", "")),
            value=str(data.get("value", "")),
        )


# ------------------------------------------------------- per-type settings (#339)
#
# Each record holds the settings one kind of account uses, so an editor shows, and
# validation checks, the record its account type has. Every account carries all of
# them (a type can change, and a changed type keeps its old settings), and the
# stored form is the flat one earlier versions wrote.


@dataclass(slots=True)
class CardTerms:
    """How a credit card is paid."""

    #: Whether the balance is cleared every month. A card paid in full is a
    #: payment channel; one carrying a balance is a debt that compounds, and the
    #: two do not belong in a forecast together.
    pays_in_full: bool = True
    #: The payment usually made on a card carrying a balance.
    usual_payment: Money | None = None
    #: Day of the month a card payment is due, inferred on import where possible.
    payment_day: int | None = None
    #: Cash account normally used to pay this card. This is BreadSched-owned
    #: relationship data: GnuCash transactions imply it but do not store it on the
    #: card account itself.
    payment_account: str | None = None


@dataclass(slots=True)
class LiabilityTerms:
    """What a debt costs, and what a loan was borrowed against."""

    #: Annual cost of a liability, e.g. 0.1899.
    annual_interest: Decimal = Decimal("0")
    #: For a loan: the asset it was borrowed against. A mortgage without its house
    #: is a debt with no counterpart, and reports equity that is wrong by the value
    #: of the property.
    linked_asset: str | None = None


@dataclass(slots=True)
class FsaPlan:
    """A flexible spending account's plan years."""

    years: list[FsaFundingYear] = _field(default_factory=list)
    #: A dependent care FSA: only what has been contributed is available, claims
    #: need no EOB, and nothing carries over. Otherwise a health care FSA.
    dependent_care: bool = False


@dataclass(slots=True)
class InvestmentSettings:
    """How a holding grows and how its sales are costed."""

    #: Investment growth, e.g. 0.06.
    annual_return: Decimal = Decimal("0")
    #: How a sale's cost is taken from a security's lots: "fifo" (oldest shares
    #: first) or "average" (the average cost of every share held).
    cost_basis_method: str = "fifo"


#: What an editor proposes when depreciation is turned on: a rough figure for a car.
DEFAULT_DEPRECIATION = Decimal("0.15")


@dataclass(slots=True)
class Depreciation:
    """How an ordinary asset (a car, furniture) loses value; ``engine.depreciation``.

    Nothing is posted: the ledger keeps what was paid."""

    #: The share of its value lost each year, e.g. 0.15; zero when it keeps its value.
    annual_rate: Decimal = Decimal("0")
    #: What it was known to be worth on ``valued_on``, from which the decline starts
    #: again; both or neither.
    stated_value: Money | None = None
    valued_on: date | None = None

    @staticmethod
    def rate_from_percent(percent: Decimal) -> Decimal:
        """The yearly share an editor's "15" percent stands for."""
        return percent / 100

    @staticmethod
    def percent_text(annual_rate: Decimal) -> str:
        """A yearly share as an editor shows it: "15" for 0.15, "12.5" for 0.125."""
        return f"{(annual_rate * 100).normalize():f}"


@dataclass(slots=True)
class PlanningChoices:
    """The household's planning choices that override what the type implies."""

    exclude_from_projection: bool = False
    #: None means the default (included) for an eligible type. Ineligible types
    #: are always excluded regardless of this retained preference.
    emergency_fund: bool | None = None
    #: Whether the account is tax-relevant. None follows GnuCash's "tax related"
    #: mark (see ``engine.tax_year.is_tax_relevant``).
    tax_relevant: bool | None = None


class Account(PrimaryObject):
    """A node in the chart of accounts."""

    TABLE = "account"

    def __init__(
        self,
        handle: str | None = None,
        name: str = "",
        atype: AccountType | str = AccountType.ASSET,
        parent: str | None = None,
        commodity: str | None = None,
        code: str = "",
        description: str = "",
        placeholder: bool = False,
        hidden: bool = False,
        commodity_scu: int | None = None,
    ) -> None:
        super().__init__(handle)
        self.name = name
        self.atype = AccountType.parse(atype) if not isinstance(atype, AccountType) else atype
        self.parent = parent
        self.commodity = commodity
        self.code = code
        self.description = description
        self.placeholder = placeholder
        self.hidden = hidden
        self.commodity_scu = commodity_scu
        #: The account's one note, owned by BreadSched; an import seeds it and
        #: refreshes it only while it is unchanged (#385, see ``lib.notes``).
        self.notes = ""
        #: Fingerprint of the source's notes as last imported (``lib.notes``).
        self.imported_notes_digest = ""
        #: Last source-owned GnuCash type, distinct from BreadSched's account type.
        self.source_atype: GnuCashAccountType | None = None
        #: Exact imported identity. Adopted roots/top-level placeholders retain a
        #: BreadSched handle, so the source GUID cannot always be the object handle.
        self.source_guid: str | None = None
        #: Exact type text, including an unrecognized or historical source type.
        self.source_type: str = ""
        #: Typed GnuCash fields which BreadSched does not interpret; shown, and
        #: editable, with the account's imported details.
        self.source_fields: list[GnuCashAccountField] = []
        #: The chart fields and GnuCash fields as last imported (``lib.imported``),
        #: so a re-import changes only what changed in GnuCash and keeps what was
        #: changed here. Empty for an account never imported.
        self.imported_values: dict[str, Any] = {}
        # Per-type settings: these are what turn a chart of accounts into a model.
        self.card = CardTerms()
        self.liability = LiabilityTerms()
        self.fsa = FsaPlan()
        self.investment = InvestmentSettings()
        self.depreciation = Depreciation()
        self.planning = PlanningChoices()

        #: Dashboard group this account belongs to, by name. Held on the account
        #: rather than only in the dashboard's configuration so that adding an
        #: account can place it immediately, and so the answer survives a group
        #: being renamed or rebuilt.
        self.group: str = ""

    # -------------------------------------------------------------- convenience

    @property
    def account_class(self) -> AccountClass:
        return self.atype.account_class

    @property
    def is_root(self) -> bool:
        return self.atype is AccountType.ROOT

    @property
    def carries_balance(self) -> bool:
        """A card that is not cleared monthly, and so accrues interest."""
        return self.atype is AccountType.CREDIT and not self.card.pays_in_full

    @property
    def takes_projection_rate(self) -> bool:
        """Whether a scenario may give this account a rate of its own: a liability
        (its interest) or an investment or retirement account (its return)."""
        return self.account_class is AccountClass.LIABILITY or (
            self.account_class is AccountClass.ASSET and self.atype.is_investment
        )

    @property
    def depreciates(self) -> bool:
        """An ordinary asset set to lose value over time. Other types keep the setting,
        unused, as every per-type record does."""
        return self.atype is AccountType.ASSET and self.depreciation.annual_rate > 0

    @property
    def is_spendable_cash(self) -> bool:
        return self.atype.is_cash_like

    @property
    def emergency_fund_eligible(self) -> bool:
        if not self.atype.supports_emergency_fund:
            return False
        return self.atype is not AccountType.CREDIT or self.carries_balance

    @property
    def emergency_fund_included(self) -> bool:
        """Whether positive economic activity contributes to fund sizing."""
        if not self.emergency_fund_eligible:
            return False
        return self.planning.emergency_fund is not False

    def sign(self) -> int:
        """Multiplier that turns a raw split total into a displayed balance."""
        return 1 if self.atype.is_debit_balance else -1

    # ------------------------------------------------------------ serialisation

    def _serialize(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "atype": self.atype.value,
            "parent": self.parent,
            "commodity": self.commodity,
            "code": self.code,
            "description": self.description,
            "placeholder": self.placeholder,
            "hidden": self.hidden,
            "commodity_scu": self.commodity_scu,
            "notes": self.notes,
            "imported_notes_digest": self.imported_notes_digest,
            "source_atype": self.source_atype.value if self.source_atype is not None else None,
            "source_guid": self.source_guid,
            "source_type": self.source_type,
            "source_fields": [field.serialize() for field in self.source_fields],
            # Written only when set, so every other account's stored form is unchanged.
            **({"imported_values": dict(self.imported_values)} if self.imported_values else {}),
            # The per-type records are stored flat, as before #339.
            "fsa_years": [year.serialize() for year in self.fsa.years],
            "fsa_dependent_care": self.fsa.dependent_care,
            "annual_return": str(self.investment.annual_return),
            "cost_basis_method": self.investment.cost_basis_method,
            "annual_interest": str(self.liability.annual_interest),
            "exclude_from_projection": self.planning.exclude_from_projection,
            "group": self.group,
            "linked_asset": self.liability.linked_asset,
            "pays_in_full": self.card.pays_in_full,
            "usual_payment": (
                [self.card.usual_payment.numerator, self.card.usual_payment.denominator]
                if self.card.usual_payment is not None
                else None
            ),
            "payment_day": self.card.payment_day,
            "card_payment_account": self.card.payment_account,
            "emergency_fund": self.planning.emergency_fund,
            # Written only when set, so every other account's stored form is unchanged.
            **(
                {"tax_relevant": self.planning.tax_relevant}
                if self.planning.tax_relevant is not None
                else {}
            ),
            **(
                {"depreciation": self._serialized_depreciation()}
                if self.depreciation != Depreciation()
                else {}
            ),
        }

    def _serialized_depreciation(self) -> dict[str, Any]:
        terms = self.depreciation
        stored: dict[str, Any] = {"annual_rate": str(terms.annual_rate)}
        if terms.stated_value is not None and terms.valued_on is not None:
            stored["stated_value"] = [terms.stated_value.numerator, terms.stated_value.denominator]
            stored["valued_on"] = terms.valued_on.isoformat()
        return stored

    def _unserialize(self, data: dict[str, Any]) -> None:
        self.name = data["name"]
        self.atype = AccountType.parse(str(data["atype"]))
        self.parent = data.get("parent")
        self.commodity = data.get("commodity")
        self.code = data.get("code", "")
        self.description = data.get("description", "")
        self.placeholder = data.get("placeholder", False)
        self.hidden = data.get("hidden", False)
        raw_scu = data.get("commodity_scu")
        self.commodity_scu = int(raw_scu) if raw_scu is not None else None
        raw_source_type = data.get("source_atype")
        self.source_atype = GnuCashAccountType.parse(raw_source_type) if raw_source_type else None
        raw_source_guid = data.get("source_guid")
        self.source_guid = str(raw_source_guid) if raw_source_guid else None
        self.source_type = str(data.get("source_type", ""))
        if not self.source_type and self.source_atype is not None:
            self.source_type = self.source_atype.value
        self.source_fields = [
            GnuCashAccountField.from_dict(field)
            for field in data.get("source_fields", [])
            if isinstance(field, dict)
        ]
        raw_imported = data.get("imported_values")
        self.imported_values = dict(raw_imported) if isinstance(raw_imported, dict) else {}
        notes = str(data.get("notes", ""))
        if "source_notes" in data:
            # Two notes from 0204 until schema 13 (#385): merged into one.
            self.notes, self.imported_notes_digest = merge_legacy_notes(
                str(data.get("source_notes") or ""), notes
            )
        elif "imported_notes_digest" in data:
            self.notes = notes
            self.imported_notes_digest = str(data.get("imported_notes_digest") or "")
        else:
            # Before 0204 one note served both; it came from GnuCash when the
            # retained source metadata holds the same text.
            imported_note = next(
                (
                    field.value
                    for field in self.source_fields
                    if field.name == "slot:notes" and field.value_type.startswith("string")
                ),
                "",
            )
            self.notes = notes
            self.imported_notes_digest = (
                notes_digest(imported_note) if imported_note == notes else ""
            )
        self.fsa = FsaPlan(
            years=[FsaFundingYear.from_dict(year) for year in data.get("fsa_years", [])],
            dependent_care=bool(data.get("fsa_dependent_care", False)),
        )
        self.investment = InvestmentSettings(
            annual_return=Decimal(data.get("annual_return", "0")),
            cost_basis_method=str(data.get("cost_basis_method", "fifo")),
        )
        decline = data.get("depreciation") or {}
        stated, valued_on = decline.get("stated_value"), decline.get("valued_on")
        self.depreciation = Depreciation(
            annual_rate=Decimal(decline.get("annual_rate", "0")),
            stated_value=Money(*stated) if stated else None,
            valued_on=date.fromisoformat(valued_on) if valued_on else None,
        )
        self.group = data.get("group", "")
        self.liability = LiabilityTerms(
            annual_interest=Decimal(data.get("annual_interest", "0")),
            linked_asset=data.get("linked_asset"),
        )
        usual = data.get("usual_payment")
        payment_account = data.get("card_payment_account")
        self.card = CardTerms(
            pays_in_full=data.get("pays_in_full", True),
            usual_payment=Money(*usual) if usual else None,
            payment_day=data.get("payment_day"),
            payment_account=str(payment_account) if payment_account else None,
        )
        raw_emergency = data.get("emergency_fund")
        raw_tax = data.get("tax_relevant")
        self.planning = PlanningChoices(
            exclude_from_projection=data.get("exclude_from_projection", False),
            emergency_fund=bool(raw_emergency) if raw_emergency is not None else None,
            tax_relevant=bool(raw_tax) if raw_tax is not None else None,
        )

    def __repr__(self) -> str:
        return f"<Account {self.name!r} {self.atype.value}>"
