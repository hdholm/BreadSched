"""Typed statement-reconciliation contracts: the workflow's read and its writes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from ..db.sqlite import DbSQLite
from ..engine import reconciliation
from ..lib.amount import Amount
from ..lib.money import Money
from ..lib.reconciliation import Reconciliation
from ..lib.transaction import ReconcileState
from .claims import claim_link_proposals
from .contracts import ServiceError, ServiceResult
from .receivables import reimbursement_proposals
from .transactions import (
    SavedTransaction,
    SaveTransaction,
    TransactionInput,
    TransactionSplitInput,
    build_transaction,
    transaction_currency,
)


@dataclass(frozen=True, slots=True)
class StartReconciliation:
    account: str
    statement_date: date
    ending_balance: Money


@dataclass(frozen=True, slots=True)
class UpdateReconciliation:
    handle: str
    selected_splits: tuple[str, ...] | None = None
    ending_balance: Money | None = None


@dataclass(frozen=True, slots=True)
class ReconciliationAction:
    handle: str


def _result[T](call: Callable[[], T]) -> ServiceResult[T]:
    try:
        return ServiceResult.success(call())
    except reconciliation.ReconciliationError as exc:
        return ServiceResult.failure(ServiceError(exc.code, exc.fields))
    except KeyError:
        return ServiceResult.failure(ServiceError("reconciliation.not_found", ("handle",)))


def start_reconciliation(
    db: DbSQLite,
    request: StartReconciliation,
) -> ServiceResult[reconciliation.ReconciliationSummary]:
    """Start a statement session and return its calculated initial state."""
    if db.get_account(request.account) is None:
        return ServiceResult.failure(ServiceError("reconciliation.account.not_found", ("account",)))

    def start() -> reconciliation.ReconciliationSummary:
        session = reconciliation.start(
            db,
            request.account,
            request.statement_date,
            request.ending_balance,
        )
        return reconciliation.summary(db, session)

    return _result(start)


def update_reconciliation(
    db: DbSQLite,
    request: UpdateReconciliation,
) -> ServiceResult[reconciliation.ReconciliationSummary]:
    """Replace selected splits and/or the exact ending balance atomically."""
    return _result(
        lambda: reconciliation.update(
            db,
            request.handle,
            split_handles=(
                list(request.selected_splits) if request.selected_splits is not None else None
            ),
            ending_balance=request.ending_balance,
        )
    )


def complete_reconciliation(
    db: DbSQLite,
    request: ReconciliationAction,
) -> ServiceResult[Reconciliation]:
    return _result(lambda: reconciliation.complete(db, request.handle))


def cancel_reconciliation(
    db: DbSQLite,
    request: ReconciliationAction,
) -> ServiceResult[Reconciliation]:
    return _result(lambda: reconciliation.cancel(db, request.handle))


def reopen_reconciliation(
    db: DbSQLite,
    request: ReconciliationAction,
) -> ServiceResult[Reconciliation]:
    return _result(lambda: reconciliation.reopen(db, request.handle))


@dataclass(frozen=True, slots=True)
class ToggleCleared:
    transaction: str
    split: str


def toggle_cleared(db: DbSQLite, request: ToggleCleared) -> ServiceResult[ReconcileState]:
    """Cycle one split between not cleared and cleared; reconciled entries refuse."""
    if db.get_transaction(request.transaction) is None:
        return ServiceResult.failure(ServiceError("transaction.not_found", ("transaction",)))
    return _result(lambda: reconciliation.toggle_cleared(db, request.transaction, request.split))


@dataclass(frozen=True, slots=True)
class ReconciliationView:
    """One account's statement workflow: the open session and the history."""

    account: str
    account_name: str
    #: The open session's calculated state, or None when none is open.
    current: reconciliation.ReconciliationSummary | None
    #: Every session for the account, newest first.
    history: tuple[Reconciliation, ...]
    #: Waiting proposals a deposit or an FSA statement line on this account may answer.
    reimbursement_proposals: int
    claim_link_proposals: int
    #: The statement date a new reconciliation proposes (#403).
    default_statement_date: date | None = None
    #: Charges and credits added to recent statements, offered again without
    #: amounts: (description, other account, its full name), most recent first.
    remembered_lines: tuple[tuple[str, str, str], ...] = ()
    #: What the statement counts in: the account commodity's symbol (empty for
    #: the book's own currency) and its decimal places, as a fund's shares.
    unit: str = ""
    places: int = 2


def reconciliation_view(
    db: DbSQLite, account: str, today: date | None = None
) -> ServiceResult[ReconciliationView]:
    found = db.get_account(account)
    if found is None:
        return ServiceResult.failure(ServiceError("reconciliation.account.not_found", ("account",)))
    current = reconciliation.open_for_account(db, account)
    return ServiceResult.success(
        ReconciliationView(
            account,
            db.full_name(found),
            reconciliation.summary(db, current) if current is not None else None,
            tuple(reversed(list(db.iter_reconciliations(account)))),
            len(reimbursement_proposals(db, account=account).value or ()),
            len(claim_link_proposals(db, account=account).value or ()),
            reconciliation.default_statement_date(db, account, today or date.today()),
            _remembered(db, account),
            *reconciliation.statement_unit(db, account),
        )
    )


def _remembered(db: DbSQLite, account: str) -> tuple[tuple[str, str, str], ...]:
    """The account's remembered statement lines, each with its other account's name."""
    return tuple(
        (description, other, db.full_name(other))
        for description, other in reconciliation.remembered_lines(db, account)
    )


@dataclass(frozen=True, slots=True)
class ForgetStatementLine:
    """A charge or credit no longer offered on the account's statements: the line
    taken off the start page with its minus button (#492). No line for
    ``other_account`` is offered, whatever its description (#505); ``description``
    only names the change for Undo."""

    account: str
    description: str
    other_account: str


def forget_statement_line(
    db: DbSQLite, request: ForgetStatementLine
) -> ServiceResult[tuple[tuple[str, str, str], ...]]:
    """Stop offering a statement line for the other account; returns the lines
    still remembered.

    An account with no line remembered (already forgotten, say in another window,
    or never added) changes nothing and is not an error.
    """
    if db.get_account(request.account) is None:
        return ServiceResult.failure(ServiceError("reconciliation.account.not_found", ("account",)))
    other = request.other_account
    if any(item[1] == other for item in reconciliation.remembered_lines(db, request.account)):
        name = request.description.strip() or "a statement line"
        with db.transaction(f"Forget {name}") as txn:
            reconciliation.forget_line(db, request.account, other, txn)
    return ServiceResult.success(_remembered(db, request.account))


def reconciled_balance(db: DbSQLite, account: str, through: date) -> ServiceResult[Money]:
    """The account's reconciled balance on a statement date (#362)."""
    if db.get_account(account) is None:
        return ServiceResult.failure(ServiceError("reconciliation.account.not_found", ("account",)))
    return ServiceResult.success(reconciliation.reconciled_balance(db, account, through))


@dataclass(frozen=True, slots=True)
class AddStatementEntry:
    """A charge or credit found on the statement but not yet in the book (#362).

    ``amount`` is in the account's own terms: positive raises its balance, as
    interest charged raises what a card owes or interest earned raises savings.
    """

    account: str
    other_account: str
    post_date: date
    description: str
    amount: Money
    #: The whole entry, as the transaction editor gives it: any date, any splits,
    #: notes and tags. When given it is what is added, and the fields above only
    #: name the account being reconciled.
    definition: TransactionInput | None = None


def add_statement_entry(
    db: DbSQLite, request: AddStatementEntry
) -> ServiceResult[SavedTransaction]:
    """Add a statement line, such as interest, already cleared and checked.

    A quick line gives its account, date, description, and amount; the
    transaction editor gives the whole entry (``definition``), any date and any
    splits. Either way each split in the account being reconciled is marked
    cleared and, when dated within the statement, checked on it. The
    transaction, its cleared marks, and its place in the account's open
    statement are one change, so a single Undo removes the entry.
    """
    account = db.get_account(request.account)
    if account is None:
        return ServiceResult.failure(ServiceError("reconciliation.account.not_found", ("account",)))
    definition = request.definition
    if definition is None:
        if not request.amount:
            return ServiceResult.failure(ServiceError("reconciliation.entry.amount", ("amount",)))
        if reconciliation.statement_unit(db, request.account)[0]:
            # An amount alone says nothing of shares or of another currency's
            # rate: such an entry is made in full (a definition) instead.
            return ServiceResult.failure(ServiceError("reconciliation.entry.unit", ("amount",)))
        currency = transaction_currency(db)
        value = request.amount * account.sign()
        definition = TransactionInput(
            post_date=request.post_date,
            description=request.description,
            splits=(
                TransactionSplitInput(request.account, Amount(value, currency)),
                TransactionSplitInput(request.other_account, Amount(-value, currency)),
            ),
            currency=currency,
        )
    if not any(split.account == request.account for split in definition.splits):
        return ServiceResult.failure(ServiceError("reconciliation.entry.account", ("splits",)))
    built = build_transaction(db, SaveTransaction(definition))
    if built.value is None:
        return ServiceResult.failure(*built.errors)
    transaction = built.value
    own = [split for split in transaction.splits if split.account == request.account]
    for split in own:
        split.reconcile = ReconcileState.CLEARED
    others = [split.account for split in transaction.splits if split.account != request.account]
    try:
        session = reconciliation.open_for_account(db, request.account)
    except reconciliation.ReconciliationError as exc:
        return ServiceResult.failure(ServiceError(exc.code, exc.fields))
    checked = (
        session if session is not None and transaction.post_date <= session.statement_date else None
    )
    if checked is not None:
        checked.selected_splits = [*checked.selected_splits, *(split.handle for split in own)]
    with db.transaction(f"Add {transaction.description}") as txn:
        db.add_transaction(transaction, txn)
        if checked is not None:
            db.commit_reconciliation(checked, txn)
        # Offered again on the next statement, without its amount (#403).
        if others:
            reconciliation.remember_line(
                db, request.account, transaction.description, others[0], txn
            )
    return ServiceResult.success(
        SavedTransaction(transaction.handle, transaction.post_date, transaction.description)
    )
