"""Commands for online quotes: fetch them, and choose where each commodity's come from."""

from __future__ import annotations

import argparse

from ..gen.services.quotes import StoreQuotes
from ..gen.utils.settings import Settings
from ..plugins.quotes import (
    OnlineQuotes,
    alphavantage_key,
    finance_quote_info,
    quote_source_choices,
)
from ..presentation import price_text
from .common import AddCommand, add_server_options, book_api, emit, table


def _fetcher() -> OnlineQuotes:
    return OnlineQuotes(alphavantage_key=alphavantage_key(Settings()) or None)


def cmd_quotes(args: argparse.Namespace) -> int:
    with book_api(args, "r" if args.dry_run else "w") as book:
        plan = book.quote_plan()
        requests = plan.requests
        if args.list:
            info = finance_quote_info()
            listed = [{"symbol": item.symbol, "source": item.source} for item in requests]
            text = (
                table([[item.symbol, item.source] for item in requests], ["symbol", "source"])
                if requests
                else "No commodity has an online quote source."
            )
            sources = list(quote_source_choices(info))
            emit(
                {
                    "requests": listed,
                    "finance_quote": {"available": info.available, "reason": info.reason},
                    "sources": sources,
                },
                args,
                f"{text}\n\n{info.reason}.\nSources: {', '.join(sources)}",
            )
            return 0
        # Fetched here, where the network is; the book server only stores them.
        fetched: tuple[list, list] = ([], [])
        if requests and plan.currency is not None:
            fetched = _fetcher().fetch(requests, plan.currency)
        quotes, failures = fetched
        request = StoreQuotes(tuple(quotes), tuple(failures), dry_run=args.dry_run)
        update = book.store_quotes(request)
        rows = [
            [
                item.symbol,
                price_text(item.value),
                item.currency,
                item.when.isoformat(),
                item.source,
                "stored"
                if item.changed and not update.dry_run
                else ("would store" if item.changed else "unchanged"),
            ]  # fmt: skip
            for item in update.stored
        ]
        lines = []
        if rows:
            lines.append(table(rows, ["symbol", "price", "in", "date", "source", ""], right={1}))
        lines.extend(f"{item.symbol} ({item.source}): {item.reason}" for item in update.failures)
        emit(
            {
                "dry_run": update.dry_run,
                "stored": [
                    {
                        "symbol": item.symbol,
                        "price": price_text(item.value),
                        "currency": item.currency,
                        "date": item.when.isoformat(),
                        "source": item.source,
                        "changed": item.changed,
                    }
                    for item in update.stored
                ],
                "failures": [
                    {"symbol": item.symbol, "source": item.source, "reason": item.reason}
                    for item in update.failures
                ],
            },
            args,
            "\n".join(lines) or "No commodity has an online quote source.",
        )
        return 1 if update.failures and not update.stored else 0


def register(add: AddCommand) -> None:
    """Add the online quote subcommands."""
    quotes = add("quotes", "Fetch online quotes for every commodity that has a quote source")
    quotes.add_argument(
        "--dry-run", action="store_true", help="fetch and show the quotes without storing them"
    )
    quotes.add_argument(
        "--list", action="store_true", help="list the commodities and their sources only"
    )
    add_server_options(quotes)
    quotes.set_defaults(func=cmd_quotes)
