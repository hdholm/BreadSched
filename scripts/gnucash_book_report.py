"""Report what real GnuCash reads from a book, as JSON (for write-back checks).

Run with a Python that has GnuCash's own bindings (``python3-gnucash``)::

    /usr/bin/python3 scripts/gnucash_book_report.py path/to/book.gnucash

The book is opened read-only through GnuCash's engine, the way GnuCash itself
loads it. The report lists every transaction with its splits, every account with
its balance and settings, the prices, and any transaction GnuCash finds out of
balance, so a test can compare GnuCash's reading of a written book with
BreadSched's.

With ``--resave``, an XML book is also opened as GnuCash opens a file to work on, a
copy of it saved by GnuCash, and that copy's scheduled transactions (each with its
template legs) and commodities reported under ``"resaved"``: GnuCash writes back
only what it read, so a scheduled transaction it could not read is missing there.
"""

from __future__ import annotations

import gzip
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path


def _number(value) -> str:
    return f"{value.num()}/{value.denom()}"


def _reconciled_on(split) -> str:
    """The date a reconciled split was reconciled on, as GnuCash read it; else ""."""
    if split.GetReconcile() != "y":
        return ""
    found = split.GetDateReconciled()
    return found.strftime("%Y-%m-%d") if hasattr(found, "strftime") and found.year > 1970 else ""


def main(path: str, resave: bool = False) -> int:
    from gnucash import Session, SessionOpenMode, gnucash_core_c

    book_path = Path(path).resolve()
    with open(book_path, "rb") as handle:
        scheme = "sqlite3" if handle.read(16).startswith(b"SQLite format 3") else "xml"
    session = Session(f"{scheme}://{book_path}", SessionOpenMode.SESSION_READ_ONLY)
    try:
        root = session.book.get_root_account()
        transactions: dict[str, dict] = {}
        balances: dict[str, str] = {}
        imbalanced: list[str] = []
        accounts: dict[str, dict] = {}
        for account in root.get_descendants():
            name = account.get_full_name()
            balances[name] = _number(account.GetBalance())
            accounts[name] = {
                "type": gnucash_core_c.xaccAccountTypeEnumAsString(account.GetType()),
                "commodity": account.GetCommodity().get_mnemonic(),
                "code": account.GetCode() or "",
                "description": account.GetDescription() or "",
                "notes": account.GetNotes() or "",
                "placeholder": bool(account.GetPlaceholder()),
                "hidden": bool(account.GetHidden()),
            }
            for split in account.GetSplitList():
                txn = split.GetParent()
                guid = txn.GetGUID().to_string()
                if guid in transactions:
                    continue
                if not txn.GetImbalanceValue().zero_p():
                    imbalanced.append(guid)
                transactions[guid] = {
                    "date": txn.GetDate().strftime("%Y-%m-%d"),
                    "description": txn.GetDescription(),
                    "num": txn.GetNum(),
                    "notes": txn.GetNotes() or "",
                    "currency": txn.GetCurrency().get_mnemonic(),
                    "splits": sorted(
                        (
                            {
                                "guid": item.GetGUID().to_string(),
                                "account": item.GetAccount().get_full_name(),
                                "value": _number(item.GetValue()),
                                "quantity": _number(item.GetAmount()),
                                "memo": item.GetMemo(),
                                "action": item.GetAction(),
                                "reconcile": item.GetReconcile(),
                                "reconciled_on": _reconciled_on(item),
                            }
                            for item in txn.GetSplitList()
                        ),
                        key=lambda row: row["guid"],
                    ),
                }
        report = {
            "transactions": transactions,
            "balances": balances,
            "accounts": accounts,
            "imbalanced": imbalanced,
        }
    finally:
        session.end()
    if resave:
        report["resaved"] = _resaved(book_path)
    json.dump(report, sys.stdout, sort_keys=True)
    return 0


def _resaved(book_path: Path) -> dict:
    """What GnuCash writes back of an XML book it opened to work on."""
    from gnucash import Session, SessionOpenMode

    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "resaved.gnucash"
        shutil.copy(book_path, copy)
        session = Session(f"xml://{copy}", SessionOpenMode.SESSION_NORMAL_OPEN)
        try:
            session.book.get_root_account().BeginEdit()
            session.book.get_root_account().CommitEdit()
            session.save()
        finally:
            session.end()
        raw = copy.read_bytes()
    text = (gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw).decode("utf-8")
    schedules = []
    for block in re.findall(r"<gnc:schedxaction.*?</gnc:schedxaction>", text, re.S):
        schedules.append(
            {
                "name": _tag(block, "sx:name"),
                "enabled": _tag(block, "sx:enabled") == "y",
                "periods": re.findall(r"<recurrence:period_type>(.*?)<", block),
            }
        )
    formulas = re.findall(
        r"<slot:key>(debit|credit)-formula</slot:key>\s*<slot:value[^>]*>(.*?)</slot:value>",
        text,
        re.S,
    )
    return {
        "schedules": sorted(schedules, key=lambda item: item["name"]),
        "formulas": sorted(text for _kind, text in formulas if text),
        "commodities": sorted(
            f"{space}:{mnemonic}"
            for space, mnemonic in re.findall(
                r"<gnc:commodity[^>]*>\s*<cmdty:space>(.*?)</cmdty:space>\s*"
                r"<cmdty:id>(.*?)</cmdty:id>",
                text,
            )
            if space != "template"
        ),
        "prices": len(re.findall(r"<price>", text)),
    }


def _tag(block: str, tag: str) -> str:
    found = re.search(rf"<{tag}>(.*?)</{tag}>", block, re.S)
    return found.group(1) if found else ""


if __name__ == "__main__":
    arguments = sys.argv[1:]
    resave = "--resave" in arguments
    paths = [item for item in arguments if item != "--resave"]
    raise SystemExit(main(paths[0], resave=resave))
