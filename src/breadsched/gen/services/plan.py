"""Typed Plan query shared by GTK, web, CLI, and contract tests."""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from ..db.sqlite import DbSQLite
from ..engine.activity import PlanMeasure, PlanSettings, ReportingPeriod
from ..engine.category_report import CategoryReport, build_category_report
from ..engine.goal_projection import effective_goals
from ..engine.savings_goals import goal_progress
from ..lib.money import Money
from ..lib.savings_goal import SavingsGoal
from ..lib.scenario import Assumptions, Scenario
from .assumptions import BASE_ASSUMPTIONS_KEY
from .contracts import ServiceError, ServiceResult

BASE_SCENARIO = "__base__"

#: The most columns a Plan grouped by weeks or by two weeks may have: three years of
#: weeks. A longer range is read better, and drawn far sooner, by month or longer.
MAX_WEEK_PERIODS = 160


def too_many_periods(start: date, end: date, period: ReportingPeriod) -> bool:
    """Whether a range is too long to group by weeks or by two weeks."""
    return (
        period.months is None and period.number(end) - period.number(start) + 1 > MAX_WEEK_PERIODS
    )


@dataclass(frozen=True, slots=True)
class PlanQuery:
    """Typed inputs for one complete Plan calculation."""

    start: date | None = None
    end: date | None = None
    period: ReportingPeriod | None = None
    measure: PlanMeasure | None = None
    scenario: str | None = None
    compare: str | None = None
    use_saved: bool = False
    baseline: Scenario | None = None
    today: date | None = None


@dataclass(frozen=True, slots=True)
class ScenarioChoice:
    handle: str | None
    name: str


@dataclass(frozen=True, slots=True)
class PlanComparison:
    scenario: ScenarioChoice
    assumption_sources: dict[str, str]
    report: CategoryReport


@dataclass(frozen=True, slots=True)
class PlanGoalMilestone:
    """A savings goal whose target date falls in the Plan range, for its scenario."""

    goal: SavingsGoal
    target: Money
    target_date: date
    overridden: bool
    #: Set aside so far (on the Plan's today) toward this scenario's target.
    set_aside: Money
    #: Spent from it so far: the payments matched to it.
    spent: Money = field(default_factory=lambda: Money(0))

    @property
    def remaining(self) -> Money:
        """Still to save."""
        return max(Money(0), self.target - self.set_aside - self.spent)


def plan_goal_milestones(
    db: DbSQLite, scenario: Scenario, start: date, end: date, today: date
) -> tuple[PlanGoalMilestone, ...]:
    """Pinned goals (with this scenario's changes) reaching their target date in range."""
    found = []
    for goal, overridden in effective_goals(db, scenario, today):
        if start <= goal.target_date <= end:
            progress = goal_progress(db, goal, today)
            found.append(
                PlanGoalMilestone(
                    goal,
                    goal.target_amount,
                    goal.target_date,
                    overridden,
                    progress.set_aside,
                    progress.spent,
                )
            )
    return tuple(found)


@dataclass(frozen=True, slots=True)
class PlanQueryResult:
    start: date
    end: date
    minimum: date
    maximum: date
    period: ReportingPeriod
    measure: PlanMeasure
    scenario: ScenarioChoice
    compare_handle: str | None
    scenarios: tuple[ScenarioChoice, ...]
    assumption_sources: dict[str, str]
    report: CategoryReport
    comparison: PlanComparison | None = None
    goal_milestones: tuple[PlanGoalMilestone, ...] = ()


def _month_end(when: date) -> date:
    return date(when.year, when.month, monthrange(when.year, when.month)[1])


def _previous_month(when: date) -> date:
    if when.month == 1:
        return date(when.year - 1, 12, 1)
    return date(when.year, when.month - 1, 1)


def _bounds(db: DbSQLite, today: date) -> tuple[date, date]:
    dates: list[date] = []
    # The earliest transaction, asked of the database rather than by decoding every
    # transaction, which took seconds on a long book.
    first = db.first_transaction_date()
    if first is not None:
        dates.append(first)
    dates.extend(schedule.recurrence.start for schedule in db.iter_scheduled())
    for scenario in db.iter_scenarios():
        dates.extend(item.recurrence.start for item in scenario.effective_schedule_overrides)
        dates.extend(item.when for item in scenario.effective_one_offs)
    minimum = min(dates, default=date(today.year, 1, 1)).replace(day=1)
    anniversary_year = today.year + 150
    anniversary = date(
        anniversary_year,
        today.month,
        min(today.day, monthrange(anniversary_year, today.month)[1]),
    )
    maximum = anniversary.replace(day=1)
    if _month_end(maximum) > anniversary:
        maximum = _previous_month(maximum)
    return minimum, maximum


def _baseline(db: DbSQLite, start: date, end: date) -> Scenario:
    scenario = Scenario(
        name="Base scenario",
        start=start,
        years=max(1, end.year - start.year + 1),
    )
    stored = db.get_metadata(BASE_ASSUMPTIONS_KEY, None)
    if isinstance(stored, dict):
        scenario.assumptions = Assumptions.from_dict(stored)
    return scenario


@dataclass(frozen=True, slots=True)
class PlanBounds:
    """The months a Plan may show, each as its first day, as ``PlanQueryResult``
    reports them: from the first month with book data through the last month that
    ends before the 150th anniversary of today."""

    minimum: date
    maximum: date


def plan_bounds(db: DbSQLite, today: date | None = None) -> PlanBounds:
    """The range ``query_plan`` accepts, for controls to offer before calculating."""
    return PlanBounds(*_bounds(db, today or date.today()))


def query_plan(
    db: DbSQLite, request: PlanQuery, saved: object = None
) -> ServiceResult[PlanQueryResult]:
    """Validate selection state and calculate the primary and comparison reports.
    ``use_saved`` restores ``saved`` (a person's own view), else the
    book's."""
    today = request.today or date.today()
    minimum, maximum_month = _bounds(db, today)
    maximum = _month_end(maximum_month)
    defaults = plan_settings(db, date(today.year, 1, 1), date(today.year + 1, 12, 31), saved)
    if request.use_saved:
        start = defaults.start
        end = defaults.end
        period = defaults.period
        measure = defaults.measure
        scenario_handle = defaults.scenario
        compare_handle = defaults.compare
    else:
        start = request.start or max(date(today.year, 1, 1), minimum)
        end = request.end or min(date(today.year + 1, 12, 31), maximum)
        period = request.period or ReportingPeriod.MONTH
        measure = request.measure or PlanMeasure.PLANNED
        scenario_handle = request.scenario
        compare_handle = request.compare

    if request.use_saved:
        start = max(start, minimum)
        end = min(end, maximum)
        if end < start:
            end = _month_end(start)
        if too_many_periods(start, end, period):
            period = ReportingPeriod.MONTH

    errors: list[ServiceError] = []
    if start < minimum:
        errors.append(ServiceError("plan.start.before_book_data", ("start",)))
    if end < start:
        errors.append(ServiceError("plan.end.before_start", ("end", "start")))
    if end > maximum:
        errors.append(ServiceError("plan.end.after_maximum", ("end",)))
    if too_many_periods(start, end, period):
        errors.append(ServiceError("plan.period.too_many", ("period", "start", "end")))
    if errors:
        return ServiceResult.failure(*errors)

    saved_scenarios = tuple(db.iter_scenarios())
    choices = (
        ScenarioChoice(None, "Base scenario"),
        *(ScenarioChoice(item.handle, item.name) for item in saved_scenarios),
    )
    selected = next(
        (item for item in saved_scenarios if item.handle == scenario_handle),
        None,
    )
    if scenario_handle and selected is None and not request.use_saved:
        return ServiceResult.failure(ServiceError("plan.scenario.not_found", ("scenario",)))
    if selected is None:
        scenario_handle = None
        scenario = request.baseline or _baseline(db, start, end)
        scenario_choice = choices[0]
    else:
        scenario = selected
        scenario_choice = ScenarioChoice(selected.handle, selected.name)

    report = build_category_report(db, start, end, period=period, scenario=scenario, as_of=today)
    if (
        request.use_saved
        and compare_handle not in {None, BASE_SCENARIO}
        and not any(item.handle == compare_handle for item in saved_scenarios)
    ):
        compare_handle = None

    comparison = None
    if compare_handle is not None:
        if compare_handle == BASE_SCENARIO:
            compare_scenario = request.baseline or _baseline(db, start, end)
            compare_choice = choices[0]
        else:
            selected_compare = next(
                (item for item in saved_scenarios if item.handle == compare_handle),
                None,
            )
            if selected_compare is None:
                return ServiceResult.failure(
                    ServiceError("plan.comparison.not_found", ("compare",))
                )
            compare_scenario = selected_compare
            compare_choice = ScenarioChoice(selected_compare.handle, selected_compare.name)
        if compare_choice.handle == scenario_handle:
            return ServiceResult.failure(ServiceError("plan.comparison.same", ("compare",)))
        compare_report = build_category_report(
            db,
            start,
            end,
            period=period,
            scenario=compare_scenario,
            as_of=today,
        )
        comparison = PlanComparison(
            compare_choice,
            compare_scenario.assumption_sources(start),
            compare_report,
        )

    return ServiceResult.success(
        PlanQueryResult(
            start=start,
            end=end,
            minimum=minimum,
            maximum=maximum_month,
            period=period,
            measure=measure,
            scenario=scenario_choice,
            compare_handle=compare_handle,
            scenarios=choices,
            assumption_sources=scenario.assumption_sources(start),
            report=report,
            comparison=comparison,
            goal_milestones=plan_goal_milestones(db, scenario, start, end, today),
        )
    )


def plan_settings(
    db: DbSQLite, default_start: date, default_end: date, stored: object = None
) -> PlanSettings:
    """The Plan presentation last applied: a person's own ``stored`` one (their
    :meth:`PlanSettings.serialize`), else the one kept in the book, else the defaults."""
    if isinstance(stored, dict):
        return PlanSettings.from_stored(stored, default_start, default_end)
    return PlanSettings.load(db, default_start, default_end)


def save_plan_settings(
    db: DbSQLite,
    settings: PlanSettings,
    keep: Callable[[dict[str, object]], None] | None = None,
) -> ServiceResult[PlanSettings]:
    """Remember the Plan presentation GTK and the browser both restore: with ``keep``
    (a person's own preferences) or else in the book."""
    errors = []
    if settings.end < settings.start:
        errors.append(ServiceError("plan.end.before_start", ("end",)))
    elif too_many_periods(settings.start, settings.end, settings.period):
        errors.append(ServiceError("plan.period.too_many", ("period", "start", "end")))
    known = {item.handle for item in db.iter_scenarios()} | {BASE_SCENARIO}
    if settings.scenario is not None and settings.scenario not in known:
        errors.append(ServiceError("plan.scenario.not_found", ("scenario",)))
    if settings.compare is not None and settings.compare not in known:
        errors.append(ServiceError("plan.comparison.not_found", ("compare",)))
    if errors:
        return ServiceResult.failure(*errors)
    if keep is None:
        settings.save(db)
    else:
        keep(settings.serialize())
    return ServiceResult.success(settings)
