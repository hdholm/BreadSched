"""Find transactions as one typed result every interface reads alike (#382, #358).

``engine.transaction_query`` finds the splits; this service checks the query,
refusing one that cannot run with stable codes, and returns the rows flattened to
what is shown (dates, names, amounts, and currencies), so the book server can carry
the result to the browser, the command line, and the desktop unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from ..db.sqlite import DbSQLite
from ..engine.transaction_query import (
    DIRECTIONS,
    GROUPINGS,
    SORTS,
    QueryRow,
    TransactionQuery,
    run_query,
)
from ..lib import Money
from .contracts import ServiceError, ServiceResult

__all__ = [
    "FindResult",
    "FoundEntry",
    "FoundGroup",
    "FoundLeg",
    "FoundSplit",
    "find_transactions",
    "query_errors",
]


@dataclass(frozen=True, slots=True)
class FoundSplit:
    """One found split, as a row shows it."""

    transaction: str
    split: str
    date: date
    num: str
    description: str
    account: str
    account_name: str
    memo: str
    amount: Money
    #: The transaction's currency mnemonic, such as ``USD``.
    currency: str
    reconcile: str
    tags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FoundLeg:
    """One leg of a found transaction, whether or not the search matched it."""

    split: str
    account: str
    account_name: str
    memo: str
    amount: Money


@dataclass(frozen=True, slots=True)
class FoundEntry:
    """One found transaction as a register shows it: its line, then every leg."""

    #: The first split the search matched, for the date, number, and description.
    head: FoundSplit
    legs: tuple[FoundLeg, ...]
    #: The handles of the legs the search matched, which the totals add up.
    matched: frozenset[str]


@dataclass(frozen=True, slots=True)
class FoundGroup:
    #: An account name, ``2026-03``, ``2026``, a tag, a description, notes, or ""
    #: when not grouped.
    key: str
    rows: tuple[FoundSplit, ...] = ()
    #: Signed totals by currency mnemonic.
    totals: dict[str, Money] = field(default_factory=dict)
    #: The next subtotal's groups within this one, outermost first (#408).
    children: tuple[FoundGroup, ...] = ()
    depth: int = 0


@dataclass(frozen=True, slots=True)
class FindResult:
    query: TransactionQuery
    groups: tuple[FoundGroup, ...] = ()
    totals: dict[str, Money] = field(default_factory=dict)
    #: How many splits, and how many transactions they belong to.
    splits: int = 0
    transactions: int = 0
    #: Every leg of each found transaction, by transaction handle, in its own order.
    legs: dict[str, tuple[FoundLeg, ...]] = field(default_factory=dict)

    def entries(self, group: FoundGroup) -> list[FoundEntry]:
        """``group``'s splits gathered by transaction, each with all of its legs.

        The transactions keep the order the search sorted their first matched split
        into. In a group, only the legs that belong to it count as matched.
        """
        found: dict[str, list[FoundSplit]] = {}
        for row in group.rows:
            found.setdefault(row.transaction, []).append(row)
        return [
            FoundEntry(
                rows[0], self.legs.get(transaction, ()), frozenset(row.split for row in rows)
            )
            for transaction, rows in found.items()
        ]

    @property
    def rows(self) -> list[FoundSplit]:
        return [row for group in self.groups for row in group.rows]


def _found(row: QueryRow) -> FoundSplit:
    return FoundSplit(
        transaction=row.transaction.handle,
        split=row.split.handle,
        date=row.transaction.post_date,
        num=row.transaction.num,
        description=row.transaction.description,
        account=row.split.account,
        account_name=row.account_name,
        memo=row.split.memo,
        amount=row.value,
        currency=row.currency,
        reconcile=row.split.reconcile.value,
        tags=tuple(row.transaction.tags),
    )


def _group(group) -> FoundGroup:
    return FoundGroup(
        group.key,
        tuple(_found(row) for row in group.rows),
        dict(group.totals),
        tuple(_group(child) for child in group.children),
        group.depth,
    )


def _legs(db: DbSQLite, rows: list[QueryRow]) -> dict[str, tuple[FoundLeg, ...]]:
    """Every leg of each transaction ``rows`` belong to."""
    names: dict[str, str] = {}

    def name(handle: str) -> str:
        if handle not in names:
            account = db.get_account(handle)
            names[handle] = db.full_name(account) if account is not None else handle
        return names[handle]

    transactions = {row.transaction.handle: row.transaction for row in rows}
    return {
        handle: tuple(
            FoundLeg(split.handle, split.account, name(split.account), split.memo, split.value)
            for split in transaction.splits
        )
        for handle, transaction in transactions.items()
    }


def query_errors(db: DbSQLite, query: TransactionQuery) -> list[ServiceError]:
    found = []
    if query.direction not in DIRECTIONS:
        found.append(ServiceError("find.direction.invalid", ("direction",)))
    if query.sort not in SORTS:
        found.append(ServiceError("find.sort.invalid", ("sort",)))
    if query.group_by not in GROUPINGS:
        found.append(ServiceError("find.group_by.invalid", ("group_by",)))
    if any(level not in GROUPINGS or level == "none" for level in query.subtotals) or len(
        set(query.subtotals)
    ) != len(query.subtotals):
        found.append(ServiceError("find.subtotals.invalid", ("subtotals",)))
    if query.start and query.end and query.start > query.end:
        found.append(ServiceError("find.dates.order", ("start", "end")))
    if query.amount_min is not None and query.amount_max is not None:
        if query.amount_min > query.amount_max:
            found.append(ServiceError("find.amounts.order", ("min", "max")))
    if any(db.get_account(handle) is None for handle in query.accounts):
        found.append(ServiceError("find.account.missing", ("account",)))
    return found


def find_transactions(db: DbSQLite, query: TransactionQuery) -> ServiceResult[FindResult]:
    """The splits ``query`` finds, grouped, with per-currency totals; never writes."""
    errors = query_errors(db, query)
    if errors:
        return ServiceResult.failure(*errors)
    result = run_query(db, query)
    groups = tuple(_group(group) for group in result.groups)
    return ServiceResult.success(
        FindResult(
            query=query,
            groups=groups,
            totals=dict(result.totals),
            splits=len(result.rows),
            transactions=result.transactions,
            legs=_legs(db, result.rows),
        )
    )
