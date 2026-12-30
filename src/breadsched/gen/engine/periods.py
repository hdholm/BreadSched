"""The calendar periods reports group by: weeks, two weeks, months, quarters, years.

Every period of a grouping has a number that grows by one from each to the next, so
finding the period that holds a date is arithmetic rather than a search. Weeks run
Monday through Sunday. Two-week periods are counted from one fixed Monday, so a range
never moves them: the same dates always share a column.
"""

from __future__ import annotations

from datetime import date, timedelta
from enum import Enum

__all__ = ["ReportingPeriod"]

_DAYS = {"week": 7, "biweek": 14}
_MONTHS = {"month": 1, "quarter": 3, "year": 12}


class ReportingPeriod(str, Enum):
    """Calendar bucket used only to display event-driven activity."""

    WEEK = "week"
    BIWEEK = "biweek"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"

    @property
    def label(self) -> str:
        """Its name in a Group by choice."""
        return {
            ReportingPeriod.WEEK: "Week",
            ReportingPeriod.BIWEEK: "Two weeks",
            ReportingPeriod.MONTH: "Month",
            ReportingPeriod.QUARTER: "Quarter",
            ReportingPeriod.YEAR: "Year",
        }[self]

    @property
    def adjective(self) -> str:
        return {
            ReportingPeriod.WEEK: "weekly",
            ReportingPeriod.BIWEEK: "two-week",
            ReportingPeriod.MONTH: "monthly",
            ReportingPeriod.QUARTER: "quarterly",
            ReportingPeriod.YEAR: "yearly",
        }[self]

    @property
    def months(self) -> int | None:
        """How many calendar months it is, or None for one counted in days."""
        return _MONTHS.get(self.value)

    @property
    def longest(self) -> int:
        """The most days one can hold."""
        return _DAYS.get(self.value) or {1: 31, 3: 92, 12: 366}[_MONTHS[self.value]]

    def number(self, when: date) -> int:
        """The number of the period that holds ``when``."""
        days = _DAYS.get(self.value)
        if days is not None:
            # Ordinal 1, 1 January of year 1, is a Monday.
            return (when.toordinal() - 1) // days
        return (when.year * 12 + when.month - 1) // _MONTHS[self.value]

    def start(self, number: int) -> date:
        """The first day of period ``number``."""
        days = _DAYS.get(self.value)
        if days is not None:
            return date.fromordinal(number * days + 1)
        year, month = divmod(number * _MONTHS[self.value], 12)
        return date(year, month + 1, 1)

    def end(self, number: int) -> date:
        """The last day of period ``number``."""
        return self.start(number + 1) - timedelta(days=1)

    def heading(self, first: date) -> str:
        """A column's heading, from the first day it shows."""
        if self.value in _DAYS:
            return f"{first:%b} {first.day}, {first.year}"
        if self is ReportingPeriod.MONTH:
            return f"{first:%b %Y}"
        if self is ReportingPeriod.QUARTER:
            return f"Q{(first.month - 1) // 3 + 1} {first.year}"
        return str(first.year)
