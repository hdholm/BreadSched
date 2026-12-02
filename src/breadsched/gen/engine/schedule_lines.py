"""One row model for every list of schedules: what each of their columns can show.

The Dashboard's pending bills and expected income, and the Scheduled lists
(Upcoming, Commitments and account payments, and Estimates) in the desktop and the
browser, all list scheduled money. Each row here is a :class:`ScheduleLine` with
the same facts wherever it is listed: the name, the date it is due and how soon,
how often it recurs, its amount and that amount per month and per year, what is
in its jar, its kind, when it was last paid and how much, the accounts it moves
money from and to, whether it posts by itself, whether it is enabled, and its
notes. ``report_layout.schedule_cells`` turns a line into the text of each column,
so every list shows a fact in the same words; which columns a list shows until the
person chooses is each list's own (``report_layout.SCHEDULE_TABLES``).

The facts beyond the definition are read once per call (:func:`book_facts`): the
jars are the Dashboard's own (``dashboard.pending``), and the last payment is the
latest transaction counted toward any of the schedule's occurrences
(``schedule.occurrence_payments``) or, for a card's payment, the latest payment into the card
(``inference.card_payments``).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..db.sqlite import DbSQLite
from ..lib.formula import FormulaError
from ..lib.money import Money
from ..lib.scheduled import ScheduledTransaction
from . import inference, schedule
from .currency import reporting_fraction
from .dashboard_bills import BillRow, MissedGroup, cycle_days

__all__ = [
    "BookFacts",
    "ScheduleLine",
    "book_facts",
    "kind_of",
    "line_for_bill",
    "line_for_definition",
    "line_for_occurrence",
    "listed_lines",
    "occurrence_key",
]


def kind_of(item: object) -> str:
    """A schedule's kind, as every list names it."""
    if isinstance(item, schedule.AccountPaymentDefinition) or getattr(item, "generated", False):
        return "Account payment"
    if getattr(item, "income", False):
        return "Income"
    if getattr(item, "placeholder", False) or getattr(item, "estimate", False):
        return "Estimate"
    return "Commitment"


def _automatic(item: object) -> str:
    """Whether a schedule posts by itself; a card's payment follows its account."""
    if isinstance(item, schedule.AccountPaymentDefinition):
        return "account"
    return "yes" if getattr(item, "auto_create", False) else "no"


@dataclass(frozen=True)
class ScheduleLine:
    """One schedule (or one of its occurrences) as a list row; ``None`` is blank."""

    name: str
    #: The date it is next due; None when it has finished.
    due: date | None
    frequency: str
    amount: Money | None
    kind: str
    monthly: Money | None = None
    annual: Money | None = None
    #: What of today's cash is in its jar; None for income, or with no bill pending.
    held: Money | None = None
    automatic: str = ""
    enabled: bool | None = None
    notes: str = ""
    last_paid: date | None = None
    last_amount: Money | None = None
    #: The accounts money leaves, and the accounts it goes to, by full name.
    paid_from: str = ""
    paid_to: str = ""
    #: Each missed date and amount, when the row stands for several missed dates.
    missed: tuple[tuple[date, Money], ...] = ()


@dataclass
class BookFacts:
    """What the book says about its schedules beyond their definitions."""

    as_of: date
    fraction: int = 100
    #: Each schedule's (or card's, ``account:HANDLE``) jar, by occurrence date.
    jars: dict[str, dict[date, Money]] = field(default_factory=dict)
    #: Each schedule's (or card's) latest payment: its date and what it paid.
    last: dict[str, tuple[date, Money]] = field(default_factory=dict)
    #: Every account's full name, by handle.
    names: dict[str, str] = field(default_factory=dict)
    #: Each card's payment definition, by the card's handle.
    cards: dict[str, schedule.AccountPaymentDefinition] = field(default_factory=dict)

    def jar(self, key: str, when: date | None = None) -> Money | None:
        """What is in ``key``'s jar for its occurrence on ``when``, or for all its
        pending occurrences; None when it has no bill pending."""
        found = self.jars.get(key)
        if not found:
            return None
        return sum(found.values(), Money(0)) if when is None else found.get(when)

    def accounts(self, legs: list[tuple[str, Money]]) -> tuple[str, str]:
        """``(paid from, paid to)``: the accounts of the credit legs and the debit legs."""

        def names(chosen) -> str:
            return ", ".join(dict.fromkeys(self.names.get(handle, handle) for handle in chosen))

        return (
            names(handle for handle, value in legs if value < 0),
            names(handle for handle, value in legs if value > 0),
        )

    def _last(self, key: str) -> tuple[date | None, Money | None]:
        found = self.last.get(key)
        return (found[0], found[1]) if found is not None else (None, None)


def _key(item: object) -> str:
    """The facts' key for a schedule, a card's payment, or a Dashboard row."""
    if isinstance(item, ScheduledTransaction):
        return item.handle
    if isinstance(item, schedule.AccountPaymentDefinition):
        return f"account:{item.account}"
    sched = getattr(item, "schedule", None)
    if sched is not None:
        return _key(sched)
    account = getattr(item, "account", None)
    return f"account:{account}" if account else ""


#: How far back a card's latest payment is looked for first; older history is read
#: only for a card not paid within it.
_RECENT_PAYMENTS = timedelta(days=120)


def book_facts(
    db: DbSQLite,
    as_of: date | None = None,
    pending: tuple[list[BillRow], list[BillRow]] | None = None,
) -> BookFacts:
    """Jars, last payments, and account names for every schedule and card payment;
    ``pending`` is the Dashboard's bills and estimates when already worked out."""
    today = as_of or date.today()
    facts = BookFacts(
        as_of=today,
        fraction=reporting_fraction(db),
        names={account.handle: db.full_name(account) for account in db.iter_accounts()},
        cards={item.account: item for item in schedule.account_payment_definitions(db, today)},
    )
    if pending is None:
        from .dashboard import pending as dashboard_pending

        pending = dashboard_pending(db, today)
    rows, estimates = pending
    for row in (*rows, *estimates):
        key = _key(row)
        if row.income or not key:
            continue
        jars = facts.jars.setdefault(key, {})
        jars[row.next_due] = jars.get(row.next_due, Money(0)) + row.held
    facts.last.update(_last_schedule_payments(db))
    cards = set(facts.cards) | {row.account for row in rows if row.generated and row.account}
    for card in cards:
        payments = inference.card_payments(db, card, start=today - _RECENT_PAYMENTS, end=today)
        payments = payments or inference.card_payments(db, card, end=today)
        if payments:
            when, amount, _sources = payments[-1]
            facts.last[f"account:{card}"] = (when, amount)
    return facts


def _last_schedule_payments(db: DbSQLite) -> dict[str, tuple[date, Money]]:
    """Each schedule's latest transaction counted toward any of its occurrences,
    with what that transaction paid toward them."""
    paid: dict[str, dict[str, tuple[date, Money]]] = defaultdict(dict)
    for key, parts in schedule.occurrence_payments(db).items():
        kind, _, rest = key.partition(":")
        handle = rest.rpartition(":")[0]
        if kind != "scheduled" or not handle:
            continue
        for part in parts:
            transaction = part.transaction
            when, total = paid[handle].get(transaction.handle, (transaction.post_date, Money(0)))
            paid[handle][transaction.handle] = (when, total + abs(part.amount))
    return {handle: max(found.values(), key=lambda item: item[0]) for handle, found in paid.items()}


def _legs(
    item: ScheduledTransaction | schedule.AccountPaymentDefinition | None, when: date | None
) -> list[tuple[str, Money]]:
    """Each leg as ``(account, amount)`` on ``when``; none when it cannot be priced."""
    if item is None:
        return []
    if isinstance(item, schedule.AccountPaymentDefinition):
        return [(split.account, split.amount or Money(0)) for split in item.splits]
    try:
        return list(item.resolved_splits(when=when))
    except (FormulaError, ValueError, ArithmeticError):
        return []


def _equivalents(item: object, amount: Money, fraction: int) -> tuple[Money | None, Money | None]:
    """``(monthly, annual)`` of a saved schedule's amount, as the Dashboard works them
    out (``BillRow``); none for a card's payment, which follows its balance."""
    if not isinstance(item, ScheduledTransaction):
        return None, None
    row = BillRow(item.name, date.min, amount, cycle_days(item), fraction=fraction)
    return row.monthly, row.annual


def line_for_bill(item: BillRow | MissedGroup, facts: BookFacts) -> ScheduleLine:
    """A Dashboard row: a pending bill or income, or one schedule's missed dates."""
    sched = item.schedule
    card = facts.cards.get(item.account or "") if item.generated else None
    source = sched if sched is not None else card
    first = item.first if isinstance(item, MissedGroup) else item
    last_paid, last_amount = facts._last(_key(item))
    paid_from, paid_to = facts.accounts(_legs(source, item.next_due) if source is not None else [])
    return ScheduleLine(
        name=item.name,
        due=item.next_due,
        frequency=item.frequency,
        amount=item.amount,
        kind=kind_of(item),
        monthly=None if item.generated else first.monthly,
        annual=None if item.generated else first.annual,
        held=None if item.income else item.held,
        automatic="account" if item.generated else _automatic(sched),
        enabled=True,
        notes=getattr(sched, "notes", "") or "",
        last_paid=last_paid,
        last_amount=last_amount,
        paid_from=paid_from,
        paid_to=paid_to,
        missed=item.occurrences if isinstance(item, MissedGroup) else (),
    )


def line_for_definition(
    item: ScheduledTransaction | schedule.AccountPaymentDefinition,
    facts: BookFacts,
    next_date: date | None,
    listed: date,
) -> ScheduleLine:
    """A saved schedule or a card's payment, due on ``next_date`` and priced on
    ``listed`` (``schedule.listed_date``), as the Scheduled lists show it."""
    key = _key(item)
    amount = item.amount(when=listed)
    monthly, annual = _equivalents(item, amount, facts.fraction)
    last_paid, last_amount = facts._last(key)
    paid_from, paid_to = facts.accounts(_legs(item, listed))
    return ScheduleLine(
        name=item.name,
        due=next_date,
        frequency=item.recurrence.describe(),
        amount=amount,
        kind=kind_of(item),
        monthly=monthly,
        annual=annual,
        held=facts.jar(key),
        automatic=_automatic(item),
        enabled=item.enabled,
        notes=getattr(item, "notes", "") or "",
        last_paid=last_paid,
        last_amount=last_amount,
        paid_from=paid_from,
        paid_to=paid_to,
    )


def line_for_occurrence(
    occurrence: schedule.Occurrence | schedule.AccountPaymentOccurrence, facts: BookFacts
) -> ScheduleLine:
    """One occurrence in Upcoming: a saved schedule's, or a card's payment."""
    item = occurrence.schedule
    key = _key(item)
    monthly, annual = _equivalents(item, occurrence.amount, facts.fraction)
    last_paid, last_amount = facts._last(key)
    paid_from, paid_to = facts.accounts(_legs(item, occurrence.when))
    return ScheduleLine(
        name=occurrence.name,
        due=occurrence.when,
        frequency=item.recurrence.describe(),
        amount=occurrence.amount,
        kind=kind_of(item),
        monthly=monthly,
        annual=annual,
        held=facts.jar(key, occurrence.when),
        automatic=_automatic(item),
        enabled=item.enabled,
        notes=getattr(item, "notes", "") or "",
        last_paid=last_paid,
        last_amount=last_amount,
        paid_from=paid_from,
        paid_to=paid_to,
    )


def occurrence_key(schedule_handle: str, when: date) -> str:
    """How a list finds one occurrence's line: its schedule (or card payment) and date."""
    return f"{schedule_handle}@{when.isoformat()}"


def listed_lines(
    db: DbSQLite,
    saved: list[ScheduledTransaction],
    payments: list[schedule.AccountPaymentDefinition],
    next_dates: Mapping[str, date | None],
    occurrences: list,
    as_of: date | None = None,
) -> tuple[dict[str, ScheduleLine], dict[str, ScheduleLine]]:
    """The Scheduled lists' lines: each definition's (saved schedules and card
    payments) by handle, and each upcoming occurrence's by :func:`occurrence_key`."""
    facts = book_facts(db, as_of)
    lines: dict[str, ScheduleLine] = {}
    for item in saved:
        following = next_dates.get(item.handle)
        lines[item.handle] = line_for_definition(
            item, facts, following, schedule.listed_date(item, following)
        )
    for payment in payments:
        lines[payment.handle] = line_for_definition(
            payment, facts, payment.next_due, payment.next_due
        )
    found = {
        occurrence_key(occurrence.schedule.handle, occurrence.when): line_for_occurrence(
            occurrence, facts
        )
        for occurrence in occurrences
    }
    return lines, found
