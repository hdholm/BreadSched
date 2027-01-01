"""A schedule's changes by time: current, future, and earlier.

The schedule editors show the *current* transaction (the ``from`` version the next
occurrence to enter takes, else the template) in their main form, the changes yet
to come under **Future changes**, and the ones already entered folded away under
**Earlier**. Everything stays stored: the plan uses earlier changes for the dates
they covered.

An edit to the current transaction that was already in force for an entered
occurrence becomes a new version from the next occurrence, so the entered dates keep
their record. A save that still redefines entered occurrences (an earlier change
edited, re-dated, or removed) is refused until the editor confirms it: it rewrites
the plan's figures for those dates, not the transactions entered for them.

``test_gui`` and ``test_web`` hold the desktop and browser editors to this.
"""

from __future__ import annotations

from datetime import date

import pytest

from breadsched.api.schedule_codec import fixed_request_from_json, fixed_request_json
from breadsched.gen.lib import (
    Amount,
    Money,
    PeriodType,
    Recurrence,
    ScheduledSplit,
    ScheduledTransaction,
    ScheduledVersion,
)
from breadsched.gen.lib.commodity import DEFAULT_CURRENCY_HANDLE
from breadsched.gen.lib.schedule_versions import (
    change_timeline,
    entered_dates_changed,
    place_current,
)
from breadsched.gen.services import (
    FixedScheduleInput,
    FormulaScheduleInput,
    SaveFixedSchedule,
    ShownCurrent,
    TransactionSplitInput,
    save_fixed_schedule,
    save_formula_schedule,
)

TODAY = date(2026, 7, 15)


def _legs(book, amount: str) -> list[ScheduledSplit]:
    return [
        ScheduledSplit(book.rent, Money(amount)),
        ScheduledSplit(book.checking, Money(f"-{amount}")),
    ]


def _version(kind, book, amount, **when) -> ScheduledVersion:
    return ScheduledVersion(kind, _legs(book, amount), **when)


def _bill(book, *, last_posted=date(2026, 6, 1), placeholder=False) -> ScheduledTransaction:
    """$100 on the first of each month from January 2026, entered through June."""
    bill = ScheduledTransaction(
        name="Bill",
        recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
        splits=_legs(book, "100"),
    )
    bill.placeholder = placeholder
    bill.last_posted = None if placeholder else last_posted
    return bill


def _stored(db, schedule: ScheduledTransaction) -> ScheduledTransaction:
    with db.transaction("Add bill") as txn:
        db.add_scheduled(schedule, txn)
    found = db.get_scheduled(schedule.handle)
    assert found is not None
    return found


def _ledger(book, amount: str) -> tuple[TransactionSplitInput, ...]:
    return (
        TransactionSplitInput(book.rent, Amount(Money(amount), DEFAULT_CURRENCY_HANDLE)),
        TransactionSplitInput(book.checking, Amount(-Money(amount), DEFAULT_CURRENCY_HANDLE)),
    )


def _save(db, stored, book, amount, *, versions, current, confirm=False, skipped=()):
    return save_fixed_schedule(
        db,
        SaveFixedSchedule(
            FixedScheduleInput(
                name=stored.name,
                recurrence=stored.recurrence,
                ledger_splits=_ledger(book, amount),
                versions=tuple(versions),
                skipped=tuple(skipped),
                current=current,
                confirm_entered=confirm,
            ),
            existing_handle=stored.handle,
            source=stored,
        ),
    )


def _amounts(schedule, *months) -> list[Money]:
    return [schedule.legs_at(date(2026, month, 1))[0].value for month in months]


class TestTimeline:
    def test_changes_are_sorted_around_the_next_occurrence_to_enter(self, book):
        """Entered through June, July 1st is next: a version from April is current,
        the template and the version from February before it are earlier, and so is
        the one-off in May; the version from September, December's, and the one-off
        on July 1st itself are future changes."""
        bill = _bill(book)
        february = _version("from", book, "110", start=date(2026, 2, 1))
        april = _version("from", book, "120", start=date(2026, 4, 1))
        september = _version("from", book, "130", start=date(2026, 9, 1))
        may_once = _version("once", book, "300", start=date(2026, 5, 1))
        july_once = _version("once", book, "400", start=date(2026, 7, 1))
        december = _version("month", book, "150", month=12)
        bill.versions = [february, april, september, may_once, july_once, december]
        bill.skipped = [date(2026, 3, 1), date(2026, 8, 1)]

        timeline = change_timeline(bill, TODAY)

        assert timeline.following == date(2026, 7, 1)
        assert timeline.current == april
        assert list(timeline.earlier) == [february, may_once]
        assert list(timeline.future) == [september, december, july_once]
        assert timeline.earlier_skips == (date(2026, 3, 1),)
        assert timeline.future_skips == (date(2026, 8, 1),)
        # The template was last in force the day before February's version.
        assert timeline.template_until == date(2026, 1, 31)

    def test_a_version_starting_on_the_next_occurrence_is_current(self, book):
        bill = _bill(book)
        july = _version("from", book, "120", start=date(2026, 7, 1))
        bill.versions = [july]
        timeline = change_timeline(bill, TODAY)
        assert timeline.current == july
        assert timeline.earlier == ()

    def test_a_one_off_on_the_next_occurrence_is_never_current(self, book):
        bill = _bill(book)
        july_once = _version("once", book, "400", start=date(2026, 7, 1))
        bill.versions = [july_once]
        timeline = change_timeline(bill, TODAY)
        assert timeline.current is None
        assert timeline.future == (july_once,)
        assert timeline.template_until is None

    def test_an_estimate_is_divided_by_today(self, book):
        """An estimate is never entered: what is before today is earlier."""
        estimate = _bill(book, placeholder=True)
        june = _version("from", book, "120", start=date(2026, 6, 1))
        estimate.versions = [june, _version("once", book, "300", start=date(2026, 7, 1))]
        timeline = change_timeline(estimate, TODAY)
        assert timeline.since == TODAY
        assert timeline.following == date(2026, 8, 1)
        assert timeline.current == june
        assert [item.start for item in timeline.earlier] == [date(2026, 7, 1)]

    def test_a_fixed_form_cannot_show_a_formula_version(self, book):
        """A raise typed as ``base * 1.03`` stays among the future changes of an
        editor whose main form takes amounts; that form shows the template."""
        bill = _bill(book)
        raise_ = ScheduledVersion(
            "from",
            [
                ScheduledSplit(book.rent, formula="base * 1.03"),
                ScheduledSplit(book.checking, formula="base * 1.03", direction=-1),
            ],
            start=date(2026, 3, 1),
        )
        bill.versions = [raise_]
        assert change_timeline(bill, TODAY).current == raise_
        fixed = change_timeline(bill, TODAY, fixed=True)
        assert fixed.current is None and fixed.future == (raise_,)
        assert not fixed.places_edits


class TestPlacingTheCurrentEdit:
    def test_an_entered_template_keeps_its_record(self, book):
        bill = _bill(book)
        template, versions = place_current(
            bill, None, date(2026, 7, 1), _legs(book, "125"), None, []
        )
        assert [leg.amount for leg in template] == [Money("100"), Money("-100")]
        assert [(item.kind.value, item.start) for item in versions] == [("from", date(2026, 7, 1))]
        assert [leg.amount for leg in versions[0].splits] == [Money("125"), Money("-125")]

    def test_a_template_never_entered_is_changed_in_place(self, book):
        bill = _bill(book, last_posted=None)
        template, versions = place_current(
            bill, None, date(2026, 1, 1), _legs(book, "125"), None, []
        )
        assert template[0].amount == Money("125") and versions == []

    def test_a_current_version_not_yet_entered_is_changed_in_place(self, book):
        bill = _bill(book)
        july = _version("from", book, "120", start=date(2026, 7, 1))
        bill.versions = [july]
        template, versions = place_current(
            bill, july, date(2026, 7, 1), _legs(book, "125"), None, []
        )
        assert template == bill.splits
        assert [(item.start, item.splits[0].amount) for item in versions] == [
            (date(2026, 7, 1), Money("125"))
        ]

    def test_an_unchanged_current_transaction_stays(self, book):
        bill = _bill(book)
        template, versions = place_current(
            bill, None, date(2026, 7, 1), _legs(book, "100"), None, []
        )
        assert template == bill.splits and versions == []


class TestEnteredDates:
    def test_a_change_to_entered_occurrences_names_them(self, book):
        bill = _bill(book)
        edited = ScheduledTransaction.from_dict(bill.serialize())
        edited.versions = [_version("from", book, "120", start=date(2026, 5, 1))]
        assert entered_dates_changed(bill, edited) == (date(2026, 5, 1), date(2026, 6, 1))

    def test_a_change_from_the_next_occurrence_changes_none(self, book):
        bill = _bill(book)
        edited = ScheduledTransaction.from_dict(bill.serialize())
        edited.versions = [_version("from", book, "120", start=date(2026, 7, 1))]
        edited.skipped = [date(2026, 8, 1)]
        assert entered_dates_changed(bill, edited) == ()

    def test_a_template_a_version_replaced_is_not_in_force_on_later_dates(self, book):
        bill = _bill(book)
        bill.versions = [_version("from", book, "120", start=date(2026, 3, 1))]
        edited = ScheduledTransaction.from_dict(bill.serialize())
        edited.splits = _legs(book, "90")
        assert entered_dates_changed(bill, edited) == (date(2026, 1, 1), date(2026, 2, 1))

    def test_an_earlier_skip_removed_is_a_change(self, book):
        bill = _bill(book)
        bill.skipped = [date(2026, 3, 1)]
        edited = ScheduledTransaction.from_dict(bill.serialize())
        edited.skipped = []
        assert entered_dates_changed(bill, edited) == (date(2026, 3, 1),)

    def test_an_estimate_has_nothing_entered(self, book):
        estimate = _bill(book, placeholder=True)
        edited = ScheduledTransaction.from_dict(estimate.serialize())
        edited.splits = _legs(book, "90")
        assert entered_dates_changed(estimate, edited) == ()


class TestSaving:
    def test_editing_the_entered_template_adds_a_version_from_the_next_occurrence(self, db, book):
        stored = _stored(db, _bill(book))
        saved = _save(db, stored, book, "125", versions=(), current=ShownCurrent())
        assert saved.ok, saved.errors
        found = db.get_scheduled(stored.handle)
        assert [leg.amount for leg in found.splits] == [Money("100"), Money("-100")]
        assert [item.label() for item in found.versions] == ["from 2026-07-01"]
        # The plan keeps January to June at 100; July on is 125.
        assert _amounts(found, 1, 6, 7, 12) == [
            Money("100"),
            Money("100"),
            Money("125"),
            Money("125"),
        ]

    def test_editing_a_version_current_since_before_adds_another(self, db, book):
        bill = _bill(book)
        april = _version("from", book, "120", start=date(2026, 4, 1))
        bill.versions = [april]
        stored = _stored(db, bill)
        saved = _save(
            db, stored, book, "130", versions=(), current=ShownCurrent(start=date(2026, 4, 1))
        )
        assert saved.ok, saved.errors
        found = db.get_scheduled(stored.handle)
        assert [item.label() for item in found.versions] == ["from 2026-04-01", "from 2026-07-01"]
        assert _amounts(found, 3, 5, 7) == [Money("100"), Money("120"), Money("130")]

    def test_an_edited_earlier_template_is_saved(self, db, book):
        """With a version current, the template is among the earlier changes: an
        edit there is saved once confirmed, and the current version stays."""
        bill = _bill(book)
        bill.versions = [_version("from", book, "120", start=date(2026, 4, 1))]
        stored = _stored(db, bill)
        current = ShownCurrent(start=date(2026, 4, 1), template=tuple(_legs(book, "90")))
        refused = _save(db, stored, book, "120", versions=(), current=current)
        assert [error.code for error in refused.errors] == ["schedule.entered.unconfirmed"]
        assert dict(refused.errors[0].details) == {
            "count": "3",
            "first": "2026-01-01",
            "last": "2026-03-01",
        }
        assert db.get_scheduled(stored.handle).serialize() == stored.serialize()

        saved = _save(db, stored, book, "120", versions=(), current=current, confirm=True)
        assert saved.ok, saved.errors
        found = db.get_scheduled(stored.handle)
        assert _amounts(found, 1, 4, 7) == [Money("90"), Money("120"), Money("120")]

    def test_an_earlier_version_redated_into_the_future_asks_first(self, db, book):
        """A one-off in May, already entered, moved to September: the plan's May
        changes back to the usual amount, so the save asks first."""
        bill = _bill(book)
        bill.versions = [_version("once", book, "300", start=date(2026, 5, 1))]
        stored = _stored(db, bill)
        moved = [_version("once", book, "300", start=date(2026, 9, 1))]
        refused = _save(db, stored, book, "100", versions=moved, current=ShownCurrent())
        assert [error.code for error in refused.errors] == ["schedule.entered.unconfirmed"]
        assert dict(refused.errors[0].details)["first"] == "2026-05-01"
        assert db.get_scheduled(stored.handle).serialize() == stored.serialize()
        saved = _save(db, stored, book, "100", versions=moved, current=ShownCurrent(), confirm=True)
        assert saved.ok, saved.errors
        found = db.get_scheduled(stored.handle)
        assert _amounts(found, 5, 9) == [Money("100"), Money("300")]

    def test_a_future_change_saves_without_asking(self, db, book):
        stored = _stored(db, _bill(book))
        later = [_version("once", book, "300", start=date(2026, 9, 1))]
        saved = _save(
            db,
            stored,
            book,
            "100",
            versions=later,
            current=ShownCurrent(),
            skipped=(date(2026, 8, 1),),
        )
        assert saved.ok, saved.errors

    def test_a_shown_version_that_is_gone_is_refused(self, db, book):
        stored = _stored(db, _bill(book))
        refused = _save(
            db, stored, book, "100", versions=(), current=ShownCurrent(start=date(2026, 4, 1))
        )
        assert [error.code for error in refused.errors] == ["schedule.current.moved"]

    def test_an_unbalanced_earlier_template_is_refused(self, db, book):
        bill = _bill(book)
        bill.versions = [_version("from", book, "120", start=date(2026, 4, 1))]
        stored = _stored(db, bill)
        unbalanced = (
            ScheduledSplit(book.rent, Money("90")),
            ScheduledSplit(book.checking, Money("-80")),
        )
        refused = _save(
            db,
            stored,
            book,
            "120",
            versions=(),
            current=ShownCurrent(start=date(2026, 4, 1), template=unbalanced),
            confirm=True,
        )
        assert [error.code for error in refused.errors] == ["schedule.splits.unbalanced"]
        assert db.get_scheduled(stored.handle).serialize() == stored.serialize()

    def test_a_caller_that_does_not_confirm_keeps_the_older_rule(self, db, book):
        """Without ``confirm_entered`` (the v1 API, the command line), a template edit
        saves as before and a version on an entered date is refused."""
        stored = _stored(db, _bill(book))
        saved = _save(db, stored, book, "90", versions=(), current=None, confirm=None)
        assert saved.ok, saved.errors
        stored = db.get_scheduled(stored.handle)
        early = [_version("from", book, "95", start=date(2026, 5, 1))]
        refused = _save(db, stored, book, "90", versions=early, current=None, confirm=None)
        assert [error.code for error in refused.errors] == ["schedule.versions.already_entered"]

    def test_the_formula_editor_places_its_edit_too(self, db, book):
        bill = _bill(book)
        bill.splits = [
            ScheduledSplit(book.rent, formula="amount"),
            ScheduledSplit(book.checking, formula="-amount"),
        ]
        bill.variables = {"amount": "100"}
        stored = _stored(db, bill)
        legs = (
            ScheduledSplit(book.rent, formula="amount + 5"),
            ScheduledSplit(book.checking, formula="-amount - 5"),
        )
        request = FormulaScheduleInput(
            existing_handle=stored.handle,
            name=stored.name,
            recurrence=stored.recurrence,
            splits=legs,
            variables=dict(stored.variables),
            enabled=True,
            auto_create=False,
            placeholder=False,
            growth_policy=stored.growth_policy,
            source=stored,
            versions=(),
            current=ShownCurrent(),
            confirm_entered=False,
        )
        saved = save_formula_schedule(db, request)
        assert saved.ok, saved.errors
        found = db.get_scheduled(stored.handle)
        assert [leg.formula for leg in found.splits] == ["amount", "-amount"]
        assert [item.label() for item in found.versions] == ["from 2026-07-01"]
        assert _amounts(found, 6, 7) == [Money("100"), Money("105")]


@pytest.mark.parametrize("confirm", [None, False, True])
def test_the_wire_form_keeps_the_shown_current_and_the_confirmation(book, confirm):
    request = SaveFixedSchedule(
        FixedScheduleInput(
            name="Bill",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            ledger_splits=_ledger(book, "100"),
            current=ShownCurrent(start=date(2026, 4, 1), template=tuple(_legs(book, "90"))),
            confirm_entered=confirm,
        )
    )
    decoded = fixed_request_from_json(fixed_request_json(request)).definition
    assert decoded.confirm_entered is confirm
    assert decoded.current is not None
    assert decoded.current.start == date(2026, 4, 1)
    assert [split.amount for split in decoded.current.template or ()] == [
        Money("90"),
        Money("-90"),
    ]
