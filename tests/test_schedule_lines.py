"""Every list of schedules offers the same columns, worded the same way.

The Dashboard's Pending bills and Expected income and the Scheduled lists
(Upcoming, Commitments and account payments, Estimates) used to show different
facts: the Dashboard alone had the jar-related ones, and none said when a bill was
last paid. Each row is now one ``schedule_lines.ScheduleLine`` and each column's text
one ``report_layout.schedule_cells``, so a schedule reads the same in every list.
"""

from __future__ import annotations

from datetime import date

from breadsched.api.local import book_server
from breadsched.gen.engine import dashboard
from breadsched.gen.engine import schedule as schedule_engine
from breadsched.gen.engine.schedule_lines import occurrence_key
from breadsched.gen.lib import (
    Money,
    PeriodType,
    Recurrence,
    ScheduledSplit,
    ScheduledTransaction,
    Transaction,
)
from breadsched.plugins.export.html_report import render_html
from breadsched.plugins.export.report_layout import (
    SCHEDULE_COLUMNS,
    dashboard_layout,
    dashboard_section_blocks,
    schedule_cells,
    schedule_columns,
    shown_table,
)

TODAY = date(2026, 3, 15)


def _household(db, book):
    """Pay of 2,000 on the 1st and the 25th; rent of 1,800 on the 30th, posted for
    January and February; a card owing 400 paid from checking on March 5."""
    card = db.get_account(book.card)
    card.card.payment_day = 20
    card.card.pays_in_full = True
    card.card.payment_account = book.checking
    with db.transaction("household") as txn:
        db.commit_account(card, txn)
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
        rent.auto_create = True
        rent.notes = "Lease ends in June"
        db.add_scheduled(rent, txn)
        db.add_transaction(
            Transaction.simple(
                date(2026, 2, 10), "Card spending", book.groceries, book.card, "900"
            ),
            txn,
        )
        db.add_transaction(
            Transaction.simple(date(2026, 3, 5), "Card payment", book.card, book.checking, "500"),
            txn,
        )
    # Entering January's and February's rent links them to the schedule.
    schedule_engine.post_due(db, as_of=date(2026, 2, 28))
    return db.get_scheduled(rent.handle)


def _board(db, book):
    config = dashboard.DashboardConfig(
        groups=[dashboard.GroupConfig("Cash", [book.checking], "liquid")]
    )
    return dashboard.build(db, config, as_of=TODAY)


def test_a_bill_reads_the_same_on_the_dashboard_and_in_the_scheduled_lists(db, book):
    rent = _household(db, book)
    board = _board(db, book)
    [bill] = [row for row in board.bills if row.name == "Rent"]
    [on_dashboard] = [line for line in board.bill_lines if line.name == "Rent"]
    page = book_server(db).scheduled_page(90, TODAY)
    listed = page.lines[rent.handle]
    [upcoming] = [
        page.occurrence_lines[occurrence_key(item.schedule.handle, item.when)]
        for item in page.upcoming
        if item.name == "Rent" and item.when == bill.next_due
    ]

    for line in (on_dashboard, listed, upcoming):
        assert line.due == bill.next_due == date(2026, 3, 30)
        assert line.amount == Money("1800")
        assert line.monthly == bill.monthly
        assert line.annual == bill.annual
        # The jar is the Dashboard's own.
        assert line.held == bill.held
        # When it was last paid, and how much: February's entry.
        assert line.last_paid == date(2026, 2, 28)
        assert line.last_amount == Money("1800")
        assert line.paid_from == db.full_name(db.get_account(book.checking))
        assert line.paid_to == db.full_name(db.get_account(book.rent))
        assert line.kind == "Commitment"
        assert line.automatic == "yes"
        assert line.enabled is True
        assert line.notes == "Lease ends in June"
    # Pay has no jar, wherever it is listed.
    [pay] = [line for line in board.income_lines if line.name == "Pay on the 25"]
    assert pay.held is None
    assert pay.paid_from == db.full_name(db.get_account(book.salary))


def test_a_cards_payment_was_last_paid_into_the_card(db, book):
    _household(db, book)
    board = _board(db, book)
    [payment] = [line for line in board.bill_lines if line.kind == "Account payment"]
    assert payment.last_paid == date(2026, 3, 5)
    assert payment.last_amount == Money("500")
    assert payment.automatic == "account"
    page = book_server(db).scheduled_page(90, TODAY)
    [definition] = page.payments
    listed = page.lines[definition.handle]
    assert (listed.last_paid, listed.last_amount) == (date(2026, 3, 5), Money("500"))
    assert listed.paid_from == db.full_name(db.get_account(book.checking))
    assert listed.paid_to == db.full_name(db.get_account(book.card))


def test_each_list_shows_its_own_columns_first_and_offers_every_other(db, book):
    labels = {key: label for key, label, _numeric in SCHEDULE_COLUMNS}

    def shown(table):
        return [column.label for _key, column in schedule_columns(table) if column.shown]

    def offered(table):
        return {key for key, _column in schedule_columns(table)}

    # The default displays are what each list showed before.
    assert shown("bills") == [
        "Item",
        "Due",
        "Due in",
        "Frequency",
        "Amount",
        "Monthly",
        "In the jar",
        "Annual",
        "Kind",
    ]
    assert shown("income") == ["Item", "Due", "Due in", "Frequency", "Amount", "Monthly", "Annual"]
    assert shown("upcoming") == ["Due", "Schedule", "Kind", "Frequency", "Amount"]
    assert shown("definitions") == [
        "Name",
        "Kind",
        "Frequency",
        "Next",
        "Amount",
        "Automatic",
        "Enabled",
    ]
    # Every list offers every column (income has no jar), the rest hidden at first.
    everything = set(labels)
    for table in ("bills", "upcoming", "definitions"):
        assert offered(table) == everything
    assert offered("income") == everything - {"held"}
    hidden = [column.label for _key, column in schedule_columns("bills") if not column.shown]
    assert hidden == [
        "Last paid",
        "Last amount",
        "Paid from",
        "Paid to",
        "Automatic",
        "Enabled",
        "Notes",
    ]


def test_the_dashboard_table_carries_every_column_but_prints_those_shown(db, book):
    _household(db, book)
    board = _board(db, book)
    [table] = [
        block for block in dashboard_section_blocks(board, "bills") if hasattr(block, "rows")
    ]
    assert [column.label for column in table.columns][-1] == "Notes"
    rent = next(row for row in table.rows if row.cells[0].text == "Rent")
    last_paid = [column.label for column in table.columns].index("Last paid")
    assert rent.cells[last_paid].text == "2026-02-28"
    printed = shown_table(table)
    assert [column.label for column in printed.columns] == [
        column.label for column in table.columns if column.shown
    ]
    assert all(len(row.cells) == len(printed.columns) for row in printed.rows)
    # On paper the Dashboard shows the columns shown at first.
    page = render_html(dashboard_layout(board))
    assert "In the jar" in page and "Last paid" not in page


def test_missed_dates_and_a_finished_schedule_are_worded_alike_everywhere(db, book):
    from breadsched.gen.engine.schedule_lines import ScheduleLine

    missed = ScheduleLine(
        name="Water",
        due=date(2026, 1, 10),
        frequency="every month",
        amount=Money("80"),
        kind="Commitment",
        missed=((date(2026, 1, 10), Money("40")), (date(2026, 2, 10), Money("40"))),
    )
    cells = schedule_cells(missed, TODAY)
    assert cells["due"].text == "2026-01-10 to 2026-02-10"
    assert cells["due"].note == "2026-01-10 40.00, 2026-02-10 40.00"
    assert cells["due_in"].text == "2 missed, 64 days overdue"
    finished = ScheduleLine("Loan", None, "every month", Money("100"), "Commitment")
    cells = schedule_cells(finished, TODAY)
    assert (cells["due"].text, cells["due"].sort) == ("finished", "~finished")
    assert cells["last_paid"].text == "—"
    due = ScheduleLine("Rent", TODAY, "every month", Money("100"), "Commitment")
    assert schedule_cells(due, TODAY, mark_due=True)["due"].text == "2026-03-15  (today)"
