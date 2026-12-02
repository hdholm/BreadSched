"""Turning schedules into ledger entries.

Posting is idempotent: an occurrence is identified by (schedule handle, date), and
``post_due`` skips any occurrence already present in the ledger.  That matters
because the natural trigger for posting is "whenever the book is opened", which on
a laptop that sleeps through a month boundary can easily happen twice in a minute.
"""

from __future__ import annotations

import calendar
import weakref
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum

from ..db.base import DbTxn
from ..db.sqlite import DbSQLite
from ..lib.account import Account, AccountClass, AccountType
from ..lib.base import create_handle
from ..lib.commodity import CommodityPrice
from ..lib.formula import FormulaError, evaluate
from ..lib.money import Money
from ..lib.recurrence import PeriodType, Recurrence, add_months
from ..lib.schedule_versions import ResolvedLeg
from ..lib.scheduled import ScheduledSplit, ScheduledTransaction
from ..lib.transaction import Split, Transaction
from . import card_payment
from .currency import book_currency, commodity_fraction
from .plan_allocations import account_classes, allocate_posted

__all__ = [
    "Occurrence",
    "payments_ledger",
    "first_pending",
    "next_dates",
    "listed_date",
    "pending_occurrences",
    "AccountPaymentDefinition",
    "AccountPaymentOccurrence",
    "ScheduleEditability",
    "ScheduleEditProjection",
    "ScheduleEditorMode",
    "ScheduleSplitProjection",
    "account_payment_definitions",
    "apply_formula_inputs",
    "already_posted",
    "delete_definition",
    "due_occurrences",
    "entered_transaction",
    "LegPricing",
    "UnpricedLegError",
    "leg_pricings",
    "price_legs",
    "record_leg_price",
    "transaction_currency",
    "next_pending",
    "ReviewStage",
    "review_occurrences",
    "duplicate_definition",
    "duplicate_saved_definition",
    "forecast_occurrences",
    "from_transaction",
    "post_due",
    "post_occurrences",
    "skip_occurrences",
    "schedule_editability",
    "schedule_edit_projection",
    "upcoming_occurrences",
]


class ScheduleEditorMode(str, Enum):
    """Editor that can reproduce a saved definition without semantic loss."""

    READ_ONLY = "read_only"
    FIXED = "fixed"
    FORMULA = "formula"


@dataclass(frozen=True, slots=True)
class ScheduleEditability:
    """One shared editability decision for every presentation and write path."""

    mode: ScheduleEditorMode
    reason: str = ""

    @property
    def editable(self) -> bool:
        return self.mode is not ScheduleEditorMode.READ_ONLY


@dataclass(frozen=True, slots=True)
class ScheduleSplitProjection:
    """One fixed editor row derived without presentation-specific guessing."""

    index: int
    account: str
    amount: Money
    ledger_direction: int
    opposite_direction: bool = False


@dataclass(frozen=True, slots=True)
class ScheduleEditProjection:
    """The shared, lossless view of a definition exposed to schedule editors."""

    editability: ScheduleEditability
    primary: ScheduleSplitProjection | None = None
    funding: ScheduleSplitProjection | None = None
    additional: tuple[ScheduleSplitProjection, ...] = ()
    formula_split_indices: tuple[int, ...] = ()


def schedule_editability(
    db: DbSQLite,
    scheduled: ScheduledTransaction | None,
) -> ScheduleEditability:
    """Return the safe editor mode and an actionable reason when protected."""
    return schedule_edit_projection(db, scheduled).editability


def schedule_edit_projection(
    db: DbSQLite,
    scheduled: ScheduledTransaction | None,
) -> ScheduleEditProjection:
    """Return the one editor projection shared by GTK, web, API, and save guards."""
    protected = ScheduleEditorMode.READ_ONLY

    def read_only(reason: str) -> ScheduleEditProjection:
        return ScheduleEditProjection(ScheduleEditability(protected, reason))

    if scheduled is None:
        return read_only("No scheduled transaction is selected.")
    if unsupported_reason := getattr(scheduled, "unsupported_reason", ""):
        return read_only(unsupported_reason)
    formula_problem = scheduled.formula_problem() if hasattr(scheduled, "formula_problem") else None
    if formula_problem:
        return read_only(
            f"This imported formula cannot currently be evaluated ({formula_problem}). "
            "Its original text remains preserved.",
        )
    supported_periods = {
        PeriodType.DAY,
        PeriodType.WEEK,
        PeriodType.SEMI_MONTH,
        PeriodType.MONTH,
        PeriodType.NTH_WEEKDAY,
        PeriodType.LAST_WEEKDAY,
        PeriodType.YEAR,
        PeriodType.ONCE,
    }
    if scheduled.recurrence.period not in supported_periods:
        return read_only(
            "This schedule uses a recurrence that the schedule editor cannot yet "
            "reproduce without changing its meaning.",
        )
    formula_indices = tuple(index for index, split in enumerate(scheduled.splits) if split.formula)
    if formula_indices:
        return ScheduleEditProjection(
            ScheduleEditability(ScheduleEditorMode.FORMULA),
            formula_split_indices=formula_indices,
        )
    if len(scheduled.splits) < 2:
        return read_only(
            "This imported schedule does not have enough split information for "
            "the fixed schedule editor to reproduce it safely.",
        )

    accounts: list[Account] = []
    for split in scheduled.splits:
        account = db.get_account(split.account)
        if account is None:
            return read_only(
                "This schedule references an account that is not available, so the "
                "editor cannot reproduce its splits safely."
            )
        accounts.append(account)

    classes = [account.account_class for account in accounts]
    planning_flow_splits = sum(split.planning_flow is not None for split in scheduled.splits)
    has_income_expense = any(
        value in {AccountClass.INCOME, AccountClass.EXPENSE} for value in classes
    )
    ordinary_balance_transfer = False
    if not has_income_expense and planning_flow_splits == 0:
        ordinary_balance_transfer = all(
            value in {AccountClass.ASSET, AccountClass.LIABILITY} for value in classes
        )
        if ordinary_balance_transfer:
            resolved = [split.resolve(scheduled.variables) for split in scheduled.splits]
            positives = [value for value in resolved if value > 0]
            negatives = [value for value in resolved if value < 0]
            ordinary_balance_transfer = (
                len(positives) == 1 and bool(negatives) and sum(resolved, Money(0)) == Money(0)
            )
    if not has_income_expense and planning_flow_splits < 1 and not ordinary_balance_transfer:
        return read_only(
            "This schedule has neither an Income/Expense leg, an explicit "
            "planning-purpose leg, nor an unambiguous fixed balance-sheet "
            "transfer that the schedule editor can use as its primary amount.",
        )

    indexed = list(enumerate(zip(accounts, scheduled.splits, strict=True)))
    investment = [item for item in indexed if item[1][1].investment_activity is not None]
    primary = investment[0] if len(indexed) == 2 and investment else None
    if primary is None:
        primary = next(
            (
                item
                for item in indexed
                if item[1][0].account_class in {AccountClass.INCOME, AccountClass.EXPENSE}
            ),
            None,
        )
    if primary is None:
        primary = next((item for item in indexed if item[1][1].planning_flow is not None), None)
    if primary is None and investment:
        primary = investment[0]
    if primary is None and ordinary_balance_transfer:
        primary = next(item for item in indexed if item[1][1].resolve(scheduled.variables) > 0)
    if primary is None:
        return read_only(
            "This schedule has no unambiguous primary split that the fixed schedule "
            "editor can preserve."
        )

    others = [item for item in indexed if item[0] != primary[0]]
    funding_options = [
        item
        for item in others
        if item[1][0].account_class not in {AccountClass.INCOME, AccountClass.EXPENSE}
        and item[1][1].planning_flow is None
    ]
    abnormal_funding = [
        item
        for item in funding_options
        if item[1][1].resolve(scheduled.variables) * item[1][0].sign() <= 0
    ]
    funding = (
        abnormal_funding[0]
        if len(abnormal_funding) == 1
        else funding_options[-1]
        if funding_options
        else others[-1]
        if others
        else None
    )
    if funding is None:
        return read_only(
            "This schedule has no ordinary funding split that the fixed schedule "
            "editor can preserve.",
        )

    def projected(item, *, additional: bool = False) -> ScheduleSplitProjection:
        index, (account, split) = item
        resolved = split.resolve(scheduled.variables)
        if split.investment_activity is not None:
            normal = abs(resolved)
        elif split.planning_flow is not None:
            normal = split.planning_flow.plan_amount(resolved)
        else:
            normal = resolved * account.sign()
        return ScheduleSplitProjection(
            index=index,
            account=account.handle,
            amount=abs(normal),
            ledger_direction=1 if resolved >= 0 else -1,
            opposite_direction=additional and normal < 0,
        )

    additional = tuple(projected(item, additional=True) for item in others if item[0] != funding[0])
    return ScheduleEditProjection(
        ScheduleEditability(ScheduleEditorMode.FIXED),
        primary=projected(primary),
        funding=projected(funding),
        additional=additional,
    )


def apply_formula_inputs(
    db: DbSQLite,
    scheduled: ScheduledTransaction,
    formulas: dict[int, str],
    variables: dict[str, str],
) -> ScheduledTransaction:
    """Clone a formula definition and replace only its validated formula inputs."""
    projection = schedule_edit_projection(db, scheduled)
    if projection.editability.mode is not ScheduleEditorMode.FORMULA:
        raise ValueError(
            projection.editability.reason or "this schedule is not editable with the formula editor"
        )
    expected = set(projection.formula_split_indices)
    if set(formulas) != expected:
        raise ValueError("formula updates must include every formula split and no other fields")
    checked_variables: dict[str, str] = {}
    for name, value in variables.items():
        if not name.isidentifier() or not isinstance(value, str) or not value.strip():
            raise ValueError("formula variables must use identifier names and non-empty values")
        try:
            evaluate(value, {})
        except (FormulaError, ValueError, ArithmeticError) as exc:
            raise ValueError(f"formula variable {name!r} is invalid: {exc}") from exc
        checked_variables[name] = value.strip()

    candidate = ScheduledTransaction.from_dict(scheduled.serialize())
    candidate.variables = checked_variables
    for index, expression in formulas.items():
        if not isinstance(expression, str) or not expression.strip():
            raise ValueError("formula expressions cannot be blank")
        candidate.splits[index].formula = expression.strip()
    if problem := candidate.formula_problem():
        raise ValueError(f"formula expressions or variables are invalid ({problem})")
    return candidate


@dataclass(slots=True)
class Occurrence:
    """A single firing of a schedule, real or hypothetical.

    ``amount`` is what is still due of it: less what payments counted toward it
    already (``applied``), so a partly paid bill posts only its remainder.
    """

    schedule: ScheduledTransaction
    when: date
    amount: Money
    applied: Money = field(default_factory=lambda: Money(0))

    @property
    def name(self) -> str:
        return self.schedule.name

    def instantiate(self, fraction: int = 100) -> Transaction:
        return self.schedule.instantiate(self.when, fraction=fraction)


class UnpricedLegError(ValueError):
    """A leg buys or sells a commodity that has no quote to price it (#417)."""

    def __init__(self, schedule: str, when: date, account: str, commodity: str) -> None:
        super().__init__(f"no quote prices {commodity[:8]} on or before {when.isoformat()}")
        self.schedule = schedule
        self.when = when
        self.account = account
        self.commodity = commodity


@dataclass(frozen=True, slots=True)
class LegPricing:
    """How one leg in another commodity is priced: the quote, and the units it gives."""

    split: Split
    commodity: str
    currency: str
    #: The latest stored quote on or before the date, or ``None`` when there is none.
    quote: CommodityPrice | None
    #: The commodity's value in ``currency``, from ``quote`` (inverted if need be).
    price: Money | None
    #: Units the leg's value buys at ``price``, rounded to the commodity's unit.
    units: Money | None


def transaction_currency(db: DbSQLite, transaction: Transaction) -> str | None:
    if transaction.currency is not None:
        return transaction.currency
    found = book_currency(db)
    return found.handle if found is not None else None


def leg_pricings(db: DbSQLite, transaction: Transaction) -> list[LegPricing]:
    """Every leg whose account holds another commodity than the transaction's
    currency (shares, or a foreign currency), with the quote that prices it."""
    currency = transaction_currency(db, transaction)
    if currency is None:
        return []
    found = []
    when = transaction.post_date
    for split in transaction.splits:
        account = db.get_account(split.account)
        commodity = account.commodity if account is not None else None
        if not commodity or commodity == currency:
            continue
        direct = next(db.iter_prices(commodity=commodity, currency=currency, through=when), None)
        inverse = next(db.iter_prices(commodity=currency, currency=commodity, through=when), None)
        quote: CommodityPrice | None
        if direct is not None and (inverse is None or direct.quote_date >= inverse.quote_date):
            quote, price = direct, direct.value
        elif inverse is not None:
            quote = inverse
            price = Money(inverse.value.denominator, inverse.value.numerator)
        else:
            quote, price = None, None
        units = (
            Money(
                split.value.numerator * price.denominator,
                split.value.denominator * price.numerator,
            ).quantize(commodity_fraction(db, commodity))
            if price is not None
            else None
        )
        found.append(LegPricing(split, commodity, currency, quote, price, units))
    return found


def price_legs(db: DbSQLite, transaction: Transaction) -> None:
    """Give each leg in another commodity its quantity from a stored quote (#417).

    A schedule stores what each leg is worth in the transaction's currency, never
    a number of shares, since a share price moves between occurrences. A leg
    posted to a 401(k) fund or a foreign-currency account therefore takes its
    quantity from the latest quote of that commodity on or before the
    transaction's date (a direct quote, else the inverse of one), rounded to the
    commodity's smallest unit. Without such a quote it raises
    :class:`UnpricedLegError` rather than post shares equal to the dollar value;
    the interfaces fetch an online quote or ask for the price before entering.
    """
    for leg in leg_pricings(db, transaction):
        if leg.units is None:
            raise UnpricedLegError(
                transaction.scheduled_from or "",
                transaction.post_date,
                leg.split.account,
                leg.commodity,
            )
        leg.split.quantity = leg.units


def record_leg_price(
    db: DbSQLite, txn: DbTxn, commodity: str, currency: str, when: date, value: Money
) -> CommodityPrice:
    """Save the price the user gave for a leg, as a dated manual quote.

    A manual quote already saved for the same pair and date is replaced, as the
    Security Prices window does.
    """
    existing = next(
        (
            item
            for item in db.iter_prices(commodity=commodity, currency=currency, through=when)
            if item.quote_date == when and item.source == "breadsched"
        ),
        None,
    )
    price = CommodityPrice(
        handle=existing.handle if existing is not None else None,
        commodity=commodity,
        currency=currency,
        quote_date=when,
        value=value,
    )
    if existing is None:
        db.add_price(price, txn)
    else:
        db.commit_price(price, txn)
    return price


def entered_transaction(
    db: DbSQLite,
    schedule: ScheduledTransaction,
    when: date,
    *,
    remaining: Money | None = None,
) -> Transaction:
    """The transaction one occurrence enters into the ledger, every leg priced.

    ``remaining`` is what is still due of a partly paid occurrence: every leg is
    scaled to it, the last taking the rounding so the entry balances.
    """
    fraction = commodity_fraction(db, schedule.currency)
    real = schedule.instantiate(when, fraction=fraction)
    full = schedule.amount(when=when)
    if remaining is not None and full and remaining != full:
        ratio = remaining / full
        scaled = [(split.value * ratio).quantize(fraction) for split in real.splits]
        scaled[-1] = -sum(scaled[:-1], Money(0))
        for split, value in zip(real.splits, scaled, strict=True):
            if split.value:
                split.quantity = split.quantity * (value / split.value)
            split.value = value
    price_legs(db, real)
    return real


def payments_ledger(db: DbSQLite) -> _OpenOccurrences:
    """One reading of the book's payments toward occurrences, to share across many
    schedules' :func:`pending_occurrences`."""
    return _OpenOccurrences(db)


#: Each open book's payments toward occurrences, with the revision they were read
#: at. Reading them scans every linked transaction, and building the Dashboard asks
#: "is this occurrence still to come?" for every schedule: one reading per book state
#: serves them all, and any committed change, undo or redo moves the revision on.
_PAYMENTS_READ: weakref.WeakKeyDictionary[DbSQLite, tuple[tuple[object, int], dict]] = (
    weakref.WeakKeyDictionary()
)


def _payments(db: DbSQLite) -> dict:
    """The book's payments toward each occurrence key, read once per revision.

    Inside an open write the book may already differ from its committed revision,
    so it is read afresh there and not kept.
    """
    from .plan_allocations import occurrence_actuals

    if getattr(db, "_active_txn", None) is not None:
        return occurrence_actuals(db)
    # The file too: a book object can be reopened on another book.
    state = (db.path, db.revision())
    kept = _PAYMENTS_READ.get(db)
    if kept is not None and kept[0] == state:
        return kept[1]
    found = occurrence_actuals(db)
    _PAYMENTS_READ[db] = (state, found)
    return found


def occurrence_payments(db: DbSQLite) -> dict:
    """Occurrence key → every transaction counting toward it, read once per revision
    (``plan_allocations.occurrence_actuals``); read it, never change it."""
    return _payments(db)


class _OpenOccurrences:
    """What payments counted toward each occurrence, read once when first asked."""

    def __init__(self, db: DbSQLite) -> None:
        self.db = db
        self._actuals: dict | None = None

    def remainder(self, schedule: ScheduledTransaction, when: date) -> tuple[Money, Money] | None:
        """(still due, applied) for an open occurrence; None once it expects nothing:
        closed early, linked whole, or paid in full."""
        if when in schedule.closed_occurrences:
            return None
        full = schedule.amount(when=when)
        if self._actuals is None:
            self._actuals = _payments(self.db)
        parts = self._actuals.get(schedule.occurrence_key(when), ())
        if not parts:
            return full, Money(0)
        if any(part.whole for part in parts):
            return None
        expected = parts[0].planned_amount if parts[0].planned_amount is not None else full
        applied = sum((part.amount for part in parts), Money(0))
        if applied >= expected:
            return None
        return expected - applied, applied


@dataclass(slots=True)
class AccountPaymentDefinition:
    """A monthly card payment whose durable source is the account configuration.

    It deliberately is not a :class:`ScheduledTransaction`: the amount is derived
    from the live card balance, and saving a copied schedule would create a second
    source of truth. The definition can be inspected in Scheduled and Upcoming;
    editing it returns to the card account.
    """

    account: str
    name: str
    recurrence: Recurrence
    next_due: date
    amount_due: Money
    payment_account: str | None
    pays_in_full: bool
    handle: str
    description: str
    placeholder: bool = False
    auto_create: bool = False
    enabled: bool = True
    variables: dict[str, str] | None = None

    @property
    def splits(self) -> list[ScheduledSplit]:
        if self.payment_account is None or self.amount_due <= 0:
            return []
        return [
            ScheduledSplit(self.account, self.amount_due, memo="Card payment"),
            ScheduledSplit(self.payment_account, -self.amount_due, memo="Card payment"),
        ]

    def amount(self, *_args, **_kwargs) -> Money:
        return self.amount_due

    def legs_at(self, when: date | None = None) -> list[ResolvedLeg]:
        """The payment's two legs, as a saved schedule's :meth:`legs_at` gives its own."""
        return [
            ResolvedLeg(split, split.amount or Money(0), "card balance") for split in self.splits
        ]


@dataclass(slots=True)
class AccountPaymentOccurrence:
    """One informational firing of an account-linked card payment."""

    schedule: AccountPaymentDefinition
    when: date
    amount: Money

    @property
    def name(self) -> str:
        return self.schedule.name


def _card_accounts_covered_by_schedules(
    db: DbSQLite,
    schedules: list[ScheduledTransaction],
    as_of: date,
) -> set[str]:
    """Cards already paid by an enabled explicit schedule."""
    covered: set[str] = set()
    for scheduled in schedules:
        if not scheduled.enabled or not scheduled.usable:
            continue
        when = _representative_unresolved_occurrence(db, scheduled, as_of)
        if when is None:
            continue
        for handle, amount in scheduled.resolved_splits(when=when):
            account = db.get_account(handle)
            if account is not None and account.atype is AccountType.CREDIT and amount > 0:
                covered.add(handle)
    return covered


def _representative_unresolved_occurrence(
    db: DbSQLite,
    scheduled: ScheduledTransaction,
    as_of: date,
) -> date | None:
    """Return a date proving that a saved definition still covers the account.

    An unbounded or not-yet-finished definition has a current/future occurrence.
    A bounded definition only remains authoritative after its end while one of its
    occurrences is still genuinely pending. This prevents a completed one-time or
    finite schedule from suppressing the account-owned card bill forever.
    """
    current_or_future = scheduled.recurrence.next_after(as_of - timedelta(days=1))
    if current_or_future is not None:
        return current_or_future

    since = scheduled.last_posted + timedelta(days=1) if scheduled.last_posted else None
    for when in scheduled.recurrence.occurrences(as_of, since=since):
        if when in scheduled.skipped or already_posted(db, scheduled.handle, when):
            continue
        return when
    return None


def _payment_recorded(
    db: DbSQLite,
    account: str,
    payment_account: str | None,
    start: date,
    end: date,
) -> bool:
    """Whether an actual cash-to-card payment has occurred in this due window."""
    for transaction in db.iter_transactions(account=account, start=start, end=end):
        if transaction.value_for(account) <= 0:
            continue
        if payment_account is not None:
            if transaction.value_for(payment_account) < 0:
                return True
            continue
        for split in transaction.splits:
            if split.account == account or split.value >= 0:
                continue
            source = db.get_account(split.account)
            if source is not None and source.atype.is_cash_like:
                return True
    return False


def _reconciled_statement_due(
    db: DbSQLite, account: Account, today: date
) -> card_payment.CardPaymentDue | None:
    """The latest reconciled statement's payment, while it is the one now due: its
    due date is today or later, or it is still unpaid."""
    statement = card_payment.latest_statement(db, account.handle)
    if statement is None:
        return None
    due = card_payment.statement_payment_due(db, statement, today)
    if due is None or due.schedule is not None:
        return None
    if due.due_date < today and due.settled:
        # Paid and past: the card's own terms take the next cycle from here.
        return None
    return due


def planned_card_accounts(
    db: DbSQLite,
    as_of: date,
    schedules: list[ScheduledTransaction] | None = None,
) -> list[Account]:
    """Cards whose payments BreadSched generates from their payment settings: a
    payment day and a payment account, not hidden, and not already paid by an
    explicit schedule. Plan and Projection pay them as the Dashboard expects."""
    saved = list(schedules) if schedules is not None else list(db.iter_scheduled())
    covered = _card_accounts_covered_by_schedules(db, saved, as_of)
    return [
        account
        for account in db.iter_accounts()
        if account.atype is AccountType.CREDIT
        and not account.hidden
        and account.card.payment_day is not None
        and account.card.payment_account
        and db.get_account(account.card.payment_account) is not None
        and account.handle not in covered
    ]


def card_payment_amount(account: Account, owed: Money) -> Money:
    """What a card's payment is when it owes ``owed``: all of it when paid in full,
    otherwise its usual payment, never more than it owes."""
    return _account_payment_amount(account, owed)


def _account_payment_amount(account: Account, balance: Money) -> Money:
    if balance <= 0:
        return Money(0)
    if account.card.pays_in_full:
        return balance
    if account.card.usual_payment is not None and account.card.usual_payment > 0:
        return min(balance, account.card.usual_payment)
    return Money(0)


def _account_payment_definition(
    account: Account,
    name: str,
    due: date,
    amount: Money,
    *,
    next_cycle: bool = False,
) -> AccountPaymentDefinition:
    recurrence = Recurrence(
        PeriodType.MONTH,
        start=due,
        day_of_month=account.card.payment_day,
    )
    suffix = f":{due.isoformat()}" if next_cycle else ""
    return AccountPaymentDefinition(
        account=account.handle,
        name=name,
        recurrence=recurrence,
        next_due=due,
        amount_due=amount,
        payment_account=account.card.payment_account,
        pays_in_full=account.card.pays_in_full,
        handle=f"account-payment:{account.handle}{suffix}",
        description=name,
        variables={},
    )


def unconfigured_card_balances(
    db: DbSQLite,
    as_of: date | None = None,
    schedules: list[ScheduledTransaction] | None = None,
) -> list[Account]:
    """Visible cards that owe a balance but have no payment day or payment schedule.

    Such a balance produces no account-linked payment, so near-term cash needs
    cannot include it. Presentations disclose these cards instead of implying the
    card needs nothing.
    """
    today = as_of or date.today()
    saved = list(schedules) if schedules is not None else list(db.iter_scheduled())
    covered = _card_accounts_covered_by_schedules(db, saved, today)
    from . import ledger

    return [
        account
        for account in db.iter_accounts()
        if account.atype is AccountType.CREDIT
        and not account.hidden
        and not account.placeholder
        and account.card.payment_day is None
        and account.handle not in covered
        and ledger.balance_recursive_amount(db, account.handle, as_of=today).value > 0
    ]


def account_payment_definitions(
    db: DbSQLite,
    as_of: date | None = None,
    schedules: list[ScheduledTransaction] | None = None,
) -> list[AccountPaymentDefinition]:
    """Build account-owned card payment definitions without persisting duplicates."""
    today = as_of or date.today()
    saved = list(schedules) if schedules is not None else list(db.iter_scheduled())
    covered = _card_accounts_covered_by_schedules(db, saved, today)
    month = date(today.year, today.month, 1)
    definitions: list[AccountPaymentDefinition] = []
    from . import ledger

    for account in db.iter_accounts():
        if (
            account.atype is not AccountType.CREDIT
            or account.hidden
            or account.card.payment_day is None
            or account.handle in covered
        ):
            continue
        candidate = add_months(month, 0, day=account.card.payment_day)
        payment_recorded = today >= candidate and _payment_recorded(
            db,
            account.handle,
            account.card.payment_account,
            add_months(candidate, -1, day=account.card.payment_day) + timedelta(days=1),
            today,
        )
        balance = ledger.balance_recursive_amount(db, account.handle, as_of=today).value
        name = f"{db.full_name(account) or account.name} payment"

        reconciled = _reconciled_statement_due(db, account, today)
        if reconciled is not None:
            # A reconciled statement says what is owed and when: its payment is
            # due until what is paid since reaches its balance, or its minimum.
            if reconciled.settled:
                following = card_payment.statement_due_date(account, reconciled.due_date)
                amount = _account_payment_amount(account, balance)
                if following is not None and amount > 0:
                    definitions.append(
                        _account_payment_definition(account, name, following, amount)
                    )
            else:
                definitions.append(
                    _account_payment_definition(
                        account, name, reconciled.due_date, reconciled.remaining
                    )
                )
            continue

        if today > candidate and not payment_recorded:
            statement_balance = ledger.balance_recursive_amount(
                db, account.handle, as_of=candidate
            ).value
            overdue_amount = _account_payment_amount(account, statement_balance)
            if overdue_amount > 0:
                definitions.append(
                    _account_payment_definition(account, name, candidate, overdue_amount)
                )
            following = add_months(month, 1, day=account.card.payment_day)
            residual = max(balance - overdue_amount, Money(0))
            following_amount = _account_payment_amount(account, residual)
            if following_amount > 0:
                definitions.append(
                    _account_payment_definition(
                        account, name, following, following_amount, next_cycle=True
                    )
                )
            continue

        due = add_months(month, 1, day=account.card.payment_day) if payment_recorded else candidate
        amount = _account_payment_amount(account, balance)
        definitions.append(_account_payment_definition(account, name, due, amount))
    return sorted(definitions, key=lambda item: (item.name, item.next_due))


def upcoming_occurrences(
    db: DbSQLite,
    as_of: date | None = None,
    horizon_days: int = 30,
) -> list[Occurrence | AccountPaymentOccurrence]:
    """Committed due activity plus non-posting account-linked card payments.

    Planning estimates deliberately stay in Plan and Projection. They are not
    obligations that can become due, overdue, or eligible for posting.
    """
    today = as_of or date.today()
    found: list[Occurrence | AccountPaymentOccurrence] = list(
        occurrence
        for occurrence in due_occurrences(db, as_of=today, horizon_days=horizon_days)
        if not occurrence.schedule.placeholder
    )
    horizon = today + timedelta(days=horizon_days)
    for definition in account_payment_definitions(db, as_of=today):
        if definition.amount_due <= 0 or definition.next_due > horizon:
            continue
        found.append(
            AccountPaymentOccurrence(
                schedule=definition,
                when=definition.next_due,
                amount=definition.amount_due,
            )
        )
    return sorted(found, key=lambda item: (item.when, item.name))


def duplicate_definition(source: ScheduledTransaction) -> ScheduledTransaction:
    """Copy a definition with independent identity and no completed-occurrence state."""
    duplicate = ScheduledTransaction.from_dict(source.serialize())
    duplicate.handle = create_handle()
    duplicate.gid = ""
    duplicate.change = 0
    duplicate.name = f"{source.name} copy"
    if duplicate.description == source.name:
        duplicate.description = duplicate.name
    duplicate.last_posted = None
    duplicate.skipped = []
    return duplicate


def duplicate_saved_definition(
    db: DbSQLite, handle: str, *, name: str | None = None
) -> ScheduledTransaction:
    """Persist an exact independent copy, including protected custom structure."""
    source = db.get_scheduled(handle)
    if source is None:
        raise KeyError(handle)
    duplicate = duplicate_definition(source)
    if name is not None:
        chosen = name.strip()
        if not chosen:
            raise ValueError("give the copied schedule a name")
        old_name = duplicate.name
        duplicate.name = chosen
        if duplicate.description == old_name:
            duplicate.description = chosen
    with db.transaction(f"Duplicate scheduled {source.name}") as txn:
        db.add_scheduled(duplicate, txn)
    return duplicate


def from_transaction(transaction: Transaction) -> ScheduledTransaction:
    """Build an unsaved template from every financial leg of an actual, to repeat it.

    It repeats monthly from a month after the actual (#392): the actual itself is
    already in the ledger, so a draft starting on its date would come up due at
    once and post it again. A transaction late in its month keeps its day, the last
    day staying the last, in months too short to hold it.
    """
    posted = transaction.post_date
    last = calendar.monthrange(posted.year, posted.month)[1]
    day = -1 if posted.day == last else posted.day if posted.day > 28 else None
    draft = ScheduledTransaction(
        name=transaction.description or "Scheduled transaction",
        description=transaction.description,
        recurrence=Recurrence(
            PeriodType.MONTH, start=add_months(posted, 1, day=day), day_of_month=day
        ),
        splits=[
            ScheduledSplit(
                split.account,
                split.value,
                memo=split.memo,
                planning_flow=split.planning_flow,
                investment_activity=split.investment_activity,
            )
            for split in transaction.splits
        ],
        currency=transaction.currency,
    )
    # Its number, notes, tags, and documents repeat with it (schema 15).
    draft.num = transaction.num
    draft.notes = transaction.notes or ""
    draft.tags = list(transaction.tags)
    draft.attachments = list(transaction.attachments)
    return draft


def delete_definition(db: DbSQLite, handle: str) -> ScheduledTransaction:
    """Delete a baseline schedule without leaving live scenario references behind."""
    source = db.get_scheduled(handle)
    if source is None:
        raise KeyError(handle)
    scenarios = [
        scenario.name
        for scenario in db.iter_scenarios()
        if any(item.source_schedule == handle for item in scenario.schedule_overrides)
    ]
    if scenarios:
        names = ", ".join(sorted(scenarios))
        raise ValueError(
            f"remove this schedule's override from scenario(s) {names} before deleting it"
        )
    with db.transaction(f"Delete scheduled {source.name}") as txn:
        db.remove_scheduled(handle, txn)
    return source


def already_posted(db: DbSQLite, schedule_handle: str, when: date) -> bool:
    """Whether a transaction posted from this schedule is dated ``when``.

    Asked of the database without decoding the day's transactions (#389).
    """
    return db.has_scheduled_posting(schedule_handle, when)


def due_occurrences(
    db: DbSQLite,
    as_of: date | None = None,
    horizon_days: int | None = None,
    window: Callable[[ScheduledTransaction], int] | None = None,
) -> list[Occurrence]:
    """Occurrences that should already have been posted, plus any within advance days.

    ``horizon_days`` overrides each schedule's own ``advance_days``, which is what
    the "show me the next 30 days" filter in the UI uses; ``window`` instead gives
    each schedule its own number of days ahead.
    """
    today = as_of or date.today()
    found: list[Occurrence] = []
    ledger = _OpenOccurrences(db)
    for sched in db.iter_scheduled():
        if not sched.usable:
            continue
        if not sched.enabled:
            continue
        if window is not None:
            advance = window(sched)
        else:
            advance = horizon_days if horizon_days is not None else sched.advance_days
        until = today + timedelta(days=advance)
        found.extend(pending_occurrences(db, sched, until, ledger=ledger))
    return sorted(found, key=lambda o: (o.when, o.name))


def pending_occurrences(
    db: DbSQLite,
    schedule: ScheduledTransaction,
    until: date,
    *,
    after: date | None = None,
    ledger: _OpenOccurrences | None = None,
) -> Iterator[Occurrence]:
    """The schedule's occurrences through ``until`` still to enter or skip.

    The one answer to "is this occurrence still to come?": one already entered
    (posted, early or not), skipped, closed, or paid another way is not; for an
    estimate or a paused schedule, which is never entered, every date on the
    calendar not skipped is. ``after`` keeps only those later than that date. The
    due review, Enter Next, the Scheduled list's next date, and the Dashboard's
    bills and income all read it.
    """
    if not schedule.postable:
        # An estimate (or a paused schedule) is never entered: each of its dates
        # on the calendar, less the skipped ones, is still to come.
        start = after + timedelta(days=1) if after is not None else None
        for when in schedule.recurrence.occurrences(until, since=start):
            if when not in schedule.skipped:
                yield Occurrence(schedule, when, schedule.amount(when=when), Money(0))
        return
    since = schedule.last_posted + timedelta(days=1) if schedule.last_posted else None
    if after is not None and (since is None or since <= after):
        since = after + timedelta(days=1)
    ledger = ledger or _OpenOccurrences(db)
    for when in schedule.upcoming(until, since=since):
        if when in schedule.skipped or already_posted(db, schedule.handle, when):
            continue
        still = ledger.remainder(schedule, when)
        if still is None:
            continue  # closed, or paid another way
        yield Occurrence(schedule, when, still[0], still[1])


class ReviewStage(str, Enum):
    """Why an occurrence is on the due review (#352), most pressing first."""

    #: Its date has passed.
    OVERDUE = "overdue"
    #: It is dated today.
    DUE = "due"
    #: Within the schedule's enter-in-advance days: proposed for posting.
    ADVANCE = "advance"
    #: Within its remind-in-advance days only: a reminder, proposed as Later.
    REMINDER = "reminder"


def review_stage(schedule: ScheduledTransaction, when: date, today: date) -> ReviewStage:
    if when < today:
        return ReviewStage.OVERDUE
    if when == today:
        return ReviewStage.DUE
    if when <= today + timedelta(days=max(0, schedule.advance_days)):
        return ReviewStage.ADVANCE
    return ReviewStage.REMINDER


def review_occurrences(
    db: DbSQLite, as_of: date | None = None
) -> list[tuple[Occurrence, ReviewStage]]:
    """What the due review asks about: due and missed occurrences, plus each
    schedule's occurrences within its enter-in-advance or remind-in-advance days.

    Plan-only estimates are never on it, since they are never posted.
    """
    today = as_of or date.today()
    found = []
    for occurrence in due_occurrences(db, as_of=today, window=_review_window):
        if occurrence.schedule.placeholder:
            continue
        found.append((occurrence, review_stage(occurrence.schedule, occurrence.when, today)))
    return found


def _review_window(schedule: ScheduledTransaction) -> int:
    return max(0, schedule.advance_days, schedule.remind_days)


#: How far ahead :func:`next_pending` looks: past any yearly schedule's next date.
_NEXT_LOOKAHEAD_DAYS = 800


def next_pending(
    db: DbSQLite,
    schedule: ScheduledTransaction,
    as_of: date | None = None,
    *,
    ledger: _OpenOccurrences | None = None,
) -> Occurrence | None:
    """The schedule's first occurrence still to enter or skip, however far ahead (#351).

    None when the schedule cannot post (disabled, an estimate, or unusable) or has
    no occurrence left. ``ledger`` shares one reading of the book's payments across
    several schedules (:func:`next_dates`).
    """
    if not schedule.postable:
        return None
    return first_pending(db, schedule, as_of, ledger=ledger)


def first_pending(
    db: DbSQLite,
    schedule: ScheduledTransaction,
    as_of: date | None = None,
    *,
    after: date | None = None,
    ledger: _OpenOccurrences | None = None,
) -> Occurrence | None:
    """The first of :func:`pending_occurrences`, however far ahead (later than
    ``after`` when given), for any usable schedule, an estimate's included."""
    today = as_of or date.today()
    start = max(today, after or today, schedule.recurrence.start)
    horizon = start + timedelta(days=_NEXT_LOOKAHEAD_DAYS)
    return next(iter(pending_occurrences(db, schedule, horizon, after=after, ledger=ledger)), None)


def next_dates(
    db: DbSQLite, schedules: Iterable[ScheduledTransaction], as_of: date | None = None
) -> dict[str, date | None]:
    """Each schedule's next date, by handle, as the Scheduled list shows it.

    A schedule that posts shows its next occurrence still to enter or skip
    (:func:`next_pending`): one already entered, matched, skipped, closed, or paid
    another way is behind it, as the due review leaves it out. An estimate, which
    never posts, or a paused schedule shows its next date on the calendar. None is
    a schedule with no date left.
    """
    today = as_of or date.today()
    ledger = _OpenOccurrences(db)
    found: dict[str, date | None] = {}
    for schedule in schedules:
        # An estimate's past dates are not owed, so its next is from today on; a
        # schedule that posts shows its first one still to enter, overdue or not.
        after = None if schedule.postable else today - timedelta(days=1)
        pending = first_pending(db, schedule, today, after=after, ledger=ledger)
        found[schedule.handle] = pending.when if pending is not None else None
    return found


def listed_date(schedule: ScheduledTransaction, next_date: date | None) -> date:
    """The date a list of schedules prices ``schedule`` at, and shows its legs as of:
    its next date (:func:`next_dates`), or, with none left, its last occurrence.

    The amount and every leg come from that one occurrence, versions and formulas
    applied (``schedule.legs_at``), so a change taking effect by the next date shows in
    both, in the desktop and the browser alike.
    """
    return next_date or schedule.recurrence.last_occurrence() or schedule.recurrence.start


def post_due(
    db: DbSQLite,
    as_of: date | None = None,
    only_auto: bool = True,
    message: str = "Post scheduled transactions",
) -> list[Transaction]:
    """Write due occurrences into the ledger.  Returns what was actually posted."""
    today = as_of or date.today()
    posted: list[Transaction] = []
    candidates = [
        occ
        # Each schedule's own enter-in-advance days (GnuCash's "create in
        # advance"): an automatic schedule posts that far ahead (#352).
        for occ in due_occurrences(db, as_of=today)
        # A placeholder describes a planning expectation, not a transaction that
        # will happen; posting one would invent a ledger entry.
        if occ.when <= today + timedelta(days=max(0, occ.schedule.advance_days))
        and not occ.schedule.placeholder
        and (occ.schedule.auto_create or not only_auto)
    ]
    if not candidates:
        return posted

    class_of = account_classes(db)
    with db.transaction(message) as txn:
        touched: dict[str, ScheduledTransaction] = {}
        for occ in candidates:
            try:
                real = entered_transaction(
                    db, occ.schedule, occ.when, remaining=occ.amount if occ.applied else None
                )
            except UnpricedLegError:
                # Left due: the review says which quote is missing (#417).
                continue
            allocate_posted(real, class_of)
            db.add_transaction(real, txn)
            posted.append(real)
            sched = touched.setdefault(occ.schedule.handle, occ.schedule)
            if sched.last_posted is None or occ.when > sched.last_posted:
                sched.last_posted = occ.when
        for sched in touched.values():
            db.commit_scheduled(sched, txn)
    return posted


def post_occurrences(
    db: DbSQLite,
    chosen: list[Occurrence],
    message: str = "Post scheduled transactions",
) -> list[Transaction]:
    """Post exactly the occurrences given, and nothing else.

    The user chose these one at a time, so the engine posts them one at a time
    rather than re-deriving what is due — which could differ by the time they
    answered.
    """
    posted: list[Transaction] = []
    if not chosen:
        return posted
    class_of = account_classes(db)
    with db.transaction(message) as txn:
        touched: dict[str, ScheduledTransaction] = {}
        for occurrence in chosen:
            real = entered_transaction(
                db,
                occurrence.schedule,
                occurrence.when,
                remaining=occurrence.amount if occurrence.applied else None,
            )
            allocate_posted(real, class_of)
            db.add_transaction(real, txn)
            posted.append(real)
            sched = touched.setdefault(occurrence.schedule.handle, occurrence.schedule)
            if sched.last_posted is None or occurrence.when > sched.last_posted:
                sched.last_posted = occurrence.when
        for sched in touched.values():
            db.commit_scheduled(sched, txn)
    return posted


def skip_occurrences(
    db: DbSQLite,
    chosen: list[Occurrence],
    message: str = "Skip scheduled transactions",
) -> int:
    """Mark occurrences as dealt with without posting them."""
    if not chosen:
        return 0
    with db.transaction(message) as txn:
        touched: dict[str, ScheduledTransaction] = {}
        for occurrence in chosen:
            sched = touched.setdefault(occurrence.schedule.handle, occurrence.schedule)
            sched.skip(occurrence.when)
        for sched in touched.values():
            db.commit_scheduled(sched, txn)
    return len(chosen)


def forecast_occurrences(
    db: DbSQLite,
    start: date,
    end: date,
    include_disabled: bool = False,
) -> list[Occurrence]:
    """Every firing in a window, ignoring whether it has been posted.

    This is the projection view of schedules: it answers "what will happen", where
    :func:`due_occurrences` answers "what still needs recording".
    """
    found: list[Occurrence] = []
    for sched in db.iter_scheduled():
        if not sched.usable:
            continue
        if not sched.enabled and not include_disabled:
            continue
        for when in sched.recurrence.occurrences(end, since=start):
            if when in sched.skipped:
                continue
            found.append(Occurrence(sched, when, sched.amount(when=when)))
    return sorted(found, key=lambda o: (o.when, o.name))
