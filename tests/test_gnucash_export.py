"""A BreadSched book written as a new GnuCash book, to move to GnuCash.

``plugins.export.gnucash_book`` writes a compressed GnuCash XML book holding
everything GnuCash has a place for, and lists what only BreadSched has. Each book
here is proved three ways: BreadSched importing the new book reads it back as it
was; where GnuCash's own bindings are installed (CI's GnuCash job, or a computer
with ``python3-gnucash``), GnuCash reads it as GnuCash read the book it came from;
and GnuCash, saving a copy of it, keeps every scheduled transaction, price, and
commodity, since it writes back only what it read.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest
from test_gnucash_writeback_real import _materialize, gnucash_report

from breadsched.gen.db.sqlite import DbSQLite
from breadsched.gen.engine.currency import book_currency
from breadsched.gen.lib import (
    Account,
    AccountType,
    Commodity,
    CommodityPrice,
    Money,
    PeriodType,
    ReconcileState,
    Recurrence,
    ScheduledSplit,
    ScheduledTransaction,
    Split,
    Transaction,
    WeekendAdjust,
)
from breadsched.gen.lib.schedule_versions import ScheduledVersion
from breadsched.gen.services.imports import ImportBook, import_book
from breadsched.plugins.export.gnucash_book import GnuCashExportError, export_gnucash_book

#: The books the running test imported, closed when it ends.
_IMPORTED: list[DbSQLite] = []


@pytest.fixture(autouse=True)
def close_imported_books():
    yield
    while _IMPORTED:
        _IMPORTED.pop().close()


def _imported(path: Path) -> DbSQLite:
    db = DbSQLite.create_memory()
    _IMPORTED.append(db)
    found = import_book(db, ImportBook(source=str(path), notify=False))
    assert found.value is not None, found.errors
    return db


def _accounts(db: DbSQLite) -> dict[str, tuple]:
    # An account in no commodity of its own is in the book's currency, which a
    # GnuCash account always names.
    currency = book_currency(db).mnemonic
    return {
        db.full_name(account): (
            # A kind GnuCash has no type for (a loan, an investment account holding
            # cash) comes back as the type GnuCash has, in the same class.
            account.account_class,
            db.get_commodity(account.commodity).mnemonic if account.commodity else currency,
            account.code,
            account.description,
            account.notes,
            account.placeholder,
            account.hidden,
        )
        for account in db.iter_accounts()
        if not account.is_root
    }


def _transactions(db: DbSQLite) -> dict[str, tuple]:
    return {
        item.handle: (
            item.post_date,
            item.description,
            item.num,
            item.notes,
            sorted(
                (
                    split.handle,
                    db.full_name(split.account),
                    split.value,
                    split.quantity,
                    split.memo,
                    split.action,
                    split.reconcile,
                    split.reconcile_date,
                )
                for split in item.splits
                if not split.importer_added
            ),
        )
        for item in db.iter_transactions()
    }


def _schedules(db: DbSQLite) -> dict[str, tuple]:
    return {
        item.name: (
            item.recurrence.describe(),
            # The dates it falls on (GnuCash takes a rule's day from its start).
            item.recurrence.occurrences(date(2041, 1, 1), since=date(2025, 12, 1))[:8],
            item.recurrence.end,
            item.recurrence.count,
            item.enabled,
            item.auto_create,
            item.advance_days,
            item.remind_days,
            # What each leg moves on its second date: a formula that needs no variable
            # comes back from GnuCash as the amount it works out to.
            sorted(
                (db.full_name(leg.account), leg.value, leg.split.memo)
                for leg in item.legs_at(_second(item))
            ),
        )
        for item in db.iter_scheduled()
    }


def _second(item: ScheduledTransaction) -> date:
    dates = item.recurrence.occurrences(date(2041, 1, 1), since=date(2025, 12, 1))
    return dates[min(1, len(dates) - 1)]


@pytest.mark.parametrize("kind", ["sqlite", "xml"])
def test_a_book_from_gnucash_goes_back_to_gnucash_as_it_was(kind, tmp_path):
    """Moving to GnuCash after importing from it: the new book is the one GnuCash had,
    every account, transaction, split, and GUID, as GnuCash itself reads both."""
    source = _materialize(kind, tmp_path)
    db = _imported(source)
    exported = tmp_path / "moved.gnucash"
    result = export_gnucash_book(db, exported)
    assert result.transactions == len(list(db.iter_transactions()))

    again = _imported(exported)
    assert _accounts(again) == _accounts(db)
    assert _transactions(again) == _transactions(db)

    original, written = gnucash_report(source), gnucash_report(exported)
    if original is None or written is None:
        return  # GnuCash's bindings are not installed here; CI's GnuCash job runs this.
    assert written["imbalanced"] == []
    assert written["balances"] == original["balances"]
    assert written["transactions"] == original["transactions"]
    for name, settings in original["accounts"].items():
        assert written["accounts"][name] == settings, name


def _household(db: DbSQLite) -> dict[str, str]:
    """Accounts of every kind, a security with prices, a foreign currency, and
    transactions with every field GnuCash keeps."""
    usd = db.get_commodity_by_mnemonic("USD")
    euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
    acme = Commodity(
        namespace="NASDAQ", mnemonic="ACME", fullname="Acme Corp", fraction=10000,
        quote_source="yahoo_json",
    )  # fmt: skip
    root = next((account for account in db.iter_accounts() if account.is_root), None)
    if root is None:
        root = Account(name="Root", atype=AccountType.ROOT)
        with db.transaction("root") as txn:
            db.add_account(root, txn)

    def account(name, atype, parent=None, **kwargs):
        made = Account(name=name, atype=atype, parent=parent or root.handle, **kwargs)
        db.add_account(made, txn)
        return made

    with db.transaction("household") as txn:
        db.add_commodity(euro, txn)
        db.add_commodity(acme, txn)
        assets = account("Assets", AccountType.ASSET, placeholder=True)
        checking = account(
            "Checking", AccountType.BANK, assets.handle, code="1010", description="Joint"
        )
        checking.notes = "Overdraft linked to savings"
        db.commit_account(checking, txn)
        euros = account("Euro cash", AccountType.CASH, assets.handle, commodity=euro.handle)
        broker = account("Brokerage", AccountType.INVESTMENT, assets.handle, placeholder=True)
        shares = account("ACME", AccountType.INVESTMENT, broker.handle, commodity=acme.handle)
        old = account("Old savings", AccountType.BANK, assets.handle, hidden=True)
        card = account("Visa", AccountType.CREDIT)
        mortgage = account("Mortgage", AccountType.LOAN)
        income = account("Salary", AccountType.INCOME)
        rent = account("Rent", AccountType.EXPENSE)
        interest = account("Interest", AccountType.EXPENSE)
        opening = account("Opening balances", AccountType.EQUITY)

        db.add_price(
            CommodityPrice(
                commodity=acme.handle, currency=usd.handle, quote_date=date(2026, 3, 2),
                value=Money("51.25"), source="Finance::Quote",
            ),
            txn,
        )  # fmt: skip
        db.add_price(
            CommodityPrice(
                commodity=euro.handle, currency=usd.handle, quote_date=date(2026, 3, 2),
                value=Money("1.0825"),
            ),
            txn,
        )  # fmt: skip

        opened = Transaction.simple(
            date(2026, 1, 1), "Opening", checking.handle, opening.handle, "10000"
        )
        opened.enter_date = datetime(2026, 1, 2, 9, 30)
        db.add_transaction(opened, txn)
        bought = Transaction(post_date=date(2026, 3, 2), description="Buy ACME", num="1001")
        bought.currency = usd.handle
        bought.notes = "Through the broker & <its> app"
        bought.source_link = "https://example.com/confirmations/1001"
        buy = Split(shares.handle, Money("512.50"), quantity=Money("10"), memo="10 shares")
        buy.action = "Buy"
        paid = Split(checking.handle, Money("-512.50"), reconcile=ReconcileState.RECONCILED)
        paid.reconcile_date = date(2026, 3, 31)
        bought.splits = [buy, paid]
        db.add_transaction(bought, txn)
        exchanged = Transaction(post_date=date(2026, 3, 5), description="Euros for the trip")
        exchanged.currency = usd.handle
        exchanged.splits = [
            Split(euros.handle, Money("216.50"), quantity=Money("200")),
            Split(checking.handle, Money("-216.50"), reconcile=ReconcileState.CLEARED),
        ]
        db.add_transaction(exchanged, txn)
        tagged = Transaction.simple(date(2026, 3, 6), "Lunch", rent.handle, card.handle, "12")
        tagged.tags = ["work"]
        db.add_transaction(tagged, txn)
    return {
        "checking": checking.handle,
        "card": card.handle,
        "mortgage": mortgage.handle,
        "income": income.handle,
        "rent": rent.handle,
        "interest": interest.handle,
        "old": old.handle,
    }


#: A 15-year 200,000 loan at 5%, in GnuCash's formula syntax, by occurrence ``i``.
_LOAN_TERMS = "0.05 / 12 : i : 180 : 200000 : 0 : 0"


def _schedule(db, name, recurrence, legs, **settings):
    made = ScheduledTransaction(name=name, recurrence=recurrence, splits=legs)
    for key, value in settings.items():
        setattr(made, key, value)
    with db.transaction(name) as txn:
        db.add_scheduled(made, txn)
    return made


def test_a_breadsched_book_carries_everything_gnucash_holds(db, tmp_path):
    handles = _household(db)
    checking, rent, income = handles["checking"], handles["rent"], handles["income"]

    def legs(amount, debit=rent, credit=checking):
        return [ScheduledSplit(debit, Money(amount)), ScheduledSplit(credit, Money(f"-{amount}"))]

    start = date(2026, 1, 1)
    _schedule(
        db, "Rent", Recurrence(PeriodType.MONTH, start=start, weekend_adjust=WeekendAdjust.NEXT),
        legs("1800"), auto_create=True, advance_days=3, remind_days=5,
        last_posted=date(2026, 3, 1),
    )  # fmt: skip
    _schedule(db, "Every other week", Recurrence(PeriodType.WEEK, 2, start=date(2026, 1, 2)),
              legs("75"))  # fmt: skip
    twice = Recurrence(PeriodType.SEMI_MONTH, start=start, day_of_month=1, second_day_of_month=15)
    _schedule(db, "Pay", twice, legs("2000", checking, income))
    _schedule(db, "Month end", Recurrence(PeriodType.MONTH, start=start, day_of_month=-1),
              legs("10"))  # fmt: skip
    _schedule(db, "Second Tuesday", Recurrence(PeriodType.NTH_WEEKDAY, start=date(2026, 1, 13)),
              legs("40"))  # fmt: skip
    _schedule(db, "Insurance", Recurrence(PeriodType.YEAR, start=date(2026, 4, 1), count=5),
              legs("600"))  # fmt: skip
    _schedule(db, "Car tax", Recurrence(PeriodType.ONCE, start=date(2026, 6, 30)), legs("90"))
    _schedule(
        db, "Mortgage", Recurrence(PeriodType.MONTH, start=start, end=date(2040, 12, 1)),
        [
            ScheduledSplit(handles["interest"], formula=f"ipmt({_LOAN_TERMS})"),
            ScheduledSplit(checking, formula="-(pmt(0.05 / 12 : 180 : 200000 : 0 : 0))"),
            ScheduledSplit(handles["mortgage"], formula=f"ppmt({_LOAN_TERMS})"),
        ],
    )  # fmt: skip
    groceries = _schedule(db, "Groceries", Recurrence(PeriodType.WEEK, start=start), legs("150"))
    groceries.placeholder = True
    raise_on = date(2026, 6, 1)
    gym = _schedule(db, "Gym", Recurrence(PeriodType.MONTH, start=start), legs("30"))
    gym.versions = [ScheduledVersion("from", legs("35"), start=raise_on)]
    with db.transaction("estimate and version") as txn:
        db.commit_scheduled(groceries, txn)
        db.commit_scheduled(gym, txn)

    exported = tmp_path / "moved.gnucash"
    result = export_gnucash_book(db, exported)
    assert (result.prices, result.schedules) == (2, 10)
    again = _imported(exported)

    assert _accounts(again) == _accounts(db)
    assert _transactions(again) == _transactions(db)
    kinds = {db.full_name(item): item.atype for item in again.iter_accounts()}
    assert kinds["Assets:Brokerage:ACME"] is AccountType.INVESTMENT  # a GnuCash stock account
    assert kinds["Visa"] is AccountType.CREDIT
    acme = again.get_commodity_by_mnemonic("ACME")
    assert (acme.namespace, acme.fullname, acme.fraction, acme.quote_source) == (
        "NASDAQ",
        "Acme Corp",
        10000,
        "yahoo_json",
    )
    assert sorted((price.value, price.source) for price in again.iter_prices()) == [
        (Money("1.0825"), "user:price"),
        (Money("51.25"), "Finance::Quote"),
    ]
    bought = next(item for item in again.iter_transactions() if item.num == "1001")
    assert bought.source_link == "https://example.com/confirmations/1001"
    assert bought.enter_date is not None

    moved, kept = _schedules(again), _schedules(db)
    # Twice a month goes to GnuCash as its two monthly rules (checked in GnuCash
    # below) and comes back as twice a month.
    for name in ("Rent", "Every other week", "Pay", "Month end", "Second Tuesday",
                 "Insurance", "Car tax", "Mortgage", "Groceries"):  # fmt: skip
        assert moved[name] == kept[name], name
    assert again.get_scheduled(next(
        item.handle for item in db.iter_scheduled() if item.name == "Pay"
    )).unsupported_reason == ""  # fmt: skip
    # An estimate is a disabled scheduled transaction GnuCash never enters (checked
    # in GnuCash below), which comes back as the estimate; a schedule's future
    # change is the amount in force at its next date.
    assert next(item for item in again.iter_scheduled() if item.name == "Groceries").placeholder
    assert {amount for _name, amount, _memo in moved["Gym"][-1]} == {Money("35"), Money("-35")}
    assert "Estimates: 1 (written as disabled scheduled transactions" in result.left_out[0]
    assert "Schedules with future changes: 1 (GnuCash gets" in result.left_out[1]
    assert "Transactions with tags: 1" in result.left_out

    written = gnucash_report(exported)
    if written is None:
        return  # GnuCash's bindings are not installed here; CI's GnuCash job runs this.
    resaved = _resaved(exported)
    assert written["imbalanced"] == []
    [paid] = [
        split
        for split in written["transactions"][bought.handle]["splits"]
        if split["account"] == "Assets.Checking"
    ]
    assert (paid["reconcile"], paid["reconciled_on"]) == ("y", "2026-03-31")
    assert written["accounts"]["Assets.Old savings"]["hidden"] is True
    assert written["accounts"]["Assets.Brokerage.ACME"]["type"] == "STOCK"
    assert written["accounts"]["Assets.Checking"]["notes"] == "Overdraft linked to savings"
    assert [item["name"] for item in resaved["schedules"]] == sorted(
        [*kept.keys() - {"Groceries"}, "Groceries (estimate)"]
    )
    pay = next(item for item in resaved["schedules"] if item["name"] == "Pay")
    assert pay["periods"] == ["month", "month"]
    assert any(text.startswith("ipmt(") for text in resaved["formulas"])
    assert resaved["prices"] == 2
    assert resaved["commodities"] == ["CURRENCY:EUR", "CURRENCY:USD", "NASDAQ:ACME"]


def _resaved(path: Path) -> dict:
    import json
    import subprocess

    from test_gnucash_writeback_real import REPORT, _gnucash_python

    python = _gnucash_python()
    done = subprocess.run(
        [python, str(REPORT), "--resave", str(path)], capture_output=True, text=True, timeout=300
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)["resaved"]


def test_the_book_it_came_from_and_an_existing_file_are_never_written_over(db, book, tmp_path):
    taken = tmp_path / "taken.gnucash"
    taken.write_bytes(b"someone else's book")
    with pytest.raises(GnuCashExportError):
        export_gnucash_book(db, taken)
    assert taken.read_bytes() == b"someone else's book"
    # A save dialog that asked may replace it, and leaves no partial file behind.
    export_gnucash_book(db, taken, replace=True)
    assert taken.read_bytes()[:2] == b"\x1f\x8b"
    assert [item.name for item in tmp_path.iterdir()] == ["taken.gnucash"]


def test_what_only_breadsched_has_is_listed(db, book, tmp_path):
    result = export_gnucash_book(db, tmp_path / "plain.gnucash")
    assert result.left_out == [
        "In every book: the plan, jars, the Dashboard and its settings, reconciliation "
        "statements, and each account's BreadSched settings (its kind, projection rates, "
        "and planning choices)"
    ]
    assert result.summary().startswith(f"{result.accounts} accounts")


# -------------------------------------------------- after moving: back again


_ADD_IN_GNUCASH = r"""
import sys
from datetime import date
from gnucash import GncNumeric, Session, SessionOpenMode, Split, Transaction

path, debit, credit, amount, description = sys.argv[1:6]
session = Session(f"xml://{path}", SessionOpenMode.SESSION_NORMAL_OPEN)
try:
    book = session.book
    root = book.get_root_account()
    table = book.get_table()
    usd = table.lookup("CURRENCY", "USD")
    txn = Transaction(book)
    txn.BeginEdit()
    txn.SetCurrency(usd)
    txn.SetDate(20, 12, 2026)
    txn.SetDescription(description)
    cents = int(round(float(amount) * 100))
    for name, sign in ((debit, 1), (credit, -1)):
        split = Split(book)
        split.SetParent(txn)
        split.SetAccount(root.lookup_by_full_name(name))
        split.SetValue(GncNumeric(sign * cents, 100))
        split.SetAmount(GncNumeric(sign * cents, 100))
    txn.CommitEdit()
    session.save()
finally:
    session.end()
"""


def _add_in_xml(path: Path, debit: str, credit: str, amount: str, description: str) -> str:
    """Enter a transaction in an exported book as GnuCash writes one, without GnuCash."""
    import gzip
    import uuid

    text = gzip.decompress(path.read_bytes()).decode("utf-8")
    guid = uuid.uuid4().hex
    cents = int(round(float(amount) * 100))

    def split(account: str, value: int) -> str:
        return (
            f'<trn:split><split:id type="guid">{uuid.uuid4().hex}</split:id>'
            f"<split:reconciled-state>n</split:reconciled-state>"
            f"<split:value>{value}/100</split:value><split:quantity>{value}/100</split:quantity>"
            f'<split:account type="guid">{account}</split:account></trn:split>'
        )

    block = (
        f'<gnc:transaction version="2.0.0"><trn:id type="guid">{guid}</trn:id>'
        "<trn:currency><cmdty:space>CURRENCY</cmdty:space><cmdty:id>USD</cmdty:id></trn:currency>"
        "<trn:date-posted><ts:date>2026-12-20 10:59:00 +0000</ts:date></trn:date-posted>"
        "<trn:date-entered><ts:date>2026-12-20 12:00:00 +0000</ts:date></trn:date-entered>"
        f"<trn:description>{description}</trn:description><trn:splits>"
        f"{split(debit, cents)}{split(credit, -cents)}</trn:splits></gnc:transaction>\n"
    )
    marker = (
        "<gnc:template-transactions>" if "<gnc:template-transactions>" in text else "</gnc:book>"
    )
    path.write_bytes(gzip.compress(text.replace(marker, block + marker, 1).encode("utf-8")))
    return guid


def _moved_and_extended(db: DbSQLite, tmp_path: Path, *, in_gnucash: bool) -> Path:
    """Export ``db``, then enter a new transaction in the new GnuCash book."""
    import subprocess

    from test_gnucash_writeback_real import _gnucash_python

    exported = tmp_path / "moved.gnucash"
    export_gnucash_book(db, exported)
    checking = next(a for a in db.iter_accounts() if a.name == "Checking")
    rent = next(a for a in db.iter_accounts() if a.name == "Rent")
    if not in_gnucash:
        _add_in_xml(exported, rent.handle, checking.handle, "42.50", "Entered after moving")
        return exported
    python = _gnucash_python()
    if python is None:
        gnucash_report(exported)  # fails where GnuCash is required (CI's GnuCash job)
        pytest.skip("GnuCash's Python bindings are not installed")
    names = [
        db.full_name(rent).replace(":", "."),
        db.full_name(checking).replace(":", "."),
    ]
    done = subprocess.run(
        [python, "-c", _ADD_IN_GNUCASH, str(exported), *names, "42.50", "Entered after moving"],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    return exported


@pytest.mark.parametrize("in_gnucash", [False, True], ids=["xml", "gnucash"])
def test_a_book_moved_to_gnucash_imports_back_with_what_was_entered_there(db, tmp_path, in_gnucash):
    """Moved to GnuCash and used there, the book imports back: into the BreadSched
    book it came from, every transaction and schedule it had is unchanged and the
    new one is added; into a new book, everything comes, the estimate as an
    estimate."""
    from breadsched.gen.engine import ledger

    handles = _household(db)
    checking, rent = handles["checking"], handles["rent"]
    _schedule(
        db, "Rent", Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
        [ScheduledSplit(rent, Money("1800")), ScheduledSplit(checking, Money("-1800"))],
    )  # fmt: skip
    groceries = _schedule(
        db, "Groceries", Recurrence(PeriodType.WEEK, start=date(2026, 1, 2)),
        [ScheduledSplit(rent, Money("150")), ScheduledSplit(checking, Money("-150"))],
    )  # fmt: skip
    groceries.placeholder = True
    with db.transaction("estimate") as txn:
        db.commit_scheduled(groceries, txn)
    transactions = _transactions(db)
    schedules = {item.handle: item.serialize() for item in db.iter_scheduled()}
    balance = ledger.balance_amount(db, checking).value

    exported = _moved_and_extended(db, tmp_path, in_gnucash=in_gnucash)

    found = import_book(db, ImportBook(source=str(exported), notify=False))
    assert found.value is not None, found.errors
    result = found.value.result
    assert (result.transactions_new, result.transactions_refreshed, result.skipped) == (1, 0, 0)
    assert result.transactions_unchanged == len(transactions)
    # The reconciled purchase is not held for review: nothing about it changed.
    assert result.transactions_held == 0
    assert {key: _transactions(db)[key] for key in transactions} == transactions
    [entered] = [item for item in db.iter_transactions() if item.handle not in transactions]
    assert (entered.description, entered.post_date) == ("Entered after moving", date(2026, 12, 20))
    assert ledger.balance_amount(db, checking).value == balance - Money("42.50")
    assert {item.handle: item.serialize() for item in db.iter_scheduled()} == schedules

    fresh = _imported(exported)
    assert len(list(fresh.iter_transactions())) == len(transactions) + 1
    kinds = {item.name: item.placeholder for item in fresh.iter_scheduled()}
    assert kinds == {"Rent": False, "Groceries": True}
