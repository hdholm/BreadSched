"""Reporting- and transaction-currency identity."""

from __future__ import annotations

from ..db.sqlite import DbSQLite
from ..lib.commodity import DEFAULT_CURRENCY, DEFAULT_CURRENCY_HANDLE, Commodity

__all__ = [
    "book_currency",
    "commodity_fraction",
    "reporting_currency_handle",
    "reporting_currency_label",
    "reporting_fraction",
]


def book_currency(db: DbSQLite) -> Commodity | None:
    """The configured reporting currency, then USD, then the first currency."""
    configured = db.get_metadata("default_currency")
    if isinstance(configured, str):
        found = db.get_commodity(configured) or db.get_commodity_by_mnemonic(configured)
        if found is not None and found.is_currency:
            return found
    usd = db.get_commodity_by_mnemonic("USD")
    if usd is not None and usd.is_currency:
        return usd
    return next((commodity for commodity in db.iter_commodities() if commodity.is_currency), None)


def reporting_currency_handle(db: DbSQLite) -> str:
    """Return the reporting tag, including the stable legacy-empty fallback."""
    currency = book_currency(db)
    return currency.handle if currency is not None else DEFAULT_CURRENCY_HANDLE


def reporting_currency_label(db: DbSQLite) -> str:
    """The reporting currency's code for a chart or heading, or "" when it has none."""
    commodity = db.get_commodity(reporting_currency_handle(db))
    return commodity.mnemonic if commodity is not None else ""


def fraction_places(fraction: int) -> int:
    """The decimal places that show every multiple of 1/``fraction``: 2 for 100, 0 for 1."""
    return len(str(fraction - 1)) if fraction > 1 else 0


def commodity_fraction(db: DbSQLite, commodity: str | None) -> int:
    """Smallest exact subdivision for one commodity or the reporting currency."""
    found = db.get_commodity(commodity) if commodity is not None else book_currency(db)
    if found is not None and found.fraction > 0:
        return found.fraction
    return DEFAULT_CURRENCY.fraction


def reporting_fraction(db: DbSQLite) -> int:
    """Smallest exact subdivision of the selected reporting currency."""
    return commodity_fraction(db, reporting_currency_handle(db))
