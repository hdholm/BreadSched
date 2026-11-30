"""Editing transactions stays as safe as entering them.

An edit must keep the same balance rule as an entry: a change that would leave a
transaction unbalanced is refused, and the stored transaction is left as it was.
The desktop and the browser edit through the transaction service, which relies on
this.
"""

from __future__ import annotations

from datetime import date

import pytest

from breadsched.cli.main import main as cli
from breadsched.gen.db.sqlite import DbSQLite
from breadsched.gen.lib import Money, Transaction


@pytest.fixture
def book_path(tmp_path):
    path = tmp_path / "book.breadsched"
    cli(["init", str(path)])
    db = DbSQLite()
    db.load(str(path))
    try:
        names = {db.full_name(item): item.handle for item in db.iter_accounts()}
        with db.transaction("Rent") as txn:
            db.add_transaction(
                Transaction.simple(
                    date(2026, 1, 5), "Rent", names["Expenses"], names["Assets"], "1800.00"
                ),
                txn,
            )
    finally:
        db.close()
    return path


def only_handle(path) -> str:
    db = DbSQLite()
    db.load(str(path), mode="r")
    try:
        (transaction,) = db.iter_transactions()
        return transaction.handle
    finally:
        db.close()


class TestEditsStayBalanced:
    def test_an_edit_that_would_unbalance_is_refused(self, book_path):
        handle = only_handle(book_path)
        db = DbSQLite()
        db.load(str(book_path))
        target = db.get_transaction(handle)
        target.splits[0].value = Money("999.00")

        from breadsched.gen.lib import UnbalancedError

        with pytest.raises(UnbalancedError):
            with db.transaction("Break it") as txn:
                db.commit_transaction(target, txn)
        db.close()

    def test_the_original_survives_a_refused_edit(self, book_path):
        handle = only_handle(book_path)
        db = DbSQLite()
        db.load(str(book_path))
        target = db.get_transaction(handle)
        target.splits[0].value = Money("999.00")
        try:
            with db.transaction("Break it") as txn:
                db.commit_transaction(target, txn)
        except Exception:  # noqa: BLE001 - the point is what survives
            pass
        assert db.get_transaction(handle).is_balanced()
        db.close()
