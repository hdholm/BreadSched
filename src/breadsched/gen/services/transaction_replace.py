"""Find and replace across transactions: preview every change, then write those chosen (#512).

The transactions (and, for a memo or an account, the splits) are those the shared
transaction query finds. A preview lists each change with its text before and after,
and says why one cannot be made; nothing is written. ``replace_transactions`` works
the preview out again, refuses a choice whose text has changed since or that cannot
be made, and writes the rest as one change with one Undo: all of them or none.

Each candidate goes through ``transactions.build_transaction``, so a replacement obeys
the rules of an edit in a register. Moving splits to another account keeps their
amounts and shares, so it is refused between accounts holding different commodities,
and for a reconciled split, whose statement it would contradict.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date

from ..db.sqlite import DbSQLite
from ..engine.receivables import ReceivableError
from ..engine.split_links import owned_postings
from ..engine.transaction_query import QueryRow, TransactionQuery, run_query
from ..lib import Transaction
from ..lib.amount import Amount
from ..lib.money import Money
from ..lib.transaction import ReconcileState, Split
from .attachments import normalize_tags
from .contracts import ServiceError, ServiceResult
from .receivables import sync_linked_receivables
from .transaction_search import query_errors
from .transactions import (
    SaveTransaction,
    TransactionInput,
    TransactionSplitInput,
    build_transaction,
    ensure_currency,
    transaction_currency,
)

__all__ = [
    "REPLACE_FIELDS",
    "ReplaceChange",
    "ReplaceChoice",
    "ReplacePreview",
    "ReplaceRequest",
    "ReplaceTransactions",
    "ReplacedTransactions",
    "preview_replacements",
    "replace_transactions",
]

#: What can be replaced. Description, notes, and tags belong to a transaction; a memo
#: and an account to one split of it.
REPLACE_FIELDS = ("description", "notes", "memo", "tag", "account")


@dataclass(frozen=True, slots=True)
class ReplaceRequest:
    """What to replace, in the transactions ``query`` finds.

    ``find`` and ``replacement`` are text, a tag's name, or an account's handle. A
    blank ``find`` is allowed for a whole text field (every one found is set) and for
    a tag (it is added); a blank ``replacement`` removes the text or the tag.
    """

    query: TransactionQuery
    field: str
    find: str = ""
    replacement: str = ""
    match_case: bool = False
    #: Replace all of a field that contains ``find``, not only the text found.
    whole: bool = False


@dataclass(frozen=True, slots=True)
class ReplaceChange:
    """One field of one transaction or split, before and after, as shown."""

    transaction: str
    #: The split changed; blank for a field of the whole transaction.
    split: str
    date: date
    description: str
    account_name: str
    amount: Money
    currency: str
    before: str
    after: str
    #: Why this change cannot be made, as a service error code; None when it can.
    problem: str | None = None


@dataclass(frozen=True, slots=True)
class ReplacePreview:
    changes: tuple[ReplaceChange, ...] = ()


@dataclass(frozen=True, slots=True)
class ReplaceChoice:
    """A previewed change to make, with the text it was shown to replace."""

    transaction: str
    split: str
    before: str


@dataclass(frozen=True, slots=True)
class ReplaceTransactions:
    request: ReplaceRequest
    choices: tuple[ReplaceChoice, ...]


@dataclass(frozen=True, slots=True)
class ReplacedTransactions:
    changes: int
    transactions: int


@dataclass(frozen=True, slots=True)
class _Edit:
    """A change as made to a stored transaction."""

    row: QueryRow
    split: str
    before: str
    after: str
    #: What is stored: the new text, the new account's handle, or the new tags.
    value: str | tuple[str, ...]


def _errors(db: DbSQLite, request: ReplaceRequest) -> list[ServiceError]:
    found = query_errors(db, request.query)
    if request.field not in REPLACE_FIELDS:
        return [*found, ServiceError("replace.field.invalid", ("field",))]
    if request.field == "account":
        if db.get_account(request.find) is None:
            found.append(ServiceError("replace.account.find", ("find",)))
        target = db.get_account(request.replacement)
        if target is None or target.is_root or target.placeholder:
            found.append(ServiceError("replace.account.replacement", ("replacement",)))
        if request.find == request.replacement:
            found.append(ServiceError("replace.account.same", ("replacement",)))
    elif request.field == "tag":
        if not request.find.strip() and not request.replacement.strip():
            found.append(ServiceError("replace.find.required", ("find",)))
        if request.replacement.strip():
            tags = normalize_tags(db, [request.replacement])
            if isinstance(tags, ServiceError):
                found.append(tags)
    elif not request.find and not request.whole:
        found.append(ServiceError("replace.find.required", ("find",)))
    return found


def _replacer(request: ReplaceRequest) -> Callable[[str], str]:
    """The new text of a field; the same text when it is not to change."""
    pattern = re.compile(re.escape(request.find), 0 if request.match_case else re.IGNORECASE)
    new = request.replacement

    def replaced(text: str) -> str:
        if not pattern.search(text):
            return text
        return (new if request.whole else pattern.sub(lambda _match: new, text)).strip()

    return replaced


def _tag_replacer(
    db: DbSQLite, request: ReplaceRequest
) -> Callable[[Iterable[str]], tuple[str, ...]]:
    # Read once: a tag is respelled as the book already spells it, from every tag used.
    named = normalize_tags(db, [request.replacement]) if request.replacement.strip() else []
    assert not isinstance(named, ServiceError)
    find = request.find.strip()

    def same(tag: str) -> bool:
        return tag == find if request.match_case else tag.casefold() == find.casefold()

    def renamed(tags: Iterable[str]) -> tuple[str, ...]:
        held = tuple(tags)
        if find and not any(same(tag) for tag in held):
            return held
        changed: list[str] = []
        for tag in held:
            changed.extend(named if find and same(tag) else [tag])
        if not find:
            changed.extend(named)
        kept: dict[str, str] = {}
        for tag in changed:
            kept.setdefault(tag.casefold(), tag)
        return tuple(kept.values())

    return renamed


def _edits(db: DbSQLite, request: ReplaceRequest) -> list[_Edit]:
    # Grouping by tag repeats a split under each tag; a change is listed once.
    rows = run_query(db, replace(request.query, group_by="none", subtotals=())).rows
    if request.field == "account":
        target = db.get_account(request.replacement)
        assert target is not None
        name = db.full_name(target)
        return [
            _Edit(row, row.split.handle, row.account_name, name, target.handle)
            for row in rows
            if row.split.account == request.find
        ]
    found: list[_Edit] = []
    if request.field == "memo":
        text = _replacer(request)
        for row in rows:
            after = text(row.split.memo)
            if after != row.split.memo:
                found.append(_Edit(row, row.split.handle, row.split.memo, after, after))
        return found
    first: dict[str, QueryRow] = {}
    for row in rows:
        first.setdefault(row.transaction.handle, row)
    if request.field == "tag":
        renamed = _tag_replacer(db, request)
        for row in first.values():
            held = tuple(row.transaction.tags)
            tags = renamed(held)
            if tags != held:
                found.append(_Edit(row, "", ", ".join(held), ", ".join(tags), tags))
        return found
    text = _replacer(request)
    for row in first.values():
        before = getattr(row.transaction, request.field) or ""
        after = text(before)
        if after != before:
            found.append(_Edit(row, "", before, after, after))
    return found


def _split_input(
    db: DbSQLite, split: Split, currency: str, *, account: str, memo: str
) -> TransactionSplitInput:
    """``split`` with another account or memo, its value and quantity exactly kept."""
    holder = db.get_account(account)
    commodity = (holder.commodity if holder is not None else None) or currency
    return TransactionSplitInput(
        account,
        Amount(split.value, currency),
        handle=split.handle,
        memo=memo,
        planning_flow=split.planning_flow,
        investment_activity=split.investment_activity,
        quantity=Amount(split.quantity, commodity),
    )


def _candidate(
    db: DbSQLite, field: str, transaction: Transaction, edits: Iterable[_Edit]
) -> ServiceResult[Transaction]:
    """``transaction`` with ``edits`` made, checked as an editor's save is."""
    values = {edit.split: edit.value for edit in edits}
    currency = transaction_currency(db, transaction.currency)

    def text(name: str, current: str, split: str = "") -> str:
        value = values.get(split) if field == name else None
        return value if isinstance(value, str) else current

    built = build_transaction(
        db,
        SaveTransaction(
            TransactionInput(
                post_date=transaction.post_date,
                description=text("description", transaction.description),
                num=transaction.num,
                notes=text("notes", transaction.notes or ""),
                currency=currency,
                splits=tuple(
                    _split_input(
                        db,
                        split,
                        currency,
                        account=text("account", split.account, split.handle),
                        memo=text("memo", split.memo, split.handle),
                    )
                    for split in transaction.splits
                ),
            ),
            existing_handle=transaction.handle,
            source=transaction,
        ),
    )
    tags = values.get("")
    if field == "tag" and built.value is not None and isinstance(tags, tuple):
        built.value.tags = list(tags)
    return built


def _problem(
    db: DbSQLite, request: ReplaceRequest, edit: _Edit, owned: frozenset[str]
) -> str | None:
    transaction, split = edit.row.transaction, edit.row.split
    if transaction.handle in owned:
        return "transaction.receivable_posting"
    if request.field == "account":
        if split.reconcile not in (ReconcileState.NOT_RECONCILED, ReconcileState.CLEARED):
            return "replace.split.reconciled"
        currency = transaction_currency(db, transaction.currency)
        old, new = (db.get_account(handle) for handle in (request.find, request.replacement))
        assert old is not None and new is not None
        if (old.commodity or currency) != (new.commodity or currency):
            return "replace.split.commodity"
    built = _candidate(db, request.field, transaction, [edit])
    return built.errors[0].code if built.value is None else None


def _preview(db: DbSQLite, request: ReplaceRequest) -> list[tuple[_Edit, ReplaceChange]]:
    owned = frozenset(owned_postings(db))
    return [
        (
            edit,
            ReplaceChange(
                transaction=edit.row.transaction.handle,
                split=edit.split,
                date=edit.row.transaction.post_date,
                description=edit.row.transaction.description,
                account_name=edit.row.account_name,
                amount=edit.row.value,
                currency=edit.row.currency,
                before=edit.before,
                after=edit.after,
                problem=_problem(db, request, edit, owned),
            ),
        )
        for edit in _edits(db, request)
    ]


def preview_replacements(db: DbSQLite, request: ReplaceRequest) -> ServiceResult[ReplacePreview]:
    """Every change ``request`` would make, in the search's order; never writes."""
    errors = _errors(db, request)
    if errors:
        return ServiceResult.failure(*errors)
    return ServiceResult.success(
        ReplacePreview(tuple(change for _edit, change in _preview(db, request)))
    )


def replace_transactions(
    db: DbSQLite, request: ReplaceTransactions
) -> ServiceResult[ReplacedTransactions]:
    """Make the chosen changes as one write, or none of them."""
    errors = _errors(db, request.request)
    if errors:
        return ServiceResult.failure(*errors)
    if not request.choices:
        return ServiceResult.failure(ServiceError("replace.choices.required", ("choices",)))
    offered = {
        (change.transaction, change.split): (edit, change)
        for edit, change in _preview(db, request.request)
    }
    edits: dict[str, dict[str, _Edit]] = {}
    for choice in request.choices:
        found = offered.get((choice.transaction, choice.split))
        if found is None or found[1].before != choice.before:
            return ServiceResult.failure(ServiceError("replace.changed", ("choices",)))
        edit, change = found
        if change.problem is not None:
            return ServiceResult.failure(ServiceError(change.problem, ("choices",)))
        edits.setdefault(choice.transaction, {})[choice.split] = edit
    candidates: list[Transaction] = []
    for chosen in edits.values():
        stored = next(iter(chosen.values())).row.transaction
        built = _candidate(db, request.request.field, stored, chosen.values())
        if built.value is None:
            return ServiceResult.failure(*built.errors)
        candidates.append(built.value)
    try:
        with db.transaction(f"Replace in {len(candidates)} transaction(s)") as txn:
            for candidate in candidates:
                ensure_currency(db, candidate, txn)
                db.commit_transaction(candidate, txn)
                sync_linked_receivables(db, candidate.handle, txn)
    except ReceivableError as exc:
        return ServiceResult.failure(ServiceError(exc.code, exc.fields))
    return ServiceResult.success(
        ReplacedTransactions(sum(len(chosen) for chosen in edits.values()), len(candidates))
    )
