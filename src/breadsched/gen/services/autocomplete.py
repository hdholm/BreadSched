"""Propose an earlier transaction's accounts and amount while entering a new one.

Typing a description proposes the most recent matching transaction.
Descriptions match exactly on their normalized key
(``description_keys.match_key``), the same comparison categorization rules use,
so a proposal is always explainable. The proposal is plain data for a form: the
user edits or ignores it and saves through the ordinary transaction service. It
carries the earlier transaction's notes, for an entry whose notes are empty (#363),
but never reconcile state, source identifiers, planning purposes or links,
investment activity, or FSA claims.

While a description, note, or memo is typed, ``entry_choices`` lists the earlier
entries that match it, as GnuCash's register does: those that begin with what was
typed, then those with a word that does, then any that contain it, most recent first
in each (``entry_input.matching_entries``). Descriptions come from the transactions
in the entry's account (every account when none is given); notes and memos come
first from transactions with the same description, then from any other.
``earlier_notes`` is the same-description part alone. Every interface lists these
through the book server, so the desktop register, its transaction editor, the
browser's entry form and quick entry all offer the same entries.

Candidates are limited to transactions with a split in the entry's account (when
given), in the entry's currency (the reporting currency when not given), and whose
accounts are all visible and postable, so a proposal can always be saved as is.
"""

from __future__ import annotations

import weakref
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

from ..db.sqlite import DbSQLite
from ..engine.currency import reporting_currency_handle
from ..engine.description_keys import match_key
from ..engine.entry_input import ENTRY_CHOICES, matching_entries
from ..lib.money import Money
from .contracts import ServiceError, ServiceResult

__all__ = [
    "ENTRY_FIELDS",
    "EarlierNotes",
    "EntryChoices",
    "EntryProposal",
    "EntrySuggestion",
    "SuggestEntry",
    "SuggestedSplit",
    "earlier_notes",
    "entry_choices",
    "suggest_entry",
]


@dataclass(frozen=True, slots=True)
class SuggestEntry:
    description: str = ""
    #: The register account being entered into; narrows candidates and fixes
    #: ``transfer_account`` and ``amount``.
    account: str | None = None
    #: Currency of the entry; the reporting currency when not given.
    currency: str | None = None
    #: A transaction being edited, which must not be proposed to itself.
    exclude: str | None = None


@dataclass(frozen=True, slots=True)
class SuggestedSplit:
    account: str
    value: Money
    memo: str


@dataclass(frozen=True, slots=True)
class EntrySuggestion:
    #: The earlier transaction the proposal comes from (for display only).
    source: str
    when: date
    description: str
    currency: str
    splits: tuple[SuggestedSplit, ...]
    #: The other account of a two-split transaction in ``account``.
    transfer_account: str | None
    #: The signed value in ``account`` (positive increases a debit-normal account).
    amount: Money | None
    #: The earlier transaction's notes, for an entry whose notes are empty (#363).
    notes: str = ""


@dataclass(frozen=True, slots=True)
class EntryProposal:
    #: ``None`` when no earlier transaction matches.
    suggestion: EntrySuggestion | None
    #: Full names of the suggestion's accounts, by handle.
    names: Mapping[str, str] = field(default_factory=dict)

    def name(self, handle: str) -> str:
        return self.names.get(handle, handle)


def suggest_entry(db: DbSQLite, query: SuggestEntry) -> ServiceResult[EntryProposal]:
    """The most recent matching transaction, or ``None`` when nothing matches."""
    if query.account is not None and db.get_account(query.account) is None:
        return ServiceResult.failure(ServiceError("autocomplete.account.not_found", ("account",)))
    key = match_key(query.description)
    if not key:
        return ServiceResult.success(EntryProposal(None))
    reporting = reporting_currency_handle(db)
    currency = query.currency or reporting
    best = None
    for transaction in db.iter_transactions():
        if transaction.handle == query.exclude:
            continue
        if (transaction.currency or reporting) != currency:
            continue
        if match_key(transaction.description) != key:
            continue
        accounts = [db.get_account(split.account) for split in transaction.splits]
        if any(account is None or account.hidden or account.placeholder for account in accounts):
            continue
        if query.account is not None and not any(
            split.account == query.account for split in transaction.splits
        ):
            continue
        rank = (transaction.post_date, transaction.enter_date, transaction.handle)
        if best is None or rank > best[0]:
            best = (rank, transaction)
    if best is None:
        return ServiceResult.success(EntryProposal(None))
    transaction = best[1]
    splits = tuple(
        SuggestedSplit(split.account, split.value, split.memo) for split in transaction.splits
    )
    transfer = amount = None
    if query.account is not None:
        own = [split for split in splits if split.account == query.account]
        amount = own[0].value if len(own) == 1 else None
        others = [split for split in splits if split.account != query.account]
        if len(splits) == 2 and len(own) == 1 and len(others) == 1:
            transfer = others[0].account
    return ServiceResult.success(
        EntryProposal(
            EntrySuggestion(
                source=transaction.handle,
                when=transaction.post_date,
                description=transaction.description,
                currency=transaction.currency or reporting,
                splits=splits,
                transfer_account=transfer,
                amount=amount,
                notes=transaction.notes,
            ),
            {
                split.account: db.full_name(account)
                for split in splits
                if (account := db.get_account(split.account)) is not None
            },
        )
    )


@dataclass(frozen=True, slots=True)
class EarlierNotes:
    description: str = ""
    #: The splits' memos instead of the transactions' notes.
    memos: bool = False
    #: A transaction being edited, whose own text is not offered back.
    exclude: str | None = None


#: At most this many earlier texts are offered.
NOTE_CHOICES = 50

#: The fields whose earlier entries are listed while one is typed.
ENTRY_FIELDS = ("description", "notes", "memo")


@dataclass(frozen=True, slots=True)
class EntryChoices:
    #: ``description``, ``notes`` or ``memo``.
    field: str = "description"
    #: What has been typed so far.
    text: str = ""
    #: The register account entered into: descriptions come from its transactions.
    account: str | None = None
    #: The entry's description: notes and memos written for it are listed first.
    description: str = ""
    #: A transaction being edited, whose own text is not offered back.
    exclude: str | None = None
    limit: int = ENTRY_CHOICES


@dataclass(frozen=True, slots=True)
class _Entry:
    handle: str
    key: str
    description: str
    notes: str
    memos: tuple[str, ...]
    accounts: frozenset[str]


#: Each open book's transactions as the lists read them, most recent first, with the
#: book file and revision they were read at: typing asks on every key, and one
#: reading per book state serves them all.
_ENTRIES: weakref.WeakKeyDictionary[DbSQLite, tuple[tuple[object, int], list[_Entry]]] = (
    weakref.WeakKeyDictionary()
)


def _entries(db: DbSQLite) -> list[_Entry]:
    if getattr(db, "_active_txn", None) is None:
        state = (db.path, db.revision())
        kept = _ENTRIES.get(db)
        if kept is not None and kept[0] == state:
            return kept[1]
    else:
        state = None
    ranked = sorted(
        db.iter_transactions(),
        key=lambda t: (t.post_date, t.enter_date, t.handle),
        reverse=True,
    )
    found = [
        _Entry(
            t.handle,
            match_key(t.description),
            t.description,
            t.notes or "",
            tuple(split.memo for split in t.splits),
            frozenset(split.account for split in t.splits),
        )
        for t in ranked
    ]
    if state is not None:
        _ENTRIES[db] = (state, found)
    return found


def _distinct(texts) -> list[str]:
    seen: set[str] = set()
    found: list[str] = []
    for text in texts:
        if text.strip() and text not in seen:
            seen.add(text)
            found.append(text)
    return found


def _texts(entry: _Entry, field: str) -> tuple[str, ...]:
    return entry.memos if field == "memo" else (entry.notes,)


def entry_choices(db: DbSQLite, query: EntryChoices) -> ServiceResult[tuple[str, ...]]:
    """The earlier entries listed under a field while ``query.text`` is typed.

    Blank text lists no descriptions, and for a note or memo lists those written for
    the same description (``earlier_notes``).
    """
    if query.field not in ENTRY_FIELDS:
        return ServiceResult.failure(ServiceError("autocomplete.field.invalid", ("field",)))
    if query.account is not None and db.get_account(query.account) is None:
        return ServiceResult.failure(ServiceError("autocomplete.account.not_found", ("account",)))
    limit = max(1, min(query.limit, NOTE_CHOICES))
    entries = [entry for entry in _entries(db) if entry.handle != query.exclude]
    if query.field == "description":
        candidates = _distinct(
            entry.description
            for entry in entries
            if query.account is None or query.account in entry.accounts
        )
        return ServiceResult.success(tuple(matching_entries(query.text, candidates, limit)))
    key = match_key(query.description)
    same = _distinct(
        text for entry in entries if key and entry.key == key for text in _texts(entry, query.field)
    )
    if not query.text.strip():
        return ServiceResult.success(tuple(same[:limit]))
    others = _distinct(text for entry in entries for text in _texts(entry, query.field))
    return ServiceResult.success(
        tuple(matching_entries(query.text, _distinct([*same, *others]), limit))
    )


def earlier_notes(db: DbSQLite, query: EarlierNotes) -> ServiceResult[tuple[str, ...]]:
    """The distinct notes (or memos) of transactions with the same description,
    most recent first; empty when the description is blank."""
    return entry_choices(
        db,
        EntryChoices(
            field="memo" if query.memos else "notes",
            description=query.description,
            exclude=query.exclude,
            limit=NOTE_CHOICES,
        ),
    )
