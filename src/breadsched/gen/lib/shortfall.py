"""What a projection does when cash runs short.

A household whose cash runs out does not go on investing, or borrow without end at
the interest its savings earn. With this rule on, a month that would end below
``minimum_cash`` first skips the contributions paid from cash, then sells
investments, and only what is still missing is **unfunded**: a debt that grows at
``borrowing_rate``. The Plan and Dashboard never apply it, so they show the shortfall
itself. The arithmetic is ``engine.projection``'s.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from .money import Money, Rate

__all__ = ["ShortfallRule"]


@dataclass(frozen=True, slots=True)
class ShortfallRule:
    enabled: bool = True
    #: Cash is kept at this amount while there is anything to sell.
    minimum_cash: Money = field(default_factory=lambda: Money(0))
    #: The part of each sale paid in tax, by the kind of account sold from.
    investment_tax: Rate = field(default_factory=lambda: Rate(0))
    retirement_tax: Rate = field(default_factory=lambda: Rate(0))
    #: Retirement accounts are sold from only on or after this date; never without one.
    retirement_from: date | None = None
    #: The yearly rate charged on what nothing covered.
    borrowing_rate: Rate = field(default_factory=lambda: Rate("0.10"))

    def problems(self) -> tuple[str, ...]:
        """The names of the settings whose values cannot be used."""
        found = []
        if self.minimum_cash < 0:
            found.append("minimum_cash")
        for name in ("investment_tax", "retirement_tax"):
            if not Decimal(0) <= getattr(self, name).decimal < Decimal(1):
                found.append(name)
        if not Decimal(0) <= self.borrowing_rate.decimal <= Decimal(1):
            found.append("borrowing_rate")
        return tuple(found)

    def serialize(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "minimum_cash": [self.minimum_cash.numerator, self.minimum_cash.denominator],
            "investment_tax": str(self.investment_tax),
            "retirement_tax": str(self.retirement_tax),
            "retirement_from": self.retirement_from.isoformat() if self.retirement_from else None,
            "borrowing_rate": str(self.borrowing_rate),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ShortfallRule:
        start = data.get("retirement_from")
        return cls(
            enabled=bool(data.get("enabled", True)),
            minimum_cash=Money(*data.get("minimum_cash", (0, 1))),
            investment_tax=Rate(data.get("investment_tax", "0")),
            retirement_tax=Rate(data.get("retirement_tax", "0")),
            retirement_from=date.fromisoformat(start) if start else None,
            borrowing_rate=Rate(data.get("borrowing_rate", "0.10")),
        )
