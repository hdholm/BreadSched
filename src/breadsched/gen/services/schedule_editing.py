"""What a schedule editor needs to show a definition without reading the book.

``engine.schedule.schedule_edit_projection`` decides how a definition can be edited
and which split is which; this view carries that projection with the definition
and the class of every account its splits use, so an editor lays the definition
out (and decides whether its simple form can show it) from the view alone.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date

from ..db.sqlite import DbSQLite
from ..engine import schedule as schedule_engine
from ..engine.schedule import (
    AccountPaymentDefinition,
    AccountPaymentOccurrence,
    Occurrence,
    ScheduleEditability,
    ScheduleEditProjection,
)
from ..engine.schedule_lines import ScheduleLine, listed_lines
from ..lib.account import AccountClass
from ..lib.money import Money
from ..lib.scenario import Scenario, ScenarioSchedule, item_key
from ..lib.scheduled import ScheduledTransaction
from .contracts import ServiceError, ServiceResult
from .due_review import NextOccurrence, next_occurrence

__all__ = [
    "AccountChoice",
    "PaymentDefinitionLine",
    "ScenarioChangeView",
    "ScenarioEventsView",
    "ScheduleEditorView",
    "ScheduledPage",
    "SchedulesView",
    "UpcomingLine",
    "editor_view",
    "schedule_draft",
    "schedule_editor",
    "schedule_layout",
    "scheduled_page",
    "scenario_events",
    "schedules_view",
]


@dataclass(frozen=True, slots=True)
class ScheduleEditorView:
    schedule: ScheduledTransaction
    projection: ScheduleEditProjection
    #: The class of each account the definition's splits use, by handle.
    classes: Mapping[str, AccountClass] = field(default_factory=dict)
    #: For a draft made from a recorded transaction, that transaction's date: the
    #: first due date is one repeat after it, whatever frequency is chosen (#517).
    repeats_after: date | None = None


def editor_view(db: DbSQLite, scheduled: ScheduledTransaction) -> ScheduleEditorView:
    classes = {}
    for split in scheduled.splits:
        account = db.get_account(split.account)
        if account is not None:
            classes[split.account] = account.account_class
    return ScheduleEditorView(
        scheduled, schedule_engine.schedule_edit_projection(db, scheduled), classes
    )


def schedule_editor(db: DbSQLite, handle: str) -> ServiceResult[ScheduleEditorView]:
    """A saved definition's editor view, to check an edit against (#358)."""
    scheduled = db.get_scheduled(handle)
    if scheduled is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("schedule",)))
    return ServiceResult.success(editor_view(db, scheduled))


def schedule_layout(
    db: DbSQLite, definition: ScheduledTransaction
) -> ServiceResult[ScheduleEditorView]:
    """Any definition, saved or not (a duplicate, a draft), laid out for an editor."""
    return ServiceResult.success(editor_view(db, definition))


def schedule_draft(db: DbSQLite, transaction: str) -> ServiceResult[ScheduleEditorView]:
    """An unsaved monthly definition made from a recorded transaction, to review."""
    found = db.get_transaction(transaction)
    if found is None:
        return ServiceResult.failure(ServiceError("transaction.not_found", ("transaction",)))
    view = editor_view(db, schedule_engine.from_transaction(found))
    return ServiceResult.success(replace(view, repeats_after=found.post_date))


@dataclass(frozen=True, slots=True)
class AccountChoice:
    """An account a schedule may use, as the editors list it."""

    handle: str
    name: str
    account_class: AccountClass
    hidden: bool
    #: Whether investment activity applies to it (#383).
    investment: bool


@dataclass(frozen=True, slots=True)
class PaymentDefinitionLine:
    """A card's monthly payment, derived from the card's settings, not saved."""

    handle: str
    account: str
    name: str
    frequency: str
    amount_due: Money
    payment_account: str | None
    next_due: date
    split_accounts: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class UpcomingLine:
    when: date
    name: str
    amount: Money
    schedule: str
    #: A card payment derived from the card's settings, and that card.
    account_linked: bool = False
    linked_account: str | None = None


@dataclass(frozen=True, slots=True)
class SchedulesView:
    """Everything a list of scheduled transactions shows, read once (#358)."""

    definitions: tuple[ScheduleEditorView, ...]
    #: Each saved definition's next occurrence to enter or skip, by handle.
    next: Mapping[str, NextOccurrence | None]
    payments: tuple[PaymentDefinitionLine, ...]
    upcoming: tuple[UpcomingLine, ...]
    accounts: tuple[AccountChoice, ...]
    #: Full names of the accounts the definitions use, by handle.
    names: Mapping[str, str] = field(default_factory=dict)
    #: Each saved definition's next date, by handle, as :class:`ScheduledPage` has it
    #: (``schedule.next_dates``); a list prices the schedule there.
    next_dates: Mapping[str, date | None] = field(default_factory=dict)
    #: Each definition's row (saved schedules and card payments), by handle, and each
    #: upcoming occurrence's, by ``schedule_lines.occurrence_key``: every column the
    #: lists can show (``report_layout.schedule_columns``).
    lines: Mapping[str, ScheduleLine] = field(default_factory=dict)
    occurrence_lines: Mapping[str, ScheduleLine] = field(default_factory=dict)


def schedules_view(db: DbSQLite, days: int = 60) -> ServiceResult[SchedulesView]:
    """The saved definitions, card payments, and occurrences within ``days``."""
    if days < 0:
        return ServiceResult.failure(ServiceError("schedules.days.invalid", ("days",)))
    saved = list(db.iter_scheduled())
    definitions = tuple(editor_view(db, item) for item in saved)
    card_payments = schedule_engine.account_payment_definitions(db, schedules=saved)
    occurrences = schedule_engine.upcoming_occurrences(db, horizon_days=days)
    next_dates = schedule_engine.next_dates(db, saved)
    lines, occurrence_lines = listed_lines(db, saved, card_payments, next_dates, occurrences)
    payments = tuple(
        PaymentDefinitionLine(
            handle=item.handle,
            account=item.account,
            name=item.name,
            frequency=item.recurrence.describe(),
            amount_due=item.amount_due,
            payment_account=item.payment_account,
            next_due=item.next_due,
            split_accounts=tuple(split.account for split in item.splits),
        )
        for item in card_payments
    )
    upcoming = tuple(
        UpcomingLine(
            when=occurrence.when,
            name=occurrence.name,
            amount=occurrence.amount,
            schedule=occurrence.schedule.handle,
            account_linked=isinstance(
                occurrence.schedule, schedule_engine.AccountPaymentDefinition
            ),
            linked_account=getattr(occurrence.schedule, "account", None),
        )
        for occurrence in occurrences
    )
    accounts = _account_choices(db)
    used = {split.account for item in saved for split in item.splits}
    names = {
        handle: db.full_name(account)
        for handle in used
        if (account := db.get_account(handle)) is not None
    }
    return ServiceResult.success(
        SchedulesView(
            definitions=definitions,
            next={item.handle: next_occurrence(db, item.handle) for item in saved},
            next_dates=next_dates,
            payments=payments,
            upcoming=upcoming,
            accounts=accounts,
            names=names,
            lines=lines,
            occurrence_lines=occurrence_lines,
        )
    )


@dataclass(frozen=True, slots=True)
class ScenarioChangeView:
    """One scenario's own estimate, laid out as an editor shows it."""

    schedule: ScenarioSchedule
    projection: ScheduleEditProjection
    classes: Mapping[str, AccountClass] = field(default_factory=dict)
    #: The baseline schedule it replaces, by name, when it replaces one.
    source_name: str | None = None
    #: Its identity in the scenario (``scenario.item_key``), the scenario it comes
    #: from, and whether that is the parent rather than this scenario.
    key: str = ""
    scenario_source: str = ""
    inherited: bool = False


@dataclass(frozen=True, slots=True)
class ScenarioEventsView:
    """A scenario's estimates beside the baseline schedules they may replace (#358)."""

    scenario: Scenario
    accounts: tuple[AccountChoice, ...]
    baseline: tuple[ScheduleEditorView, ...]
    changes: tuple[ScenarioChangeView, ...]


def _account_choices(db: DbSQLite) -> tuple[AccountChoice, ...]:
    return tuple(
        AccountChoice(
            handle=account.handle,
            name=db.full_name(account),
            account_class=account.account_class,
            hidden=account.hidden,
            investment=account.atype.is_investment,
        )
        for account in sorted(
            (item for item in db.iter_accounts() if not item.is_root and not item.placeholder),
            key=db.full_name,
        )
    )


def scenario_events(db: DbSQLite, scenario: str) -> ServiceResult[ScenarioEventsView]:
    """A saved scenario's estimates, the baseline schedules, and the account choices."""
    found = db.get_scenario(scenario)
    if found is None:
        return ServiceResult.failure(ServiceError("scenario.not_found", ("scenario",)))
    changes = []
    for item in found.effective_schedule_overrides:
        laid_out = editor_view(db, item)  # type: ignore[arg-type]
        source = db.get_scheduled(item.source_schedule) if item.source_schedule else None
        key = item_key("schedule_overrides", item)
        changes.append(
            ScenarioChangeView(
                item,
                laid_out.projection,
                laid_out.classes,
                source.name if source is not None else None,
                key=key,
                scenario_source=found.item_source("schedule_overrides", key),
                inherited=found.is_inherited("schedule_overrides", key),
            )
        )
    return ServiceResult.success(
        ScenarioEventsView(
            scenario=found,
            accounts=_account_choices(db),
            baseline=tuple(editor_view(db, item) for item in db.iter_scheduled()),
            changes=tuple(changes),
        )
    )


@dataclass(frozen=True, slots=True)
class ScheduledPage:
    """What the desktop's Scheduled and Upcoming views show, read once (#358)."""

    schedules: tuple[ScheduledTransaction, ...]
    #: Card payments derived from the cards' settings, never saved as schedules.
    payments: tuple[AccountPaymentDefinition, ...]
    #: How each saved definition can be edited, by handle.
    editability: Mapping[str, ScheduleEditability]
    #: Every account's full name, by handle.
    names: Mapping[str, str]
    occurrences: tuple[Occurrence, ...] = ()
    payment_occurrences: tuple[AccountPaymentOccurrence, ...] = ()
    #: Each saved definition's next date, by handle (``schedule.next_dates``): for one
    #: that posts, the next occurrence still to enter or skip; None when none is left.
    next_dates: Mapping[str, date | None] = field(default_factory=dict)
    #: Each definition's and each upcoming occurrence's row, as :class:`SchedulesView`.
    lines: Mapping[str, ScheduleLine] = field(default_factory=dict)
    occurrence_lines: Mapping[str, ScheduleLine] = field(default_factory=dict)

    @property
    def upcoming(self) -> list[Occurrence | AccountPaymentOccurrence]:
        """Committed occurrences and card payments in date order, as Upcoming lists them."""
        both: list[Occurrence | AccountPaymentOccurrence] = [
            *self.occurrences,
            *self.payment_occurrences,
        ]
        return sorted(both, key=lambda item: (item.when, item.name))


def scheduled_page(
    db: DbSQLite, days: int | None = None, as_of: date | None = None
) -> ServiceResult[ScheduledPage]:
    """The definitions and card payments; with ``days``, the upcoming occurrences too."""
    if days is not None and days < 0:
        return ServiceResult.failure(ServiceError("schedules.days.invalid", ("days",)))
    saved = list(db.iter_scheduled())
    occurrences: list[Occurrence] = []
    payment_occurrences: list[AccountPaymentOccurrence] = []
    found = (
        schedule_engine.upcoming_occurrences(db, as_of=as_of, horizon_days=days)
        if days is not None
        else []
    )
    for item in found:
        if isinstance(item, AccountPaymentOccurrence):
            payment_occurrences.append(item)
        else:
            occurrences.append(item)
    payments = schedule_engine.account_payment_definitions(db, schedules=saved)
    next_dates = schedule_engine.next_dates(db, saved, as_of=as_of)
    lines, occurrence_lines = listed_lines(db, saved, payments, next_dates, found, as_of)
    return ServiceResult.success(
        ScheduledPage(
            schedules=tuple(saved),
            payments=tuple(payments),
            editability={
                item.handle: schedule_engine.schedule_editability(db, item) for item in saved
            },
            names={account.handle: db.full_name(account) for account in db.iter_accounts()},
            occurrences=tuple(occurrences),
            payment_occurrences=tuple(payment_occurrences),
            next_dates=next_dates,
            lines=lines,
            occurrence_lines=occurrence_lines,
        )
    )
