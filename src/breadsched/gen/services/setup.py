"""Apply a setup breadlet's proposal: a household's starting accounts and plan.

A setup breadlet (``gen.plug``, kind ``setup``) only proposes
(``engine.setup.SetupProposal``); this is the one place a proposal is written, the
book server's ``apply_setup``. Everything is checked with the same rules the
account editor, the schedule editor, the payroll templates, and the loan
calculator use, and written in one transaction, so the household can undo the
whole setup in one step, and a proposal with any problem changes nothing.

An account the book already has, by full name and of the same type, is used as it
is: setting a book up again adds only what is missing. One of another type, or an
opening balance for one, is refused, since either would change what the book says.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from ..db.sqlite import DbSQLite
from ..engine import loans
from ..engine.payroll import PayrollLine, PayrollTemplate
from ..engine.setup import SetupAccount, SetupProposal, parent_path
from ..lib.account import Account, AccountClass, AccountType, FsaFundingYear
from ..lib.commodity import Commodity
from ..lib.transaction import Transaction
from .accounts import new_account_errors
from .contracts import ServiceError, ServiceResult
from .loans import validate_loan
from .payroll import (
    CreatePaycheck,
    find_payroll_template,
    list_payroll_templates,
    paycheck_schedule_input,
    store_payroll_templates,
)
from .schedules import (
    FixedScheduleInput,
    SaveFixedSchedule,
    build_fixed_schedule,
    new_schedule_errors,
)

__all__ = ["AppliedSetup", "ApplySetup", "SETTING_PREFIX", "apply_setup"]

#: Book settings a proposal may record start with this.
SETTING_PREFIX = "household."

#: The currencies a proposal may make a new book's: ISO code, name.
CURRENCIES = {
    "USD": "US Dollar",
    "CAD": "Canadian Dollar",
    "GBP": "Pound Sterling",
    "EUR": "Euro",
    "AUD": "Australian Dollar",
    "NZD": "New Zealand Dollar",
}


@dataclass(frozen=True, slots=True)
class ApplySetup:
    proposal: SetupProposal


@dataclass(frozen=True, slots=True)
class AppliedSetup:
    """What was written: full names of the accounts added and of those already
    there, and the names of the schedules added (bills, paychecks, and loans)."""

    created: tuple[str, ...]
    existing: tuple[str, ...]
    schedules: tuple[str, ...]


class _Refused(Exception):
    def __init__(self, errors: list[ServiceError] | tuple[ServiceError, ...]) -> None:
        super().__init__("setup refused")
        self.errors = tuple(errors)


def _within(prefix: str, errors) -> list[ServiceError]:
    """``errors`` from a shared check, their fields placed under ``prefix``."""
    return [
        ServiceError(
            error.code,
            tuple(f"{prefix}.{name}" for name in error.fields) or (prefix,),
            error.details,
        )
        for error in errors
    ]


def _shape_errors(db: DbSQLite, proposal: SetupProposal) -> list[ServiceError]:
    """What the proposal gets wrong before anything is written."""
    errors: list[ServiceError] = []
    if not (proposal.accounts or proposal.schedules or proposal.loans or proposal.paychecks):
        errors.append(ServiceError("setup.empty"))
    seen: dict[str, AccountType] = {}
    for index, item in enumerate(proposal.accounts):
        where = f"accounts.{index}"
        key = item.path.casefold()
        if not item.path.strip() or any(not part.strip() for part in item.path.split(":")):
            errors.append(ServiceError("setup.account.name", (f"{where}.path",)))
            continue
        if key in {name.casefold() for name in seen}:
            errors.append(ServiceError("setup.account.duplicate", (f"{where}.path",)))
        existing = db.get_account_by_name(item.path)
        if existing is not None:
            if existing.atype is not item.kind:
                errors.append(
                    ServiceError(
                        "setup.account.kind_conflict",
                        (f"{where}.kind",),
                        (("account", item.path), ("kind", existing.atype.value.title())),
                    )
                )
            if item.opening_balance is not None:
                errors.append(
                    ServiceError("setup.account.opening_existing", (f"{where}.opening_balance",))
                )
        parent = parent_path(item.path)
        if parent and parent.casefold() not in {name.casefold() for name in seen}:
            if db.get_account_by_name(parent) is None:
                errors.append(
                    ServiceError(
                        "setup.account.parent_missing",
                        (f"{where}.path",),
                        (("account", item.path),),
                    )
                )
        if item.opening_balance is not None and item.opening_balance < 0:
            errors.append(
                ServiceError("setup.account.opening_negative", (f"{where}.opening_balance",))
            )
        if item.opening_balance is not None and item.kind.account_class not in (
            AccountClass.ASSET,
            AccountClass.LIABILITY,
        ):
            errors.append(ServiceError("setup.account.opening_kind", (f"{where}.opening_balance",)))
        if item.fsa_election is not None and (
            item.kind is not AccountType.FSA or item.fsa_start is None or item.fsa_through is None
        ):
            errors.append(ServiceError("setup.account.fsa_year", (f"{where}.fsa_election",)))
        seen[item.path] = item.kind
    if proposal.currency is not None and proposal.currency not in CURRENCIES:
        errors.append(ServiceError("setup.currency.unknown", ("currency",)))
    for index, (key, _value) in enumerate(proposal.settings):
        if not key.startswith(SETTING_PREFIX) or key == SETTING_PREFIX:
            errors.append(ServiceError("setup.setting.key", (f"settings.{index}",)))
    templates = list_payroll_templates(db)
    names: set[str] = set()
    for index, paycheck in enumerate(proposal.paychecks):
        folded = paycheck.name.strip().casefold()
        if find_payroll_template(templates, paycheck.name) is not None or folded in names:
            errors.append(ServiceError("payroll.name.duplicate", (f"paychecks.{index}.name",)))
        names.add(folded)
    return errors


def _currency(db: DbSQLite, code: str, txn) -> str | None:
    """The book's currency made ``code`` while it has no transactions; its handle."""
    found = db.get_commodity_by_mnemonic(code)
    if found is None or not found.is_currency:
        found = Commodity(mnemonic=code, fullname=CURRENCIES[code], fraction=100)
        db.add_commodity(found, txn)
    db.set_metadata("default_currency", found.handle, txn)
    return found.handle


def _add_account(
    db: DbSQLite,
    item: SetupAccount,
    where: str,
    handles: dict[str, str],
    commodity: str | None,
    txn,
) -> Account:
    parent = parent_path(item.path)
    account = Account(
        name=item.path.rpartition(":")[2].strip(),
        atype=item.kind,
        parent=(handles.get(parent.casefold()) or _handle(db, parent)) if parent else _root(db),
        commodity=commodity,
        description=item.description,
        placeholder=item.placeholder,
    )
    if item.pays_from is not None:
        account.card.pays_in_full = True
        account.card.payment_account = _reference(db, handles, item.pays_from, f"{where}.pays_from")
    if item.secured_by is not None:
        account.liability.linked_asset = _reference(
            db, handles, item.secured_by, f"{where}.secured_by"
        )
    if item.fsa_election is not None:
        assert item.fsa_start is not None and item.fsa_through is not None
        try:
            year = FsaFundingYear(item.fsa_start, item.fsa_through, item.fsa_election)
        except ValueError:
            raise _Refused(
                [ServiceError("setup.account.fsa_year", (f"{where}.fsa_election",))]
            ) from None
        account.fsa.years = [year]
    errors = new_account_errors(db, account)
    if errors:
        raise _Refused(_within(where, errors))
    db.add_account(account, txn)
    return account


def _root(db: DbSQLite) -> str | None:
    root = db.root_account()
    return root.handle if root is not None else None


def _handle(db: DbSQLite, path: str) -> str | None:
    found = db.get_account_by_name(path)
    return found.handle if found is not None else None


def _reference(db: DbSQLite, handles: dict[str, str], path: str, where: str) -> str:
    """The handle of the account ``path`` names: one just added, or one the book had."""
    handle = handles.get(path.casefold()) or _handle(db, path)
    if handle is None:
        raise _Refused([ServiceError("setup.account.unknown", (where,), (("account", path),))])
    return handle


def _opening_balance(db: DbSQLite, account: Account, item: SetupAccount, when: date, txn) -> None:
    equity = loans.opening_balances_account(db, txn)
    if equity is None or item.opening_balance is None or not item.opening_balance:
        return
    holds = account.account_class is AccountClass.ASSET
    db.add_transaction(
        Transaction.simple(
            post_date=when,
            description=f"{account.name} opening balance",
            debit_account=account.handle if holds else equity,
            credit_account=equity if holds else account.handle,
            amount=item.opening_balance,
            currency=account.commodity,
        ),
        txn,
    )


def apply_setup(db: DbSQLite, request: ApplySetup) -> ServiceResult[AppliedSetup]:
    """Check ``request.proposal`` against the book and write all of it, or nothing."""
    proposal = request.proposal
    errors = _shape_errors(db, proposal)
    if errors:
        return ServiceResult.failure(*errors)
    created: list[str] = []
    existing: list[str] = []
    schedules: list[str] = []
    try:
        with db.transaction(f"Set up {proposal.title}") as txn:
            commodity = None
            if proposal.currency is not None and next(db.iter_transactions(), None) is None:
                commodity = _currency(db, proposal.currency, txn)
            handles: dict[str, str] = {}
            for index, item in enumerate(proposal.accounts):
                found = db.get_account_by_name(item.path)
                if found is not None:
                    handles[item.path.casefold()] = found.handle
                    existing.append(item.path)
                    continue
                account = _add_account(db, item, f"accounts.{index}", handles, commodity, txn)
                handles[item.path.casefold()] = account.handle
                created.append(item.path)
                _opening_balance(db, account, item, proposal.opening_date, txn)

            templates = list_payroll_templates(db)
            for index, paycheck in enumerate(proposal.paychecks):
                where = f"paychecks.{index}"
                template = PayrollTemplate(
                    name=paycheck.name.strip(),
                    income_account=_reference(
                        db, handles, paycheck.income_account, f"{where}.income_account"
                    ),
                    deposit_account=_reference(
                        db, handles, paycheck.deposit_account, f"{where}.deposit_account"
                    ),
                    gross=paycheck.gross,
                    lines=tuple(
                        PayrollLine(
                            account=_reference(
                                db, handles, line.account, f"{where}.lines.{number}.account"
                            ),
                            amount=line.amount,
                            percent=line.percent,
                            memo=line.memo,
                        )
                        for number, line in enumerate(paycheck.lines)
                    ),
                )
                definition = paycheck_schedule_input(
                    db,
                    template,
                    CreatePaycheck(template.name, template.name, paycheck.recurrence),
                )
                if definition.value is None:
                    raise _Refused(_within(where, definition.errors))
                templates.append(template)
                _add_schedule(db, definition.value, where, txn)
                schedules.append(template.name)
            if proposal.paychecks:
                store_payroll_templates(db, templates, txn)

            for index, bill in enumerate(proposal.schedules):
                where = f"schedules.{index}"
                bill_input = FixedScheduleInput(
                    name=bill.name,
                    recurrence=bill.recurrence,
                    category=_reference(db, handles, bill.category, f"{where}.category"),
                    funding=_reference(db, handles, bill.funding, f"{where}.funding"),
                    amount=bill.amount,
                    placeholder=bill.estimate,
                )
                _add_schedule(db, bill_input, where, txn)
                schedules.append(bill.name)

            for index, loan in enumerate(proposal.loans):
                where = f"loans.{index}"
                terms = loans.LoanTerms(
                    name=loan.name.strip(),
                    principal=loan.principal,
                    annual_rate=loan.annual_rate,
                    years=loan.years,
                    start=loan.start,
                    liability=_reference(db, handles, loan.liability, f"{where}.liability"),
                    interest_account=_reference(
                        db, handles, loan.interest_account, f"{where}.interest_account"
                    ),
                    payment_account=_reference(
                        db, handles, loan.payment_account, f"{where}.payment_account"
                    ),
                    escrow=loan.escrow,
                    escrow_account=(
                        _reference(db, handles, loan.escrow_account, f"{where}.escrow_account")
                        if loan.escrow_account is not None
                        else None
                    ),
                )
                problems = validate_loan(db, terms)
                if problems:
                    raise _Refused(_within(where, problems))
                loans.record_loan(db, terms, txn, opening_balance=True)
                schedules.append(terms.name)

            for key, value in proposal.settings:
                db.set_metadata(key, value, txn)
    except _Refused as refused:
        return ServiceResult.failure(*refused.errors)
    return ServiceResult.success(AppliedSetup(tuple(created), tuple(existing), tuple(schedules)))


def _add_schedule(db: DbSQLite, definition: FixedScheduleInput, where: str, txn) -> None:
    built = build_fixed_schedule(db, SaveFixedSchedule(definition))
    if built.value is None:
        raise _Refused(_within(where, built.errors))
    candidate = built.value
    problems = new_schedule_errors(db, candidate)
    if problems:
        raise _Refused(_within(where, problems))
    db.add_scheduled(candidate, txn)
