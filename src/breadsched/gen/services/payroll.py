"""Payroll templates, paycheck schedules, and dated pay changes.

CLI, GTK, and web adapters call these functions. Templates are BreadSched-owned
book settings (one undoable metadata write each). A paycheck schedule built from a
template is an ordinary fixed schedule saved through ``schedules``; a pay change
adds per-leg future amounts to an existing paycheck, so occurrences before its date
keep their amounts. A rejected request leaves the book unchanged.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ..db.base import DbTxn
from ..db.sqlite import DbSQLite
from ..engine.payroll import (
    PayChangePlan,
    PaycheckBreakdown,
    PayLegKind,
    PayrollError,
    PayrollLine,
    PayrollTemplate,
    compute_paycheck,
    leg_kind,
    paycheck_breakdown,
    plan_pay_change,
)
from ..lib.account import AccountClass
from ..lib.money import Money
from ..lib.recurrence import Recurrence
from ..lib.schedule_versions import ScheduledVersion, VersionKind
from ..lib.scheduled import ScheduledSplit, ScheduledTransaction
from ..lib.transaction import InvestmentActivityKind
from .contracts import ServiceError, ServiceResult
from .savings_goals import NamedChoice
from .schedules import (
    FixedScheduleInput,
    FixedSplitInput,
    SavedSchedule,
    SaveFixedSchedule,
    SaveSchedule,
    save_fixed_schedule,
    save_schedule,
)

__all__ = [
    "TEMPLATES_KEY",
    "CreatePaycheck",
    "PayChange",
    "PayrollView",
    "SavePayrollTemplate",
    "apply_pay_change",
    "create_paycheck_schedule",
    "delete_payroll_template",
    "find_payroll_template",
    "list_payroll_templates",
    "paycheck",
    "paycheck_schedule_input",
    "paychecks",
    "payroll_view",
    "preview_pay_change",
    "save_payroll_template",
    "store_payroll_templates",
    "template_errors",
    "template_from_schedule",
]

TEMPLATES_KEY = "payroll_templates"


@dataclass(frozen=True, slots=True)
class SavePayrollTemplate:
    template: PayrollTemplate
    #: The name of the template this replaces, if any.
    existing_name: str | None = None


@dataclass(frozen=True, slots=True)
class CreatePaycheck:
    template: str
    name: str
    recurrence: Recurrence
    #: Gross for this schedule; ``None`` uses the template's.
    gross: Money | None = None
    auto_create: bool = False


@dataclass(frozen=True, slots=True)
class PayChange:
    schedule: str
    start: date
    gross: Money
    #: Accounts whose amount scales with gross; ``None`` scales the taxes.
    scaled: frozenset[str] | None = None
    amounts: Mapping[str, Money] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PayrollView:
    """Paychecks, templates, and the accounts a template's form may choose."""

    paychecks: tuple[PaycheckBreakdown, ...]
    templates: tuple[PayrollTemplate, ...]
    #: Full names of the accounts the templates and choices use, by handle.
    names: dict[str, str]
    income_accounts: tuple[NamedChoice, ...]
    deposit_accounts: tuple[NamedChoice, ...]
    line_accounts: tuple[NamedChoice, ...]

    def name(self, handle: str) -> str:
        """An account's full name, or its handle when the view does not name it."""
        return self.names.get(handle, handle)


def _failure(exc: PayrollError) -> ServiceResult:
    return ServiceResult.failure(ServiceError(exc.code, (exc.field,) if exc.field else ()))


# ------------------------------------------------------------------ templates


def list_payroll_templates(db: DbSQLite) -> list[PayrollTemplate]:
    """Saved templates, by name."""
    stored = db.get_metadata(TEMPLATES_KEY, None) or []
    templates = [PayrollTemplate.from_dict(item) for item in stored]
    return sorted(templates, key=lambda item: item.name.casefold())


def store_payroll_templates(db: DbSQLite, templates: list[PayrollTemplate], txn: DbTxn) -> None:
    """Write ``templates`` as the book's payroll templates, in ``txn``."""
    ordered = sorted(templates, key=lambda item: item.name.casefold())
    db.set_metadata(TEMPLATES_KEY, [item.serialize() for item in ordered], txn)


def find_payroll_template(templates: list[PayrollTemplate], name: str) -> PayrollTemplate | None:
    """The template named ``name``, ignoring case."""
    wanted = name.strip().casefold()
    return next((item for item in templates if item.name.casefold() == wanted), None)


def template_errors(db: DbSQLite, template: PayrollTemplate) -> list[ServiceError]:
    """Why ``template`` cannot be saved: its accounts, its lines, and its pay."""
    errors: list[ServiceError] = []
    if not template.name.strip():
        errors.append(ServiceError("payroll.name.required", ("name",)))
    income = db.get_account(template.income_account)
    if income is None or income.placeholder or income.account_class is not AccountClass.INCOME:
        errors.append(ServiceError("payroll.income.invalid", ("income_account",)))
    deposit = db.get_account(template.deposit_account)
    if deposit is None or deposit.placeholder or not deposit.is_spendable_cash:
        errors.append(ServiceError("payroll.deposit.invalid", ("deposit_account",)))
    seen = Counter(line.account for line in template.lines)
    for index, line in enumerate(template.lines):
        account = db.get_account(line.account)
        name = db.full_name(line.account) or ""
        if (
            account is None
            or account.placeholder
            or leg_kind(account, name) is None
            or line.account in (template.income_account, template.deposit_account)
        ):
            errors.append(ServiceError("payroll.line.account_invalid", (f"lines.{index}.account",)))
        elif seen[line.account] > 1:
            errors.append(ServiceError("payroll.line.duplicate", (f"lines.{index}.account",)))
    if not errors:
        try:
            compute_paycheck(template)
        except PayrollError as exc:
            errors.append(ServiceError(exc.code, (exc.field,) if exc.field else ()))
    return errors


def save_payroll_template(
    db: DbSQLite, request: SavePayrollTemplate
) -> ServiceResult[PayrollTemplate]:
    """Add a template or replace ``existing_name``; names are unique ignoring case."""
    template = PayrollTemplate(
        name=request.template.name.strip(),
        income_account=request.template.income_account,
        deposit_account=request.template.deposit_account,
        gross=request.template.gross,
        lines=request.template.lines,
    )
    templates = list_payroll_templates(db)
    replaced = None
    if request.existing_name is not None:
        replaced = find_payroll_template(templates, request.existing_name)
        if replaced is None:
            return ServiceResult.failure(ServiceError("payroll.template.not_found", ("name",)))
    clash = find_payroll_template(templates, template.name)
    if clash is not None and clash is not replaced:
        return ServiceResult.failure(ServiceError("payroll.name.duplicate", ("name",)))
    errors = template_errors(db, template)
    if errors:
        return ServiceResult.failure(*errors)
    kept = [item for item in templates if item is not replaced]
    action = "Add" if replaced is None else "Update"
    with db.transaction(f"{action} payroll template {template.name}") as txn:
        store_payroll_templates(db, [*kept, template], txn)
    return ServiceResult.success(template)


def delete_payroll_template(db: DbSQLite, name: str) -> ServiceResult[PayrollTemplate]:
    templates = list_payroll_templates(db)
    found = find_payroll_template(templates, name)
    if found is None:
        return ServiceResult.failure(ServiceError("payroll.template.not_found", ("name",)))
    with db.transaction(f"Delete payroll template {found.name}") as txn:
        store_payroll_templates(db, [item for item in templates if item is not found], txn)
    return ServiceResult.success(found)


def template_from_schedule(
    db: DbSQLite, handle: str, name: str, *, when: date | None = None
) -> ServiceResult[PayrollTemplate]:
    """A template (not yet saved) describing an existing paycheck as of ``when``.

    Taxes become a percentage of gross when a percentage reproduces the amount to
    the cent; every other line is a fixed amount.
    """
    schedule = db.get_scheduled(handle)
    if schedule is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("handle",)))
    breakdown = paycheck_breakdown(db, schedule, when or schedule.recurrence.start)
    gross_legs = [] if breakdown is None else _legs(breakdown, PayLegKind.GROSS)
    deposits = [] if breakdown is None else _legs(breakdown, PayLegKind.NET)
    if breakdown is None or len(gross_legs) != 1 or len(deposits) != 1:
        return ServiceResult.failure(ServiceError("payroll.schedule.not_paycheck", ("handle",)))
    gross = breakdown.gross
    lines: list[PayrollLine] = []
    for leg in breakdown.legs:
        if leg.kind in (PayLegKind.GROSS, PayLegKind.NET):
            continue
        line = PayrollLine(leg.account, amount=leg.amount)
        if leg.kind is PayLegKind.TAX:
            percent = (leg.amount.rate() / gross.rate() * 100).quantize(Decimal("0.0001"))
            percent = percent.normalize()
            candidate = PayrollLine(leg.account, percent=percent)
            if 0 < percent < 100 and candidate.amount_for(gross) == leg.amount:
                line = candidate
        lines.append(line)
    return ServiceResult.success(
        PayrollTemplate(
            name.strip(), gross_legs[0].account, deposits[0].account, gross, tuple(lines)
        )
    )


def _legs(breakdown: PaycheckBreakdown, kind: PayLegKind):
    return [leg for leg in breakdown.legs if leg.kind is kind]


# ------------------------------------------------------------------ schedules


def create_paycheck_schedule(db: DbSQLite, request: CreatePaycheck) -> ServiceResult[SavedSchedule]:
    """Save a new fixed paycheck schedule from a template."""
    template = find_payroll_template(list_payroll_templates(db), request.template)
    if template is None:
        return ServiceResult.failure(ServiceError("payroll.template.not_found", ("template",)))
    definition = paycheck_schedule_input(db, template, request)
    if definition.value is None:
        return ServiceResult.failure(*definition.errors)
    return save_fixed_schedule(db, SaveFixedSchedule(definition.value))


def paycheck_schedule_input(
    db: DbSQLite, template: PayrollTemplate, request: CreatePaycheck
) -> ServiceResult[FixedScheduleInput]:
    """The fixed schedule ``request`` makes from ``template``, checked but not saved:
    gross pay into the income account, each line out of it, the rest deposited."""
    errors = template_errors(db, template)
    if errors:
        return ServiceResult.failure(*errors)
    try:
        paycheck = compute_paycheck(template, request.gross)
    except PayrollError as exc:
        return _failure(exc)
    additional: list[FixedSplitInput] = []
    for line, amount in paycheck.lines:
        account = db.get_account(line.account)
        assert account is not None
        additional.append(
            FixedSplitInput(
                account=line.account,
                amount=amount,
                memo=line.memo,
                investment_activity=(
                    InvestmentActivityKind.CONTRIBUTION if account.atype.is_investment else None
                ),
                opposite_direction=account.account_class is AccountClass.LIABILITY,
            )
        )
    return ServiceResult.success(
        FixedScheduleInput(
            name=request.name,
            recurrence=request.recurrence,
            category=template.income_account,
            funding=template.deposit_account,
            amount=paycheck.gross,
            additional_splits=tuple(additional),
            auto_create=request.auto_create,
        )
    )


def paychecks(db: DbSQLite, when: date | None = None) -> list[PaycheckBreakdown]:
    """Every enabled, usable schedule still paying on or after ``when`` (default today)
    that reads as a paycheck there."""
    as_of = when or date.today()
    found: list[PaycheckBreakdown] = []
    for schedule in db.iter_scheduled():
        if not schedule.enabled or not schedule.usable:
            continue
        last = schedule.recurrence.last_occurrence()
        if last is not None and last < as_of:
            continue
        on = max(as_of, schedule.recurrence.start)
        breakdown = paycheck_breakdown(db, schedule, on)
        if breakdown is not None:
            found.append(breakdown)
    return sorted(found, key=lambda item: item.name.casefold())


def paycheck(
    db: DbSQLite, handle: str, when: date | None = None
) -> ServiceResult[PaycheckBreakdown]:
    """One schedule read as a paycheck on ``when`` (default today, or its first payday)."""
    schedule = db.get_scheduled(handle)
    if schedule is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("schedule",)))
    on = when or max(date.today(), schedule.recurrence.start)
    breakdown = paycheck_breakdown(db, schedule, max(on, schedule.recurrence.start))
    if breakdown is None:
        return ServiceResult.failure(ServiceError("payroll.schedule.not_paycheck", ("schedule",)))
    return ServiceResult.success(breakdown)


def payroll_view(db: DbSQLite, when: date | None = None) -> PayrollView:
    """Paychecks as of ``when``, the saved templates, and the form's account choices."""
    accounts = [
        account for account in db.iter_accounts() if not account.placeholder and not account.is_root
    ]

    def choices(wanted) -> tuple[NamedChoice, ...]:
        found = (
            NamedChoice(account.handle, db.full_name(account) or account.name)
            for account in accounts
            if wanted(account)
        )
        return tuple(sorted(found, key=lambda item: item.name.casefold()))

    templates = tuple(list_payroll_templates(db))
    income = choices(lambda a: a.account_class is AccountClass.INCOME)
    deposit = choices(lambda a: a.is_spendable_cash)
    line_accounts = choices(lambda a: leg_kind(a, db.full_name(a) or "") is not None)
    used = {
        handle
        for template in templates
        for handle in (
            template.income_account,
            template.deposit_account,
            *(line.account for line in template.lines),
        )
    }
    return PayrollView(
        paychecks=tuple(paychecks(db, when)),
        templates=templates,
        names={
            **{handle: db.full_name(handle) or handle for handle in sorted(used)},
            **{item.handle: item.name for item in (*income, *deposit, *line_accounts)},
        },
        income_accounts=income,
        deposit_accounts=deposit,
        line_accounts=line_accounts,
    )


# ----------------------------------------------------------------- pay change


def _pay_change(
    db: DbSQLite, request: PayChange
) -> ServiceResult[tuple[ScheduledTransaction, PayChangePlan]]:
    schedule = db.get_scheduled(request.schedule)
    if schedule is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("schedule",)))
    if request.start < schedule.recurrence.start:
        return ServiceResult.failure(ServiceError("payroll.change.before_start", ("start",)))
    if schedule.has_formulas():
        return ServiceResult.failure(ServiceError("payroll.schedule.formula", ("schedule",)))
    if any(
        version.kind is VersionKind.MONTH
        or (
            version.kind is VersionKind.ONCE
            and version.start is not None
            and version.start >= request.start
        )
        for version in schedule.versions
    ):
        return ServiceResult.failure(ServiceError("payroll.schedule.whole_amounts", ("schedule",)))
    legs = schedule.legs_at(request.start)
    if len({leg.account for leg in legs}) != len(legs):
        return ServiceResult.failure(
            ServiceError("payroll.schedule.repeated_account", ("schedule",))
        )
    if any(
        version.kind is VersionKind.FROM
        and version.start is not None
        and version.start > request.start
        for version in schedule.versions
    ):
        return ServiceResult.failure(ServiceError("payroll.change.later_exists", ("start",)))
    breakdown = paycheck_breakdown(db, schedule, request.start)
    if breakdown is None:
        return ServiceResult.failure(ServiceError("payroll.schedule.not_paycheck", ("schedule",)))
    try:
        plan = plan_pay_change(
            breakdown,
            request.start,
            request.gross,
            scaled=request.scaled,
            amounts=dict(request.amounts),
        )
    except PayrollError as exc:
        return _failure(exc)
    return ServiceResult.success((schedule, plan))


def preview_pay_change(db: DbSQLite, request: PayChange) -> ServiceResult[PayChangePlan]:
    """The paycheck from ``request.start`` after the change; writes nothing."""
    result = _pay_change(db, request)
    if result.value is None:
        return ServiceResult.failure(*result.errors)
    return ServiceResult.success(result.value[1])


def apply_pay_change(db: DbSQLite, request: PayChange) -> ServiceResult[PayChangePlan]:
    """Save the change as the paycheck's version from ``request.start``: every leg of
    the paycheck then in force, with its amount after the change."""
    result = _pay_change(db, request)
    if result.value is None:
        return ServiceResult.failure(*result.errors)
    schedule, plan = result.value
    candidate = ScheduledTransaction.from_dict(schedule.serialize())
    after = {line.account: line for line in plan.lines}
    legs = []
    for leg in candidate.legs_at(request.start):
        line = after[leg.account]
        split = ScheduledSplit.from_dict(leg.split.serialize())
        split.formula = ""
        split.amount = -line.after if line.kind is PayLegKind.GROSS else line.after
        legs.append(split)
    candidate.versions = [
        version
        for version in candidate.versions
        if not (version.kind is VersionKind.FROM and version.start == request.start)
    ] + [ScheduledVersion(VersionKind.FROM, legs, start=request.start)]
    saved = save_schedule(db, SaveSchedule(candidate, schedule.handle))
    if saved.value is None:
        return ServiceResult.failure(*saved.errors)
    return ServiceResult.success(plan)
