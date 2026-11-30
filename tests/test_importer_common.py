"""The statement importers' shared reading of handles, dates, and amounts."""

from __future__ import annotations

from datetime import date
from uuid import NAMESPACE_URL, uuid5

import pytest

from breadsched.gen.lib import Money
from breadsched.plugins.importer.common import numeric_date, parse_amount, stable_handle


def test_handles_are_what_every_earlier_import_made():
    """Re-importing a file finds what it made only while these stay the same."""
    for source in ("ofx", "qif", "csv"):
        assert stable_handle(source, "txn", "acct", 3, "x") == (
            uuid5(NAMESPACE_URL, f"breadsched:{source}:txn:acct|3|x").hex
        )


def test_numeric_dates_read_year_first_day_first_or_month_first():
    assert numeric_date("2026", "03", "14", day_first=False, raw="", label="d") == date(2026, 3, 14)
    assert numeric_date("14", "3", "26", day_first=True, raw="", label="d") == date(2026, 3, 14)
    assert numeric_date("3", "14", "69", day_first=False, raw="", label="d") == date(2069, 3, 14)
    assert numeric_date("3", "14", "70", day_first=False, raw="", label="d") == date(1970, 3, 14)
    with pytest.raises(ValueError, match="unrecognised QIF date '31/31/26'"):
        numeric_date("31", "31", "26", day_first=True, raw="31/31/26", label="QIF date")


def test_amounts_follow_the_files_marks():
    assert parse_amount("1.234,50", "comma", "QIF amount") == Money("1234.50")
    with pytest.raises(ValueError, match="unrecognised OFX amount 'abc'"):
        parse_amount("abc", "dot", "OFX amount")
