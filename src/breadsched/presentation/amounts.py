"""Amounts as every interface writes them."""

from __future__ import annotations

from collections.abc import Mapping

from ..gen.lib.money import Money


def currency_totals_text(totals: Mapping[str, Money]) -> str:
    """Totals in several currencies, one per line as ``amount CODE``; zero when none.
    Find's results and the printed transaction detail both show totals this way."""
    return (
        "\n".join(
            f"{amount.format(parens_negative=True)} {code}".strip()
            for code, amount in totals.items()
        )
        or Money(0).format()
    )
