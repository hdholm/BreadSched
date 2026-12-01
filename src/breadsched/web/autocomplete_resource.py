"""HTTP output for entry autocomplete proposals and the earlier-entry lists.

The adapter only translates query fields into the shared service's request and
its result into JSON. Matching and every eligibility rule stay in
``gen/services/autocomplete``, reached through the book server (``suggest_entry``,
``entry_choices``); neither writes to the book.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..gen.services.autocomplete import ENTRY_FIELDS, EntryChoices, SuggestEntry

if TYPE_CHECKING:
    from .context import Api
    from .resources import QueryParams


def entry_choices_request(query: QueryParams) -> EntryChoices:
    """What ``/api/entry/choices`` and ``/api/v1/entry/choices`` ask for."""
    request = EntryChoices(
        field=query.choice("field", ENTRY_FIELDS, "description"),
        text=query.text("text") or "",
        account=query.text("account"),
        description=query.text("description") or "",
        exclude=query.text("exclude"),
        limit=query.integer("limit", default=30, minimum=1, maximum=50) or 30,
    )
    query.finish()
    return request


def entry_choices(api: Api, query: QueryParams) -> dict[str, object]:
    """The earlier entries matching what is typed into a description, note, or memo."""
    return {"choices": list(api.book.entry_choices(entry_choices_request(query)))}


def entry_suggestion(api: Api, query: QueryParams) -> dict[str, object]:
    request = SuggestEntry(
        description=query.text("description") or "",
        account=query.text("account") or None,
    )
    query.finish()
    proposal = api.book.suggest_entry(request)
    suggestion = proposal.suggestion
    if suggestion is None:
        return {"suggestion": None}
    return {
        "suggestion": {
            "source": suggestion.source,
            "date": suggestion.when.isoformat(),
            "description": suggestion.description,
            "transfer": suggestion.transfer_account,
            "transfer_name": (
                proposal.name(suggestion.transfer_account) if suggestion.transfer_account else None
            ),
            "amount": str(suggestion.amount.to_decimal())
            if suggestion.amount is not None
            else None,
            "splits": [
                {
                    "account": split.account,
                    "account_name": proposal.name(split.account),
                    "value": str(split.value.to_decimal()),
                    "memo": split.memo,
                }
                for split in suggestion.splits
            ],
        }
    }
