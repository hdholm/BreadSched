"""What a setup breadlet proposes for a household's book.

A setup breadlet (``gen.plug``, kind ``setup``) asks a household questions and
answers with a :class:`SetupProposal`: the accounts to start with, by full name,
and a beginning plan of bills, paychecks, and loans. It is only a description, so
it can be shown before anything is written, carried over HTTP (as the book API
writes any request, ``api.typed_codec``), and checked as a whole: the book
server's ``apply_setup`` (``services.setup``) validates it against the book and
writes all of it in one undoable step, or none of it.

Accounts are named by their full name (``Expenses:Housing:Rent``) and every other
part names accounts the same way, so a proposal can mention an account the book
already has; an account already there is used, never changed. A parent is listed
before its children, or is already in the book.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..lib.account import SEPARATOR, AccountType
from ..lib.money import Money
from ..lib.recurrence import Recurrence

__all__ = [
    "SetupAccount",
    "SetupLoan",
    "SetupPayLine",
    "SetupPaycheck",
    "SetupProposal",
    "SetupSchedule",
    "parent_path",
]


def parent_path(path: str) -> str:
    """The full name of ``path``'s parent ("" for a top-level account)."""
    return path.rpartition(SEPARATOR)[0]


@dataclass(frozen=True, slots=True)
class SetupAccount:
    """An account to start with, or one the book already has (then used as it is)."""

    path: str
    kind: AccountType
    placeholder: bool = False
    description: str = ""
    #: What it holds or owes today, positive either way, recorded against
    #: Equity:Opening Balances on the proposal's ``opening_date``. Only for an
    #: account the proposal creates.
    opening_balance: Money | None = None
    #: A credit card paid in full each month from this cash account (full name).
    pays_from: str | None = None
    #: A health care FSA's election for the plan year from ``fsa_start`` through
    #: ``fsa_through``.
    fsa_election: Money | None = None
    fsa_start: date | None = None
    fsa_through: date | None = None
    #: A loan's asset (full name), such as the home a mortgage was borrowed against.
    secured_by: str | None = None


@dataclass(frozen=True, slots=True)
class SetupSchedule:
    """A recurring bill or transfer: ``amount`` into ``category`` from ``funding``,
    in the category's planning terms (a positive amount of spending for an expense).
    An estimate until the household confirms it."""

    name: str
    recurrence: Recurrence
    category: str
    funding: str
    amount: Money
    estimate: bool = True


@dataclass(frozen=True, slots=True)
class SetupLoan:
    """A loan repaid in level payments (``engine.loans``): what is owed now, its
    rate, and the years left, paid from ``payment_account`` from ``start``."""

    name: str
    liability: str
    interest_account: str
    payment_account: str
    principal: Money
    #: The annual rate as a fraction (0.065 for 6.5%).
    annual_rate: Decimal
    years: int
    start: date
    #: Escrow added to every payment, and the account it is paid into.
    escrow: Money | None = None
    escrow_account: str | None = None


@dataclass(frozen=True, slots=True)
class SetupPayLine:
    """One line out of gross pay (``engine.payroll.PayrollLine``), by account name."""

    account: str
    amount: Money | None = None
    percent: Decimal | None = None
    memo: str = ""


@dataclass(frozen=True, slots=True)
class SetupPaycheck:
    """A job's paycheck: a payroll template of the same name and its schedule."""

    name: str
    income_account: str
    deposit_account: str
    gross: Money
    recurrence: Recurrence
    lines: tuple[SetupPayLine, ...] = ()


@dataclass(frozen=True, slots=True)
class SetupProposal:
    """Everything a setup breadlet proposes, shown before it is written."""

    title: str
    opening_date: date
    accounts: tuple[SetupAccount, ...] = ()
    schedules: tuple[SetupSchedule, ...] = ()
    loans: tuple[SetupLoan, ...] = ()
    paychecks: tuple[SetupPaycheck, ...] = ()
    #: Book settings to record, such as ``household.country``.
    settings: tuple[tuple[str, str], ...] = ()
    #: An ISO 4217 code to make the book's currency; used only while the book
    #: has no transactions, so no amount already recorded changes its meaning.
    currency: str | None = None
    #: What the household might do next, shown with the proposal.
    notes: tuple[str, ...] = ()
