"""Rendered web views, checked in a real browser where one is available.

The JSON API tests cannot see how the page's scripts turn data into DOM. These tests run
headless Chromium through Playwright and skip when Playwright or a Chromium build is
not installed (set ``BREADSCHED_CHROMIUM`` to an executable to choose one).
"""

from __future__ import annotations

import os
import re
import threading
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from breadsched.gen.db.sqlite import DbSQLite  # noqa: E402
from breadsched.gen.lib import Money  # noqa: E402
from breadsched.gen.sample_book import create_sample_book  # noqa: E402
from breadsched.web.server import serve  # noqa: E402


def _chromium() -> str | None:
    configured = os.environ.get("BREADSCHED_CHROMIUM")
    if configured:
        return configured
    for candidate in sorted(Path("/opt/pw-browsers").glob("chromium-*/chrome-linux/chrome")):
        return str(candidate)
    return None


@pytest.fixture
def served(tmp_path):
    book = tmp_path / "browser.breadsched"
    create_sample_book(book, as_of=date.today())
    db = DbSQLite()
    db.load(str(book))
    httpd = serve(db, host="127.0.0.1", port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield db, httpd
    finally:
        httpd.shutdown()
        httpd.server_close()
        db.close()


@pytest.fixture
def page(served):
    _db, httpd = served
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(executable_path=_chromium())
        except Exception as exc:  # noqa: BLE001 - no usable browser here
            pytest.skip(f"Chromium is not available: {exc}")
        view = browser.new_page(viewport={"width": 1280, "height": 1600})
        errors: list[str] = []
        view.on("pageerror", lambda error: errors.append(str(error)))
        view.goto(f"http://127.0.0.1:{httpd.server_port}/#token={httpd.token}")
        yield view
        browser.close()
        assert errors == []


def _nav(page, view: str) -> None:
    """Choose ``view`` from the navigation: open its group's menu first, if it has one."""
    page.wait_for_selector("#nav button")
    group = page.locator(f'#nav .nav-group-wrap:has([data-view="{view}"]) .nav-group')
    if group.count():
        group.click()
    page.locator(f'#nav [data-view="{view}"]').click()


def test_every_view_loads_from_its_area_script(page):
    """Each navigation button renders its view; none reports a load failure."""
    page.wait_for_selector("#nav button")
    names = page.locator("#nav [data-view]").evaluate_all(
        "(buttons) => buttons.map((button) => button.dataset.view)"
    )
    assert len(names) >= 15
    # Seven entries in the bar: the rest are in its groups' menus.
    assert page.locator("#nav > *").count() == 7
    for name in names:
        _nav(page, name)
        page.wait_for_function(
            "(name) => document.body.dataset.view === name"
            " && document.getElementById('view').textContent.trim() !== 'Loading…'",
            arg=name,
        )
        assert page.locator("#view").inner_text().strip(), name
        assert "Could not load" not in page.locator("#view").inner_text(), name


def test_verify_reports_the_book_and_runs_again(page):
    """The Verify page used to fail with "main is not defined" before showing a result."""
    _nav(page, "Verify")
    page.wait_for_selector("text=No problems found")
    page.get_by_role("button", name="Verify again").click()
    page.wait_for_selector("text=No problems found")
    assert "Could not load" not in page.locator("#view").inner_text()


def test_dashboard_tables_have_rows_and_group_totals_are_amounts(page):
    """Issue #132: bill/income tables were raw text and group totals read NaN."""
    page.wait_for_selector("text=Pending bills")

    bodies = page.evaluate(
        "() => [...document.querySelectorAll('tbody')].map((body) => ({"
        " rows: body.querySelectorAll(':scope > tr').length,"
        " loose: [...body.childNodes].filter((node) => node.nodeName !== 'TR').length }))"
    )
    assert bodies and all(item["loose"] == 0 for item in bodies)
    assert sum(item["rows"] for item in bodies) >= 3  # two bills and one income
    # The cash-flow chart's own table of values comes first; skip to the bills.
    first_bill = page.locator("tbody tr", has_text="Sample").first.locator("td")
    assert first_bill.count() == 9
    assert "Sample" in first_bill.nth(0).inner_text()

    # The groups' totals are amounts in the Balances table.
    totals = page.locator(".dashboard-groups td.num").all_inner_texts()
    assert totals and not any("NaN" in value for value in totals)
    assert page.locator("text=NaN").count() == 0


def test_csv_statement_maps_previews_and_imports(page, served, tmp_path):
    db, _httpd = served
    statement = tmp_path / "statement.csv"
    statement.write_text(
        "Date,Description,Amount,Memo\n2026-09-01,Corner Grocer,-42.10,card\n"
        "2026-09-02,Refund,5.00,\n",
        encoding="utf-8",
    )
    before = len(list(db.iter_transactions()))
    _nav(page, "Import")
    page.wait_for_selector("text=CSV statement")
    panel = page.locator("div.panel:has(h2:text('CSV statement'))")

    panel.locator("input[type=file]").set_input_files(str(statement))
    panel.get_by_role("button", name="Read columns").click()
    page.wait_for_selector("text=Check the suggested columns")
    assert panel.locator("tbody tr").count() == 2
    panel.get_by_role("button", name="Preview").click()
    page.wait_for_selector("text=New: 2")
    assert panel.locator("tbody tr").first.locator("td").nth(5).inner_text() == "New"
    assert len(list(db.iter_transactions())) == before

    panel.locator("button.primary").click()
    page.wait_for_selector("text=Already imported: 2")
    assert len(list(db.iter_transactions())) == before + 2


def test_csv_split_columns_preview_and_import(page, served, tmp_path):
    db, _httpd = served
    statement = tmp_path / "split.csv"
    statement.write_text(
        "Date,Description,Amount,Cat 1,Amt 1,Cat 2,Amt 2\n"
        "2026-09-01,Warehouse,-30.00,Expenses:Groceries,-20.00,Expenses:Utilities,-10.00\n",
        encoding="utf-8",
    )
    _nav(page, "Import")
    page.wait_for_selector("text=CSV statement")
    panel = page.locator("div.panel:has(h2:text('CSV statement'))")
    panel.locator("input[type=file]").set_input_files(str(statement))
    panel.get_by_role("button", name="Read columns").click()
    page.wait_for_selector("text=Check the suggested columns")
    for number in (1, 2):
        panel.get_by_role("button", name="Add split columns").click()
        panel.get_by_label(f"Split {number} category column").select_option(f"Cat {number}")
        panel.get_by_label(f"Split {number} amount column").select_option(f"Amt {number}")

    panel.get_by_role("button", name="Preview").click()
    page.wait_for_selector("text=New: 1")
    category = panel.locator("tbody tr").first.locator("td").nth(4).inner_text()
    assert category == "Expenses:Groceries (20.00); Expenses:Utilities (10.00)"

    panel.locator("button.primary").click()
    page.wait_for_selector("text=Already imported: 1")
    [posted] = [item for item in db.iter_transactions() if item.description == "Warehouse"]
    assert len(posted.splits) == 3


def test_help_opens_the_workflow_section_of_the_guide_in_a_new_tab(page):
    _nav(page, "Import")
    page.wait_for_selector("text=CSV statement")
    panel = page.locator("div.panel:has(h2:text('CSV statement'))")
    with page.context.expect_page() as opened:
        panel.locator("button[data-help=csv-import]").click()
    guide = opened.value
    guide.wait_for_selector("#guide-import-a-csv-statement")
    assert guide.evaluate("() => document.body.dataset.view") == "Guide"
    assert "Browser" in guide.locator("[aria-selected=true]").inner_text()
    # The page with the form stays where it was.
    assert page.evaluate("() => document.body.dataset.view") == "Import"


def test_rules_view_adds_a_rule_and_accepts_its_proposal(page, served, tmp_path):
    from breadsched.gen.services.csv_import import CsvImportRequest, CsvMapping, import_csv

    db, _httpd = served
    checking = next(item for item in db.iter_accounts() if item.name == "Checking")
    path = tmp_path / "statement.csv"
    path.write_text("Date,Description,Amount\n2026-09-02,City Power,-60.00\n", encoding="utf-8")
    mapping = CsvMapping(date="Date", description="Description", amount="Amount")
    imported = import_csv(db, CsvImportRequest(str(path), checking.handle, mapping))
    [row] = imported.value.preview.rows
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Rules")
    page.wait_for_selector("text=No rules yet.")

    page.fill("input[name=description]", "City Power")
    category = page.locator("select[name=category] option").first.inner_text()
    page.get_by_role("button", name="Add rule").click()
    page.wait_for_selector("td:has-text('Description city power')")
    page.get_by_role("button", name="Accept selected").click()
    page.wait_for_selector("text=No uncategorized imported transactions match a rule.")

    stored = db.get_transaction(row.identity)
    names = {db.full_name(split.account) for split in stored.splits}
    assert category in names
    assert stored.description == "City Power"


def test_payroll_view_fills_a_template_creates_a_paycheck_and_previews_a_raise(page, served):
    from breadsched.gen.engine.payroll import paycheck_breakdown

    db, _httpd = served
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Payroll")
    page.wait_for_selector("text=Sample wages")
    page.get_by_role("button", name="Fill from paycheck").click()
    page.wait_for_selector("text=Filled the template from the paycheck")
    page.fill("input[aria-label='Template name']", "Job")
    page.get_by_role("button", name="Save template").click()
    page.wait_for_selector("td:has-text('Job')")

    page.fill("input[aria-label='Paycheck schedule name']", "Job pay")
    page.fill("input[aria-label='Gross (optional)']", "5000")
    page.get_by_role("button", name="Create paycheck").click()
    page.wait_for_selector("text=Added paycheck Job pay")
    page.wait_for_selector("h2:has-text('Pay change: Job pay')")
    page.fill("input[aria-label='New gross pay']", "5500")
    page.get_by_role("button", name="Preview").click()
    page.wait_for_selector("text=take-home 5,500.00")
    [schedule] = [item for item in db.iter_scheduled() if item.name == "Job pay"]
    assert not schedule.versions

    page.get_by_role("button", name="Save pay change").click()
    page.wait_for_selector("text=Saved the pay change")
    stored = db.get_scheduled(schedule.handle)
    later = paycheck_breakdown(db, stored, max(date.today(), stored.recurrence.start))
    assert later.gross.format() == "5,500.00"


def _open_register(page):
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Register")
    page.wait_for_selector("tr.entry-row input[aria-label='New transaction description']")


def _blank(page, label):
    return page.locator(f"tr.entry-row [aria-label='New transaction {label}']").first


def test_leaving_the_page_with_a_transaction_being_typed_asks_first(page, served):
    """#504: closing or reloading the page while a transaction is being typed asks
    first (the page refuses to unload until the browser's question is answered);
    moving to another page keeps the typing."""
    leaving = """() => {
        const event = new Event("beforeunload", {cancelable: true});
        window.dispatchEvent(event);
        return event.defaultPrevented;
    }"""
    _open_register(page)
    assert page.evaluate(leaving) is False
    _blank(page, "description").fill("Half-typed entry")
    _nav(page, "Dashboard")
    page.wait_for_selector("text=Pending bills")
    assert page.evaluate(leaving) is True
    _open_register(page)
    assert _blank(page, "description").input_value() == "Half-typed entry"


def test_the_blank_row_posts_on_enter_and_proposes_the_latest_match(page, served):
    """#158: type into the register's last row; Enter saves; nothing posts by itself."""
    db, _httpd = served
    _open_register(page)
    _blank(page, "description").fill("Browser Bakery")
    amounts = page.locator("tr.entry-row input.num")
    amounts.nth(1).fill("12.34")
    amounts.nth(1).press("Enter")
    page.wait_for_selector("text=Posted Browser Bakery.")
    posted = next(t for t in db.iter_transactions() if t.description == "Browser Bakery")
    assert sorted(str(split.value.to_decimal()) for split in posted.splits) == ["-12.34", "12.34"]
    before = len(list(db.iter_transactions()))

    page.wait_for_selector("tr.entry-row input[aria-label='New transaction description']")
    _blank(page, "description").fill("BROWSER BAKERY #2")
    page.locator("tr.entry-row input.num").nth(0).focus()
    page.wait_for_selector("text=Proposed from")

    assert page.locator("tr.entry-row input.num").nth(1).input_value() == "12.34"
    assert len(list(db.iter_transactions())) == before


def test_typing_a_description_lists_earlier_ones_to_pick(page, served):
    """GnuCash-style running search: typing lists this account's earlier descriptions
    that begin with, have a word beginning with, or contain what is typed, none chosen;
    Down and Enter pick one, which proposes from its latest use. Escape closes it."""
    from breadsched.gen.lib import Transaction

    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    expense = next(
        a for a in db.iter_accounts() if a.account_class.value == "expense" and not a.placeholder
    )
    with db.transaction("Earlier") as txn:
        db.add_transaction(
            Transaction.simple(date(2026, 1, 9), "Corner Bakery", expense.handle, register, "7.25"),
            txn,
        )
    description = _blank(page, "description")
    description.press_sequentially("kery")  # inside the description
    listed = page.locator("tr.entry-row ul.earlier-entries li")
    listed.first.wait_for()
    assert "Corner Bakery" in listed.all_inner_texts()
    assert page.locator("tr.entry-row [aria-selected=true]").count() == 0
    assert description.get_attribute("aria-expanded") == "true"
    description.press("Escape")
    assert page.locator("tr.entry-row ul.earlier-entries").is_hidden()
    assert description.input_value() == "kery"
    description.press("Backspace")
    listed.first.wait_for()
    while page.locator("tr.entry-row li.chosen").count() == 0 or (
        page.locator("tr.entry-row li.chosen").inner_text() != "Corner Bakery"
    ):
        description.press("ArrowDown")
    description.press("Enter")
    page.wait_for_selector("text=Proposed from")
    assert description.input_value() == "Corner Bakery"
    assert page.locator("tr.entry-row input.num").nth(1).input_value() == "7.25"


def test_the_blank_row_reads_shortcuts_arithmetic_and_account_paths(page, served):
    """Register typing goes through the same shared rules as the desktop register."""
    from breadsched.gen.services.entry_input import complete_entry_account

    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    target = next(
        a
        for a in sorted(db.iter_accounts(), key=db.full_name)
        if not (a.placeholder or a.hidden or a.is_root) and a.handle != register
    )
    typed = ":".join(segment[:2] for segment in db.full_name(target).split(":"))
    found = complete_entry_account(db, typed).value
    expected = next(item for item in found if item.handle != register)

    date_field = _blank(page, "date")
    date_field.fill("2026-01-31")
    date_field.press("+")
    page.wait_for_function(
        "() => document.querySelector(\"[aria-label='New transaction date']\").value"
        " === '2026-02-01'"
    )
    date_field.press("]")
    page.wait_for_function(
        "() => document.querySelector(\"[aria-label='New transaction date']\").value"
        " === '2026-03-01'"
    )
    _blank(page, "description").fill("Browser arithmetic")
    transfer = _blank(page, "transfer account")
    transfer.focus()
    for key in typed:
        transfer.press(key)
    page.wait_for_selector(f"text={expected.full_name}")
    assert transfer.input_value() == expected.handle
    amount = page.locator("tr.entry-row input.num").nth(1)
    amount.fill("100/3")
    amount.press("Enter")
    page.wait_for_selector("text=Posted Browser arithmetic.")
    posted = next(t for t in db.iter_transactions() if t.description == "Browser arithmetic")
    assert posted.post_date == date(2026, 3, 1)
    assert sorted(str(split.value.to_decimal()) for split in posted.splits) == [
        "-33.33",
        "33.33",
    ]
    assert {split.account for split in posted.splits} == {register, expected.handle}


def test_register_rows_edit_on_click_move_with_arrows_and_toggle_cleared(page, served):
    """The browser register edits like the desktop one: click, Up/Down, R."""
    from breadsched.gen.lib import ReconcileState

    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    rows = [r for r in page.locator("tbody tr.editable").all()]
    assert len(rows) >= 2
    last_desc = rows[-1].locator("td").nth(2).locator("div").first.inner_text()

    # From the blank row, Up edits the last transaction.
    _blank(page, "description").press("ArrowUp")
    field = page.locator("[aria-label='Edited transaction description']")
    field.wait_for()
    assert field.input_value() == last_desc
    field.fill(f"{last_desc} (moved)")
    field.press("ArrowUp")
    page.wait_for_selector(f"text=Saved changes to {last_desc} (moved).")
    page.locator("[aria-label='Edited transaction description']").wait_for()
    assert any(t.description == f"{last_desc} (moved)" for t in db.iter_transactions())

    # Clicking another row's date edits that row instead.
    page.locator("tbody tr.editable").first.locator("td").first.click()
    page.wait_for_function(
        "() => document.querySelectorAll(\"[aria-label='Edited transaction description']\")"
        ".length === 1"
    )
    page.locator("[aria-label='Edited transaction description']").press("Escape")

    # The R column toggles cleared through the shared service.
    button = page.locator("tbody tr.editable button.reconcile").first
    label = button.get_attribute("aria-label")
    description = label.split(" for ", 1)[1]
    button.click()
    page.wait_for_selector(f"text=Marked {description} cleared.")
    transaction = next(t for t in db.iter_transactions() if t.description == description)
    assert transaction.split_for(register).reconcile is ReconcileState.CLEARED


def test_typed_account_paths_list_their_matches(page, served):
    db, _httpd = served
    _open_register(page)
    transfer = _blank(page, "transfer account")
    transfer.focus()
    transfer.press("E")
    listing = page.locator("[aria-label='New transaction transfer account: matching accounts']")
    listing.locator("button").first.wait_for()
    names = listing.locator("button").all_inner_texts()
    # Levels that begin with "E" first, then names holding an "e" anywhere (#325).
    starting = [name for name in names if name.startswith("E")]
    assert starting and names[: len(starting)] == starting
    assert all("e" in name.casefold() for name in names)
    chosen = names[-1]
    listing.locator("button").last.click()
    expected = next(a.handle for a in db.iter_accounts() if db.full_name(a) == chosen)
    assert transfer.input_value() == expected
    assert listing.is_hidden()


def test_the_blank_row_enters_balanced_split_lines(page, served):
    db, _httpd = served
    _open_register(page)
    accounts = [a for a in db.iter_accounts() if not a.placeholder and not a.is_root]
    register = page.locator("select").first.input_value()
    others = [a.handle for a in accounts if a.handle != register and not a.hidden][:2]
    _blank(page, "description").fill("Browser split")
    page.get_by_role("button", name="Split", exact=True).click()
    page.wait_for_selector("tr.entry-line")
    page.locator("[aria-label='New split 1 account']").select_option(register)
    page.locator("tr.entry-line input.num").nth(1).fill("30.00")
    page.locator("[aria-label='New split 2 account']").select_option(others[0])
    page.locator("tr.entry-line input.num").nth(2).fill("20.00")
    page.locator("[aria-label='New split 3 account']").select_option(others[1])
    page.locator("tr.entry-line input.num").nth(4).fill("10.00")
    page.wait_for_selector("td:has-text('Balanced')")
    page.locator("tr.entry-line input.num").nth(4).press("Enter")
    page.wait_for_selector("text=Posted Browser split.")

    posted = next(t for t in db.iter_transactions() if t.description == "Browser split")
    assert sorted(str(split.value.to_decimal()) for split in posted.splits) == [
        "-30.00",
        "10.00",
        "20.00",
    ]


def test_a_register_row_is_edited_in_place(page, served):
    db, _httpd = served
    _open_register(page)
    _blank(page, "description").fill("Edit me")
    page.locator("tr.entry-row input.num").nth(1).fill("7.00")
    page.locator("tr.entry-row input.num").nth(1).press("Enter")
    page.wait_for_selector("text=Posted Edit me.")
    original = next(t for t in db.iter_transactions() if t.description == "Edit me")

    page.locator("tr:has-text('Edit me')").get_by_role("button", name="Edit", exact=True).click()
    field = page.locator("[aria-label='Edited transaction description']")
    field.wait_for()
    field.fill("Edited in place")
    field.press("Enter")
    page.wait_for_selector("text=Saved changes to Edited in place.")

    stored = db.get_transaction(original.handle)
    assert stored.description == "Edited in place"
    assert {s.handle for s in stored.splits} == {s.handle for s in original.splits}

    page.locator("tr:has-text('Edited in place')").get_by_role(
        "button", name="Edit", exact=True
    ).click()
    field = page.locator("[aria-label='Edited transaction description']")
    field.wait_for()
    field.fill("Never saved")
    field.press("Escape")
    page.wait_for_selector("tr:has-text('Edited in place')")
    assert db.get_transaction(original.handle).description == "Edited in place"


def test_an_edited_split_moves_a_transaction_to_another_account(page, served):
    """#364: an edit may move every split out of the register's account."""
    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    _blank(page, "description").fill("Wrong card")
    page.locator("tr.entry-row input.num").nth(1).fill("9.00")
    page.locator("tr.entry-row input.num").nth(1).press("Enter")
    page.wait_for_selector("text=Posted Wrong card.")
    original = next(t for t in db.iter_transactions() if t.description == "Wrong card")
    others = {split.account for split in original.splits} - {register}
    target = next(
        a.handle
        for a in db.iter_accounts()
        if not a.placeholder
        and not a.is_root
        and not a.hidden
        and a.handle != register
        and a.handle not in others
    )

    page.locator("tr:has-text('Wrong card')").get_by_role("button", name="Edit", exact=True).click()
    page.locator("[aria-label='Edited transaction description']").wait_for()
    page.locator("tr:has([aria-label='Edited transaction description'])").get_by_role(
        "button", name="Split", exact=True
    ).click()
    page.wait_for_selector("[aria-label='Edited split 1 account']")
    page.locator("[aria-label='Edited split 1 account']").select_option(target)
    page.locator("[aria-label='Edited transaction description']").press("Enter")
    page.wait_for_selector("text=Saved Wrong card; it moved out of this register.")

    stored = db.get_transaction(original.handle)
    assert register not in {split.account for split in stored.splits}
    assert target in {split.account for split in stored.splits}
    assert page.locator("tr:has-text('Wrong card')").count() == 0


def test_a_register_expense_becomes_a_reimbursable(page, served):
    from breadsched.gen.lib import AccountClass, Money, Transaction

    db, _httpd = served
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Register")
    page.wait_for_selector("tr.entry-row")
    account = page.locator("select").first.input_value()
    expense = next(
        a
        for a in db.iter_accounts()
        if a.account_class is AccountClass.EXPENSE and not a.placeholder and not a.hidden
    )
    visit = Transaction.simple(
        date.today(), "Browser dentist", expense.handle, account, Money("80")
    )
    with db.transaction("Browser fixture") as txn:
        db.add_transaction(visit, txn)
    _nav(page, "Register")
    page.locator("tr:has-text('Browser dentist')").get_by_role(
        "button", name="Reimbursable…"
    ).click()
    page.wait_for_selector("text=Saving links the")
    page.fill("input[aria-label='Payer']", "Dental plan")
    page.get_by_role("button", name="Add reimbursable expense").click()
    page.wait_for_selector("text=The expense is linked.")

    [receivable] = list(db.iter_receivables())
    cost = next(s for s in visit.splits if s.account == expense.handle)
    assert (receivable.payer, receivable.expenses[0].split) == ("Dental plan", cost.handle)
    page.wait_for_selector("td:has-text('Dental plan')")


def _fsa_visit(page, db):
    """An expense paid from the first register's account, and the book's only FSA
    account, funded this year: (visit, expense, FSA account, its year's start)."""
    from breadsched.gen.lib import (
        Account,
        AccountClass,
        AccountType,
        FsaFundingYear,
        Money,
        Transaction,
    )

    page.wait_for_selector("text=Pending bills")
    _nav(page, "Register")
    page.wait_for_selector("tr.entry-row")
    account = page.locator("select").first.input_value()
    expense = next(
        a
        for a in db.iter_accounts()
        if a.account_class is AccountClass.EXPENSE and not a.placeholder and not a.hidden
    )
    existing = [a for a in db.iter_accounts() if a.atype is AccountType.FSA]
    start = date(date.today().year, 1, 1)
    fsa = Account(
        name="Browser FSA",
        atype=AccountType.FSA,
        parent=db.get_account_by_name("Assets").handle,
    )
    fsa.fsa.years = [FsaFundingYear(start, date(start.year, 12, 31), Money("900"))]
    visit = Transaction.simple(date.today(), "Browser clinic", expense.handle, account, Money("45"))
    with db.transaction("Browser fixture") as txn:
        for other in existing:  # the only FSA account, so it is inferred
            other.atype = AccountType.ASSET
            db.commit_account(other, txn)
        db.add_account(fsa, txn)
        db.add_transaction(visit, txn)
    return visit, expense, fsa, start


def test_a_register_expense_starts_an_fsa_claim(page, served):
    """FSA claim… opens the claims editor on an unsaved claim with inferred defaults."""
    db, _httpd = served
    visit, expense, fsa, start = _fsa_visit(page, db)
    _nav(page, "Register")
    page.locator("tr:has-text('Browser clinic')").get_by_role("button", name="FSA claim…").click()
    page.wait_for_selector("text=New claim from the transaction")
    assert page.locator("input[placeholder='Provider']").input_value() == "Browser clinic"
    assert list(db.iter_fsa_claims()) == []
    page.get_by_role("button", name="Save claim").click()
    page.wait_for_selector("text=FSA claim saved.")

    [claim] = list(db.iter_fsa_claims())
    cost = next(s for s in visit.splits if s.account == expense.handle)
    assert (claim.provider, [link.split for link in claim.payments]) == (
        "Browser clinic",
        [cost.handle],
    )
    assert [(item.account, item.funding_year_start) for item in claim.allocations] == [
        (fsa.handle, start)
    ]


def test_a_claims_linked_transaction_opens_in_its_register(page, served):
    """#506: each transaction a claim links is listed under its list with Open,
    which shows it in its account's register; with the claim unsaved it asks first."""
    db, _httpd = served
    visit, expense, _fsa, _start = _fsa_visit(page, db)
    _nav(page, "Register")
    page.locator("tr:has-text('Browser clinic')").get_by_role("button", name="FSA claim…").click()
    page.wait_for_selector("text=New claim from the transaction")
    linked = page.locator(".claim-linked li", has_text="Browser clinic")
    asked: list[str] = []

    def answer(dialog, accept):
        asked.append(dialog.message)
        dialog.accept() if accept else dialog.dismiss()

    page.once("dialog", lambda dialog: answer(dialog, False))
    linked.get_by_role("button", name="Open").click()
    assert asked and "unsaved" in asked[0]
    assert page.locator("h2:text('FSA claims')").is_visible()
    page.once("dialog", lambda dialog: answer(dialog, True))
    linked.get_by_role("button", name="Open").click()
    page.wait_for_selector(f"tr.jumped[data-transaction='{visit.handle}']")
    assert page.locator("select").first.input_value() == expense.handle
    assert not page.locator("h2:text('FSA claims')").count()


def test_an_open_receivable_shows_its_fsa_allocation(page, served):
    # Issue #192: an FSA claim linked to cover the rest of the bill.
    from breadsched.gen.lib import AccountClass, Money, Transaction
    from breadsched.gen.services.claims import (
        ClaimInput,
        ClaimLinkInput,
        SaveClaim,
        save_claim,
    )
    from breadsched.gen.services.receivables import (
        SaveReceivable,
        attach_expense_split,
        save_receivable,
    )

    db, _httpd = served
    expense = next(
        a
        for a in db.iter_accounts()
        if a.account_class is AccountClass.EXPENSE and not a.placeholder and not a.hidden
    )
    bank = next(a for a in db.iter_accounts() if a.name == "Checking")
    visit = Transaction.simple(date(2026, 1, 5), "Clinic", expense.handle, bank.handle, Money("90"))
    with db.transaction("Browser fixture") as txn:
        db.add_transaction(visit, txn)
    receivable = save_receivable(
        db,
        SaveReceivable(
            incurred_date=date(2026, 1, 5), payer="Acme Insurance", expected_amount=Money("60")
        ),
    ).value
    cost = next(s for s in visit.splits if s.account == expense.handle)
    attach_expense_split(db, receivable.handle, visit.handle, cost.handle)
    assert save_claim(
        db,
        SaveClaim(
            ClaimInput(
                date(2026, 1, 5),
                "Clinic",
                payments=(ClaimLinkInput(visit.handle, cost.handle),),
                receivable=receivable.handle,
            )
        ),
    ).ok

    page.wait_for_selector("text=Pending bills")
    _nav(page, "Reimbursable Expenses")
    page.locator("tr:has-text('Acme Insurance')").get_by_role("button", name="Open").click()
    page.wait_for_selector("text=Acme Insurance pays 60.00")
    assert page.locator("text=until the EOB is entered").count() == 1
    assert page.locator("text=is also on an FSA claim").count() == 0


def test_a_proposed_reimbursement_is_accepted_on_the_page(page, served):
    from breadsched.gen.lib import AccountClass, Money, Transaction
    from breadsched.gen.services.receivables import (
        SaveReceivable,
        attach_expense_split,
        save_receivable,
    )

    db, _httpd = served
    expense = next(
        a
        for a in db.iter_accounts()
        if a.account_class is AccountClass.EXPENSE and not a.placeholder and not a.hidden
    )
    bank = next(a for a in db.iter_accounts() if a.name == "Checking")
    visit = Transaction.simple(date(2026, 1, 5), "Clinic", expense.handle, bank.handle, Money("90"))
    refund = Transaction.simple(
        date(2026, 1, 20), "Acme Insurance", bank.handle, expense.handle, Money("40")
    )
    with db.transaction("Browser fixture") as txn:
        db.add_transaction(visit, txn)
        db.add_transaction(refund, txn)
    receivable = save_receivable(
        db, SaveReceivable(incurred_date=date(2026, 1, 5), payer="Acme Insurance")
    ).value
    cost = next(s for s in visit.splits if s.account == expense.handle)
    attach_expense_split(db, receivable.handle, visit.handle, cost.handle)

    page.wait_for_selector("text=Pending bills")
    _nav(page, "Reimbursable Expenses")
    page.wait_for_selector("text=Proposed reimbursements")
    page.get_by_role("button", name="Accept selected").click()
    page.wait_for_selector("text=Linked 1 reimbursement(s)")
    assert len(db.get_receivable(receivable.handle).reimbursements) == 1


def _report(page, key: str) -> None:
    """Open one report on the Reports page."""
    _nav(page, "Reports")
    page.get_by_label("Report").select_option(key)


def test_dashboard_shows_net_worth_history_and_regroups_it(page):
    page.wait_for_selector("text=Pending bills")
    # The Dashboard's Net worth figure opens the history, a report.
    page.locator(".card-link", has_text="Net worth").click()
    page.wait_for_function("() => document.body.dataset.view === 'Reports'")
    page.wait_for_selector("h2:has-text('Net worth history')")
    rows = page.locator(".net-worth-points tbody tr")
    assert rows.count() >= 1
    # Shared-model charts: assets, debts, and net worth lines, then the groups stacked.
    charts = page.locator(".net-worth-history figure.model-chart")
    assert [charts.nth(i).get_attribute("data-key") for i in range(charts.count())] == [
        "net_worth",
        "net_worth_movement",
        "net_worth_composition",
    ]
    assert charts.nth(0).locator("svg path[stroke]").count() == 3
    assert charts.nth(2).locator("svg path[fill^='var(--series-']").count() >= 1
    assert "Total" in charts.nth(2).locator("details.chart-values").text_content()
    months = rows.count()
    page.locator(".net-worth-history select").select_option("year")
    page.wait_for_selector(".net-worth-points tbody tr >> nth=0")
    page.wait_for_function(
        "(count) => document.querySelectorAll('.net-worth-points tbody tr').length < count"
        " || document.querySelectorAll('.net-worth-points tbody tr').length <= 2",
        arg=months,
    )
    assert "20" in page.locator(".net-worth-points tbody tr").first.inner_text()


def test_dashboard_explains_a_net_worth_change_and_downloads_it(page):
    _report(page, "net-worth")
    page.wait_for_selector("h2:has-text('Net worth history')")
    page.locator(".net-worth-explain").last.click()
    section = page.locator(".net-worth-change")
    section.wait_for()
    assert "Market and exchange-rate changes" in section.inner_text()
    change = section.locator("tr.total td").last.inner_text()
    with page.expect_download() as caught:
        section.get_by_role("button", name="Download CSV").click()
    exported = Path(caught.value.path()).read_text(encoding="utf-8").splitlines()
    assert exported[0].startswith("date,description,accounts")
    last = exported[-1].split(",")
    assert last[1] == "Change"
    # The page and the export show the same total.
    assert re.sub(r"[^0-9.]", "", change) == f"{abs(Decimal(last[4])):.2f}"
    section.get_by_role("button", name="Close").click()
    assert page.locator(".net-worth-change").count() == 0


def test_expense_explorer_shows_spending_over_time_and_selects_a_period(page):
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Plan")
    # The sample book's spending is in the months before today; early in January the
    # Plan's default (this year) has none yet, so the Plan starts at its first month.
    start = page.locator("input[name=from]")
    first = start.get_attribute("min")
    start.fill(first)
    page.get_by_role("button", name="Apply", exact=True).click()
    page.wait_for_selector(f"text=Showing {first}")
    # The Expense Explorer is a report: the Plan's button opens it under Reports.
    page.get_by_role("button", name="Expense Explorer…", exact=True).click()
    page.wait_for_function("() => document.body.dataset.view === 'Reports'")
    assert page.get_by_label("Report").evaluate("(node) => node.value") == "expense-explorer"
    page.wait_for_selector("h3:has-text('Spending over time')")
    periods = page.locator(".spending-over-time .spending-periods tbody tr")
    assert periods.count() >= 2
    # Three shared-model charts: plan and actual lines, actual stacked by category,
    # and each category's share, the selected period shaded in each.
    charts = page.locator(".spending-over-time figure.model-chart")
    assert charts.count() == 3
    assert charts.nth(0).locator("svg path[stroke]").count() == 2
    assert charts.nth(1).locator("svg path[fill^='var(--series-']").count() >= 1
    assert "%" in charts.nth(2).locator("svg").text_content()
    assert page.locator(".spending-over-time rect.chart-selected").count() == 3
    label = periods.nth(1).locator("button").inner_text()
    periods.nth(1).locator("button").click()
    page.wait_for_selector(
        f".spending-over-time .spending-periods tbody tr.selected:has-text('{label}')"
    )
    selected = page.locator(".expense-explorer select").first.evaluate("(node) => node.value")
    assert selected == "1"
    # A period in a chart is a keyboard-operable button that selects it too.
    choice = page.locator(".spending-over-time figure.model-chart").nth(1)
    choice.locator("rect.chart-choice").nth(0).focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(".spending-over-time .spending-periods tbody tr:first-child.selected")
    # Clicking a drawn column selects its period: the band over it takes the click.
    stacked = page.locator(".spending-over-time figure.model-chart").nth(1)
    column = stacked.locator("svg path[fill^='var(--series-']").last.bounding_box()
    x = column["x"] + column["width"] / 2
    bands = [
        box for box in (hit.bounding_box() for hit in stacked.locator("rect.chart-choice").all())
    ]
    period = next(i for i, box in enumerate(bands) if box["x"] <= x < box["x"] + box["width"])
    page.locator(".spending-over-time .spending-periods tbody tr").nth(
        1 if period == 0 else 0
    ).locator("button").click()
    page.wait_for_selector(
        ".spending-over-time .spending-periods tbody tr:nth-child("
        f"{2 if period == 0 else 1}).selected"
    )
    stacked = page.locator(".spending-over-time figure.model-chart").nth(1)
    column = stacked.locator("svg path[fill^='var(--series-']").last.bounding_box()
    page.mouse.click(x, column["y"] + column["height"] / 2)
    page.wait_for_selector(
        f".spending-over-time .spending-periods tbody tr:nth-child({period + 1}).selected"
    )
    page.locator(".spending-over-time .spending-periods tbody tr").nth(1).locator("button").click()
    page.wait_for_selector(
        f".spending-over-time .spending-periods tbody tr.selected:has-text('{label}')"
    )
    # The selected category's trend is drawn from the same model.
    assert page.locator("figure.model-chart[data-key='category_trend']").count() == 1
    # Income over time has its own chart and table over the same periods, and
    # selecting a period there selects it for the whole explorer.
    income = page.locator(".income-over-time .spending-periods tbody tr")
    assert income.count() == periods.count()
    assert (
        page.locator(".income-over-time figure.model-chart")
        .nth(0)
        .locator("svg path[stroke]")
        .count()
        == 2
    )
    # The income detail lists the selected period's dated receipts by payer.
    page.wait_for_selector(".income-detail h3")
    assert page.locator(".income-detail select option").count() >= 1
    assert "Payer" in page.locator(".income-detail").inner_text()
    income.nth(0).locator("button").click()
    page.wait_for_selector(".spending-over-time .spending-periods tbody tr.selected >> nth=0")
    selected = page.locator(".expense-explorer select").first.evaluate("(node) => node.value")
    assert selected == "0"


def test_the_import_page_writes_ticked_changes_back_to_gnucash(page, served, gnucash_sqlite_path):
    import sqlite3

    from breadsched.gen.services.imports import ImportBook, import_book

    db, _httpd = served
    # The served book may already hold a "Rent" of its own; take the imported one.
    before = {item.handle for item in db.iter_transactions()}
    assert import_book(db, ImportBook(source=gnucash_sqlite_path.path, notify=False)).ok
    rent = next(
        item
        for item in db.iter_transactions()
        if item.description == "Rent" and item.handle not in before
    )
    rent.description = "Rent via browser"
    with db.transaction("Edit") as txn:
        db.commit_transaction(rent, txn)

    page.wait_for_selector("text=Pending bills")
    _nav(page, "Import")
    page.wait_for_selector("h2:has-text('Write changes to GnuCash')")
    panel = page.locator(".writeback")
    panel.get_by_label("Rent via browser", exact=False).check()
    panel.get_by_role("button", name="Write selected").click()
    page.wait_for_selector("text=Wrote 1 transaction(s) to GnuCash")
    conn = sqlite3.connect(gnucash_sqlite_path.path)
    [(description,)] = conn.execute(
        "SELECT description FROM transactions WHERE guid=?", (rent.handle,)
    ).fetchall()
    conn.close()
    assert description == "Rent via browser"


def test_the_guide_page_switches_parts_and_follows_links(page):
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Guide")
    page.wait_for_selector("article.guide h2:has-text('BreadSched User Guide')")
    # The website's copy of the part shown, with search, opens in a new tab.
    online = page.get_by_role("link", name="Read online")
    assert online.get_attribute("href") == "https://hdholm.github.io/BreadSched/guide/overview.html"
    assert online.get_attribute("target") == "_blank"
    # The command line is a section of the overview, not a part of its own.
    assert page.get_by_role("tab", name="Command line").count() == 0
    page.get_by_role("tab", name="Browser").click()
    page.wait_for_selector("article.guide h2:has-text('Browser guide')")
    # A link into the overview opens it at that heading.
    page.locator("article.guide a", has_text="Command line").first.click()
    page.wait_for_selector("article.guide h2:has-text('BreadSched User Guide')")
    heading = page.locator("#guide-command-line")
    assert heading.count() == 1
    # Scrolling to a heading can leave it a fraction of a pixel above the top.
    page.wait_for_function(
        "() => { const r = document.getElementById('guide-command-line')"
        ".getBoundingClientRect(); return r.top > -1 && r.top < window.innerHeight; }"
    )
    assert page.locator("article.guide pre code").count() > 5
    assert page.get_by_role("tab", name="Overview").get_attribute("aria-selected") == "true"


def test_dashboard_shows_what_savings_goals_set_aside(page, served):
    from breadsched.gen.lib import Money
    from breadsched.gen.services import (
        AllocateToGoal,
        SaveSavingsGoal,
        allocate_to_goal,
        goal_accounts,
        save_savings_goal,
    )

    db, httpd = served
    today = date.today()
    cash = next(
        handle for handle, _name in goal_accounts(db) if db.get_account(handle).atype.is_cash_like
    )
    goal = save_savings_goal(
        db,
        SaveSavingsGoal("Holiday", cash, Money(1200), today.replace(year=today.year + 1), today),
    ).value
    assert allocate_to_goal(db, AllocateToGoal(goal.handle, Money(250), today)).ok
    page.goto(f"http://127.0.0.1:{httpd.server_port}/?goals#token={httpd.token}")
    page.wait_for_selector("text=In goal jars")
    tile = page.locator(".card", has_text="In goal jars")
    assert "250" in tile.inner_text()


def test_goals_page_adds_funds_and_closes_a_goal(page, served):
    db, _httpd = served
    today = date.today()
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Savings Goals")
    page.wait_for_selector("text=No savings goals yet.")
    form = page.locator("form.goal-form")
    form.locator("input[name=name]").fill("Roof")
    form.locator("input[name=target_amount]").fill("900")
    form.locator("input[name=target_date]").fill(today.replace(year=today.year + 1).isoformat())
    form.get_by_role("button", name="Add goal").click()
    page.wait_for_selector("text=Saved Roof.")
    [goal] = list(db.iter_savings_goals())
    assert goal.name == "Roof" and goal.target_amount.to_decimal() == 900

    page.get_by_label("Amount to add to the Roof jar").fill("150")
    page.get_by_role("button", name="Add to jar", exact=True).click()
    page.wait_for_selector("text=Added 150 to the Roof jar.")
    assert db.get_savings_goal(goal.handle).allocated(today).to_decimal() == 150

    _nav(page, "Dashboard")
    page.wait_for_selector("h2:has-text('Savings goals (1)')")
    assert "Roof" in page.locator(".dashboard-goals").inner_text()

    _nav(page, "Savings Goals")
    page.wait_for_selector("text=In goal jars")
    # The goal's set-aside is charted under what is still to save toward its target.
    chart = page.locator(".savings-goals figure.model-chart[data-key='goals']")
    assert chart.count() == 1
    assert "Roof (" in chart.locator("details.chart-values").text_content()
    page.get_by_role("button", name="Close", exact=True).click()
    page.wait_for_selector("text=Closed Roof.")
    assert db.get_savings_goal(goal.handle).closed_on == today


def test_goals_page_changes_a_goal_in_a_scenario_and_projection_shows_it(page, served):
    from breadsched.gen.lib import Money, Scenario
    from breadsched.gen.services import SaveSavingsGoal, goal_accounts, save_savings_goal

    db, httpd = served
    today = date.today()
    handle = next(h for h, _name in goal_accounts(db) if db.get_account(h).atype.is_cash_like)
    goal = save_savings_goal(
        db, SaveSavingsGoal("Car", handle, Money(3000), today.replace(year=today.year + 1), today)
    ).value
    scenario = Scenario(name="Lean", start=today.replace(day=1), years=2)
    with db.transaction("Scenario") as txn:
        db.add_scenario(scenario, txn)
    page.goto(f"http://127.0.0.1:{httpd.server_port}/?goals#token={httpd.token}")
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Savings Goals")
    page.wait_for_selector("text=Scenario changes")
    page.get_by_role("button", name="Edit", exact=True).first.click()
    overrides = page.locator("form.goal-override")
    overrides.locator("select[name=scenario]").select_option(label="Lean")
    overrides.locator("input[name=override_target]").fill("4000")
    overrides.get_by_role("button", name="Apply to scenario").click()
    page.wait_for_selector("text=Lean: target 4,000.00.")
    assert db.get_scenario(scenario.handle).goal_overrides[goal.handle].target_amount == Money(4000)
    assert "Lean: target 4,000.00" in page.locator("td.goal-changes").first.inner_text()

    _nav(page, "Projection")
    page.wait_for_selector(".projection-goals")
    assert "Goal Car" in page.locator(".projection-goals").inner_text()


def test_a_register_row_is_tagged_and_links_documents(page, served, tmp_path):
    db, _httpd = served
    _open_register(page)
    page.get_by_role("button", name="Tags & documents…").first.click()
    heading = page.locator(".detail-dialog h2").inner_text()
    description = heading.removeprefix("Tags & documents: ")
    page.fill("input[aria-label='Tags']", "Tax, home repair")
    page.get_by_role("button", name="Save tags").click()
    page.wait_for_selector("text=Tags saved.")
    receipt = tmp_path / "receipt.pdf"
    receipt.write_bytes(b"%PDF-1.4")
    page.set_input_files("input[aria-label='Document file']", str(receipt))
    page.get_by_role("button", name="Attach file").click()
    page.wait_for_selector(".detail-dialog span:has-text('receipt.pdf')")
    page.fill("input[aria-label='Document address']", "https://example.com/invoice")
    page.get_by_role("button", name="Link", exact=True).click()
    page.wait_for_selector(".detail-dialog span:has-text('https://example.com/invoice')")

    (tmp_path / "browser attachments" / "receipt.pdf").unlink()
    page.get_by_role("button", name="Done").click()
    page.wait_for_selector("text=Tags: Tax, home repair")
    page.wait_for_selector("text=Documents: 2 (1 missing)")
    [stored] = [item for item in db.iter_transactions() if item.tags]
    assert stored.description == description
    assert stored.attachments == ["receipt.pdf", "https://example.com/invoice"]


def test_scenario_choices_wait_for_a_scenario_but_making_one_never_hides(page, served):
    db, _httpd = served
    with db.transaction("No scenarios") as txn:
        for scenario in list(db.iter_scenarios()):
            db.remove_scenario(scenario.handle, txn)
    for view in ("Plan", "Projection"):
        _nav(page, view)
        page.get_by_role("button", name="New scenario…").wait_for()
        assert page.locator("select[name=scenario]").count() == 0
    page.get_by_role("button", name="New scenario…").click()
    page.wait_for_selector("h2:has-text('Manage scenarios')")
    # Projection was shown before the scenario existed, and offers it afterwards.
    page.get_by_role("button", name="Duplicate…").click()
    page.wait_for_selector("text=Created")
    for view in ("Plan", "Projection"):
        _nav(page, view)
        page.get_by_role("button", name="Manage scenarios…").wait_for()
        assert page.locator("select[name=scenario]").count() == 1


def test_a_scenario_projection_opens_in_its_own_browser_tab(page, served):
    """Like GTK's scenario tabs, each browser tab keeps the scenario it opened with."""
    from breadsched.gen.lib import Scenario

    db, httpd = served
    scenario = Scenario(name="Sabbatical", start=date.today().replace(day=1), years=2)
    with db.transaction("Scenario") as txn:
        db.add_scenario(scenario, txn)
    page.goto(f"http://127.0.0.1:{httpd.server_port}/?view=Projection#token={httpd.token}")
    page.wait_for_selector("select[name=scenario]")
    page.locator("select[name=scenario]").select_option(label="Sabbatical")
    chosen = "document.querySelector('select[name=scenario]')?.selectedOptions[0]?.textContent"
    picked = f"() => {chosen}"
    page.wait_for_function(f"() => {chosen} === 'Sabbatical'")
    with page.context.expect_page() as opened:
        page.get_by_role("button", name="Open in new tab").click()
    other = opened.value
    other.wait_for_selector("select[name=scenario]")
    assert "token=" not in other.url
    assert other.evaluate(picked) == "Sabbatical"
    # Moving the first tab back to Base leaves the scenario tab where it was.
    page.locator("select[name=scenario]").select_option(label="Base scenario")
    page.wait_for_function(f"() => {chosen} === 'Base scenario'")
    assert other.evaluate(picked) == "Sabbatical"


def test_projection_opens_manage_scenarios_on_its_scenario(page, served):
    from breadsched.gen.lib import Scenario

    db, httpd = served
    scenario = Scenario(name="Sabbatical year", start=date.today().replace(day=1), years=3)
    with db.transaction("Scenario") as txn:
        db.add_scenario(scenario, txn)
    page.goto(f"http://127.0.0.1:{httpd.server_port}/?view=Projection#token={httpd.token}")
    page.wait_for_selector("summary:has-text('How the projection reconciles')")
    page.locator("select[name=scenario]").select_option(label="Sabbatical year")
    page.wait_for_function(
        f"() => document.querySelector('select[name=scenario]')?.value === '{scenario.handle}'"
    )
    page.get_by_role("button", name="Manage scenarios…").click()
    page.wait_for_selector("h2:has-text('Manage scenarios')")
    # The list opens on the scenario the Projection showed.
    chosen = page.locator(".toolbar select").first
    assert chosen.evaluate("(select) => select.selectedOptions[0].text") == "Sabbatical year"


def test_projection_shows_how_each_balance_reconciles(page, served):
    _db, httpd = served
    page.goto(f"http://127.0.0.1:{httpd.server_port}/?view=Projection#token={httpd.token}")
    page.wait_for_selector("summary:has-text('How the projection reconciles')")
    page.locator("summary:has-text('How the projection reconciles')").click()
    bridge = page.locator("details.projection-bridge")
    for label in ("Cash", "Investments and property", "Debts", "Net worth"):
        assert bridge.locator(f"h4:has-text('{label}')").count() == 1
    assert bridge.locator("td:has-text('Reconciles exactly')").count() == 4

    page.locator("button.plan-cell-button").first.click()
    dialog = page.locator(".detail-dialog")
    dialog.locator("h3:has-text('How this month reconciles')").wait_for()
    assert dialog.locator("td:has-text('Reconciles exactly')").count() == 4
    assert dialog.locator("td:has-text('Planned events, net of transfers')").count() == 1


def test_a_register_opens_in_its_own_browser_tab(page, served):
    db, httpd = served
    _nav(page, "Register")
    page.wait_for_selector("text=Open in new tab")
    account = page.evaluate("() => state.account")
    with page.context.expect_page() as opened:
        page.get_by_role("button", name="Open in new tab").click()
    other = opened.value
    other.wait_for_selector("text=Open in new tab")
    assert other.evaluate("() => state.account") == account
    assert other.evaluate("() => current") == "Register"


def test_fsa_claims_needing_attention_show_on_both_dashboards(page, served):

    from breadsched.gen.engine import fsa_claims
    from breadsched.gen.lib import (
        Account,
        AccountType,
        FsaClaim,
        FsaClaimAllocation,
        FsaFundingYear,
        Money,
    )

    db, httpd = served
    today = date.today()
    start = today.replace(month=1, day=1)
    assets = next(a for a in db.iter_accounts() if a.name == "Assets")
    account = Account(name="Health FSA", atype=AccountType.FSA, parent=assets.handle)
    account.fsa.years = [
        FsaFundingYear(start, start.replace(month=12, day=31), Money("1000"), None)
    ]
    with db.transaction("FSA") as txn:
        db.add_account(account, txn)
    for provider in ("Clinic", "Dentist"):
        fsa_claims.save_claim(
            db,
            FsaClaim(
                service_date=today - timedelta(days=45),
                provider=provider,
                allocations=[FsaClaimAllocation(account.handle, start)],
            ),
        )
    page.goto(f"http://127.0.0.1:{httpd.server_port}/?claims#token={httpd.token}")
    page.wait_for_selector("text=FSA claims needing attention")
    _nav(page, "FSA Dashboard")
    page.wait_for_selector("text=2 claims need attention.")
    assert page.locator("text=No EOB entered 45 days after the service").count() == 2
    page.locator("select[name=claims_by]").select_option("provider")
    page.wait_for_selector("th:text('Provider') >> nth=1")
    rows = page.locator("table").last.locator("tbody tr").all_inner_texts()
    assert [row.split("\t")[0] for row in rows] == ["Clinic", "Dentist", "All claims"]


def test_fsa_money_on_no_claim_is_listed_and_opens_in_its_register(page, served):
    from breadsched.gen.lib import Account, AccountType, FsaFundingYear, Money, Transaction

    db, httpd = served
    today = date.today()
    start = today.replace(month=1, day=1)
    accounts = {a.name: a for a in db.iter_accounts()}
    account = Account(name="Health FSA", atype=AccountType.FSA, parent=accounts["Assets"].handle)
    account.fsa.years = [
        FsaFundingYear(start, start.replace(month=12, day=31), Money("1000"), None)
    ]
    medical = Account(name="Medical", atype=AccountType.EXPENSE, parent=accounts["Expenses"].handle)
    fee = Transaction.simple(start, "Plan fee", medical.handle, account.handle, "25")
    with db.transaction("FSA") as txn:
        db.add_account(account, txn)
        db.add_account(medical, txn)
        db.add_transaction(fee, txn)
    page.goto(f"http://127.0.0.1:{httpd.server_port}/?fsa#token={httpd.token}")
    _nav(page, "FSA Dashboard")
    page.wait_for_selector("h2:text('Used but not on a claim')")
    row = page.locator("tr", has_text="Plan fee")
    assert "Paid from the card" in row.inner_text() and "25.00" in row.inner_text()
    row.get_by_role("button", name="Open").click()
    page.wait_for_selector(f"tr.jumped[data-transaction='{fee.handle}']")


def test_a_claim_is_closed_and_reopened_in_the_claims_editor(page, served):
    from breadsched.gen.engine import fsa_claims
    from breadsched.gen.lib import (
        Account,
        AccountType,
        FsaClaim,
        FsaClaimAllocation,
        FsaFundingYear,
        Money,
    )

    db, httpd = served
    today = date.today()
    start = today.replace(month=1, day=1)
    assets = next(a for a in db.iter_accounts() if a.name == "Assets")
    account = Account(name="Health FSA", atype=AccountType.FSA, parent=assets.handle)
    account.fsa.years = [
        FsaFundingYear(start, start.replace(month=12, day=31), Money("1000"), None)
    ]
    with db.transaction("FSA") as txn:
        db.add_account(account, txn)
    claim = FsaClaim(
        service_date=start,
        provider="Clinic",
        allocations=[FsaClaimAllocation(account.handle, start)],
    )
    fsa_claims.save_claim(db, claim)
    page.goto(f"http://127.0.0.1:{httpd.server_port}/?claims#token={httpd.token}")
    _nav(page, "FSA Dashboard")
    page.get_by_role("button", name="Manage FSA claims…").click()
    page.wait_for_selector("h2:text('FSA claims')")
    page.get_by_label("Why close").fill("Not worth appealing")
    page.get_by_role("button", name="Close claim").click()
    page.wait_for_selector("text=FSA claim closed.")
    page.wait_for_selector("text=Not worth appealing")
    assert db.get_fsa_claim(claim.handle).close_reason == "Not worth appealing"
    page.get_by_label("Why reopen").fill("Appeal won")
    page.get_by_role("button", name="Reopen").click()
    page.wait_for_selector("text=FSA claim reopened.")
    page.wait_for_selector("text=Reopened: Appeal won")
    assert db.get_fsa_claim(claim.handle).closed_on is None
    # Each allocation can link money paid back into the FSA.
    page.get_by_role("button", name="Edit", exact=True).click()
    page.wait_for_selector("text=Repaid to the FSA")


def test_a_withheld_net_worth_names_what_it_leaves_out(page, served):
    """#236: the label is text beside the value, with the evidence one click away."""
    from breadsched.gen.lib import Account, AccountType, Commodity, Money, Split, Transaction

    db, _httpd = served
    assets = db.get_account_by_name("Assets")
    equity = next(account for account in db.iter_accounts() if account.name == "Equity")
    assert assets is not None
    euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
    cash = Account(name="Euro cash", atype=AccountType.BANK, parent=assets.handle)
    cash.commodity = euro.handle
    opening = Transaction(post_date=date.today().replace(day=1), description="Euro opening")
    opening.currency = euro.handle
    opening.splits = [Split(cash.handle, Money(25)), Split(equity.handle, Money(-25))]
    with db.transaction("Euro cash") as txn:
        if db.get_commodity_by_mnemonic("EUR") is None:
            db.add_commodity(euro, txn)
        else:
            cash.commodity = db.get_commodity_by_mnemonic("EUR").handle
            opening.currency = cash.commodity
        db.add_account(cash, txn)
        db.add_transaction(opening, txn)

    # Leave and return so the Dashboard is fetched again with the new account.
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Accounts")
    _nav(page, "Dashboard")
    summary = page.locator(".dashboard-summary p.neg").first
    summary.wait_for()
    assert summary.inner_text() == "Net worth: Unavailable: 1 amount lacks a quote."
    detail = page.locator(".dashboard-summary p.neg").nth(1).inner_text()
    assert detail.startswith("Assets:Euro cash 25.00 EUR")
    assert detail.endswith("no exchange rate")
    _report(page, "net-worth")
    page.wait_for_selector("h2:has-text('Net worth history')")
    # The withheld point is left out of the charts, which say so, never drawn as zero.
    page.wait_for_selector(".net-worth-history .chart-partial-note")
    assert "Missing quote, so left out" in (
        page.locator(".net-worth-history .chart-partial-note").first.inner_text()
    )


def test_a_scenario_drawdown_is_added_from_manage_scenarios(page, served):
    from decimal import Decimal

    from breadsched.gen.lib import Account, AccountType, Scenario
    from breadsched.gen.services import drawdown_accounts

    db, httpd = served
    today = date.today()
    assets = next(item for item in db.iter_accounts() if item.name == "Assets")
    scenario = Scenario(name="Retire early", start=today.replace(day=1), years=5)
    with db.transaction("Retirement account and scenario") as txn:
        db.add_account(Account(name="IRA", atype=AccountType.RETIREMENT, parent=assets.handle), txn)
        db.add_scenario(scenario, txn)
    sources, targets = drawdown_accounts(db)
    page.goto(f"http://127.0.0.1:{httpd.server_port}/#token={httpd.token}")
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Plan")
    page.get_by_role("button", name="Manage scenarios…").click()
    page.wait_for_selector("h2:has-text('Manage scenarios')")
    page.locator(".toolbar select").first.select_option(label="Retire early")
    page.get_by_role("button", name="Add drawdown…").click()
    editor = page.locator("form.drawdown-editor")
    editor.locator("select[name=account]").select_option(value=sources[0])
    editor.locator("select[name=into]").select_option(value=targets[0])
    editor.locator("input[name=method][value=rate]").check()
    editor.locator("input[name=annual_rate]").fill("4.1")
    editor.get_by_role("button", name="Save drawdown").click()
    page.wait_for_selector("text=Drawdown saved.")
    page.wait_for_selector("text=4.1% of the balance a year")
    (stored,) = db.get_scenario(scenario.handle).drawdowns
    assert (stored.account, stored.into, stored.annual_rate) == (
        sources[0],
        targets[0],
        Decimal("0.041"),
    )


def test_a_scenario_expects_less_of_a_reimbursement(page, served):
    from datetime import timedelta

    from breadsched.gen.lib import AccountClass, Money, Scenario, Transaction
    from breadsched.gen.services.receivables import (
        SaveReceivable,
        attach_expense_split,
        save_receivable,
    )

    db, _httpd = served
    today = date.today()
    expense = next(
        a
        for a in db.iter_accounts()
        if a.account_class is AccountClass.EXPENSE and not a.placeholder and not a.hidden
    )
    bank = next(a for a in db.iter_accounts() if a.name == "Checking")
    visit = Transaction.simple(today, "Clinic", expense.handle, bank.handle, Money("90"))
    scenario = Scenario(name="Careful", start=today.replace(day=1), years=1)
    with db.transaction("Browser fixture") as txn:
        db.add_transaction(visit, txn)
        db.add_scenario(scenario, txn)
    receivable = save_receivable(
        db,
        SaveReceivable(
            incurred_date=today,
            payer="Acme Insurance",
            expected_cash_date=today + timedelta(days=30),
        ),
    ).value
    cost = next(s for s in visit.splits if s.account == expense.handle)
    assert attach_expense_split(db, receivable.handle, visit.handle, cost.handle).ok

    page.wait_for_selector("text=Pending bills")
    _nav(page, "Reimbursable Expenses")
    page.get_by_role("button", name="Open", exact=True).first.click()
    page.wait_for_selector("text=Every scenario expects what this reimbursable expense says.")
    page.fill("input[aria-label='Amount expected in scenario']", "40")
    page.locator("select[aria-label='Scenario']").select_option(label="Careful")
    page.get_by_role("button", name="Apply to scenario").click()
    page.wait_for_selector("text=Scenario changes: Careful: 40.00 expected back")
    stored = db.get_scenario(scenario.handle).reimbursement_overrides[receivable.handle]
    assert (stored.amount, stored.on) == (Money(40), None)


def test_online_quotes_choose_a_source_and_fetch(page, served, monkeypatch, tmp_path):
    from decimal import Decimal

    from breadsched.gen.lib import Commodity
    from breadsched.gen.services.quotes import FetchedQuote
    from breadsched.gen.utils.settings import Settings
    from breadsched.web import quote_resource

    db, _httpd = served
    monkeypatch.setattr(quote_resource, "settings", lambda: Settings(directory=tmp_path / "cfg"))

    class Fetcher:
        def __init__(self, _key):
            pass

        def fetch(self, requests, reporting):
            return (
                [FetchedQuote("G", "tsp", Decimal("18.4521"), "USD", date.today(), "tsp.gov")],
                [],
            )

    monkeypatch.setattr(quote_resource, "make_fetcher", Fetcher)
    with db.transaction("Fund") as txn:
        db.add_commodity(Commodity(namespace="TSP", mnemonic="G", fullname="G Fund"), txn)

    page.wait_for_selector("text=Pending bills")
    _nav(page, "Accounts")
    page.get_by_role("button", name="Online quotes…").click()
    source = page.locator("[aria-label='Quote source for G']")
    source.fill("tsp")
    page.get_by_role("button", name="Get quotes").click()
    page.wait_for_selector("text=G: 18.4521 USD")
    fund = db.get_commodity_by_mnemonic("G")
    assert fund.quote_source == "tsp"
    assert [price.source for price in db.iter_prices(fund.handle)] == ["Online: tsp.gov"]


def test_a_sale_names_its_lots_and_the_gains_report_prints_alone(page, served):
    from breadsched.gen.lib import Account, AccountType, Commodity, Money, Split, Transaction

    db, _httpd = served
    assets = next(item for item in db.iter_accounts() if item.name == "Assets")
    checking = next(item for item in db.iter_accounts() if item.atype is AccountType.BANK)
    fund = Commodity(namespace="FUND", mnemonic="IDX", fullname="Index", fraction=1000)
    account = Account(
        name="Index",
        atype=AccountType.INVESTMENT,
        parent=assets.handle,
        commodity=fund.handle,
        commodity_scu=1000,
    )
    trades = []
    with db.transaction("Trades") as txn:
        db.add_commodity(fund, txn)
        db.add_account(account, txn)
        for when, quantity, value in (
            (date(2024, 1, 10), "10", "1000"),
            (date(2025, 1, 10), "10", "1500"),
            (date(2026, 2, 1), "-5", "-1000"),
        ):
            trade = Transaction(post_date=when, description="Trade")
            trade.currency = checking.commodity
            trade.splits = [
                Split(account.handle, Money(value), quantity=Money(quantity)),
                Split(checking.handle, -Money(value)),
            ]
            db.add_transaction(trade, txn)
            trades.append(trade)

    page.wait_for_selector("text=Pending bills")
    _nav(page, "Accounts")
    page.get_by_role("button", name="Holdings and cost basis…").click()
    page.locator("details.holding summary").first.click()
    page.get_by_role("button", name="Choose the lots sold on 2026-02-01").click()
    page.locator("[aria-label='Shares to sell from the lot bought 2025-01-10']").fill("5")
    page.get_by_role("button", name="Save", exact=True).click()
    page.wait_for_selector("text=named lots")
    assert db.get_transaction(trades[2].handle).splits[0].lot_picks[0].lot == trades[1].handle

    page.get_by_role("button", name="Realized gains…").click()
    dialog = page.locator(".gains-dialog")
    dialog.wait_for()
    assert "bought 2025-01-10: 5 shares, cost 750.00" in dialog.inner_text()
    page.evaluate("window.print = () => { window.__printed = document.body.className; }")
    dialog.get_by_role("button", name="Print").click()
    assert "printing-dialog" in page.evaluate("window.__printed")
    page.emulate_media(media="print")
    assert page.locator("main").is_hidden()
    assert dialog.is_visible()
    page.emulate_media(media="screen")


def test_the_tax_year_marks_accounts_and_tags_and_prints_alone(page, served):
    from breadsched.gen.lib import AccountType, Money, Split, Transaction

    db, _httpd = served
    checking = next(item for item in db.iter_accounts() if item.atype is AccountType.BANK)
    expense = next(item for item in db.iter_accounts() if item.atype is AccountType.EXPENSE)
    expense_name = db.full_name(expense)
    gift = Transaction(post_date=date(2025, 4, 1), description="Gift")
    gift.currency = checking.commodity
    gift.splits = [Split(expense.handle, Money(80)), Split(checking.handle, Money(-80))]
    gift.tags = ["Charity"]
    with db.transaction("Gift") as txn:
        db.add_transaction(gift, txn)

    page.wait_for_selector("text=Pending bills")
    _nav(page, "Accounts")
    page.get_by_role("button", name="Tax year…").click()
    dialog = page.locator(".tax-dialog")
    dialog.wait_for()
    dialog.get_by_label("Tax year").select_option("2025")
    dialog = page.locator(".tax-dialog")
    page.wait_for_selector(".tax-dialog h2:has-text('Tax year 2025')")
    assert "No account is marked tax-relevant." in dialog.inner_text()
    assert "Income by source" in dialog.inner_text()

    dialog.get_by_role("button", name="Tax-relevant accounts and tags…").click()
    page.get_by_label("Tag Charity is tax-relevant").check()
    page.get_by_label(f"{expense_name} is tax-relevant").check()
    page.locator(".tax-marks-backdrop").get_by_role("button", name="Save", exact=True).click()
    page.wait_for_selector(".tax-dialog >> text=BreadSched")
    dialog = page.locator(".tax-dialog")
    text = dialog.inner_text()
    assert expense_name in text and "Charity" in text and "80.00" in text
    assert db.get_account(expense.handle).planning.tax_relevant is True
    assert db.get_metadata("tax.tags") == ["Charity"]

    page.evaluate("window.print = () => { window.__printed = document.body.className; }")
    dialog.get_by_role("button", name="Print").click()
    assert "printing-dialog" in page.evaluate("window.__printed")
    page.emulate_media(media="print")
    assert page.locator("main").is_hidden()
    assert dialog.is_visible()
    page.emulate_media(media="screen")


def test_ranged_reports_run_when_opened_from_reports(page):
    """Chosen from Reports, not from the Plan, both take a range of months."""
    _nav(page, "Reports")
    page.wait_for_selector("h3:has-text('Spending over time')")
    assert page.get_by_label("Report").evaluate("(node) => node.value") == "expense-explorer"
    start = page.locator(".breadlet-options input[name=from]")
    through = page.locator(".breadlet-options input[name=through]")
    assert re.fullmatch(r"\d{4}-\d{2}", start.input_value())
    assert through.input_value() == f"{date.today().year}-12"
    # The range chosen is the range asked for.
    last = through.input_value()
    start.fill(last)
    with page.expect_response(lambda reply: f"from={last}&through={last}&" in reply.url) as reply:
        page.locator(".breadlet-options").get_by_role("button", name="Run", exact=True).click()
    assert reply.value.ok
    page.get_by_label("Report").select_option("budget-jars")
    page.wait_for_selector(".jars-backdrop")
    page.locator(".jars-backdrop").get_by_role("button", name="Close", exact=True).click()
    # The Plan's range carries over, so the fields are filled in rather than blank.
    _nav(page, "Plan")
    page.get_by_role("button", name="Expense Explorer…", exact=True).click()
    page.wait_for_function("() => document.body.dataset.view === 'Reports'")
    page.wait_for_selector("h3:has-text('Spending over time')")
    assert re.fullmatch(r"\d{4}-\d{2}", start.input_value())


def test_a_slow_report_does_not_replace_the_one_chosen_after_it(page):
    held = []
    page.route(
        "**/api/expense-explorer*",
        lambda route: route.continue_() if held else held.append(route),
    )
    _nav(page, "Reports")
    page.wait_for_selector(".breadlet-output:has-text('Running…')")
    page.get_by_label("Report").select_option("net-worth")
    page.wait_for_selector("h2:has-text('Net worth history')")
    assert held
    held[0].continue_()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1500)
    assert page.locator("h2:has-text('Net worth history')").count() == 1
    assert page.locator(".expense-explorer").count() == 0


def test_budget_jars_open_from_the_plan_and_print_alone(page, served):
    from breadsched.gen.lib import (
        AccountType,
        Money,
        PeriodType,
        Recurrence,
        ScheduledSplit,
        ScheduledTransaction,
    )

    db, _httpd = served
    checking = next(item for item in db.iter_accounts() if item.atype is AccountType.BANK)
    expense = next(
        item
        for item in db.iter_accounts()
        if item.atype is AccountType.EXPENSE and not item.placeholder
    )
    estimate = ScheduledTransaction(
        name="Market estimate",
        recurrence=Recurrence(PeriodType.MONTH, interval=1, start=date(2026, 1, 20)),
        splits=[
            ScheduledSplit(expense.handle, Money(600)),
            ScheduledSplit(checking.handle, Money(-600)),
        ],
    )
    estimate.placeholder = True
    with db.transaction("Estimate") as txn:
        db.add_scheduled(estimate, txn)

    page.wait_for_selector("text=Pending bills")
    _nav(page, "Plan")
    page.get_by_role("button", name="Budget jars…").click()
    dialog = page.locator(".jars-dialog")
    dialog.wait_for()
    assert "Market estimate (estimate)" in dialog.inner_text()
    assert db.full_name(expense) in dialog.inner_text()
    # Each account's charts are drawn with their tables; a column names its amount.
    figure = dialog.locator(".model-chart").first
    assert figure.locator("svg path").count() >= 1
    # Which series is drawn first depends on today's date (actual spending in the
    # sample book is dated from it), so look for the planned series among them all.
    titles = figure.locator("svg path title").all_text_contents()
    assert any("Planned" in title for title in titles)
    assert figure.locator("table").count() == 1
    dialog.get_by_label("Group by").select_option("year")
    page.wait_for_selector(".jars-dialog >> text=Market estimate (estimate)")
    dialog = page.locator(".jars-dialog")
    page.evaluate("window.print = () => { window.__printed = document.body.className; }")
    dialog.get_by_role("button", name="Print").click()
    assert "printing-dialog" in page.evaluate("window.__printed")
    page.emulate_media(media="print")
    assert page.locator("main").is_hidden()
    assert dialog.is_visible()
    page.emulate_media(media="screen")


def test_the_projection_chart_is_the_shared_line_chart_with_its_values(page):
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Projection")
    figure = page.locator(".model-chart").first
    figure.wait_for()
    assert "Projected cash, investments, and net worth" in figure.locator("figcaption").inner_text()
    # One line per series, a hover title per month, and the exact values behind a toggle.
    assert figure.locator("svg path").count() >= 3
    hit = figure.locator("svg rect.chart-hit title").first.text_content()
    assert hit.splitlines()[1].startswith("Cash: ")
    values = figure.locator("details.chart-values")
    assert values.locator("tbody tr").count() >= 12
    values.locator("summary").click()
    assert values.locator("table").is_visible()
    # Year-end balances by account, stacked, with each year's net worth as its total.
    balances = page.locator("figure.model-chart[data-key='projection_balances']")
    assert balances.count() == 1
    assert balances.locator("svg path[fill^='var(--series-']").count() >= 1
    assert "Total" in balances.locator("details.chart-values thead").text_content()


def _add_fund(db):
    """A security account with one imported buy, as a GnuCash book would bring it (#323)."""
    from breadsched.gen.lib import Account, AccountType, Commodity, Money, Split, Transaction

    usd = next(item for item in db.iter_commodities() if item.is_currency)
    parent = next(a for a in db.iter_accounts() if db.full_name(a) == "Assets")
    cash = next(
        a
        for a in db.iter_accounts()
        if a.atype is AccountType.BANK and not a.hidden and not a.placeholder
    )
    fund = Commodity(namespace="FUND", mnemonic="VTTHX", fullname="Target 2035", fraction=1000)
    account = Account(
        name="VTTHX",
        atype=AccountType.INVESTMENT,
        parent=parent.handle,
        commodity=fund.handle,
        commodity_scu=1000,
    )
    buy = Transaction(post_date=date(2026, 2, 3), description="Fund buy")
    buy.currency = usd.handle
    buy.splits = [
        Split(account.handle, Money("250"), quantity=Money("10.123")),
        Split(cash.handle, Money("-250")),
    ]
    with db.transaction("Fund") as txn:
        db.add_commodity(fund, txn)
        db.add_account(account, txn)
        db.add_transaction(buy, txn)
    return account, cash


def test_a_security_register_shows_and_takes_shares(page, served):
    from breadsched.gen.lib import Money

    db, httpd = served
    account, cash = _add_fund(db)
    # The page drops its token from the address once read, so open it afresh.
    page.goto("about:blank")
    page.goto(f"http://127.0.0.1:{httpd.server_port}/#token={httpd.token}")
    _open_register(page)
    page.locator("select").first.select_option(account.handle)
    page.wait_for_selector("th:has-text('Shares Held')")
    row = page.locator("tr:has-text('Fund buy')").first
    assert "10.123" in row.inner_text() and "24.696236" in row.inner_text()
    page.wait_for_selector("text=10.123 VTTHX shares · no quote; ledger amount 250.00")

    _blank(page, "description").fill("Browser fund buy")
    _blank(page, "transfer account").select_option(cash.handle)
    _blank(page, "shares").fill("8")
    _blank(page, "price").fill("30.25")
    _blank(page, "price").press("Tab")
    page.wait_for_function(
        "() => [...document.querySelectorAll('tr.entry-row input.num')]"
        ".some((node) => node.value === '242.00')"
    )
    _blank(page, "price").press("Enter")
    page.wait_for_selector("text=Posted Browser fund buy.")
    posted = next(t for t in db.iter_transactions() if t.description == "Browser fund buy")
    mine = posted.split_for(account.handle)
    assert (mine.value, mine.quantity) == (Money("242.00"), Money(8))
    page.wait_for_selector("text=18.123 VTTHX shares")

    # Enter straight from the price cell still works the amount out first.
    _blank(page, "description").fill("Quick fund buy")
    _blank(page, "transfer account").select_option(cash.handle)
    _blank(page, "shares").fill("2")
    _blank(page, "price").fill("25")
    _blank(page, "price").press("Enter")
    page.wait_for_selector("text=Posted Quick fund buy.")
    quick = next(t for t in db.iter_transactions() if t.description == "Quick fund buy")
    assert (quick.split_for(account.handle).value, quick.split_for(account.handle).quantity) == (
        Money(50),
        Money(2),
    )

    before = sorted(t.handle for t in db.iter_transactions())
    _blank(page, "description").fill("No shares")
    _blank(page, "transfer account").select_option(cash.handle)
    page.locator("tr.entry-row [aria-label='New transaction buy']").first.fill("10")
    page.locator("tr.entry-row [aria-label='New transaction buy']").first.press("Enter")
    page.wait_for_selector("text=Enter the shares bought or sold, or a price and an amount.")
    assert sorted(t.handle for t in db.iter_transactions()) == before


def test_an_exchange_between_funds_takes_both_funds_shares(page, served):
    """The other fund's shares are asked for on its split line, and a cleared Sell
    amount is worked out again under Sell, so an exchange can be saved."""
    from breadsched.gen.lib import Account, AccountType, Commodity, Money

    db, httpd = served
    account, _cash = _add_fund(db)
    fund = Commodity(namespace="FUND", mnemonic="OTHER", fullname="Other fund", fraction=1000)
    other = Account(
        name="Other Fund",
        atype=AccountType.INVESTMENT,
        parent=account.parent,
        commodity=fund.handle,
        commodity_scu=1000,
    )
    with db.transaction("Other fund") as txn:
        db.add_commodity(fund, txn)
        db.add_account(other, txn)
    page.goto("about:blank")
    page.goto(f"http://127.0.0.1:{httpd.server_port}/#token={httpd.token}")
    _open_register(page)
    page.locator("select").first.select_option(account.handle)
    page.wait_for_selector("th:has-text('Shares Held')")

    _blank(page, "description").fill("Exchange")
    _blank(page, "transfer account").select_option(other.handle)
    _blank(page, "shares").fill("2")
    sell = page.locator("tr.entry-row [aria-label='New transaction sell']").first
    sell.fill("100")
    sell.press("Enter")
    page.wait_for_selector("text=on its split line.")
    assert not any(t.description == "Exchange" for t in db.iter_transactions())
    theirs = page.locator("[aria-label='New split 2 shares']")
    theirs.fill("4")
    theirs.press("Tab")

    sold = page.locator("[aria-label='New split 1 sell']")
    sold.fill("")
    sold.press("Tab")
    page.wait_for_function(
        "() => document.querySelector(\"[aria-label='New split 1 sell']\").value === '100.00'"
    )
    assert page.locator("[aria-label='New split 1 buy']").input_value() == ""
    sold.press("Enter")
    page.wait_for_selector("text=Posted Exchange.")
    saved = next(t for t in db.iter_transactions() if t.description == "Exchange")
    assert saved.split_for(account.handle).quantity == Money(-2)
    assert saved.split_for(other.handle).quantity == Money(4)

    # Opening the stored exchange's splits keeps the other fund's shares.
    page.locator("tr:has-text('Exchange')").first.click()
    page.locator("tr.entry-row").get_by_role("button", name="Split").first.click()
    page.wait_for_selector("[aria-label='Edited split 2 shares']")
    assert page.locator("[aria-label='Edited split 2 shares']").input_value() == "4"


def test_a_cash_register_shows_a_security_leg_and_asks_which_value_changes(page, served):
    """#407: the checking register shows a purchase's shares and price, and changing
    one of three filled values asks which other changes."""
    db, httpd = served
    account, cash = _add_fund(db)
    page.goto("about:blank")
    page.goto(f"http://127.0.0.1:{httpd.server_port}/#token={httpd.token}")
    _open_register(page)
    page.locator("select").first.select_option(cash.handle)
    page.wait_for_selector("th:has-text('Shares')")
    row = page.locator("tr:has-text('Fund buy')").first
    assert "10.123" in row.inner_text() and "24.696236" in row.inner_text()

    # In the fund's own register, all three are filled; changing the amount asks.
    page.locator("select").first.select_option(account.handle)
    page.wait_for_selector("th:has-text('Shares Held')")
    page.locator("tr:has-text('Fund buy')").first.click()
    buy = page.locator("tr.entry-row [aria-label$='buy']").first
    buy.fill("300")
    buy.press("Tab")
    page.wait_for_selector(".trade-question")
    assert "You changed the amount." in page.locator(".trade-question").inner_text()
    page.get_by_role("button", name="Change the price").click()
    page.wait_for_function(
        "() => [...document.querySelectorAll('tr.entry-row input.num')]"
        ".some((node) => node.value === '29.635484')"
    )


def test_deleting_a_rule_asks_first(page, served):
    # #335: every delete asks before it removes anything, in the browser too.
    from breadsched.gen.services.categorization import list_rules

    db, _httpd = served
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Rules")
    page.wait_for_selector("text=No rules yet.")
    page.fill("input[name=description]", "Corner Store")
    page.get_by_role("button", name="Add rule").click()
    page.wait_for_selector("td:has-text('Description corner store')")
    assert len(list_rules(db)) == 1

    asked: list[str] = []

    def answer(accept):
        def handle(dialog):
            asked.append(dialog.message)
            dialog.accept() if accept else dialog.dismiss()

        return handle

    page.once("dialog", answer(False))
    page.get_by_role("button", name="Delete").click()
    page.wait_for_timeout(300)
    assert asked == ["Delete the rule for “corner store”?"]
    assert len(list_rules(db)) == 1
    page.once("dialog", answer(True))
    page.get_by_role("button", name="Delete").click()
    page.wait_for_selector("text=No rules yet.")
    assert list_rules(db) == []


def test_reconciliation_marks_entries_after_the_statement(page, served):
    """#362: later entries are listed, marked, and never checked by default."""
    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    page.get_by_role("button", name="Reconcile…").click()
    early = min(t.post_date for t in db.iter_transactions(account=register))
    page.locator(".detail-dialog").get_by_label("Statement date", exact=True).fill(
        early.isoformat()
    )
    page.locator(".detail-dialog").get_by_role("textbox", name="Ending balance").fill("0")
    page.get_by_role("button", name="Start reconciliation").click()
    later = page.locator(".detail-dialog tr.after-statement")
    later.first.wait_for()
    assert later.count() >= 1
    assert "after statement" in later.first.inner_text()
    assert not later.first.locator("input[type=checkbox]").is_checked()
    page.wait_for_selector(".detail-dialog >> text=Funds in")


def test_a_share_account_reconciles_in_shares(page, served):
    """A fund's statement gives shares: the browser's reconcile window counts shares,
    with the fund's decimal places and symbol, never what the shares cost."""
    from breadsched.gen.lib import Account, AccountType, Commodity, Money, Split, Transaction

    db, _httpd = served
    page.wait_for_selector("text=Pending bills")
    [assets] = [a for a in db.iter_accounts() if db.full_name(a) == "Assets"]
    cash = next(a for a in db.iter_accounts() if a.parent == assets.handle)
    fund = Commodity(namespace="FUND", mnemonic="TDF2050", fullname="Target", fraction=1000)
    shares = Account(
        name="Target 2050",
        atype=AccountType.INVESTMENT,
        parent=assets.handle,
        commodity=fund.handle,
    )
    with db.transaction("Fund") as txn:
        db.add_commodity(fund, txn)
        db.add_account(shares, txn)
        for when, value, quantity in (
            (date(2030, 1, 5), "250.00", "10.125"),
            (date(2030, 1, 20), "150.00", "4.5"),
        ):
            buy = Transaction(post_date=when, description="Fund buy")
            buy.add_split(Split(shares.handle, Money(value), quantity=Money(quantity)))
            buy.add_split(Split(cash.handle, -Money(value)))
            db.add_transaction(buy, txn)
    page.evaluate("(handle) => openReconciliation({handle})", shares.handle)
    dialog = page.locator(".detail-dialog")
    ending = dialog.get_by_role("textbox", name="Ending balance (TDF2050)")
    assert ending.get_attribute("placeholder") == "0.000"
    # Quick charges and credits are amounts in the book's currency.
    assert dialog.locator(".statement-lines").count() == 0
    dialog.get_by_label("Statement date", exact=True).fill("2030-01-31")
    ending.fill("14.625")
    page.get_by_role("button", name="Start reconciliation").click()
    rows = dialog.locator("tr", has_text="Fund buy")
    rows.first.wait_for()
    assert sorted(rows.locator("td.num").all_inner_texts()) == [
        "10.125 TDF2050",
        "4.500 TDF2050",
    ]
    for check in rows.locator("input[type=checkbox]").all():
        check.check()
    dialog.get_by_role("button", name="Save checks").click()
    page.wait_for_selector(".detail-dialog >> text=Difference 0.000 TDF2050")
    assert "Checked 14.625 TDF2050" in dialog.inner_text()


def test_a_statement_line_takes_a_date_of_its_own(page, served):
    """A charge or credit from the statement is dated on it until given its own date."""
    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    page.get_by_role("button", name="Reconcile…").click()
    dialog = page.locator(".detail-dialog")
    dialog.get_by_label("Statement date", exact=True).fill("2030-01-31")
    line = dialog.locator(".statement-line").last
    when = line.get_by_label("Statement line date")
    assert when.input_value() == "2030-01-31"
    when.fill("2030-01-12")
    dialog.get_by_label("Statement date", exact=True).fill("2030-02-28")
    assert when.input_value() == "2030-01-12"  # its own date stays
    line.get_by_label("Statement line description").fill("Paper statement fee")
    line.get_by_label("Statement line amount").fill("-3")
    line.get_by_role("button", name="Add").click()
    page.wait_for_selector("text=Added Paper statement fee on 2030-01-12")
    [fee] = [t for t in db.iter_transactions() if t.description == "Paper statement fee"]
    assert fee.post_date.isoformat() == "2030-01-12"
    assert fee.split_for(register) is not None


def test_minus_on_a_line_just_added_forgets_its_account(page, served):
    """#505: − on the line an entry was typed and added on stops the next statement
    offering a line for the entry's account."""
    from breadsched.gen.engine import reconciliation

    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    page.get_by_role("button", name="Reconcile…").click()
    dialog = page.locator(".detail-dialog")
    lines = dialog.locator(".statement-line")
    lines.first.wait_for()
    typed = lines.last
    typed.get_by_label("Statement line description").fill("One-time fee")
    typed.get_by_label("Statement line amount").fill("-3")
    other = typed.get_by_label("Statement line account").input_value()
    typed.get_by_role("button", name="Add").click()
    page.wait_for_selector("text=Added One-time fee")
    assert [line[1] for line in reconciliation.remembered_lines(db, register)] == [other]
    count = lines.count()
    typed.get_by_label("Statement line amount").click()
    dialog.get_by_role("button", name="Remove the chosen line").click()
    page.wait_for_function(
        f"() => document.querySelectorAll('.detail-dialog .statement-line').length === {count - 1}"
    )
    assert reconciliation.remembered_lines(db, register) == ()
    assert [t for t in db.iter_transactions() if t.description == "One-time fee"]


def test_statement_lines_come_and_go_and_an_unadded_amount_asks_first(page, served):
    """#492: + adds a line, − removes the chosen one (forgetting a remembered line),
    and Start with an amount typed but not added asks before discarding it."""
    from datetime import date

    from breadsched.gen.engine import reconciliation
    from breadsched.gen.lib import Money
    from breadsched.gen.services import AddStatementEntry, add_statement_entry

    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    other = next(a.handle for a in db.iter_accounts() if a.handle != register and not a.placeholder)
    added = add_statement_entry(
        db, AddStatementEntry(register, other, date(2030, 1, 31), "Service fee", Money("-4"))
    )
    assert added.value is not None
    page.get_by_role("button", name="Reconcile…").click()
    dialog = page.locator(".detail-dialog")
    lines = dialog.locator(".statement-line")
    lines.first.wait_for()
    assert lines.count() == 2
    dialog.get_by_role("button", name="Add a line").click()
    assert lines.count() == 3
    assert lines.last.evaluate("node => node.classList.contains('chosen')")
    dialog.get_by_role("button", name="Remove the chosen line").click()
    assert lines.count() == 2
    remembered = lines.first
    assert remembered.get_by_label("Statement line description").input_value() == "Service fee"
    remembered.get_by_label("Statement line amount").click()
    dialog.get_by_role("button", name="Remove the chosen line").click()
    # Forgotten in the book first, then taken off the page.
    page.wait_for_function(
        "() => document.querySelectorAll('.detail-dialog .statement-line').length === 1"
    )
    assert not dialog.locator(".statement-line.chosen").count()
    assert reconciliation.remembered_lines(db, register) == ()

    asked: list[str] = []

    def answer(accept):
        def handle(question):
            asked.append(question.message)
            question.accept() if accept else question.dismiss()

        return handle

    dialog.get_by_label("Statement date", exact=True).fill("2030-01-31")
    dialog.get_by_role("textbox", name="Ending balance").fill("0")
    lines.last.get_by_label("Statement line amount").fill("2.50")
    page.once("dialog", answer(False))
    dialog.get_by_role("button", name="Start reconciliation").click()
    page.wait_for_timeout(300)
    assert len(asked) == 1 and "(2.50)" in asked[0]
    assert lines.last.get_by_label("Statement line amount").input_value() == "2.50"
    assert reconciliation.open_for_account(db, register) is None
    page.once("dialog", answer(True))
    dialog.get_by_role("button", name="Start reconciliation").click()
    page.wait_for_selector(".detail-dialog >> text=Funds in")
    assert reconciliation.open_for_account(db, register) is not None


def test_a_reconciliation_row_opens_its_transaction_in_the_register(page, served):
    """#374: Edit on a statement row saves the checks and edits the row in place."""
    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    page.get_by_role("button", name="Reconcile…").click()
    latest = max(t.post_date for t in db.iter_transactions(account=register))
    page.locator(".detail-dialog").get_by_label("Statement date", exact=True).fill(
        latest.isoformat()
    )
    page.locator(".detail-dialog").get_by_role("textbox", name="Ending balance").fill("0")
    page.get_by_role("button", name="Start reconciliation").click()
    first = page.locator(".detail-dialog tbody tr").first
    first.wait_for()
    first.locator("input[type=checkbox]").check()
    split = first.locator("input[type=checkbox]").get_attribute("value")
    first.get_by_role("button", name="Edit").click()
    page.locator(".detail-dialog").wait_for(state="detached")
    page.locator("tr.entry-row").first.wait_for()
    from breadsched.gen.lib import ReconciliationStatus

    session = next(
        item
        for item in db.iter_reconciliations(register)
        if item.status is ReconciliationStatus.OPEN
    )
    assert split in session.selected_splits
    page.get_by_role("button", name="Back to reconciliation").click()
    page.locator(".detail-dialog").wait_for()
    assert page.locator(f".detail-dialog input[value='{split}']").is_checked()


def test_reconciliation_headings_sort_the_entries_and_keep_checks(page, served):
    """#377: a column heading orders the statement's entries; again reverses them."""
    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    page.get_by_role("button", name="Reconcile…").click()
    latest = max(t.post_date for t in db.iter_transactions(account=register))
    page.locator(".detail-dialog").get_by_label("Statement date", exact=True).fill(
        latest.isoformat()
    )
    page.locator(".detail-dialog").get_by_role("textbox", name="Ending balance").fill("0")
    page.get_by_role("button", name="Start reconciliation").click()
    rows = page.locator(".detail-dialog tbody tr")
    rows.first.wait_for()
    first = rows.first.locator("input[type=checkbox]")
    first.uncheck()
    checked_split = first.get_attribute("value")
    first.check()

    def amounts() -> list[float]:
        cells = page.locator(".detail-dialog tbody tr td.num").all_inner_texts()
        return [abs(float(text.replace(",", "").replace("(", "-").strip(")"))) for text in cells]

    page.get_by_role("button", name="Amount").click()
    page.get_by_role("button", name="Amount ▲").wait_for()
    assert amounts() == sorted(amounts())
    page.get_by_role("button", name="Amount ▲").click()
    page.get_by_role("button", name="Amount ▼").wait_for()
    assert amounts() == sorted(amounts(), reverse=True)
    # The check made before sorting was saved and is still shown.
    assert page.locator(f".detail-dialog input[value='{checked_split}']").is_checked()
    page.get_by_role("button", name="✓").click()
    page.get_by_role("button", name="✓ ▲").wait_for()
    assert rows.first.locator("input[type=checkbox]").is_checked()


def test_a_schedule_repeats_every_n_units_with_a_calculated_amount(page, served):
    """#370: Every N weeks/months/years, and arithmetic in the amount."""
    from breadsched.gen.lib import Money

    db, _httpd = served
    _nav(page, "Scheduled")
    page.get_by_role("button", name="New scheduled…").click()
    form = page.locator(".detail-dialog form")
    form.locator("input[name=name]").fill("Every four weeks")
    form.locator("input[name=amount]").fill("76.84*1.06")
    expense = next(
        a for a in db.iter_accounts() if a.account_class.value == "expense" and not a.placeholder
    )
    bank = next(a for a in db.iter_accounts() if a.atype.value == "BANK" and not a.placeholder)
    form.locator("select[name=category]").select_option(expense.handle)
    form.locator("select[name=funding]").select_option(bank.handle)
    form.locator("select[name=frequency]").select_option("weeks")
    form.locator("input[name=interval]").fill("4")
    form.locator("select[name=frequency]").select_option("once")
    assert form.locator("input[name=interval]").is_hidden()
    form.locator("select[name=frequency]").select_option("weeks")
    assert form.locator("input[name=interval]").is_visible()
    form.locator("input[name=start]").fill("2026-01-06")
    form.get_by_role("button", name="Save").click()
    page.wait_for_function("() => !document.querySelector('.detail-dialog form')")
    saved = next(item for item in db.iter_scheduled() if item.name == "Every four weeks")
    assert (saved.recurrence.period.value, saved.recurrence.interval) == ("week", 4)
    assert saved.amount() == Money("81.45")


def test_the_first_due_date_follows_the_frequency_of_a_transactions_draft(page, served):
    """#517: Make scheduled… starts one repeat after the transaction, at whatever
    frequency is chosen, until a first due date is typed."""
    from datetime import date

    from breadsched.gen.lib import Transaction

    db, _httpd = served
    expense = next(
        a for a in db.iter_accounts() if a.account_class.value == "expense" and not a.placeholder
    )
    bank = next(a for a in db.iter_accounts() if a.atype.value == "BANK" and not a.placeholder)
    with db.transaction("Paid") as txn:
        paid = Transaction.simple(date(2026, 1, 31), "Gym", expense.handle, bank.handle, "40")
        db.add_transaction(paid, txn)
    _nav(page, "Scheduled")
    page.evaluate(
        """async (transaction) => openScheduledEditor(
             await get("/api/scheduled?days=90"),
             await post("/api/scheduled/draft", {transaction}))""",
        paid.handle,
    )
    form = page.locator(".detail-dialog form")
    start = form.locator("input[name=start]")
    unit = form.locator("select[name=frequency]")

    def shows(value):
        page.wait_for_function(
            "(value) => document.querySelector('.detail-dialog input[name=start]').value === value",
            arg=value,
        )

    shows("2026-02-28")
    unit.select_option("weeks")
    shows("2026-02-07")
    form.locator("input[name=interval]").fill("2")
    form.locator("input[name=interval]").press("Tab")
    shows("2026-02-14")
    start.fill("2026-03-10")
    with page.expect_response("**/api/scheduled/occurrences"):
        unit.select_option("years")
    assert start.input_value() == "2026-03-10"
    # Back on the date worked out, saving at once waits for the new frequency's.
    start.fill("2026-02-14")
    unit.select_option("months")
    form.locator("input[name=interval]").fill("1")
    form.get_by_role("button", name="Save").click()
    page.wait_for_function("() => !document.querySelector('.detail-dialog form')")
    [saved] = [item for item in db.iter_scheduled() if item.name == "Gym"]
    assert saved.recurrence.occurrences(date(2026, 3, 31)) == [date(2026, 2, 28), date(2026, 3, 31)]


def test_the_last_split_line_holds_the_rest_and_tab_skips_to_withdrawal(page, served):
    """#369: an unbalanced split offers the rest on its empty line; an expense
    transfer tabs to the money-out column."""
    from breadsched.gen.lib import AccountClass

    db, _httpd = served
    _open_register(page)
    register = page.locator("select").first.input_value()
    expense = next(
        a
        for a in db.iter_accounts()
        if a.account_class is AccountClass.EXPENSE and not a.placeholder and not a.hidden
    )
    other = next(
        a
        for a in db.iter_accounts()
        if a.account_class is AccountClass.EXPENSE
        and not a.placeholder
        and not a.hidden
        and a.handle != expense.handle
    )
    transfer = page.locator("[aria-label='New transaction transfer account']")
    transfer.select_option(expense.handle)
    transfer.focus()
    page.keyboard.press("Tab")
    focused = page.evaluate("() => document.activeElement.getAttribute('aria-label')")
    # The second amount cell of the new row is the money-out column.
    amounts = page.locator("tr.entry-row:has([aria-label='New transaction description']) input.num")
    decrease_label = amounts.nth(1).get_attribute("aria-label")
    assert focused == decrease_label

    _blank(page, "description").fill("Split rest")
    page.locator(f"[aria-label='{decrease_label}']").fill("9.00")
    page.locator("tr:has([aria-label='New transaction description'])").get_by_role(
        "button", name="Split", exact=True
    ).click()
    page.wait_for_selector("[aria-label='New split 3 account']")
    # Take 4.00 off the expense line: the empty third line shows the 4.00 left.
    lines = page.locator("tr.entry-line")
    expense_row = lines.filter(has=page.locator(f"option[value='{expense.handle}']:checked"))
    for field in expense_row.locator("input.num").all():
        if field.input_value():
            field.fill("5.00")
            field.dispatch_event("input")
    rest = page.locator("tr.entry-line input.rest")
    assert rest.count() == 1 and rest.get_attribute("placeholder") == "4.00"
    page.locator("[aria-label='New split 3 account']").select_option(other.handle)
    assert rest.count() == 0 or rest.input_value() == "4.00"
    page.locator("[aria-label='New transaction description']").press("Enter")
    page.wait_for_selector("text=Posted Split rest.")
    stored = next(t for t in db.iter_transactions() if t.description == "Split rest")
    values = {split.account: split.value for split in stored.splits}
    assert values[register] == -values[expense.handle] - values[other.handle]
    assert abs(values[other.handle].to_decimal()) == 4


def test_configure_dashboard_sets_sections_groups_and_columns(page, served):
    """Configure Dashboard holds the horizons, sections, groups, and columns (#381)."""
    db, _httpd = served
    page.wait_for_selector("text=Pending bills")
    # The horizons moved off the page into the dialog.
    assert page.locator("#view input[type=number]").count() == 0
    page.get_by_role("button", name="Configure Dashboard…").click()
    dialog = page.locator(".dashboard-config")
    dialog.wait_for()
    dialog.locator("input[type=number]").first.fill("45")
    dialog.locator("input[name=section-bills]").uncheck()
    dialog.locator("input[name=section-reimbursables]").check()
    # Expected income: hide Frequency (index 3) for this browser only.
    dialog.locator("input[name=column-dashboard-income-3]").uncheck()
    assert dialog.locator("input[name=column-dashboard-income-0]").is_disabled()

    # A new group takes an account typed into its searchable picker.
    dialog.get_by_role("button", name="Add group").click()
    card = dialog.locator(".card").last
    card.locator("input").first.fill("Browser group")
    account = page.evaluate(
        "() => document.querySelector('#dashboard-config-accounts option').value"
    )
    card.get_by_label("Add an account").fill(account)
    card.get_by_role("button", name="Add", exact=True).click()
    assert card.locator(".group-members li").count() == 1
    dialog.get_by_role("button", name="Save").click()
    page.wait_for_selector(".dashboard-config", state="detached")

    page.wait_for_selector("text=Pending reimbursables")
    assert page.locator("h2", has_text="Pending bills").count() == 0
    income = page.locator("h2", has_text="Expected income").locator("xpath=following-sibling::*[1]")
    headers = income.locator("th").all_inner_texts()
    assert "Frequency" not in headers and "Item" in headers
    assert page.locator(".split-chart text", has_text="Needed in 45 days").count() == 1

    from user_fixtures import own_preference

    from breadsched.gen.engine.dashboard import DashboardConfig

    # The page is the computer account's, so its own Dashboard.
    stored = DashboardConfig.load(db, own_preference(db, "dashboard"))
    assert stored.liquidity_days == 45
    assert stored.shows("bills") is False and stored.shows("reimbursables") is True
    [group] = [item for item in stored.groups if item.name == "Browser group"]
    assert len(group.accounts) == 1
    # Columns are the browser's, not the book's.
    assert "Frequency" not in str(db.get_metadata("dashboard"))


def _tile_keys(page) -> list[str]:
    return [tile.get_attribute("data-key") for tile in page.locator(".dashboard-tile").all()]


def test_arranging_the_dashboard_moves_resizes_hides_and_adds_items(page, served):
    """Arrange: items move by their arrows or by dragging their title, resize by
    their size or by dragging their corner, hide, and come back; Done saves."""
    expect = sync_api.expect
    db, _httpd = served
    _nav(page, "Dashboard")
    expect(page.locator(".dashboard-tile").first).to_be_visible()
    default = _tile_keys(page)
    assert default[:4] == ["summary", "cash_flow", "groups", "bills"]
    assert "w4" in page.locator('[data-key="summary"]').get_attribute("class")
    page.get_by_role("button", name="Arrange", exact=True).click()
    expect(page.locator(".dashboard-arrange-bar")).to_be_visible()
    expect(page.get_by_role("button", name="Arrange", exact=True)).to_be_disabled()
    # Every item shows while arranging, even one with nothing to show yet.
    expect(page.locator('[data-key="goals"]')).to_contain_text("Nothing to show right now.")

    # While arranging, a bill's name opens nothing.
    page.locator('[data-key="bills"] .link-button').first.click()
    expect(page.locator(".detail-dialog")).to_have_count(0)

    page.get_by_role("button", name="Move earlier: Pending bills").click()
    assert _tile_keys(page).index("bills") == _tile_keys(page).index("groups") - 1
    # Dragging an item's title onto the left half of another puts it before that one.
    handle = page.locator('[data-key="income"] .tile-handle')
    summary = page.locator('[data-key="summary"]')
    handle.drag_to(summary, target_position={"x": 20, "y": 40})
    assert _tile_keys(page)[0] == "income"

    width = page.get_by_label("Width in columns: Pending bills")
    width.fill("1")
    width.dispatch_event("change")
    expect(page.locator('[data-key="bills"]')).to_have_class(re.compile(r"\bw1\b"))
    # Its corner resizes it by whole columns and rows.
    grip = page.locator('[data-key="bills"] .resize-grip')
    box = grip.bounding_box()
    column = page.locator(".dashboard-grid").bounding_box()["width"] / 4
    page.mouse.move(box["x"] + 5, box["y"] + 5)
    page.mouse.down()
    page.mouse.move(box["x"] + 5 + column, box["y"] + 5 + 132, steps=4)
    page.mouse.up()
    expect(page.locator('[data-key="bills"]')).to_have_class(re.compile(r"\bw2\b.*\bh4\b"))

    page.get_by_role("button", name="Hide Income and spending").click()
    expect(page.locator('[data-key="breadlet:recent-income-and-spending"]')).to_have_count(0)
    page.get_by_label("Add an item").select_option("reimbursables")
    expect(page.locator('[data-key="reimbursables"]')).to_be_visible()
    assert _tile_keys(page)[-1] == "reimbursables"
    page.get_by_role("button", name="Done").click()
    expect(page.locator(".dashboard-arrange-bar")).to_have_count(0)
    expect(page.locator(".dashboard-tile").first).to_be_visible()

    arranged = _tile_keys(page)
    assert arranged[0] == "income"
    assert "breadlet:recent-income-and-spending" not in arranged
    assert arranged.index("bills") < arranged.index("groups")
    from user_fixtures import own_preference

    from breadsched.gen.services.dashboard_config import dashboard_settings

    # The page is the computer account's, so its own Dashboard.
    saved = {
        item.key: item for item in dashboard_settings(db, own_preference(db, "dashboard")).breadlets
    }
    assert (saved["bills"].width, saved["bills"].height) == (2, 4)
    assert saved["reimbursables"].shown and not saved["breadlet:recent-income-and-spending"].shown
    # Shown again, it is drawn as saved.
    _nav(page, "Accounts")
    _nav(page, "Dashboard")
    expect(page.locator(".dashboard-tile").first).to_be_visible()
    assert _tile_keys(page) == arranged

    # Cancel puts back what was saved; Reset puts every item back, keeping hidden ones hidden.
    page.get_by_role("button", name="Arrange", exact=True).click()
    page.get_by_role("button", name="Move later: Summary figures").click()
    page.get_by_role("button", name="Cancel").click()
    expect(page.locator(".dashboard-arrange-bar")).to_have_count(0)
    expect(page.locator(".dashboard-tile").first).to_be_visible()
    assert _tile_keys(page) == arranged
    page.get_by_role("button", name="Arrange", exact=True).click()
    page.get_by_role("button", name="Reset layout").click()
    page.get_by_role("button", name="Done").click()
    expect(page.locator(".dashboard-arrange-bar")).to_have_count(0)
    expect(page.locator(".dashboard-tile").first).to_be_visible()
    reset = _tile_keys(page)
    assert reset[:4] == ["summary", "cash_flow", "groups", "bills"]
    assert "breadlet:recent-income-and-spending" not in reset


def test_a_narrow_window_stacks_the_dashboard_in_one_column(page, served):
    expect = sync_api.expect
    page.set_viewport_size({"width": 480, "height": 1200})
    _nav(page, "Dashboard")
    expect(page.locator(".dashboard-tile").first).to_be_visible()
    lefts = {round(tile.bounding_box()["x"]) for tile in page.locator(".dashboard-tile").all()}
    assert len(lefts) == 1


def test_the_schedule_editor_folds_away_what_most_schedules_do_not_need(page, served):
    """#383: splits, future changes, and defaults are folded; their summary counts."""
    _nav(page, "Scheduled")
    page.get_by_role("button", name="New scheduled…").click()
    form = page.locator(".detail-dialog form")
    form.locator("input[name=name]").wait_for()
    summaries = form.locator("details.form-section > summary").all_inner_texts()
    assert summaries == ["Splits and memos", "Future changes", "Advanced", "Tags & notes"]
    assert form.locator("select[name=growth_policy]").is_hidden()
    assert form.locator("input[name=amount]").is_visible()
    form.locator("summary", has_text="Advanced").click()
    assert form.locator("select[name=growth_policy]").is_visible()
    # Investment activity only for an investment or retirement account.
    db, _httpd = served
    expense = next(
        a for a in db.iter_accounts() if a.account_class.value == "expense" and not a.placeholder
    )
    bank = next(a for a in db.iter_accounts() if a.atype.value == "BANK" and not a.placeholder)
    form.locator("select[name=category]").select_option(expense.handle)
    form.locator("select[name=funding]").select_option(bank.handle)
    assert form.locator("select[name=investment_activity]").is_hidden()
    form.locator("input[name=amount]").fill("100")
    form.locator("summary", has_text="Future changes").click()
    versions = form.locator(".versions-editor")
    versions.locator("input[aria-label='Version date']").fill("2030-01-01")
    versions.get_by_role("button", name="Add version").click()
    form.locator("summary", has_text="Future changes (1)").wait_for()
    # A version from a date starts as the transaction then in force, every leg.
    legs = versions.locator(".version-leg")
    assert legs.count() == 2
    assert legs.first.locator("input[aria-label='Increase']").input_value() == "100.00"
    assert legs.nth(1).locator("input[aria-label='Decrease']").input_value() == "100.00"


#: Open the browser's editor on a saved schedule, as its Edit button does.
_OPEN_SCHEDULE = """async (handle) => { const data = await get("/api/scheduled?days=90");
  openScheduledEditor(data, data.definitions.find((item) => item.handle === handle)); }"""


def _entered_schedule(db):
    """A $100 monthly commitment from ten months ago, entered through last month:
    a version from five months ago is current, the template and a one-off three
    months ago are earlier changes, and a version from three months ahead is to come."""
    from breadsched.gen.lib import (
        Money,
        PeriodType,
        Recurrence,
        ScheduledSplit,
        ScheduledTransaction,
        ScheduledVersion,
    )
    from breadsched.gen.lib.recurrence import add_months

    expense = next(
        a for a in db.iter_accounts() if a.account_class.value == "expense" and not a.placeholder
    )
    bank = next(a for a in db.iter_accounts() if a.atype.value == "BANK" and not a.placeholder)
    first = date.today().replace(day=1)

    def legs(amount):
        return [
            ScheduledSplit(expense.handle, Money(amount)),
            ScheduledSplit(bank.handle, Money(f"-{amount}")),
        ]

    bill = ScheduledTransaction(
        name="Entered bill",
        recurrence=Recurrence(PeriodType.MONTH, start=add_months(first, -10)),
        splits=legs("100"),
    )
    bill.versions = [
        ScheduledVersion("from", legs("120"), start=add_months(first, -5)),
        ScheduledVersion("once", legs("300"), start=add_months(first, -3)),
        ScheduledVersion("from", legs("130"), start=add_months(first, 3)),
    ]
    bill.last_posted = add_months(first, -1)
    with db.transaction("Entered bill") as txn:
        db.add_scheduled(bill, txn)
    return bill, first, add_months


def test_the_schedule_editor_shows_the_current_transaction_and_folds_earlier_changes(page, served):
    """The main form shows the version in force for the next occurrence; the change
    to come is under Future changes; the template and the entered one-off are under
    Earlier changes, closed. A new amount starts at the next occurrence, and moving
    an earlier change asks first."""
    expect = sync_api.expect
    db, _httpd = served
    bill, first, add_months = _entered_schedule(db)
    _nav(page, "Scheduled")
    page.evaluate(_OPEN_SCHEDULE, bill.handle)
    form = page.locator(".detail-dialog form")
    expect(form.locator("input[name=amount]")).to_have_value("120.00")
    expect(form.locator(".current-note")).to_contain_text(
        f"in force from {add_months(first, -5).isoformat()}"
    )
    expect(form.locator("summary", has_text="Future changes (1)")).to_be_visible()
    earlier = form.locator("details.earlier-changes")
    expect(earlier.locator("summary")).to_have_text("Earlier changes (2)")
    assert earlier.get_attribute("open") is None
    earlier.locator("summary").click()
    expect(earlier.locator("legend", has_text="Original, in force until")).to_be_visible()
    expect(earlier.locator(".version:not(.template) legend")).to_have_text(
        [f"On {add_months(first, -3).isoformat()} only"]
    )

    # A new amount for the current transaction: a version from the next occurrence.
    form.locator("input[name=amount]").fill("125")
    asked: list[str] = []
    page.on("dialog", lambda dialog: (asked.append(dialog.message), dialog.accept()))
    form.get_by_role("button", name="Save").click()
    page.locator(".detail-dialog").wait_for(state="detached")
    assert asked == []
    saved = db.get_scheduled(bill.handle)
    assert [version.label() for version in saved.versions] == [
        f"from {add_months(first, -5).isoformat()}",
        f"from {first.isoformat()}",
        f"from {add_months(first, 3).isoformat()}",
        f"on {add_months(first, -3).isoformat()} only",
    ]
    assert saved.legs_at(add_months(first, -1))[0].value == Money("120")
    assert saved.legs_at(first)[0].value == Money("125")

    # Moving the entered one-off into the future asks first.
    page.evaluate(_OPEN_SCHEDULE, bill.handle)
    earlier = page.locator(".detail-dialog form details.earlier-changes")
    earlier.locator("summary").click()
    moved = add_months(first, 5).isoformat()
    # The version it replaced is an earlier change now too; move the one-off.
    one_off = earlier.get_by_role("group", name=f"On {add_months(first, -3).isoformat()} only")
    one_off.get_by_label("Date of this version").fill(moved)
    expect(earlier.locator("legend", has_text=f"On {moved} only")).to_be_visible()
    page.locator(".detail-dialog form").get_by_role("button", name="Save").click()
    page.locator(".detail-dialog").wait_for(state="detached")
    assert len(asked) == 1 and "already entered" in asked[0]
    once = [v for v in db.get_scheduled(bill.handle).versions if v.kind.value == "once"]
    assert [v.start.isoformat() for v in once] == [moved]


def test_a_schedules_tags_and_notes_are_typed_in_its_editor(page, served):
    """Schema 15: what every posting carries, in a fold that opens once it holds any."""
    db, _httpd = served
    expense = next(
        a for a in db.iter_accounts() if a.account_class.value == "expense" and not a.placeholder
    )
    bank = next(a for a in db.iter_accounts() if a.atype.value == "BANK" and not a.placeholder)
    _nav(page, "Scheduled")
    page.get_by_role("button", name="New scheduled…").click()
    form = page.locator(".detail-dialog form")
    form.locator("input[name=name]").fill("Lease rent")
    form.locator("select[name=category]").select_option(expense.handle)
    form.locator("select[name=funding]").select_option(bank.handle)
    form.locator("input[name=amount]").fill("1800")
    form.locator("summary", has_text="Tags & notes").click()
    form.locator("input[name=num]").fill("ACH")
    form.locator("input[name=tags]").fill("Home, Lease")
    form.locator("textarea[name=notes]").fill("To June")
    form.get_by_role("button", name="Save").click()
    page.locator(".detail-dialog").wait_for(state="detached")
    saved = next(s for s in db.iter_scheduled() if s.name == "Lease rent")
    assert (saved.num, saved.tags, saved.notes) == ("ACH", ["Home", "Lease"], "To June")


def test_quick_entry_offers_investment_activity_only_for_investment_accounts(page, served):
    """#383: the browser's two-split entry hides investment activity elsewhere."""
    page.wait_for_selector("#nav button")
    page.evaluate(
        "() => [...document.querySelectorAll('#nav button')]"
        ".find((button) => button.textContent === 'Enter').click()"
    )
    form = page.locator("form.entry")
    form.locator("select[name=from]").wait_for()
    investing = page.evaluate(
        "() => state.accounts.filter((a) => ['INVESTMENT', 'RETIREMENT'].includes(a.type)"
        " && !a.placeholder && !a.hidden && a.depth > 0).map((a) => a.full_name)"
    )
    plain = page.evaluate(
        "() => state.accounts.filter((a) => a.type === 'BANK' && !a.placeholder && !a.hidden"
        " && a.depth > 0).map((a) => a.full_name)"
    )
    form.locator("select[name=from]").select_option(plain[0])
    form.locator("select[name=to]").select_option(plain[-1])
    assert form.locator(".investment-activity").is_hidden()
    if investing:
        form.locator("select[name=to]").select_option(investing[0])
        assert form.locator(".investment-activity").is_visible()


def test_find_from_a_register_replaces_the_checked_changes(page, served):
    """#512: Find starts with the register's account; checked changes are made."""
    from breadsched.gen.lib import Transaction

    db, _httpd = served
    checking = next(a for a in db.iter_accounts() if a.atype.value == "BANK" and not a.placeholder)
    rent, other = [
        a for a in db.iter_accounts() if a.account_class.value == "expense" and not a.placeholder
    ][:2]
    entries = [
        Transaction.simple(date(2026, 3, day), f"Zebra {day}", rent.handle, checking.handle, "5")
        for day in (1, 2)
    ]
    with db.transaction("Zebra") as txn:
        for entry in entries:
            db.add_transaction(entry, txn)
    page.wait_for_selector("#nav button")
    page.evaluate(
        "(account) => { state.account = account; state.registerFilter = 'zebra';"
        " current = 'Register'; return render(); }",
        rent.handle,
    )
    page.get_by_role("button", name="Find…").click()
    form = page.locator("form.find-form")
    form.wait_for()
    assert form.locator("input[name=text]").input_value() == "zebra"
    chosen = form.locator("select[name=accounts]").evaluate(
        "(box) => [...box.selectedOptions].map((option) => option.value)"
    )
    assert chosen == [rent.handle]

    page.locator("details.replace summary").click()
    replace = page.locator("form.replace-form")
    assert replace.get_by_label("Account to move to").is_hidden()
    replace.get_by_label("Text to find").fill("zebra")
    replace.get_by_label("Replacement").fill("Lion")
    replace.get_by_role("button", name="List changes").click()
    checks = page.locator(".replace-changes tbody input[type=checkbox]")
    checks.first.wait_for()
    assert checks.count() == 2
    assert "Lion 1" in page.locator(".replace-changes").inner_text()
    checks.first.uncheck()
    page.get_by_role("button", name="Replace checked").click()
    page.wait_for_function("() => !document.querySelector('.replace-changes table')")
    names = [db.get_transaction(entry.handle).description for entry in entries]
    assert names == ["Zebra 1", "Lion 2"]

    replace.get_by_label("Change").select_option("account")
    assert replace.get_by_label("Text to find").is_hidden()
    assert replace.get_by_label("Account to move from").input_value() == rent.handle
    replace.get_by_label("Account to move to").select_option(other.handle)
    replace.get_by_role("button", name="List changes").click()
    checks.first.wait_for()
    assert checks.count() == 1  # the search still says zebra
    page.get_by_role("button", name="Replace checked").click()
    page.wait_for_function("() => !document.querySelector('.replace-changes table')")
    assert db.get_transaction(entries[0].handle).split_for(other.handle) is not None


def test_find_searches_every_register_with_subtotals(page, served):
    """#382: the Find view runs the shared query and shows group subtotals."""
    db, _httpd = served
    page.wait_for_selector("#nav button")
    page.evaluate(
        "() => [...document.querySelectorAll('#nav button')]"
        ".find((button) => button.textContent === 'Find').click()"
    )
    form = page.locator("form.find-form")
    form.wait_for()
    expenses = next(a for a in db.iter_accounts() if a.name == "Expenses" and a.placeholder)
    income = next(a for a in db.iter_accounts() if a.name == "Income" and a.placeholder)
    # #408: several accounts, and subtotals nested in the order chosen.
    form.locator("select[name=accounts]").select_option([expenses.handle, income.handle])
    form.locator("select[name=subtotal0]").select_option("account")
    form.locator("select[name=subtotal1]").select_option("month")
    form.get_by_role("button", name="Find").click()
    page.wait_for_selector(".find-results tr.total")
    text = page.locator(".find-results").inner_text()
    assert "Subtotal: " in text and "Total: " in text
    headings = page.locator(".find-results tr.find-group").all_inner_texts()
    assert any(heading.startswith("Expenses:") for heading in headings)
    assert any(heading.startswith("Income:") for heading in headings)
    assert any(heading[:4].isdigit() for heading in headings)  # the months inside
    first_account = page.locator(".find-results tbody button").first.inner_text()
    assert first_account.startswith(("Expenses:", "Income:"))
    assert page.get_by_role("button", name="Print…").is_visible()
    # #523: nothing in this book is reconciled yet.
    everything = page.locator(".find-results tr.total").last.inner_text()
    form.get_by_label("Reconciled").select_option("yes")
    form.get_by_role("button", name="Find").click()
    page.wait_for_selector("text=Total: 0 split(s) in 0 transaction(s)")
    form.get_by_label("Reconciled").select_option("no")
    form.get_by_role("button", name="Find").click()
    page.wait_for_selector(".find-results tr.find-transaction")
    assert page.locator(".find-results tr.total").last.inner_text() == everything
    # Each transaction shows all its legs, the ones found in the Amount column.
    entry = page.locator(".find-results tr.find-transaction").first
    transaction = db.get_transaction(entry.get_attribute("data-transaction"))
    legs = page.locator(".find-results tr.find-leg")
    names = [legs.nth(i).locator("button").inner_text() for i in range(len(transaction.splits))]
    assert names == [db.full_name(db.get_account(s.account)) for s in transaction.splits]
    # Double-clicking one opens its register on that very transaction.
    legs.first.locator("td").first.dblclick()
    page.wait_for_selector(f'tr.jumped[data-transaction="{transaction.handle}"]')
    assert page.evaluate("() => state.account") == transaction.splits[0].account


@pytest.fixture
def phone(served):
    """The quick entry page on a phone-sized screen, touch and all."""
    _db, httpd = served
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(executable_path=_chromium())
        except Exception as exc:  # noqa: BLE001 - no usable browser here
            pytest.skip(f"Chromium is not available: {exc}")
        view = browser.new_page(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
        )
        errors: list[str] = []
        view.on("pageerror", lambda error: errors.append(str(error)))
        view.goto(f"http://127.0.0.1:{httpd.server_port}/quick#token={httpd.token}")
        yield view
        browser.close()
        assert errors == []


def test_quick_entry_saves_from_a_phone(phone, served):
    """A transaction can be entered on a small screen, apart from the full interface."""
    db, _httpd = served
    phone.locator("#quick-account option").nth(1).wait_for(state="attached")
    # One column that fits the screen: nothing scrolls sideways.
    assert phone.evaluate("document.documentElement.scrollWidth") <= 390
    # The amount is ready to type, with the phone's number keyboard.
    assert phone.evaluate("document.activeElement.id") == "quick-amount"
    assert phone.locator("#quick-amount").get_attribute("inputmode") == "decimal"
    expense = next(
        account
        for account in db.iter_accounts()
        if account.account_class.value == "expense" and not account.placeholder
    )
    fund = phone.locator("#quick-account option").nth(1).get_attribute("value")
    before = {item.handle for item in db.iter_transactions()}
    phone.locator("#quick-amount").fill("12.34")
    phone.locator("#quick-description").fill("Corner bakery")
    phone.locator("#quick-account").select_option(fund)
    phone.locator("#quick-category").select_option(expense.handle)
    phone.get_by_role("button", name="Save").tap()
    phone.locator(".quick-recent li").first.wait_for()
    [made] = [item for item in db.iter_transactions() if item.handle not in before]
    assert made.description == "Corner bakery"
    assert made.split_for(expense.handle).value.to_decimal() == Decimal("12.34")
    assert made.split_for(fund).value.to_decimal() == Decimal("-12.34")
    # The form is ready for the next one; the account money came from is kept.
    assert phone.locator("#quick-amount").input_value() == ""
    assert phone.locator("#quick-account").input_value() == fund
    # Received money goes into the account instead.
    phone.get_by_role("button", name="Received").tap()
    assert phone.locator("label[for=quick-account]").inner_text() == "Paid into"
    # A missing category is refused before anything is sent.
    phone.locator("#quick-amount").fill("5")
    phone.get_by_role("button", name="Save").tap()
    phone.wait_for_selector("text=Enter an amount, an account, and a category.")
    assert len(list(db.iter_transactions())) == len(before) + 1
    # The full interface is a link away, keeping the token.
    assert "token=" in phone.locator("#full-view").get_attribute("href")


def test_a_device_without_a_token_signs_in_and_chooses_its_password(served):
    """A phone opening the page has no token; it signs in, changes a
    temporary password, and then keeps a session cookie across reloads."""
    from breadsched.api.local import book_server
    from breadsched.api.users import UserDirectory

    db, httpd = served
    directory = UserDirectory()
    directory.add_user("alice", "temporary-pass", display_name="Alice")
    directory.grant(book_server(db).book_id() or "", "alice", "editor")
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(executable_path=_chromium())
        except Exception as exc:  # noqa: BLE001 - no usable browser here
            pytest.skip(f"Chromium is not available: {exc}")
        view = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
        errors: list[str] = []
        view.on("pageerror", lambda error: errors.append(str(error)))
        view.goto(f"http://127.0.0.1:{httpd.server_port}/quick")
        view.wait_for_selector("text=Sign in to BreadSched")
        view.fill("input[name=name]", "alice")
        view.fill("input[name=password]", "wrong-password")
        view.click("button:has-text('Sign in')")
        view.wait_for_selector("text=That name and password do not match")
        view.fill("input[name=password]", "temporary-pass")
        view.click("button:has-text('Sign in')")
        view.wait_for_selector("text=Choose your password")
        view.fill("input[name=current]", "temporary-pass")
        view.fill("input[name=new]", "alices-own-password")
        view.click("button:has-text('Change password')")
        view.locator("#quick-amount").wait_for()
        # The session cookie keeps the phone signed in, and script cannot read it.
        assert view.evaluate("document.cookie") == ""
        view.reload()
        view.locator("#quick-amount").wait_for()
        assert errors == []
        browser.close()


def test_an_entry_user_adds_transactions_from_a_phone_and_nothing_else(served):
    """The entry role: quick entry works; the full view's book is refused."""
    from breadsched.api.users import UserDirectory

    db, httpd = served
    directory = UserDirectory()
    directory.add_user("kid", "temporary-pass")
    directory.set_password("kid", "kids-own-password", current="temporary-pass")
    from breadsched.api.local import book_server

    directory.grant(book_server(db).book_id() or "", "kid", "entry")
    base = f"http://127.0.0.1:{httpd.server_port}"
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(executable_path=_chromium())
        except Exception as exc:  # noqa: BLE001 - no usable browser here
            pytest.skip(f"Chromium is not available: {exc}")
        view = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
        view.goto(f"{base}/quick")
        view.fill("input[name=name]", "kid")
        view.fill("input[name=password]", "kids-own-password")
        view.click("button:has-text('Sign in')")
        view.locator("#quick-account option").nth(1).wait_for(state="attached")
        expense = next(
            account
            for account in db.iter_accounts()
            if account.account_class.value == "expense" and not account.placeholder
        )
        before = {item.handle for item in db.iter_transactions()}
        view.locator("#quick-amount").fill("3.50")
        view.locator("#quick-description").fill("Ice cream")
        view.locator("#quick-account").select_option(index=1)
        view.locator("#quick-category").select_option(expense.handle)
        view.get_by_role("button", name="Save").click()
        view.locator(".quick-recent li").first.wait_for()
        [made] = [item for item in db.iter_transactions() if item.handle not in before]
        assert made.description == "Ice cream"
        # The full view reads the book, which an entry user may not.
        status = view.evaluate("async () => (await fetch('/api/v1/chart')).status")
        assert status == 403
        browser.close()


def test_a_person_chooses_among_the_books_a_host_shares_with_them(tmp_path):
    """One host serves several books; each person chooses among those
    shared with them, the page remembers the choice, and one shared book needs none."""
    from breadsched.api.users import UserDirectory

    books = []
    for name in ("Home", "Rental"):
        path = tmp_path / f"{name}.breadsched"
        create_sample_book(path, as_of=date.today())
        db = DbSQLite()
        db.load(str(path))
        books.append(db)
    httpd = serve(books, host="127.0.0.1", port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    home_id, rental_id = (db.get_metadata("book.id") for db in books)
    directory = UserDirectory()
    for name in ("vera", "kid"):
        directory.add_user(name, "temporary-pass")
        directory.set_password(name, f"{name}-own-password", current="temporary-pass")
    directory.grant(home_id, "vera", "editor")
    directory.grant(rental_id, "vera", "viewer")
    directory.grant(home_id, "kid", "entry")
    base = f"http://127.0.0.1:{httpd.server_port}"
    try:
        with sync_api.sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(executable_path=_chromium())
            except Exception as exc:  # noqa: BLE001 - no usable browser here
                pytest.skip(f"Chromium is not available: {exc}")
            view = browser.new_page()
            errors: list[str] = []
            view.on("pageerror", lambda error: errors.append(str(error)))
            view.goto(base + "/")
            view.fill("input[name=name]", "vera")
            view.fill("input[name=password]", "vera-own-password")
            view.click("button:has-text('Sign in')")
            view.wait_for_selector("text=Choose a book")
            choices = view.locator(".book-choice li").all_inner_texts()
            assert [" ".join(choice.split()) for choice in choices] == [
                "Home Editor",
                "Rental Viewer",
            ]
            view.get_by_role("button", name="Rental").click()
            view.locator("#book", has_text="Rental").wait_for()
            assert f"book={rental_id}" in view.url
            assert f"book={rental_id}" in view.locator("#quick-entry").get_attribute("href")
            # A reload keeps the book; Other books goes back to the choice.
            view.reload()
            view.locator("#book", has_text="Rental").wait_for()
            assert view.locator(".book-choice").count() == 0
            view.get_by_role("button", name="Other books").click()
            view.wait_for_selector("text=Choose a book")
            view.get_by_role("button", name="Home").click()
            view.locator("#book", has_text="Home").wait_for()
            assert errors == []
            # Someone given one book goes straight to it.
            phone = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
            phone.goto(base + "/quick")
            phone.fill("input[name=name]", "kid")
            phone.fill("input[name=password]", "kid-own-password")
            phone.click("button:has-text('Sign in')")
            phone.locator("#quick-account option").nth(1).wait_for(state="attached")
            assert phone.locator(".book-choice").count() == 0
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        for db in books:
            db.close()


def test_a_person_turns_on_two_step_sign_in_and_signs_in_with_a_code(served):
    """From the Account view a person sets up two-step sign-in
    with their authenticator app, sees their recovery codes once, signs out, and then
    signs in with password and code."""
    import time as clock

    from breadsched.api import users
    from breadsched.api.local import book_server
    from breadsched.api.users import UserDirectory

    db, httpd = served
    directory = UserDirectory()
    directory.add_user("alice", "temporary-pass", display_name="Alice")
    directory.set_password("alice", "alices-own-password", current="temporary-pass")
    directory.grant(book_server(db).book_id() or "", "alice", "viewer")

    def code(secret, ahead=0):
        return users.totp_code(secret, int(clock.time()) // users.TOTP_STEP + ahead)

    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(executable_path=_chromium())
        except Exception as exc:  # noqa: BLE001 - no usable browser here
            pytest.skip(f"Chromium is not available: {exc}")
        view = browser.new_page()
        errors: list[str] = []
        view.on("pageerror", lambda error: errors.append(str(error)))
        view.goto(f"http://127.0.0.1:{httpd.server_port}/")
        view.fill("input[name=name]", "alice")
        view.fill("input[name=password]", "alices-own-password")
        view.click("button:has-text('Sign in')")
        _nav(view, "Account")
        view.wait_for_selector("text=Signed in as Alice (alice).")
        view.get_by_role("button", name="Turn on two-step sign-in").click()
        secret = view.locator(".two-step-secret").inner_text()
        assert (
            view.get_by_role("link", name="Open in authenticator app")
            .get_attribute("href")
            .startswith("otpauth://totp/BreadSched:alice?secret=" + secret)
        )
        view.fill("input[name=code]", code(secret))
        view.get_by_role("button", name="Turn on", exact=True).click()
        view.wait_for_selector("text=Your recovery codes")
        assert view.locator(".recovery-codes li").count() == 10
        assert view.locator("text=Two-step sign-in is on").count() == 1

        view.get_by_role("button", name="Sign out").click()
        view.wait_for_selector("text=Sign in to BreadSched")
        view.fill("input[name=name]", "alice")
        view.fill("input[name=password]", "alices-own-password")
        view.click("button:has-text('Sign in')")
        view.wait_for_selector("text=Enter your code")
        view.fill("input[name=code]", "123")
        view.click("button:has-text('Sign in')")
        view.wait_for_selector("text=That code is not right")
        # The code used to turn it on cannot be used again; the next one can.
        view.fill("input[name=code]", code(secret, 1))
        view.click("button:has-text('Sign in')")
        view.locator('#nav [data-group="Book"]').wait_for()
        assert errors == []
        browser.close()


def test_the_schedule_editors_upcoming_list_follows_its_future_changes(page, served):
    """Upcoming began at the schedule's first date and ignored month versions; a
    new month version starts as every leg base * 1.0."""
    db, _httpd = served
    _nav(page, "Scheduled")
    page.get_by_role("button", name="New scheduled…").click()
    form = page.locator(".detail-dialog form")
    form.locator("input[name=name]").wait_for()
    expense = next(
        a for a in db.iter_accounts() if a.account_class.value == "expense" and not a.placeholder
    )
    bank = next(a for a in db.iter_accounts() if a.atype.value == "BANK" and not a.placeholder)
    form.locator("input[name=name]").fill("Long-running rent")
    form.locator("select[name=category]").select_option(expense.handle)
    form.locator("select[name=funding]").select_option(bank.handle)
    form.locator("input[name=start]").fill("2019-01-01")
    form.locator("input[name=amount]").fill("1800.00")
    form.locator("input[name=amount]").dispatch_event("change")
    rows = form.locator(".schedule-preview .preview-row")
    rows.first.wait_for()
    page.wait_for_function(
        "() => { const cell = document.querySelector('.schedule-preview .preview-row span');"
        " return cell && !cell.textContent.startsWith('2019'); }"
    )
    first = rows.first.locator("span").first.inner_text()
    assert first >= date.today().replace(day=1).isoformat()

    month = date.fromisoformat(first).month
    form.locator("summary", has_text="Future changes").click()
    versions = form.locator(".versions-editor")
    versions.locator("select[aria-label='New version']").select_option("month")
    versions.locator("select[aria-label='Version month']").select_option(str(month))
    versions.get_by_role("button", name="Add version").click()
    legs = versions.locator(".version .version-leg")
    legs.nth(1).wait_for()
    # A month version starts as the usual transaction: every leg base * 1.0.
    increase = legs.locator("input[aria-label='Increase']")
    decrease = legs.locator("input[aria-label='Decrease']")
    assert increase.first.input_value() == "base * 1.0"
    assert decrease.nth(1).input_value() == "base * 1.0"
    assert "Every " in versions.locator(".version legend").inner_text()
    increase.first.fill("base * 1700 / 1800")
    decrease.nth(1).fill("base_total * 1700 / 1800")
    decrease.nth(1).dispatch_event("change")
    # The preview first shows the month as added (base * 1.0), then as typed.
    page.wait_for_function(
        "() => { const row = document.querySelector('.schedule-preview .preview-row');"
        " return row && row.textContent.includes('Month version')"
        " && row.textContent.includes('1,700.00'); }"
    )


def test_changing_a_reconciled_split_asks_first(page, served):
    """#403: the browser register confirms before a reconciled split changes."""
    from breadsched.gen.lib import ReconcileState

    db, httpd = served
    checking = db.get_account_by_name("Assets:Checking")
    stored = next(t for t in db.iter_transactions() if t.split_for(checking.handle))
    stored.split_for(checking.handle).reconcile = ReconcileState.RECONCILED
    with db.transaction("Reconciled") as txn:
        db.commit_transaction(stored, txn)
    page.goto("about:blank")
    page.goto(f"http://127.0.0.1:{httpd.server_port}/#token={httpd.token}")
    _open_register(page)
    page.locator("select").first.select_option(checking.handle)
    row = page.locator(f"tbody tr.editable:has-text('{stored.description}')").first
    row.locator("td").first.click()
    page.locator("[aria-label='Edited transaction description']").wait_for()
    amount = next(
        (field for field in page.locator("tr.entry-row input.num").all() if field.input_value()),
        None,
    )
    assert amount is not None
    before = stored.split_for(checking.handle).value
    asked: list[str] = []

    def dismiss(dialog):
        asked.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", dismiss)
    amount.fill("12345.67")
    amount.press("Enter")
    page.wait_for_selector("text=Not saved: a reconciled split would change.")
    assert asked and "reconciled against a statement" in asked[0]
    assert db.get_transaction(stored.handle).split_for(checking.handle).value == before


def test_review_shows_what_an_actual_was_for_and_its_notes(page, served):
    """Review lists each actual with its categories, its funding
    account, and its notes, and the selected actual's legs with their memos."""
    from breadsched.gen.lib import Money, Split, Transaction

    expect = sync_api.expect
    db, _httpd = served
    food = db.get_account_by_name("Groceries") or next(
        account for account in db.iter_accounts() if account.atype.name == "EXPENSE"
    )
    bank = next(account for account in db.iter_accounts() if account.atype.name == "BANK")
    actual = Transaction(post_date=date.today(), description="Corner market")
    actual.add_split(Split(food.handle, Money("42.00"), memo="bread"))
    actual.add_split(Split(bank.handle, Money("-42.00")))
    actual.notes = "Picnic supplies"
    with db.transaction("Unresolved actual") as txn:
        db.add_transaction(actual, txn)

    _nav(page, "Review")
    button = page.locator("button", has_text="Corner market")
    button.click()
    expect(button.locator(".review-accounts")).to_have_text(
        f"{db.full_name(food.handle)} · {db.full_name(bank.handle)}"
    )
    expect(button.locator(".review-notes")).to_have_text("Picnic supplies")
    # Grouped by category, each group under a heading with its count.
    expect(page.locator("h3.review-group", has_text=db.full_name(food.handle))).to_be_visible()
    detail = page.locator(".review-detail")
    expect(detail.locator(".review-notes")).to_have_text("Picnic supplies")
    expect(detail.locator("tr.review-category")).to_contain_text("bread")


def test_match_to_plan_counts_a_split_like_a_reconciliation(page, served):
    """The browser's Match windows, from a schedule and from
    Review, write allocations through /api/v1."""
    from breadsched.gen.lib import (
        Money,
        PeriodType,
        Recurrence,
        ScheduledSplit,
        ScheduledTransaction,
        Split,
        Transaction,
    )

    expect = sync_api.expect
    db, _httpd = served
    food = next(a for a in db.iter_accounts() if a.atype.name == "EXPENSE" and not a.placeholder)
    bank = next(account for account in db.iter_accounts() if account.atype.name == "BANK")
    today = date.today()
    estimate = ScheduledTransaction(
        name="Browser groceries",
        recurrence=Recurrence(PeriodType.MONTH, interval=1, start=today.replace(day=1)),
        splits=[
            ScheduledSplit(food.handle, Money("600")),
            ScheduledSplit(bank.handle, Money("-600")),
        ],
    )
    estimate.placeholder = True
    purchase = Transaction(post_date=today, description="Browser market")
    purchase.add_split(Split(food.handle, Money("40.00"), memo="bread"))
    purchase.add_split(Split(bank.handle, Money("-40.00")))
    with db.transaction("Setup") as txn:
        db.add_scheduled(estimate, txn)
        db.add_transaction(purchase, txn)
    key = estimate.occurrence_key(today.replace(day=1))

    _nav(page, "Scheduled")
    row = page.locator("tr", has_text="Browser groceries").first
    row.get_by_role("button", name="Match…").click()
    dialog = page.locator(".match-dialog")
    expect(dialog).to_contain_text("Estimate: Browser groceries")
    candidate = dialog.locator("tr.match-candidate", has_text="Browser market")
    expect(candidate).to_contain_text("bread")
    candidate.locator(".match-amount").fill("25")
    candidate.get_by_role("checkbox").check()
    expect(dialog.locator(".match-totals")).to_contain_text("25.00")
    [leg] = [s for s in db.get_transaction(purchase.handle).splits if s.account == food.handle]
    assert [(item.occurrence, item.amount) for item in leg.plan_allocations] == [(key, Money("25"))]
    dialog.get_by_role("button", name="Close occurrence").click()
    expect(dialog.get_by_role("button", name="Reopen occurrence")).to_be_visible()
    dialog.get_by_role("button", name="Reopen occurrence").click()
    dialog.get_by_role("button", name="Done").click()

    # From Review: the rest of the split counts as well.
    _nav(page, "Review")
    page.locator("button", has_text="Browser market").click()
    page.get_by_role("button", name="Match by split…").click()
    matcher = page.locator(".match-dialog")
    leg_panel = matcher.locator(".match-leg").first
    expect(leg_panel).to_contain_text("unallocated 15.00")
    leg_panel.get_by_role("button", name="Match").click()
    expect(matcher).to_contain_text("Matched")
    [leg] = [s for s in db.get_transaction(purchase.handle).splits if s.account == food.handle]
    assert sum((item.amount for item in leg.plan_allocations), Money(0)) == Money("40")


def test_entering_a_schedule_that_buys_shares_asks_for_their_price(page, served):
    # #417: the shares were entered as many as the dollar value.
    from breadsched.gen.lib import (
        Account,
        AccountType,
        Commodity,
        Money,
        PeriodType,
        Recurrence,
        ScheduledSplit,
        ScheduledTransaction,
    )

    expect = sync_api.expect
    db, _httpd = served
    bank = next(account for account in db.iter_accounts() if account.atype.name == "BANK")
    parent = db.get_account(bank.handle).parent
    fund = Commodity(namespace="FUND", mnemonic="TDF2050", fullname="Target", fraction=1000)
    today = date.today()
    with db.transaction("Setup") as txn:
        db.add_commodity(fund, txn)
        k401 = Account(
            name="Browser 401(k)",
            atype=AccountType.RETIREMENT,
            parent=parent,
            commodity=fund.handle,
        )
        db.add_account(k401, txn)
        db.add_scheduled(
            ScheduledTransaction(
                name="Browser payroll",
                recurrence=Recurrence(PeriodType.MONTH, interval=1, start=today),
                splits=[
                    ScheduledSplit(k401.handle, Money("500.00")),
                    ScheduledSplit(bank.handle, Money("-500.00")),
                ],
            ),
            txn,
        )

    _nav(page, "Scheduled")
    enter_next = page.get_by_role("button", name=re.compile("Enter next"))
    row = page.locator("tr", has_text="Browser payroll", has=enter_next).first
    row.get_by_role("button", name=re.compile("Enter next")).click()
    dialog = page.get_by_role("dialog", name="Share prices")
    expect(dialog).to_contain_text("TDF2050")
    expect(dialog).to_contain_text("No price stored")
    dialog.get_by_role("button", name="Enter").click()
    expect(dialog).to_contain_text("Give a share price or the shares of TDF2050")
    dialog.get_by_label(re.compile("Share price of TDF2050")).fill("40")
    expect(dialog.get_by_label(re.compile("Shares of TDF2050"))).to_have_value("12.5")
    dialog.get_by_role("button", name="Enter").click()
    expect(dialog).to_have_count(0)
    expect(page.get_by_text("Entered Browser payroll")).to_be_visible()

    [entered] = [txn for txn in db.iter_transactions() if txn.description == "Browser payroll"]
    leg = next(split for split in entered.splits if split.account == k401.handle)
    assert (leg.value, leg.quantity) == (Money("500.00"), Money("12.5"))


def test_the_import_form_limits_an_import_by_date(page, served, tmp_path):
    # An import starts at the last one by default; a first date narrows it.
    from gnucash_fixtures import create_book

    expect = sync_api.expect
    db, _httpd = served
    source = create_book(
        tmp_path / "limited.gnucash",
        [
            ("root", "Root Account", "ROOT", None, 0),
            ("bank", "Limited checking", "BANK", "root", 0),
            ("food", "Limited groceries", "EXPENSE", "root", 0),
        ],
        [
            (
                date(2026, 1, 10),
                "Limited January",
                [("food", 500, 100, ""), ("bank", -500, 100, "")],
            ),
            (date(2026, 3, 10), "Limited March", [("food", 600, 100, ""), ("bank", -600, 100, "")]),
        ],
    )

    _nav(page, "Import")
    expect(page.get_by_label("Start at the last import")).to_be_checked()
    form = page.locator("form.entry", has=page.locator('input[name="path"]'))
    # The file is chosen from the browser, as a page on another device must.
    form.locator("input[type=file]").set_input_files(str(source.path))
    page.get_by_label("First date to import").fill("2026-03-01")
    expect(page.get_by_label("Start at the last import")).not_to_be_checked()
    form.get_by_role("button", name="Import", exact=True).click()
    expect(page.locator("pre.note").first).to_contain_text(
        "Limited to transactions dated 2026-03-01 and later"
    )
    imported = {txn.description for txn in db.iter_transactions()}
    assert "Limited March" in imported and "Limited January" not in imported


def test_the_plan_opens_on_the_month_that_holds_today_under_a_cash_chart(page, served):
    expect = sync_api.expect
    _nav(page, "Plan")
    expect(page.locator("figure[data-key=plan-cash] svg")).to_be_visible()
    current = page.locator(".plan-summary th.plan-current")
    expect(current).to_have_text(re.compile(f"{date.today():%b}"))
    first = page.locator(".plan-summary thead th").first
    # It is the first period beside the names, unless too few come after it to scroll.
    page.wait_for_function(
        """() => { const box = document.querySelector('.plan-summary');
          const heads = box.querySelectorAll('thead th');
          const now = box.querySelector('th.plan-current');
          return Math.abs(now.offsetLeft - heads[0].offsetWidth - box.scrollLeft) < 2
            || box.scrollLeft >= box.scrollWidth - box.clientWidth - 2; }"""
    )
    expect(first).to_be_visible()


def test_the_dashboard_draws_its_cash_flow_chart(page, served):
    # Cash on hand over the liquidity period, from the sample book's bills and pay.
    expect = sync_api.expect
    _nav(page, "Dashboard")
    heading = page.get_by_role("heading", name=re.compile(r"Cash flow over the next \d+ days"))
    expect(heading).to_be_visible()
    chart = page.locator("figure[data-key=dashboard-cash-flow] svg")
    expect(chart).to_be_visible()
    # A balance holds until it moves, so the line has a corner at each change.
    assert "H" in chart.locator("path").first.get_attribute("d")
    # Above it, today's cash is one bar: what is free, and what the rest is for.
    split = page.locator("figure[data-key=dashboard-cash-split]")
    expect(split.locator("svg")).to_be_visible()
    assert "Free to spend" in split.text_content()
    expect(page.get_by_role("heading", name=re.compile("free to spend, of"))).to_be_visible()


def test_reports_run_a_breadlet_with_its_options_and_draw_its_ring(page, served):
    """Reports lists the report breadlets; a run draws the ring and its exact table."""
    expect = sync_api.expect
    page.wait_for_selector("#nav button")
    _nav(page, "Reports")
    picker = page.get_by_label("Report")
    expect(picker).to_be_visible()
    picker.select_option("spending-by-category")
    # The sample book's spending is in the month before the one it was made in.
    first = date.today().replace(day=1)
    previous = (first - timedelta(days=1)).replace(day=1)
    page.locator(".breadlet-options input[name=start]").fill(previous.isoformat())
    page.get_by_role("button", name="Run", exact=True).click()
    document = page.locator(".breadlet-document")
    expect(document.locator("h2.document-title")).to_have_text("Spending by category")
    ring = document.locator("svg[role=img] path.chart-slice")
    expect(ring.first).to_be_visible()
    assert ring.count() == 3
    rows = document.locator("table tbody tr")
    expect(rows.first).to_contain_text("Housing")
    assert "1,450.00" in rows.first.inner_text()


def test_the_dashboard_draws_its_breadlets(page, served):
    expect = sync_api.expect
    _nav(page, "Dashboard")
    breadlets = page.locator(".dashboard-breadlet")
    expect(breadlets.first).to_be_visible()
    # Every Dashboard item is a breadlet's document, its own sections first; a
    # section with nothing to show (no goals, no claims, reimbursables off) is left out.
    assert [item.get_attribute("data-breadlet") for item in breadlets.all()] == [
        "summary",
        "cash_flow",
        "groups",
        "bills",
        "income",
        "recent-income-and-spending",
        "spending-this-month",
    ]
    expect(page.get_by_role("heading", name="Income and spending, last six months")).to_be_visible()
    # A bill's name opens its schedule; a header click sorts the table.
    bills = page.locator(".dashboard-bills table")
    bills.locator("th", has_text="Amount").click()
    expect(bills.locator("th", has_text="Amount")).to_have_attribute("aria-sort", "ascending")
    amounts = [
        float(text.replace(",", ""))
        for text in bills.locator("tbody tr td:nth-child(5)").all_inner_texts()
    ]
    assert amounts == sorted(amounts)
    bills.locator("tbody .link-button").first.click()
    expect(page.locator(".detail-dialog form")).to_be_visible()


def test_the_navigation_groups_views_into_menus(page):
    """The bar shows each group once; its menu lists its views and closes on a choice."""
    expect = sync_api.expect
    page.wait_for_selector("#nav button")
    ledger = page.locator('#nav [data-group="Ledger"]')
    menu = page.locator("#nav .nav-group-wrap:has([data-group=Ledger]) .nav-menu")
    expect(menu).to_be_hidden()
    ledger.click()
    expect(ledger).to_have_attribute("aria-expanded", "true")
    assert menu.locator("button").all_inner_texts() == [
        "Accounts",
        "Register",
        "Find",
        "Enter",
        "Import",
        "Rules",
    ]
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    _nav(page, "Register")
    expect(menu).to_be_hidden()
    # The group names the view it holds while one of its views is shown.
    expect(ledger).to_have_text("Ledger: Register")


def test_blank_moves_to_the_new_transaction(page, served):
    """GnuCash's Blank: the button, Ctrl+End, and Shift+Page Down reach the blank row."""
    from playwright.sync_api import expect

    _open_register(page)
    blank_date = page.locator("tr.entry-row input[aria-label='New transaction date']").first
    page.get_by_role("button", name="Blank").click()
    expect(blank_date).to_be_focused()
    # From another field of the blank row's line, either key comes back to its date.
    for key in ("Control+End", "Shift+PageDown"):
        _blank(page, "description").focus()
        page.keyboard.press(key)
        expect(blank_date).to_be_focused()


def test_a_finished_card_statement_offers_its_payment(page, served):
    """Finishing a card statement offers its payment; a short one asks the minimum."""
    from breadsched.gen.engine import reconciliation as reconcile
    from breadsched.gen.lib import AccountType, Money, Transaction

    db, _httpd = served
    card = next(a for a in db.iter_accounts() if a.atype is AccountType.CREDIT and not a.hidden)
    expense = next(
        a for a in db.iter_accounts() if a.atype is AccountType.EXPENSE and not a.placeholder
    )
    checking = next(a for a in db.iter_accounts() if a.atype is AccountType.BANK and not a.hidden)
    statement_date = date.today()
    with db.transaction("Browser card") as txn:
        card.card.payment_day = 15
        card.card.payment_account = checking.handle
        db.commit_account(card, txn)
        db.add_transaction(
            Transaction.simple(statement_date, "Browser charge", expense.handle, card.handle, "80"),
            txn,
        )
    opened = reconcile.start(db, card.handle, statement_date, Money(0))
    state = reconcile.summary(db, opened)
    chosen = [c.split for c in state.candidates if not c.after_statement]
    balance = reconcile.update(db, opened.handle, split_handles=chosen).selected_balance
    assert reconcile.update(db, opened.handle, ending_balance=balance).balanced

    _open_register(page)
    page.locator("select").first.select_option(card.handle)
    page.get_by_role("button", name="Reconcile…").click()
    page.locator(".detail-dialog").get_by_role("button", name="Finish").click()
    dialog = page.locator(".detail-dialog")
    dialog.get_by_text("Pay the statement?").wait_for()
    assert dialog.get_by_label("Paid from").input_value() == checking.handle
    # Less than the statement: the minimum is asked for, and nothing is saved yet.
    dialog.get_by_label("Payment amount").fill("10")
    dialog.get_by_role("button", name="Pay").click()
    dialog.get_by_label("Minimum payment").wait_for()
    assert not [t for t in db.iter_transactions() if t.description.endswith(" payment")]
    dialog.get_by_label("Minimum payment").fill("5")
    dialog.get_by_role("button", name="Pay").click()
    page.wait_for_selector("text=the payment due is settled")
    [paid] = [t for t in db.iter_transactions() if t.description.endswith(" payment")]
    assert paid.value_for(card.handle) == Money(10)
    assert db.get_reconciliation(opened.handle).minimum_payment == Money(5)


def test_the_plan_shows_expected_by_weeks_and_explains_a_cell(page):
    """Weeks and Expected are choices like the others, and a cell opens on both."""
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Plan")
    page.wait_for_selector("td:has-text('Spendable cash bridge')")
    assert page.locator(".plan-method-note:has-text('spread evenly')").count() == 1
    form = page.locator("form.toolbar")
    form.locator("select[name=period]").select_option(label="Week")
    form.locator("select[name=measure]").select_option(label="Expected")
    form.get_by_role("button", name="Apply").click()
    # 14 months of weeks, beside the name and the total.
    page.locator(".plan-summary thead th").nth(62).wait_for()
    cell = page.locator("button.plan-cell-button[title^='Explain Income received — ']").first
    shown = cell.inner_text().removeprefix("+")
    cell.click()
    dialog = page.locator(".detail-dialog")
    card = dialog.locator(".card", has_text="Expected")
    assert card.locator(".value").inner_text() == shown


def test_a_plan_cash_bridge_cell_opens_what_it_sums(page):
    """The bridge's cells explain themselves as a category's do."""
    page.wait_for_selector("text=Pending bills")
    _nav(page, "Plan")
    page.wait_for_selector("td:has-text('Spendable cash bridge')")
    cell = page.locator("button.plan-cell-button[title^='Explain Income received — ']").first
    cell.click()
    dialog = page.locator(".detail-dialog")
    dialog.locator("h2:has-text('Income received — ')").wait_for()
    assert dialog.locator("h3:has-text('Planned occurrences')").count() == 1
    dialog.get_by_role("button", name="Close").click()
    assert page.locator(".detail-dialog").count() == 0


def test_jump_opens_the_other_accounts_register_on_the_same_transaction(page, served):
    """Jump, as the desktop's: from a transaction in checking to its expense's
    register, on the same transaction."""
    from breadsched.gen.lib import Transaction

    db, _httpd = served
    checking = next(a for a in db.iter_accounts() if db.full_name(a) == "Assets:Checking")
    expense = next(
        a for a in db.iter_accounts() if a.account_class.value == "expense" and not a.placeholder
    )
    with db.transaction("Jump fixture") as txn:
        db.add_transaction(
            Transaction.simple(date.today(), "Jump test", expense.handle, checking.handle, "42"),
            txn,
        )
    _open_register(page)
    picker = page.locator(".toolbar select").first
    picker.select_option(value=checking.handle)
    row = page.locator("tr[data-transaction]:has-text('Jump test')")
    row.wait_for()
    row.get_by_role("button", name="Jump", exact=True).click()
    page.wait_for_selector("tr.jumped:has-text('Jump test')")
    assert page.locator(".toolbar select").first.input_value() == expense.handle


def test_scheduled_lists_and_pending_bills_choose_and_order_the_same_columns(page, served):
    """The browser's Scheduled lists offer every column Pending bills does and more
    (Last paid, the accounts...), each list with a Columns menu that shows, hides,
    and orders them for this browser; Configure Dashboard orders Pending bills'."""
    _nav(page, "Scheduled")
    commitments = page.locator(".arranged-table[data-table=scheduled-commitments]")
    commitments.wait_for()

    def headers(where):
        return [text.strip() for text in where.locator("th").all_inner_texts()]

    assert headers(commitments)[:7] == [
        "Name",
        "Kind",
        "Frequency",
        "Next",
        "Amount",
        "Automatic",
        "Enabled",
    ]
    assert "Last paid" not in headers(commitments)
    commitments.locator(".column-menu summary").click()
    menu = commitments.locator(".column-chooser")
    for label in ("Due in", "Monthly", "In the jar", "Annual", "Paid from", "Notes"):
        assert menu.get_by_label(label, exact=True).count() == 1
    menu.get_by_label("Last paid", exact=True).check()
    assert "Last paid" in headers(commitments)
    # Moved earlier, past the hidden columns too (as the desktop's menu moves it),
    # until it is before Automatic and Enabled... and kept.
    while headers(commitments)[5] != "Last paid":
        menu.get_by_role("button", name="Move earlier: Last paid").click()
    assert headers(commitments)[:7] == [
        "Name",
        "Kind",
        "Frequency",
        "Next",
        "Amount",
        "Last paid",
        "Automatic",
    ]
    _nav(page, "Dashboard")
    _nav(page, "Scheduled")
    commitments = page.locator(".arranged-table[data-table=scheduled-commitments]")
    commitments.wait_for()
    assert headers(commitments)[5] == "Last paid"

    _nav(page, "Dashboard")
    page.wait_for_selector("text=Pending bills")
    page.get_by_role("button", name="Configure Dashboard…").click()
    dialog = page.locator(".dashboard-config")
    dialog.wait_for()
    bills = dialog.locator("fieldset", has_text="Pending bills")
    bills.get_by_label("Last paid", exact=True).check()
    bills.get_by_role("button", name="Move earlier: Kind").click()
    dialog.get_by_role("button", name="Cancel").click()
    table = page.locator("[data-table=dashboard]")
    # Cancel draws the Dashboard again, with the columns as chosen.
    table.locator("th", has_text="Last paid").wait_for()
    shown = headers(table)
    assert shown.index("Kind") == shown.index("Annual") - 1
    assert shown[-1] == "Last paid"


def test_move_to_gnucash_saves_a_new_gnucash_book(page, served, tmp_path):
    """Import's Move to GnuCash downloads the whole book as a new GnuCash book and
    lists what only BreadSched has."""
    db, _httpd = served
    _nav(page, "Import")
    panel = page.locator(".gnucash-export")
    panel.wait_for()
    with page.expect_download() as caught:
        panel.get_by_role("button", name="Save as a new GnuCash book…").click()
    download = caught.value
    assert download.suggested_filename.endswith(".gnucash")
    saved = tmp_path / download.suggested_filename
    download.save_as(saved)
    assert saved.read_bytes()[:2] == b"\x1f\x8b"
    panel.locator(".left-out li").first.wait_for()
    assert "In every book:" in panel.locator(".left-out").inner_text()
    transactions = len(list(db.iter_transactions()))
    assert f"{transactions} transactions" in panel.get_by_role("status").inner_text()


def test_reports_lists_every_breadlet_and_says_where_packages_are_added(page, served):
    """Reports' Breadlets lists every breadlet and the added packages, to read; a
    package is added on the computer that runs BreadSched, never from the browser."""
    _nav(page, "Reports")
    panel = page.locator("details.breadlets")
    panel.wait_for()
    panel.locator("summary").click()
    assert panel.get_by_role("cell", name="New GnuCash book").count() == 1
    assert "Edit → Preferences → Breadlets" in panel.inner_text()
    assert "None added." in panel.inner_text()
    assert panel.get_by_role("button", name="Add").count() == 0


def test_a_formula_loan_payments_escrow_leg_is_edited_on_the_split_grid(page, served):
    """An imported loan payment's escrow is a fixed leg beside its ipmt and ppmt
    formulas: it is changed on the split grid, and legs out of balance are refused,
    saying by how much."""
    from breadsched.gen.lib import (
        Money,
        PeriodType,
        Recurrence,
        ScheduledSplit,
        ScheduledTransaction,
    )

    db, _httpd = served
    expense = next(
        a for a in db.iter_accounts() if a.account_class.value == "expense" and not a.placeholder
    )
    bank = next(a for a in db.iter_accounts() if a.atype.value == "BANK" and not a.placeholder)
    loan = "rate / 12 : i : 360 : principal : 0 : 0"
    pays = "-(pmt(rate / 12 : 360 : principal : 0 : 0))"
    mortgage = ScheduledTransaction(
        name="Browser mortgage",
        recurrence=Recurrence(PeriodType.MONTH, start=date.today().replace(day=1)),
        splits=[
            ScheduledSplit(expense.handle, formula=f"ipmt({loan}) + ppmt({loan})"),
            ScheduledSplit(expense.handle, Money("450"), memo="Escrow"),
            ScheduledSplit(bank.handle, formula=f"{pays} - 450"),
        ],
    )
    mortgage.variables = {"rate": "0.06", "principal": "320000"}
    with db.transaction("Mortgage") as txn:
        db.add_scheduled(mortgage, txn)

    _nav(page, "Scheduled")
    edit = page.get_by_role("button", name="Edit…")
    page.locator("tr", has_text="Browser mortgage").filter(has=edit).first.locator(edit).click()
    dialog = page.locator(".detail-dialog", has_text="Edit formula schedule")
    legs = dialog.locator(".version-leg")
    legs.nth(2).wait_for()
    increase = legs.locator("input[aria-label='Increase']")
    assert increase.nth(0).input_value() == f"ipmt({loan}) + ppmt({loan})"
    assert increase.nth(1).input_value() == "450.00"
    assert increase.nth(2).input_value() == f"{pays} - 450"

    increase.nth(1).fill("500.00")
    dialog.get_by_role("button", name="Save").click()
    page.wait_for_selector("text=out of balance by 50.00")
    assert db.get_scheduled(mortgage.handle).splits[1].amount == Money("450")

    increase.nth(2).fill(f"{pays} - 500")
    dialog.get_by_role("button", name="Save").click()
    dialog.wait_for(state="detached")
    stored = db.get_scheduled(mortgage.handle)
    assert (stored.splits[1].amount, stored.splits[1].memo) == (Money("500"), "Escrow")
    assert stored.splits[2].formula == f"{pays} - 500"


def test_the_setup_guide_asks_page_by_page_and_sets_the_book_up(page, served):
    db, _httpd = served
    _nav(page, "Setup Guide")
    page.wait_for_selector("text=Step 1 of 7: Where you live")
    # The state is asked only in the United States.
    assert page.locator('label[data-key="state"]').is_visible()
    page.select_option('select[name="country"]', "CA")
    assert not page.locator('label[data-key="state"]').is_visible()
    page.get_by_role("button", name="Next").click()
    page.wait_for_selector("text=Step 2 of 7: Your home")
    assert page.locator('label[data-key="rent"]').is_visible()
    assert not page.locator('label[data-key="mortgage_balance"]').is_visible()
    page.fill('input[name="rent"]', "1,250")
    for _step in range(4):
        page.get_by_role("button", name="Next").click()
    page.wait_for_selector("text=Step 6 of 7: Banks and cards")
    page.fill('input[name="banks"]', "Setup Checking: 900")
    page.get_by_role("button", name="Review").click()
    page.wait_for_selector("text=Step 7 of 7: Review")
    review = page.locator("#view").inner_text()
    assert "Beginning plan" in review and "Setup Checking" in review and "1,250.00" in review
    # Nothing is written before the household chooses to.
    assert db.get_account_by_name("Assets:Bank:Setup Checking") is None
    page.get_by_role("button", name="Set up the book").click()
    page.wait_for_selector("text=The book is set up")
    assert db.get_account_by_name("Assets:Bank:Setup Checking") is not None
    from breadsched.gen.lib import Money

    assert any(
        item.name == "Rent" and any(split.amount == Money(1250) for split in item.splits)
        for item in db.iter_scheduled()
    )


def test_the_setup_guide_returns_to_the_question_it_cannot_use(page):
    _nav(page, "Setup Guide")
    page.wait_for_selector("text=Step 1 of 7")
    page.get_by_role("button", name="Next").click()
    page.fill('input[name="rent"]', "a lot")
    for _step in range(4):
        page.get_by_role("button", name="Next").click()
    page.get_by_role("button", name="Review").click()
    page.wait_for_selector("text=Step 2 of 7: Your home")
    assert "Monthly rent must be an amount" in page.locator("[role=alert]").inner_text()


def test_a_payment_is_matched_to_a_savings_goal_and_the_goal_offers_to_close(page, served):
    """The goal's Payments… lists what was paid to the account it is for; using up the
    target offers to close it, and closing is the household's choice."""
    from datetime import date, timedelta

    from breadsched.gen.lib import AccountClass, AccountType, Money, SavingsGoal, Transaction

    db, _httpd = served
    leaves = [item for item in db.iter_accounts() if not item.placeholder and not item.is_root]
    spent_on = next(item for item in leaves if item.account_class is AccountClass.EXPENSE)
    bank = next(item for item in leaves if item.atype is AccountType.BANK)
    today = date.today()
    payment = Transaction.simple(today, "Roofer", spent_on.handle, bank.handle, "600")
    goal = SavingsGoal("Roof", bank.handle, Money(600), today, today - timedelta(days=30))
    with db.transaction("Goal") as txn:
        db.add_transaction(payment, txn)
        db.add_savings_goal(goal, txn)
    asked = []
    page.on("dialog", lambda dialog: (asked.append(dialog.message), dialog.accept()))
    _nav(page, "Savings Goals")
    row = page.locator(".savings-goals tr", has_text="Roof")
    row.get_by_role("button", name="Edit").click()
    page.select_option('select[name="for_account"]', spent_on.handle)
    page.get_by_role("button", name="Save changes").click()
    page.wait_for_selector("text=Saved Roof")
    assert db.get_savings_goal(goal.handle).purchase_account == spent_on.handle

    row.get_by_role("button", name="Payments…").click()
    window = page.get_by_role("dialog", name="Match to Plan")
    window.get_by_text("Savings goal: Roof").wait_for()
    window.locator(".match-candidate", has_text="Roofer").get_by_role("checkbox").check()
    window.locator(".match-totals", has_text="Spent600.00").wait_for()
    window.get_by_role("button", name="Done").click()
    page.wait_for_selector("text=Closed Roof")
    assert "All of Roof's target is spent" in asked[0]
    assert db.get_savings_goal(goal.handle).closed_on is not None

    # From the payment, the goal is named as one and shown with what it counted.
    page.evaluate(f"openTransactionMatch('{payment.handle}')")
    window.get_by_text("→ Roof").wait_for()
    assert window.locator("optgroup[label='Savings goals'] option", has_text="Roof").count() == 1


def test_an_asset_account_is_set_to_lose_value(page, served):
    """The Accounts page turns it on with 15% filled in; the row then says what it lost,
    and reopening and saving keeps a known value."""
    from datetime import date, timedelta

    from breadsched.gen.lib import Account, AccountType, Money, Transaction

    db, _httpd = served
    today = date.today()
    assets = next(item for item in db.iter_accounts() if item.name == "Assets")
    bank = next(item for item in db.iter_accounts() if item.atype is AccountType.BANK)
    car = Account(name="Car", atype=AccountType.ASSET, parent=assets.handle)
    bought = Transaction.simple(
        today - timedelta(days=365), "Car", car.handle, bank.handle, "30000"
    )
    with db.transaction("Car") as txn:
        db.add_account(car, txn)
        db.add_transaction(bought, txn)
    _nav(page, "Accounts")
    row = page.locator("tr", has=page.locator("text=Loss of value…")).filter(has_text="Car")
    row.get_by_role("button", name="Loss of value…").click()
    dialog = page.get_by_role("dialog", name="Loss of value")
    percent = dialog.get_by_label("Percent of its value lost each year")
    assert percent.input_value() == "15" and percent.is_disabled()
    dialog.get_by_label("Loses value over time").check()
    dialog.get_by_role("button", name="Save").click()
    button = page.get_by_role("button", name="Loses 15% a year…")
    button.wait_for()
    row = page.locator("tr", has=button)
    assert "25,500.00" in row.inner_text() and "Cost 30,000.00" in row.inner_text()

    button.click()
    dialog.get_by_label("Known value").fill("14,000.50")
    dialog.get_by_label("Worth that on").fill(today.isoformat())
    dialog.get_by_role("button", name="Save").click()
    page.locator("tr", has_text="14,000.50").wait_for()
    button.click()
    dialog.get_by_role("button", name="Save").click()
    dialog.wait_for(state="detached")
    terms = db.get_account(car.handle).depreciation
    assert (terms.stated_value, terms.valued_on) == (Money("14000.50"), today)


def test_projection_changes_wait_for_apply(served, page):
    """Several settings change together, and none is calculated or kept before Apply."""
    from breadsched.gen.services.assumptions import base_assumptions

    db, _httpd = served
    before = base_assumptions(db).serialize()
    _nav(page, "Projection")
    page.wait_for_selector("[name=shortfall_minimum_cash]")
    cards = page.locator(".cards").first
    shown = cards.inner_text()
    page.fill("[name=projection_expense_inflation]", "15")
    page.fill("[name=shortfall_minimum_cash]", "2000")
    page.fill("[name=shortfall_investment_tax]", "7")
    page.fill("[name=shortfall_retirement_from]", "2040-06-01")
    assert cards.inner_text() == shown
    page.get_by_role("button", name="Apply", exact=True).click()
    page.wait_for_function("(old) => document.querySelector('.cards').innerText !== old", arg=shown)
    assert page.input_value("[name=shortfall_investment_tax]") == "7"
    assert page.input_value("[name=shortfall_minimum_cash]") == "2000.00"
    assert page.input_value("[name=shortfall_retirement_from]") == "2040-06-01"
    assert base_assumptions(db).serialize() == before
    page.get_by_role("button", name="Save Base assumptions").click()
    page.wait_for_selector("text=Saved Base assumptions in this book.")
    assert str(base_assumptions(db).shortfall.investment_tax) == "0.07"
