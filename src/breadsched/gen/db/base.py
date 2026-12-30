"""The database interface every backend must satisfy.

Gramps' ``DbGeneric`` split is followed here: views and engines are written against
this abstract surface, so the SQLite backend can be replaced (with Postgres, with an
in-memory store for tests) without touching a line of UI or engine code.

Two things are non-negotiable in the contract:

* **All writes go through a :class:`DbTxn`.**  A partially written double-entry
  transaction is a corrupt ledger, so the unit of durability is the batch, not the
  individual object.
* **Signals fire after commit, never during.**  A view that repaints in response to
  a half-applied batch would show an unbalanced book.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

from ..lib.account import Account
from ..lib.commodity import Commodity, CommodityPrice
from ..lib.fsa_claim import FsaClaim
from ..lib.receivable import Receivable
from ..lib.reconciliation import Reconciliation
from ..lib.savings_goal import SavingsGoal
from ..lib.scenario import Scenario
from ..lib.scheduled import ScheduledTransaction
from ..lib.transaction import Transaction
from ..utils.callback import Callback

__all__ = [
    "DbBase",
    "DbTxn",
    "DbError",
    "DbReadonlyError",
    "UndoPreview",
    "authored_by",
    "current_author",
]

_AUTHOR: ContextVar[str | None] = ContextVar("breadsched_change_author", default=None)


@dataclass(frozen=True, slots=True)
class UndoPreview:
    """What Undo would undo, so a large step can be confirmed first (#405)."""

    message: str
    #: Every change the step made, its count of each kind included.
    total: int
    #: (kind of record, ``added``/``changed``/``removed``, how many), sorted.
    changes: tuple[tuple[str, str, int], ...]
    author: str | None = None


@contextmanager
def authored_by(name: str | None) -> Iterator[None]:
    """Name ``name`` as who makes the changes inside the block (in this thread): a
    book server serving someone. None, in process, names no one."""
    token = _AUTHOR.set(name)
    try:
        yield
    finally:
        _AUTHOR.reset(token)


def current_author() -> str | None:
    return _AUTHOR.get()


class DbError(Exception):
    """Any database-level failure."""


class BookLockedError(DbError):
    """Another writer's lock stands beside the book.

    ``may_be_stale`` is True when it cannot be told from here whether that writer
    still runs, so a person who knows it does not may remove the lock
    (``BookWriterLock.break_lock``, given ``content``, the lock as it was read).
    """

    def __init__(self, message: str, lock_path: Path, content: str, may_be_stale: bool) -> None:
        super().__init__(message)
        self.lock_path = lock_path
        self.content = content
        self.may_be_stale = may_be_stale


class DbReadonlyError(DbError):
    """Raised on a write attempt against a read-only database."""


class DbTxn:
    """A unit of work, and the undo record for it.

    Use as a context manager::

        with db.transaction("Add payslip") as txn:
            db.add_transaction(payslip, txn)

    Leaving the block normally commits and emits signals; raising rolls back.
    """

    def __init__(self, message: str, db: DbBase, batch: bool = False, notify: bool = True) -> None:
        self.message = message
        self.db = db
        #: Batch mode suppresses per-object signals; used by importers.
        self.batch = batch
        #: A worker may ask its presentation to marshal the final signals.
        self.notify = notify
        #: (table, handle, before, after) with ``None`` meaning absent.
        self.records: list[tuple[str, str, dict | None, dict | None]] = []
        self.timestamp: float = 0.0
        #: Who made the change, when a book server made it for someone.
        self.author: str | None = _AUTHOR.get()

    def add(self, table: str, handle: str, before: dict | None, after: dict | None) -> None:
        self.records.append((table, handle, before, after))

    def __len__(self) -> int:
        return len(self.records)

    def __enter__(self) -> DbTxn:
        self.db._txn_begin(self)
        return self

    def __exit__(self, exc_type, exc, tb) -> Literal[False]:
        if exc_type is None:
            self.db._txn_commit(self)
        else:
            self.db._txn_abort(self)
        return False

    def __repr__(self) -> str:
        return f"<DbTxn {self.message!r} {len(self.records)} changes>"


class DbBase(Callback, ABC):
    """Abstract store for the whole object model."""

    __signals__ = {
        "account-add": (list,),
        "account-update": (list,),
        "account-delete": (list,),
        "transaction-add": (list,),
        "transaction-update": (list,),
        "transaction-delete": (list,),
        "commodity-add": (list,),
        "commodity-update": (list,),
        "commodity-delete": (list,),
        "price-add": (list,),
        "price-update": (list,),
        "price-delete": (list,),
        "scheduled-add": (list,),
        "scheduled-update": (list,),
        "scheduled-delete": (list,),
        "scenario-add": (list,),
        "scenario-update": (list,),
        "scenario-delete": (list,),
        "fsa-claim-add": (list,),
        "fsa-claim-update": (list,),
        "fsa-claim-delete": (list,),
        "reconciliation-add": (list,),
        "reconciliation-update": (list,),
        "reconciliation-delete": (list,),
        "savings-goal-add": (list,),
        "savings-goal-update": (list,),
        "savings-goal-delete": (list,),
        "database-changed": (object,),
        "undo-available": (bool,),
        "redo-available": (bool,),
    }

    def __init__(self) -> None:
        Callback.__init__(self)
        self.readonly = False
        self.undo_stack: list[DbTxn] = []
        self.redo_stack: list[DbTxn] = []
        self.undo_limit = 100

    # ------------------------------------------------------------- life cycle

    @abstractmethod
    def load(self, path: str, mode: str = "w") -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @property
    @abstractmethod
    def is_open(self) -> bool: ...

    def transaction(self, message: str, batch: bool = False, notify: bool = True) -> DbTxn:
        if self.readonly:
            raise DbReadonlyError("database is open read-only")
        return DbTxn(message, self, batch=batch, notify=notify)

    # Backend hooks -----------------------------------------------------------

    @abstractmethod
    def _txn_begin(self, txn: DbTxn) -> None: ...

    @abstractmethod
    def _txn_commit(self, txn: DbTxn) -> None: ...

    @abstractmethod
    def _txn_abort(self, txn: DbTxn) -> None: ...

    @abstractmethod
    def undo(self) -> bool: ...

    @abstractmethod
    def redo(self) -> bool: ...

    # ---------------------------------------------------------------- accounts

    @abstractmethod
    def add_account(self, account: Account, txn: DbTxn) -> str: ...

    @abstractmethod
    def commit_account(self, account: Account, txn: DbTxn) -> None: ...

    @abstractmethod
    def remove_account(self, handle: str, txn: DbTxn) -> None: ...

    @abstractmethod
    def get_account(self, handle: str) -> Account | None: ...

    @abstractmethod
    def iter_accounts(self) -> Iterator[Account]: ...

    @abstractmethod
    def get_account_by_name(self, full_name: str) -> Account | None: ...

    @abstractmethod
    def child_accounts(self, handle: str | None) -> list[Account]: ...

    # ------------------------------------------------------------ transactions

    @abstractmethod
    def add_transaction(self, txn_obj: Transaction, txn: DbTxn) -> str: ...

    @abstractmethod
    def commit_transaction(self, txn_obj: Transaction, txn: DbTxn) -> None: ...

    @abstractmethod
    def remove_transaction(self, handle: str, txn: DbTxn) -> None: ...

    @abstractmethod
    def get_transaction(self, handle: str) -> Transaction | None: ...

    @abstractmethod
    def iter_transactions(
        self,
        account: str | None = None,
        start: date | None = None,
        end: date | None = None,
    ) -> Iterator[Transaction]: ...

    # ------------------------------------------------- other primary objects

    @abstractmethod
    def add_commodity(self, commodity: Commodity, txn: DbTxn) -> str: ...

    @abstractmethod
    def commit_commodity(self, commodity: Commodity, txn: DbTxn) -> None: ...

    @abstractmethod
    def remove_commodity(self, handle: str, txn: DbTxn) -> None: ...

    @abstractmethod
    def get_commodity(self, handle: str) -> Commodity | None: ...

    @abstractmethod
    def get_commodity_by_mnemonic(self, mnemonic: str) -> Commodity | None: ...

    @abstractmethod
    def iter_commodities(self) -> Iterator[Commodity]: ...

    @abstractmethod
    def add_price(self, price: CommodityPrice, txn: DbTxn) -> str: ...

    @abstractmethod
    def commit_price(self, price: CommodityPrice, txn: DbTxn) -> None: ...

    @abstractmethod
    def remove_price(self, handle: str, txn: DbTxn) -> None: ...

    @abstractmethod
    def get_price(self, handle: str) -> CommodityPrice | None: ...

    @abstractmethod
    def iter_prices(
        self,
        commodity: str | None = None,
        currency: str | None = None,
        through: date | None = None,
    ) -> Iterator[CommodityPrice]: ...

    @abstractmethod
    def add_scheduled(self, sched: ScheduledTransaction, txn: DbTxn) -> str: ...

    @abstractmethod
    def commit_scheduled(self, sched: ScheduledTransaction, txn: DbTxn) -> None: ...

    @abstractmethod
    def remove_scheduled(self, handle: str, txn: DbTxn) -> None: ...

    @abstractmethod
    def get_scheduled(self, handle: str) -> ScheduledTransaction | None: ...

    @abstractmethod
    def iter_scheduled(self) -> Iterator[ScheduledTransaction]: ...

    @abstractmethod
    def add_scenario(self, scenario: Scenario, txn: DbTxn) -> str: ...

    @abstractmethod
    def commit_scenario(self, scenario: Scenario, txn: DbTxn) -> None: ...

    @abstractmethod
    def remove_scenario(self, handle: str, txn: DbTxn) -> None: ...

    @abstractmethod
    def get_scenario(self, handle: str) -> Scenario | None: ...

    @abstractmethod
    def iter_scenarios(self) -> Iterator[Scenario]: ...

    # --------------------------------------------------------------- FSA claims

    @abstractmethod
    def add_fsa_claim(self, claim: FsaClaim, txn: DbTxn) -> str: ...

    @abstractmethod
    def commit_fsa_claim(self, claim: FsaClaim, txn: DbTxn) -> None: ...

    @abstractmethod
    def remove_fsa_claim(self, handle: str, txn: DbTxn) -> None: ...

    @abstractmethod
    def get_fsa_claim(self, handle: str) -> FsaClaim | None: ...

    @abstractmethod
    def iter_fsa_claims(self) -> Iterator[FsaClaim]: ...

    # ---------------------------------------------------------- reconciliation

    @abstractmethod
    def add_reconciliation(self, reconciliation: Reconciliation, txn: DbTxn) -> str: ...

    @abstractmethod
    def commit_reconciliation(self, reconciliation: Reconciliation, txn: DbTxn) -> None: ...

    @abstractmethod
    def get_reconciliation(self, handle: str) -> Reconciliation | None: ...

    @abstractmethod
    def iter_reconciliations(self, account: str | None = None) -> Iterator[Reconciliation]: ...

    # ------------------------------------------------------------- receivables

    @abstractmethod
    def add_receivable(self, receivable: Receivable, txn: DbTxn) -> str: ...

    @abstractmethod
    def commit_receivable(self, receivable: Receivable, txn: DbTxn) -> None: ...

    @abstractmethod
    def remove_receivable(self, handle: str, txn: DbTxn) -> None: ...

    @abstractmethod
    def get_receivable(self, handle: str) -> Receivable | None: ...

    @abstractmethod
    def iter_receivables(self) -> Iterator[Receivable]: ...

    # ----------------------------------------------------------- savings goals

    @abstractmethod
    def add_savings_goal(self, goal: SavingsGoal, txn: DbTxn) -> str: ...

    @abstractmethod
    def commit_savings_goal(self, goal: SavingsGoal, txn: DbTxn) -> None: ...

    @abstractmethod
    def remove_savings_goal(self, handle: str, txn: DbTxn) -> None: ...

    @abstractmethod
    def get_savings_goal(self, handle: str) -> SavingsGoal | None: ...

    @abstractmethod
    def iter_goal_matched_transactions(self) -> Iterator[Transaction]: ...

    @abstractmethod
    def iter_savings_goals(self) -> Iterator[SavingsGoal]: ...

    # ---------------------------------------------------------------- metadata

    @abstractmethod
    def get_metadata(self, key: str, default: Any = None) -> Any: ...

    @abstractmethod
    def set_metadata(self, key: str, value: Any, txn: DbTxn | None = None) -> None: ...

    # --------------------------------------------------------------- utilities

    def full_name(self, account: Account | str, separator: str = ":") -> str:
        """Colon-delimited path, the same shape GnuCash shows in its account tree."""
        node = self.get_account(account) if isinstance(account, str) else account
        parts: list[str] = []
        seen: set[str] = set()
        while node is not None and node.parent is not None:
            if node.handle in seen:  # cycle guard for a damaged book
                break
            seen.add(node.handle)
            parts.append(node.name)
            node = self.get_account(node.parent)
        return separator.join(reversed(parts))

    def root_account(self) -> Account | None:
        for account in self.iter_accounts():
            if account.parent is None:
                return account
        return None
