"""The setup guide: the household setup breadlet's questions and proposal, and the
book server's ``apply_setup``, which writes a proposal whole or not at all."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from breadsched.api import ApiError, LocalBookServer
from breadsched.api.http_client import HttpBookClient
from breadsched.api.typed_codec import from_data, to_data
from breadsched.gen.db.sqlite import DbSQLite
from breadsched.gen.engine.setup import SetupAccount, SetupLoan, SetupProposal, SetupSchedule
from breadsched.gen.lib import Scenario
from breadsched.gen.lib.account import Account, AccountType
from breadsched.gen.lib.money import Money
from breadsched.gen.lib.recurrence import PeriodType, Recurrence
from breadsched.gen.lib.transaction import Transaction
from breadsched.gen.plug import SETUP, BreadletOptionError, PluginManager
from breadsched.gen.services.ledger_reads import BalanceQuery
from breadsched.gen.services.setup import ApplySetup, apply_setup
from breadsched.plugins.breadlets.household_setup import OPTIONS, parse_accounts
from breadsched.plugins.breadlets.setup_preview import propose_setup
from breadsched.web.server import serve

TODAY = date(2026, 12, 8)

#: A household that answers every question.
ANSWERS = {
    "country": "US",
    "state": "IA",
    "housing": "mortgage",
    "home_value": "350,000",
    "mortgage_balance": "240000",
    "mortgage_rate": "6.25",
    "mortgage_years": "27",
    "mortgage_escrow": "450",
    "transport": "car,transit",
    "car_loan": "yes",
    "car_loan_balance": "18000",
    "car_loan_rate": "5.9",
    "car_loan_years": "4",
    "transit_pass": "90",
    "adults": "2",
    "children": "2",
    "pets": "yes",
    "groceries": "900",
    "jobs": "1",
    "job1_employer": "Acme",
    "job1_gross": "3200",
    "job1_take_home": "2210",
    "job1_next_payday": "2026-12-11",
    "job1_retirement": "6",
    "fsa": "2600",
    "banks": "Checking: 2,400; Savings: 10000",
    "cards": "Visa: 350",
}


@pytest.fixture
def fresh():
    """A new book as ``breadsched init`` makes it: the five top-level headings."""
    database = DbSQLite.create_memory()
    with database.transaction("New book") as txn:
        root = Account(name="Root", atype=AccountType.ROOT)
        database.add_account(root, txn)
        for name, atype in (
            ("Assets", AccountType.ASSET),
            ("Liabilities", AccountType.LIABILITY),
            ("Income", AccountType.INCOME),
            ("Expenses", AccountType.EXPENSE),
            ("Equity", AccountType.EQUITY),
        ):
            database.add_account(
                Account(name=name, atype=atype, parent=root.handle, placeholder=True), txn
            )
    yield database
    database.close()


@pytest.fixture
def plugin():
    found = PluginManager.instance().get(SETUP, "household-setup")
    assert found is not None
    return found


def _snapshot(db: DbSQLite):
    return (
        sorted(db.full_name(account.handle) or "" for account in db.iter_accounts()),
        len(list(db.iter_transactions())),
        len(list(db.iter_scheduled())),
        db.get_metadata("default_currency"),
        db.get_metadata("payroll_templates"),
    )


@contextmanager
def _local(db: DbSQLite) -> Iterator[LocalBookServer]:
    server = LocalBookServer(db)
    try:
        yield server
    finally:
        server.close()


# ------------------------------------------------------------------ questions


def test_a_question_is_asked_only_after_the_answer_it_follows(plugin):
    renting = plugin.resolve({"housing": "rent", "mortgage_balance": "1"}, TODAY)
    assert renting["mortgage_balance"] is None
    owning = plugin.resolve({"housing": "mortgage", "mortgage_balance": "1,000"}, TODAY)
    assert owning["mortgage_balance"] == Money("1000")
    # A number answers "at least": the second job is asked only for two jobs.
    assert plugin.resolve({"jobs": "1", "job2_gross": "5"}, TODAY)["job2_gross"] is None
    assert plugin.resolve({"jobs": "2", "job2_gross": "5"}, TODAY)["job2_gross"] == Money(5)
    # An answer to a hidden question hides the questions after it too.
    hidden = plugin.resolve({"transport": "bike", "car_loan": "yes"}, TODAY)
    assert hidden["car_loan"] is None and hidden["car_loan_balance"] is None
    assert plugin.resolve({"country": "CA", "state": "IA"}, TODAY)["state"] is None


def test_answers_are_checked_like_any_breadlet_option(plugin):
    assert plugin.resolve({"transport": "transit, car"}, TODAY)["transport"] == ("car", "transit")
    assert plugin.resolve({"job1_retirement": "6.5%"}, TODAY)["job1_retirement"] == Decimal("6.5")
    for given, key in (
        ({"transport": "car,boat"}, "transport"),
        ({"rent": "-5"}, "rent"),
        ({"rent": "lots"}, "rent"),
        ({"job1_retirement": "101"}, "job1_retirement"),
    ):
        with pytest.raises(BreadletOptionError) as refused:
            plugin.resolve({"housing": "rent", **given}, TODAY)
        assert refused.value.key == key


def test_every_question_is_on_a_page_and_follows_an_earlier_one():
    keys: list[str] = []
    for option in OPTIONS:
        assert option.page
        if option.shown_if is not None:
            assert option.shown_if[0] in keys, option.key
        keys.append(option.key)
    assert OPTIONS[0].as_dict(TODAY)["page"] == "Where you live"
    shown = next(option for option in OPTIONS if option.key == "state").as_dict(TODAY)
    assert shown["shown_if"] == {"key": "country", "values": ["US"]}


def test_bank_and_card_lines_take_names_and_balances():
    assert parse_accounts("Checking: 2,400; Savings ;\nCash: $40") == [
        ("Checking", Money("2400")),
        ("Savings", None),
        ("Cash", Money("40")),
    ]
    with pytest.raises(ValueError, match="Visa"):
        parse_accounts("Visa: soon")


# ------------------------------------------------------------------ proposal


def test_the_household_breadlet_proposes_accounts_and_a_beginning_plan(fresh, plugin):
    with _local(fresh) as server:
        preview = propose_setup(server, plugin, ANSWERS, TODAY)
    proposal = preview.proposal
    kinds = {item.path: item.kind for item in proposal.accounts}
    assert kinds["Assets:Bank:Checking"] is AccountType.BANK
    assert kinds["Liabilities:Credit cards:Visa"] is AccountType.CREDIT
    assert kinds["Liabilities:Loans:Mortgage"] is AccountType.LOAN
    assert kinds["Assets:Escrow"] is AccountType.ESCROW
    assert kinds["Assets:Health FSA"] is AccountType.FSA
    assert kinds["Assets:Retirement:Acme 401(k)"] is AccountType.RETIREMENT
    assert {"Expenses:Children:Childcare", "Expenses:Pets", "Expenses:Transportation:Fuel"} <= set(
        kinds
    )
    assert "Expenses:Transportation:Charging" not in kinds
    paths = [item.path for item in proposal.accounts]
    # Every parent comes before its children.
    for index, path in enumerate(paths):
        parent = path.rpartition(":")[0]
        assert not parent or parent in paths[:index]
    assert proposal.currency == "USD"
    assert ("household.state", "IA") in proposal.settings

    [paycheck] = proposal.paychecks
    assert paycheck.name == "Acme paycheck"
    assert paycheck.recurrence.period is PeriodType.WEEK and paycheck.recurrence.interval == 2
    lines = {line.memo: line for line in paycheck.lines}
    assert lines["Retirement savings"].percent == Decimal(6)
    assert lines["Health FSA"].amount == Money("100")  # 2,600 over 26 paychecks
    assert lines["Social Security"].percent == Decimal("6.2")
    # What is left between gross and take-home pay is the income tax withheld:
    # 3,200 - 2,210 - 192 retirement - 100 FSA - 198.40 - 46.40 = 453.20.
    assert lines["Federal and state income tax"].amount == Money("453.20")
    assert {loan.name: loan.annual_rate for loan in proposal.loans} == {
        "Mortgage": Decimal("0.0625"),
        "Car loan": Decimal("0.059"),
    }
    assert {bill.name: (bill.amount, bill.estimate) for bill in proposal.schedules} == {
        "Transit pass": (Money(90), True),
        "Groceries": (Money(900), True),
    }
    text = preview.document.text()
    assert "Beginning plan" in text and "Already in the book" in text


def test_nothing_is_planned_without_its_amounts(fresh, plugin):
    with _local(fresh) as server:
        proposal = plugin.produce(
            server, {"housing": "mortgage", "jobs": "1", "job1_gross": "3000"}, TODAY
        )
    assert proposal.paychecks == () and proposal.loans == () and proposal.schedules == ()
    assert any("Payroll" in note for note in proposal.notes)
    assert any("Loan Calculator" in note for note in proposal.notes)
    assert {item.path for item in proposal.accounts} >= {
        "Income:Salary:Employer",
        "Liabilities:Loans:Mortgage",
    }


def test_rent_is_planned_from_the_next_day_it_is_due(fresh, plugin):
    with _local(fresh) as server:
        proposal = plugin.produce(
            server, {"housing": "rent", "rent": "1,450", "rent_day": "5"}, TODAY
        )
    [rent] = proposal.schedules
    assert (rent.name, rent.amount, rent.estimate) == ("Rent", Money(1450), False)
    assert rent.recurrence.start == date(2027, 1, 5)


def test_a_proposal_travels_as_book_api_data(fresh, plugin):
    with _local(fresh) as server:
        proposal = plugin.produce(server, ANSWERS, TODAY)
    data = to_data(proposal)
    assert to_data(from_data(SetupProposal, data)) == data


# ------------------------------------------------------------------ applying


@pytest.fixture(params=["in-process", "http"])
def server(request, fresh):
    """The book server over the fresh book, in process or over ``/api/v1``."""
    if request.param == "in-process":
        local = LocalBookServer(fresh)
        local_api = SimpleNamespace(api=local, db=fresh)
        yield local_api
        local.close()
        return
    httpd = serve(fresh, host="127.0.0.1", port=0)
    httpd.RequestHandlerClass.EVENT_KEEPALIVE = 0.2
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    try:
        yield SimpleNamespace(
            api=HttpBookClient(base, httpd.token, local_token=httpd.local_token), db=fresh
        )
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_applying_the_proposal_starts_the_book(server, plugin):
    proposal = plugin.produce(server.api, ANSWERS, TODAY)
    applied = server.api.apply_setup(ApplySetup(proposal))
    db = server.db
    assert "Assets:Bank:Checking" in applied.created
    assert set(applied.existing) == {"Assets", "Liabilities", "Income", "Expenses"}
    assert set(applied.schedules) == {
        "Acme paycheck",
        "Transit pass",
        "Groceries",
        "Mortgage",
        "Car loan",
    }

    def balance(path: str) -> Money:
        account = db.get_account_by_name(path)
        assert account is not None, path
        return server.api.account_balance(BalanceQuery(account.handle, as_of=TODAY)).amount

    assert balance("Assets:Bank:Checking") == Money(2400)
    assert balance("Assets:Home") == Money(350000)
    assert abs(balance("Liabilities:Credit cards:Visa")) == Money(350)
    card = db.get_account_by_name("Liabilities:Credit cards:Visa")
    checking = db.get_account_by_name("Assets:Bank:Checking")
    assert card is not None and checking is not None
    assert card.card.pays_in_full and card.card.payment_account == checking.handle
    mortgage = db.get_account_by_name("Liabilities:Loans:Mortgage")
    home = db.get_account_by_name("Assets:Home")
    assert mortgage is not None and home is not None
    assert mortgage.liability.linked_asset == home.handle
    fsa = db.get_account_by_name("Assets:Health FSA")
    assert fsa is not None and fsa.fsa.years[0].election == Money(2600)
    [template] = server.api.payroll().templates
    assert template.name == "Acme paycheck"
    estimates = {item.name for item in db.iter_scheduled() if item.placeholder}
    assert estimates == {"Transit pass", "Groceries"}
    assert db.get_metadata("household.country") == "US"

    # The beginning plan projects: pay arrives, and the mortgage is paid down.
    projection = LocalBookServer(db).project(Scenario(name="Start", start=TODAY, years=1))
    assert projection.rows and not projection.warnings


def test_setting_up_again_adds_nothing_twice(server, plugin):
    server.api.apply_setup(ApplySetup(plugin.produce(server.api, ANSWERS, TODAY)))
    before = _snapshot(server.db)
    again = plugin.produce(server.api, ANSWERS, TODAY)
    assert again.schedules == () and again.loans == () and again.paychecks == ()
    assert all(item.opening_balance is None for item in again.accounts)
    applied = server.api.apply_setup(ApplySetup(again))
    assert applied.created == () and applied.schedules == ()
    assert _snapshot(server.db) == before


def test_a_refused_part_leaves_the_book_as_it_was(server, plugin):
    proposal = plugin.produce(server.api, ANSWERS, TODAY)
    # The car loan paid from a credit card, which a loan payment cannot come from:
    # found only after every account and paycheck has been written.
    loans = tuple(
        replace(loan, payment_account="Liabilities:Credit cards:Visa")
        if loan.name == "Car loan"
        else loan
        for loan in proposal.loans
    )
    before = _snapshot(server.db)
    with pytest.raises(ApiError) as refused:
        server.api.apply_setup(ApplySetup(replace(proposal, loans=loans)))
    assert refused.value.code == "loan.account.cash_required"
    assert _snapshot(server.db) == before


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (
            lambda proposal: replace(proposal, accounts=(), schedules=(), paychecks=(), loans=()),
            "setup.empty",
        ),
        (
            lambda proposal: replace(
                proposal, accounts=(SetupAccount("Assets", AccountType.BANK),)
            ),
            "setup.account.kind_conflict",
        ),
        (
            lambda proposal: replace(
                proposal,
                accounts=(SetupAccount("Assets", AccountType.ASSET, opening_balance=Money(1)),),
            ),
            "setup.account.opening_existing",
        ),
        (
            lambda proposal: replace(
                proposal, accounts=(SetupAccount("Assets:Bank:Checking", AccountType.BANK),)
            ),
            "setup.account.parent_missing",
        ),
        (
            lambda proposal: replace(
                proposal,
                accounts=(
                    SetupAccount("Expenses:Rent", AccountType.EXPENSE, opening_balance=Money(5)),
                ),
            ),
            "setup.account.opening_kind",
        ),
        (lambda proposal: replace(proposal, currency="XYZ"), "setup.currency.unknown"),
        (lambda proposal: replace(proposal, settings=(("theme", "dark"),)), "setup.setting.key"),
    ],
)
def test_a_proposal_is_checked_before_anything_is_written(fresh, plugin, change, code):
    with _local(fresh) as server:
        proposal = change(plugin.produce(server, {"housing": "rent"}, TODAY))
    before = _snapshot(fresh)
    result = apply_setup(fresh, ApplySetup(proposal))
    assert code in {error.code for error in result.errors}
    assert _snapshot(fresh) == before


def test_a_schedule_naming_an_unknown_account_is_refused(fresh, plugin):
    with _local(fresh) as server:
        proposal = plugin.produce(server, {"housing": "rent"}, TODAY)
    bill = SetupSchedule(
        "Gym",
        Recurrence(period=PeriodType.MONTH, start=TODAY),
        "Expenses:Gym",
        "Assets:Bank:Checking",
        Money(40),
    )
    result = apply_setup(fresh, ApplySetup(replace(proposal, schedules=(bill,))))
    [error] = result.errors
    assert (error.code, error.fields, dict(error.details)) == (
        "setup.account.unknown",
        ("schedules.0.category",),
        {"account": "Expenses:Gym"},
    )


def test_the_currency_follows_the_country_only_in_a_book_with_no_transactions(fresh, plugin):
    with _local(fresh) as server:
        canadian = plugin.produce(server, {"country": "CA", "housing": "rent"}, TODAY)
        assert canadian.currency == "CAD"
        server.apply_setup(ApplySetup(canadian))
    currency = fresh.get_commodity(fresh.get_metadata("default_currency"))
    assert currency is not None and currency.mnemonic == "CAD"
    checking = fresh.get_account_by_name("Assets:Bank:Checking")
    assert checking is not None and checking.commodity == currency.handle


def test_a_book_with_transactions_keeps_its_currency(fresh, plugin):
    with _local(fresh) as server:
        first = plugin.produce(server, {"banks": "Checking: 100", "housing": "rent"}, TODAY)
        server.apply_setup(ApplySetup(first))
        before = fresh.get_metadata("default_currency")
        british = plugin.produce(
            server, {"country": "GB", "banks": "Wallet", "housing": "rent"}, TODAY
        )
        server.apply_setup(ApplySetup(british))
    assert fresh.get_metadata("default_currency") == before


def test_a_mortgage_loan_needs_an_escrow_account_of_the_escrow_type(fresh, plugin):
    with _local(fresh) as server:
        proposal = plugin.produce(server, ANSWERS, TODAY)
    loans = tuple(
        replace(loan, escrow_account="Assets:Bank:Savings") if loan.escrow else loan
        for loan in proposal.loans
    )
    result = apply_setup(fresh, ApplySetup(replace(proposal, loans=loans)))
    assert [error.fields for error in result.errors] == [("loans.0.escrow_account",)]


def test_a_loan_is_one_level_payment_with_its_opening_debt(fresh):
    proposal = SetupProposal(
        "Loan only",
        TODAY,
        accounts=(
            SetupAccount("Assets:Bank", AccountType.BANK, placeholder=True),
            SetupAccount("Assets:Bank:Checking", AccountType.BANK),
            SetupAccount("Liabilities:Student loan", AccountType.LOAN),
            SetupAccount("Expenses:Student loan interest", AccountType.EXPENSE),
        ),
        loans=(
            SetupLoan(
                "Student loan",
                "Liabilities:Student loan",
                "Expenses:Student loan interest",
                "Assets:Bank:Checking",
                Money(20000),
                Decimal("0.05"),
                10,
                date(2027, 1, 1),
            ),
        ),
    )
    applied = apply_setup(fresh, ApplySetup(proposal)).value
    assert applied is not None and applied.schedules == ("Student loan",)
    loan = fresh.get_account_by_name("Liabilities:Student loan")
    assert loan is not None
    owed = sum(
        (
            split.value
            for txn in fresh.iter_transactions()
            for split in txn.splits
            if split.account == loan.handle
        ),
        Money(0),
    )
    assert owed == Money(-20000)


def test_an_opening_balance_is_dated_the_proposals_day(fresh, plugin):
    with _local(fresh) as server:
        proposal = plugin.produce(server, {"banks": "Checking: 75", "housing": "rent"}, TODAY)
        server.apply_setup(ApplySetup(proposal))
    [opening] = list(fresh.iter_transactions())
    assert isinstance(opening, Transaction)
    assert opening.post_date == TODAY


# ------------------------------------------------------------------ browser routes


def _browser(base: str, token: str, local: str, path: str, payload: dict):
    import json
    import urllib.error
    import urllib.request

    request = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "X-BreadSched-Token": token,
            "X-BreadSched-Local": local,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


@pytest.fixture
def browser(fresh):
    httpd = serve(fresh, host="127.0.0.1", port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    try:
        yield lambda path, payload: _browser(base, httpd.token, httpd.local_token, path, payload)
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_the_browser_proposes_then_applies(browser, fresh):
    before = _snapshot(fresh)
    status, found = browser(
        "/api/setup/propose",
        {"id": "household-setup", "answers": {"housing": "rent", "rent": "1200"}},
    )
    assert status == 200
    assert found["breadlet"]["kind"] == "setup"
    assert found["document"]["kind"] == "setup"
    assert [item["name"] for item in found["proposal"]["schedules"]] == ["Rent"]
    assert _snapshot(fresh) == before

    status, applied = browser("/api/setup/apply", {"proposal": found["proposal"]})
    assert status == 200
    assert "Expenses:Housing:Rent" in applied["setup"]["created"]
    assert applied["setup"]["schedules"] == ["Rent"]
    assert fresh.get_account_by_name("Expenses:Housing:Rent") is not None


def test_the_browser_routes_refuse_what_they_cannot_use(browser, fresh):
    status, refused = browser("/api/setup/propose", {"answers": {"rent": "a lot"}})
    assert (status, refused["code"], refused["fields"]) == (
        400,
        "breadlet.option.invalid",
        ["rent"],
    )
    status, refused = browser("/api/setup/propose", {"id": "nothing", "answers": {}})
    assert (status, refused["code"]) == (404, "breadlet.not_found")
    status, refused = browser("/api/setup/propose", {"answers": {"rent": 5}})
    assert (status, refused["code"]) == (400, "request.invalid")

    status, found = browser("/api/setup/propose", {"answers": {}})
    assert status == 200
    before = _snapshot(fresh)
    shaped = dict(found["proposal"], unexpected=True)
    status, refused = browser("/api/setup/apply", {"proposal": shaped})
    assert (status, refused["code"]) == (400, "request.invalid")
    conflicting = dict(
        found["proposal"],
        accounts=[dict(found["proposal"]["accounts"][0], path="Assets", kind="BANK")],
    )
    status, refused = browser("/api/setup/apply", {"proposal": conflicting})
    assert (status, refused["code"]) == (400, "setup.account.kind_conflict")
    assert "The book already has Assets, with the type Asset" in refused["error"]
    assert _snapshot(fresh) == before


def test_applying_a_setup_is_a_write():
    from breadsched.api.permissions import OPERATIONS, Permission

    assert OPERATIONS["apply_setup"] is Permission.WRITE
