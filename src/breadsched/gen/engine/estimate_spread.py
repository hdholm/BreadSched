"""An estimate spread over the Plan's periods, and what each period still expects.

An estimate says how much, not when: $300 every three months is spent on many days
of the three months. The Plan therefore shows it as equal shares, one for each period
from the one that holds its date to the last before the one that holds its next date.
A scheduled payment has one date and is never spread, and neither is an estimate that
moves money between accounts (saving, a loan payment) or one that repeats at least as
often as the periods do.

* :func:`spread_estimates` gives the **Planned** shares. They never change with what
  is spent, so Actual less Planned keeps its meaning.
* :func:`still_expected` gives what **Expected** adds to the actual activity: the rest
  of each estimate over the periods that are left. A period that spent more than its
  share leaves less for the others; what a finished period did not spend moves on to
  them; and an estimate spent in full expects no more.

Only the Plan reads this module. The Projection and the Plan's cash position keep each
estimate on its own date.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from ..db.sqlite import DbSQLite
from ..lib.account import Account, AccountClass
from ..lib.formula import FormulaError
from ..lib.money import Money, money_sum
from ..lib.recurrence import PeriodType, Recurrence
from ..lib.savings_goal import goal_handle
from ..lib.scenario import Scenario, ScenarioSchedule
from ..lib.scheduled import ScheduledTransaction
from .conversion import ReportingConverter
from .currency import commodity_fraction, reporting_currency_handle, reporting_fraction
from .periods import ReportingPeriod
from .plan_allocations import OccurrenceActual
from .planning import (
    EstimateShare,
    EventSource,
    PlannedEvent,
    PlannedSplit,
    occurrence_actuals,
    schedule_occurrence,
)

__all__ = ["EstimateWindow", "Spread", "spread_estimates", "still_expected"]

_CATEGORY = (AccountClass.INCOME, AccountClass.EXPENSE)

#: Days between the firings of a rule with an interval of one, at the most.
_RULE_DAYS = {
    PeriodType.DAY: 1,
    PeriodType.WEEK: 7,
    PeriodType.SEMI_MONTH: 17,
    PeriodType.MONTH: 31,
    PeriodType.NTH_WEEKDAY: 35,
    PeriodType.LAST_WEEKDAY: 35,
    PeriodType.YEAR: 366,
}
_RULE_MONTHS = {
    PeriodType.MONTH: 1,
    PeriodType.NTH_WEEKDAY: 1,
    PeriodType.LAST_WEEKDAY: 1,
    PeriodType.YEAR: 12,
}


@dataclass(frozen=True, slots=True)
class EstimateWindow:
    """One estimate's occurrence and the numbers of the periods it is spread over."""

    event: PlannedEvent
    #: The first day it covers: its date, before any weekend adjustment.
    begins: date
    first: int
    last: int

    @property
    def parts(self) -> int:
        return self.last - self.first + 1


@dataclass(frozen=True, slots=True)
class Spread:
    """The Plan's planned events by the period that shows them, and the estimates."""

    planned: list[tuple[int, PlannedEvent]] = field(default_factory=list)
    windows: list[EstimateWindow] = field(default_factory=list)
    #: The schedules, of the book or the scenario, that are this plan's estimates.
    estimates: frozenset[str] = frozenset()
    #: Occurrences the range does not show whose periods the shown windows reach, so
    #: that each period's spending is divided among all the estimates that cover it.
    unseen: list[EstimateWindow] = field(default_factory=list)


def _has_category(splits: Sequence[PlannedSplit], accounts: dict[str, Account]) -> bool:
    return any(
        (account := accounts.get(split.account)) is not None and account.account_class in _CATEGORY
        for split in splits
    )


def _repeats_less_often(rule: Recurrence, period: ReportingPeriod) -> bool:
    if rule.period is PeriodType.ONCE:
        return False
    months = _RULE_MONTHS.get(rule.period)
    if months is not None and period.months is not None:
        return months * rule.interval > period.months
    if rule.period is PeriodType.SEMI_MONTH and rule.interval > 1:
        return 31 * rule.interval > period.longest
    return _RULE_DAYS[rule.period] * rule.interval > period.longest


def _window_periods(rule: Recurrence, when: date, period: ReportingPeriod) -> tuple[date, int, int]:
    """Where an occurrence's window begins, and its first and last periods.

    The window runs to the period before the one its next date falls in, so each
    period belongs to one occurrence. A last occurrence runs as long as the others,
    or to the rule's end date when that comes first."""
    begins, following = rule.nominal_window(when)
    first = period.number(begins)
    if following is None:
        return begins, first, first
    last = period.number(following) - 1
    if rule.end is not None and rule.end < following:
        last = min(last, period.number(rule.end))
    return begins, first, max(first, last)


def _schedules(
    db: DbSQLite, scenario: Scenario | None
) -> dict[str, ScheduledTransaction | ScenarioSchedule]:
    """The estimates the plan counts, by handle: the scenario's in place of the book's."""
    overrides = scenario.effective_schedule_overrides if scenario is not None else []
    replaced = {item.source_schedule for item in overrides if item.source_schedule is not None}
    found: dict[str, ScheduledTransaction | ScenarioSchedule] = {
        item.handle: item
        for item in db.iter_scheduled()
        if item.placeholder and item.enabled and item.usable and item.handle not in replaced
    }
    found.update((item.handle, item) for item in overrides if item.placeholder and item.enabled)
    return found


def _balanced(
    whole: Sequence[PlannedSplit], legs: list[PlannedSplit], keep: set[int]
) -> tuple[PlannedSplit, ...]:
    """``legs`` with any rounding cent moved to a funding leg, when the whole balanced."""
    if money_sum(split.amount for split in whole):
        return tuple(legs)
    rest = money_sum(split.amount for split in legs)
    if rest:
        index = next((i for i in reversed(range(len(legs))) if i not in keep), len(legs) - 1)
        legs[index] = replace(legs[index], amount=legs[index].amount - rest)
    return tuple(legs)


def _parts(amount: Money, count: int, fraction: int) -> list[Money]:
    """``count`` equal amounts, whole in the currency, that add to exactly ``amount``."""
    parts = amount.allocate(count, fraction)
    parts[-1] = parts[-1] + (amount - money_sum(parts))
    return parts


def _positive(splits: Iterable[PlannedSplit]) -> Money:
    return money_sum(split.amount for split in splits if split.amount > 0)


def _purpose(splits: Sequence[PlannedSplit], accounts: dict[str, Account]) -> set[int]:
    """The legs that say what an event is for: those on income and expense accounts,
    else those on anything but spendable cash, else all of them."""
    known = [(index, accounts.get(split.account)) for index, split in enumerate(splits)]
    for chosen in (
        {i for i, item in known if item is not None and item.account_class in _CATEGORY},
        {i for i, item in known if item is not None and not item.is_spendable_cash},
    ):
        if chosen:
            return chosen
    return set(range(len(splits)))


def _visible(
    window: EstimateWindow, number: int, period: ReportingPeriod, start: date, end: date
) -> tuple[int, int]:
    """How much of a period's share the range shows, as a fraction: all of it, except
    in a first or last period the range cuts (by its months, or a week's days)."""
    first, last = max(period.start(number), window.begins), period.end(number)
    shown_first, shown_last = max(first, start), min(last, end)
    if shown_first > shown_last:
        return 0, 1
    if period.months is not None:
        month = ReportingPeriod.MONTH.number
        return (
            month(shown_last) - month(shown_first) + 1,
            month(last) - month(first) + 1,
        )
    return (shown_last - shown_first).days + 1, (last - first).days + 1


def _actual_part(event: PlannedEvent, first: date, last: date) -> PlannedEvent:
    """``event`` with only the actuals posted from ``first`` through ``last``."""
    if not event.actuals:
        return event
    kept = []
    splits: list[PlannedSplit] = []
    position = 0
    for item in event.actuals:
        count = len(item.transaction.splits)
        if first <= item.transaction.post_date <= last:
            kept.append(item)
            splits.extend(event.actual_splits[position : position + count])
        position += count
    return replace(
        event,
        actuals=tuple(kept),
        actual_transaction=kept[0].transaction.handle if kept else None,
        actual_date=kept[0].transaction.post_date if kept else None,
        actual_splits=tuple(splits),
        actual_amount=money_sum(item.amount for item in kept) if kept else None,
        actual_currency=event.actual_currency if kept else None,
    )


def spread_estimates(
    db: DbSQLite,
    scenario: Scenario | None,
    events: Sequence[PlannedEvent],
    start: date,
    end: date,
    period: ReportingPeriod,
    accounts: dict[str, Account],
    is_transfer: Callable[[tuple[PlannedSplit, ...]], bool],
    today: date,
) -> Spread:
    """``events`` (dated from ``start`` through ``end``) with each income or expense
    estimate as its equal shares, and those of an estimate dated before ``start``
    whose window reaches it. ``is_transfer`` says whether an event's legs move money
    between accounts, which is never spread."""
    schedules = _schedules(db, scenario)
    spread = Spread(estimates=frozenset(schedules))
    by_key = {event.key: event for event in events}
    placed: set[str] = set()
    occurrences = _Occurrences(db, scenario, period, today)

    for schedule in schedules.values():
        if not _repeats_less_often(schedule.recurrence, period):
            continue
        for key, when, begins, first, last in occurrences.dated(schedule, start, end):
            event = by_key.get(key)
            if first == last or (event is None and start <= when <= end):
                continue  # one period only, or left out by the plan itself
            seen = begins <= end and period.end(last) >= start
            if not seen and event is None:
                continue
            event = event or occurrences.event(schedule, when)
            if event is None:
                break
            if is_transfer(event.expected_splits) or not _has_category(
                event.expected_splits, accounts
            ):
                continue
            placed.add(key)
            if seen:
                window = EstimateWindow(event, begins, first, last)
                spread.windows.append(window)
                _place_shares(db, spread, window, period, start, end, accounts)

    offset = period.number(start)
    for event in events:
        if event.key in placed:
            continue
        number = period.number(event.planned_date)
        spread.planned.append((number - offset, event))
        if event.placeholder and event.source_handle in schedules:
            spread.windows.append(EstimateWindow(event, event.planned_date, number, number))

    lowest = min((offset, *(window.first for window in spread.windows)))
    highest = max((period.number(end), *(window.last for window in spread.windows)))
    known = placed | {window.event.key for window in spread.windows}
    for begin, finish in (
        (period.start(lowest), start - timedelta(days=1)),
        (end + timedelta(days=1), period.end(highest)),
    ):
        if finish < begin:
            continue
        for schedule in schedules.values():
            for key, when, begins, first, last in occurrences.dated(schedule, begin, finish):
                if key in known or start <= when <= end:
                    continue
                if last < lowest or first > highest:
                    continue
                event = occurrences.event(schedule, when)
                if event is None:
                    break
                known.add(key)
                if (
                    first != last
                    and not is_transfer(event.expected_splits)
                    and _has_category(event.expected_splits, accounts)
                    and _repeats_less_often(schedule.recurrence, period)
                ):
                    spread.unseen.append(EstimateWindow(event, begins, first, last))
                else:
                    number = period.number(when)
                    spread.unseen.append(EstimateWindow(event, when, number, number))
    return spread


class _Occurrences:
    """The dated occurrences of the plan's estimates, inside its range or not."""

    def __init__(
        self, db: DbSQLite, scenario: Scenario | None, period: ReportingPeriod, today: date
    ) -> None:
        self.db = db
        self.scenario = scenario
        self.period = period
        self.today = today
        self.reporting = reporting_currency_handle(db)
        self._linked: dict[str, list[OccurrenceActual]] | None = None

    def dated(
        self, schedule: ScheduledTransaction | ScenarioSchedule, start: date, end: date
    ) -> Iterator[tuple[str, date, date, int, int]]:
        """Each occurrence whose window may reach ``start`` through ``end``: its key and
        date, and its window (:func:`_window_periods`)."""
        rule = schedule.recurrence
        # Far enough back for a window that began before the range, and a week each
        # way for a weekend adjustment.
        months = 2 if rule.period is PeriodType.SEMI_MONTH else 1
        reach = _RULE_DAYS.get(rule.period, 0) * rule.interval * months + 8
        since = date.fromordinal(max(1, start.toordinal() - reach))
        for when in rule.occurrences(end + timedelta(days=7), since=since):
            if when in schedule.skipped:
                continue
            if isinstance(schedule, ScenarioSchedule):
                assert self.scenario is not None
                key = schedule.occurrence_key(self.scenario.handle, when)
            else:
                key = schedule.occurrence_key(when)
            yield (key, when, *_window_periods(rule, when, self.period))

    def event(
        self, schedule: ScheduledTransaction | ScenarioSchedule, when: date
    ) -> PlannedEvent | None:
        """The planned event, or None for a formula that cannot be read here, which
        plans nothing, as in the plan itself."""
        if self._linked is None:
            self._linked = occurrence_actuals(self.db)
        try:
            return schedule_occurrence(
                self.scenario, schedule, when, self._linked, self.reporting, self.today
            )
        except (FormulaError, ArithmeticError):
            return None


def _place_shares(
    db: DbSQLite,
    spread: Spread,
    window: EstimateWindow,
    period: ReportingPeriod,
    start: date,
    end: date,
    accounts: dict[str, Account],
) -> None:
    event, count = window.event, window.parts
    fraction = commodity_fraction(db, event.expected_currency)
    legs = [_parts(split.amount, count, fraction) for split in event.expected_splits]
    purpose = _purpose(event.expected_splits, accounts)
    offset = period.number(start)
    for number in range(max(window.first, offset), min(window.last, period.number(end)) + 1):
        shown, of = _visible(window, number, period, start, end)
        if not shown:
            continue
        part = number - window.first
        amounts = [leg[part] for leg in legs]
        if shown != of:
            amounts = [(amount * shown / of).quantize(fraction) for amount in amounts]
        splits = _balanced(
            event.expected_splits,
            [
                replace(split, amount=amount)
                for split, amount in zip(event.expected_splits, amounts, strict=True)
            ],
            purpose,
        )
        spread.planned.append(
            (
                number - offset,
                replace(
                    _actual_part(event, period.start(number), period.end(number)),
                    expected_splits=splits,
                    expected_amount=_positive(splits),
                    share=EstimateShare(
                        part + 1,
                        count,
                        event.expected_amount,
                        window.begins,
                        period.end(window.last),
                        period.adjective,
                        event.actual_transaction is not None,
                    ),
                ),
            )
        )


# --------------------------------------------------------------- still expected


@dataclass(slots=True)
class _Leg:
    """One estimate's amount for one account, and what each period spent of it."""

    window: EstimateWindow
    index: int
    amount: Money
    sign: int
    #: Spent on it: by period number, and outside its periods.
    spent: dict[int, Money] = field(default_factory=dict)
    outside: Money = field(default_factory=lambda: Money(0))

    def room(self, number: int) -> Money:
        """How much of its even share of a period is not yet counted as spent."""
        return self.amount * 1 / self.window.parts - self.spent.get(number, Money(0))

    def add(self, number: int, amount: Money) -> None:
        if self.window.first <= number <= self.window.last:
            self.spent[number] = self.spent.get(number, Money(0)) + amount
        else:
            self.outside = self.outside + amount


def _rest(leg: _Leg, now: int, fraction: int) -> dict[int, Money]:
    """What each unfinished period still expects of a leg: equal amounts for the
    periods left, except one that has already spent more, which expects no more."""
    left = leg.amount - leg.outside
    open_periods: dict[int, Money] = {}
    for number in range(leg.window.first, leg.window.last + 1):
        spent = leg.spent.get(number, Money(0))
        if number < now:
            left = left - spent
        else:
            open_periods[number] = spent
    while open_periods:
        share = left * 1 / len(open_periods)
        over = [number for number, spent in open_periods.items() if spent > share]
        if not over:
            shares = _parts(left, len(open_periods), fraction)
            return {
                number: max(share - spent, Money(0))
                for (number, spent), share in zip(open_periods.items(), shares, strict=True)
            }
        for number in over:
            left = left - open_periods.pop(number)
    return {}


class _Spending:
    """The actual amounts on the accounts estimates plan, by period."""

    def __init__(self, legs: Iterable[tuple[str, _Leg]], accounts: dict[str, Account]) -> None:
        self.accounts = accounts
        self.covering: dict[tuple[str, int], list[_Leg]] = defaultdict(list)
        for handle, leg in legs:
            for number in range(leg.window.first, leg.window.last + 1):
                self.covering[handle, number].append(leg)
        self.amounts: dict[tuple[str, int], Money] = defaultdict(lambda: Money(0))
        #: The same for the current period, by the account itself.
        self.current: dict[str, Money] = defaultdict(lambda: Money(0))
        self._owner: dict[tuple[str, int], str | None] = {}

    def owner(self, handle: str, number: int) -> str | None:
        """The account whose estimate an amount counts against: its own, or that of
        the nearest account above it that has one in the period."""
        key = (handle, number)
        if key not in self._owner:
            at: str | None = handle
            while at is not None and (at, number) not in self.covering:
                account = self.accounts.get(at)
                at = account.parent if account is not None else None
            self._owner[key] = at
        return self._owner[key]

    def add(self, handle: str, number: int, amount: Money, now: int) -> None:
        owner = self.owner(handle, number)
        if owner is not None:
            self.amounts[owner, number] = self.amounts[owner, number] + amount
        if number == now:
            self.current[handle] = self.current[handle] + amount

    def assign(self) -> None:
        """Count each period's spending against the estimates that cover it: the one
        with the fewest periods first, each up to its share of the period, and any
        excess against the one with the most."""
        for (handle, number), legs in self.covering.items():
            amount = self.amounts.get((handle, number))
            if not amount:
                continue
            legs = sorted(
                legs, key=lambda leg: (leg.window.parts, leg.window.begins, leg.window.event.key)
            )
            sign = legs[-1].sign
            legs = [leg for leg in legs if leg.sign == sign]
            amount = amount * sign
            for leg in legs[:-1]:
                taken = max(min(amount, leg.room(number)), Money(0))
                leg.add(number, taken)
                amount = amount - taken
            legs[-1].add(number, amount)


def _scaled(
    event: PlannedEvent,
    amounts: dict[int, Money],
    fraction: int,
) -> PlannedEvent | None:
    """``event`` with the legs in ``amounts`` set to them and the others in proportion."""
    splits = event.expected_splits
    whole = money_sum(abs(splits[index].amount) for index in amounts)
    rest = money_sum(abs(amount) for amount in amounts.values())
    if not whole or not rest:
        return None
    net_whole = money_sum(splits[index].amount for index in amounts)
    net_rest = money_sum(amounts.values())
    ratio = net_rest / net_whole if net_whole else rest / whole
    legs = [
        replace(
            split,
            amount=(
                amounts[index] if index in amounts else (split.amount * ratio).quantize(fraction)
            ),
        )
        for index, split in enumerate(splits)
    ]
    scaled = _balanced(splits, legs, set(amounts))
    return replace(event, expected_splits=scaled, expected_amount=_positive(scaled))


def _commitment_rest(
    event: PlannedEvent,
    accounts: dict[str, Account],
    spending: _Spending,
    today: date,
    fraction: int,
) -> PlannedEvent | None:
    """What is still expected of a dated event: all of it, less what was matched to it.

    One already due but not matched may well be in the ledger unmatched, so it counts
    only as far as its period's unmatched activity on the same accounts does not
    already cover it."""
    if event.closed:
        return None
    left = event.expected_amount
    if event.actual_transaction is not None:
        if event.source is not EventSource.SCHEDULED or event.variance is None:
            return None
        left = event.remaining_amount
    if left <= 0 or event.expected_amount <= 0:
        return None
    share = left / event.expected_amount
    amounts = {
        index: event.expected_splits[index].amount * share
        for index in _purpose(event.expected_splits, accounts)
    }
    if event.planned_date <= today:
        for index, amount in amounts.items():
            handle = event.expected_splits[index].account
            have = spending.current.get(handle, Money(0))
            if (have > 0) == (amount > 0) and have:
                covered = min(abs(have), abs(amount)) * (1 if amount > 0 else -1)
                spending.current[handle] = have - covered
                amounts[index] = amount - covered
    if share == 1 and all(
        amounts[index] == event.expected_splits[index].amount for index in amounts
    ):
        return event
    return _scaled(event, amounts, fraction)


def still_expected(
    db: DbSQLite,
    spread: Spread,
    actual: Iterable[tuple[date, Sequence[PlannedSplit]]],
    start: date,
    end: date,
    period: ReportingPeriod,
    accounts: dict[str, Account],
    converter: ReportingConverter,
    today: date,
) -> list[tuple[int, PlannedEvent]]:
    """What the plan still expects in each period of the range, as events that add to
    its actual activity. ``actual`` is the range's own activity (posting date and
    splits, in the reporting currency); activity outside it is read here when an
    estimate's window reaches beyond the range.

    All spending in an estimate's category counts against it, matched or not, except
    what is matched to a scheduled payment. A finished period expects nothing more.
    """
    now, offset, final = period.number(today), period.number(start), period.number(end)
    if final < now:
        return []
    fraction = reporting_fraction(db)
    estimates: list[tuple[PlannedEvent, EstimateWindow, dict[int, _Leg]]] = []
    all_legs: list[tuple[str, _Leg]] = []
    by_key: dict[str, dict[int, _Leg]] = {}
    # Quotes and activity used only to divide what was spent are not the report's own.
    outside = ReportingConverter(db, today)
    for shown_here, window in (
        *((True, window) for window in spread.windows),
        *((False, window) for window in spread.unseen),
    ):
        event = (converter if shown_here else outside).event(window.event)
        if event is None:
            continue
        legs: dict[int, _Leg] = {}
        for index in _purpose(event.expected_splits, accounts):
            split = event.expected_splits[index]
            if split.amount:
                sign = 1 if split.amount > 0 else -1
                legs[index] = _Leg(window, index, split.amount * sign, sign)
                all_legs.append((split.account, legs[index]))
        if shown_here:
            estimates.append((event, window, legs))
        by_key[event.key] = legs

    spending = _Spending(all_legs, accounts)
    lowest = min((max(now, offset), *(window.first for window in spread.windows)))
    highest = max((final, *(window.last for window in spread.windows)))
    first_day = min(period.start(lowest), start)
    last_day = max(period.end(highest), end)
    for when, splits in actual:
        for split in splits:
            spending.add(split.account, period.number(when), split.amount, now)
    for begin, finish in (
        (first_day, start - timedelta(days=1)),
        (end + timedelta(days=1), last_day),
    ):
        if finish < begin:
            continue
        for transaction in db.iter_transactions(start=begin, end=finish):
            factor = outside.factor(transaction.currency)
            if factor is None:
                continue
            for entry in transaction.splits:
                spending.add(
                    entry.account,
                    period.number(transaction.post_date),
                    entry.value * factor,
                    now,
                )
    _take_matched(db, spending, spread.estimates, by_key, first_day, last_day, period, outside, now)
    spending.assign()

    found: list[tuple[int, PlannedEvent]] = []
    for event, window, legs in estimates:
        if event.closed_early or not legs:
            continue
        rests = {index: _rest(leg, now, fraction) for index, leg in legs.items()}
        for number in range(max(window.first, now, offset), min(window.last, final) + 1):
            shown, of = _visible(window, number, period, start, end) if window.parts > 1 else (1, 1)
            amounts = {
                index: rest.get(number, Money(0)) * legs[index].sign
                for index, rest in rests.items()
            }
            if shown != of:
                amounts = {
                    index: (amount * shown / of).quantize(fraction)
                    for index, amount in amounts.items()
                }
            rest_event = _scaled(event, amounts, fraction)
            if rest_event is not None:
                found.append((number - offset, rest_event))
    estimated = {window.event.key for window in spread.windows}
    for index, original in spread.planned:
        if index + offset < now or original.key in estimated:
            continue
        converted = converter.event(original)
        if converted is None:
            continue
        rest_of = _commitment_rest(converted, accounts, spending, today, fraction)
        if rest_of is not None:
            found.append((index, rest_of))
    return found


def _take_matched(
    db: DbSQLite,
    spending: _Spending,
    estimates: frozenset[str],
    by_key: dict[str, dict[int, _Leg]],
    first_day: date,
    last_day: date,
    period: ReportingPeriod,
    converter: ReportingConverter,
    now: int,
) -> None:
    """Move matched amounts to what they were matched to: a scheduled payment, which no
    estimate counts, a savings goal, likewise, or one estimate, whichever period it was
    paid in."""
    payments = {item.handle for item in db.iter_scheduled() if not item.placeholder}
    goals = {goal.handle for goal in db.iter_savings_goals()}
    for key, parts in occurrence_actuals(db).items():
        legs = by_key.get(key)
        if legs is None:
            handle = key.split(":", 2)[1] if key.startswith("scheduled:") else ""
            # What a savings goal paid for is no estimate's spending either.
            if handle not in payments and handle not in estimates and goal_handle(key) not in goals:
                # A schedule since deleted, or one the scenario replaced: what was
                # spent still counts against the category's own estimate.
                continue
        for part in parts:
            when = part.transaction.post_date
            factor = converter.factor(part.transaction.currency)
            if factor is None:
                continue
            number = period.number(when)
            seen = first_day <= when <= last_day
            for account, value in part.allocated:
                amount = value * factor
                if seen:
                    spending.add(account, number, -amount, now)
                if legs is None:
                    continue
                owner = next(
                    (
                        leg
                        for leg in legs.values()
                        if _within(
                            account,
                            leg.window.event.expected_splits[leg.index].account,
                            spending.accounts,
                        )
                    ),
                    None,
                )
                if owner is not None:
                    owner.add(number, amount * owner.sign)


def _within(handle: str, ancestor: str, accounts: dict[str, Account]) -> bool:
    at: str | None = handle
    while at is not None:
        if at == ancestor:
            return True
        account = accounts.get(at)
        at = account.parent if account is not None else None
    return False
