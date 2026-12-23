"""The household setup breadlet: questions for a new household, and its starting book.

It asks where the household lives, its home, how it gets around, who is in it, its
work, and its banks and cards, then proposes (``engine.setup.SetupProposal``) the
accounts to start with and a beginning plan: rent or the mortgage, paychecks with
their withholding, loans, and the bills it gave amounts for. It reads the book
only to leave alone what is already there; the book server's ``apply_setup``
writes the proposal once the household has seen it.

Nothing is made up: a bill becomes part of the plan only when the household gave
its amount, and a paycheck only with its gross pay and take-home pay, from which
the withholding is worked out. Everything else is an account, ready for the
household to plan with.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from ...gen.engine.payroll import (
    PAY_FREQUENCIES,
    PAYCHECKS_PER_YEAR,
    PayrollLine,
    pay_recurrence,
)
from ...gen.engine.setup import (
    SetupAccount,
    SetupLoan,
    SetupPaycheck,
    SetupPayLine,
    SetupProposal,
    SetupSchedule,
    parent_path,
)
from ...gen.lib.account import Account, AccountType
from ...gen.lib.money import Money
from ...gen.lib.recurrence import PeriodType, Recurrence
from ...gen.plug._breadlets import (
    CHOICE,
    CHOICES,
    DATE,
    FLAG,
    INTEGER,
    MONEY,
    PERCENT,
    SETUP,
    TEXT,
    BreadletOption,
    BreadletOptionError,
)
from ...gen.plug._manager import Plugin
from ...gen.utils.amount_input import parse_user_amount

__all__ = ["OPTIONS", "household_setup", "parse_accounts", "plugin"]

_COUNTRIES = (
    ("US", "United States"),
    ("CA", "Canada"),
    ("GB", "United Kingdom"),
    ("AU", "Australia"),
    ("NZ", "New Zealand"),
    ("EU", "A euro country"),
    ("other", "Somewhere else"),
)
_CURRENCY = {"US": "USD", "CA": "CAD", "GB": "GBP", "AU": "AUD", "NZ": "NZD", "EU": "EUR"}

_STATES = (
    ("AL", "Alabama"),
    ("AK", "Alaska"),
    ("AZ", "Arizona"),
    ("AR", "Arkansas"),
    ("CA", "California"),
    ("CO", "Colorado"),
    ("CT", "Connecticut"),
    ("DE", "Delaware"),
    ("DC", "District of Columbia"),
    ("FL", "Florida"),
    ("GA", "Georgia"),
    ("HI", "Hawaii"),
    ("ID", "Idaho"),
    ("IL", "Illinois"),
    ("IN", "Indiana"),
    ("IA", "Iowa"),
    ("KS", "Kansas"),
    ("KY", "Kentucky"),
    ("LA", "Louisiana"),
    ("ME", "Maine"),
    ("MD", "Maryland"),
    ("MA", "Massachusetts"),
    ("MI", "Michigan"),
    ("MN", "Minnesota"),
    ("MS", "Mississippi"),
    ("MO", "Missouri"),
    ("MT", "Montana"),
    ("NE", "Nebraska"),
    ("NV", "Nevada"),
    ("NH", "New Hampshire"),
    ("NJ", "New Jersey"),
    ("NM", "New Mexico"),
    ("NY", "New York"),
    ("NC", "North Carolina"),
    ("ND", "North Dakota"),
    ("OH", "Ohio"),
    ("OK", "Oklahoma"),
    ("OR", "Oregon"),
    ("PA", "Pennsylvania"),
    ("RI", "Rhode Island"),
    ("SC", "South Carolina"),
    ("SD", "South Dakota"),
    ("TN", "Tennessee"),
    ("TX", "Texas"),
    ("UT", "Utah"),
    ("VT", "Vermont"),
    ("VA", "Virginia"),
    ("WA", "Washington"),
    ("WV", "West Virginia"),
    ("WI", "Wisconsin"),
    ("WY", "Wyoming"),
)
#: States that tax no wages, so a paycheck there has no state income tax withheld.
_NO_WAGE_TAX = frozenset({"AK", "FL", "NV", "NH", "SD", "TN", "TX", "WA", "WY"})

#: US Social Security and Medicare withheld from wages, as a percentage of gross.
_SOCIAL_SECURITY = Decimal("6.2")
_MEDICARE = Decimal("1.45")

#: Top-level accounts' types; any other parent is a heading of its child's type.
_TOP_LEVEL = {
    "Assets": AccountType.ASSET,
    "Liabilities": AccountType.LIABILITY,
    "Income": AccountType.INCOME,
    "Expenses": AccountType.EXPENSE,
}

_PLACE, _HOME, _TRAVEL, _PEOPLE, _WORK, _MONEY = (
    "Where you live",
    "Your home",
    "Getting around",
    "Your household",
    "Work",
    "Banks and cards",
)


def _day(key: str, label: str, shown_if: tuple[str, tuple[str, ...]], page: str):
    return BreadletOption(
        key, label, INTEGER, "1", minimum=1, maximum=28, page=page, shown_if=shown_if
    )


def _job(number: int) -> tuple[BreadletOption, ...]:
    shown = ("jobs", (str(number),))
    prefix = f"job{number}_"
    which = "your job" if number == 1 else "the second job"
    return (
        BreadletOption(
            prefix + "employer",
            f"Employer ({which})",
            TEXT,
            "Employer" if number == 1 else "Second employer",
            page=_WORK,
            shown_if=shown,
        ),
        BreadletOption(
            prefix + "frequency",
            "Paid",
            CHOICE,
            "biweekly",
            choices=PAY_FREQUENCIES,
            page=_WORK,
            shown_if=shown,
        ),
        BreadletOption(
            prefix + "gross",
            "Gross pay per paycheck",
            MONEY,
            "",
            page=_WORK,
            shown_if=shown,
            help="Before anything is taken out. Blank to set the paycheck up later.",
        ),
        BreadletOption(
            prefix + "take_home",
            "Take-home pay per paycheck",
            MONEY,
            "",
            page=_WORK,
            shown_if=shown,
            help="What reaches the bank; the difference is taxes and deductions.",
        ),
        BreadletOption(
            prefix + "next_payday",
            "Next payday",
            DATE,
            "",
            page=_WORK,
            shown_if=shown,
        ),
        BreadletOption(
            prefix + "retirement",
            "Retirement savings from pay, percent of gross",
            PERCENT,
            "",
            page=_WORK,
            shown_if=shown,
            help="A 401(k), 403(b), RRSP or workplace pension.",
        ),
    )


#: The questions, in the order they are asked; ``page`` groups them.
OPTIONS: tuple[BreadletOption, ...] = (
    BreadletOption("country", "Country", CHOICE, "US", choices=_COUNTRIES, page=_PLACE),
    BreadletOption(
        "state",
        "State",
        CHOICE,
        "",
        choices=_STATES,
        page=_PLACE,
        shown_if=("country", ("US",)),
        help="Whether a paycheck has state income tax withheld.",
    ),
    BreadletOption(
        "housing",
        "Your home",
        CHOICE,
        "rent",
        choices=(
            ("rent", "I rent"),
            ("mortgage", "I own it, with a mortgage"),
            ("own", "I own it outright"),
            ("family", "I live with family or friends"),
        ),
        page=_HOME,
    ),
    BreadletOption("rent", "Monthly rent", MONEY, "", page=_HOME, shown_if=("housing", ("rent",))),
    _day("rent_day", "Rent is due on day", ("housing", ("rent",)), _HOME),
    BreadletOption(
        "home_value",
        "What the home is worth",
        MONEY,
        "",
        page=_HOME,
        shown_if=("housing", ("mortgage", "own")),
    ),
    BreadletOption(
        "mortgage_balance",
        "Mortgage balance owed today",
        MONEY,
        "",
        page=_HOME,
        shown_if=("housing", ("mortgage",)),
    ),
    BreadletOption(
        "mortgage_rate",
        "Mortgage interest rate, percent a year",
        PERCENT,
        "",
        page=_HOME,
        shown_if=("housing", ("mortgage",)),
    ),
    BreadletOption(
        "mortgage_years",
        "Years left to pay",
        INTEGER,
        "",
        minimum=1,
        maximum=50,
        page=_HOME,
        shown_if=("housing", ("mortgage",)),
    ),
    BreadletOption(
        "mortgage_escrow",
        "Escrow in each payment",
        MONEY,
        "",
        page=_HOME,
        shown_if=("housing", ("mortgage",)),
        help="Property tax and insurance the lender pays for you; blank for none.",
    ),
    _day("mortgage_day", "The mortgage is paid on day", ("housing", ("mortgage",)), _HOME),
    BreadletOption(
        "transport",
        "How you get around",
        CHOICES,
        "car",
        choices=(
            ("car", "A gasoline or hybrid car"),
            ("ev", "An electric car"),
            ("transit", "Public transport"),
            ("bike", "A bicycle or on foot"),
        ),
        page=_TRAVEL,
    ),
    BreadletOption(
        "car_loan",
        "A car loan",
        FLAG,
        "no",
        page=_TRAVEL,
        shown_if=("transport", ("car", "ev")),
    ),
    BreadletOption(
        "car_loan_balance",
        "Car loan balance owed today",
        MONEY,
        "",
        page=_TRAVEL,
        shown_if=("car_loan", ("yes",)),
    ),
    BreadletOption(
        "car_loan_rate",
        "Car loan interest rate, percent a year",
        PERCENT,
        "",
        page=_TRAVEL,
        shown_if=("car_loan", ("yes",)),
    ),
    BreadletOption(
        "car_loan_years",
        "Years left on the car loan",
        INTEGER,
        "",
        minimum=1,
        maximum=10,
        page=_TRAVEL,
        shown_if=("car_loan", ("yes",)),
    ),
    _day("car_loan_day", "The car loan is paid on day", ("car_loan", ("yes",)), _TRAVEL),
    BreadletOption(
        "transit_pass",
        "Monthly transit pass or fares",
        MONEY,
        "",
        page=_TRAVEL,
        shown_if=("transport", ("transit",)),
    ),
    BreadletOption("adults", "Adults", INTEGER, "1", minimum=1, maximum=12, page=_PEOPLE),
    BreadletOption("children", "Children", INTEGER, "0", minimum=0, maximum=20, page=_PEOPLE),
    BreadletOption("pets", "Pets", FLAG, "no", page=_PEOPLE),
    BreadletOption(
        "groceries",
        "Groceries in a month, roughly",
        MONEY,
        "",
        page=_PEOPLE,
        help="Planned as an estimate until real spending replaces it.",
    ),
    BreadletOption("jobs", "Jobs with a paycheck", INTEGER, "1", minimum=0, maximum=2, page=_WORK),
    *_job(1),
    *_job(2),
    BreadletOption(
        "fsa",
        "Health care FSA election this year",
        MONEY,
        "",
        page=_WORK,
        shown_if=("jobs", ("1",)),
        help="Taken from your first job's paychecks; blank for none.",
    ),
    BreadletOption("business", "Self-employed or a side business", FLAG, "no", page=_WORK),
    BreadletOption(
        "business_name",
        "The business",
        TEXT,
        "Business",
        page=_WORK,
        shown_if=("business", ("yes",)),
    ),
    BreadletOption(
        "banks",
        "Bank accounts",
        TEXT,
        "Checking; Savings",
        page=_MONEY,
        help="Separated by semicolons, each with today's balance after a colon if you "
        "know it: Checking: 2,400; Savings: 10,000. The first is where pay goes and "
        "bills come from.",
    ),
    BreadletOption(
        "cards",
        "Credit cards",
        TEXT,
        "",
        page=_MONEY,
        help="The same way, with what each owes today: Visa: 350; Store card.",
    ),
    BreadletOption(
        "cards_in_full",
        "Credit cards are paid in full every month",
        FLAG,
        "yes",
        page=_MONEY,
    ),
)


def parse_accounts(text: str) -> list[tuple[str, Money | None]]:
    """``Checking: 2,400; Savings`` as names and balances.

    Raises ``ValueError`` naming the entry whose balance is not an amount."""
    found: list[tuple[str, Money | None]] = []
    for entry in text.replace("\n", ";").split(";"):
        name, _colon, amount = entry.partition(":")
        name = name.strip()
        if not name:
            continue
        if not amount.strip():
            found.append((name, None))
            continue
        try:
            value = parse_user_amount(amount)
        except (ArithmeticError, ValueError):
            raise ValueError(f"{name}: {amount.strip()} is not an amount") from None
        if not value.is_finite() or value < 0:
            raise ValueError(f"{name}: {amount.strip()} is not an amount")
        found.append((name, Money(value)))
    return found


def _listed(options: Mapping[str, Any], key: str) -> list[tuple[str, Money | None]]:
    try:
        return parse_accounts(options.get(key) or "")
    except ValueError as problem:
        raise BreadletOptionError(key, str(problem)) from None


def _next_day(today: date, day: int) -> date:
    """The next date on ``day`` of a month, today included."""
    when = today.replace(day=day) if today.day <= day else None
    if when is None:
        following = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
        when = following.replace(day=day)
    return when


def _monthly(today: date, day: int) -> Recurrence:
    return Recurrence(period=PeriodType.MONTH, start=_next_day(today, day), day_of_month=day)


@dataclass
class _Plan:
    """The proposal as it is built: accounts by full name, in the order added."""

    existing: Mapping[str, Account]
    accounts: dict[str, SetupAccount] = field(default_factory=dict)
    schedules: list[SetupSchedule] = field(default_factory=list)
    loans: list[SetupLoan] = field(default_factory=list)
    paychecks: list[SetupPaycheck] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def plan(self, items: list, item: SetupSchedule | SetupLoan | SetupPaycheck) -> None:
        """Add ``item`` to the plan unless the account it is about was already in the
        book, which may well plan it already: setting a book up again adds nothing twice."""
        account = (
            item.category
            if isinstance(item, SetupSchedule)
            else item.liability
            if isinstance(item, SetupLoan)
            else item.income_account
        )
        if account.casefold() in self.existing:
            self.notes.append(f"{item.name} is not planned again: the book already had {account}.")
            return
        items.append(item)

    def add(self, path: str, kind: AccountType, **settings: Any) -> str:
        """Propose ``path`` (and the parents it needs); its full name."""
        parent = parent_path(path)
        if parent:
            self.add(parent, _TOP_LEVEL.get(parent, kind), placeholder=True)
        known = self.accounts.get(path.casefold())
        if known is not None:
            if known.placeholder and not settings.get("placeholder", False):
                # Wanted for postings now, not only as a heading.
                self.accounts[path.casefold()] = SetupAccount(
                    path=known.path, kind=known.kind, description=known.description
                )
            return known.path
        if path.casefold() in self.existing:
            # The book has it already: used as it is, with no opening balance.
            account = self.existing[path.casefold()]
            settings = {"placeholder": account.placeholder}
            kind = account.atype
        self.accounts[path.casefold()] = SetupAccount(path=path, kind=kind, **settings)
        return path


def _template_name(wanted: str, taken: set[str]) -> str:
    name, number = wanted, 2
    while name.casefold() in taken:
        name = f"{wanted} ({number})"
        number += 1
    taken.add(name.casefold())
    return name


def household_setup(book: Any, options: Mapping[str, Any], today: date) -> SetupProposal:
    """What the answers in ``options`` propose for ``book``; nothing is written."""
    existing = {record.full_name.casefold(): record.account for record in book.accounts()}
    taken = {template.name.casefold() for template in book.payroll().templates}
    plan = _Plan(existing)
    country = options.get("country") or "other"
    settings: list[tuple[str, str]] = [("household.country", country)]
    if options.get("state"):
        settings.append(("household.state", options["state"]))

    banks = _listed(options, "banks") or [("Checking", None)]
    cards = _listed(options, "cards")
    main = ""
    for name, balance in banks:
        path = plan.add(f"Assets:Bank:{name}", AccountType.BANK, opening_balance=balance)
        main = main or path
    in_full = bool(options.get("cards_in_full"))
    for name, balance in cards:
        plan.add(
            f"Liabilities:Credit cards:{name}",
            AccountType.CREDIT,
            opening_balance=balance,
            pays_from=main if in_full else None,
        )

    _home(plan, options, today, main)
    _travel(plan, options, today, main)
    _people(plan, options, today, main)
    _work(plan, options, today, main, country, taken)

    for path in (
        "Expenses:Utilities:Electricity",
        "Expenses:Utilities:Water",
        "Expenses:Utilities:Internet",
        "Expenses:Utilities:Phone",
        "Expenses:Health:Medical",
        "Expenses:Clothing",
        "Expenses:Entertainment",
        "Expenses:Gifts and giving",
        "Expenses:Bank fees",
    ):
        plan.add(path, AccountType.EXPENSE)
    plan.add("Income:Interest", AccountType.INCOME)
    plan.notes.append(
        "Bills you gave no amount for have an account but no place in the plan "
        "yet: add each as a scheduled transaction when its first one arrives."
    )
    if (options.get("adults") or 1) > 1:
        settings.append(("household.adults", str(options["adults"])))
    if options.get("children"):
        settings.append(("household.children", str(options["children"])))
    return SetupProposal(
        title="Household setup",
        opening_date=today,
        accounts=tuple(plan.accounts.values()),
        schedules=tuple(plan.schedules),
        loans=tuple(plan.loans),
        paychecks=tuple(plan.paychecks),
        settings=tuple(settings),
        currency=_CURRENCY.get(country),
        notes=tuple(plan.notes),
    )


def _home(plan: _Plan, options: Mapping[str, Any], today: date, main: str) -> None:
    housing = options.get("housing")
    if housing == "rent":
        rent = plan.add("Expenses:Housing:Rent", AccountType.EXPENSE)
        plan.add("Expenses:Housing:Renter's insurance", AccountType.EXPENSE)
        if options.get("rent"):
            plan.plan(
                plan.schedules,
                SetupSchedule(
                    "Rent",
                    _monthly(today, options.get("rent_day") or 1),
                    rent,
                    main,
                    options["rent"],
                    estimate=False,
                ),
            )
        return
    if housing not in ("mortgage", "own"):
        return
    home = plan.add("Assets:Home", AccountType.ASSET, opening_balance=options.get("home_value"))
    plan.add("Expenses:Housing:Repairs and upkeep", AccountType.EXPENSE)
    plan.add("Expenses:Housing:Property tax", AccountType.EXPENSE)
    plan.add("Expenses:Housing:Home insurance", AccountType.EXPENSE)
    if housing == "own":
        return
    mortgage = plan.add("Liabilities:Loans:Mortgage", AccountType.LOAN, secured_by=home)
    interest = plan.add("Expenses:Housing:Mortgage interest", AccountType.EXPENSE)
    escrow = options.get("mortgage_escrow") or None
    escrow_account = plan.add("Assets:Escrow", AccountType.ESCROW) if escrow else None
    _loan(
        plan,
        options,
        today,
        "mortgage",
        "Mortgage",
        mortgage,
        interest,
        main,
        escrow,
        escrow_account,
    )


def _loan(
    plan: _Plan,
    options: Mapping[str, Any],
    today: date,
    key: str,
    name: str,
    liability: str,
    interest: str,
    main: str,
    escrow: Money | None = None,
    escrow_account: str | None = None,
) -> None:
    balance, rate, years = (options.get(f"{key}_{part}") for part in ("balance", "rate", "years"))
    if not (balance and rate is not None and years):
        plan.notes.append(
            f"The {name.lower()} needs its balance, rate, and years left before its "
            "payments can be planned: set it up with Loan Calculator."
        )
        return
    plan.plan(
        plan.loans,
        SetupLoan(
            name=name,
            liability=liability,
            interest_account=interest,
            payment_account=main,
            principal=balance,
            annual_rate=rate / Decimal(100),
            years=years,
            start=_next_day(today + timedelta(days=1), options.get(f"{key}_day") or 1),
            escrow=escrow,
            escrow_account=escrow_account,
        ),
    )


def _travel(plan: _Plan, options: Mapping[str, Any], today: date, main: str) -> None:
    transport = options.get("transport") or ()
    driving = "car" in transport or "ev" in transport
    if "car" in transport:
        plan.add("Expenses:Transportation:Fuel", AccountType.EXPENSE)
    if "ev" in transport:
        plan.add("Expenses:Transportation:Charging", AccountType.EXPENSE)
    if driving:
        for item in ("Insurance", "Maintenance", "Registration", "Parking and tolls"):
            plan.add(f"Expenses:Transportation:{item}", AccountType.EXPENSE)
    if "transit" in transport:
        fares = plan.add("Expenses:Transportation:Transit", AccountType.EXPENSE)
        if options.get("transit_pass"):
            plan.plan(
                plan.schedules,
                SetupSchedule(
                    "Transit pass", _monthly(today, 1), fares, main, options["transit_pass"]
                ),
            )
    if "bike" in transport:
        plan.add("Expenses:Transportation:Bicycle", AccountType.EXPENSE)
    if driving and options.get("car_loan"):
        loan = plan.add("Liabilities:Loans:Car loan", AccountType.LOAN)
        interest = plan.add("Expenses:Transportation:Car loan interest", AccountType.EXPENSE)
        _loan(plan, options, today, "car_loan", "Car loan", loan, interest, main)


def _people(plan: _Plan, options: Mapping[str, Any], today: date, main: str) -> None:
    groceries = plan.add("Expenses:Food:Groceries", AccountType.EXPENSE)
    plan.add("Expenses:Food:Dining out", AccountType.EXPENSE)
    plan.add("Expenses:Personal care", AccountType.EXPENSE)
    if options.get("groceries"):
        plan.plan(
            plan.schedules,
            SetupSchedule("Groceries", _monthly(today, 1), groceries, main, options["groceries"]),
        )
    if options.get("children"):
        for item in ("Childcare", "School", "Activities"):
            plan.add(f"Expenses:Children:{item}", AccountType.EXPENSE)
    if options.get("pets"):
        plan.add("Expenses:Pets", AccountType.EXPENSE)


def _work(
    plan: _Plan,
    options: Mapping[str, Any],
    today: date,
    main: str,
    country: str,
    taken: set[str],
) -> None:
    jobs = options.get("jobs") or 0
    for number in range(1, jobs + 1):
        _paycheck(plan, options, today, main, country, taken, number)
    if options.get("business"):
        name = (options.get("business_name") or "Business").strip()
        plan.add(f"Income:Business:{name}", AccountType.INCOME)
        plan.add(f"Expenses:Business:{name}", AccountType.EXPENSE)
        if country == "US":
            plan.add("Expenses:Taxes:Estimated tax", AccountType.EXPENSE)
            plan.notes.append(
                "Self-employment income has no tax withheld: plan the quarterly "
                "estimated tax payments as scheduled transactions."
            )


def _paycheck(
    plan: _Plan,
    options: Mapping[str, Any],
    today: date,
    main: str,
    country: str,
    taken: set[str],
    number: int,
) -> None:
    prefix = f"job{number}_"
    employer = (options.get(prefix + "employer") or f"Job {number}").strip()
    income = plan.add(f"Income:Salary:{employer}", AccountType.INCOME)
    retirement_share = options.get(prefix + "retirement")
    retirement = None
    if retirement_share:
        kind = "401(k)" if country == "US" else "Pension"
        retirement = plan.add(f"Assets:Retirement:{employer} {kind}", AccountType.RETIREMENT)
    frequency = options.get(prefix + "frequency") or "biweekly"
    fsa_election: Money | None = options.get("fsa") if number == 1 else None
    fsa = None
    if fsa_election:
        fsa = plan.add(
            "Assets:Health FSA",
            AccountType.FSA,
            fsa_election=fsa_election,
            fsa_start=date(today.year, 1, 1),
            fsa_through=date(today.year, 12, 31),
        )
    gross, take_home = options.get(prefix + "gross"), options.get(prefix + "take_home")
    payday = options.get(prefix + "next_payday")
    if not (gross and take_home is not None and payday):
        plan.notes.append(
            f"{employer}'s paycheck needs its gross pay, take-home pay, and next "
            "payday before it can be planned: add it with Payroll."
        )
        return
    lines: list[SetupPayLine] = []
    if retirement is not None:
        lines.append(SetupPayLine(retirement, percent=retirement_share, memo="Retirement savings"))
    if fsa is not None and fsa_election is not None:
        per_check = (fsa_election / PAYCHECKS_PER_YEAR[frequency]).quantize()
        lines.append(SetupPayLine(fsa, amount=per_check, memo="Health FSA"))
    if country == "US":
        lines.append(
            SetupPayLine(
                plan.add("Expenses:Taxes:Social Security", AccountType.EXPENSE),
                percent=_SOCIAL_SECURITY,
                memo="Social Security",
            )
        )
        lines.append(
            SetupPayLine(
                plan.add("Expenses:Taxes:Medicare", AccountType.EXPENSE),
                percent=_MEDICARE,
                memo="Medicare",
            )
        )
    # Worked out as the paycheck will be (``PayrollLine.amount_for``).
    taken_out = sum(
        (PayrollLine(line.account, line.amount, line.percent).amount_for(gross) for line in lines),
        Money(0),
    )
    withheld = gross - take_home - taken_out
    if withheld > 0:
        state = options.get("state")
        if country == "US" and state and state not in _NO_WAGE_TAX:
            memo = "Federal and state income tax"
            plan.notes.append(
                f"{employer}'s income tax withheld is one line for federal and state "
                "together: split it in Payroll from a pay stub to see them apart."
            )
        else:
            memo = "Income tax"
        tax = plan.add("Expenses:Taxes:Income tax", AccountType.EXPENSE)
        lines.append(SetupPayLine(tax, amount=withheld, memo=memo))
    elif withheld < 0:
        plan.notes.append(
            f"{employer}'s take-home pay is more than gross pay less what is taken "
            "out, so no income tax is planned: check the amounts in Payroll."
        )
    plan.plan(
        plan.paychecks,
        SetupPaycheck(
            name=_template_name(f"{employer} paycheck", taken),
            income_account=income,
            deposit_account=main,
            gross=gross,
            recurrence=pay_recurrence(frequency, payday),
            lines=tuple(lines),
        ),
    )


plugin = Plugin(
    "household-setup",
    "Household setup",
    SETUP,
    household_setup,
    "Questions about your home, work, and money that start a book's accounts and plan",
    options=OPTIONS,
)
