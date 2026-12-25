"""Typed transaction construction and atomic persistence."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date

from ..db.base import DbTxn
from ..db.sqlite import DbSQLite
from ..engine import fsa_claims, investment
from ..engine.currency import reporting_currency_handle
from ..engine.receivables import ReceivableError
from ..lib.amount import Amount
from ..lib.commodity import DEFAULT_CURRENCY, DEFAULT_CURRENCY_HANDLE, Commodity
from ..lib.money import Money
from ..lib.transaction import (
    InvestmentActivityKind,
    PlanningFlowKind,
    ReconcileState,
    Split,
    Transaction,
    fitting_allocations,
)
from .contracts import ServiceError, ServiceResult
from .receivables import is_owned_posting, sync_linked_receivables


@dataclass(frozen=True, slots=True)
class TransactionSplitInput:
    """One ledger leg with distinct value and account-commodity quantity."""

    account: str
    value: Amount
    quantity: Amount | None = None
    handle: str | None = None
    memo: str = ""
    planning_flow: PlanningFlowKind | None = None
    investment_activity: InvestmentActivityKind | None = None


@dataclass(frozen=True, slots=True)
class TransactionInput:
    """Presentation-neutral editable fields for one ledger transaction."""

    post_date: date
    description: str
    splits: tuple[TransactionSplitInput, ...]
    num: str = ""
    notes: str = ""
    currency: str | None = None
    investment_activity: InvestmentActivityKind | None = None
    #: The tags to record; ``None`` keeps the stored tags, so editors that do
    #: not show tags never drop them.
    tags: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class ClaimAttachment:
    """Optional claim link committed with a newly posted transaction."""

    claim: str
    role: str
    funding_year_start: date | None = None


@dataclass(frozen=True, slots=True)
class SaveTransaction:
    definition: TransactionInput
    existing_handle: str | None = None
    claim_attachment: ClaimAttachment | None = None
    source: Transaction | None = None


@dataclass(frozen=True, slots=True)
class DeleteTransaction:
    handle: str


@dataclass(frozen=True, slots=True)
class SavedTransaction:
    handle: str
    post_date: date
    description: str


def transaction_currency(db: DbSQLite, preferred: str | None = None) -> str:
    """Resolve a transaction-currency handle, including legacy empty books."""
    if preferred is not None:
        return preferred
    return reporting_currency_handle(db)


def _with_moved_shares(
    db: DbSQLite, definition: TransactionInput, existing: Transaction | None, currency: str
) -> TransactionInput:
    """``definition`` with the shares of a move between two accounts of one security.

    What leaves one account arrives in the other, so a two-split entry between them
    needs its shares given once. A stored split whose value and whose other side are
    unchanged keeps its own quantity. Two different securities are never inferred.
    """
    if len(definition.splits) != 2:
        return definition
    stored = {split.handle: split for split in existing.splits} if existing else {}
    splits = list(definition.splits)
    for index, item in enumerate(definition.splits):
        other = definition.splits[1 - index]
        if item.quantity is not None or other.quantity is None:
            continue
        account = db.get_account(item.account)
        commodity = account.commodity if account is not None else None
        if commodity is None or commodity == currency or other.quantity.commodity != commodity:
            continue
        mine, theirs = stored.get(item.handle or ""), stored.get(other.handle or "")
        if (
            mine is not None
            and theirs is not None
            and (mine.account, mine.value) == (item.account, item.value.value)
            and (theirs.account, theirs.quantity) == (other.account, other.quantity.value)
        ):
            continue
        splits[index] = replace(item, quantity=Amount(-other.quantity.value, commodity))
    return replace(definition, splits=tuple(splits))


def build_transaction(
    db: DbSQLite,
    request: SaveTransaction,
) -> ServiceResult[Transaction]:
    """Build and validate a candidate without changing the book."""
    if request.source is not None and request.existing_handle != request.source.handle:
        return ServiceResult.failure(ServiceError("transaction.source.mismatch", ("handle",)))
    existing = request.source
    if existing is None and request.existing_handle is not None:
        existing = db.get_transaction(request.existing_handle)
    if request.existing_handle is not None and existing is None:
        return ServiceResult.failure(ServiceError("transaction.not_found", ("handle",)))

    definition = request.definition
    errors: list[ServiceError] = []
    if not definition.description.strip():
        errors.append(ServiceError("transaction.description.required", ("description",)))
    if len(definition.splits) < 2:
        errors.append(ServiceError("transaction.splits.too_few", ("splits",)))
    if len({split.account for split in definition.splits}) < 2:
        errors.append(ServiceError("transaction.accounts.same", ("splits",)))
    tags: list[str] | None = None
    if definition.tags is not None:
        from .attachments import normalize_tags

        normalized = normalize_tags(db, definition.tags)
        if isinstance(normalized, ServiceError):
            errors.append(normalized)
        else:
            tags = normalized

    preferred_currency = definition.currency or (
        existing.currency if existing is not None else None
    )
    currency = transaction_currency(db, preferred_currency)
    currency_commodity = db.get_commodity(currency)
    if currency_commodity is None and currency != DEFAULT_CURRENCY_HANDLE:
        errors.append(ServiceError("transaction.currency.not_found", ("currency",)))
    elif currency_commodity is not None and not currency_commodity.is_currency:
        errors.append(ServiceError("transaction.currency.invalid", ("currency",)))

    definition = _with_moved_shares(db, definition, existing, currency)
    source_splits = {split.handle: split for split in existing.splits} if existing else {}
    seen_handles: set[str] = set()
    candidate_splits: list[Split] = []
    for index, item in enumerate(definition.splits):
        path = f"splits.{index}"
        account = db.get_account(item.account)
        if account is None:
            errors.append(ServiceError("transaction.account.not_found", (f"{path}.account",)))
        if item.value.commodity != currency:
            errors.append(ServiceError("transaction.value.commodity", (f"{path}.value",)))
        account_commodity = account.commodity if account is not None else None
        quantity_commodity = account_commodity or currency
        if item.quantity is not None and item.quantity.commodity != quantity_commodity:
            errors.append(ServiceError("transaction.quantity.commodity", (f"{path}.quantity",)))
        source = source_splits.get(item.handle or "")
        if item.handle is not None:
            if item.handle in seen_handles:
                errors.append(ServiceError("transaction.split.duplicate", (f"{path}.handle",)))
            seen_handles.add(item.handle)
            if existing is not None and source is None:
                errors.append(ServiceError("transaction.split.not_found", (f"{path}.handle",)))
        if (
            account_commodity is not None
            and account_commodity != currency
            and item.quantity is None
            and (source is None or source.account != item.account)
        ):
            errors.append(ServiceError("transaction.quantity.required", (f"{path}.quantity",)))

        same_commodity = account_commodity is None or account_commodity == currency
        value_changed = (
            source is not None
            and source.account == item.account
            and item.quantity is None
            and source.value != item.value.value
        )
        if value_changed and not same_commodity:
            # A foreign-commodity split cannot guess its new quantity (#166).
            errors.append(ServiceError("transaction.quantity.conversion", (f"{path}.quantity",)))

        if source is not None:
            split = Split.from_dict(source.serialize())
            if split.account != item.account or (value_changed and same_commodity):
                # In the transaction currency a new value is also the new quantity,
                # which also repairs a quantity an earlier edit left behind (#166).
                split.quantity = (
                    item.quantity.value if item.quantity is not None else item.value.value
                )
        else:
            quantity = item.quantity.value if item.quantity is not None else item.value.value
            split = Split(item.account, item.value.value, quantity=quantity, handle=item.handle)
        split.account = item.account
        split.value = item.value.value
        split.plan_allocations = fitting_allocations(split.plan_allocations, split.value)
        if item.quantity is not None:
            split.quantity = item.quantity.value
        split.memo = item.memo.strip()
        split.planning_flow = item.planning_flow
        split.investment_activity = item.investment_activity
        default_activity = definition.investment_activity
        if split.investment_activity is None and default_activity is not None:
            direction = default_activity.direction
            if (direction >= 0 and item.value.value > 0) or (
                direction <= 0 and item.value.value < 0
            ):
                split.investment_activity = default_activity
        candidate_splits.append(split)

    values_share_currency = all(item.value.commodity == currency for item in definition.splits)
    if values_share_currency and sum(
        (item.value for item in definition.splits), Amount(Money(0), currency)
    ):
        errors.append(ServiceError("transaction.unbalanced", ("splits",)))
    if errors:
        return ServiceResult.failure(*errors)

    if existing is not None:
        candidate = Transaction.from_dict(existing.serialize())
    else:
        candidate = Transaction()
    candidate.post_date = definition.post_date
    candidate.description = definition.description.strip()
    candidate.num = definition.num.strip()
    candidate.notes = definition.notes.strip()
    candidate.currency = currency
    candidate.splits = candidate_splits
    if tags is not None:
        candidate.tags = tags

    if investment.activity_problems(db, candidate.splits):
        return ServiceResult.failure(ServiceError("transaction.investment.invalid", ("splits",)))
    return ServiceResult.success(candidate)


def ensure_currency(db: DbSQLite, transaction: Transaction, txn: DbTxn) -> None:
    """Store the default currency when ``transaction`` is the first to name it."""
    if (
        transaction.currency == DEFAULT_CURRENCY_HANDLE
        and db.get_commodity(DEFAULT_CURRENCY_HANDLE) is None
    ):
        db.add_commodity(Commodity.from_dict(DEFAULT_CURRENCY.serialize()), txn)
        db.set_metadata("default_currency", DEFAULT_CURRENCY_HANDLE, txn)


def save_transaction(
    db: DbSQLite,
    request: SaveTransaction,
) -> ServiceResult[SavedTransaction]:
    """Validate and persist a transaction, plus an optional claim link, atomically."""
    if request.existing_handle is not None and db.get_transaction(request.existing_handle) is None:
        return ServiceResult.failure(ServiceError("transaction.not_found", ("handle",)))
    if request.existing_handle is not None and is_owned_posting(db, request.existing_handle):
        return ServiceResult.failure(ServiceError("transaction.receivable_posting", ("handle",)))
    built = build_transaction(db, request)
    if built.value is None:
        return ServiceResult.failure(*built.errors)
    candidate = built.value
    action = "Edit" if request.existing_handle is not None else "Add"

    class ClaimNotFound(Exception):
        pass

    class ClaimInvalid(Exception):
        pass

    try:
        with db.transaction(f"{action} {candidate.description}") as txn:
            ensure_currency(db, candidate, txn)
            if request.existing_handle is None:
                db.add_transaction(candidate, txn)
            else:
                db.commit_transaction(candidate, txn)
            attachment = request.claim_attachment
            if attachment is not None:
                try:
                    fsa_claims.attach_transaction_to_claim(
                        db,
                        attachment.claim,
                        candidate.handle,
                        role=attachment.role,
                        funding_year_start=attachment.funding_year_start,
                        txn=txn,
                    )
                except KeyError as exc:
                    raise ClaimNotFound from exc
                except ValueError as exc:
                    raise ClaimInvalid from exc
            if request.existing_handle is not None:
                sync_linked_receivables(db, candidate.handle, txn)
    except ReceivableError as exc:
        return ServiceResult.failure(ServiceError(exc.code, exc.fields))
    except ClaimNotFound:
        return ServiceResult.failure(ServiceError("transaction.claim.not_found", ("claim",)))
    except ClaimInvalid:
        return ServiceResult.failure(ServiceError("transaction.claim.invalid", ("claim",)))
    return ServiceResult.success(
        SavedTransaction(candidate.handle, candidate.post_date, candidate.description)
    )


def delete_transaction(db: DbSQLite, request: DeleteTransaction) -> ServiceResult[SavedTransaction]:
    """Delete one persisted transaction through the shared mutation boundary."""
    existing = db.get_transaction(request.handle)
    if existing is None:
        return ServiceResult.failure(ServiceError("transaction.not_found", ("handle",)))
    if is_owned_posting(db, existing.handle):
        return ServiceResult.failure(ServiceError("transaction.receivable_posting", ("handle",)))
    with db.transaction(f"Delete {existing.description}") as txn:
        db.remove_transaction(existing.handle, txn)
    return ServiceResult.success(
        SavedTransaction(existing.handle, existing.post_date, existing.description)
    )


def reconciled_changes(
    before: Transaction, splits: Iterable[TransactionSplitInput]
) -> tuple[str, ...]:
    """The accounts of ``before``'s reconciled splits that ``splits`` would change
    (its account, value, or quantity) or drop, so an editor asks first (#403)."""
    given = {split.handle: split for split in splits if split.handle is not None}
    changed = []
    for split in before.splits:
        if split.reconcile is not ReconcileState.RECONCILED:
            continue
        after = given.get(split.handle)
        same = (
            after is not None
            and after.account == split.account
            and after.value.value == split.value
            and (after.quantity is None or after.quantity.value == split.quantity)
        )
        if not same:
            changed.append(split.account)
    return tuple(changed)
