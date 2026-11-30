"""The Scheduled list's next date for each schedule (``schedule.next_dates``).

A schedule that posts shows its next occurrence still to enter or skip, so one
entered early (posted in advance, or entered from Enter Next) or skipped is behind
it, as the due review agrees. An estimate, which never posts, and a paused schedule
show their next date on the calendar.
"""

from __future__ import annotations

from datetime import date

from breadsched.gen.engine import schedule as schedule_engine
from breadsched.gen.lib import Money, PeriodType, Recurrence, ScheduledSplit, ScheduledTransaction

TODAY = date(2026, 11, 30)


def _salary(db, book, **settings) -> ScheduledTransaction:
    schedule = ScheduledTransaction(
        name="Salary",
        recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
        splits=[
            ScheduledSplit(book.checking, Money("3000")),
            ScheduledSplit(book.salary, Money("-3000")),
        ],
        advance_days=4,
        remind_days=4,
    )
    for name, value in settings.items():
        setattr(schedule, name, value)
    schedule.last_posted = date(2026, 11, 1)
    with db.transaction("Salary") as txn:
        db.add_scheduled(schedule, txn)
    return db.get_scheduled(schedule.handle)


def test_an_occurrence_posted_in_advance_is_behind_the_next_date(db, book):
    salary = _salary(db, book, auto_create=True)
    assert schedule_engine.next_dates(db, [salary], as_of=TODAY) == {
        salary.handle: date(2026, 12, 1)
    }
    # Posted four days ahead, as the schedule says: the next is January's.
    posted = schedule_engine.post_due(db, as_of=TODAY)
    assert [item.post_date for item in posted] == [date(2026, 12, 1)]
    salary = db.get_scheduled(salary.handle)
    assert schedule_engine.next_dates(db, [salary], as_of=TODAY) == {
        salary.handle: date(2027, 1, 1)
    }
    assert schedule_engine.review_occurrences(db, as_of=TODAY) == []


def test_an_estimate_and_a_paused_schedule_show_the_calendar(db, book):
    estimate = _salary(db, book, placeholder=True)
    paused = _salary(db, book, enabled=False)
    assert schedule_engine.next_dates(db, [estimate, paused], as_of=TODAY) == {
        estimate.handle: date(2026, 12, 1),
        paused.handle: date(2026, 12, 1),
    }
