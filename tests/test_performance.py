"""Realistic-size performance guards for storage and projection operations."""

from datetime import date
from time import perf_counter

import pytest

from breadsched.gen.db.sqlite import DbSQLite
from breadsched.gen.engine import projection
from breadsched.gen.lib import Account, AccountType, Assumptions, Scenario, Transaction


@pytest.fixture(scope="module")
def realistic_book():
    """A 30k-transaction household history shared by serial performance tests."""
    db = DbSQLite.create_memory()
    with db.transaction("chart") as txn:
        checking = Account(name="Checking", atype=AccountType.BANK)
        expense = Account(name="Household expense", atype=AccountType.EXPENSE)
        db.add_account(checking, txn)
        db.add_account(expense, txn)

    with db.transaction("realistic history") as txn:
        for index in range(30_000):
            posted = Transaction.simple(
                date(2026, 1, 1),
                f"Historical transaction {index}",
                expense.handle,
                checking.handle,
                "1.00",
            )
            db.add_transaction(posted, txn)

    yield db, checking, expense
    db.close()


@pytest.mark.performance
def test_single_commit_stays_fast_with_thirty_thousand_transactions(realistic_book):
    """Catch accidental restoration of O(book) verification on each write."""
    db, checking, expense = realistic_book

    start = perf_counter()
    with db.transaction("one current edit") as txn:
        posted = Transaction.simple(
            date(2026, 9, 1),
            "Current transaction",
            expense.handle,
            checking.handle,
            "1.00",
        )
        db.add_transaction(posted, txn)
    elapsed = perf_counter() - start

    assert elapsed < 0.5, f"single commit took {elapsed:.3f}s on a 30k-transaction book"


@pytest.mark.performance
def test_thirty_year_projection_stays_responsive_with_large_history(realistic_book):
    """Guard the full-ledger scans that feed planning/projection linked-actual lookup."""
    db, _checking, _expense = realistic_book
    scenario = Scenario(
        name="Performance projection",
        start=date(2026, 9, 1),
        years=30,
        assumptions=Assumptions(
            income_growth="0",
            expense_inflation="0",
            investment_return="0",
            cash_interest="0",
            liability_interest="0",
        ),
    )

    start = perf_counter()
    result = projection.project(db, scenario)
    elapsed = perf_counter() - start

    assert len(result.rows) == 360
    assert elapsed < 3.0, f"30-year projection took {elapsed:.3f}s on a 30k-transaction book"


@pytest.mark.performance
def test_a_long_projection_with_a_quoted_security_stays_fast(db, book):
    """A security holding's modeled price is rounded as it grows; unrounded, its
    digits grew every step and a 30-year projection took minutes, each year slower."""
    from breadsched.gen.lib import Commodity, CommodityPrice, Money, Split

    usd = db.get_commodity_by_mnemonic("USD")
    fund = Commodity(namespace="FUND", mnemonic="IDX", fullname="Index fund", fraction=1000)
    with db.transaction("Fund") as txn:
        db.add_commodity(fund, txn)
        ira = Account(
            name="IRA", atype=AccountType.RETIREMENT, parent=book.assets, commodity=fund.handle
        )
        db.add_account(ira, txn)
        bought = Transaction(post_date=date(2025, 12, 1), description="Buy")
        bought.add_split(Split(ira.handle, Money("15000"), quantity=Money("100")))
        bought.add_split(Split(book.opening, Money("-15000")))
        db.add_transaction(bought, txn)
        db.add_price(
            CommodityPrice(
                commodity=fund.handle,
                currency=usd.handle,
                quote_date=date(2025, 12, 1),
                value=Money("150"),
                source="breadsched",
            ),
            txn,
        )
    scenario = Scenario(
        name="Long",
        start=date(2026, 1, 1),
        years=30,
        assumptions=Assumptions(
            income_growth="0",
            expense_inflation="0",
            investment_return="0.07",
            cash_interest="0",
            liability_interest="0",
        ),
    )

    start = perf_counter()
    result = projection.project(db, scenario)
    elapsed = perf_counter() - start

    assert len(result.rows) == 360
    assert elapsed < 3.0, f"30-year projection with a security took {elapsed:.3f}s"


@pytest.mark.performance
def test_net_worth_history_reads_each_split_once(realistic_book):
    """Guard the Dashboard's history against re-scanning the ledger per date."""
    from breadsched.gen.services import query_net_worth_history

    db, _checking, _expense = realistic_book
    start = perf_counter()
    result = query_net_worth_history(
        db, date(2025, 10, 1), date(2026, 9, 30), "month", today=date(2026, 9, 15)
    )
    elapsed = perf_counter() - start

    assert result.value is not None and len(result.value.points) == 12
    assert elapsed < 1.5, f"12-month net worth history took {elapsed:.3f}s on a 30k book"


@pytest.mark.performance
def test_net_worth_change_stays_interactive(realistic_book):
    """A month holding the whole 30k-transaction history still answers promptly."""
    from breadsched.gen.services import query_net_worth_change

    db, _checking, _expense = realistic_book
    start = perf_counter()
    result = query_net_worth_change(db, date(2026, 1, 1), date(2026, 1, 31), date(2026, 9, 15))
    elapsed = perf_counter() - start

    change = result.value
    assert change is not None and change.postings
    assert change.posted is not None and change.revaluation is not None
    assert change.posted + change.revaluation == change.change
    assert elapsed < 1.5, f"a month's net worth change took {elapsed:.3f}s on a 30k book"


@pytest.mark.performance
def test_budget_jars_carry_in_years_of_history_quickly(realistic_book):
    """Levels carry in every earlier occurrence; five weekly years must stay interactive."""
    from breadsched.gen.engine.budget_jars import budget_jars
    from breadsched.gen.lib import (
        Money,
        PeriodType,
        Recurrence,
        ScheduledSplit,
        ScheduledTransaction,
    )

    db, checking, expense = realistic_book
    income = Account(name="Pay", atype=AccountType.INCOME)
    with db.transaction("Jar schedules") as txn:
        db.add_account(income, txn)
        pay = ScheduledTransaction(
            name="Weekly pay",
            recurrence=Recurrence(PeriodType.WEEK, interval=1, start=date(2021, 9, 3)),
            splits=[
                ScheduledSplit(checking.handle, Money(800)),
                ScheduledSplit(income.handle, Money(-800)),
            ],
        )
        pay.last_posted = date(2026, 9, 1)
        groceries = ScheduledTransaction(
            name="Weekly groceries",
            recurrence=Recurrence(PeriodType.WEEK, interval=1, start=date(2021, 9, 6)),
            splits=[
                ScheduledSplit(expense.handle, Money(150)),
                ScheduledSplit(checking.handle, Money(-150)),
            ],
        )
        groceries.placeholder = True
        db.add_scheduled(pay, txn)
        db.add_scheduled(groceries, txn)
    try:
        start = perf_counter()
        report = budget_jars(db, date(2026, 7, 1), date(2026, 9, 30), today=date(2026, 9, 15))
        elapsed = perf_counter() - start
    finally:
        # The book is shared by the module's tests, which run in random order: a
        # projection after this test must not also project five years of weekly
        # schedules.
        with db.transaction("Remove jar schedules") as txn:
            db.remove_scheduled(pay.handle, txn)
            db.remove_scheduled(groceries.handle, txn)
            db.remove_account(income.handle, txn)

    [jar] = report.jars
    # About 260 earlier weeks were filled, and the book's spending in the account
    # since then drew the jar (#312); each ended week lapsed what it left,
    # so the opening level holds only the current week's money.
    before = [event for event in jar.events if event.when < date(2026, 7, 1)]
    filled = sum((e.amount for e in before if e.kind == "fill"), Money(0))
    drawn = sum((e.amount for e in before if e.kind == "actual"), Money(0))
    lapsed = sum((e.amount for e in before if e.kind == "lapsed"), Money(0))
    assert filled > Money(150 * 250) and drawn > Money(0)
    assert len([e for e in before if e.kind == "lapsed"]) > 200
    assert jar.opening == filled - drawn - lapsed == Money(150)
    assert elapsed < 5.0, f"budget jars over five weekly years took {elapsed:.3f}s"


@pytest.mark.performance
def test_expense_explorer_on_a_household_book_stays_interactive():
    """Two years of daily spending in 40 categories: open, then pick a category (#310)."""
    import random
    from datetime import timedelta

    from breadsched.gen.lib import Money, PeriodType, Recurrence, ScheduledSplit
    from breadsched.gen.lib import ScheduledTransaction as Scheduled
    from breadsched.gen.services.expense_explorer import (
        expense_drilldown,
        query_expense_explorer,
    )
    from breadsched.gen.services.plan import PlanQuery

    picks = random.Random(310)
    db = DbSQLite.create_memory()
    try:
        with db.transaction("chart") as txn:
            checking = Account(name="Checking", atype=AccountType.BANK)
            expenses = Account(name="Expenses", atype=AccountType.EXPENSE)
            db.add_account(checking, txn)
            db.add_account(expenses, txn)
            categories = []
            for number in range(40):
                account = Account(
                    name=f"Category {number}", atype=AccountType.EXPENSE, parent=expenses.handle
                )
                db.add_account(account, txn)
                categories.append(account.handle)
            for number, handle in enumerate(categories[:10]):
                estimate = Scheduled(
                    name=f"Estimate {number}",
                    recurrence=Recurrence(PeriodType.MONTH, start=date(2025, 1, 1 + number)),
                    splits=[
                        ScheduledSplit(handle, Money(100)),
                        ScheduledSplit(checking.handle, Money(-100)),
                    ],
                )
                estimate.placeholder = True
                db.add_scheduled(estimate, txn)
        with db.transaction("history") as txn:
            day = date(2024, 10, 1)
            while day <= date(2026, 10, 9):
                for _ in range(8):
                    db.add_transaction(
                        Transaction.simple(
                            day,
                            f"Store {picks.randint(1, 200)}",
                            picks.choice(categories),
                            checking.handle,
                            f"{picks.randint(1, 150)}.00",
                        ),
                        txn,
                    )
                day += timedelta(days=1)
        request = PlanQuery(today=date(2026, 10, 9))
        start = perf_counter()
        explorer = query_expense_explorer(db, request).value
        opened = perf_counter() - start
        assert explorer is not None and len(explorer.categories) > 40
        start = perf_counter()
        detail = expense_drilldown(db, explorer, categories[3], len(explorer.totals) - 1)
        chosen = perf_counter() - start
        assert detail.value is not None and detail.value.drilldown is not None
    finally:
        db.close()
    # Before #310 opening took about eighteen seconds here, and each choice as long.
    assert opened < 6.0, f"the Expense Explorer took {opened:.2f}s to calculate"
    assert chosen < 1.0, f"choosing a category took {chosen:.2f}s"


@pytest.mark.performance
def test_a_plan_by_weeks_spreads_estimates_quickly():
    """Two years of weeks, with quarterly and yearly estimates shared among them."""
    import random
    from datetime import timedelta

    from breadsched.gen.engine.periods import ReportingPeriod
    from breadsched.gen.lib import Money, PeriodType, Recurrence, ScheduledSplit
    from breadsched.gen.lib import ScheduledTransaction as Scheduled
    from breadsched.gen.services.plan import PlanQuery, query_plan

    picks = random.Random(52)
    today = date(2026, 12, 30)
    db = DbSQLite.create_memory()
    try:
        with db.transaction("chart") as txn:
            checking = Account(name="Checking", atype=AccountType.BANK)
            db.add_account(checking, txn)
            categories = []
            for number in range(40):
                account = Account(name=f"Category {number}", atype=AccountType.EXPENSE)
                db.add_account(account, txn)
                categories.append(account.handle)
                every = 3 if number % 2 else 12
                estimate = Scheduled(
                    name=f"Estimate {number}",
                    recurrence=Recurrence(PeriodType.MONTH, every, start=date(2024, 1, 1)),
                    splits=[
                        ScheduledSplit(account.handle, Money(100 * every)),
                        ScheduledSplit(checking.handle, Money(-100 * every)),
                    ],
                )
                estimate.placeholder = True
                db.add_scheduled(estimate, txn)
        with db.transaction("history") as txn:
            for day in range(730):
                for _ in range(8):
                    db.add_transaction(
                        Transaction.simple(
                            today - timedelta(days=day),
                            "Store",
                            picks.choice(categories),
                            checking.handle,
                            f"{picks.randint(1, 60)}.00",
                        ),
                        txn,
                    )
        start = perf_counter()
        result = query_plan(
            db,
            PlanQuery(
                start=date(2026, 1, 1),
                end=date(2027, 12, 31),
                period=ReportingPeriod.WEEK,
                today=today,
            ),
        ).value
        elapsed = perf_counter() - start
        assert result is not None and len(result.report.activity.periods) == 105
    finally:
        db.close()
    assert elapsed < 8.0, f"a Plan of 105 weeks took {elapsed:.2f}s to calculate"


@pytest.mark.performance
def test_entering_a_transaction_in_a_long_register_is_quick():
    """#319: one save read the account's whole ledger twice (seconds on long books)."""
    import random
    from datetime import timedelta

    from breadsched.gui.register_sheet import RegisterSheet

    picks = random.Random(319)
    db = DbSQLite.create_memory()
    try:
        with db.transaction("chart") as txn:
            root = Account(name="Root", atype=AccountType.ROOT)
            db.add_account(root, txn)
            checking = Account(name="Checking", atype=AccountType.BANK, parent=root.handle)
            db.add_account(checking, txn)
            categories = []
            for number in range(20):
                account = Account(
                    name=f"Category {number}", atype=AccountType.EXPENSE, parent=root.handle
                )
                db.add_account(account, txn)
                categories.append(account.handle)
        with db.transaction("history") as txn:
            day = date(2021, 1, 1)
            while day <= date(2026, 10, 15):
                for _ in range(8):
                    db.add_transaction(
                        Transaction.simple(
                            day,
                            f"Store {picks.randint(1, 300)}",
                            picks.choice(categories),
                            checking.handle,
                            f"{picks.randint(1, 150)}.00",
                        ),
                        txn,
                    )
                day += timedelta(days=1)
        sheet = RegisterSheet(db, checking.handle, today=date(2026, 10, 15))
        assert len(sheet.ledger_rows) > 16_000
        timings = []
        for number in range(3):
            sheet.to_blank()
            for column, text in (
                ("description", f"Corner store {number}"),
                ("transfer", "Category 3"),
                ("decrease", "12.34"),
            ):
                sheet.column = column
                sheet.set_text(text)
            start = perf_counter()
            assert sheet.enter(), sheet.message
            timings.append(perf_counter() - start)
    finally:
        db.close()
    # Before #319 each save took about 3.6 seconds on this book.
    assert max(timings) < 0.75, f"saves took {[round(t, 3) for t in timings]}s"
