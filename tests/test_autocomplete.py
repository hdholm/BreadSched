"""Entry autocomplete: propose an earlier transaction's accounts and amount.

Typing a description (matched by its normalized key) proposes the most recent
matching transaction's splits and notes. The proposal is data only: the user
edits or ignores it and saves an ordinary balanced transaction. Reconcile state,
source identifiers, planning links, and FSA claims are never copied.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import date

from breadsched.gen.engine.entry_input import matching_entries, quickfill_text
from breadsched.gen.lib import Commodity, Money, ReconcileState, Transaction
from breadsched.gen.services.autocomplete import (
    EarlierNotes,
    EntryChoices,
    SuggestEntry,
    earlier_notes,
    entry_choices,
    suggest_entry,
)


def _post(db, book, when, description, account, amount, **extra):
    transaction = Transaction.simple(when, description, account, book.checking, amount)
    for key, value in extra.items():
        setattr(transaction, key, value)
    with db.transaction("Post") as txn:
        db.add_transaction(transaction, txn)
    return transaction


def test_the_most_recent_matching_description_is_proposed(db, book):
    _post(db, book, date(2026, 8, 1), "CORNER GROCER #1", book.groceries, "40.00")
    latest = _post(db, book, date(2026, 9, 1), "Corner Grocer 0987", book.groceries, "55.25")
    _post(db, book, date(2026, 9, 5), "Hardware", book.utilities, "9.00")

    suggestion = suggest_entry(
        db, SuggestEntry(description="corner grocer #77", account=book.checking)
    ).value.suggestion

    assert suggestion is not None
    assert (suggestion.source, suggestion.when) == (latest.handle, date(2026, 9, 1))
    assert suggestion.transfer_account == book.groceries
    assert suggestion.amount == Money("-55.25")
    assert sorted((split.account, split.value) for split in suggestion.splits) == sorted(
        [(book.groceries, Money("55.25")), (book.checking, Money("-55.25"))]
    )


def test_no_match_or_empty_key_proposes_nothing(db, book):
    _post(db, book, date(2026, 9, 1), "Corner Grocer", book.groceries, "10")

    assert suggest_entry(db, SuggestEntry(description="Bakery")).value.suggestion is None
    assert suggest_entry(db, SuggestEntry(description="#1234")).value.suggestion is None
    assert suggest_entry(db, SuggestEntry(description="")).value.suggestion is None


def test_private_state_is_never_copied_but_notes_are(db, book):
    source = _post(db, book, date(2026, 9, 1), "Pharmacy", book.groceries, "12.00")
    source.notes = "private"
    for split in source.splits:
        split.reconcile = ReconcileState.RECONCILED
        split.memo = "prescription"
    with db.transaction("Annotate") as txn:
        db.commit_transaction(source, txn)

    suggestion = suggest_entry(db, SuggestEntry(description="pharmacy")).value.suggestion

    assert suggestion is not None
    # #363: the notes come with the proposal; the interface takes them only into
    # empty notes.
    assert suggestion.notes == "private"
    for split in suggestion.splits:
        assert {item.name for item in fields(split)} == {"account", "value", "memo"}
    assert {split.memo for split in suggestion.splits} == {"prescription"}


def test_the_account_and_currency_narrow_the_candidates(db, book):
    euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
    with db.transaction("EUR") as txn:
        db.add_commodity(euro, txn)
    local = _post(db, book, date(2026, 8, 1), "Coffee", book.groceries, "3.00")
    _post(db, book, date(2026, 9, 1), "Coffee", book.groceries, "4.00", currency=euro.handle)
    card = Transaction.simple(date(2026, 9, 2), "Coffee", book.groceries, book.card, "5.00")
    with db.transaction("Card") as txn:
        db.add_transaction(card, txn)

    in_checking = suggest_entry(db, SuggestEntry(description="coffee", account=book.checking))
    assert in_checking.value.suggestion.source == local.handle
    in_euro = suggest_entry(db, SuggestEntry(description="coffee", currency=euro.handle))
    assert (
        in_euro.value.suggestion.amount is None and in_euro.value.suggestion.currency == euro.handle
    )
    anywhere = suggest_entry(db, SuggestEntry(description="coffee"))
    assert anywhere.value.suggestion.source == card.handle
    assert anywhere.value.suggestion.transfer_account is None


def test_an_edited_transaction_is_not_proposed_to_itself(db, book):
    only = _post(db, book, date(2026, 9, 1), "Rent", book.rent, "900")

    assert (
        suggest_entry(db, SuggestEntry(description="rent", exclude=only.handle)).value.suggestion
        is None
    )


def test_an_unknown_account_is_refused(db, book):
    assert [e.code for e in suggest_entry(db, SuggestEntry("x", account="missing")).errors] == [
        "autocomplete.account.not_found"
    ]


def test_earlier_notes_and_memos_for_the_same_description(db, book):
    """#407: a note is completed from what was written for the same description."""
    first = _post(db, book, date(2026, 7, 1), "Dentist", book.utilities, "40.00")
    first.notes = "Cleaning, Dr. Ames"
    first.splits[0].memo = "copay"
    second = _post(db, book, date(2026, 9, 1), "DENTIST", book.utilities, "90.00")
    second.notes = "Filling, Dr. Ames"
    other = _post(db, book, date(2026, 9, 2), "Pharmacy", book.utilities, "9.00")
    other.notes = "Filling a prescription"
    with db.transaction("Notes") as txn:
        for transaction in (first, second, other):
            db.commit_transaction(transaction, txn)

    notes = earlier_notes(db, EarlierNotes(description="dentist")).value
    assert notes == ("Filling, Dr. Ames", "Cleaning, Dr. Ames")
    memos = earlier_notes(db, EarlierNotes(description="Dentist", memos=True)).value
    assert memos == ("copay",)
    assert earlier_notes(db, EarlierNotes(description="Dentist", exclude=second.handle)).value == (
        "Cleaning, Dr. Ames",
    )
    assert earlier_notes(db, EarlierNotes(description="")).value == ()

    # Typing in the note lists those written for this description first, then any
    # other matching note in the book.
    typed = entry_choices(db, EntryChoices(field="notes", text="fill", description="Dentist")).value
    assert typed == ("Filling, Dr. Ames", "Filling a prescription")


def test_the_running_search_lists_starts_then_words_then_anything_containing_it():
    """GnuCash-style: the list narrows with each key and keeps the most recent first
    within each kind of match; the field completes in place only to one that begins
    with what was typed."""
    recent_first = [
        "Pick up which ever is ready",
        "Christmas tree",
        "Gifts for Christmas",
        "Chase card",
        "Mr. Chen",
    ]
    assert matching_entries("ch", recent_first) == [
        "Christmas tree",
        "Chase card",
        "Gifts for Christmas",
        "Mr. Chen",
        "Pick up which ever is ready",
    ]
    assert matching_entries("CHRI", recent_first) == ["Christmas tree", "Gifts for Christmas"]
    assert matching_entries("stm", recent_first) == ["Christmas tree", "Gifts for Christmas"]
    assert matching_entries("  ", recent_first) == []
    assert matching_entries("ch", recent_first, limit=2) == ["Christmas tree", "Chase card"]
    # A line break or punctuation begins a word too.
    assert matching_entries("re", ["Pick up\nready on Friday"]) == ["Pick up\nready on Friday"]
    assert quickfill_text("ch", recent_first) == "Christmas tree"
    assert quickfill_text("chen", recent_first) is None  # "Mr. Chen" only contains it
    assert quickfill_text("Chase card", recent_first) is None  # nothing longer


def test_descriptions_listed_come_from_the_entrys_account_most_recent_first(db, book):
    _post(db, book, date(2026, 7, 1), "Corner Grocer", book.groceries, "40.00")
    _post(db, book, date(2026, 8, 1), "Grocery Outlet", book.groceries, "50.00")
    _post(db, book, date(2026, 8, 2), "corner grocer", book.groceries, "41.00")
    _post(db, book, date(2026, 8, 3), "City Gas & Electric", book.utilities, "90.00")
    saved = _post(db, book, date(2026, 9, 1), "Big grocery run", book.groceries, "120.00")

    def listed(text, **context):
        return entry_choices(db, EntryChoices(field="description", text=text, **context)).value

    # Each spelling once, the most recent first, then words, then containing.
    assert listed("gro") == ("Grocery Outlet", "Big grocery run", "corner grocer", "Corner Grocer")
    assert listed("gro", exclude=saved.handle)[1] == "corner grocer"
    # A register lists its own account's descriptions.
    assert listed("c", account=book.utilities) == ("City Gas & Electric",)
    assert listed("") == ()
    refused = entry_choices(db, EntryChoices(field="amount", text="1"))
    assert [error.code for error in refused.errors] == ["autocomplete.field.invalid"]
    unknown = entry_choices(db, EntryChoices(text="g", account="no-such-account"))
    assert [error.code for error in unknown.errors] == ["autocomplete.account.not_found"]


def test_a_new_entry_is_listed_as_soon_as_it_is_saved(db, book):
    """The lists are read once per book state; saving moves the state on."""
    assert entry_choices(db, EntryChoices(text="haircut")).value == ()
    _post(db, book, date(2026, 9, 1), "Haircut", book.utilities, "30.00")
    assert entry_choices(db, EntryChoices(text="haircut")).value == ("Haircut",)
