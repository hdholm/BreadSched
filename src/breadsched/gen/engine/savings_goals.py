"""How much of each savings goal is set aside, and what that leaves spendable.

A goal is funded like a pending bill. Each income received from the goal's start
date sets aside a prorated share of what the goal still needs: the share is that
income over all income expected from then through the target date, so the whole
target is set aside by the target date. Extra money allocated to the goal is set
aside in full on its date, and the income after it spreads only the remaining gap.
Income that was scheduled but never arrived sets nothing aside, exactly as for
bills. With no income expected before the target date, time is the basis instead:
the gap is spread evenly by day.

Once the target date has passed, the whole target stays set aside (a milestone
spends nothing) until it is spent or the goal is closed, which releases the earmark.

**What the jar holds is what was saved less what was spent** (the payments matched to
the goal, ``goal_spending``). Spending does not start the saving over: what is still to
save is the target less what was ever saved. A payment larger than the jar takes the
rest from other money, which then need not be saved again.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction

from ..db.sqlite import DbSQLite
from ..lib.money import Money, money_sum
from ..lib.savings_goal import SavingsGoal
from ..lib.scheduled import ScheduledTransaction
from . import ledger
from .cash_flow import income_occurrences, income_schedules
from .chart_model import ChartModel
from .currency import reporting_fraction
from .goal_spending import GoalPayment, goal_payments

__all__ = ["GoalProgress", "goal_progress", "goals_chart", "goals_progress", "spendable_hold"]


@dataclass(frozen=True, slots=True)
class GoalProgress:
    """One goal's earmark on a date.

    ``set_aside`` is what the jar holds now: what was saved less what was spent.
    ``remaining`` is what is still to save, which spending never raises, so the two
    and what was spent (up to the target) add to the target.

    ``status`` is ``not started`` (before the start date), ``saving``, ``reached``
    (the whole target is set aside), ``spent`` (and paid out), or ``closed``. ``basis``
    names how income was prorated: ``income`` or ``time``.
    """

    goal: SavingsGoal
    as_of: date
    account_name: str
    target: Money
    allocated: Money
    from_income: Money
    set_aside: Money
    remaining: Money
    status: str
    basis: str
    liquid_account: bool
    account_balance: Money
    #: Spent from the goal: the payments matched to it, less refunds.
    spent: Money = field(default_factory=lambda: Money(0))
    #: The part of it paid before it was saved, from other money.
    advanced: Money = field(default_factory=lambda: Money(0))
    payments: int = 0

    @property
    def over(self) -> Money:
        """What was spent beyond the target."""
        return max(Money(0), self.spent - self.target)

    @property
    def months_left(self) -> int:
        """Calendar months from ``as_of`` to the target date, at least one."""
        due = self.goal.target_date
        return max(1, (due.year - self.as_of.year) * 12 + due.month - self.as_of.month)

    @property
    def monthly(self) -> Money | None:
        """What is left to save, spread evenly over the months left (``None`` when
        nothing is, or once the target date has come)."""
        if self.status not in {"saving", "not started"} or self.remaining <= 0:
            return None
        if self.as_of >= self.goal.target_date:
            return None
        return (self.remaining / self.months_left).quantize(100)


def _segment_share(
    db: DbSQLite,
    schedules: list[ScheduledTransaction],
    after: date,
    through: date,
    target: date,
    as_of: date,
) -> tuple[Fraction, str]:
    """Share of the gap funded in (after, through]: income received there over
    income expected in (after, target], or elapsed days when none is expected."""
    expected = Money(0)
    received = Money(0)
    for when, income in income_occurrences(db, schedules, after, target, as_of):
        expected = expected + income
        if when <= through and when <= as_of:
            received = received + income
    if expected > 0:
        return received / expected, "income"
    return Fraction((through - after).days, (target - after).days), "time"


def goal_progress(
    db: DbSQLite,
    goal: SavingsGoal,
    as_of: date,
    *,
    schedules: list[ScheduledTransaction] | None = None,
    payments: Sequence[GoalPayment] | None = None,
) -> GoalProgress:
    """Compute what ``goal`` has set aside on ``as_of``.

    ``payments`` (:func:`goal_spending.goal_payments`) and ``schedules`` may be shared
    by a caller asking about many goals or dates.
    """
    if payments is None:
        payments = goal_payments(db).get(goal.handle, ())
    paid = [item for item in payments if item.when <= as_of]
    account = db.get_account(goal.account)
    account_name = db.full_name(goal.account) if account is not None else goal.account
    liquid = account is not None and account.atype.is_cash_like and not account.placeholder
    balance = (
        ledger.balance_amount(db, goal.account, as_of=as_of).value
        if account is not None
        else Money(0)
    )
    target = goal.target_amount
    fraction = reporting_fraction(db)
    spent = max(Money(0), money_sum(item.amount for item in paid))

    if not goal.is_open(as_of):
        return GoalProgress(
            goal, as_of, account_name, target, Money(0), Money(0), Money(0), Money(0),
            "closed", "", liquid, balance, spent, Money(0), len(paid),
        )  # fmt: skip

    def result(saved: Money, advanced: Money, status: str, basis: str) -> GoalProgress:
        saved = min(target, saved).quantize(fraction)
        advanced = min(advanced, saved)
        allocated = min(goal.allocated(as_of), saved - advanced)
        if spent >= target:
            status = "spent"
        elif status == "saving" and saved >= target:
            status = "reached"
        return GoalProgress(
            goal,
            as_of,
            account_name,
            target,
            allocated,
            (saved - allocated - advanced).quantize(fraction),
            max(Money(0), saved - spent),
            target - saved,
            status,
            basis,
            liquid,
            balance,
            spent,
            advanced,
            len(paid),
        )

    # What changes the saving besides income: extra money, set aside before its day's
    # income, and payments, made after it.
    changes: list[tuple[date, int, Money]] = [
        (item.allocated_on - timedelta(days=1), 1, item.amount)
        for item in goal.allocations
        if item.allocated_on <= as_of
    ]
    changes += [(item.when, 0, item.amount) for item in paid]
    past_target = as_of >= goal.target_date
    if not past_target and as_of >= goal.start_date:
        if schedules is None:
            schedules = income_schedules(db, as_of)
        changes.append((as_of, 2, Money(0)))
    saved = advanced = paid_out = Money(0)
    cursor = goal.start_date - timedelta(days=1)
    last_saving = goal.target_date - timedelta(days=1)
    basis = "income"
    for through, kind, amount in sorted(changes, key=lambda item: item[:2]):
        # Income before the change spreads the gap as it stood then.
        through = min(through, last_saving)
        if through > cursor:
            gap = target - saved
            if gap > 0 and (not past_target or paid):
                if schedules is None:
                    schedules = income_schedules(db, as_of)
                share, basis = _segment_share(
                    db, schedules, cursor, through, goal.target_date, as_of
                )
                saved = saved + gap * share
            cursor = through
        if kind == 1:
            saved = saved + amount
        elif kind == 0:
            # Paid before it was saved: the rest came from elsewhere, and need not be
            # saved again.
            paid_out = paid_out + amount
            short = min(target, paid_out) - saved
            if short > 0:
                saved = saved + short
                advanced = advanced + short
    if as_of < goal.start_date:
        return result(saved, advanced, "not started", "")
    if past_target:
        # A milestone keeps its whole target set aside once the date has passed.
        return result(target, advanced, "saving", "")
    return result(saved, advanced, "saving", basis)


def goals_progress(
    db: DbSQLite, as_of: date, goals: Iterable[SavingsGoal] | None = None
) -> list[GoalProgress]:
    """Every goal's progress, sharing one scan for income schedules."""
    schedules = income_schedules(db, as_of)
    payments = goal_payments(db)
    chosen = db.iter_savings_goals() if goals is None else goals
    return [
        goal_progress(db, goal, as_of, schedules=schedules, payments=payments.get(goal.handle, ()))
        for goal in chosen
    ]


def spendable_hold(progress: Iterable[GoalProgress]) -> Money:
    """What goal earmarks take out of spendable cash.

    Money set aside in a cash account is part of the liquid balance, so all of it
    is held. Money for a goal kept in a non-cash account (a brokerage or other
    asset) is only held from spendable cash where that account's balance does not
    already cover it: the part still to be moved there.
    """
    held = Money(0)
    uncovered: dict[str, tuple[Money, Money]] = {}
    for item in progress:
        if item.set_aside <= 0:
            continue
        if item.liquid_account:
            held = held + item.set_aside
            continue
        total, balance = uncovered.get(item.goal.account, (Money(0), item.account_balance))
        uncovered[item.goal.account] = (total + item.set_aside, balance)
    for total, balance in uncovered.values():
        covered = max(Money(0), min(total, balance))
        held = held + (total - covered)
    return held


def goals_chart(progress: Iterable[GoalProgress], currency: str = "") -> ChartModel:
    """Each open goal's progress toward its target by its target date.

    One column per goal, labelled with its target month: what is set aside (slot 1)
    below what is still to save (slot 2) and, once any goal has been spent from, what
    was spent (slot 3). They are the goal's own values and sum exactly to its target
    (the chart's ``totals``). Its note is what it still needs each month. Closed goals
    are left out.
    """
    from .chart_model import STACKED, ChartSeries

    shown = [item for item in progress if item.status != "closed"]
    for item in shown:
        if item.set_aside + item.remaining + min(item.spent, item.target) != item.target:
            raise AssertionError("a goal's set-aside, remaining, and spent miss its target")
    spent = tuple(min(item.spent, item.target) for item in shown)
    return ChartModel(
        "goals",
        "Savings goals: set aside toward each target",
        STACKED,
        tuple(f"{item.goal.name} ({item.goal.target_date:%b %Y})" for item in shown),
        (
            ChartSeries("set_aside", "In the jar", tuple(item.set_aside for item in shown), 1),
            ChartSeries("remaining", "Still to save", tuple(item.remaining for item in shown), 2),
            *((ChartSeries("spent", "Spent", spent, 3),) if any(spent) else ()),
        ),
        currency,
        totals=tuple(item.target for item in shown),
        notes=tuple(
            f"Needs {item.monthly.format()} a month until then" if item.monthly is not None else ""
            for item in shown
        ),
    )
