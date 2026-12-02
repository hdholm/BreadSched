"""HTTP output for moving a book to GnuCash: the book as a new GnuCash book.

The browser's **Move to GnuCash** asks the book server for the new book
(``gnucash_book``, the New GnuCash book exporter breadlet), which only the book's
owner may do, and saves the bytes it returns as a download; the list of what only
BreadSched has comes with them. Nothing here writes to the book.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .context import Api
    from .resources import QueryParams


def gnucash_book(api: Api, query: QueryParams) -> dict[str, object]:
    """The new GnuCash book: a file name, its bytes in base64, and what it holds."""
    query.finish()
    found = api.book.gnucash_book()
    return {
        "name": found.name,
        "content": found.content,
        "summary": found.summary(),
        "left_out": list(found.left_out),
        "accounts": found.accounts,
        "transactions": found.transactions,
        "schedules": found.schedules,
        "prices": found.prices,
        "commodities": found.commodities,
    }
