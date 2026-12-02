"""Write the book as a new GnuCash book, for the desktop, browser, and command line.

Moving from BreadSched to GnuCash runs the **New GnuCash book** exporter breadlet
(``plugins/export/gnucash_book``) on the open book and returns the new book's bytes
with what it holds and what only BreadSched has (:class:`GnuCashBookFile`), so each
interface saves the file where its person chooses, on whichever computer that is,
and shows the same list of what was left out. The book is never changed.
"""

from __future__ import annotations

import base64
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ..db.sqlite import DbSQLite
from ..plug import EXPORTER, PluginManager
from .contracts import ServiceError, ServiceResult

__all__ = ["GNUCASH_BOOK_EXPORTER", "GnuCashBookFile", "gnucash_book"]

#: The exporter breadlet that writes a new GnuCash book.
GNUCASH_BOOK_EXPORTER = "gnucash-book"


@dataclass(frozen=True)
class GnuCashBookFile:
    """A new GnuCash book: its bytes (base64, so every transport carries them as
    text), a name to save it under, and what it holds and leaves out."""

    name: str
    content: str
    accounts: int = 0
    transactions: int = 0
    schedules: int = 0
    prices: int = 0
    commodities: int = 0
    left_out: tuple[str, ...] = field(default_factory=tuple)

    def data(self) -> bytes:
        return base64.b64decode(self.content)

    def summary(self) -> str:
        return (
            f"{self.accounts} accounts, {self.transactions} transactions, "
            f"{self.schedules} scheduled transactions, {self.prices} prices, and "
            f"{self.commodities} commodities"
        )

    def save(self, path: str | Path, *, replace: bool = False) -> Path:
        """Write the book to ``path``; an existing file only with ``replace``."""
        target = Path(path)
        if target.exists() and not replace:
            raise FileExistsError(f"{target} already exists")
        temporary = target.with_name(f".{target.name}.part")
        temporary.write_bytes(self.data())
        temporary.replace(target)
        return target


def gnucash_book(db: DbSQLite, name: str = "") -> ServiceResult[GnuCashBookFile]:
    """The book as a new GnuCash book, written by the exporter breadlet."""
    from ...plugins.export.gnucash_book import GnuCashExportError

    exporter = PluginManager.instance().get(EXPORTER, GNUCASH_BOOK_EXPORTER)
    if exporter is None:
        return ServiceResult.failure(ServiceError("gnucash_export.unavailable", ()))
    stem = Path(name or (db.path or "book")).stem or "book"
    with tempfile.TemporaryDirectory(prefix="breadsched-gnucash-") as folder:
        path = Path(folder) / f"{stem}.gnucash"
        try:
            result = exporter.run(db, path)
        except GnuCashExportError as error:
            return ServiceResult.failure(ServiceError(error.code, ()))
        content = base64.b64encode(path.read_bytes()).decode("ascii")
    return ServiceResult.success(
        GnuCashBookFile(
            name=path.name,
            content=content,
            accounts=result.accounts,
            transactions=result.transactions,
            schedules=result.schedules,
            prices=result.prices,
            commodities=result.commodities,
            left_out=tuple(result.left_out),
        )
    )
