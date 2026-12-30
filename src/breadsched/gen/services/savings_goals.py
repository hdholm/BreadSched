"""Create, fund, close, and report savings goals for CLI, GTK, and web.

Every write is one undoable database transaction, and a rejected request leaves
the stored goal unchanged. A goal never posts ledger transactions: contributions
are ordinary transfers the household records, never expenses, and payments are matched
to it in the Match windows (``plan_matching``). See
``lib.savings_goal`` and ``engine.savings_goals`` for the model.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from ..db.sqlite import DbSQLite
from ..engine.currency import reporting_currency_handle, reporting_currency_label
from ..engine.goal_spending import goal_payments
from ..engine.savings_goals import GoalProgress, goals_progress, spendable_hold
from ..lib.account import AccountClass
from ..lib.money import Money
from ..lib.savings_goal import GoalAllocation, SavingsGoal, goal_key
from ..lib.scenario import GoalOverride, Scenario
from .contracts import ServiceError, ServiceResult
from .plan_matching import resolve_matching

__all__ = [
    "AllocateToGoal",
    "GoalOverrideLine",
    "GoalProgress",
    "NamedChoice",
    "SaveSavingsGoal",
    "SavingsGoalReport",
    "SavingsGoalsView",
    "SetGoalOverride",
    "find_savings_goal",
    "savings_goals_view",
    "allocate_to_goal",
    "goal_overrides",
    "set_goal_override",
    "close_savings_goal",
    "delete_savings_goal",
    "goal_accounts",
    "purchase_accounts",
    "query_savings_goals",
    "reopen_savings_goal",
    "save_savings_goal",
]


@dataclass(frozen=True, slots=True)
class SaveSavingsGoal:
    name: str
    account: str
    target_amount: Money
    target_date: date
    start_date: date
    description: str = ""
    #: The goal to update; ``None`` creates one.
    handle: str | None = None
    #: What the money is for: an expense or asset account, or ``None`` if not said.
    purchase_account: str | None = None


@dataclass(frozen=True, slots=True)
class AllocateToGoal:
    goal: str
    amount: Money
    allocated_on: date
    memo: str = ""


@dataclass(frozen=True, slots=True)
class SavingsGoalReport:
    as_of: date
    goals: tuple[GoalProgress, ...]
    #: Everything set aside for goals, and the part held from spendable cash.
    set_aside: Money
    held: Money


def goal_accounts(db: DbSQLite) -> list[tuple[str, str]]:
    """(handle, full name) of every account that can hold a goal's money."""
    reporting = reporting_currency_handle(db)
    found = [
        (account.handle, db.full_name(account))
        for account in db.iter_accounts()
        if not account.is_root
        and not account.placeholder
        and account.account_class is AccountClass.ASSET
        and (account.commodity or reporting) == reporting
    ]
    return sorted(found, key=lambda item: item[1].casefold())


def purchase_accounts(db: DbSQLite) -> list[tuple[str, str]]:
    """(handle, full name) of every expense or asset account a goal's purchase can go to."""
    found = [
        (account.handle, db.full_name(account))
        for account in db.iter_accounts()
        if not account.is_root
        and not account.placeholder
        and account.account_class in (AccountClass.EXPENSE, AccountClass.ASSET)
    ]
    return sorted(found, key=lambda item: item[1].casefold())


def _validate(db: DbSQLite, request: SaveSavingsGoal) -> list[ServiceError]:
    errors: list[ServiceError] = []
    if not " ".join(request.name.split()):
        errors.append(ServiceError("savings_goal.name.required", ("name",)))
    if request.account not in {handle for handle, _name in goal_accounts(db)}:
        errors.append(ServiceError("savings_goal.account.invalid", ("account",)))
    if request.target_amount <= 0:
        errors.append(ServiceError("savings_goal.target.invalid", ("target_amount",)))
    if request.target_date <= request.start_date:
        errors.append(ServiceError("savings_goal.dates.invalid", ("start_date", "target_date")))
    if request.purchase_account and not _can_buy_into(
        db, request.purchase_account, request.account
    ):
        errors.append(ServiceError("savings_goal.purchase.account", ("purchase_account",)))
    return errors


def _can_buy_into(db: DbSQLite, handle: str, held_in: str) -> bool:
    account = db.get_account(handle)
    return (
        account is not None
        and not account.placeholder
        and not account.is_root
        and account.handle != held_in
        and account.account_class in (AccountClass.EXPENSE, AccountClass.ASSET)
    )


def save_savings_goal(db: DbSQLite, request: SaveSavingsGoal) -> ServiceResult[SavingsGoal]:
    """Create a goal, or replace one's name, account, target, and dates."""
    existing = db.get_savings_goal(request.handle) if request.handle is not None else None
    if request.handle is not None and existing is None:
        return ServiceResult.failure(ServiceError("savings_goal.not_found", ("handle",)))
    errors = _validate(db, request)
    if existing is not None and request.target_amount < existing.allocated(date.max):
        errors.append(ServiceError("savings_goal.target.below_allocated", ("target_amount",)))
    if errors:
        return ServiceResult.failure(*errors)
    goal = existing or SavingsGoal()
    goal.name = " ".join(request.name.split())
    goal.account = request.account
    goal.target_amount = request.target_amount
    goal.target_date = request.target_date
    goal.start_date = request.start_date
    goal.description = request.description.strip()
    goal.purchase_account = request.purchase_account or None
    with db.transaction(f"Save savings goal {goal.name}") as txn:
        if existing is None:
            db.add_savings_goal(goal, txn)
        else:
            db.commit_savings_goal(goal, txn)
    return ServiceResult.success(goal)


def allocate_to_goal(db: DbSQLite, request: AllocateToGoal) -> ServiceResult[SavingsGoal]:
    """Set extra money aside for a goal; later income then spreads only the rest."""
    goal = db.get_savings_goal(request.goal)
    if goal is None:
        return ServiceResult.failure(ServiceError("savings_goal.not_found", ("goal",)))
    if not goal.is_open(request.allocated_on):
        return ServiceResult.failure(ServiceError("savings_goal.closed", ("allocated_on",)))
    if request.amount <= 0:
        return ServiceResult.failure(ServiceError("savings_goal.allocation.invalid", ("amount",)))
    if goal.allocated(date.max) + request.amount > goal.target_amount:
        return ServiceResult.failure(
            ServiceError("savings_goal.allocation.exceeds_target", ("amount",))
        )
    goal.allocations = sorted(
        [*goal.allocations, GoalAllocation(request.allocated_on, request.amount, request.memo)],
        key=lambda item: item.allocated_on,
    )
    with db.transaction(f"Allocate to savings goal {goal.name}") as txn:
        db.commit_savings_goal(goal, txn)
    return ServiceResult.success(goal)


def close_savings_goal(db: DbSQLite, handle: str, closed_on: date) -> ServiceResult[SavingsGoal]:
    """Release a goal's earmark from ``closed_on``, e.g. after the purchase."""
    goal = db.get_savings_goal(handle)
    if goal is None:
        return ServiceResult.failure(ServiceError("savings_goal.not_found", ("handle",)))
    if goal.closed_on is not None:
        return ServiceResult.failure(ServiceError("savings_goal.closed", ("handle",)))
    if closed_on < goal.start_date:
        return ServiceResult.failure(
            ServiceError("savings_goal.close.before_start", ("closed_on",))
        )
    if any(item.when > closed_on for item in goal_payments(db).get(handle, ())):
        return ServiceResult.failure(
            ServiceError("savings_goal.close.before_payment", ("closed_on",))
        )
    goal.closed_on = closed_on
    with db.transaction(f"Close savings goal {goal.name}") as txn:
        db.commit_savings_goal(goal, txn)
    return ServiceResult.success(goal)


def reopen_savings_goal(db: DbSQLite, handle: str) -> ServiceResult[SavingsGoal]:
    goal = db.get_savings_goal(handle)
    if goal is None:
        return ServiceResult.failure(ServiceError("savings_goal.not_found", ("handle",)))
    if goal.closed_on is None:
        return ServiceResult.failure(ServiceError("savings_goal.open", ("handle",)))
    goal.closed_on = None
    with db.transaction(f"Reopen savings goal {goal.name}") as txn:
        db.commit_savings_goal(goal, txn)
    return ServiceResult.success(goal)


def delete_savings_goal(db: DbSQLite, handle: str) -> ServiceResult[str]:
    """Delete a goal, its scenario overrides, and the matches of payments to it. The
    payments themselves stay, once more waiting to be matched."""
    goal = db.get_savings_goal(handle)
    if goal is None:
        return ServiceResult.failure(ServiceError("savings_goal.not_found", ("handle",)))
    with db.transaction(f"Delete savings goal {goal.name}") as txn:
        for scenario in list(db.iter_scenarios()):
            if scenario.goal_overrides.pop(handle, None) is not None:
                db.commit_scenario(scenario, txn)
        for payment in goal_payments(db).get(handle, ()):
            transaction = payment.transaction
            for split in transaction.splits:
                split.plan_allocations = [
                    item for item in split.plan_allocations if item.occurrence != goal_key(handle)
                ]
            resolve_matching(transaction, db)
            db.commit_transaction(transaction, txn)
        db.remove_savings_goal(handle, txn)
    return ServiceResult.success(handle)


def query_savings_goals(
    db: DbSQLite, as_of: date, *, include_closed: bool = False
) -> ServiceResult[SavingsGoalReport]:
    """Every goal's earmark on ``as_of``, by target date."""
    progress = [
        item for item in goals_progress(db, as_of) if include_closed or item.status != "closed"
    ]
    progress.sort(key=lambda item: (item.goal.target_date, item.goal.name.casefold()))
    return ServiceResult.success(
        SavingsGoalReport(
            as_of,
            tuple(progress),
            sum((item.set_aside for item in progress), Money(0)),
            spendable_hold(progress),
        )
    )


@dataclass(frozen=True, slots=True)
class SetGoalOverride:
    """Change one goal in one scenario; with nothing changed, the scenario follows it."""

    scenario: str
    goal: str
    target_amount: Money | None = None
    target_date: date | None = None
    excluded: bool = False
    #: Model the purchase: on this date (on or after the target date) the target
    #: moves from the goal's account into ``purchase_account`` (an expense or asset).
    purchase_on: date | None = None
    purchase_account: str | None = None


def _purchase_error(db: DbSQLite, goal, request: SetGoalOverride) -> ServiceError | None:
    if request.purchase_on is None and request.purchase_account is None:
        return None
    if request.purchase_on is None or not request.purchase_account:
        field = "purchase_on" if request.purchase_on is None else "purchase_account"
        return ServiceError("savings_goal.purchase.incomplete", (field,))
    target_date = request.target_date or goal.target_date
    if request.purchase_on < target_date:
        return ServiceError("savings_goal.purchase.before_target", ("purchase_on",))
    if not _can_buy_into(db, request.purchase_account, goal.account):
        return ServiceError("savings_goal.purchase.account", ("purchase_account",))
    return None


def set_goal_override(db: DbSQLite, request: SetGoalOverride) -> ServiceResult[Scenario]:
    """Override a pinned goal's target in one scenario, leave it out, or clear the override."""
    scenario = db.get_scenario(request.scenario)
    if scenario is None:
        return ServiceResult.failure(ServiceError("scenario.not_found", ("scenario",)))
    goal = db.get_savings_goal(request.goal)
    if goal is None:
        return ServiceResult.failure(ServiceError("savings_goal.not_found", ("goal",)))
    if request.target_amount is not None and request.target_amount <= 0:
        return ServiceResult.failure(
            ServiceError("savings_goal.target.invalid", ("target_amount",))
        )
    if request.target_date is not None and request.target_date <= goal.start_date:
        return ServiceResult.failure(ServiceError("savings_goal.dates.invalid", ("target_date",)))
    if not request.excluded and (problem := _purchase_error(db, goal, request)) is not None:
        return ServiceResult.failure(problem)
    # A goal left out of the scenario is bought by nobody.
    purchase_on = None if request.excluded else request.purchase_on
    purchase_account = None if request.excluded else request.purchase_account
    override: GoalOverride | None = GoalOverride(
        request.target_amount,
        request.target_date,
        request.excluded,
        purchase_on,
        purchase_account,
    )
    if (
        not request.excluded
        and request.target_amount is None
        and request.target_date is None
        and purchase_on is None
    ):
        override = None
    if override is None:
        # No change here means the goal unchanged, even where the parent changes it.
        scenario.goal_overrides.pop(goal.handle, None)
        if goal.handle in scenario.inherited_items("goal_overrides"):
            scenario.remove_inherited("goal_overrides", goal.handle)
    else:
        scenario.goal_overrides[goal.handle] = override
        scenario.restore_inherited("goal_overrides", goal.handle)
    with db.transaction(f"Change savings goal {goal.name} in {scenario.name}") as txn:
        db.commit_scenario(scenario, txn)
    return ServiceResult.success(scenario)


def goal_overrides(db: DbSQLite) -> dict[str, list[tuple[Scenario, GoalOverride]]]:
    """Every scenario change to each goal, by goal handle, in scenario-name order: a
    scenario's own and those it inherits from its parent."""
    found: dict[str, list[tuple[Scenario, GoalOverride]]] = {}
    for scenario in sorted(db.iter_scenarios(), key=lambda item: item.name.casefold()):
        for handle, override in scenario.effective_goal_overrides.items():
            found.setdefault(handle, []).append((scenario, override))
    return found


def find_savings_goal(db: DbSQLite, reference: str) -> ServiceResult[SavingsGoal]:
    """A savings goal by exact handle, unique handle prefix, or exact name (any case)."""
    goals = list(db.iter_savings_goals())
    matches = [goal for goal in goals if goal.handle == reference]
    matches = matches or [goal for goal in goals if reference and goal.handle.startswith(reference)]
    matches = matches or [goal for goal in goals if goal.name.casefold() == reference.casefold()]
    if not matches:
        return ServiceResult.failure(ServiceError("savings_goal.not_found", ("goal",)))
    if len(matches) > 1:
        return ServiceResult.failure(ServiceError("savings_goal.reference.ambiguous", ("goal",)))
    return ServiceResult.success(matches[0])


@dataclass(frozen=True, slots=True)
class NamedChoice:
    handle: str
    name: str


@dataclass(frozen=True, slots=True)
class GoalOverrideLine:
    """How one scenario changes a goal."""

    scenario: str
    scenario_name: str
    override: GoalOverride


@dataclass(frozen=True, slots=True)
class SavingsGoalsView:
    """Everything a savings goals screen shows, and the choices its forms offer."""

    report: SavingsGoalReport
    #: Each goal's scenario changes, by goal handle.
    overrides: dict[str, tuple[GoalOverrideLine, ...]]
    accounts: tuple[NamedChoice, ...]
    purchase_accounts: tuple[NamedChoice, ...]
    scenarios: tuple[NamedChoice, ...]
    #: The reporting currency's code, for the progress chart.
    currency: str


def savings_goals_view(
    db: DbSQLite, as_of: date, *, include_closed: bool = False
) -> SavingsGoalsView:
    report = query_savings_goals(db, as_of, include_closed=include_closed).value
    assert report is not None
    return SavingsGoalsView(
        report,
        {
            goal: tuple(
                GoalOverrideLine(
                    scenario.handle, scenario.name_for("goal_overrides", goal), override
                )
                for scenario, override in changes
            )
            for goal, changes in goal_overrides(db).items()
        },
        tuple(NamedChoice(handle, name) for handle, name in goal_accounts(db)),
        tuple(NamedChoice(handle, name) for handle, name in purchase_accounts(db)),
        tuple(
            NamedChoice(scenario.handle, scenario.name)
            for scenario in sorted(db.iter_scenarios(), key=lambda item: item.name.casefold())
        ),
        reporting_currency_label(db),
    )
