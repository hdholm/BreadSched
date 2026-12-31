"""Wording for savings goals, the Plan, Projection notes, and cash runway."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from ..gen.lib.money import Money
from .benefits import reimbursement_outlook_text

if TYPE_CHECKING:
    from ..gen.engine.category_report import CategoryActivity
    from ..gen.engine.goal_projection import GoalMilestone
    from ..gen.engine.projection_result import CashRunway, Projection, ShortfallCover
    from ..gen.engine.savings_goals import GoalProgress
    from ..gen.lib.scenario import GoalOverride
    from ..gen.lib.shortfall import ShortfallRule
    from ..gen.services.plan import PlanGoalMilestone


def goal_status_text(progress: GoalProgress) -> str:
    """One goal's status in the words every interface shows."""
    if progress.over:
        paid = f"; spent {progress.spent.format()}, {progress.over.format()} over the target"
    else:
        paid = f"; {progress.spent.format()} spent" if progress.spent else ""
    if progress.status == "closed":
        closed = progress.goal.closed_on
        return (f"closed {closed.isoformat()}" if closed is not None else "closed") + paid
    if progress.status == "spent":
        return f"done{paid}; close it when nothing more is due"
    return _saving_text(progress) + paid


def _saving_text(progress: GoalProgress) -> str:
    if progress.status == "not started":
        return f"starts {progress.goal.start_date.isoformat()}"
    if progress.status == "reached":
        return "jar full"
    if progress.basis == "time":
        return "saving (spread by day: no income scheduled)"
    return "saving"


def goal_override_text(scenario_name: str, override: GoalOverride) -> str:
    """How one scenario changes a pinned goal."""
    if override.excluded:
        return f"{scenario_name}: left out"
    parts = [
        f"target {override.target_amount.format()}" if override.target_amount else "",
        f"by {override.target_date.isoformat()}" if override.target_date else "",
        f"bought on {override.purchase_on.isoformat()}" if override.purchase_on else "",
    ]
    return f"{scenario_name}: " + ", ".join(part for part in parts if part)


def projection_goal_notes(result: Projection) -> list[str]:
    """What savings goals set aside in a projection, in the words every interface shows."""
    notes: list[str] = []
    shortfall = result.first_goal_shortfall()
    if shortfall is not None:
        notes.append(
            f"Cash no longer covers what savings goals set aside in {shortfall.label} "
            f"({shortfall.cash_after_goals.format(parens_negative=True)} after goals)."
        )
    notes.extend(f"Goal {goal_milestone_text(item)}." for item in result.goal_milestones)
    return notes


def runway_lines(runway: CashRunway) -> list[str]:
    """How long cash lasts in one projection, in the words every interface shows."""
    cover = runway.cover
    money = "Cash" if cover is None or not cover.needed else "Money"
    if runway.first_shortfall is None:
        lines = [f"{money} lasts the whole projection ({runway.months} months)."]
    else:
        lines = [
            f"{money} runs out in {runway.first_shortfall:%b %Y}, after "
            f"{runway.months_covered} month{'' if runway.months_covered == 1 else 's'}."
        ]
    if cover is not None:
        lines.extend(shortfall_cover_lines(cover))
    if runway.lowest_month is not None:
        lines.append(
            f"Lowest cash: {runway.lowest_cash.format(parens_negative=True)} in "
            f"{runway.lowest_month:%b %Y}."
        )
    # The first month cash stops covering goal money is a savings-goal note.
    lines.extend(f"{name} runs out in {when:%b %Y}." for name, when in runway.depletions)
    return lines


def shortfall_cover_lines(cover: ShortfallCover) -> list[str]:
    """What the projection did about months short of cash, and what to check first."""
    if not cover.needed:
        return []
    lines = []
    if cover.paused_from is not None:
        lines.append(
            f"Contributions from cash pause from {cover.paused_from:%b %Y}, in each month "
            "that would otherwise end short."
        )
    if cover.sales_from is not None:
        tax = f", {cover.tax.format()} of it for tax" if cover.tax else ""
        lines.append(
            f"Investments start covering bills in {cover.sales_from:%b %Y}: "
            f"{cover.sold.format()} sold in all{tax}."
        )
        if cover.untaxed:
            lines.append(
                "Tax on some of those sales is not included: its rate is 0%. Set it under "
                "When cash runs short."
            )
    if cover.unfunded_from is not None:
        lines.append(
            f"From {cover.unfunded_from:%b %Y}, Unfunded is what nothing covers; it grows at "
            "the borrowing rate and lowers net worth."
        )
        if cover.retirement_held:
            lines.append(
                f"Retirement accounts held {cover.retirement_held.format()} then, but are not "
                "used before the date you set for them."
            )
    if cover.largest_payments:
        paid = ", ".join(f"{name} {amount.format()}" for name, amount in cover.largest_payments)
        lines.append(
            f"The first short month's largest payments: {paid}. If that is sooner than you "
            "expect, look for income that is not scheduled or a bill counted twice."
        )
    return lines


def shortfall_rule_text(rule: ShortfallRule) -> str:
    """The scenario's choices for a month short of cash, in one sentence or two."""
    if not rule.enabled:
        return "When cash runs short: nothing is done, and cash goes below zero."
    retirement = f"from {rule.retirement_from.isoformat()}" if rule.retirement_from else "never"
    return (
        "When cash runs short: pause contributions from cash, then sell investments to keep "
        f"{rule.minimum_cash.format()} in cash. Tax on sales: {rule.investment_tax:.2%} taxable, "
        f"{rule.retirement_tax:.2%} retirement. Retirement accounts used: {retirement}. "
        f"Borrowing rate on what is unfunded: {rule.borrowing_rate:.2%}."
    )


def runway_comparison_text(
    primary: str, primary_runway: CashRunway, other: str, other_runway: CashRunway
) -> str:
    """Which of two scenarios' cash lasts longer, and by how much."""

    def lasts(name: str, runway: CashRunway) -> str:
        what = "money" if runway.cover is not None and runway.cover.needed else "cash"
        if runway.first_shortfall is None:
            return f"{name}: {what} lasts the whole {runway.months} months"
        return (
            f"{name}: {what} runs out in {runway.first_shortfall:%b %Y} "
            f"({runway.months_covered} months)"
        )

    gap = other_runway.months_covered - primary_runway.months_covered
    if gap == 0:
        verdict = "the same runway"
    else:
        longer = other if gap > 0 else primary
        months = abs(gap)
        verdict = f"{longer} lasts {months} month{'' if months == 1 else 's'} longer"
    return f"{lasts(primary, primary_runway)}; {lasts(other, other_runway)}; {verdict}."


def projection_notes(result: Projection) -> list[str]:
    """Runway, goal, and expected-reimbursement notes every interface shows."""
    return [
        *runway_lines(result.runway()),
        *projection_goal_notes(result),
        *(reimbursement_outlook_text(item) for item in result.reimbursements),
    ]


def plan_goal_text(milestone: PlanGoalMilestone) -> str:
    """A goal reaching its target date within the Plan range."""
    changed = " (changed in this scenario)" if milestone.overridden else ""
    spent = f"{milestone.spent.format()} spent, " if milestone.spent else ""
    return (
        f"{milestone.goal.name}: {milestone.target.format()} by "
        f"{milestone.target_date.isoformat()}{changed}; {milestone.set_aside.format()} set "
        f"aside so far, {spent}{milestone.remaining.format()} to go. Contributions are transfers, "
        "not expenses."
    )


#: What a Plan says about estimates, beside its table and in print.
PLAN_SPREAD_NOTE = (
    "An income or expense estimate is spread evenly over the periods it covers; a scheduled "
    "payment stays on its date. Expected is what was spent so far plus what the plan still "
    "expects. The opening, ending, and lowest cash, the projected change, and the figures "
    "through the as-of date count each estimate whole on its own date."
)

#: Heading for the Plan's reimbursable-expense notes in every interface.
PLAN_REIMBURSABLE_HEADING = "Reimbursable expenses: gross and net cost"


def plan_reimbursable_text(row: CategoryActivity) -> str:
    """An expense category's gross cost beside its net household cost in the range.

    The category's actual figure is already the net household cost; the
    reimbursable amount is what was reimbursed or is still expected back, less
    write-offs. A negative amount is a write-off of a reimbursement expected in an
    earlier period, which raises this range's net cost without new spending.
    """
    gross = sum(row.gross, start=Money(0))
    net = gross - row.reimbursable_total
    back = row.reimbursable_total
    if back < 0:
        return (
            f"{row.full_name}: net household cost {net.format()} includes "
            f"{(-back).format()} written off from an earlier reimbursable expense; gross "
            f"cost {gross.format()}."
        )
    return (
        f"{row.full_name}: gross cost {gross.format()}, {back.format()} reimbursed or "
        f"expected back, net household cost {net.format()}."
    )


def plan_detail_cost_text(gross: Money, reimbursable: Money, net: Money) -> str:
    """A Plan cell's gross and net cost when reimbursements changed it."""
    return (
        f"Gross cost {gross.format(parens_negative=True)}; reimbursed or expected back "
        f"{reimbursable.format(parens_negative=True)}; the Actual figure is the net "
        f"household cost, {net.format(parens_negative=True)}."
    )


def goal_milestone_text(milestone: GoalMilestone) -> str:
    """A goal's target date in one projection, in the words every interface shows."""
    text = _goal_milestone_verdict(milestone)
    if milestone.purchase_on is not None:
        text += (
            f"; this scenario buys it on {milestone.purchase_on.isoformat()} into "
            f"{milestone.purchase_account_name}"
        )
    return text


def _goal_milestone_verdict(milestone: GoalMilestone) -> str:
    goal = milestone.goal
    changed = " (changed in this scenario)" if milestone.overridden else ""
    head = (
        f"{goal.name}: {milestone.target.format()} by {milestone.target_date.isoformat()}{changed}"
    )
    if milestone.month_index is None:
        return f"{head}; the target date is outside this projection"
    if milestone.covered is None:
        return (
            f"{head}; held in {milestone.account_name or 'a non-cash account'}, which this "
            "projection does not project, so it is not compared"
        )
    verdict = "covers" if milestone.covered else "does not cover"
    if not milestone.cash_account:
        assert milestone.account_close is not None and milestone.account_held is not None
        return (
            f"{head}; {milestone.account_name} is projected at "
            f"{milestone.account_close.format(parens_negative=True)}, which {verdict} the "
            f"{milestone.account_held.format()} set aside there for goals then"
        )
    assert milestone.cash_close is not None and milestone.goals_held is not None
    return (
        f"{head}; projected cash of {milestone.cash_close.format(parens_negative=True)} "
        f"{verdict} the {milestone.goals_held.format()} set aside for goals then"
    )


#: The heading of Review's group for actuals with no income or expense leg.
UNCATEGORIZED_REVIEW_GROUP = "No category"


def review_groups[Pending](actuals: Sequence[Pending]) -> list[tuple[str, list[Pending]]]:
    """Review's pending actuals grouped by category.

    Each actual goes under its first category (``PendingActual.categories``), so a
    month's grocery purchases are worked through together. Groups are in name
    order with the uncategorized last; each keeps the queue's oldest-first order.
    """
    groups: dict[str, list[Pending]] = {}
    for actual in actuals:
        categories = getattr(actual, "categories", ()) or ()
        groups.setdefault(categories[0] if categories else UNCATEGORIZED_REVIEW_GROUP, []).append(
            actual
        )
    return sorted(
        groups.items(),
        key=lambda item: (item[0] == UNCATEGORIZED_REVIEW_GROUP, item[0].casefold()),
    )
