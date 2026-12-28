"""``GET /api/find``: transactions across the book, sorted, grouped, totalled (#382),
and ``POST /api/replace/preview`` and ``/api/replace``: find and replace (#512).

Query fields are parsed by ``QueryParams``; the search, groups, and totals are the
book server's ``find`` (``services.transaction_search``), which the desktop's Find
Transactions window and the command line's ``find`` also use. A query that cannot
run is a 400 with the service's code naming the problem.

A replacement names its transactions by ``search``, the same query string
``/api/find`` takes, so both read the criteria alike. The preview lists every change;
applying sends back those chosen, each with the text it was shown to replace. The
rules and the whole write are ``services.transaction_replace``'s.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ..api.fields import text_field
from ..gen.engine.transaction_query import (
    DIRECTIONS,
    GROUPINGS,
    RECONCILED,
    SORTS,
    TransactionQuery,
)
from ..gen.lib import Money
from ..gen.services import ServiceError
from ..gen.services.transaction_replace import ReplaceChoice, ReplaceRequest, ReplaceTransactions
from ..gen.services.transaction_search import FindResult
from ..presentation import service_error_message

if TYPE_CHECKING:
    from .context import Api
    from .resources import QueryParams

__all__ = ["find", "find_json", "replace_apply", "replace_preview"]


def _amount(value: Money) -> str:
    return str(value.to_decimal())


def find_json(result: FindResult) -> dict[str, object]:
    def row(item) -> dict[str, object]:
        return {
            "transaction": item.transaction,
            "split": item.split,
            "date": item.date.isoformat(),
            "num": item.num,
            "description": item.description,
            "account": item.account,
            "account_name": item.account_name,
            "memo": item.memo,
            "amount": _amount(item.amount),
            "currency": item.currency,
            "reconcile": item.reconcile,
            "tags": list(item.tags),
        }

    def entry(item) -> dict[str, object]:
        """A found transaction with every leg, as a register shows it."""
        return {
            "transaction": item.head.transaction,
            "date": item.head.date.isoformat(),
            "num": item.head.num,
            "description": item.head.description,
            "account": item.head.account,
            "legs": [
                {
                    "split": leg.split,
                    "account": leg.account,
                    "account_name": leg.account_name,
                    "memo": leg.memo,
                    "amount": _amount(leg.amount),
                    "matched": leg.split in item.matched,
                }
                for leg in item.legs
            ],
        }

    def group(item) -> dict[str, object]:
        return {
            "key": item.key,
            "depth": item.depth,
            "rows": [row(found) for found in item.rows],
            "entries": [] if item.children else [entry(found) for found in result.entries(item)],
            "totals": {code: _amount(total) for code, total in item.totals.items()},
            # The next subtotal's groups within this one (#408).
            "children": [group(child) for child in item.children],
        }

    return {
        "groups": [group(item) for item in result.groups],
        "subtotals": list(result.query.levels),
        "totals": {code: _amount(total) for code, total in result.totals.items()},
        "splits": result.splits,
        "transactions": result.transactions,
        "options": {"sorts": list(SORTS), "groupings": list(GROUPINGS)},
    }


def _criteria(query: QueryParams) -> TransactionQuery:
    reconciled = query.choice("reconciled", tuple(RECONCILED), "any")
    request = TransactionQuery(
        text=query.text("text") or "",
        accounts=query.texts("account"),
        subaccounts=not query.flag("no_subaccounts"),
        start=query.iso_date("start"),
        end=query.iso_date("end"),
        amount=query.money("amount"),
        amount_min=query.money("min"),
        amount_max=query.money("max"),
        direction=query.choice("direction", DIRECTIONS, "any"),
        tags=query.texts("tag"),
        reconcile=RECONCILED[reconciled]
        or tuple(item for item in query.texts("reconcile") if item in ("n", "c", "y")),
        sort=query.choice("sort", SORTS, "date"),
        descending=query.flag("descending"),
        group_by=query.choice("group_by", GROUPINGS, "none"),
        # Repeated, outermost first (#408); the service refuses a repeat.
        subtotals=query.texts("subtotal"),
    )
    query.finish()
    return request


def find(api: Api, query: QueryParams) -> dict[str, object]:
    return find_json(api.book.find(_criteria(query)))


def _flag(payload: Mapping[str, Any], name: str) -> bool:
    value = payload.get(name, False)
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be true or false")
    return value


def _replacement(payload: Mapping[str, Any]) -> ReplaceRequest:
    from .resources import QueryError, QueryParams

    try:
        query = _criteria(QueryParams(text_field(payload, "search")))
    except QueryError as exc:
        raise ValueError(f"search cannot be read ({exc.code}: {', '.join(exc.fields)})") from None
    return ReplaceRequest(
        query=query,
        field=text_field(payload, "field") or "",
        find=text_field(payload, "find") or "",
        replacement=text_field(payload, "replacement") or "",
        match_case=_flag(payload, "match_case"),
        whole=_flag(payload, "whole"),
    )


def replace_preview(api: Api, payload: Mapping[str, Any]) -> dict[str, object]:
    """Every change the replacement would make; one that cannot be made says why."""
    preview = api.book.preview_replacements(_replacement(payload))
    return {
        "changes": [
            {
                "transaction": change.transaction,
                "split": change.split,
                "date": change.date.isoformat(),
                "description": change.description,
                "account_name": change.account_name,
                "amount": _amount(change.amount),
                "currency": change.currency,
                "before": change.before,
                "after": change.after,
                "problem": (
                    service_error_message(ServiceError(change.problem)) if change.problem else None
                ),
            }
            for change in preview.changes
        ]
    }


def replace_apply(api: Api, payload: Mapping[str, Any]) -> dict[str, object]:
    """Make the chosen changes as one write, or none of them."""
    raw = payload.get("choices")
    if not isinstance(raw, list) or not all(isinstance(item, dict) for item in raw):
        raise ValueError("choices must be a list of objects")
    choices = tuple(
        ReplaceChoice(
            text_field(item, "transaction") or "",
            text_field(item, "split") or "",
            text_field(item, "before") or "",
        )
        for item in raw
    )
    done = api.book.replace_transactions(ReplaceTransactions(_replacement(payload), choices))
    return {"changes": done.changes, "transactions": done.transactions}
