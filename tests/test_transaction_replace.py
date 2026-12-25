"""Find and replace: a preview of every change, then one write of those chosen (#512)."""

from __future__ import annotations

from datetime import date

import pytest

from breadsched.gen.engine.transaction_query import TransactionQuery
from breadsched.gen.lib import Account, AccountType, Commodity, Money, Split, Transaction
from breadsched.gen.lib.transaction import ReconcileState
from breadsched.gen.services.transaction_replace import (
    ReplaceChoice,
    ReplaceRequest,
    ReplaceTransactions,
    preview_replacements,
    replace_transactions,
)


def _add(db, day, description, debit, credit, amount="10", **fields):
    transaction = Transaction.simple(date(2026, 3, day), description, debit, credit, Money(amount))
    for name, value in fields.items():
        setattr(transaction, name, value)
    with db.transaction(description) as txn:
        db.add_transaction(transaction, txn)
    return transaction


def _changes(db, request):
    result = preview_replacements(db, request)
    assert result.ok, result.errors
    return result.value.changes


def _choices(changes):
    return tuple(ReplaceChoice(item.transaction, item.split, item.before) for item in changes)


def _replace(db, request, changes=None):
    chosen = _changes(db, request) if changes is None else changes
    return replace_transactions(db, ReplaceTransactions(request, _choices(chosen)))


def _stored(db):
    return sorted(
        (transaction.serialize() for transaction in db.iter_transactions()),
        key=lambda item: item["handle"],
    )


def _query(**criteria):
    return TransactionQuery(**criteria)


class TestText:
    def test_a_description_changes_in_the_transactions_found_alone(self, db, book):
        first = _add(db, 1, "SHOP one", book.groceries, book.checking)
        later = _add(db, 20, "Shop two", book.groceries, book.checking)
        request = ReplaceRequest(_query(end=date(2026, 3, 10)), "description", "shop", "Market")
        before = _stored(db)
        [change] = _changes(db, request)
        assert (change.before, change.after, change.problem) == ("SHOP one", "Market one", None)
        assert _stored(db) == before
        done = _replace(db, request)
        assert (done.value.changes, done.value.transactions) == (1, 1)
        assert db.get_transaction(first.handle).description == "Market one"
        assert db.get_transaction(later.handle).description == "Shop two"

    def test_text_is_literal_and_may_match_case_or_the_whole_field(self, db, book):
        _add(db, 1, "Shop (a.b) 12", book.groceries, book.checking)
        literal = ReplaceRequest(_query(), "description", "(a.b)", r"\1")
        assert [item.after for item in _changes(db, literal)] == [r"Shop \1 12"]
        assert _changes(db, ReplaceRequest(_query(), "description", "a?b", "x")) == ()
        assert _changes(db, ReplaceRequest(_query(), "description", "shop", "x", True)) == ()
        whole = ReplaceRequest(_query(), "description", "shop", "Market", whole=True)
        assert [item.after for item in _changes(db, whole)] == ["Market"]

    def test_a_blank_description_cannot_be_made(self, db, book):
        _add(db, 1, "Shop", book.groceries, book.checking)
        request = ReplaceRequest(_query(), "description", "Shop", "")
        [change] = _changes(db, request)
        assert change.problem == "transaction.description.required"
        before = _stored(db)
        assert _replace(db, request).errors[0].code == "transaction.description.required"
        assert _stored(db) == before

    def test_a_memo_changes_only_in_the_splits_that_match(self, db, book):
        stored = _add(db, 1, "Shop", book.groceries, book.checking)
        for split in stored.splits:
            split.memo = "old memo"
        with db.transaction("Memos") as txn:
            db.commit_transaction(stored, txn)
        request = ReplaceRequest(_query(accounts=(book.groceries,)), "memo", "old", "new")
        assert _replace(db, request).ok
        saved = db.get_transaction(stored.handle)
        assert saved.split_for(book.groceries).memo == "new memo"
        assert saved.split_for(book.checking).memo == "old memo"

    def test_whole_blank_notes_can_be_filled(self, db, book):
        stored = _add(db, 1, "Shop", book.groceries, book.checking)
        request = ReplaceRequest(_query(), "notes", "", "Reviewed", whole=True)
        assert _replace(db, request).ok
        assert db.get_transaction(stored.handle).notes == "Reviewed"


class TestTags:
    def test_a_tag_is_renamed_merged_removed_and_added(self, db, book):
        both = _add(db, 1, "Shop", book.groceries, book.checking, tags=["food", "Home"])
        plain = _add(db, 2, "Shop", book.groceries, book.checking)
        # Subtotals by tag list a split under each of its tags; its change is listed once.
        by_tag = _query(group_by="tag")
        assert len(_changes(db, ReplaceRequest(by_tag, "tag", "FOOD", "home"))) == 1
        assert _replace(db, ReplaceRequest(by_tag, "tag", "FOOD", "home")).ok
        assert db.get_transaction(both.handle).tags == ["Home"]
        assert _replace(db, ReplaceRequest(_query(), "tag", "", "Trip")).ok
        assert db.get_transaction(both.handle).tags == ["Home", "Trip"]
        assert db.get_transaction(plain.handle).tags == ["Trip"]
        assert _replace(db, ReplaceRequest(_query(), "tag", "trip", "")).ok
        assert db.get_transaction(plain.handle).tags == []


class TestAccounts:
    def test_matching_splits_move_and_keep_everything_else(self, db, book):
        moved = _add(db, 1, "Shop", book.groceries, book.checking, notes="kept", tags=["food"])
        other = _add(db, 2, "Cafe", book.groceries, book.checking)
        request = ReplaceRequest(_query(text="shop"), "account", book.groceries, book.rent)
        [change] = _changes(db, request)
        assert (change.before, change.after) == ("Expenses:Groceries", "Expenses:Rent")
        before = moved.split_for(book.groceries).serialize()
        assert _replace(db, request).ok
        saved = db.get_transaction(moved.handle)
        assert saved.split_for(book.rent).serialize() == {**before, "account": book.rent}
        assert (saved.notes, saved.tags) == ("kept", ["food"])
        assert db.get_transaction(other.handle).split_for(book.groceries) is not None

    def test_a_reconciled_split_stays(self, db, book):
        stored = _add(db, 1, "Shop", book.groceries, book.checking)
        stored.split_for(book.checking).reconcile = ReconcileState.RECONCILED
        with db.transaction("Reconciled") as txn:
            db.commit_transaction(stored, txn)
        bank = ReplaceRequest(_query(), "account", book.checking, book.rent)
        assert [item.problem for item in _changes(db, bank)] == ["replace.split.reconciled"]
        before = _stored(db)
        assert _replace(db, bank).errors[0].code == "replace.split.reconciled"
        assert _stored(db) == before
        # Its other, unreconciled split may still move.
        assert _replace(db, ReplaceRequest(_query(), "account", book.groceries, book.rent)).ok

    def test_shares_move_only_to_the_same_security(self, db, book):
        fund = Commodity(namespace="FUND", mnemonic="AAA", fullname="Fund", fraction=1000)
        holders = [
            Account(
                name=name, atype=AccountType.INVESTMENT, parent=book.assets, commodity=fund.handle
            )
            for name in ("Fund A", "Fund B")
        ]
        buy = Transaction(post_date=date(2026, 3, 1), description="Buy")
        buy.splits = [
            Split(holders[0].handle, Money(100), quantity=Money(1, 3)),
            Split(book.checking, Money(-100)),
        ]
        with db.transaction("Fund") as txn:
            db.add_commodity(fund, txn)
            for holder in holders:
                db.add_account(holder, txn)
            db.add_transaction(buy, txn)
        cash = ReplaceRequest(_query(), "account", holders[0].handle, book.rent)
        assert [item.problem for item in _changes(db, cash)] == ["replace.split.commodity"]
        same = ReplaceRequest(_query(), "account", holders[0].handle, holders[1].handle)
        assert _replace(db, same).ok
        saved = db.get_transaction(buy.handle).split_for(holders[1].handle)
        assert (saved.value, saved.quantity) == (Money(100), Money(1, 3))

    def test_a_transaction_cannot_end_up_in_one_account(self, db, book):
        _add(db, 1, "Shop", book.groceries, book.checking)
        request = ReplaceRequest(_query(), "account", book.groceries, book.checking)
        assert [item.problem for item in _changes(db, request)] == ["transaction.accounts.same"]


class TestWriting:
    def test_it_is_all_or_nothing_and_one_undo(self, db, book):
        for day in (1, 2, 3):
            _add(db, day, f"Shop {day}", book.groceries, book.checking)
        before = _stored(db)
        request = ReplaceRequest(_query(), "description", "Shop", "Market")
        changes = _changes(db, request)
        # One transaction edited since the preview refuses the whole replacement.
        edited = db.get_transaction(changes[1].transaction)
        edited.description = "Shop, edited"
        with db.transaction("Edit") as txn:
            db.commit_transaction(edited, txn)
        now = _stored(db)
        assert _replace(db, request, changes).errors[0].code == "replace.changed"
        assert _stored(db) == now
        db.undo()
        assert _stored(db) == before
        done = _replace(db, request, changes[:2])
        assert done.value.transactions == 2
        assert sorted(t.description for t in db.iter_transactions()) == [
            "Market 1",
            "Market 2",
            "Shop 3",
        ]
        db.undo()
        assert _stored(db) == before

    @pytest.mark.parametrize(
        ("field", "find", "replacement", "code"),
        [
            ("amount", "1", "2", "replace.field.invalid"),
            ("description", "", "x", "replace.find.required"),
            ("tag", "", " ", "replace.find.required"),
            ("account", "nowhere", "groceries", "replace.account.find"),
            ("account", "groceries", "nowhere", "replace.account.replacement"),
            ("account", "groceries", "root", "replace.account.replacement"),
            ("account", "groceries", "groceries", "replace.account.same"),
        ],
    )
    def test_a_request_that_cannot_run_says_why(self, db, book, field, find, replacement, code):
        if field == "account":
            find, replacement = getattr(book, find, find), getattr(book, replacement, replacement)
        request = ReplaceRequest(_query(), field, find, replacement)
        assert preview_replacements(db, request).errors[0].code == code

    def test_nothing_chosen_is_refused(self, db, book):
        request = ReplaceRequest(_query(), "description", "a", "b")
        refused = replace_transactions(db, ReplaceTransactions(request, ()))
        assert refused.errors[0].code == "replace.choices.required"
