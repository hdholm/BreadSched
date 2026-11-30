"""Account relationships, inference, and scheduled planning events.

An imported book states what happened, not what it means. A mortgage never names
the house it bought; a card's due date exists only as a pattern in its payments.
Both are inferred here — and offered rather than applied, because a wrong guess
that announces itself costs a moment while one applied quietly becomes a figure
somebody trusts.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from breadsched.cli.main import main as cli
from breadsched.gen.db.sqlite import DbSQLite
from breadsched.gen.engine import inference
from breadsched.gen.lib import Account, AccountType, Money, Transaction
from breadsched.gen.services import DeleteAccount, SaveAccount, delete_account, save_account


def open_book(path) -> DbSQLite:
    db = DbSQLite()
    db.load(str(path))
    return db


def _add_account(path, name: str, atype: AccountType, parent: str, opening: str | None = None):
    """Add an account through the account service, as the account editor does."""
    db = open_book(path)
    try:
        saved = save_account(
            db,
            SaveAccount(
                Account(name=name, atype=atype, parent=db.get_account_by_name(parent).handle),
                opening_balance=Money(opening) if opening else None,
                opening_date=date(2026, 1, 1) if opening else None,
            ),
        )
        assert saved.ok, saved.errors
    finally:
        db.close()


def _edit_account(path, full_name: str, change) -> None:
    """Change an account through the account service; ``change`` edits it."""
    db = open_book(path)
    try:
        account = db.get_account_by_name(full_name)
        change(account, db)
        saved = save_account(db, SaveAccount(account, existing_handle=account.handle))
        assert saved.ok, saved.errors
    finally:
        db.close()


def _post(path, when: date, description: str, credit: str, debit: str, amount: str) -> None:
    db = open_book(path)
    try:
        names = {db.full_name(item): item.handle for item in db.iter_accounts()}
        with db.transaction(description) as txn:
            db.add_transaction(
                Transaction.simple(when, description, names[debit], names[credit], amount), txn
            )
    finally:
        db.close()


@pytest.fixture
def book_path(tmp_path):
    path = tmp_path / "book.breadsched"
    cli(["init", str(path)])
    for name, kind, parent in (
        ("Home Easton", AccountType.ASSET, "Assets"),
        ("Mortgage Easton", AccountType.LIABILITY, "Liabilities"),
        ("Visa", AccountType.CREDIT, "Liabilities"),
        ("Checking", AccountType.BANK, "Assets"),
    ):
        _add_account(path, name, kind, parent)
    _post(
        path,
        date(2026, 1, 1),
        "Drawdown",
        "Liabilities:Mortgage Easton",
        "Assets:Home Easton",
        "385938.50",
    )
    for month in (3, 4, 5):
        _post(path, date(2026, month, 14), "Spend", "Liabilities:Visa", "Expenses", "900.00")
        _post(
            path, date(2026, month, 22), "Payment", "Assets:Checking", "Liabilities:Visa", "400.00"
        )
    return path


class TestAccountManagement:
    def test_an_account_can_be_added(self, book_path):
        _add_account(book_path, "Savings", AccountType.BANK, "Assets")
        db = open_book(book_path)
        assert db.get_account_by_name("Assets:Savings") is not None
        db.close()

    def test_an_opening_balance_can_be_posted_with_it(self, book_path):
        from breadsched.gen.engine import ledger

        _add_account(book_path, "Savings", AccountType.BANK, "Assets", opening="1500.00")
        db = open_book(book_path)
        handle = db.get_account_by_name("Assets:Savings").handle
        assert ledger.balance_amount(db, handle).value == Money("1500.00")
        db.close()

    def test_an_account_can_be_renamed_and_regrouped(self, book_path):
        def change(account, _db):
            account.name, account.group = "Everyday", "Cash"

        _edit_account(book_path, "Assets:Checking", change)
        db = open_book(book_path)
        account = db.get_account_by_name("Assets:Everyday")
        assert account is not None and account.group == "Cash"
        db.close()

    def test_an_account_with_history_cannot_be_removed(self, book_path):
        db = open_book(book_path)
        try:
            checking = db.get_account_by_name("Assets:Checking")
            assert not delete_account(db, DeleteAccount(checking.handle)).ok
            assert db.get_account(checking.handle) is not None
        finally:
            db.close()

    def test_an_unused_account_can_be_removed(self, book_path):
        _add_account(book_path, "Spare", AccountType.BANK, "Assets")
        db = open_book(book_path)
        try:
            spare = db.get_account_by_name("Assets:Spare")
            assert delete_account(db, DeleteAccount(spare.handle)).ok
            assert db.get_account_by_name("Assets:Spare") is None
        finally:
            db.close()

    def test_a_loan_can_name_the_asset_behind_it(self, book_path):
        def change(loan, db):
            loan.liability.linked_asset = db.get_account_by_name("Assets:Home Easton").handle

        _edit_account(book_path, "Liabilities:Mortgage Easton", change)
        db = open_book(book_path)
        loan = db.get_account_by_name("Liabilities:Mortgage Easton")
        assert loan.liability.linked_asset == db.get_account_by_name("Assets:Home Easton").handle
        db.close()

    def test_a_card_records_how_it_is_used(self, book_path):
        def change(card, db):
            card.card.pays_in_full = False
            card.card.usual_payment = Money("400.00")
            card.card.payment_day = 22
            card.card.payment_account = db.get_account_by_name("Assets:Checking").handle

        _edit_account(book_path, "Liabilities:Visa", change)
        db = open_book(book_path)
        card = db.get_account_by_name("Liabilities:Visa")
        assert card.carries_balance is True
        assert card.card.usual_payment == Money("400.00")
        assert card.card.payment_day == 22
        assert card.card.payment_account == db.get_account_by_name("Assets:Checking").handle
        db.close()

        def clear(card, _db):
            card.card.payment_account = None

        _edit_account(book_path, "Liabilities:Visa", clear)
        db = open_book(book_path)
        assert db.get_account_by_name("Liabilities:Visa").card.payment_account is None
        db.close()

    def test_a_card_paid_in_full_is_not_a_carried_balance(self, book_path):
        db = open_book(book_path)
        card = db.get_account_by_name("Liabilities:Visa")
        assert card.card.pays_in_full is True
        assert card.carries_balance is False
        db.close()


class TestInference:
    def test_a_mortgage_is_paired_with_the_asset_it_bought(self, book_path):
        db = open_book(book_path)
        try:
            links = inference.infer_asset_links(db)
            mortgage = db.get_account_by_name("Liabilities:Mortgage Easton")
            house = db.get_account_by_name("Assets:Home Easton")
            match = next(s for s in links if s.account == mortgage.handle)
            assert match.value == house.handle
            assert "transaction" in match.reason
        finally:
            db.close()

    def test_names_are_a_weaker_fallback_than_transactions(self, tmp_path):
        path = tmp_path / "names.breadsched"
        cli(["init", str(path)])
        _add_account(path, "Home Evans", AccountType.ASSET, "Assets")
        _add_account(path, "Mortgage Evans", AccountType.LIABILITY, "Liabilities")

        db = open_book(path)
        try:
            links = inference.infer_asset_links(db)
            assert links, "a shared place name should still be noticed"
            assert links[0].confidence < 0.6, "a name match is not strong evidence"
        finally:
            db.close()

    def test_a_card_payment_day_comes_from_its_payments(self, book_path):
        db = open_book(book_path)
        try:
            found = inference.infer_card_settings(db)
            day = next(s for s in found if s.field == "payment_day")
            assert day.value == 22
            assert day.confidence > 0.9
        finally:
            db.close()

    def test_a_card_that_never_clears_is_marked_as_carrying(self, book_path):
        db = open_book(book_path)
        try:
            found = inference.infer_card_settings(db)
            carrying = next(s for s in found if s.field == "pays_in_full")
            assert carrying.value is False
        finally:
            db.close()

    def test_the_usual_payment_is_the_median(self, book_path):
        db = open_book(book_path)
        try:
            found = inference.infer_card_settings(db)
            usual = next(s for s in found if s.field == "usual_payment")
            assert usual.value == Money("400.00")
        finally:
            db.close()

    def test_the_usual_payment_uses_the_reporting_currency_fraction(self):
        payments = [
            (date(2026, 1, 1), Money("400.4")),
            (date(2026, 2, 1), Money("401.4")),
        ]

        assert inference._typical_payment(payments, fraction=1) == Money("401")

    def test_the_payment_account_comes_from_cash_to_card_activity(self, book_path):
        db = open_book(book_path)
        try:
            found = inference.infer_card_settings(db)
            source = next(s for s in found if s.field == "card_payment_account")
            assert source.value == db.get_account_by_name("Assets:Checking").handle
            assert source.confidence > 0.9
        finally:
            db.close()

    def test_nothing_changes_until_the_suggestions_are_applied(self, book_path):
        from breadsched.gen.services.account_inference import account_suggestions

        db = open_book(book_path)
        try:
            assert account_suggestions(db)
            loan = db.get_account_by_name("Liabilities:Mortgage Easton")
            assert loan.liability.linked_asset is None
        finally:
            db.close()

    def test_applying_writes_them(self, book_path):
        from breadsched.gen.services.account_inference import (
            ApplyAccountSuggestions,
            apply_account_suggestions,
        )

        db = open_book(book_path)
        try:
            assert apply_account_suggestions(db, ApplyAccountSuggestions(Decimal("0.6"))).ok
            loan = db.get_account_by_name("Liabilities:Mortgage Easton")
            card = db.get_account_by_name("Liabilities:Visa")
            assert loan.liability.linked_asset is not None
            assert card.card.payment_day == 22
            assert card.carries_balance is True
            assert card.card.payment_account == db.get_account_by_name("Assets:Checking").handle
        finally:
            db.close()

    def test_applying_is_a_single_undo_step(self, book_path):
        """Undo lives in the open book, so the apply and the undo share a session."""
        db = open_book(book_path)
        try:
            suggestions = inference.infer_all(db).suggestions
            assert inference.apply_suggestions(db, suggestions) == len(suggestions)
            assert db.get_account_by_name("Liabilities:Visa").card.payment_day == 22

            assert db.undo() is True
            assert db.get_account_by_name("Liabilities:Visa").card.payment_day is None
        finally:
            db.close()


def _estimate(path, name: str, amount: str, *, interval: int = 1) -> None:
    """A monthly estimate through the schedule service, as the estimate editor saves it."""
    from breadsched.gen.lib import PeriodType, Recurrence
    from breadsched.gen.services import FixedScheduleInput, SaveFixedSchedule, save_fixed_schedule

    db = open_book(path)
    try:
        saved = save_fixed_schedule(
            db,
            SaveFixedSchedule(
                FixedScheduleInput(
                    name=name,
                    recurrence=Recurrence(
                        PeriodType.MONTH, start=date(2026, 1, 1), interval=interval
                    ),
                    category=db.get_account_by_name("Expenses").handle,
                    funding=db.get_account_by_name("Assets:Checking").handle,
                    amount=Money(amount),
                    placeholder=True,
                )
            ),
        )
        assert saved.ok, saved.errors
    finally:
        db.close()


@pytest.fixture
def planned(book_path):
    """A book with one monthly estimate."""
    _estimate(book_path, "Groceries", "600.00")
    return book_path


class TestEstimateFrequency:
    def test_the_cycle_reads_as_the_schedules_own_frequency(self, planned):
        from breadsched.gen.engine import dashboard

        db = open_book(planned)
        try:
            board = dashboard.build(db, as_of=date(2026, 6, 1))
            bill = next(b for b in board.estimates if b.name == "Groceries")
            assert bill.frequency == "every month"
        finally:
            db.close()

    def test_a_quarterly_flow_says_so(self, book_path):
        from breadsched.gen.engine import dashboard

        _estimate(book_path, "HOA", "619.00", interval=3)
        db = open_book(book_path)
        try:
            board = dashboard.build(db, as_of=date(2026, 6, 1))
            bill = next(b for b in board.estimates if b.name == "HOA")
            assert bill.frequency == "every 3 months"
            assert bill.monthly == Money("206.33")
        finally:
            db.close()

    def test_a_bill_carries_the_schedule_it_came_from(self, planned):
        from breadsched.gen.engine import dashboard

        db = open_book(planned)
        try:
            board = dashboard.build(db, as_of=date(2026, 6, 1))
            bill = next(b for b in board.estimates if b.name == "Groceries")
            assert bill.schedule is not None
            assert db.get_scheduled(bill.schedule.handle) is not None
        finally:
            db.close()
