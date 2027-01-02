"""Quicken Interchange Format importer tests."""

from __future__ import annotations

from breadsched.gen.engine import ledger
from breadsched.gen.lib import AccountType, Money, PlanningResolution
from breadsched.gen.plug import IMPORTER, PluginManager
from breadsched.plugins.importer import qif


def test_qif_plugin_is_detected_by_content(tmp_path):
    path = tmp_path / "download.dat"
    path.write_text("!Type:Bank\nD01/01/2026\nT-1.00\nPTest\n^\n")

    plugin = PluginManager.instance().for_file(str(path), IMPORTER)

    assert plugin is not None
    assert plugin.id == "qif"


def test_qif_notify_false_suppresses_the_complete_importer_boundary(db, tmp_path):
    path = tmp_path / "checking.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D01/15/2026\nT-45.67\nPGrocery Store\nLGroceries\n^\n"
    )
    seen = []
    db.connect("database-changed", lambda *_: seen.append("changed"))

    qif.import_book(db, path, notify=False)

    assert seen == []


def test_qif_imports_bank_income_and_expense_history(db, book, tmp_path):
    path = tmp_path / "checking.qif"
    path.write_text(
        "!Account\n"
        "NChecking\n"
        "TBank\n"
        "^\n"
        "!Type:Bank\n"
        "D01/15/2026\n"
        "T-45.67\n"
        "PGrocery Store\n"
        "LGroceries\n"
        "^\n"
        "D01/25/2026\n"
        "T2000.00\n"
        "PEmployer\n"
        "LSalary\n"
        "^\n"
    )

    result = qif.import_book(db, path)

    assert result.transactions == 2
    assert result.skipped == 0
    transactions = sorted(db.iter_transactions(), key=lambda item: item.post_date)
    assert [item.description for item in transactions] == ["Grocery Store", "Employer"]
    assert all(item.planning_resolution is PlanningResolution.HISTORICAL for item in transactions)
    groceries = db.get_account(book.groceries)
    salary = db.get_account(book.salary)
    checking = db.get_account(book.checking)
    assert groceries is not None and salary is not None and checking is not None
    assert ledger.balance_amount(db, groceries.handle, natural_sign=False).value == Money("45.67")
    assert ledger.balance_amount(db, salary.handle, natural_sign=False).value == Money("-2000.00")
    assert ledger.balance_amount(db, checking.handle, natural_sign=False).value == Money("1954.33")


def test_qif_split_transaction_stays_balanced(db, book, tmp_path):
    path = tmp_path / "split.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D02/01/2026\nT-100.00\nPBig box\n"
        "SGroceries\n$-60.00\n"
        "SUtilities\n$-40.00\n^\n"
    )

    result = qif.import_book(db, path)

    assert result.transactions == 1
    transaction = next(db.iter_transactions())
    assert transaction.imbalance() == Money(0)
    assert len(transaction.splits) == 3


def test_qif_reimport_survives_unrelated_record_insertion(db, book, tmp_path):
    path = tmp_path / "checking.qif"
    original = (
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D01/15/2026\nT-45.67\nPGrocery Store\nLGroceries\n^\n"
        "D01/25/2026\nT2000.00\nPEmployer\nLSalary\n^\n"
    )
    path.write_text(original)
    qif.import_book(db, path)

    inserted = (
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D01/10/2026\nT-10.00\nPCoffee\nLGroceries\n^\n" + original.split("!Type:Bank\n", 1)[1]
    )
    path.write_text(inserted)
    qif.import_book(db, path)

    assert len(list(db.iter_transactions())) == 3


def test_qif_detects_comma_decimal_amounts(db, book, tmp_path):
    path = tmp_path / "comma-decimal.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D03/01/2026\nT-45,67\nPGroceries\nLGroceries\n^\n"
        "D03/02/2026\nT2.000,00\nPEmployer\nLSalary\n^\n"
    )

    result = qif.import_book(db, path)

    assert result.transactions == 2
    checking = db.get_account(book.checking)
    assert checking is not None
    assert ledger.balance_amount(db, checking.handle, natural_sign=False).value == Money("1954.33")


def test_qif_explicit_number_format_resolves_ambiguous_amount(db, book, tmp_path):
    path = tmp_path / "ambiguous.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\nD03/01/2026\nT1,234\nPTransfer\nLSalary\n^\n"
    )

    result = qif.import_book(db, path, number_format="comma")

    assert result.transactions == 1
    checking = db.get_account(book.checking)
    assert checking is not None
    assert ledger.balance_amount(db, checking.handle, natural_sign=False).value == Money("1.234")


def test_qif_detects_day_first_dates_for_the_whole_file(db, book, tmp_path):
    path = tmp_path / "day-first.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D31/03/2026\nT-10.00\nPFirst\nLGroceries\n^\n"
        "D04/05/2026\nT-20.00\nPSecond\nLGroceries\n^\n"
    )

    result = qif.import_book(db, path)

    assert result.transactions == 2
    transactions = sorted(db.iter_transactions(), key=lambda item: item.description)
    assert [(item.description, item.post_date.isoformat()) for item in transactions] == [
        ("First", "2026-03-31"),
        ("Second", "2026-05-04"),
    ]


def test_qif_explicit_date_format_resolves_ambiguous_dates(db, book, tmp_path):
    path = tmp_path / "ambiguous-date.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D03/04/2026\nT-10.00\nPTransfer\nLGroceries\n^\n"
    )

    result = qif.import_book(db, path, date_format="day-first")

    assert result.transactions == 1
    transaction = next(db.iter_transactions())
    assert transaction.post_date.isoformat() == "2026-04-03"


def test_qif_rejects_conflicting_date_orders(db, tmp_path):
    path = tmp_path / "conflicting-date-order.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D31/03/2026\nT-10.00\nPDay first\nLGroceries\n^\n"
        "D04/31/2026\nT-20.00\nPMonth first\nLGroceries\n^\n"
    )

    result = qif.import_book(db, path)

    assert result.transactions == 0
    assert result.warnings == ["QIF source contains conflicting date orders"]


def test_qif_reimport_keeps_a_category_the_user_chose(db, book, tmp_path):
    """Issue #129: an uncategorized QIF record keeps the category chosen later."""
    path = tmp_path / "checking.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\nD01/15/2026\nT-45.67\nPGrocery Store\n^\n"
    )
    qif.import_book(db, path)
    transaction = next(db.iter_transactions())
    bank = next(split.account for split in transaction.splits if split.value == Money("-45.67"))
    for split in transaction.splits:
        if split.account != bank:
            split.account = book.groceries
    with db.transaction("Categorize") as txn:
        db.commit_transaction(transaction, txn)

    result = qif.import_book(db, path)

    stored = db.get_transaction(transaction.handle)
    assert {split.account for split in stored.splits} == {bank, book.groceries}
    assert result.transactions_unchanged == 1


def test_a_transfer_in_both_registers_is_imported_once(db, book, tmp_path):
    """Issue #176: a multi-account export lists each transfer in both accounts."""
    path = tmp_path / "all-accounts.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D1/2/26\nT-500.00\nPTo savings\nL[Savings]\n^\n"
        "D1/3/26\nT-500.00\nPTo savings again\nL[Savings]\n^\n"
        "!Account\nNSavings\nTBank\n^\n!Type:Bank\n"
        "D1/2/26\nT500.00\nPFrom checking\nL[Checking]\n^\n"
        "D1/9/26\nT100.00\nPUnmatched\nL[Checking]\n^\n",
        encoding="utf-8",
    )

    result = qif.import_book(db, path)

    checking = db.get_account_by_name("Assets:Checking")
    savings = db.get_account_by_name("Assets:Savings")
    assert checking is not None and savings is not None
    # One 500 transfer paired; the unmatched 500 and 100 stand alone.
    assert ledger.balance_amount(db, savings.handle).value == Money(1100)
    assert ledger.balance_amount(db, checking.handle).value == Money(-1100)
    assert result.transfers_paired == 1
    assert len(list(db.iter_transactions())) == 3
    assert "1 second register copy matched" in result.detail()

    again = qif.import_book(db, path)
    assert again.transactions_new == 0
    assert len(list(db.iter_transactions())) == 3


def test_qif_category_list_is_not_read_as_transactions(db, book, tmp_path):
    """A full export lists its categories first; a category's ``D`` is a description."""
    path = tmp_path / "export.qif"
    path.write_text(
        "!Type:Cat\nNGroceries\nDFood and household\nE\n^\n"
        "!Type:Class\nNComponent A\nDA class\n^\n"
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D01/15/2026\nT-45.67\nPComponent A\nLGroceries\n^\n"
    )

    result = qif.import_book(db, path)

    assert result.transactions == 1
    assert result.skipped == 0
    (transaction,) = db.iter_transactions()
    assert transaction.post_date.isoformat() == "2026-01-15"
    source = db.get_account_by_name("Checking")
    assert source is not None
    assert source.atype is AccountType.BANK


def test_qif_unreadable_date_skips_its_row_not_the_file(db, book, tmp_path):
    path = tmp_path / "checking.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "Dsoon\nT-1.00\nPComponent A\n^\n"
        "D01/15/2026\nT-45.67\nPComponent B\nLGroceries\n^\n"
    )

    result = qif.import_book(db, path)

    assert result.transactions == 1
    assert result.skipped == 1
    assert [item.description for item in db.iter_transactions()] == ["Component B"]


def test_qif_transfer_reaches_a_card_declared_later_in_the_file(db, book, tmp_path):
    path = tmp_path / "accounts.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D01/15/2026\nT-200.00\nPComponent A\nL[Card]\n^\n"
        "!Account\nNCard\nTCCard\n^\n!Type:CCard\n"
        "D01/15/2026\nT200.00\nPComponent A\nL[Checking]\n^\n"
        "D01/20/2026\nT-30.00\nPComponent B\nLGroceries\n^\n"
    )

    qif.import_book(db, path)

    cards = [item for item in db.iter_accounts() if item.name == "Card"]
    assert [item.atype for item in cards] == [AccountType.CREDIT]
    assert ledger.balance_amount(db, cards[0].handle, natural_sign=False).value == Money("170.00")


def test_qif_transfer_reaches_a_card_an_earlier_file_imported(db, book, tmp_path):
    card = tmp_path / "card.qif"
    card.write_text(
        "!Account\nNCard\nTCCard\n^\n!Type:CCard\n"
        "D01/20/2026\nT-30.00\nPComponent B\nLGroceries\n^\n"
    )
    checking = tmp_path / "checking.qif"
    checking.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
        "D01/15/2026\nT-200.00\nPComponent A\nL[Card]\n^\n"
    )

    qif.import_book(db, card)
    qif.import_book(db, checking)

    cards = [item for item in db.iter_accounts() if item.name == "Card"]
    assert [item.atype for item in cards] == [AccountType.CREDIT]
    assert ledger.balance_amount(db, cards[0].handle, natural_sign=False).value == Money("170.00")
