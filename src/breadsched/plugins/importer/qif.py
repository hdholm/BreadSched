"""Import Quicken Interchange Format (QIF) account transactions.

The parser intentionally uses only the Python standard library.  QIF has no stable
record identifiers, so deterministic UUID5 handles are derived from account names
and transaction content.  Re-importing the same export therefore updates/adopts the
same objects as far as the source format permits.

A new bank, cash, or card row that matches a transaction from elsewhere in the
same account (entered by hand, or imported from a statement in another format)
on the same date for the same amount is held back as a possible duplicate, one
row per existing transaction, unless the caller includes possible duplicates. A
row's handle depends on the categories it resolves to, so new rows are decided
after every row's handle is known; the file's own transactions never count as
such a match.
"""

from __future__ import annotations

import csv
from collections.abc import Callable
from datetime import date
from functools import partial
from pathlib import Path
from typing import Literal

from ...gen.db.sqlite import DbSQLite
from ...gen.lib.money import Money
from ...gen.utils.amount_input import (
    NumberFormat,
    detect_number_format,
)
from ...gen.utils.logs import get_logger
from .common import numeric_date, parse_amount, stable_handle
from .duplicates import DuplicateGuard
from .gnucash_common import ImportResult, ImportSink
from .quotes import record_security_quote

LOG = get_logger(__name__)

__all__ = ["import_book", "sniff"]


QifDateFormat = Literal["month-first", "day-first"]


_INVESTMENT_TYPES = {"invst", "port", "401(k)/403(b)"}

_QIF_TYPES = {
    "bank": "BANK",
    "cash": "CASH",
    "ccard": "CREDIT",
    "credit card": "CREDIT",
}
#: A QIF type that gives each account type, for an account the file does not declare.
_TYPE_NAMES = {"BANK": "Bank", "CREDIT": "CCard", "CASH": "Cash"}
#: Sections that list categories, classes, and the like. Their records are not
#: transactions: a category's ``D`` is its description, not a date.
_LIST_SECTIONS = {"cat", "class", "memorized", "budget", "tag"}


def sniff(path: str | Path) -> bool:
    """Return True when *path* looks like a QIF text file."""
    try:
        head = Path(path).read_text(encoding="utf-8-sig", errors="replace")[:4096]
    except OSError:
        return False
    return any(line.startswith(("!Type:", "!Account")) for line in head.splitlines())


def _date_parts(raw: str) -> tuple[str, str, str]:
    text = raw.strip().replace("'", "/").replace("-", "/")
    parts = [part.strip() for part in text.split("/") if part.strip()]
    if len(parts) != 3:
        raise ValueError(f"unrecognised QIF date {raw!r}")
    return parts[0], parts[1], parts[2]


def _detect_date_format(values: list[str]) -> QifDateFormat | None:
    """The order the file writes day and month in, from the dates that show it.

    A date that cannot be read is no evidence either way: its own row is skipped
    and reported when it is imported, and the rest of the file is still read.
    """
    evidence: set[QifDateFormat] = set()
    for raw in values:
        try:
            first, second, _third = _date_parts(raw)
            if len(first) == 4:
                continue
            first_value = int(first)
            second_value = int(second)
        except ValueError:
            continue
        if first_value > 12 and second_value <= 12:
            evidence.add("day-first")
        elif second_value > 12 and first_value <= 12:
            evidence.add("month-first")
    if len(evidence) > 1:
        raise ValueError("QIF source contains conflicting date orders")
    return next(iter(evidence), None)


def _parse_date(raw: str, date_format: QifDateFormat) -> date:
    first, second, third = _date_parts(raw)
    return numeric_date(
        first, second, third, day_first=date_format != "month-first", raw=raw, label="QIF date"
    )


def _transaction_records(records: list[list[str]]) -> list[list[str]]:
    """The records that may hold a transaction's date and amounts: every record
    outside the sections that list categories, classes, securities, and prices."""
    found: list[list[str]] = []
    section = ""
    for record in records:
        if not record:
            continue
        if record[0].startswith("!Type:"):
            section = record[0].partition(":")[2].strip().casefold()
        elif not record[0].startswith("!") and section not in _LIST_SECTIONS | {
            "security",
            "prices",
        }:
            found.append(record)
    return found


def _date_texts(records: list[list[str]]) -> list[str]:
    values: list[str] = []
    for record in _transaction_records(records):
        if not record or record[0].startswith("!"):
            continue
        fields, _split_rows = _transaction_fields(record)
        if fields.get("D"):
            values.append(fields["D"])
    return values


def _amount_texts(records: list[list[str]]) -> list[str]:
    values: list[str] = []
    for record in _transaction_records(records):
        if not record or record[0].startswith("!"):
            continue
        fields, split_rows = _transaction_fields(record)
        if fields.get("T"):
            values.append(fields["T"])
        values.extend(item["amount"] for item in split_rows if item.get("amount"))
    return values


def _records(lines: list[str]):
    """Yield QIF directives and caret-terminated records in source order."""
    index = 0
    while index < len(lines):
        line = lines[index].rstrip("\r\n")
        if not line:
            index += 1
            continue
        if line == "!Account":
            record = [line]
            index += 1
            while index < len(lines):
                item = lines[index].rstrip("\r\n")
                index += 1
                if item == "^":
                    break
                if item:
                    record.append(item)
            yield record
            continue
        if line.startswith("!"):
            yield [line]
            index += 1
            continue
        record = []
        while index < len(lines):
            item = lines[index].rstrip("\r\n")
            index += 1
            if item == "^":
                break
            if item:
                record.append(item)
        if record:
            yield record


def _top_level(db: DbSQLite, name: str) -> str | None:
    account = db.get_account_by_name(name)
    return account.handle if account is not None else None


def _ensure_path(
    sink: ImportSink,
    parent: str | None,
    path: str,
    atype: str,
    namespace: str,
) -> str:
    current = parent
    pieces = [part.strip() for part in path.split(":") if part.strip()]
    for index, piece in enumerate(pieces):
        leaf = index == len(pieces) - 1
        item_type = atype if leaf else ("EXPENSE" if atype == "EXPENSE" else "INCOME")
        guid = stable_handle("qif", "account", namespace, ":".join(pieces[: index + 1]), item_type)
        account = sink.account(guid, piece, item_type, current)
        current = account.handle
    if current is None:
        raise ValueError("empty QIF account/category name")
    return current


def _ensure_source_account(
    sink: ImportSink,
    db: DbSQLite,
    name: str,
    qif_type: str,
) -> str:
    atype = _QIF_TYPES.get(qif_type.casefold(), "BANK")
    parent_name = "Liabilities" if atype == "CREDIT" else "Assets"
    parent = _top_level(db, parent_name)
    guid = stable_handle("qif", "account", "source", name, atype)
    return sink.account(guid, name, atype, parent).handle


def _transfer_account(sink: ImportSink, db: DbSQLite, name: str, declared: dict[str, str]) -> str:
    """The account a ``[Name]`` transfer names: the one the file declares under that
    name, else one an earlier import made, else a new bank account.

    An account's handle includes its type, so a transfer to a card has to find the
    card's type rather than assume a bank account of the same name.
    """
    qif_type = declared.get(name.casefold())
    if qif_type is None:
        qif_type = next(
            (
                label
                for atype, label in _TYPE_NAMES.items()
                if db.get_account(stable_handle("qif", "account", "source", name, atype))
                is not None
            ),
            "Bank",
        )
    return _ensure_source_account(sink, db, name, qif_type)


def _category_handle(
    sink: ImportSink,
    db: DbSQLite,
    label: str,
    amount: Money,
    transfer: Callable[[str], str | None] | None = None,
    declared: dict[str, str] | None = None,
) -> str:
    """A category (negative ``amount`` is an expense) or a ``[Account]`` transfer.

    ``transfer`` resolves a transfer to an investment account's cash instead of
    creating a bank account of the same name; ``declared`` gives the type of each
    account the file itself declares, by its name in lower case.
    """
    category = label.split("/", 1)[0].strip()
    if category.startswith("[") and category.endswith("]"):
        target = category[1:-1].strip()
        resolved = transfer(target) if transfer is not None else None
        if resolved is not None:
            return resolved
        return _transfer_account(sink, db, target, declared or {})
    atype = "EXPENSE" if amount < 0 else "INCOME"
    parent = _top_level(db, "Expenses" if atype == "EXPENSE" else "Income")
    return _ensure_path(sink, parent, category or "Uncategorized", atype, "category")


def _transaction_fields(record: list[str]) -> tuple[dict[str, str], list[dict[str, str]]]:
    fields: dict[str, str] = {}
    split_rows: list[dict[str, str]] = []
    current_split: dict[str, str] | None = None
    for line in record:
        code, value = line[0], line[1:]
        if code == "S":
            current_split = {"category": value}
            split_rows.append(current_split)
        elif code == "E" and current_split is not None:
            current_split["memo"] = value
        elif code == "$" and current_split is not None:
            current_split["amount"] = value
        else:
            fields[code] = value
    return fields, split_rows


def _import_prices(
    sink: ImportSink,
    db: DbSQLite,
    record: list[str],
    number_format: NumberFormat,
    date_format: QifDateFormat,
) -> None:
    """Read ``"SYMBOL",price,"date"`` lines from a ``!Type:Prices`` section.

    QIF names no currency, so a quote is taken to be in the book's reporting
    currency; everything else goes through the shared quote contract.
    """
    from ...gen.engine.currency import reporting_currency_handle

    currency = reporting_currency_handle(db)
    for line in record:
        try:
            row = next(csv.reader([line], skipinitialspace=True), [])
        except csv.Error:
            # The reader refuses some bytes (NUL before Python 3.11) and oversized fields.
            sink.result.skip("QIF price line is unreadable", line[:40], kind="price")
            continue
        if len(row) < 3:
            sink.result.skip("QIF price line is incomplete", ",".join(row), kind="price")
            continue
        symbol, raw_price, raw_date = (item.strip() for item in row[:3])
        try:
            value = parse_amount(raw_price, number_format, "QIF amount")
            quote_date = _parse_date(raw_date, date_format)
        except ValueError:
            sink.result.skip(
                "QIF price has an unreadable amount or date",
                symbol or "(no symbol)",
                identity=f"qif:{symbol}:{raw_date}",
                kind="price",
            )
            continue
        record_security_quote(
            sink,
            db,
            source="qif",
            symbol=symbol,
            quote_date=quote_date,
            value=value,
            currency=currency,
        )


_TRANSFER_OUT = {"sellx", "divx", "intincx", "cglongx", "cgmidx", "cgshortx", "miscincx", "xout"}
_TRANSFER_IN = {"buyx", "miscexpx", "xin"}


def _investment_transfer_key(
    record: list[str],
    account: str,
    number_format: NumberFormat,
    date_format: QifDateFormat,
) -> tuple[object, ...] | None:
    """The key a bank register's copy of this investment transfer would have."""
    fields = {line[0]: line[1:].strip() for line in record if line}
    verb = fields.get("N", "").casefold()
    target = fields.get("L", "")
    if verb not in _TRANSFER_OUT | _TRANSFER_IN or not target.startswith("["):
        return None
    try:
        post_date = _parse_date(fields.get("D", ""), date_format)
        moved = abs(
            parse_amount(fields.get("$") or fields.get("T") or "", number_format, "QIF amount")
        )
    except ValueError:
        return None
    # Money entering the brokerage left the other account, and vice versa.
    bank_amount = -moved if verb in _TRANSFER_IN else moved
    return (post_date, target.strip("[]").strip().casefold(), account.casefold(), bank_amount)


def import_book(
    db: DbSQLite,
    path: str | Path,
    include_scheduled: bool = True,
    message: str | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    number_format: NumberFormat | Literal["auto"] = "auto",
    date_format: QifDateFormat | Literal["auto"] = "auto",
    notify: bool = True,
    include_duplicates: bool = False,
) -> ImportResult:
    """Import QIF bank, cash, credit-card, and investment accounts and transactions.

    Investment records (``!Type:Invst``) and the security list go through
    :mod:`.qif_investment`; prices through the shared quote contract.
    """
    from .qif_investment import QifInvestments

    del include_scheduled
    source = Path(path)
    result = ImportResult(source=str(source), source_format="qif")
    lines = source.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    total_records = lines.count("^")

    def report(stage: str, done: int) -> None:
        if progress is not None:
            progress(stage, done, total_records)

    current_name = source.stem
    current_type = "Bank"
    section_type = "Bank"
    records = list(_records(lines))
    if number_format == "auto":
        try:
            detected_format = detect_number_format(_amount_texts(records))
        except ValueError as exc:
            result.warn(str(exc))
            return result
        if detected_format is None:
            detected_format = "dot"
            result.warn("QIF number format is ambiguous; assuming period decimal separator")
    else:
        detected_format = number_format
    if date_format == "auto":
        try:
            detected_date_format = _detect_date_format(_date_texts(records))
        except ValueError as exc:
            result.warn(str(exc))
            return result
        if detected_date_format is None:
            detected_date_format = "month-first"
            result.warn("QIF date order is ambiguous; assuming month/day/year")
    else:
        detected_date_format = date_format
    investment_names: set[str] = set()
    securities: list[list[str]] = []
    # A multi-account export writes each transfer in both registers (#176). An
    # investment record's copy is kept (it carries the security and units), so
    # the bank register's matching copy is claimed here and dropped below.
    claimed: dict[tuple[object, ...], int] = {}
    # The type of each account the file declares, so a transfer written before its
    # target's own register still reaches that account.
    declared: dict[str, str] = {}
    scan_section = ""
    scan_account = source.stem
    for record in records:
        if record and record[0] == "!Account":
            fields = {line[0]: line[1:].strip() for line in record[1:] if line}
            scan_account = fields.get("N") or scan_account
            if fields.get("N") and fields.get("T"):
                declared[fields["N"].casefold()] = fields["T"]
            if fields.get("T", "").casefold() in _INVESTMENT_TYPES and fields.get("N"):
                investment_names.add(fields["N"].casefold())
        elif record and record[0].startswith("!Type:"):
            scan_section = record[0].partition(":")[2].strip().casefold()
        elif record and not record[0].startswith("!") and scan_section == "security":
            securities.append(record)
        elif record and not record[0].startswith("!") and scan_section == "invst":
            key = _investment_transfer_key(
                record, scan_account, detected_format, detected_date_format
            )
            if key is not None:
                claimed[key] = claimed.get(key, 0) + 1
    pending: dict[tuple[object, ...], int] = {}
    with db.transaction(message or f"Import {source.name}", batch=True, notify=notify) as txn:
        sink = ImportSink(db, txn, result)
        result.scan("transaction")

        def transfer(name: str) -> str | None:
            if name.casefold() in investment_names:
                return investments.brokerage(name).cash
            return None

        def category(label: str, amount: Money) -> str:
            return _category_handle(sink, db, label, amount, transfer, declared)

        investments = QifInvestments(
            sink,
            db,
            handle=partial(stable_handle, "qif"),
            category=category,
            parse_amount=lambda raw: parse_amount(raw, detected_format, "QIF amount"),
            parse_date=lambda raw: _parse_date(raw, detected_date_format),
        )
        for record in securities:
            investments.learn_security(record)
        done = 0
        identity_counts: dict[tuple[object, ...], int] = {}
        # Every handle this file produces, and the new rows waiting on them.
        family: set[str] = set()
        new_rows: list[tuple[str, str, date, Money, str, str, list[dict]]] = []
        for record in records:
            if not record:
                continue
            first = record[0]
            if first == "!Account":
                fields = {line[0]: line[1:] for line in record[1:] if line}
                current_name = fields.get("N", current_name).strip() or current_name
                current_type = fields.get("T", current_type).strip() or current_type
                if current_type.casefold() in _INVESTMENT_TYPES:
                    investments.brokerage(current_name)
                else:
                    _ensure_source_account(sink, db, current_name, current_type)
                continue
            if first.startswith("!Type:"):
                section_type = first.partition(":")[2].strip()
                if section_type.casefold() not in _LIST_SECTIONS | {"security", "prices"}:
                    current_type = section_type or current_type
                continue
            if first.startswith("!"):
                continue
            if section_type.casefold() in _LIST_SECTIONS:
                continue
            done += 1
            report("Reading QIF transactions", done)
            if section_type.casefold() == "prices":
                _import_prices(sink, db, record, detected_format, detected_date_format)
                continue
            if section_type.casefold() == "security":
                continue
            if section_type.casefold() == "invst":
                investment_names.add(current_name.casefold())
                investments.record(current_name, record)
                continue
            fields, split_rows = _transaction_fields(record)
            try:
                post_date = _parse_date(fields.get("D", ""), detected_date_format)
                amount = parse_amount(fields.get("T", ""), detected_format, "QIF amount")
            except ValueError as exc:
                result.skip(
                    str(exc),
                    fields.get("P", fields.get("M", "transaction")),
                    identity=stable_handle("qif", "skipped", *record),
                    kind="transaction",
                )
                continue
            transfer_target = fields.get("L", "").split("/", 1)[0].strip()
            if not split_rows and transfer_target.startswith("[") and transfer_target.endswith("]"):
                other = transfer_target[1:-1].strip().casefold()
                own = (post_date, current_name.casefold(), other, amount)
                mirror = (post_date, other, current_name.casefold(), -amount)
                if claimed.get(own, 0) or pending.get(mirror, 0):
                    # The other register's copy of this transfer is imported.
                    table = claimed if claimed.get(own, 0) else pending
                    key = own if table is claimed else mirror
                    table[key] -= 1
                    result.transfers_paired += 1
                    continue
                pending[own] = pending.get(own, 0) + 1
            source_account = _ensure_source_account(sink, db, current_name, current_type)
            raw_splits: list[dict] = [
                {
                    "account": source_account,
                    "value": amount,
                    "memo": fields.get("M", ""),
                    "reconcile": fields.get("C", ""),
                }
            ]
            if split_rows:
                for item in split_rows:
                    try:
                        split_amount = parse_amount(
                            item.get("amount", ""), detected_format, "QIF amount"
                        )
                    except ValueError as exc:
                        result.skip(
                            str(exc),
                            fields.get("P", "transaction"),
                            identity=stable_handle("qif", "skipped", *record),
                            kind="transaction",
                        )
                        raw_splits = []
                        break
                    target = category(item.get("category", "Uncategorized"), split_amount)
                    raw_splits.append(
                        {
                            "account": target,
                            "value": -split_amount,
                            "memo": item.get("memo", ""),
                        }
                    )
                if not raw_splits:
                    continue
            else:
                target = category(fields.get("L", "Uncategorized"), amount)
                raw_splits.append({"account": target, "value": -amount})
            split_identity = tuple(
                (item["account"], str(item["value"]), item.get("memo", "")) for item in raw_splits
            )
            identity = (
                current_name,
                post_date.isoformat(),
                str(amount),
                fields.get("P", ""),
                fields.get("M", ""),
                fields.get("N", ""),
                split_identity,
            )
            occurrence = identity_counts.get(identity, 0) + 1
            identity_counts[identity] = occurrence
            handle = stable_handle("qif", "transaction", *identity, occurrence)
            family.add(handle)
            kept = sink.keep_local_categories(handle, source_account, raw_splits)
            if kept is None:
                result.observe("transaction", handle)
                result.transactions_unchanged += 1
                continue
            description = (
                fields.get("P", "").strip() or fields.get("M", "").strip() or "QIF transaction"
            )
            if not include_duplicates and db.get_transaction(handle) is None:
                new_rows.append(
                    (
                        handle,
                        source_account,
                        post_date,
                        amount,
                        description,
                        fields.get("N", ""),
                        kept,
                    )
                )
                continue
            sink.transaction(handle, post_date, description, None, fields.get("N", ""), kept)
        guards = {
            account: DuplicateGuard(db, account, family) for account in {row[1] for row in new_rows}
        }
        for handle, source_account, post_date, amount, description, number, kept in new_rows:
            if guards[source_account].claim(post_date, amount) is not None:
                result.possible_duplicates += 1
                result.skip(
                    "possible duplicate of a transaction already in this account on the "
                    "same date for the same amount",
                    description,
                    identity=handle,
                    kind="transaction",
                )
                continue
            sink.transaction(handle, post_date, description, None, number, kept)
        report("Finishing", done)
        result.finish(db, txn)
    if notify:
        db.emit("database-changed", (db,))
    LOG.info("QIF import finished: %s", result.describe())
    return result
