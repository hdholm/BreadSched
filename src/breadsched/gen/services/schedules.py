"""Typed schedule mutations with one validation and transaction boundary."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..db.sqlite import DbSQLite
from ..engine import estimates, investment, share_prices
from ..engine import schedule as schedule_engine
from ..lib.account import AccountClass
from ..lib.formula import FormulaError, evaluate
from ..lib.money import Money
from ..lib.recurrence import Recurrence
from ..lib.scenario import Scenario, ScenarioSchedule, item_key
from ..lib.schedule_versions import (
    BASE,
    BASE_TOTAL,
    ScheduledVersion,
    VersionKind,
    change_timeline,
    entered_dates_changed,
    place_current,
)
from ..lib.scheduled import (
    SHARE_NAMES,
    ScheduledSplit,
    ScheduledTransaction,
    ScheduleGrowthPolicy,
)
from ..lib.transaction import InvestmentActivityKind, PlanningFlowKind
from .attachments import normalize_tags
from .contracts import ServiceError, ServiceResult
from .transactions import TransactionSplitInput


@dataclass(frozen=True, slots=True)
class SaveSchedule:
    """A complete schedule candidate and the saved identity it replaces, if any."""

    schedule: ScheduledTransaction
    existing_handle: str | None = None


@dataclass(frozen=True, slots=True)
class SavedSchedule:
    handle: str
    name: str


@dataclass(frozen=True, slots=True)
class DuplicateSchedule:
    handle: str
    name: str | None = None


@dataclass(frozen=True, slots=True)
class DeleteSchedule:
    handle: str


@dataclass(frozen=True, slots=True)
class SaveScenarioSchedule:
    """A scenario-owned candidate and the scenario that atomically owns it."""

    scenario_handle: str
    schedule: ScenarioSchedule


@dataclass(frozen=True, slots=True)
class SavedScenarioSchedule:
    scenario_handle: str
    source_schedule: str | None
    name: str


@dataclass(frozen=True, slots=True)
class FixedSplitInput:
    """One additional fixed leg expressed in positive planning terms."""

    account: str
    amount: Money
    planning_flow: PlanningFlowKind | None = None
    investment_activity: InvestmentActivityKind | None = None
    memo: str = ""
    opposite_direction: bool = False


@dataclass(frozen=True, slots=True)
class ShownCurrent:
    """An editor's main form showed a schedule's current transaction
    (``schedule_versions.change_timeline``) rather than its template: the legs it
    gives are that transaction's, and its ``versions`` leave the shown one out. The
    service places the edit (``schedule_versions.place_current``)."""

    #: The start of the ``from`` version shown; None when the template was shown.
    start: date | None = None
    #: The template's legs as edited among the earlier changes, when a version was
    #: shown; None keeps the stored template.
    template: tuple[ScheduledSplit, ...] | None = None


@dataclass(frozen=True, slots=True)
class FixedScheduleInput:
    """All typed fields from which the service constructs a fixed definition."""

    name: str
    recurrence: Recurrence
    #: The two-sided form the browser and scenarios type: a category, the account
    #: paying it (or paid into), and an amount in the category's planning terms.
    category: str = ""
    funding: str = ""
    amount: Money = field(default_factory=lambda: Money(0))
    category_planning_flow: PlanningFlowKind | None = None
    funding_planning_flow: PlanningFlowKind | None = None
    investment_activity: InvestmentActivityKind | None = None
    category_ledger_direction: int | None = None
    additional_splits: tuple[FixedSplitInput, ...] = ()
    category_memo: str = ""
    funding_memo: str = ""
    enabled: bool = True
    auto_create: bool = False
    placeholder: bool = False
    growth_policy: ScheduleGrowthPolicy = ScheduleGrowthPolicy.AUTO
    #: The whole transaction from a date on, on one date, or in a month every year
    #: (``lib.schedule_versions``), each with all its legs.
    versions: tuple[ScheduledVersion, ...] = ()
    skipped: tuple[date, ...] = ()
    estimate_evidence: dict[str, object] | None = None
    #: Enter and remind this many days in advance (#352); None keeps the stored value.
    advance_days: int | None = None
    remind_days: int | None = None
    #: The number, notes, and tags each posting carries (schema 15); None keeps the
    #: stored value. Documents are linked through ``services.attachments``.
    num: str | None = None
    notes: str | None = None
    tags: tuple[str, ...] | None = None
    #: The splits as signed ledger amounts, as the desktop's split grid types them
    #: (each with its memo, planning purpose, and investment activity). Given, they
    #: are the schedule's splits, and the two-sided fields above are not read.
    ledger_splits: tuple[TransactionSplitInput, ...] | None = None
    #: Whether saving may redefine occurrences already entered (changing the plan's
    #: figures for them; the transactions entered stay as they are). False refuses
    #: such a save with ``schedule.entered.unconfirmed`` so an editor can warn and
    #: save again with True; None keeps the older rule, which refuses only a
    #: version added or changed on an entered date.
    confirm_entered: bool | None = None
    #: Set when the editor's main form showed the current transaction.
    current: ShownCurrent | None = None


@dataclass(frozen=True, slots=True)
class SaveFixedSchedule:
    definition: FixedScheduleInput
    existing_handle: str | None = None
    source: ScheduledTransaction | None = None


@dataclass(frozen=True, slots=True)
class SaveFixedScenarioSchedule:
    scenario_handle: str
    definition: FixedScheduleInput
    source_schedule: str | None = None
    source: ScheduledTransaction | None = None
    current: ScenarioSchedule | None = None


@dataclass(frozen=True, slots=True)
class FormulaScheduleInput:
    """A formula schedule's definition as an editor gives it: every leg (its account,
    memo, and a fixed amount or a formula), its variables, and its metadata."""

    existing_handle: str | None
    name: str
    recurrence: Recurrence
    #: Every leg, as the split grid types it; a leg's ``formula`` or ``amount``.
    splits: tuple[ScheduledSplit, ...]
    variables: Mapping[str, str]
    enabled: bool
    auto_create: bool
    placeholder: bool
    growth_policy: ScheduleGrowthPolicy
    skipped: tuple[date, ...] = ()
    source: ScheduledTransaction | None = None
    #: The schedule's versions; None keeps the stored ones.
    versions: tuple[ScheduledVersion, ...] | None = None
    #: Enter and remind this many days in advance (#352); None keeps the stored value.
    advance_days: int | None = None
    remind_days: int | None = None
    #: The number, notes, and tags each posting carries; None keeps the stored value.
    num: str | None = None
    notes: str | None = None
    tags: tuple[str, ...] | None = None
    #: Whether saving may redefine occurrences already entered (changing the plan's
    #: figures for them; the transactions entered stay as they are). False refuses
    #: such a save with ``schedule.entered.unconfirmed`` so an editor can warn and
    #: save again with True; None keeps the older rule, which refuses only a
    #: version added or changed on an entered date.
    confirm_entered: bool | None = None
    #: Set when the editor's main form showed the current transaction.
    current: ShownCurrent | None = None


@dataclass(frozen=True, slots=True)
class FormulaScenarioScheduleInput:
    scenario_handle: str
    #: The baseline schedule a change replaces; None for the scenario's own estimate,
    #: which is then ``current``.
    source_schedule: str | None
    name: str
    recurrence: Recurrence
    #: Every leg, as the split grid types it; a leg's ``formula`` or ``amount``.
    splits: tuple[ScheduledSplit, ...]
    variables: Mapping[str, str]
    growth_policy: ScheduleGrowthPolicy
    skipped: tuple[date, ...] = ()
    source: ScheduledTransaction | None = None
    current: ScenarioSchedule | None = None
    #: The scenario schedule's versions; None keeps the current ones.
    versions: tuple[ScheduledVersion, ...] | None = None


def _on_recurrence(recurrence, when: date) -> bool:
    return when in recurrence.occurrences(when, since=when)


def _ledger_splits(
    db: DbSQLite, given: tuple[TransactionSplitInput, ...]
) -> ServiceResult[list[ScheduledSplit]]:
    """Splits typed as signed ledger amounts: at least two, each in an existing
    account and not zero, together balancing."""
    errors: list[ServiceError] = []
    if len(given) < 2:
        errors.append(ServiceError("schedule.splits.too_few", ("splits",)))
    total = Money(0)
    for index, split in enumerate(given):
        if db.get_account(split.account) is None:
            errors.append(ServiceError("schedule.account.not_found", (f"splits.{index}.account",)))
        if not split.value.value:
            errors.append(ServiceError("schedule.amount.zero", (f"splits.{index}.amount",)))
        total += split.value.value
    if total:
        errors.append(ServiceError("schedule.splits.unbalanced", ("splits",)))
    if errors:
        return ServiceResult.failure(*errors)
    return ServiceResult.success(
        [
            ScheduledSplit(
                split.account,
                split.value.value,
                memo=split.memo,
                planning_flow=split.planning_flow,
                investment_activity=split.investment_activity,
            )
            for split in given
        ]
    )


def _fixed_splits(
    db: DbSQLite,
    definition: FixedScheduleInput,
    source: ScheduledTransaction | ScenarioSchedule | None = None,
) -> ServiceResult[list[ScheduledSplit]]:
    if definition.ledger_splits is not None:
        return _ledger_splits(db, definition.ledger_splits)
    errors: list[ServiceError] = []
    category = db.get_account(definition.category)
    funding = db.get_account(definition.funding)
    if category is None:
        errors.append(ServiceError("schedule.account.not_found", ("category",)))
    if funding is None:
        errors.append(ServiceError("schedule.account.not_found", ("funding",)))
    if definition.category == definition.funding:
        errors.append(ServiceError("schedule.accounts.same", ("category", "funding")))
    selected = Counter((definition.category, definition.funding))
    source_counts = Counter(split.account for split in source.splits) if source is not None else {}
    for index, split in enumerate(definition.additional_splits):
        selected[split.account] += 1
        if selected[split.account] > 1 and selected[split.account] > source_counts.get(
            split.account, 1
        ):
            errors.append(
                ServiceError("schedule.accounts.duplicate", (f"additional_splits.{index}.account",))
            )
        if db.get_account(split.account) is None:
            errors.append(
                ServiceError(
                    "schedule.account.not_found",
                    (f"additional_splits.{index}.account",),
                )
            )
        if split.amount <= 0:
            errors.append(
                ServiceError("schedule.amount.non_positive", (f"additional_splits.{index}.amount",))
            )
    if definition.amount <= 0:
        errors.append(ServiceError("schedule.amount.non_positive", ("amount",)))
    if definition.category_planning_flow is not None and definition.investment_activity is not None:
        errors.append(
            ServiceError(
                "schedule.category.classification_conflict",
                ("category_planning_flow", "investment_activity"),
            )
        )
    if category is not None and (
        category.account_class not in {AccountClass.INCOME, AccountClass.EXPENSE}
        and definition.category_planning_flow is None
        and definition.investment_activity is None
        and definition.category_ledger_direction not in {-1, 1}
    ):
        errors.append(ServiceError("schedule.category.role_required", ("category",)))
    if errors:
        return ServiceResult.failure(*errors)
    assert category is not None

    category_value = (
        definition.category_planning_flow.ledger_amount(definition.amount)
        if definition.category_planning_flow is not None
        else definition.amount * definition.investment_activity.direction
        if definition.investment_activity is not None and definition.investment_activity.direction
        else definition.amount * definition.category_ledger_direction
        if definition.category_ledger_direction is not None
        else definition.amount * category.sign()
    )
    additional: list[ScheduledSplit] = []
    additional_total = Money(0)
    for item in definition.additional_splits:
        account = db.get_account(item.account)
        assert account is not None
        value = (
            item.amount * item.investment_activity.direction
            if item.investment_activity is not None and item.investment_activity.direction
            else item.planning_flow.ledger_amount(item.amount)
            if item.planning_flow is not None
            else item.amount * account.sign() * (-1 if item.opposite_direction else 1)
        )
        additional_total += value
        additional.append(
            ScheduledSplit(
                item.account,
                value,
                memo=item.memo,
                planning_flow=item.planning_flow,
                investment_activity=item.investment_activity,
            )
        )
    return ServiceResult.success(
        [
            ScheduledSplit(
                definition.category,
                category_value,
                memo=definition.category_memo,
                planning_flow=definition.category_planning_flow,
                investment_activity=definition.investment_activity,
            ),
            *additional,
            ScheduledSplit(
                definition.funding,
                -(category_value + additional_total),
                memo=definition.funding_memo,
                planning_flow=definition.funding_planning_flow,
                investment_activity=(
                    InvestmentActivityKind.ROLLOVER
                    if definition.investment_activity is InvestmentActivityKind.ROLLOVER
                    else None
                ),
            ),
        ]
    )


def build_fixed_schedule(
    db: DbSQLite,
    request: SaveFixedSchedule,
) -> ServiceResult[ScheduledTransaction]:
    """Construct a lossless baseline candidate from typed presentation input."""
    existing = request.source
    if existing is None and request.existing_handle:
        existing = db.get_scheduled(request.existing_handle)
    if request.existing_handle and existing is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("handle",)))
    splits = _fixed_splits(db, request.definition, existing)
    if splits.value is None:
        return ServiceResult.failure(*splits.errors)
    candidate = (
        ScheduledTransaction.from_dict(existing.serialize())
        if existing is not None
        else ScheduledTransaction()
    )
    old_name = candidate.name
    definition = request.definition
    candidate.name = definition.name.strip()
    if existing is None or candidate.description == old_name:
        candidate.description = candidate.name
    candidate.recurrence = Recurrence.from_dict(definition.recurrence.serialize())
    candidate.splits = splits.value
    candidate.enabled = definition.enabled
    candidate.auto_create = definition.auto_create and not definition.placeholder
    candidate.placeholder = definition.placeholder
    candidate.growth_policy = definition.growth_policy
    candidate.versions = [version.copy() for version in definition.versions]
    if definition.current is not None and existing is not None:
        placed = _place_current(db, existing, definition.current, candidate)
        if placed:
            return ServiceResult.failure(*placed)
    candidate.skipped = list(definition.skipped)
    if definition.advance_days is not None:
        candidate.advance_days = definition.advance_days
    if definition.remind_days is not None:
        candidate.remind_days = definition.remind_days
    if definition.estimate_evidence is not None or existing is None:
        candidate.estimate_evidence = definition.estimate_evidence
    _commitment_keeps_no_evidence(candidate)
    _apply_posting_details(candidate, definition)
    return ServiceResult.success(candidate)


def _place_current(
    db: DbSQLite,
    existing: ScheduledTransaction,
    shown: ShownCurrent,
    candidate: ScheduledTransaction,
) -> list[ServiceError]:
    """Place the edit of the current transaction an editor showed: ``candidate``'s
    legs are that transaction's as edited, and its versions every other version.
    Its template and versions become what :func:`place_current` makes of them."""
    current = None
    if shown.start is not None:
        current = next(
            (
                item
                for item in existing.versions
                if item.kind is VersionKind.FROM and item.start == shown.start
            ),
            None,
        )
        if current is None:
            return [ServiceError("schedule.current.moved", ("current",))]
    if shown.template is not None:
        errors = []
        for index, split in enumerate(shown.template):
            if db.get_account(split.account) is None:
                errors.append(
                    ServiceError(
                        "schedule.account.not_found", (f"current.template.{index}.account",)
                    )
                )
        if len(shown.template) < 2:
            errors.append(ServiceError("schedule.splits.too_few", ("current.template",)))
        elif all(not split.formula for split in shown.template) and sum(
            (split.amount or Money(0) for split in shown.template), Money(0)
        ):
            errors.append(ServiceError("schedule.splits.unbalanced", ("current.template",)))
        if errors:
            return errors
    following = change_timeline(existing, date.today()).following
    candidate.splits, candidate.versions = place_current(
        existing, current, following, candidate.splits, shown.template, candidate.versions
    )
    return []


def _commitment_keeps_no_evidence(candidate: ScheduledTransaction) -> None:
    """An estimate made a commitment is no longer a historical estimate: the
    evidence for the draft it began as no longer describes it, so it is dropped
    rather than refusing the change (an estimate could not become a commitment)."""
    if not candidate.placeholder:
        candidate.estimate_evidence = None


def _apply_posting_details(candidate: ScheduledTransaction, given) -> None:
    """Set the number, notes, and tags a definition gives; None keeps the stored ones.
    Tags are tidied when the schedule is saved (``save_schedule``)."""
    if given.num is not None:
        candidate.num = given.num.strip()
    if given.notes is not None:
        candidate.notes = given.notes.strip()
    if given.tags is not None:
        candidate.tags = list(given.tags)


def _formula_legs(
    db: DbSQLite,
    splits: tuple[ScheduledSplit, ...],
    variables: Mapping[str, str],
    recurrence: Recurrence,
    edited: ScheduledTransaction | ScenarioSchedule,
) -> ServiceResult[tuple[list[ScheduledSplit], dict[str, str]]]:
    """A formula schedule's legs and variables as an editor gives them, checked: at
    least two legs, each in an existing account with a fixed amount that is not
    zero or a formula the evaluator reads, and the legs balancing on the next
    occurrence to enter. A loan payment's escrow is such a fixed leg beside its
    ``ipmt`` and ``ppmt`` formulas, and changes when the escrow does."""
    errors: list[ServiceError] = []
    checked: dict[str, str] = {}
    for name, value in variables.items():
        try:
            if not name.isidentifier() or not isinstance(value, str) or not value.strip():
                raise ValueError(name)
            evaluate(value, {})
        except (FormulaError, ValueError, ArithmeticError):
            errors.append(ServiceError("schedule.formula.variables.invalid", ("variables",)))
            break
        checked[name] = value.strip()
    if len(splits) < 2:
        errors.append(ServiceError("schedule.splits.too_few", ("splits",)))
    legs: list[ScheduledSplit] = []
    for index, given in enumerate(splits):
        leg = ScheduledSplit.from_dict(given.serialize())
        leg.formula = leg.formula.strip()
        if leg.formula:
            leg.amount = None
        elif not leg.amount:
            errors.append(ServiceError("schedule.amount.zero", (f"splits.{index}.amount",)))
        if db.get_account(leg.account) is None:
            errors.append(ServiceError("schedule.account.not_found", (f"splits.{index}.account",)))
        legs.append(leg)
    if errors:
        return ServiceResult.failure(*errors)
    template = ScheduledTransaction(name="check", recurrence=recurrence, splits=legs)
    template.variables = dict(checked)
    # A leg priced from its book's quotes resolves as the stored schedule's does.
    template.share_values = edited.share_values
    names = {**_formula_names(template), BASE: 1, BASE_TOTAL: 1}
    for index, leg in enumerate(legs):
        if not leg.formula:
            continue
        try:
            evaluate(leg.formula, names)
        except (FormulaError, ValueError, ArithmeticError):
            errors.append(ServiceError("schedule.formula.invalid", (f"splits.{index}.formula",)))
    if errors:
        return ServiceResult.failure(*errors)
    # The template's own legs balance on the next occurrence to enter (its first,
    # for one never entered): the one its next posting would take.
    entered_through = getattr(edited, "last_posted", None)
    since = entered_through + timedelta(days=1) if entered_through else recurrence.start
    until = date(min(since.year + 10, 9999), 12, 31)
    when = next(iter(recurrence.occurrences(until, since=since)), recurrence.start)
    # Away from its book, prices and share counts are names without values.
    stand_ins = dict.fromkeys(SHARE_NAMES, 1) if template.share_values is None else None
    residual = template.imbalance(stand_ins, when=when).quantize(100)
    if residual:
        return ServiceResult.failure(
            ServiceError(
                "schedule.formula.unbalanced",
                ("splits",),
                details=(
                    ("amount", residual.format(parens_negative=True)),
                    ("date", when.isoformat()),
                ),
            )
        )
    return ServiceResult.success((legs, checked))


def build_formula_schedule(
    db: DbSQLite,
    request: FormulaScheduleInput,
) -> ServiceResult[ScheduledTransaction]:
    """Clone a formula schedule and replace its legs, variables, and metadata."""
    existing = request.source
    if existing is None and request.existing_handle:
        existing = db.get_scheduled(request.existing_handle)
    if existing is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("handle",)))
    checked = _formula_legs(db, request.splits, request.variables, request.recurrence, existing)
    if checked.value is None:
        return ServiceResult.failure(*checked.errors)
    legs, variables = checked.value
    try:
        candidate = schedule_engine.apply_formula_legs(db, existing, legs, variables)
    except ValueError:
        return ServiceResult.failure(ServiceError("schedule.formula.ownership", ("splits",)))
    old_name = candidate.name
    candidate.name = request.name.strip()
    if candidate.description == old_name:
        candidate.description = candidate.name
    candidate.recurrence = Recurrence.from_dict(request.recurrence.serialize())
    candidate.enabled = request.enabled
    candidate.auto_create = request.auto_create and not request.placeholder
    candidate.placeholder = request.placeholder
    _commitment_keeps_no_evidence(candidate)
    candidate.growth_policy = request.growth_policy
    candidate.skipped = list(request.skipped)
    if request.versions is not None:
        candidate.versions = [version.copy() for version in request.versions]
    if request.current is not None:
        if request.current.template is not None:
            template = _formula_legs(
                db, request.current.template, variables, request.recurrence, existing
            )
            if template.value is None:
                return ServiceResult.failure(*template.errors)
        placed = _place_current(db, existing, request.current, candidate)
        if placed:
            return ServiceResult.failure(*placed)
    if request.advance_days is not None:
        candidate.advance_days = request.advance_days
    if request.remind_days is not None:
        candidate.remind_days = request.remind_days
    _apply_posting_details(candidate, request)
    return ServiceResult.success(candidate)


def save_formula_schedule(
    db: DbSQLite,
    request: FormulaScheduleInput,
) -> ServiceResult[SavedSchedule]:
    built = build_formula_schedule(db, request)
    if built.value is None:
        return ServiceResult.failure(*built.errors)
    return save_schedule(
        db,
        SaveSchedule(built.value, request.existing_handle),
        legs_checked=True,
        confirm_entered=request.confirm_entered,
    )


def build_formula_scenario_schedule(
    db: DbSQLite,
    request: FormulaScenarioScheduleInput,
) -> ServiceResult[ScenarioSchedule]:
    scenario = db.get_scenario(request.scenario_handle)
    current = request.current
    source: ScheduledTransaction | None = None
    if request.source_schedule is None:
        # The scenario's own estimate: it is the formulas' owner, and keeps its
        # identity, so it replaces itself (or, in a child, the parent's it inherits).
        if current is None:
            return ServiceResult.failure(ServiceError("schedule.source.not_found", ("current",)))
    else:
        source = request.source or db.get_scheduled(request.source_schedule)
        if source is None:
            return ServiceResult.failure(
                ServiceError("schedule.source.not_found", ("source_schedule",))
            )
    if current is None and scenario is not None:
        current = next(
            (
                item
                for item in scenario.schedule_overrides
                if item.source_schedule == request.source_schedule
            ),
            None,
        )
    if current is not None:
        candidate = ScenarioSchedule.from_dict(current.serialize())
    else:
        assert source is not None
        candidate = ScenarioSchedule.from_scheduled(source)
    if not any(split.formula for split in candidate.splits):
        # Only a formula schedule is edited this way; a fixed one keeps its editor.
        return ServiceResult.failure(ServiceError("schedule.formula.ownership", ("splits",)))
    checked = _formula_legs(db, request.splits, request.variables, request.recurrence, candidate)
    if checked.value is None:
        return ServiceResult.failure(*checked.errors)
    candidate.splits, candidate.variables = checked.value
    old_name = candidate.name
    candidate.name = request.name.strip()
    if candidate.description == old_name:
        candidate.description = candidate.name
    candidate.recurrence = Recurrence.from_dict(request.recurrence.serialize())
    candidate.growth_policy = request.growth_policy
    candidate.skipped = list(request.skipped)
    if request.versions is not None:
        candidate.versions = [version.copy() for version in request.versions]
    candidate.source_schedule = request.source_schedule
    return ServiceResult.success(candidate)


def save_formula_scenario_schedule(
    db: DbSQLite,
    request: FormulaScenarioScheduleInput,
) -> ServiceResult[SavedScenarioSchedule]:
    built = build_formula_scenario_schedule(db, request)
    if built.value is None:
        return ServiceResult.failure(*built.errors)
    return save_scenario_schedule(
        db,
        SaveScenarioSchedule(request.scenario_handle, built.value),
        legs_checked=True,
    )


def save_fixed_schedule(
    db: DbSQLite,
    request: SaveFixedSchedule,
) -> ServiceResult[SavedSchedule]:
    built = build_fixed_schedule(db, request)
    if built.value is None:
        return ServiceResult.failure(*built.errors)
    return save_schedule(
        db,
        SaveSchedule(built.value, request.existing_handle),
        confirm_entered=request.definition.confirm_entered,
    )


def build_fixed_scenario_schedule(
    db: DbSQLite,
    request: SaveFixedScenarioSchedule,
) -> ServiceResult[ScenarioSchedule]:
    """Construct a scenario candidate without adapter-owned split rules."""
    source = request.source
    if source is None and request.source_schedule:
        source = db.get_scheduled(request.source_schedule)
    if request.source_schedule and source is None:
        return ServiceResult.failure(
            ServiceError("schedule.source.not_found", ("source_schedule",))
        )
    splits = _fixed_splits(db, request.definition, request.current or source)
    if splits.value is None:
        return ServiceResult.failure(*splits.errors)
    definition = request.definition
    candidate = ScenarioSchedule(
        # An estimate being edited keeps its identity, so it replaces itself (or,
        # in a child scenario, the parent's estimate it was inherited from).
        handle=(
            request.current.handle
            if request.current is not None and request.source_schedule is None
            else None
        ),
        name=definition.name.strip(),
        recurrence=Recurrence.from_dict(definition.recurrence.serialize()),
        splits=splits.value,
        source_schedule=request.source_schedule,
        enabled=definition.enabled,
        placeholder=definition.placeholder if source is None else source.placeholder,
        growth_policy=definition.growth_policy,
        versions=[version.copy() for version in definition.versions],
        skipped=list(definition.skipped),
        estimate_evidence=(
            definition.estimate_evidence
            if definition.estimate_evidence is not None
            else source.estimate_evidence
            if source is not None
            else None
        ),
    )
    return ServiceResult.success(candidate)


@dataclass(frozen=True, slots=True)
class RemoveScenarioSchedule:
    """Take one scenario event (an estimate, or a change to or suppression of a
    baseline schedule) out of a scenario, by its handle."""

    scenario: str
    handle: str


def remove_scenario_schedule(
    db: DbSQLite, request: RemoveScenarioSchedule
) -> ServiceResult[Scenario]:
    """Remove a scenario event as one undo step.

    It leaves the scenario entirely: its own copy is deleted and, when the parent
    has the event too, the inherited one is left out of this scenario. A removed
    change or suppression of a baseline schedule restores the baseline there.
    """
    scenario = db.get_scenario(request.scenario)
    if scenario is None:
        return ServiceResult.failure(ServiceError("scenario.not_found", ("scenario",)))
    found = next(
        (item for item in scenario.effective_schedule_overrides if item.handle == request.handle),
        None,
    )
    if found is None:
        return ServiceResult.failure(ServiceError("scenario.event.not_found", ("handle",)))
    key = item_key("schedule_overrides", found)
    scenario.schedule_overrides = [
        item for item in scenario.schedule_overrides if item_key("schedule_overrides", item) != key
    ]
    inherited = {
        item_key("schedule_overrides", item)
        for item in scenario.inherited_items("schedule_overrides")
    }
    if key in inherited:
        scenario.remove_inherited("schedule_overrides", key)
    with db.transaction(f"Remove {found.name} from {scenario.name}") as txn:
        db.commit_scenario(scenario, txn)
    stored = db.get_scenario(scenario.handle)
    assert stored is not None
    return ServiceResult.success(stored)


def save_fixed_scenario_schedule(
    db: DbSQLite,
    request: SaveFixedScenarioSchedule,
) -> ServiceResult[SavedScenarioSchedule]:
    built = build_fixed_scenario_schedule(db, request)
    if built.value is None:
        return ServiceResult.failure(*built.errors)
    return save_scenario_schedule(
        db,
        SaveScenarioSchedule(request.scenario_handle, built.value),
        legs_checked=True,
    )


def _candidate_errors(
    db: DbSQLite,
    candidate: ScheduledTransaction | ScenarioSchedule,
    existing: ScheduledTransaction | ScenarioSchedule | None,
    *,
    legs_checked: bool = False,
    confirm_entered: bool | None = None,
) -> list[ServiceError]:
    """Why ``candidate`` cannot replace ``existing``. A formula schedule's legs
    stay as they are unless ``legs_checked``: the formula editor's save checked
    them (``_formula_legs``), every leg typed as a register's splits are.
    ``confirm_entered`` is as :class:`FixedScheduleInput` takes it."""
    errors: list[ServiceError] = []
    if share_prices.uses_share_names(candidate.splits, candidate.versions):
        # ``price`` and ``shares`` name one security: exactly one leg holds one.
        if len(share_prices.security_accounts(db, candidate.splits, candidate.versions)) != 1:
            errors.append(ServiceError("schedule.price.account", ("splits",)))
        # The amounts are checked at a stand-in price; the real one varies.
        candidate.share_values = lambda _when: {"price": Money(1), "shares": Money(1)}
    if not candidate.name.strip():
        errors.append(ServiceError("schedule.name.required", ("name",)))
    if len(candidate.splits) < 2:
        errors.append(ServiceError("schedule.splits.too_few", ("splits",)))

    for index, split in enumerate(candidate.splits):
        account = db.get_account(split.account)
        if account is None:
            errors.append(ServiceError("schedule.account.not_found", (f"splits.{index}.account",)))

    recurrence = candidate.recurrence
    if recurrence.end is not None and recurrence.end < recurrence.start:
        errors.append(ServiceError("schedule.recurrence.end_before_start", ("recurrence.end",)))
    if recurrence.count is not None and recurrence.count < 1:
        errors.append(ServiceError("schedule.recurrence.count_invalid", ("recurrence.count",)))

    def unique_dates(values: list[date], code: str, field: str) -> None:
        if len(values) != len(set(values)):
            errors.append(ServiceError(code, (field,)))

    unique_dates(candidate.skipped, "schedule.skipped.duplicate", "skipped")
    if any(not _on_recurrence(recurrence, when) for when in candidate.skipped):
        errors.append(ServiceError("schedule.skipped.not_occurrence", ("skipped",)))
    errors.extend(_version_errors(db, candidate, existing, legacy=confirm_entered is None))
    if confirm_entered is False and isinstance(existing, ScheduledTransaction):
        changed = entered_dates_changed(existing, candidate)
        if changed:
            errors.append(
                ServiceError(
                    "schedule.entered.unconfirmed",
                    ("versions",),
                    details=(
                        ("count", str(len(changed))),
                        ("first", changed[0].isoformat()),
                        ("last", changed[-1].isoformat()),
                    ),
                )
            )

    if isinstance(existing, ScheduledTransaction):
        editability = schedule_engine.schedule_editability(db, existing)
        if not editability.editable:
            errors.append(ServiceError("schedule.read_only", ("handle",)))
    if (
        not legs_checked
        and existing is not None
        and any(split.formula for split in existing.splits)
    ):
        existing_indices = tuple(
            index for index, split in enumerate(existing.splits) if split.formula
        )
        candidate_indices = tuple(
            index for index, split in enumerate(candidate.splits) if split.formula
        )
        if existing_indices != candidate_indices:
            errors.append(ServiceError("schedule.formula.ownership", ("splits",)))
        protected_existing = [
            (
                split.account,
                split.amount,
                split.memo,
                split.planning_flow,
                split.investment_activity,
            )
            for split in existing.splits
        ]
        protected_candidate = [
            (
                split.account,
                split.amount,
                split.memo,
                split.planning_flow,
                split.investment_activity,
            )
            for split in candidate.splits
        ]
        if protected_existing != protected_candidate:
            errors.append(ServiceError("schedule.formula.ownership", ("splits",)))

    try:
        estimates.validate_historical_estimate_adjustment(db, candidate)
    except ValueError:
        errors.append(ServiceError("schedule.estimate.invalid", ("estimate_evidence",)))
    if investment.scheduled_activity_problems(db, candidate):
        errors.append(ServiceError("schedule.investment.invalid", ("splits",)))
    return errors


def _version_errors(
    db: DbSQLite,
    candidate: ScheduledTransaction | ScenarioSchedule,
    existing: ScheduledTransaction | ScenarioSchedule | None = None,
    *,
    legacy: bool = True,
) -> list[ServiceError]:
    """Each version names one date or month once, has at least two legs in existing
    accounts, reads its formulas, and balances (its fixed legs exactly; with
    formulas, on its first occurrence). A ``from`` version starts on or after the
    schedule; a ``once`` version and a skip are on occurrences, never the same one.

    Under the ``legacy`` rule (a caller that does not confirm changes to entered
    occurrences), a dated version added or changed must also be dated after the
    last occurrence already entered: entering continues the day after it, so such a
    change would only rewrite the plan's record of those occurrences. A version
    kept unchanged from before stays, since it records what they were.
    """
    errors: list[ServiceError] = []
    recurrence = candidate.recurrence
    entered_through = getattr(candidate, "last_posted", None)
    kept = list(existing.versions) if existing is not None else []
    seen: set[tuple] = set()
    for index, version in enumerate(candidate.versions):
        path = f"versions.{index}"
        key = (version.kind, version.start, version.month)
        if key in seen:
            errors.append(ServiceError("schedule.versions.duplicate", (path,)))
        seen.add(key)
        if len(version.splits) < 2:
            errors.append(ServiceError("schedule.versions.too_few", (f"{path}.splits",)))
        for leg, split in enumerate(version.splits):
            if db.get_account(split.account) is None:
                errors.append(
                    ServiceError("schedule.account.not_found", (f"{path}.splits.{leg}.account",))
                )
            if split.formula:
                try:
                    evaluate(split.formula, {**_formula_names(candidate), BASE: 1, BASE_TOTAL: 1})
                except (FormulaError, ValueError, ArithmeticError):
                    errors.append(
                        ServiceError("schedule.versions.formula", (f"{path}.splits.{leg}.formula",))
                    )
        if version.kind is VersionKind.FROM and version.start is not None:
            if version.start < recurrence.start:
                errors.append(ServiceError("schedule.versions.before_start", (f"{path}.start",)))
        if version.kind is VersionKind.ONCE and version.start is not None:
            if not _on_recurrence(recurrence, version.start):
                errors.append(ServiceError("schedule.versions.not_occurrence", (f"{path}.start",)))
            if version.start in candidate.skipped:
                errors.append(
                    ServiceError("schedule.occurrence_conflict", ("skipped", f"{path}.start"))
                )
        if (
            legacy
            and entered_through is not None
            and version.start is not None
            and version.start <= entered_through
            and version not in kept
        ):
            errors.append(ServiceError("schedule.versions.already_entered", (f"{path}.start",)))
        if all(not split.formula for split in version.splits):
            if sum((split.amount or Money(0) for split in version.splits), Money(0)):
                errors.append(ServiceError("schedule.versions.unbalanced", (f"{path}.splits",)))
        elif not errors:
            when = _first_occurrence(candidate, version)
            if when is not None and sum(
                (value for _account, value in candidate.resolved_splits(when=when)), Money(0)
            ).quantize(100):
                errors.append(ServiceError("schedule.versions.unbalanced", (f"{path}.splits",)))
    return errors


def _formula_names(candidate: ScheduledTransaction | ScenarioSchedule) -> dict[str, object]:
    """Every name a formula may use, each with a stand-in value, for a syntax check."""
    names: dict[str, object] = {"period": 1, "i": 1, "price": 1, "shares": 1}
    for name, value in candidate.variables.items():
        try:
            names[name] = evaluate(value, {})
        except (FormulaError, ValueError, ArithmeticError):
            names[name] = 1
    return names


def _first_occurrence(
    candidate: ScheduledTransaction | ScenarioSchedule, version: ScheduledVersion
) -> date | None:
    """The first occurrence a version applies to, within ten years."""
    recurrence = candidate.recurrence
    since = version.start or recurrence.start
    until = date(min(since.year + 10, 9999), 12, 31)
    return next(
        (when for when in recurrence.occurrences(until, since=since) if version.applies(when)),
        None,
    )


def new_schedule_errors(db: DbSQLite, candidate: ScheduledTransaction) -> list[ServiceError]:
    """Why ``candidate`` cannot be added as a new baseline schedule, as
    :func:`save_schedule` checks one (``services.setup`` writes several at once)."""
    errors = _candidate_errors(db, candidate, None)
    errors.extend(_advance_errors(candidate))
    return errors


def save_schedule(
    db: DbSQLite,
    request: SaveSchedule,
    *,
    legs_checked: bool = False,
    confirm_entered: bool | None = None,
) -> ServiceResult[SavedSchedule]:
    """Validate and atomically create or replace one baseline schedule;
    ``legs_checked`` and ``confirm_entered`` as :func:`_candidate_errors` takes
    them."""
    candidate = ScheduledTransaction.from_dict(request.schedule.serialize())
    existing = db.get_scheduled(request.existing_handle) if request.existing_handle else None
    if request.existing_handle and existing is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("handle",)))
    if existing is not None and candidate.handle != existing.handle:
        return ServiceResult.failure(ServiceError("schedule.identity.changed", ("handle",)))
    errors = _candidate_errors(
        db, candidate, existing, legs_checked=legs_checked, confirm_entered=confirm_entered
    )
    errors.extend(_advance_errors(candidate))
    # Tags are tidied and spelled as the book already spells them, as a
    # transaction's are.
    tags = normalize_tags(db, candidate.tags)
    if isinstance(tags, ServiceError):
        errors.append(tags)
    else:
        candidate.tags = tags
    if errors:
        return ServiceResult.failure(*errors)

    action = "Add" if existing is None else "Update"
    with db.transaction(f"{action} scheduled {candidate.name}") as txn:
        if existing is None:
            db.add_scheduled(candidate, txn)
        else:
            db.commit_scheduled(candidate, txn)
    return ServiceResult.success(SavedSchedule(candidate.handle, candidate.name))


#: The most days in advance a schedule may enter or remind (GnuCash's own limit).
MAX_ADVANCE_DAYS = 999


def _advance_errors(candidate: ScheduledTransaction) -> list[ServiceError]:
    errors = []
    if not 0 <= candidate.advance_days <= MAX_ADVANCE_DAYS:
        errors.append(ServiceError("schedule.advance_days.invalid", ("advance_days",)))
    if not 0 <= candidate.remind_days <= MAX_ADVANCE_DAYS:
        errors.append(ServiceError("schedule.remind_days.invalid", ("remind_days",)))
    return errors


@dataclass(frozen=True, slots=True)
class SetAdvanceDays:
    """Change only how far ahead a schedule is entered or reminded (#352).

    ``None`` keeps the stored value.
    """

    schedule: str
    advance_days: int | None = None
    remind_days: int | None = None


@dataclass(frozen=True, slots=True)
class AdvanceDays:
    schedule: str
    name: str
    advance_days: int
    remind_days: int


def advance_days(db: DbSQLite, schedule: str) -> AdvanceDays | None:
    """A schedule's enter- and remind-in-advance days, or None if it is gone."""
    stored = db.get_scheduled(schedule)
    if stored is None:
        return None
    return AdvanceDays(stored.handle, stored.name, stored.advance_days, stored.remind_days)


def set_advance_days(db: DbSQLite, request: SetAdvanceDays) -> ServiceResult[AdvanceDays]:
    """Validate and save a schedule's advance days, keeping everything else."""
    stored = db.get_scheduled(request.schedule)
    if stored is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("schedule",)))
    edited = ScheduledTransaction.from_dict(stored.serialize())
    if request.advance_days is not None:
        edited.advance_days = request.advance_days
    if request.remind_days is not None:
        edited.remind_days = request.remind_days
    saved = save_schedule(db, SaveSchedule(edited, stored.handle))
    if not saved.ok:
        return ServiceResult.failure(*saved.errors)
    return ServiceResult.success(
        AdvanceDays(edited.handle, edited.name, edited.advance_days, edited.remind_days)
    )


@dataclass(frozen=True, slots=True)
class SetScheduleDetails:
    """Change only the number, notes, and tags a schedule's postings carry.

    ``None`` keeps the stored value; documents are linked through
    ``services.attachments``.
    """

    schedule: str
    num: str | None = None
    notes: str | None = None
    tags: tuple[str, ...] | None = None


def set_schedule_details(
    db: DbSQLite, request: SetScheduleDetails
) -> ServiceResult[ScheduledTransaction]:
    """Validate and save a schedule's number, notes, and tags, keeping everything else."""
    stored = db.get_scheduled(request.schedule)
    if stored is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("schedule",)))
    edited = ScheduledTransaction.from_dict(stored.serialize())
    _apply_posting_details(edited, request)
    saved = save_schedule(db, SaveSchedule(edited, stored.handle))
    if not saved.ok:
        return ServiceResult.failure(*saved.errors)
    found = db.get_scheduled(stored.handle)
    assert found is not None
    return ServiceResult.success(found)


@dataclass(frozen=True, slots=True)
class SetScheduleVersions:
    """Replace a baseline schedule's versions (``gen.lib.schedule_versions``),
    keeping everything else; validated as every editor's save is."""

    schedule: str
    versions: tuple[ScheduledVersion, ...]


def set_schedule_versions(
    db: DbSQLite, request: SetScheduleVersions
) -> ServiceResult[ScheduledTransaction]:
    """Validate and save a schedule's versions, keeping everything else."""
    stored = db.get_scheduled(request.schedule)
    if stored is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("schedule",)))
    edited = ScheduledTransaction.from_dict(stored.serialize())
    edited.versions = [version.copy() for version in request.versions]
    saved = save_schedule(db, SaveSchedule(edited, stored.handle))
    if not saved.ok:
        return ServiceResult.failure(*saved.errors)
    found = db.get_scheduled(stored.handle)
    assert found is not None
    return ServiceResult.success(found)


def find_schedule(db: DbSQLite, reference: str) -> ServiceResult[ScheduledTransaction]:
    """A schedule by handle, unique handle prefix, or exact name (any case)."""
    exact = db.get_scheduled(reference)
    if exact is not None:
        return ServiceResult.success(exact)
    schedules = list(db.iter_scheduled())
    named = [item for item in schedules if item.name.casefold() == reference.casefold()]
    matches = named or [item for item in schedules if item.handle.startswith(reference)]
    if not reference or not matches:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("schedule",)))
    if len(matches) > 1:
        return ServiceResult.failure(ServiceError("schedule.reference.ambiguous", ("schedule",)))
    return ServiceResult.success(matches[0])


def duplicate_schedule(db: DbSQLite, request: DuplicateSchedule) -> ServiceResult[SavedSchedule]:
    """Persist an independent exact copy, including protected custom structure."""
    source = db.get_scheduled(request.handle)
    if source is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("handle",)))
    candidate = schedule_engine.duplicate_definition(source)
    if request.name is not None:
        chosen = request.name.strip()
        if not chosen:
            return ServiceResult.failure(ServiceError("schedule.name.required", ("name",)))
        old_name = candidate.name
        candidate.name = chosen
        if candidate.description == old_name:
            candidate.description = chosen
    return save_schedule(db, SaveSchedule(candidate))


def delete_schedule(db: DbSQLite, request: DeleteSchedule) -> ServiceResult[SavedSchedule]:
    """Delete a baseline definition without leaving live scenario references."""
    source = db.get_scheduled(request.handle)
    if source is None:
        return ServiceResult.failure(ServiceError("schedule.not_found", ("handle",)))
    if any(
        item.source_schedule == request.handle
        for scenario in db.iter_scenarios()
        for item in scenario.schedule_overrides
    ):
        return ServiceResult.failure(
            ServiceError("schedule.scenario_reference.exists", ("handle",))
        )
    with db.transaction(f"Delete scheduled {source.name}") as txn:
        db.remove_scheduled(source.handle, txn)
    return ServiceResult.success(SavedSchedule(source.handle, source.name))


def save_scenario_schedule(
    db: DbSQLite,
    request: SaveScenarioSchedule,
    *,
    legs_checked: bool = False,
) -> ServiceResult[SavedScenarioSchedule]:
    """Validate and atomically replace/add one scenario-owned recurring event;
    ``legs_checked`` as :func:`_candidate_errors` takes it."""
    scenario = db.get_scenario(request.scenario_handle)
    if scenario is None:
        return ServiceResult.failure(ServiceError("scenario.not_found", ("scenario",)))
    candidate = ScenarioSchedule.from_dict(request.schedule.serialize())
    existing: ScheduledTransaction | ScenarioSchedule | None = None
    if candidate.source_schedule is None:
        existing = next(
            (
                item
                for item in scenario.effective_schedule_overrides
                if item.source_schedule is None and item.handle == candidate.handle
            ),
            None,
        )
    if candidate.source_schedule is not None:
        existing = next(
            (
                item
                for item in scenario.schedule_overrides
                if item.source_schedule == candidate.source_schedule
            ),
            None,
        ) or db.get_scheduled(candidate.source_schedule)
        if existing is None:
            return ServiceResult.failure(
                ServiceError("schedule.source.not_found", ("source_schedule",))
            )
    errors = _candidate_errors(db, candidate, existing, legs_checked=legs_checked)
    if errors:
        return ServiceResult.failure(*errors)

    updated = scenario.clone()
    if candidate.source_schedule is not None:
        updated.schedule_overrides = [
            item
            for item in updated.schedule_overrides
            if item.source_schedule != candidate.source_schedule
        ]
    else:
        updated.schedule_overrides = [
            item
            for item in updated.schedule_overrides
            if item.source_schedule is not None or item.handle != candidate.handle
        ]
    updated.schedule_overrides.append(candidate)
    with db.transaction(f"Update scenario {updated.name}") as txn:
        db.commit_scenario(updated, txn)
    return ServiceResult.success(
        SavedScenarioSchedule(updated.handle, candidate.source_schedule, candidate.name)
    )


def due_listing(
    db: DbSQLite, as_of: date | None = None, horizon_days: int | None = None
) -> ServiceResult[tuple[schedule_engine.Occurrence, ...]]:
    """Occurrences already due on ``as_of``, plus those within ``horizon_days`` ahead.

    Without ``horizon_days``, each schedule's own days in advance apply; a negative
    horizon is refused.
    """
    if horizon_days is not None and horizon_days < 0:
        return ServiceResult.failure(ServiceError("schedule.horizon.invalid", ("days",)))
    found = schedule_engine.due_occurrences(db, as_of=as_of, horizon_days=horizon_days)
    return ServiceResult.success(tuple(found))
