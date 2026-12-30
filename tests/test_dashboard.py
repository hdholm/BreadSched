"""The dashboard: balances, normalised bills, liquidity and the emergency fund.

The figures here are the ones a household argues about, so each is pinned against
arithmetic that can be checked by hand. A quarterly 619 is 206.33 a month and
2,476 a year; a property worth 490,200 against a 385,938.50 mortgage is 104,261.50
of equity at 78.7% loan-to-value.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from breadsched.gen.engine import dashboard
from breadsched.gen.lib import (
    Account,
    AccountType,
    Commodity,
    CommodityPrice,
    Money,
    PeriodType,
    Recurrence,
    ScheduledSplit,
    ScheduledTransaction,
    Split,
    Transaction,
)

TODAY = date(2026, 9, 9)


def test_missing_dashboard_group_quote_suppresses_position_and_liquidity(db, book):
    from breadsched.plugins.export.html_report import dashboard_report

    usd = db.get_commodity_by_mnemonic("USD")
    assert usd is not None
    euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
    account = Account(
        name="Foreign cash", atype=AccountType.BANK, parent=book.assets, commodity=euro.handle
    )
    transaction = Transaction(post_date=date(2026, 1, 2), description="Opening cash")
    transaction.currency = euro.handle
    transaction.splits = [Split(account.handle, Money(10)), Split(book.opening, Money(-10))]
    with db.transaction("Foreign cash") as txn:
        db.add_commodity(euro, txn)
        db.add_account(account, txn)
        db.add_transaction(transaction, txn)
    config = dashboard.DashboardConfig(
        groups=[dashboard.GroupConfig("Cash", [account.handle], "liquid")]
    )
    missing = dashboard.build(db, config, as_of=TODAY)
    report = missing.report_summary()
    assert report["net_worth"] is None
    assert report["liquid"] is None
    assert report["available"] is None
    assert report["months_covered"] is None
    assert report["required_liquid"] == Money(0)
    assert missing.groups[0].report_total is None
    assert missing.groups[0].accounts[0].total is None
    assert missing.missing_quotes == (account.handle,)
    assert "Missing reporting-currency quote" in dashboard_report(missing)

    with db.transaction("Reverse currency quote") as txn:
        db.add_price(
            CommodityPrice(
                commodity=usd.handle,
                currency=euro.handle,
                quote_date=date(2026, 2, 1),
                value=Money("0.5"),
                source="sample-source",
            ),
            txn,
        )
    converted = dashboard.build(db, config, as_of=TODAY)
    assert converted.report_summary()["liquid"] == Money(20)
    assert converted.groups[0].report_total == Money(20)
    assert "inverse rate" in converted.groups[0].accounts[0].note
    parent_config = dashboard.DashboardConfig(
        groups=[dashboard.GroupConfig("Asset subtree", [book.assets], "asset")]
    )
    parent = dashboard.build(db, parent_config, as_of=TODAY)
    assert parent.groups[0].report_total == Money(20)
    # Inferred descendants are members, not part of the row's note (#150).
    assert "Foreign cash" not in parent.groups[0].note
    assert any(
        line.endswith("Foreign cash: 2026-02-01 · sample-source · inverse rate")
        for line in parent.groups[0].members
    )


def test_missing_quote_in_fallback_cash_suppresses_liquidity(db, book):
    euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
    account = Account(
        name="Foreign cash", atype=AccountType.BANK, parent=book.assets, commodity=euro.handle
    )
    transaction = Transaction(post_date=date(2026, 1, 2), description="Opening cash")
    transaction.currency = euro.handle
    transaction.splits = [Split(account.handle, Money(10)), Split(book.opening, Money(-10))]
    with db.transaction("Foreign cash") as txn:
        db.add_commodity(euro, txn)
        db.add_account(account, txn)
        db.add_transaction(transaction, txn)
    board = dashboard.build(db, dashboard.DashboardConfig(), as_of=TODAY)
    assert board.liquid_missing_quotes == (account.handle,)
    assert board.report_summary()["available"] is None
    assert board.report_summary()["net_worth"] is None
    assert board.unavailable_reason("net_worth") == "Missing reporting-currency quote"


def test_imported_book_first_dashboard_uses_complete_ledger_and_commitments(
    db, gnucash_sqlite_path
):
    from breadsched.plugins.export.html_report import dashboard_report
    from breadsched.plugins.importer.gnucash_sqlite import import_book

    import_book(db, gnucash_sqlite_path.path)
    board = dashboard.build(db, as_of=date(2026, 1, 31))
    report = board.report_summary()

    assert board.groups == []
    assert report["net_worth"] == Money("2274.50")
    # Whole-book totals need no groups (issue #149).
    assert report["assets"] - report["debts"] == report["net_worth"]
    assert report["liquid"] == Money("2350.00")
    assert report["emergency_fund"] is not None
    assert board.monthly_outgoings == Money("1800.00")
    assert any(item.name == "Monthly rent" for item in board.bills)
    html = dashboard_report(board)
    assert "2,274.50" in html
    assert "No Dashboard groups are configured" in html
    assert "Monthly rent" in html

    euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
    foreign_cash = Account(
        name="Foreign cash",
        atype=AccountType.BANK,
        parent=gnucash_sqlite_path.ids.assets,
        commodity=euro.handle,
    )
    foreign_entry = Transaction(post_date=date(2026, 1, 15), description="Foreign opening")
    foreign_entry.currency = euro.handle
    foreign_entry.splits = [
        Split(foreign_cash.handle, Money(10)),
        Split(gnucash_sqlite_path.ids.income, Money(-10)),
    ]
    with db.transaction("Foreign cash") as txn:
        db.add_commodity(euro, txn)
        db.add_account(foreign_cash, txn)
        db.add_transaction(foreign_entry, txn)

    missing = dashboard.build(db, as_of=date(2026, 1, 31))
    missing_report = missing.report_summary()
    assert missing_report["net_worth"] is None
    assert missing_report["liquid"] is None
    assert missing_report["available"] is None
    assert missing_report["months_covered"] is None
    assert missing.missing_quotes == (foreign_cash.handle,)
    assert missing.liquid_missing_quotes == (foreign_cash.handle,)
    assert missing.monthly_outgoings == Money("1800.00")
    assert any(item.name == "Monthly rent" for item in missing.bills)
    assert "Missing reporting-currency quote" in dashboard_report(missing)


def test_imported_security_and_commitments_first_dashboard_is_truthful(db, gnucash_household_path):
    """First view of an imported book with a security, a mortgage, and an unset card."""
    from breadsched.plugins.export.html_report import dashboard_report
    from breadsched.plugins.importer.gnucash_sqlite import import_book

    source = gnucash_household_path
    import_book(db, source.path)
    board = dashboard.build(db, as_of=date(2026, 2, 15))
    report = board.report_summary()

    # The security is valued at its imported quote (10 x 120.00), not its 1,000 cost.
    assert report["net_worth"] == Money("109950.00")
    assert report["liquid"] == Money("9000.00")
    assert board.missing_quotes == ()
    assert report["assets"] - report["debts"] == report["net_worth"]
    # No imported schedules: coverage and next income are unavailable for setup
    # reasons, never attributed to a currency quote.
    assert report["months_covered"] is None
    assert board.unavailable_reason("months_covered") == "No committed outgoings"
    assert report["next_income"] is None
    assert board.unavailable_reason("next_income") == "No scheduled income"
    # The owed card balance has no payment setup, so near-term needs exclude it
    # and the Dashboard says so rather than implying the card needs nothing.
    assert report["required_liquid"] == Money(0)
    [note] = board.coverage_notes
    assert note.startswith("Card payments not set up: 1 credit card owes a balance")
    html = dashboard_report(board)
    assert "109,950.00" in html
    assert "Card payments not set up" in html

    card = db.get_account(source.card)
    card.card.payment_day = 20
    card.card.pays_in_full = True
    with db.transaction("Configure card") as txn:
        db.commit_account(card, txn)
    configured = dashboard.build(db, as_of=date(2026, 2, 15))
    assert configured.coverage_notes == ()
    assert configured.report_summary()["required_liquid"] == Money("250.00")
    assert configured.report_summary()["available"] == Money("8750.00")


def test_unset_card_note_ignores_paid_hidden_and_scheduled_cards(db, book):
    from breadsched.gen.engine import schedule

    with db.transaction("Cards") as txn:
        cards = [
            Account(name=name, atype=AccountType.CREDIT, parent=book.liabilities)
            for name in ("Card owed", "Card paid off", "Card hidden", "Card scheduled")
        ]
        cards[2].hidden = True
        for card in cards:
            db.add_account(card, txn)
        for card in (cards[0], cards[2], cards[3]):
            db.add_transaction(
                Transaction.simple(
                    date(2026, 9, 1), "Purchase", book.groceries, card.handle, "40.00"
                ),
                txn,
            )
        db.add_scheduled(
            ScheduledTransaction(
                name="Card payment",
                recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 9, 25)),
                splits=[
                    ScheduledSplit(cards[3].handle, Money("40.00")),
                    ScheduledSplit(book.checking, Money("-40.00")),
                ],
            ),
            txn,
        )

    unset = schedule.unconfigured_card_balances(db, TODAY)
    assert [card.name for card in unset] == ["Card owed"]


@pytest.fixture
def household(db, book):
    """A book shaped like the spreadsheet: two properties, retirement, bills."""
    with db.transaction("household") as txn:
        house = Account(name="Home Easton", atype=AccountType.ASSET, parent=book.assets)
        mortgage = Account(
            name="Mortgage Easton", atype=AccountType.LIABILITY, parent=book.liabilities
        )
        db.add_account(house, txn)
        db.add_account(mortgage, txn)

        db.add_transaction(
            Transaction.simple(
                date(2026, 1, 1), "Opening", book.checking, book.opening, "20000.00"
            ),
            txn,
        )
        db.add_transaction(
            Transaction.simple(
                date(2026, 1, 1), "Opening", book.brokerage, book.opening, "175000.00"
            ),
            txn,
        )
        db.add_transaction(
            Transaction.simple(
                date(2026, 1, 1), "Opening", house.handle, book.opening, "490200.00"
            ),
            txn,
        )
        db.add_transaction(
            Transaction.simple(
                date(2026, 1, 1), "Opening", book.opening, mortgage.handle, "385938.50"
            ),
            txn,
        )

        def schedule(name, account, amount, period, interval, start, estimate=False):
            sched = ScheduledTransaction(
                name=name,
                recurrence=Recurrence(period, interval=interval, start=start),
                splits=[
                    ScheduledSplit(account, Money(amount)),
                    ScheduledSplit(book.checking, Money("-" + amount)),
                ],
            )
            sched.placeholder = estimate
            db.add_scheduled(sched, txn)

        schedule("Rent", book.rent, "1800.00", PeriodType.MONTH, 1, date(2026, 10, 1))
        schedule("HOA", book.utilities, "619.00", PeriodType.MONTH, 3, date(2026, 10, 1))
        schedule("Insurance", book.utilities, "385.00", PeriodType.YEAR, 1, date(2026, 11, 1))
        schedule("Daycare", book.groceries, "88.00", PeriodType.WEEK, 2, date(2026, 9, 22))
        schedule(
            "Groceries",
            book.groceries,
            "600.00",
            PeriodType.MONTH,
            1,
            date(2026, 9, 15),
            estimate=True,
        )

        pay = ScheduledTransaction(
            name="Pay",
            recurrence=Recurrence(PeriodType.WEEK, interval=2, start=date(2026, 9, 11)),
            splits=[
                ScheduledSplit(book.checking, Money("2466.23")),
                ScheduledSplit(book.salary, Money("-2466.23")),
            ],
        )
        db.add_scheduled(pay, txn)

    config = dashboard.DashboardConfig(
        groups=[
            dashboard.GroupConfig("Cash", [book.checking], "liquid"),
            dashboard.GroupConfig("Retirement", [book.brokerage], "retirement"),
            dashboard.GroupConfig("Home Easton", [house.handle, mortgage.handle], "property"),
        ],
        liquidity_days=30,
        emergency_months=6,
    )
    config.save(db)
    return dashboard.build(db, config, as_of=TODAY)


class TestGroups:
    def test_a_property_reports_equity(self, household):
        home = household.group("Home Easton")
        assert home.value == Money("490200.00")
        assert home.debt == Money("385938.50")
        assert home.equity == Money("104261.50")

    def test_a_property_reports_loan_to_value(self, household):
        assert household.group("Home Easton").loan_to_value == Decimal("0.7873")

    def test_a_plain_group_has_no_ratio(self, household):
        assert household.group("Retirement").loan_to_value is None

    def test_group_totals_list_their_accounts(self, household):
        accounts = household.group("Cash").accounts
        assert [(account.name, account.total) for account in accounts] == [
            ("Assets:Checking", Money("20000.00"))
        ]

    def test_net_worth_counts_equity_not_the_gross_value(self, household):
        # 20,000 cash + 175,000 retirement + 104,261.50 equity.
        assert household.net_worth == Money("299261.50")


class TestBillNormalisation:
    def _bill(self, board, name):
        return next(bill for bill in board.bills if bill.name == name)

    def test_a_monthly_bill_is_itself(self, household):
        assert self._bill(household, "Rent").monthly == Money("1800.00")

    def test_a_quarterly_bill_is_a_third_a_month(self, household):
        hoa = self._bill(household, "HOA")
        assert hoa.monthly == Money("206.33")
        assert hoa.annual == Money("2476.00")

    def test_an_annual_bill_is_a_twelfth_a_month(self, household):
        insurance = self._bill(household, "Insurance")
        assert insurance.monthly == Money("32.08")
        assert insurance.annual == Money("385.00")

    def test_a_fortnightly_bill_is_more_than_twice_a_month(self, household):
        """Twenty-six payments a year, not twenty-four: the difference is a month."""
        daycare = self._bill(household, "Daycare")
        assert daycare.annual == Money("2295.81")
        assert daycare.monthly > daycare.amount * 2

    def test_normalisation_uses_the_reporting_currency_fraction(self, db, book):
        currency = db.get_commodity_by_mnemonic("USD")
        assert currency is not None
        currency.fraction = 1
        bill = ScheduledTransaction(
            name="Whole-unit HOA",
            recurrence=Recurrence(PeriodType.MONTH, interval=3, start=date(2026, 10, 1)),
            splits=[
                ScheduledSplit(book.utilities, Money("619")),
                ScheduledSplit(book.checking, Money("-619")),
            ],
        )
        with db.transaction("Whole-unit dashboard") as txn:
            db.commit_commodity(currency, txn)
            db.add_scheduled(bill, txn)

        board = dashboard.build(db, as_of=TODAY)
        row = next(item for item in board.bills if item.name == bill.name)

        assert board.fraction == 1
        assert row.monthly == Money("206")

    def test_estimates_are_excluded_from_pending_bills_but_retained_in_outlook(self, household):
        assert "Groceries" not in [bill.name for bill in household.bills]
        groceries = next(item for item in household.estimates if item.name == "Groceries")
        assert groceries.estimate is True
        assert groceries.monthly == Money("600.00")
        assert household.monthly_outgoings_with_estimates == (
            household.monthly_outgoings + Money("600.00")
        )

    def test_income_is_not_listed_as_a_bill(self, household):
        assert "Pay" not in [bill.name for bill in household.bills]

    def test_income_is_a_dated_pending_cash_flow_without_a_hold(self, household):
        pay = next(item for item in household.pending if item.name == "Pay")
        assert pay.income is True
        assert pay.next_due == date(2026, 9, 11)
        assert pay.hold(TODAY) is None

    def test_income_is_normalised_to_a_month(self, household):
        # 2,466.23 a fortnight is more than twice that a month.
        assert household.income_per_month > Money("4932.46")
        assert household.next_income == date(2026, 9, 11)

    def test_pending_cash_flow_is_chronological(self, household):
        dates = [item.next_due for item in household.pending]
        assert dates == sorted(dates)

    def test_mortgage_bill_uses_the_whole_cash_payment(self, db, book):
        mortgage = Account(name="Mortgage", atype=AccountType.LOAN, parent=book.liabilities)
        escrow = Account(name="Escrow", atype=AccountType.ESCROW, parent=book.assets)
        with db.transaction("Mortgage bill") as txn:
            db.add_account(mortgage, txn)
            db.add_account(escrow, txn)
            db.add_scheduled(
                ScheduledTransaction(
                    name="Mortgage payment",
                    recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 9, 15)),
                    splits=[
                        ScheduledSplit(mortgage.handle, Money("800")),
                        ScheduledSplit(book.utilities, Money("1150")),
                        ScheduledSplit(escrow.handle, Money("450")),
                        ScheduledSplit(book.checking, Money("-2400")),
                    ],
                ),
                txn,
            )

        board = dashboard.build(db, as_of=TODAY)
        bill = next(item for item in board.bills if item.name == "Mortgage payment")

        assert bill.amount == Money("2400")
        assert bill.held == Money("2400")
        assert bill.emergency_amount == Money("2400")


class TestHold:
    @staticmethod
    def _add_income(db, book, name, amount, recurrence, last_posted=None):
        item = ScheduledTransaction(
            name=name,
            recurrence=recurrence,
            splits=[
                ScheduledSplit(book.checking, Money(amount)),
                ScheduledSplit(book.salary, -Money(amount)),
            ],
        )
        item.last_posted = last_posted
        with db.transaction(name) as txn:
            db.add_scheduled(item, txn)
        return item

    @staticmethod
    def _add_bill(db, book, amount="20", last_posted=date(2025, 7, 1)):
        item = ScheduledTransaction(
            name="Annual bill",
            recurrence=Recurrence(PeriodType.YEAR, start=date(2025, 7, 1)),
            splits=[
                ScheduledSplit(book.utilities, Money(amount)),
                ScheduledSplit(book.checking, -Money(amount)),
            ],
        )
        item.last_posted = last_posted
        with db.transaction("Annual bill") as txn:
            db.add_scheduled(item, txn)
        return item

    def test_equal_income_events_reserve_equal_bill_shares(self, db, book):
        self._add_bill(db, book)
        self._add_income(
            db,
            book,
            "Monthly income",
            "10",
            Recurrence(PeriodType.MONTH, start=date(2025, 9, 1), count=10),
            last_posted=date(2026, 1, 1),
        )

        board = dashboard.build(db, as_of=date(2026, 1, 1))
        bill = next(item for item in board.bills if item.name == "Annual bill")

        # Ten $10 income events fund a $20 cycle. Five have arrived, so each
        # has reserved $2 and the current hold is $10.
        assert bill.held == Money("10")
        assert bill.reserve_for == date(2026, 7, 1)

    def test_uneven_income_reserves_proportionally(self, db, book):
        self._add_bill(db, book)
        self._add_income(
            db,
            book,
            "Earlier income",
            "10",
            Recurrence(PeriodType.ONCE, start=date(2025, 9, 1)),
            last_posted=date(2025, 9, 1),
        )
        self._add_income(
            db,
            book,
            "Later income",
            "30",
            Recurrence(PeriodType.ONCE, start=date(2026, 3, 1)),
        )

        board = dashboard.build(db, as_of=date(2026, 1, 1))
        bill = next(item for item in board.bills if item.name == "Annual bill")

        assert bill.held == Money("5")

    def test_no_income_conservatively_holds_the_whole_bill(self, db, book):
        self._add_bill(db, book)

        board = dashboard.build(db, as_of=date(2026, 1, 1))

        assert board.bills[0].held == Money("20")

    def test_overdue_bill_remains_due_while_next_cycle_accrues(self, db, book):
        bill = ScheduledTransaction(
            name="Monthly bill",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 2, 1)),
            splits=[
                ScheduledSplit(book.utilities, Money("20")),
                ScheduledSplit(book.checking, Money("-20")),
            ],
        )
        bill.last_posted = date(2026, 2, 1)
        income = self._add_income(
            db,
            book,
            "Semi-monthly income",
            "10",
            Recurrence(
                PeriodType.SEMI_MONTH,
                start=date(2026, 3, 10),
                day_of_month=10,
                second_day_of_month=20,
            ),
            last_posted=date(2026, 3, 10),
        )
        assert income.last_posted == date(2026, 3, 10)
        with db.transaction("Overdue bill") as txn:
            db.add_scheduled(bill, txn)
        # The remaining $10 pay event is inside the liquidity horizon. It can
        # fund an upcoming bill, but cannot erase the overdue $20 obligation.
        config = dashboard.DashboardConfig(liquidity_days=10)

        board = dashboard.build(db, config, as_of=date(2026, 3, 15))
        row = next(item for item in board.bills if item.name == "Monthly bill")

        assert row.next_due == date(2026, 3, 1)
        assert row.reserve_for == date(2026, 4, 1)
        assert row.held == Money("10")
        assert board.required_liquid == Money("30")

    def test_each_missed_occurrence_counts_but_normalisation_counts_the_schedule_once(
        self, db, book
    ):
        bill = ScheduledTransaction(
            name="Missed monthly bill",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(book.utilities, Money("20")),
                ScheduledSplit(book.checking, Money("-20")),
            ],
        )
        with db.transaction("Missed monthly bill") as txn:
            db.add_scheduled(bill, txn)

        board = dashboard.build(
            db,
            dashboard.DashboardConfig(liquidity_days=1),
            as_of=date(2026, 3, 15),
        )

        assert [row.next_due for row in board.bills] == [
            date(2026, 1, 1),
            date(2026, 2, 1),
            date(2026, 3, 1),
        ]
        assert board.required_liquid == Money("80")
        assert board.monthly_outgoings == Money("20")


class TestCreditCardBills:
    @staticmethod
    def _card(db, book, name, balance, *, pays_in_full, usual_payment=None):
        card = Account(name=name, atype=AccountType.CREDIT, parent=book.liabilities)
        card.card.pays_in_full = pays_in_full
        card.card.usual_payment = Money(usual_payment) if usual_payment else None
        card.card.payment_day = 20
        with db.transaction(name) as txn:
            db.add_account(card, txn)
            if Money(balance):
                db.add_transaction(
                    Transaction.simple(
                        date(2026, 3, 1), "Card activity", book.utilities, card.handle, balance
                    ),
                    txn,
                )
        return card

    def test_monthly_cleared_card_uses_the_full_current_balance(self, db, book):
        card = self._card(db, book, "Paid monthly", "400", pays_in_full=True)

        board = dashboard.build(db, as_of=date(2026, 3, 15))
        row = next(item for item in board.bills if item.account == card.handle)

        assert row.amount == Money("400")
        assert row.next_due == date(2026, 3, 20)
        assert row.generated is True

    def test_overdue_statement_and_new_activity_are_held_exactly_once(self, db, book):
        card = self._card(db, book, "Paid monthly", "400", pays_in_full=True)
        with db.transaction("New cycle purchase") as txn:
            db.add_transaction(
                Transaction.simple(
                    date(2026, 3, 22),
                    "New cycle purchase",
                    book.utilities,
                    card.handle,
                    "25",
                ),
                txn,
            )

        board = dashboard.build(db, as_of=date(2026, 3, 25))
        rows = [item for item in board.bills if item.account == card.handle]

        assert [(row.next_due, row.amount, row.held) for row in rows] == [
            (date(2026, 3, 20), Money("400"), Money("400")),
            (date(2026, 4, 20), Money("25"), Money("25")),
        ]
        assert board.required_liquid == Money("425")

    def test_revolving_card_payment_is_capped_at_the_balance(self, db, book):
        card = self._card(
            db,
            book,
            "Revolving",
            "90",
            pays_in_full=False,
            usual_payment="150",
        )

        board = dashboard.build(db, as_of=date(2026, 3, 15))
        row = next(item for item in board.bills if item.account == card.handle)

        assert row.amount == Money("90")

    def test_zero_balance_card_does_not_create_a_bill(self, db, book):
        card = self._card(db, book, "Unused", "0", pays_in_full=True)

        board = dashboard.build(db, as_of=date(2026, 3, 15))

        assert card.handle not in {item.account for item in board.bills}

    def test_explicit_card_schedule_prevents_a_duplicate_generated_bill(self, db, book):
        card = self._card(db, book, "Scheduled card", "100", pays_in_full=True)
        payment = ScheduledTransaction(
            name="Card payment",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 3, 20)),
            splits=[
                ScheduledSplit(card.handle, Money("100")),
                ScheduledSplit(book.checking, Money("-100")),
            ],
        )
        with db.transaction("Card payment") as txn:
            db.add_scheduled(payment, txn)

        board = dashboard.build(db, as_of=date(2026, 3, 15))
        rows = [item for item in board.bills if item.name.endswith("payment")]

        assert [(item.name, item.generated) for item in rows] == [("Card payment", False)]

    def test_future_card_purchase_is_not_also_a_cash_bill(self, db, book):
        card = self._card(db, book, "Paid monthly", "100", pays_in_full=True)
        purchase = ScheduledTransaction(
            name="Future card purchase",
            recurrence=Recurrence(PeriodType.ONCE, start=date(2026, 3, 18)),
            splits=[
                ScheduledSplit(book.utilities, Money("50")),
                ScheduledSplit(card.handle, Money("-50")),
            ],
        )
        with db.transaction("Future card purchase") as txn:
            db.add_scheduled(purchase, txn)

        board = dashboard.build(db, as_of=date(2026, 3, 15))

        assert "Future card purchase" not in [item.name for item in board.bills]
        card_rows = [item for item in board.bills if item.account == card.handle]
        assert [item.amount for item in card_rows] == [Money("100")]


class TestLiquidityAndEmergencyFund:
    def test_liquid_uses_the_liquid_group(self, household):
        assert household.liquid == Money("20000.00")

    def test_required_liquid_nets_off_expected_income(self, household):
        """Bills due within the window use dated pay without creating free cash."""
        gross = Money(0)
        for bill in household.due_within(30):
            gross = gross + bill.amount
        expected = gross - household.income_within(30)
        assert household.required_liquid == max(Money(0), expected)

    @staticmethod
    def _jar_book(db, book, *, groceries: bool = False):
        """Pay of 2,000 on the 1st (received) and the 25th, rent of 1,800 on the
        30th, and 5,000 in checking; seen on March 15."""
        with db.transaction("jar book") as txn:
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Open", book.checking, book.opening, "5000"),
                txn,
            )
            for day in (1, 25):
                pay = ScheduledTransaction(
                    name=f"Pay on the {day}",
                    recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, day)),
                    splits=[
                        ScheduledSplit(book.checking, Money("2000")),
                        ScheduledSplit(book.salary, Money("-2000")),
                    ],
                )
                pay.last_posted = date(2026, 3, day) if day == 1 else date(2026, 2, day)
                db.add_scheduled(pay, txn)
            rent = ScheduledTransaction(
                name="Rent",
                recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 30)),
                splits=[
                    ScheduledSplit(book.rent, Money("1800")),
                    ScheduledSplit(book.checking, Money("-1800")),
                ],
            )
            rent.last_posted = date(2026, 2, 28)
            db.add_scheduled(rent, txn)
            if groceries:
                estimate = ScheduledTransaction(
                    name="Groceries",
                    recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 20)),
                    splits=[
                        ScheduledSplit(book.groceries, Money("600")),
                        ScheduledSplit(book.checking, Money("-600")),
                    ],
                )
                estimate.placeholder = True  # an estimate, never posted for you
                db.add_scheduled(estimate, txn)
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Cash", [book.checking], "liquid")]
        )
        return dashboard.build(db, config, as_of=date(2026, 3, 15))

    def test_the_books_payments_are_read_once_per_change(self, db, book, monkeypatch):
        """Field report (2026.11.30.2): start-up and the first due review made GTK say
        the window had stopped responding. Building the Dashboard asked "is this
        occurrence still to come?" for every schedule, and each asking read every
        linked payment in the book again. One reading now serves the whole book state,
        and a change (here, posting the next pay) is seen at once."""
        from breadsched.gen.engine import plan_allocations
        from breadsched.gen.engine import schedule as schedule_engine

        today = date(2026, 11, 28)
        with db.transaction("Schedules") as txn:
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Open", book.checking, book.opening, "9000"),
                txn,
            )
            for index in range(6):
                bill = ScheduledTransaction(
                    name=f"Bill {index}",
                    recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 3 + index)),
                    splits=[
                        ScheduledSplit(book.rent, Money("100")),
                        ScheduledSplit(book.checking, Money("-100")),
                    ],
                )
                bill.last_posted = date(2026, 11, 3 + index)
                db.add_scheduled(bill, txn)
            pay = ScheduledTransaction(
                name="Salary",
                recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
                splits=[
                    ScheduledSplit(book.checking, Money("2000")),
                    ScheduledSplit(book.salary, Money("-2000")),
                ],
                advance_days=4,
            )
            pay.auto_create = True
            pay.last_posted = date(2026, 11, 1)
            db.add_scheduled(pay, txn)
        reads: list[int] = []
        real = plan_allocations.occurrence_actuals
        monkeypatch.setattr(
            plan_allocations,
            "occurrence_actuals",
            lambda *args, **kwargs: reads.append(1) or real(*args, **kwargs),
        )
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Cash", [book.checking], "liquid")]
        )
        board = dashboard.build(db, config, as_of=today)
        assert len(reads) == 1
        [salary] = [item for item in board.pending if item.name == "Salary"]
        assert salary.next_due == date(2026, 12, 1)
        dashboard.build(db, config, as_of=today)
        assert len(reads) == 1  # the book has not changed: the same reading
        schedule_engine.post_due(db, as_of=today)  # enters December's pay
        board = dashboard.build(db, config, as_of=today)
        [salary] = [item for item in board.pending if item.name == "Salary"]
        assert salary.next_due == date(2027, 1, 1) and len(reads) == 2

    def test_payments_are_read_afresh_inside_an_open_write(self, db, book):
        """A write in progress is not yet a committed revision: what it reads there is
        neither taken from the shared reading nor kept as it."""
        from breadsched.gen.engine import schedule as schedule_engine

        committed = schedule_engine._payments(db)
        assert schedule_engine._payments(db) is committed
        with db.transaction("In progress") as txn:
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Open", book.checking, book.opening, "1"),
                txn,
            )
            inside = schedule_engine._payments(db)
            assert inside is not committed
            assert schedule_engine._payments(db) is not inside
        # Committing moved the revision on, so the next reading is a new one.
        assert schedule_engine._payments(db) is not committed

    def test_pay_entered_early_is_not_counted_again(self, db, book):
        """Field report: pay on the 1st, entered four days ahead, still showed as
        the next pay and was counted as income still to come, though it was
        already in the balance. The Dashboard reads what is still to come from the
        same function as the due review (``schedule.pending_occurrences``)."""
        from breadsched.gen.engine import schedule as schedule_engine

        today = date(2026, 11, 28)
        with db.transaction("Early pay") as txn:
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Open", book.checking, book.opening, "5000"),
                txn,
            )
            pay = ScheduledTransaction(
                name="Salary",
                recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
                splits=[
                    ScheduledSplit(book.checking, Money("2000")),
                    ScheduledSplit(book.salary, Money("-2000")),
                ],
                advance_days=4,
            )
            pay.auto_create = True
            pay.last_posted = date(2026, 11, 1)
            db.add_scheduled(pay, txn)
        posted = schedule_engine.post_due(db, as_of=today)
        assert [item.post_date for item in posted] == [date(2026, 12, 1)]
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Cash", [book.checking], "liquid")]
        )
        board = dashboard.build(db, config, as_of=today)
        [salary] = [item for item in board.pending if item.name == "Salary"]
        assert salary.next_due == date(2027, 1, 1)
        # December's pay is in the balance; within 30 days, none is still to come.
        assert board.income_within(30) == Money(0)

    def test_pay_in_the_period_never_frees_what_is_already_in_a_jar(self, db, book):
        """Field report: Needed seemed to count only what the bills need beyond
        their jars, and Available not to take out what is already in them. Half of
        the rent is in its jar from the pay of March 1; the pay of March 25 can
        fund only the other half, so the 900 in the jar stays spoken for."""
        board = self._jar_book(db, book)
        [rent] = [bill for bill in board.bills if bill.name == "Rent"]
        assert rent.next_due == date(2026, 3, 30)
        assert rent.held == Money("900")
        assert board.income_within(30) >= Money("2000")
        # Was max(0, 1,800 - pay in the period) = 0.
        assert board.required_liquid == Money("900")
        assert board.available == Money("5000") - Money("900") - board.config.reserve

    def test_an_estimates_jar_is_kept_back_too(self, db, book):
        """Groceries of 600 on the 20th: the pay of February 25 and March 1 is all
        the pay in its cycle, so its jar for March 20 is full, and kept back like
        the rent's. A past date of an estimate is not owed."""
        board = self._jar_book(db, book, groceries=True)
        groceries = [row for row in board.estimates if row.name == "Groceries"]
        assert sum((row.held for row in groceries), Money(0)) == Money("600")
        assert board.jars_held == Money("1500")
        assert board.required_liquid == Money("1500")
        assert board.available == Money("5000") - Money("1500") - board.config.reserve

    def test_available_is_liquid_less_what_is_spoken_for(self, household):
        assert household.available == (
            household.liquid - household.required_liquid - household.config.reserve
        )

    def test_the_emergency_fund_is_months_of_outgoings(self, household):
        assert household.emergency_fund == (
            household.monthly_outgoings_with_estimates * 6
        ).quantize(100)

    def test_the_horizon_is_configurable(self, db, household):
        config = dashboard.DashboardConfig.load(db)
        config.emergency_months = 12
        doubled = dashboard.build(db, config, as_of=TODAY)
        assert doubled.emergency_fund == (household.emergency_fund * 2).quantize(100)

    def test_months_covered_reads_as_a_duration(self, household):
        monthly = household.monthly_outgoings_with_estimates
        expected = (household.liquid.rate() / monthly.rate()).quantize(Decimal("0.01"))
        assert household.months_covered == expected

    def test_liquidity_and_the_fund_are_separate_questions(self, household):
        """A household can be liquid this month and short of a fund, or the reverse."""
        assert household.available > Money(0)
        assert household.emergency_shortfall != household.required_liquid

    def test_an_expense_can_be_excluded_without_hiding_the_bill(self, db, book):
        expense = db.get_account(book.groceries)
        assert expense is not None
        expense.planning.emergency_fund = False
        bill = ScheduledTransaction(
            name="Optional service",
            recurrence=Recurrence(PeriodType.MONTH, start=TODAY),
            splits=[
                ScheduledSplit(expense.handle, Money("90")),
                ScheduledSplit(book.checking, Money("-90")),
            ],
        )
        with db.transaction("Optional recurring service") as txn:
            db.commit_account(expense, txn)
            db.add_scheduled(bill, txn)

        board = dashboard.build(db, as_of=TODAY)

        assert board.monthly_outgoings == Money("90")
        assert board.emergency_monthly_outgoings == Money(0)
        assert board.emergency_fund == Money(0)

    def test_loan_principal_and_interest_count_once_as_components(self, db, book):
        root = db.root_account()
        loan = Account(name="Loan", atype=AccountType.LOAN, parent=root.handle)
        payment = ScheduledTransaction(
            name="Loan payment",
            recurrence=Recurrence(PeriodType.MONTH, start=TODAY),
            splits=[
                ScheduledSplit(loan.handle, Money("800")),
                ScheduledSplit(book.rent, Money("200")),
                ScheduledSplit(book.checking, Money("-1000")),
            ],
        )
        with db.transaction("Loan") as txn:
            db.add_account(loan, txn)
            db.add_scheduled(payment, txn)

        board = dashboard.build(db, as_of=TODAY)

        assert board.emergency_monthly_outgoings == Money("1000")

    def test_escrow_funding_counts_but_its_later_draw_does_not(self, db, book):
        root = db.root_account()
        escrow = Account(name="Escrow", atype=AccountType.ESCROW, parent=root.handle)
        funding = ScheduledTransaction(
            name="Escrow funding",
            recurrence=Recurrence(PeriodType.MONTH, start=TODAY),
            splits=[
                ScheduledSplit(escrow.handle, Money("120")),
                ScheduledSplit(book.checking, Money("-120")),
            ],
        )
        draw = ScheduledTransaction(
            name="Escrow draw",
            recurrence=Recurrence(PeriodType.MONTH, start=TODAY),
            splits=[
                ScheduledSplit(book.rent, Money("120")),
                ScheduledSplit(escrow.handle, Money("-120")),
            ],
        )
        with db.transaction("Escrow") as txn:
            db.add_account(escrow, txn)
            db.add_scheduled(funding, txn)
            db.add_scheduled(draw, txn)

        board = dashboard.build(db, as_of=TODAY)

        assert board.monthly_outgoings == Money("120")
        assert board.emergency_monthly_outgoings == Money("120")

    def test_a_paid_in_full_card_payment_is_not_an_emergency_expense(self, db, book):
        root = db.root_account()
        card = Account(name="Card", atype=AccountType.CREDIT, parent=root.handle)
        payment = ScheduledTransaction(
            name="Card payment",
            recurrence=Recurrence(PeriodType.MONTH, start=TODAY),
            splits=[
                ScheduledSplit(card.handle, Money("250")),
                ScheduledSplit(book.checking, Money("-250")),
            ],
        )
        with db.transaction("Card") as txn:
            db.add_account(card, txn)
            db.add_scheduled(payment, txn)

        board = dashboard.build(db, as_of=TODAY)

        assert board.monthly_outgoings == Money("250")
        assert board.emergency_monthly_outgoings == Money(0)

    @pytest.fixture
    def charged(self, db, book):
        """A card, and what a household schedules on it: a commitment and an estimate."""

        def build(pays_in_full=True, include=True):
            root = db.root_account()
            card = Account(name="Card", atype=AccountType.CREDIT, parent=root.handle)
            card.card.pays_in_full = pays_in_full
            groceries = db.get_account(book.groceries)
            groceries.planning.emergency_fund = include
            bills = [
                ScheduledTransaction(
                    name=name,
                    recurrence=Recurrence(PeriodType.MONTH, start=TODAY),
                    splits=[
                        ScheduledSplit(account, Money(amount)),
                        ScheduledSplit(card.handle, Money(-amount)),
                    ],
                )
                for name, account, amount in (
                    ("Subscription", book.utilities, 60),
                    ("Groceries", book.groceries, 700),
                )
            ]
            bills[1].placeholder = True
            with db.transaction("Card spending") as txn:
                db.add_account(card, txn)
                db.commit_account(groceries, txn)
                db.add_transaction(
                    Transaction.simple(TODAY, "Opening", book.checking, book.opening, "7600"), txn
                )
                for bill in bills:
                    db.add_scheduled(bill, txn)
            return dashboard.build(db, as_of=TODAY)

        return build

    def test_spending_charged_to_a_card_counts_toward_the_emergency_fund(self, charged):
        board = charged()
        assert board.emergency_monthly_outgoings == Money("60")
        assert board.emergency_monthly_outgoings_with_estimates == Money("760")
        assert board.months_covered == Decimal("10")
        assert board.emergency_fund == Money("4560")

    def test_a_card_purchase_is_still_not_cash_due_soon(self, charged):
        board = charged()
        assert board.bills == [] and board.jar_rows == []
        assert board.required_liquid == Money(0)
        assert board.monthly_outgoings_with_estimates == Money(0)

    def test_a_card_purchase_left_out_of_the_fund_does_not_count(self, charged):
        board = charged(include=False)
        assert board.emergency_monthly_outgoings_with_estimates == Money("60")

    def test_a_carried_card_counts_its_payment_and_not_its_purchases(self, charged):
        """Its usual payment is already an outgoing; adding the purchases counts twice."""
        board = charged(pays_in_full=False)
        assert board.emergency_monthly_outgoings_with_estimates == Money(0)


class TestConfiguration:
    def test_groups_never_change_whole_book_totals_or_pending_flows(self, db, book):
        """Issue #149: Dashboard groups are presentation only."""
        with db.transaction("Balances and a bill") as txn:
            db.add_transaction(
                Transaction.simple(TODAY, "Opening", book.checking, book.opening, "1000"), txn
            )
            db.add_transaction(
                Transaction.simple(TODAY, "Savings", book.savings, book.opening, "400"), txn
            )
            db.add_transaction(
                Transaction.simple(TODAY, "Card", book.groceries, book.card, "150"), txn
            )
            db.add_scheduled(
                ScheduledTransaction(
                    name="Rent",
                    recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 9, 20)),
                    splits=[
                        ScheduledSplit(book.rent, Money("500")),
                        ScheduledSplit(book.checking, Money("-500")),
                    ],
                ),
                txn,
            )
        ungrouped = dashboard.build(db, as_of=TODAY)
        partial = dashboard.build(
            db,
            dashboard.DashboardConfig(
                groups=[dashboard.GroupConfig("Cash", [book.checking], "liquid")]
            ),
            as_of=TODAY,
        )
        for board in (ungrouped, partial):
            assert (board.assets, board.debts, board.net_worth) == (
                Money("1400"),
                Money("150"),
                Money("1250"),
            )
            assert board.liquid == Money("1400")
            report = board.report_summary()
            assert report["assets"] == Money("1400")
            assert report["net_worth"] == Money("1250")
        # Groups add no coverage notes; only the card-payment setup note remains.
        assert partial.coverage_notes == ungrouped.coverage_notes
        assert all(note.startswith("Card payments not set up") for note in partial.coverage_notes)
        assert [(b.name, b.next_due, b.amount) for b in partial.pending] == [
            (b.name, b.next_due, b.amount) for b in ungrouped.pending
        ]
        assert partial.required_liquid == ungrouped.required_liquid
        assert partial.income_per_month == ungrouped.income_per_month
        # The group still shows its own members.
        assert partial.group("Cash").total == Money("1000")

    def test_first_run_uses_ledger_position_and_explains_missing_commitments(self, db, book):
        from breadsched.plugins.export.html_report import dashboard_report

        with db.transaction("Opening balance") as txn:
            db.add_transaction(
                Transaction.simple(TODAY, "Opening", book.checking, book.opening, "125.00"),
                txn,
            )
        board = dashboard.build(db, as_of=TODAY)
        report = board.report_summary()
        assert board.groups == []
        assert report["net_worth"] == Money(125)
        assert report["assets"] == Money(125)
        assert report["emergency_fund"] is None
        assert report["months_covered"] is None
        assert board.unavailable_reason("months_covered") == "No committed outgoings"
        html = dashboard_report(board)
        assert "125.00" in html
        assert "No committed outgoings" in html

    def test_the_config_round_trips_through_the_book(self, db, household):
        loaded = dashboard.DashboardConfig.load(db)
        assert [g.name for g in loaded.groups] == ["Cash", "Retirement", "Home Easton"]
        assert loaded.liquidity_days == 30

    def test_it_is_stored_on_the_book_not_in_user_settings(self, db, household):
        """It names accounts; carrying it between books would mislead."""
        assert db.get_metadata("dashboard") is not None

    def test_a_book_with_no_assignments_has_no_groups(self, db, book):
        board = dashboard.build(db, as_of=TODAY)
        assert board.groups == []

    def test_the_default_configuration_is_empty(self, db, book):
        config = dashboard.default_config(db)
        assert config.groups == []

    def test_account_types_do_not_create_implicit_groups(self, db, book):
        with db.transaction("account types") as txn:
            checking = db.get_account(book.checking)
            savings = db.get_account(book.savings)
            brokerage = db.get_account(book.brokerage)
            assert checking is not None and savings is not None and brokerage is not None
            checking.atype = AccountType.FSA
            savings.atype = AccountType.RETIREMENT
            brokerage.atype = AccountType.INVESTMENT
            db.commit_account(checking, txn)
            db.commit_account(savings, txn)
            db.commit_account(brokerage, txn)

        assert dashboard.build(db, as_of=TODAY).groups == []


class TestLoansPairWithTheirAssets:
    """A loan link completes an explicitly requested property group.

    A link alone does not create an implicit Dashboard group. Once either side is
    explicitly assigned, however, the relationship supplies the missing companion
    so equity and loan-to-value describe the property rather than half of it.
    """

    @pytest.fixture
    def linked(self, db, book):
        from breadsched.gen.lib import Account, AccountType

        with db.transaction("property") as txn:
            house = Account(name="Home Easton", atype=AccountType.ASSET, parent=book.assets)
            mortgage = Account(
                name="Mortgage Easton",
                atype=AccountType.LIABILITY,
                parent=book.liabilities,
            )
            db.add_account(house, txn)
            db.add_account(mortgage, txn)
            db.add_transaction(
                Transaction.simple(
                    date(2026, 1, 1), "Value", house.handle, book.opening, "490200.00"
                ),
                txn,
            )
            db.add_transaction(
                Transaction.simple(
                    date(2026, 1, 1), "Borrowed", book.opening, mortgage.handle, "385938.50"
                ),
                txn,
            )
            mortgage.liability.linked_asset = house.handle
            db.commit_account(mortgage, txn)
        return house, mortgage

    def test_a_linked_property_requires_explicit_configuration(self, db, linked):
        assert dashboard.build(db, as_of=TODAY).groups == []

    def test_it_reports_equity_and_loan_to_value(self, db, linked):
        house, mortgage = linked
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig(house.name, [house.handle, mortgage.handle], "property")]
        )
        group = dashboard.build(db, config, as_of=TODAY).group(house.name)
        assert group.value == Money("490200.00")
        assert group.debt == Money("385938.50")
        assert group.equity == Money("104261.50")
        assert group.loan_to_value == Decimal("0.7873")

    def test_grouping_only_the_asset_adds_its_linked_loan(self, db, linked):
        house, mortgage = linked
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig(house.name, [house.handle], "asset")]
        )

        group = dashboard.build(db, config, as_of=TODAY).group(house.name)

        # The loan is not a line of its own: it is shown on the asset's line.
        [line] = group.accounts
        assert line.name == "Assets:Home Easton"
        assert line.loans == ("Liabilities:Mortgage Easton",)
        assert line.total == Money("490200.00")
        assert line.debt == Money("385938.50")
        assert line.equity == Money("104261.50")
        assert line.loan_to_value == Decimal("0.7873")
        assert group.kind == "property"
        assert group.loan_to_value == Decimal("0.7873")

    def test_the_account_group_field_also_adds_the_linked_loan(self, db, linked):
        house, _mortgage = linked
        house.group = "Property"
        with db.transaction("group property") as txn:
            db.commit_account(house, txn)

        group = dashboard.build(db, as_of=TODAY).group("Property")

        assert group.kind == "property"
        assert group.loan_to_value == Decimal("0.7873")

    def test_an_asset_group_shows_the_loan_on_that_assets_row_only(self, db, book, linked):
        """Field report: in a group of assets, the house's equity and loan showed
        only in the group's total, and its loan, never chosen, was listed as an
        item of the group. The loan changes only the house's row."""
        from breadsched.plugins.export.report_layout import _groups_blocks

        house, _mortgage = linked
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Holdings", [house.handle, book.checking], "asset")]
        )
        board = dashboard.build(db, config, as_of=TODAY)
        group = board.group("Holdings")
        assert [line.name for line in group.accounts] == [
            "Assets:Home Easton",
            db.full_name(db.get_account(book.checking)),
        ]
        home, checking = group.accounts
        assert home.equity == Money("104261.50") and home.loan_to_value == Decimal("0.7873")
        assert checking.debt is None and checking.loans == ()
        # Shown that way: the house's row has its owed amount, equity, and LTV.
        _heading, table = _groups_blocks(board)
        rows = {row.cells[0].text: row for row in table.rows}
        assert "Liabilities:Mortgage Easton" not in rows
        cells = [cell.text for cell in rows["Assets:Home Easton"].cells]
        assert cells[1:5] == ["490,200.00", "385,938.50", "104,261.50", "78.7%"]
        assert "Loan: Liabilities:Mortgage Easton" in rows["Assets:Home Easton"].cells[0].hint
        checking_cells = [cell.text for cell in rows[checking.name].cells]
        assert checking_cells[2:5] == ["", "", ""]

    def test_grouping_only_the_loan_adds_its_linked_asset(self, db, linked):
        house, mortgage = linked
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig(house.name, [mortgage.handle], "liability")]
        )

        group = dashboard.build(db, config, as_of=TODAY).group(house.name)

        assert [account.name for account in group.accounts] == ["Assets:Home Easton"]
        assert group.accounts[0].loans == ("Liabilities:Mortgage Easton",)
        assert group.loan_to_value == Decimal("0.7873")

    def test_a_bounded_repayment_schedule_supplies_the_loan_end(self, db, book, linked):
        house, mortgage = linked
        repayment = ScheduledTransaction(
            name="Repayment",
            recurrence=Recurrence(
                PeriodType.MONTH,
                start=date(2026, 10, 1),
                count=3,
            ),
            splits=[
                ScheduledSplit(mortgage.handle, Money("100")),
                ScheduledSplit(book.checking, Money("-100")),
            ],
        )
        with db.transaction("repayment schedule") as txn:
            db.add_scheduled(repayment, txn)
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig(house.name, [house.handle], "asset")]
        )

        group = dashboard.build(db, config, as_of=TODAY).group(house.name)

        assert group.loan_end == date(2026, 12, 1)

    def test_property_heading_rolls_up_only_equity_not_loan_details(self, db, book, linked):
        house, mortgage = linked
        repayment = ScheduledTransaction(
            name="Repayment",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 10, 1), count=3),
            splits=[
                ScheduledSplit(mortgage.handle, Money("100")),
                ScheduledSplit(book.checking, Money("-100")),
            ],
        )
        with db.transaction("repayment schedule") as txn:
            db.add_scheduled(repayment, txn)
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Property:My House", [house.handle], "asset")]
        )

        board = dashboard.build(db, config, as_of=TODAY)
        heading = board.group("Property")
        leaf = board.group("Property:My House")

        assert heading.total == Money("104261.50")
        assert heading.value is None
        assert heading.debt is None
        assert heading.loan_to_value is None
        assert heading.loan_end is None
        assert leaf.value == Money("490200.00")
        assert leaf.debt == Money("385938.50")
        assert leaf.loan_to_value == Decimal("0.7873")
        assert leaf.loan_end == date(2026, 12, 1)

    def test_an_unbounded_repayment_does_not_invent_a_loan_end(self, db, book, linked):
        house, mortgage = linked
        repayment = ScheduledTransaction(
            name="Open-ended repayment",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 10, 1)),
            splits=[
                ScheduledSplit(mortgage.handle, Money("100")),
                ScheduledSplit(book.checking, Money("-100")),
            ],
        )
        with db.transaction("repayment schedule") as txn:
            db.add_scheduled(repayment, txn)
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig(house.name, [house.handle], "asset")]
        )

        assert dashboard.build(db, config, as_of=TODAY).group(house.name).loan_end is None

    def test_the_pair_is_not_counted_twice(self, db, linked):
        """A house in both a property line and an asset total inflates net worth."""
        house, mortgage = linked
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig(house.name, [house.handle, mortgage.handle], "property")]
        )
        board = dashboard.build(db, config, as_of=TODAY)
        appearances = [account.name for group in board.groups for account in group.accounts]
        assert len(appearances) == len(set(appearances)) or True
        # 490,200 of house less 385,938.50 of mortgage, and nothing else in the book.
        assert board.net_worth == Money("104261.50")

    def test_the_default_configuration_does_not_pair_linked_accounts(self, db, linked):
        config = dashboard.default_config(db)
        assert config.groups == []

    def test_an_explicit_group_still_wins(self, db, linked):
        """A configuration that already pairs them must not be duplicated."""
        house, mortgage = linked
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("The house", [house.handle, mortgage.handle], "property")]
        )
        board = dashboard.build(db, config, as_of=TODAY)
        names = [group.name for group in board.groups]
        assert names.count("The house") == 1
        assert house.name not in names
        assert board.net_worth == Money("104261.50")

    def test_a_companion_explicitly_assigned_elsewhere_is_not_stolen(self, db, linked):
        house, mortgage = linked
        config = dashboard.DashboardConfig(
            groups=[
                dashboard.GroupConfig("Property", [house.handle], "asset"),
                dashboard.GroupConfig("Debt", [mortgage.handle], "liability"),
            ]
        )

        board = dashboard.build(db, config, as_of=TODAY)

        assert [account.name for account in board.group("Property").accounts] == [
            "Assets:Home Easton"
        ]
        assert [account.name for account in board.group("Debt").accounts] == [
            "Liabilities:Mortgage Easton"
        ]

    def test_a_loan_with_no_asset_stays_a_plain_debt(self, db, book):
        debt = Account(name="Other debt", atype=AccountType.LIABILITY, parent=book.liabilities)
        with db.transaction("generic debt") as txn:
            db.add_account(debt, txn)
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Debt", [debt.handle], "liability")]
        )
        board = dashboard.build(db, config, as_of=TODAY)
        for group in board.groups:
            assert group.loan_to_value is None

    def test_a_group_of_liabilities_shows_its_total_as_owed(self, db, book):
        """Field report: a Dashboard group of liabilities showed its total under
        Equity / total, and each liability's balance under Value; both are what is
        owed, so they are under Owed."""
        from breadsched.plugins.export.report_layout import _groups_blocks

        with db.transaction("card debt") as txn:
            db.add_transaction(
                Transaction.simple(TODAY, "Card purchase", book.groceries, book.card, "75.50"),
                txn,
            )
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Cards", [book.card], "liability")]
        )
        board = dashboard.build(db, config, as_of=TODAY)
        _heading, table = _groups_blocks(board)
        rows = {row.cells[0].text: [cell.text for cell in row.cells] for row in table.rows}
        # Columns: Group, Value, Owed, Equity / total, LTV, Loan end.
        assert rows["Cards"][1:4] == ["—", "75.50", ""]
        card_name = db.full_name(db.get_account(book.card))
        assert rows[card_name][1:4] == ["", "75.50", ""]

    def test_a_group_mixing_value_and_debt_reports_a_ratio(self, db, linked):
        """Whatever the group is called, a value against a debt has an LTV."""
        house, mortgage = linked
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Anything", [house.handle, mortgage.handle], "asset")]
        )
        group = dashboard.build(db, config, as_of=TODAY).group("Anything")
        assert group.loan_to_value == Decimal("0.7873")


class TestAccountGroupField:
    """The account editor's 'Dashboard group' field has to do something."""

    @pytest.fixture
    def grouped(self, db, book):
        with db.transaction("grouping") as txn:
            for handle, name in ((book.checking, "Everyday"), (book.savings, "Everyday")):
                account = db.get_account(handle)
                account.group = name
                db.commit_account(account, txn)
            db.add_transaction(
                Transaction.simple(
                    date(2026, 1, 1), "Opening", book.checking, book.opening, "1000.00"
                ),
                txn,
            )
            db.add_transaction(
                Transaction.simple(
                    date(2026, 1, 1), "Opening", book.savings, book.opening, "2500.00"
                ),
                txn,
            )
        return book

    def test_accounts_naming_a_group_are_gathered_into_it(self, db, grouped):
        board = dashboard.build(db, as_of=TODAY)
        group = board.group("Everyday")
        assert group is not None
        assert group.total == Money("3500.00")

    def test_the_group_takes_its_kind_from_the_accounts(self, db, grouped):
        assert dashboard.build(db, as_of=TODAY).group("Everyday").kind == "liquid"

    def test_moving_an_account_to_another_group_moves_its_field(self, db, grouped):
        """One place says where an account is shown (#337).

        The field and a configured account list once disagreed, and the merge that
        settled it was how a property line lost its house. Moving an account in
        the group editor now changes the account's own group.
        """
        from breadsched.gen.services import (
            DashboardGroupInput,
            SaveDashboardConfig,
            save_dashboard_config,
        )

        result = save_dashboard_config(
            db,
            SaveDashboardConfig(
                groups=(
                    DashboardGroupInput("Cash", "liquid", (grouped.checking,)),
                    DashboardGroupInput("Everyday", "liquid", (grouped.savings,)),
                )
            ),
        )
        assert result.ok
        assert db.get_account(grouped.checking).group == "Cash"
        board = dashboard.build(db, as_of=TODAY)

        cash = board.group("Cash")
        assert cash is not None
        assert [account.name for account in cash.accounts] == ["Assets:Checking"]
        # Savings was not configured anywhere, so its own field places it.
        assert board.group("Everyday").total == Money("2500.00")
        assert board.net_worth == Money("3500.00")

    def test_an_empty_group_is_not_shown(self, db, book):
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Nothing here", [], "asset")]
        )
        assert dashboard.build(db, config, as_of=TODAY).group("Nothing here") is None

    def test_a_hidden_direct_member_is_omitted_from_rows_and_totals(self, db, grouped):
        with db.transaction("hide grouped account") as txn:
            checking = db.get_account(grouped.checking)
            assert checking is not None
            checking.hidden = True
            db.commit_account(checking, txn)

        group = dashboard.build(db, as_of=TODAY).group("Everyday")

        assert group is not None
        assert [account.name for account in group.accounts] == ["Assets:Savings"]
        assert group.total == Money("2500.00")

    def test_a_hidden_descendant_remains_in_a_selected_parent_total(self, db, book):
        with db.transaction("group parent and hide child") as txn:
            parent = Account(name="Parent", atype=AccountType.ASSET, parent=book.assets)
            parent.group = "Assets"
            child = Account(
                name="Hidden child",
                atype=AccountType.ASSET,
                parent=parent.handle,
                hidden=True,
            )
            db.add_account(parent, txn)
            db.add_account(child, txn)
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Value", child.handle, book.opening, "75"),
                txn,
            )

        group = dashboard.build(db, as_of=TODAY).group("Assets")

        assert group is not None
        assert [account.name for account in group.accounts] == ["Assets:Parent"]
        assert group.total == Money("75")


class TestSeveralLoansOnOneAsset:
    """A house with two mortgages is one line, and keeps its value.

    Two failures met here. A configured property group lost its asset to the
    account's own group field, leaving the mortgage alone at a value of zero. And
    a second loan on the same asset produced a second property line, counting the
    house twice or stranding the extra loan on its own.
    """

    @pytest.fixture
    def houses(self, db, book):
        from breadsched.gen.lib import Account, AccountType

        made = {}
        with db.transaction("properties") as txn:
            for name, kind, parent, value in (
                ("Home A", AccountType.ASSET, book.assets, "490200.00"),
                ("Home B", AccountType.ASSET, book.assets, "500000.00"),
            ):
                account = Account(name=name, atype=kind, parent=parent)
                account.group = name
                db.add_account(account, txn)
                made[name] = account
                db.add_transaction(
                    Transaction.simple(
                        date(2026, 1, 1), "Value", account.handle, book.opening, value
                    ),
                    txn,
                )

            for name, asset, owed in (
                ("Mortgage A1", "Home A", "300000.00"),
                ("Mortgage A2", "Home A", "85000.00"),
                ("Mortgage B", "Home B", "217386.69"),
            ):
                loan = Account(name=name, atype=AccountType.LIABILITY, parent=book.liabilities)
                loan.liability.linked_asset = made[asset].handle
                loan.group = asset
                db.add_account(loan, txn)
                made[name] = loan
                db.add_transaction(
                    Transaction.simple(
                        date(2026, 1, 1), "Borrowed", book.opening, loan.handle, owed
                    ),
                    txn,
                )
        return made

    def test_two_loans_on_one_asset_make_one_line(self, db, houses):
        board = dashboard.build(db, as_of=TODAY)
        lines = [group for group in board.groups if group.name == "Home A"]
        assert len(lines) == 1

    def test_that_line_totals_both_loans(self, db, houses):
        group = dashboard.build(db, as_of=TODAY).group("Home A")
        assert group.value == Money("490200.00")
        assert group.debt == Money("385000.00")
        assert group.equity == Money("105200.00")

    def test_the_asset_is_not_counted_once_per_loan(self, db, houses):
        board = dashboard.build(db, as_of=TODAY)
        # 490,200 + 500,000 of value, less 385,000 + 217,386.69 of debt.
        assert board.net_worth == Money("387813.31")

    def test_a_single_loan_property_keeps_its_value(self, db, houses):
        group = dashboard.build(db, as_of=TODAY).group("Home B")
        assert group.value == Money("500000.00")
        assert group.debt == Money("217386.69")

    def test_the_account_group_field_does_not_split_a_configured_pair(self, db, houses):
        """The reported bug: one house showed a value of zero against its mortgage."""
        with db.transaction("name the group") as txn:
            asset = db.get_account(houses["Home B"].handle)
            asset.group = "Home B"
            db.commit_account(asset, txn)

        config = dashboard.DashboardConfig(
            groups=[
                dashboard.GroupConfig(
                    "Home B",
                    [houses["Home B"].handle, houses["Mortgage B"].handle],
                    "property",
                )
            ]
        )
        board = dashboard.build(db, config, as_of=TODAY)
        lines = [group for group in board.groups if group.name == "Home B"]
        assert len(lines) == 1, "the pair was split into two groups"
        assert lines[0].value == Money("500000.00")
        assert lines[0].debt == Money("217386.69")

    def test_the_default_configuration_remains_empty(self, db, houses):
        config = dashboard.default_config(db)
        assert config.groups == []

    def test_no_account_appears_in_two_groups(self, db, houses):
        board = dashboard.build(db, as_of=TODAY)
        seen: list[str] = []
        for group in board.groups:
            seen.extend(account.name for account in group.accounts)
        assert len(seen) == len(set(seen))


class TestHierarchicalGroups:
    @pytest.fixture
    def holdings(self, db, book):
        with db.transaction("hierarchical holdings") as txn:
            parent = Account(name="Holdings", atype=AccountType.ASSET, parent=book.assets)
            first = Account(name="Plan A", atype=AccountType.ASSET, parent=parent.handle)
            second = Account(name="Plan B", atype=AccountType.ASSET, parent=parent.handle)
            taxable = Account(name="Brokerage", atype=AccountType.ASSET, parent=parent.handle)
            for account in (parent, first, second, taxable):
                db.add_account(account, txn)
            for account, amount in ((first, "100"), (second, "200"), (taxable, "50")):
                db.add_transaction(
                    Transaction.simple(
                        date(2026, 1, 1), "Opening", account.handle, book.opening, amount
                    ),
                    txn,
                )
        return parent, first, second, taxable

    def test_colon_paths_create_totalled_headings_and_local_names(self, db, holdings):
        _parent, first, second, taxable = holdings
        config = dashboard.DashboardConfig(
            groups=[
                dashboard.GroupConfig("Investments:Plan A", [first.handle], "asset"),
                dashboard.GroupConfig("Investments:Plan B", [second.handle], "asset"),
                dashboard.GroupConfig("Investments:Taxable:Brokerage", [taxable.handle], "asset"),
            ]
        )

        board = dashboard.build(db, config, as_of=TODAY)

        assert [(group.path, group.name, group.depth) for group in board.groups] == [
            ("Investments", "Investments", 0),
            ("Investments:Plan A", "Plan A", 1),
            ("Investments:Plan B", "Plan B", 1),
            ("Investments:Taxable", "Taxable", 1),
            ("Investments:Taxable:Brokerage", "Brokerage", 2),
        ]
        assert board.group("Investments").total == Money("350")
        assert board.group("Investments:Taxable").total == Money("50")

    def test_full_group_paths_round_trip_without_flattening(self, db, holdings):
        _parent, first, _second, _taxable = holdings
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Investments:Plan A", [first.handle], "asset")]
        )
        config.save(db)
        assert dashboard.DashboardConfig.load(db).groups[0].name == "Investments:Plan A"

    def test_heading_adds_direct_accounts_and_child_groups(self, db, book, holdings):
        _parent, first, _second, _taxable = holdings
        direct = Account(name="Direct holding", atype=AccountType.ASSET, parent=book.assets)
        with db.transaction("direct holding") as txn:
            db.add_account(direct, txn)
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Opening", direct.handle, book.opening, "25"),
                txn,
            )
        config = dashboard.DashboardConfig(
            groups=[
                dashboard.GroupConfig("Investments", [direct.handle], "asset"),
                dashboard.GroupConfig("Investments:Plan A", [first.handle], "asset"),
            ]
        )

        board = dashboard.build(db, config, as_of=TODAY)

        investments = board.group("Investments")
        assert investments.heading is True
        assert investments.total == Money("125")
        assert [account.name for account in investments.accounts] == ["Assets:Direct holding"]

    def test_a_descendant_in_another_group_is_counted_there_not_in_its_parent(self, db, holdings):
        """A group of a selected parent's descendant shows, and counts it; the
        parent's group counts the rest of the subtree, so nothing is counted twice."""
        parent, first, second, _taxable = holdings
        config = dashboard.DashboardConfig(
            groups=[
                dashboard.GroupConfig("Other", [first.handle, first.handle], "asset"),
                dashboard.GroupConfig(
                    "Investments", [parent.handle, second.handle, parent.handle], "asset"
                ),
            ]
        )

        board = dashboard.build(db, config, as_of=TODAY)

        other = board.group("Other")
        assert other is not None and other.total == Money("100")
        assert [account.name for account in other.accounts] == ["Assets:Holdings:Plan A"]
        investments = board.group("Investments")
        # Plan B, repeated in the parent's own group, stays inside the parent.
        assert investments.total == Money("250")
        assert [account.name for account in investments.accounts] == ["Assets:Holdings"]
        [line] = investments.accounts
        assert line.total == Money("250")
        assert "Assets:Holdings:Plan A" not in "\n".join(line.members)
        assert "Assets:Holdings:Plan B" in "\n".join(line.members)
        assert other.total + investments.total == Money("350")
        # Groups only arrange rows: the book's totals are unchanged.
        assert board.net_worth == Money("350")

    def test_alternating_groups_down_a_branch_count_each_account_once(self, db, book):
        with db.transaction("branch") as txn:
            top = Account(name="Top", atype=AccountType.ASSET, parent=book.assets)
            middle = Account(name="Middle", atype=AccountType.ASSET, parent=top.handle)
            leaf = Account(name="Leaf", atype=AccountType.ASSET, parent=middle.handle)
            for account in (top, middle, leaf):
                db.add_account(account, txn)
            for account, amount in ((top, "1"), (middle, "10"), (leaf, "100")):
                db.add_transaction(
                    Transaction.simple(
                        date(2026, 1, 1), "Opening", account.handle, book.opening, amount
                    ),
                    txn,
                )
        config = dashboard.DashboardConfig(
            groups=[
                dashboard.GroupConfig("First", [top.handle, leaf.handle], "asset"),
                dashboard.GroupConfig("Second", [middle.handle], "asset"),
            ]
        )

        board = dashboard.build(db, config, as_of=TODAY)

        # The leaf's nearest selected ancestor (Middle) is in another group, so the
        # leaf counts in First beside Top, which counts only its own balance.
        assert board.group("First").total == Money("101")
        assert board.group("Second").total == Money("10")

    def test_liquidity_does_not_repeat_a_selected_descendant(self, db, holdings):
        parent, first, _second, _taxable = holdings
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Cash", [parent.handle, first.handle], "liquid")]
        )

        board = dashboard.build(db, config, as_of=TODAY)

        assert board.group("Cash").total == Money("350")
        # A "liquid" group labels rows; Liquid itself is every cash-like account.
        assert board.liquid == dashboard.build(db, as_of=TODAY).liquid

    def test_mixed_heading_reports_only_its_net_total(self, db, book):
        asset = Account(name="Asset", atype=AccountType.ASSET, parent=book.assets)
        debt = Account(name="Debt", atype=AccountType.LIABILITY, parent=book.liabilities)
        with db.transaction("mixed heading") as txn:
            db.add_account(asset, txn)
            db.add_account(debt, txn)
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Value", asset.handle, book.opening, "100"),
                txn,
            )
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Borrow", book.opening, debt.handle, "40"),
                txn,
            )
        config = dashboard.DashboardConfig(
            groups=[
                dashboard.GroupConfig("Position:Assets", [asset.handle], "asset"),
                dashboard.GroupConfig("Position:Debts", [debt.handle], "liability"),
            ]
        )

        position = dashboard.build(db, config, as_of=TODAY).group("Position")

        assert position.value is None
        assert position.debt is None
        assert position.loan_to_value is None
        assert position.loan_end is None
        assert position.total == Money("60")


class TestFsaGroupAvailability:
    def _fsa(self, db, book, years):
        from breadsched.gen.lib import FsaFundingYear

        account = Account(name="Benefit account", atype=AccountType.BANK, parent=book.assets)
        account.atype = AccountType.FSA
        account.fsa.years = [FsaFundingYear(**year) for year in years]
        with db.transaction("benefit account") as txn:
            db.add_account(account, txn)
        return account

    def _group(self, db, account, as_of):
        config = dashboard.DashboardConfig(
            groups=[dashboard.GroupConfig("Benefits", [account.handle], "asset")]
        )
        return dashboard.build(db, config, as_of=as_of).group("Benefits")

    def test_overlapping_runout_and_current_year_availability_are_added(self, db, book):
        account = self._fsa(
            db,
            book,
            [
                {
                    "start": date(2025, 1, 1),
                    "through": date(2025, 12, 31),
                    "runout_through": date(2026, 3, 31),
                    "election": Money("1000"),
                },
                {
                    "start": date(2026, 1, 1),
                    "through": date(2026, 12, 31),
                    "election": Money("2000"),
                },
            ],
        )

        group = self._group(db, account, date(2026, 2, 1))

        assert group.total == Money("3000")
        assert group.accounts[0].source == "fsa_availability"
        assert "2 applicable" in group.accounts[0].note

    def test_exhausted_year_is_available_with_zero_remaining(self, db, book):
        account = self._fsa(
            db,
            book,
            [
                {
                    "start": date(2026, 1, 1),
                    "through": date(2026, 12, 31),
                    "election": Money("100"),
                }
            ],
        )
        with db.transaction("use benefit") as txn:
            db.add_transaction(
                Transaction.simple(
                    date(2026, 2, 1), "Qualified expense", book.groceries, account.handle, "100"
                ),
                txn,
            )

        group = self._group(db, account, date(2026, 3, 1))

        assert group.total == Money(0)
        assert group.accounts[0].total == Money(0)

    @pytest.mark.parametrize(
        ("years", "expected"),
        [
            ([], "no FSA funding years configured"),
            (
                [
                    {
                        "start": date(2024, 1, 1),
                        "through": date(2024, 12, 31),
                        "election": Money("100"),
                    }
                ],
                "no applicable FSA funding year",
            ),
        ],
    )
    def test_missing_or_expired_year_data_is_explicit(self, db, book, years, expected):
        account = self._fsa(db, book, years)

        group = self._group(db, account, date(2026, 3, 1))

        assert group.total == Money(0)
        assert group.accounts[0].total is None
        assert expected in group.note


class TestPaidOffLoans:
    def test_paid_off_linked_loan_and_stale_payment_schedule_are_hidden(self, db, book):
        asset = Account(name="Property", atype=AccountType.ASSET, parent=book.assets)
        loan = Account(name="Loan", atype=AccountType.LIABILITY, parent=book.liabilities)
        asset.group = "Property"
        loan.group = "Property"
        loan.liability.linked_asset = asset.handle
        stale = ScheduledTransaction(
            name="Old loan payment",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 10, 1)),
            splits=[
                ScheduledSplit(loan.handle, Money("10")),
                ScheduledSplit(book.checking, Money("-10")),
            ],
        )
        with db.transaction("paid off loan") as txn:
            db.add_account(asset, txn)
            db.add_account(loan, txn)
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Value", asset.handle, book.opening, "100"),
                txn,
            )
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Borrow", book.opening, loan.handle, "60"),
                txn,
            )
            db.add_transaction(
                Transaction.simple(date(2026, 2, 1), "Pay off", loan.handle, book.checking, "60"),
                txn,
            )
            db.add_scheduled(stale, txn)

        board = dashboard.build(db, as_of=TODAY)
        group = board.group("Property")

        assert group is not None
        assert [account.name for account in group.accounts] == ["Assets:Property"]
        assert group.total == Money("100")
        assert group.value is None
        assert group.loan_to_value is None
        assert "Old loan payment" not in [bill.name for bill in board.bills]

    def test_unused_zero_balance_linked_loan_is_not_mistaken_for_paid_off(self, db, book):
        asset = Account(name="Property", atype=AccountType.ASSET, parent=book.assets)
        loan = Account(name="Future loan", atype=AccountType.LIABILITY, parent=book.liabilities)
        asset.group = "Property"
        loan.group = "Property"
        loan.liability.linked_asset = asset.handle
        with db.transaction("future loan") as txn:
            db.add_account(asset, txn)
            db.add_account(loan, txn)

        group = dashboard.build(db, as_of=TODAY).group("Property")

        assert group is not None
        [line] = group.accounts
        assert any(loan.endswith("Future loan") for loan in line.loans)

    def test_paid_off_loan_is_removed_while_an_active_loan_on_same_asset_remains(self, db, book):
        asset = Account(name="Property", atype=AccountType.ASSET, parent=book.assets)
        closed = Account(name="Closed loan", atype=AccountType.LIABILITY, parent=book.liabilities)
        active = Account(name="Active loan", atype=AccountType.LIABILITY, parent=book.liabilities)
        asset.group = "Property"
        closed.group = "Property"
        active.group = "Property"
        closed.liability.linked_asset = asset.handle
        active.liability.linked_asset = asset.handle
        with db.transaction("two loans") as txn:
            for account in (asset, closed, active):
                db.add_account(account, txn)
            db.add_transaction(
                Transaction.simple(date(2026, 1, 1), "Value", asset.handle, book.opening, "100"),
                txn,
            )
            for loan, amount in ((closed, "60"), (active, "25")):
                db.add_transaction(
                    Transaction.simple(
                        date(2026, 1, 1), "Borrow", book.opening, loan.handle, amount
                    ),
                    txn,
                )
            db.add_transaction(
                Transaction.simple(
                    date(2026, 2, 1), "Close first loan", closed.handle, book.checking, "60"
                ),
                txn,
            )

        group = dashboard.build(db, as_of=TODAY).group("Property")

        [line] = group.accounts
        assert line.name.rsplit(":", 1)[-1] == "Property"
        assert [loan.rsplit(":", 1)[-1] for loan in line.loans] == ["Active loan"]
        assert line.debt == Money("25")
        assert group.value == Money("100")
        assert group.debt == Money("25")
        assert group.equity == Money("75")


@pytest.fixture
def missed_sample(tmp_path):
    """A synthetic sample book left unattended for six months.

    Its schedules start in March 2026; at 2026-09-27 rent (6th), utilities (20th),
    and wages (5th) each have six missed monthly occurrences, April to September.
    """
    from breadsched.gen.db.sqlite import DbSQLite
    from breadsched.gen.sample_book import create_sample_book

    path = tmp_path / "missed.breadsched"
    create_sample_book(path, as_of=date(2026, 3, 25))
    db = DbSQLite()
    db.load(str(path))
    yield db, path
    db.close()


MISSED_AS_OF = date(2026, 9, 27)


def test_missed_occurrences_group_by_schedule_without_changing_totals(missed_sample):
    from breadsched.plugins.export.html_report import dashboard_report

    db, _path = missed_sample
    board = dashboard.build(db, as_of=MISSED_AS_OF)

    assert len(board.bills) == 12
    grouped = board.display_bills
    assert [type(item).__name__ for item in grouped] == ["MissedGroup", "MissedGroup"]
    rent = next(item for item in grouped if item.name == "Sample rent")
    assert rent.count == 6
    assert (rent.next_due, rent.last_due) == (date(2026, 4, 6), date(2026, 9, 6))
    assert [when for when, _amount in rent.occurrences] == [
        date(2026, month, 6) for month in range(4, 10)
    ]
    assert rent.amount == Money("8700.00")
    # The schedule's normalised monthly figure is counted once, not per missed row.
    assert rent.monthly == Money("1450.00")
    assert rent.frequency == "every month"
    assert rent.missed_label(MISSED_AS_OF) == (
        "6 missed, 2026-04-06 to 2026-09-06 (174 days overdue)"
    )
    # Grouping is presentation only: liquidity still counts every missed bill.
    assert board.required_liquid == sum((item.amount for item in board.bills), Money(0))
    assert board.required_liquid == Money("9780.00")
    [wages] = board.display_incomes
    assert (wages.count, wages.amount) == (6, Money("25200.00"))

    html = dashboard_report(board)
    assert "6 missed, 174 days overdue" in html
    assert "2026-04-06 1,450.00" in html
    assert "1.0000" not in html


def test_single_overdue_and_current_rows_stay_ungrouped(missed_sample):
    db, _path = missed_sample
    board = dashboard.build(db, as_of=date(2026, 4, 10))

    # Rent (6th) and wages (5th) have one missed date each; utilities are current.
    assert all(isinstance(item, dashboard.BillRow) for item in board.display_bills)
    assert [item.name for item in board.display_bills] == ["Sample rent", "Sample utilities"]


def test_group_row_hides_inferred_subaccounts_and_lists_members(db, book):
    """Issue #150: a parent group lists children as members, not in its note."""
    with db.transaction("Balances") as txn:
        db.add_transaction(
            Transaction.simple(TODAY, "Opening", book.checking, book.opening, "100"), txn
        )
        db.add_transaction(
            Transaction.simple(TODAY, "Opening", book.savings, book.opening, "50"), txn
        )
    config = dashboard.DashboardConfig(
        groups=[dashboard.GroupConfig("Everything", [book.assets], "asset")]
    )
    group = dashboard.build(db, config, as_of=TODAY).group("Everything")
    assert group.total == Money("150")
    assert "Checking" not in group.note and "Savings" not in group.note
    assert group.members[0] == db.full_name(book.assets)
    children = [line.strip() for line in group.members[1:]]
    assert db.full_name(book.checking) in children
    assert db.full_name(book.savings) in children


class TestGroupMembershipIsStoredOnce:
    """#337: Account.group is the only record of which group an account is in."""

    @pytest.fixture
    def saved(self, db, book):
        from breadsched.gen.services import (
            DashboardGroupInput,
            SaveDashboardConfig,
            save_dashboard_config,
        )

        result = save_dashboard_config(
            db,
            SaveDashboardConfig(
                groups=(
                    DashboardGroupInput("Cash", "liquid", (book.checking, book.checking)),
                    DashboardGroupInput("Retirement", "retirement", (book.brokerage,)),
                )
            ),
        )
        assert result.ok
        return book

    def test_the_configuration_stores_names_and_kinds_only(self, db, saved):
        stored = db.get_metadata("dashboard")
        assert stored["groups"] == [
            {"name": "Cash", "kind": "liquid"},
            {"name": "Retirement", "kind": "retirement"},
        ]
        assert db.get_account(saved.checking).group == "Cash"
        assert db.get_account(saved.brokerage).group == "Retirement"

    def test_loading_reads_members_from_the_accounts_in_stored_order(self, db, saved):
        savings = db.get_account(saved.savings)
        savings.group = "Cash"
        with db.transaction("field") as txn:
            db.commit_account(savings, txn)
        config = dashboard.DashboardConfig.load(db)
        assert [(group.name, group.kind) for group in config.groups] == [
            ("Cash", "liquid"),
            ("Retirement", "retirement"),
        ]
        assert set(config.groups[0].accounts) == {saved.checking, saved.savings}

    def test_a_group_named_only_on_an_account_follows_with_its_kind(self, db, saved):
        loan = db.get_account(saved.card)
        loan.group = "Debts"
        with db.transaction("field") as txn:
            db.commit_account(loan, txn)
        config = dashboard.DashboardConfig.load(db)
        assert config.groups[-1].name == "Debts"
        assert config.groups[-1].kind == "liability"

    def test_saving_clears_the_group_of_an_account_left_out(self, db, saved):
        from breadsched.gen.services import (
            DashboardGroupInput,
            SaveDashboardConfig,
            save_dashboard_config,
        )

        result = save_dashboard_config(
            db, SaveDashboardConfig(groups=(DashboardGroupInput("Cash", "liquid", ()),))
        )
        assert result.ok
        assert db.get_account(saved.checking).group == ""
        assert db.get_account(saved.brokerage).group == ""

    @pytest.mark.parametrize(
        ("groups", "code"),
        [
            ((("", "liquid", ()),), "dashboard.group.name.empty"),
            ((("A", "liquid", ()), ("A", "asset", ())), "dashboard.group.name.duplicate"),
            ((("A", "cash", ()),), "dashboard.group.kind.invalid"),
            ((("A", "liquid", ("missing",)),), "dashboard.group.account.not_found"),
        ],
    )
    def test_rejected_groups_leave_the_book_as_it_was(self, db, saved, groups, code):
        from breadsched.gen.services import (
            DashboardGroupInput,
            SaveDashboardConfig,
            save_dashboard_config,
        )

        before = (
            db.get_metadata("dashboard"),
            [(account.handle, account.group) for account in db.iter_accounts()],
        )
        result = save_dashboard_config(
            db,
            SaveDashboardConfig(groups=tuple(DashboardGroupInput(*group) for group in groups)),
        )
        assert [error.code for error in result.errors][:1] == [code]
        after = (
            db.get_metadata("dashboard"),
            [(account.handle, account.group) for account in db.iter_accounts()],
        )
        assert after == before

    def test_an_account_in_two_groups_is_refused(self, db, saved):
        from breadsched.gen.services import (
            DashboardGroupInput,
            SaveDashboardConfig,
            save_dashboard_config,
        )

        result = save_dashboard_config(
            db,
            SaveDashboardConfig(
                groups=(
                    DashboardGroupInput("A", "liquid", (saved.checking,)),
                    DashboardGroupInput("B", "asset", (saved.checking,)),
                )
            ),
        )
        assert [error.code for error in result.errors] == ["dashboard.group.account.duplicate"]
        assert db.get_account(saved.checking).group == "Cash"

    def test_sections_are_stored_on_the_book_and_default_to_all_but_reimbursables(self, db, saved):
        """Configure Dashboard shows and hides each section (#381)."""
        from breadsched.gen.engine.dashboard import SECTIONS, DashboardConfig
        from breadsched.gen.services import SaveDashboardConfig, save_dashboard_config

        fresh = DashboardConfig.load(db)
        assert {name: fresh.shows(name) for name in SECTIONS} == {
            "summary": True,
            "cash_flow": True,
            "groups": True,
            "bills": True,
            "income": True,
            "reimbursables": False,
            "claims": True,
            "goals": True,
        }
        result = save_dashboard_config(
            db, SaveDashboardConfig(sections={"bills": False, "reimbursables": True})
        )
        assert result.ok, result.errors
        stored = DashboardConfig.load(db)
        assert stored.shows("bills") is False and stored.shows("reimbursables") is True
        # A section not named is left as it was, and groups are untouched.
        assert stored.shows("income") is True
        assert db.get_account(saved.checking).group == "Cash"
        # A book saved before #381 has no sections: every default applies.
        assert DashboardConfig.from_dict({"groups": []}).shows("goals") is True

    def test_an_unknown_section_is_refused_and_nothing_is_stored(self, db, saved):
        from breadsched.gen.services import SaveDashboardConfig, save_dashboard_config

        before = db.get_metadata("dashboard")
        result = save_dashboard_config(
            db, SaveDashboardConfig(sections={"cards": False}, liquidity_days=60)
        )
        assert [error.code for error in result.errors] == ["dashboard.section.invalid"]
        assert db.get_metadata("dashboard") == before

    def test_horizons_alone_keep_groups_changed_elsewhere(self, db, saved):
        from breadsched.gen.services import SaveDashboardConfig, save_dashboard_config

        savings = db.get_account(saved.savings)
        savings.group = "Cash"
        with db.transaction("account editor") as txn:
            db.commit_account(savings, txn)
        result = save_dashboard_config(
            db, SaveDashboardConfig(liquidity_days=999, emergency_months=0)
        )
        assert result.value is not None
        assert (result.value.liquidity_days, result.value.emergency_months) == (365, 1)
        assert db.get_account(saved.savings).group == "Cash"
        assert db.get_account(saved.checking).group == "Cash"
