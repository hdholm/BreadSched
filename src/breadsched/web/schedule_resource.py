"""HTTP input and output for baseline schedules, estimates, and due occurrences.

This adapter parses browser controls (``schedule_controls``) into the shared
schedule, estimate, and due-review services' requests and translates their
results. Validation and every write stay in those services, so a rejected request
never changes the book.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from ..api.views import (
    cell_json,
    column_json,
    due_review_json,
    next_occurrence_json,
    posted_due_json,
    resolution_json,
)
from ..gen.engine import schedule
from ..gen.engine.schedule_lines import occurrence_key
from ..gen.lib import (
    InvestmentActivityKind,
    Money,
    PlanningFlowKind,
    Recurrence,
    ScheduleGrowthPolicy,
    occurrence_preview,
)
from ..gen.lib.schedule_versions import starting_version
from ..gen.services import (
    DueDecision,
    DueQuotes,
    DuplicateSchedule,
    FixedScheduleInput,
    FormulaScheduleInput,
    LegPrice,
    PostDue,
    ResolveDue,
    ResolveNext,
    SaveFixedSchedule,
)
from ..gen.services.historical_estimates import AcceptHistoricalEstimate
from ..gen.services.schedule_editing import ScheduleEditorView
from ..plugins.export.report_layout import schedule_cells, schedule_columns
from ..plugins.quotes import fetch_due_quotes
from ..presentation import price_text
from .controls import input_amount
from .schedule_controls import (
    frequency_key,
    legs_json,
    parse_additional_splits,
    parse_confirm_entered,
    parse_current,
    parse_legs,
    parse_new_version,
    parse_skipped,
    parse_versions,
    repeats_after,
    schedule_recurrence,
    shown_editor,
    simple_parts,
    timeline_json,
    versions_json,
    weekend_key,
)

if TYPE_CHECKING:
    from ..gen.lib import ScenarioSchedule, ScheduledTransaction
    from .context import Api


def _schedule_columns(table: str) -> list[dict]:
    """A list's columns, each with its key, in the order it shows them at first."""
    return [{"key": key, **column_json(column)} for key, column in schedule_columns(table)]


def _line_cells(line, today: date, *, mark_due: bool = False) -> dict:
    """Every column's cell for one row (``report_layout.schedule_cells``)."""
    if line is None:
        return {}
    cells = schedule_cells(line, today, mark_due=mark_due)
    return {key: cell_json(cell) for key, cell in cells.items()}


def scheduled(api: Api, days: int = 60) -> dict:
    """The Schedules page, from one book-server read (#358). Its lists offer every
    column the desktop's and the Dashboard's lists of schedules do (``columns``), each
    row with its ``cells`` worded as they word them."""
    view = api.book.schedules_view(days)
    today = date.today()
    definitions = []
    for editor in view.definitions:
        item, projection = editor.schedule, editor.projection
        # The main form shows the current transaction; the rest are listed by time.
        timeline, shown = shown_editor(api.book, editor)
        simple = simple_parts(shown)
        frequency = frequency_key(item.recurrence)
        editability = projection.editability
        current = item.current_occurrence(date.today())
        upcoming = view.next.get(item.handle)
        # The list prices it at the occurrence it shows, versions applied, as the
        # desktop does; ``amount`` is the current transaction's, which the editor's
        # main form edits.
        listed = schedule.listed_date(item, view.next_dates.get(item.handle))
        definitions.append(
            {
                "handle": item.handle,
                "account_linked": False,
                "linked_account": None,
                "name": item.name,
                "frequency": item.recurrence.describe(),
                "frequency_key": frequency,
                "interval": item.recurrence.interval,
                "amount": shown.schedule.amount(),
                "listed_amount": item.amount(when=listed),
                "enabled": item.enabled,
                "placeholder": item.placeholder,
                "auto": item.auto_create,
                "advance_days": item.advance_days,
                "remind_days": item.remind_days,
                # What every posting carries (schema 15).
                "num": item.num,
                "notes": item.notes,
                "tags": list(item.tags),
                "attachments": list(item.attachments),
                "next": next_occurrence_json(upcoming),
                # The occurrence its Match window opens on.
                "current_occurrence": (
                    item.occurrence_key(current) if current is not None else None
                ),
                "growth_policy": item.growth_policy.value,
                "simple": simple is not None and frequency is not None,
                "editable": editability.editable,
                "editor_mode": editability.mode.value,
                "editability_reason": editability.reason,
                "unsupported_reason": (editability.reason if not editability.editable else ""),
                "source_recurrence": item.source_recurrence,
                "category": simple["category"] if simple else None,
                "funding": simple["funding"] if simple else None,
                "planning_flow": simple["planning_flow"] if simple else None,
                "category_planning_flow": (simple["category_planning_flow"] if simple else None),
                "investment_activity": (simple["investment_activity"] if simple else None),
                "category_memo": simple["category_memo"] if simple else "",
                "funding_memo": simple["funding_memo"] if simple else "",
                "additional_splits": (simple["additional_splits"] if simple else []),
                # Every leg as the split grid shows it; a formula schedule is
                # edited there, its fixed legs (a loan's escrow) and formulas alike.
                "legs": legs_json(shown.schedule.splits, dict(view.names)),
                "variables": dict(item.variables),
                "account_handles": [split.account for split in item.splits],
                "start": item.recurrence.start.isoformat(),
                "end": (
                    item.recurrence.end.isoformat() if item.recurrence.end is not None else None
                ),
                "count": item.recurrence.count,
                "weekend": weekend_key(item.recurrence.weekend_adjust),
                **timeline_json(timeline, item, dict(view.names)),
                "estimate_evidence": item.estimate_evidence,
                "cells": _line_cells(view.lines.get(item.handle), today),
            }
        )
    for payment in view.payments:
        definitions.append(
            {
                "handle": payment.handle,
                "account_linked": True,
                "linked_account": payment.account,
                "name": payment.name,
                "frequency": payment.frequency,
                "frequency_key": "months",
                "interval": 1,
                "amount": payment.amount_due,
                "listed_amount": payment.amount_due,
                "enabled": True,
                "placeholder": False,
                "auto": False,
                "growth_policy": "none",
                "simple": False,
                "editable": True,
                "editor_mode": "account",
                "editability_reason": "",
                "unsupported_reason": "",
                "source_recurrence": None,
                "category": None,
                "funding": payment.payment_account,
                "planning_flow": None,
                "investment_activity": None,
                "category_memo": "",
                "funding_memo": "",
                "additional_splits": [],
                "account_handles": list(payment.split_accounts),
                "start": payment.next_due.isoformat(),
                "end": None,
                "count": None,
                "weekend": "none",
                "versions": [],
                "skipped": [],
                "cells": _line_cells(view.lines.get(payment.handle), today),
            }
        )
    return {
        "columns": {
            "definitions": _schedule_columns("definitions"),
            "upcoming": _schedule_columns("upcoming"),
        },
        "definitions": definitions,
        "accounts": [
            {
                "handle": account.handle,
                "name": account.name,
                "class": account.account_class.value,
                "hidden": account.hidden,
                # Investment activity applies only to these (#383).
                "investment": account.investment,
            }
            for account in view.accounts
        ],
        "upcoming": [
            {
                "date": occurrence.when,
                "name": occurrence.name,
                "amount": occurrence.amount,
                "schedule": occurrence.schedule,
                "account_linked": occurrence.account_linked,
                "linked_account": occurrence.linked_account,
                "cells": _line_cells(
                    view.occurrence_lines.get(occurrence_key(occurrence.schedule, occurrence.when)),
                    today,
                    mark_due=True,
                ),
            }
            for occurrence in view.upcoming
        ],
    }


def scheduled_draft(api: Api, payload: dict) -> dict:
    """Represent an actual as a reviewable, unsaved fixed-schedule draft."""
    reference = str(payload.get("transaction") or "")
    if not reference:
        raise KeyError(reference)
    editor = api.book.schedule_draft(reference)
    draft = editor.schedule
    simple = simple_parts(editor)
    if simple is None:
        raise ValueError("this transaction's split structure needs the desktop schedule editor")
    return {
        "handle": None,
        "name": draft.name,
        "frequency": draft.recurrence.describe(),
        # It repeats monthly from a month after the actual (#392).
        "frequency_key": frequency_key(draft.recurrence),
        "interval": draft.recurrence.interval,
        "amount": draft.amount(),
        "enabled": True,
        "placeholder": False,
        "auto": False,
        "growth_policy": draft.growth_policy.value,
        "simple": True,
        "category": simple["category"],
        "funding": simple["funding"],
        "planning_flow": simple["planning_flow"],
        "investment_activity": simple["investment_activity"],
        "category_memo": simple["category_memo"],
        "funding_memo": simple["funding_memo"],
        "additional_splits": simple["additional_splits"],
        "account_handles": [split.account for split in draft.splits],
        "start": draft.recurrence.start.isoformat(),
        # What the first due date is worked out from as the frequency changes (#517).
        "repeats_after": editor.repeats_after.isoformat() if editor.repeats_after else None,
        "end": None,
        "count": None,
        "weekend": "none",
        "versions": [],
        "skipped": [],
    }


def scheduled_first_due(_api: Api, payload: dict) -> dict:
    """The first due date of a schedule repeating a recorded transaction: one repeat
    after its date (``repeats_after``), at the frequency chosen (#517)."""
    posted = repeats_after(payload)
    if posted is None:
        raise ValueError("the recorded transaction's date is required")
    chosen = schedule_recurrence({**payload, "start": posted.isoformat(), "repeats_after": None})
    proposed = Recurrence.repeating_after(posted, chosen.period, chosen.interval)
    return {"start": proposed.start.isoformat()}


def scheduled_occurrence_options(api: Api, payload: dict) -> dict:
    """Return selectable occurrence dates for schedule exception editors."""
    recurrence = schedule_recurrence(payload)
    start = recurrence.start
    horizon = date(min(start.year + 10, 9999), 12, 31)
    result: dict[str, object] = {
        "occurrences": [item.isoformat() for item in recurrence.occurrences(horizon)[:500]]
    }
    return result


def _fixed_schedule_request(api: Api, payload: dict) -> SaveFixedSchedule:
    """The fixed-split baseline schedule an editor's fields describe."""
    handle = str(payload.get("handle") or "").strip()
    editor = api.book.schedule_editor(handle) if handle else None
    existing = editor.schedule if editor is not None else None
    current = parse_current(payload) if existing is not None else None
    if editor is not None and current is not None:
        # The form's fields were the current transaction's, not the template's.
        editor = shown_editor(api.book, editor)[1]
    existing_parts = simple_parts(editor) if editor is not None else None
    if existing is not None:
        assert editor is not None
        editability = editor.projection.editability
        if not editability.editable:
            raise ValueError(editability.reason)
        if (
            editability.mode is not schedule.ScheduleEditorMode.FIXED
            or existing_parts is None
            or frequency_key(existing.recurrence) is None
        ):
            raise ValueError("this schedule needs an editor that preserves its complete structure")

    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("schedule name is required")
    category_handle = str(payload.get("category") or "").strip()
    funding_handle = str(payload.get("funding") or "").strip()
    investment_activity_raw = str(payload.get("investment_activity") or "").strip()
    try:
        investment_activity = (
            InvestmentActivityKind(investment_activity_raw) if investment_activity_raw else None
        )
    except ValueError:
        raise ValueError("choose a valid investment activity") from None
    category_planning_flow = None
    category_ledger_direction = None
    if existing is not None and existing_parts is not None:
        raw_category_flow = existing_parts.get("category_planning_flow")
        category_planning_flow = (
            PlanningFlowKind(str(raw_category_flow)) if raw_category_flow else None
        )
        raw_direction = existing_parts.get("category_ledger_direction")
        category_ledger_direction = int(raw_direction) if raw_direction is not None else None
    if "category_planning_flow" in payload:
        raw_category_flow = str(payload.get("category_planning_flow") or "").strip()
        try:
            category_planning_flow = (
                PlanningFlowKind(raw_category_flow) if raw_category_flow else None
            )
        except ValueError:
            raise ValueError("choose a valid category planning purpose") from None
        category_ledger_direction = None
    try:
        amount = input_amount(payload, payload.get("amount") or "0")
    except (ValueError, ArithmeticError) as exc:
        raise ValueError("amount must be a valid number") from exc
    recurrence = schedule_recurrence(payload, existing)
    skipped = parse_skipped(payload, recurrence)
    # A request without versions keeps the stored ones.
    versions = (
        parse_versions(payload)
        if "versions" in payload
        else list(existing.versions)
        if existing is not None
        else []
    )

    default_growth_policy = (
        existing.growth_policy if existing is not None else ScheduleGrowthPolicy.AUTO
    )
    try:
        growth_policy = ScheduleGrowthPolicy(
            str(payload.get("growth_policy") or default_growth_policy.value)
        )
    except ValueError:
        raise ValueError("choose a valid projection growth policy") from None

    planning_flow_raw = str(payload.get("planning_flow") or "").strip()
    try:
        planning_flow = PlanningFlowKind(planning_flow_raw) if planning_flow_raw else None
    except ValueError:
        raise ValueError("choose a valid planning purpose") from None
    additional_splits = parse_additional_splits(payload)
    category_memo = (
        str(payload.get("category_memo") or "").strip()
        if "category_memo" in payload
        else str(existing_parts["category_memo"])
        if existing_parts is not None
        else ""
    )
    funding_memo = (
        str(payload.get("funding_memo") or "").strip()
        if "funding_memo" in payload
        else str(existing_parts["funding_memo"])
        if existing_parts is not None
        else ""
    )
    placeholder = bool(payload.get("placeholder", False))
    evidence = existing.estimate_evidence if existing is not None else None
    if "estimate_evidence" in payload:
        raw_evidence = payload.get("estimate_evidence")
        if raw_evidence is not None and not isinstance(raw_evidence, dict):
            raise ValueError("estimate evidence must be an object")
        evidence = raw_evidence
    enabled = existing.enabled if existing is not None else True
    if "enabled" in payload:
        if not isinstance(payload["enabled"], bool):
            raise ValueError("active status must be true or false")
        enabled = payload["enabled"]

    return SaveFixedSchedule(
        definition=FixedScheduleInput(
            name=name,
            recurrence=recurrence,
            category=category_handle,
            funding=funding_handle,
            amount=amount,
            category_planning_flow=category_planning_flow,
            funding_planning_flow=planning_flow,
            investment_activity=investment_activity,
            category_ledger_direction=category_ledger_direction,
            additional_splits=additional_splits,
            category_memo=category_memo,
            funding_memo=funding_memo,
            enabled=enabled,
            auto_create=bool(payload.get("auto", False)),
            placeholder=placeholder,
            growth_policy=growth_policy,
            versions=tuple(versions),
            skipped=tuple(skipped),
            estimate_evidence=evidence,
            advance_days=_days(payload, "advance_days"),
            remind_days=_days(payload, "remind_days"),
            **_posting_details(payload),
            current=current,
            confirm_entered=parse_confirm_entered(payload),
        ),
        existing_handle=existing.handle if existing is not None else None,
    )


def scheduled_save(api: Api, payload: dict) -> dict:
    """Create or update a fixed-split baseline schedule."""
    saved = api.book.save_fixed_schedule(_fixed_schedule_request(api, payload))
    return {"handle": saved.handle, "name": saved.name}


def scheduled_preview(api: Api, payload: dict) -> dict:
    """The upcoming occurrences of the schedule a save would store, unsaved."""
    draft = api.book.draft_fixed_schedule(_fixed_schedule_request(api, payload))
    return {"preview": preview_rows(draft, payload)}


def scheduled_version_start(api: Api, payload: dict) -> dict:
    """A new version for the schedule an editor describes, unsaved, filled in from
    what the schedule then is (``schedule_versions.starting_version``). A payload
    with ``legs`` describes a formula schedule, as its save does."""
    kind, start, month = parse_new_version(payload)
    # A version can be added before the schedule is named; the draft needs a name.
    payload = {**payload, "name": str(payload.get("name") or "").strip() or "New schedule"}
    draft = (
        api.book.draft_formula_schedule(_formula_schedule_request(api, payload))
        if "legs" in payload
        else api.book.draft_fixed_schedule(_fixed_schedule_request(api, payload))
    )
    return {"version": versions_json([starting_version(draft, kind, start, month)], _names(api))[0]}


def preview_rows(draft: ScheduledTransaction | ScenarioSchedule, payload: dict) -> list[dict]:
    """A preview from ``as_of`` (today when absent) onward, as an editor lists it."""
    raw = str(payload.get("as_of") or "").strip()
    try:
        today = date.fromisoformat(raw) if raw else date.today()
    except ValueError:
        raise ValueError("as_of must be a date") from None
    return [
        {"when": when, "amount": value, "status": status}
        for when, value, status in occurrence_preview(draft, today)
    ]


def scheduled_formula_save(api: Api, payload: dict) -> dict:
    """Save a formula schedule's legs, variables, and metadata."""
    saved = api.book.save_formula_schedule(_formula_schedule_request(api, payload))
    return {"handle": saved.handle, "name": saved.name}


def _formula_schedule_request(api: Api, payload: dict) -> FormulaScheduleInput:
    """The formula schedule an editor's fields describe."""
    handle = str(payload.get("handle") or "").strip()
    if not handle:
        raise KeyError(handle)
    existing = api.book.find_schedule(handle)
    splits = parse_legs(payload, payload.get("legs"))
    raw_variables = payload.get("variables")
    if not isinstance(raw_variables, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in raw_variables.items()
    ):
        raise ValueError("formula variables must be a name-to-value object")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("schedule name is required")
    recurrence = schedule_recurrence(payload, existing)
    try:
        growth_policy = ScheduleGrowthPolicy(
            str(payload.get("growth_policy") or existing.growth_policy.value)
        )
    except ValueError:
        raise ValueError("choose a valid projection growth policy") from None
    enabled = existing.enabled
    if "enabled" in payload:
        if not isinstance(payload["enabled"], bool):
            raise ValueError("active status must be true or false")
        enabled = payload["enabled"]
    placeholder = existing.placeholder
    if "placeholder" in payload:
        if not isinstance(payload["placeholder"], bool):
            raise ValueError("schedule kind must be a boolean estimate flag")
        placeholder = payload["placeholder"]
    auto_create = existing.auto_create
    if "auto" in payload:
        if not isinstance(payload["auto"], bool):
            raise ValueError("automatic posting status must be true or false")
        auto_create = payload["auto"]

    return FormulaScheduleInput(
        existing_handle=existing.handle,
        name=name,
        recurrence=recurrence,
        splits=tuple(splits),
        variables=raw_variables,
        enabled=enabled,
        auto_create=auto_create,
        placeholder=placeholder,
        growth_policy=growth_policy,
        skipped=tuple(parse_skipped(payload, recurrence)),
        versions=tuple(parse_versions(payload)) if "versions" in payload else None,
        advance_days=_days(payload, "advance_days"),
        remind_days=_days(payload, "remind_days"),
        **_posting_details(payload),
        current=parse_current(payload),
        confirm_entered=parse_confirm_entered(payload),
    )


def scheduled_delete(api: Api, payload: dict) -> dict:
    """Remove one definition while retaining its posted ledger history."""
    handle = str(payload.get("handle") or "").strip()
    deleted = api.book.delete_schedule(handle)
    return {"handle": deleted.handle, "name": deleted.name}


def scheduled_duplicate(api: Api, payload: dict) -> dict:
    """Save an independent exact copy, including editor-protected fields."""
    copied = api.book.duplicate_schedule(
        DuplicateSchedule(str(payload.get("handle") or ""), name=str(payload.get("name") or ""))
    )
    return {"handle": copied.handle, "name": copied.name}


def historical_estimates(
    api: Api,
    months: int = 12,
    min_active_months: int = 3,
    scenario_handle: str | None = None,
) -> dict:
    """Return reviewable category estimates inferred from closed history."""
    found = api.book.historical_estimates(months, min_active_months, scenario_handle)
    return {
        "months": months,
        "proposals": [
            {
                "key": item.key,
                "category": item.category,
                "category_name": item.category_name,
                "purpose_name": item.purpose_name,
                "funding": item.funding,
                "funding_name": item.funding_name,
                "amount": item.display_amount,
                "source_name": item.source_name,
                "destination_name": item.destination_name,
                "start": item.recurrence.start,
                "frequency": item.recurrence.describe(),
                "frequency_key": frequency_key(item.recurrence),
                "interval": item.recurrence.interval,
                "seasonal_amounts": [
                    {"month": value.month, "amount": value.amount}
                    for value in item.seasonal_amounts
                ],
                "scheduled_amount": item.scheduled_amount,
                "active_months": item.active_months,
                "transaction_count": item.transaction_count,
                "confidence": item.confidence,
                "outlier_months": item.outlier_months,
                "variability": item.variability,
                "reason": item.reason,
                "evidence": item.evidence.serialize(),
                "draft": historical_estimate_draft(draft, _names(api)),
                "planning_flow": (
                    item.planning_flow.value if item.planning_flow is not None else None
                ),
                "investment_activity": (
                    item.investment_activity.value if item.investment_activity is not None else None
                ),
            }
            for item, draft in zip(found.proposals, found.drafts, strict=True)
        ],
        "targets": [{"handle": target.handle, "name": target.name} for target in found.targets],
    }


def historical_estimate_draft(view: ScheduleEditorView, names: dict[str, str]) -> dict:
    """Translate the engine-owned draft once for every interactive client."""
    draft = view.schedule
    parts = simple_parts(view)
    if parts is None:
        raise ValueError("historical estimate draft is not safely editable")
    frequency = frequency_key(draft.recurrence)
    if frequency is None:
        raise ValueError("historical estimate cadence is not safely editable")
    return {
        "handle": None,
        "name": draft.name,
        "category": parts["category"],
        "funding": parts["funding"],
        "amount": parts["amount"],
        "category_planning_flow": parts["category_planning_flow"],
        "planning_flow": parts["planning_flow"],
        "investment_activity": parts["investment_activity"],
        "frequency": frequency,
        "frequency_key": frequency,
        "interval": draft.recurrence.interval,
        "start": draft.recurrence.start.isoformat(),
        "end": draft.recurrence.end.isoformat() if draft.recurrence.end else None,
        "count": draft.recurrence.count,
        "weekend": weekend_key(draft.recurrence.weekend_adjust),
        "enabled": True,
        "placeholder": True,
        "auto": False,
        "growth_policy": draft.growth_policy.value,
        "category_memo": parts["category_memo"],
        "funding_memo": parts["funding_memo"],
        "additional_splits": parts["additional_splits"],
        "versions": versions_json(draft.versions, names),
        "skipped": [],
        "account_handles": [parts["category"], parts["funding"]],
        "estimate_evidence": draft.estimate_evidence,
    }


def historical_estimate_accept(api: Api, payload: dict) -> dict:
    """Accept one historical proposal as a normal planning estimate."""
    months = int(payload.get("months") or 12)
    minimum = int(payload.get("min_active_months") or 3)
    proposal_key = str(payload.get("key") or "")
    category = str(payload.get("category") or "")
    scenario = str(payload.get("scenario") or "").strip() or None
    accepted = api.book.accept_historical_estimate(
        AcceptHistoricalEstimate(
            key=proposal_key,
            category=category,
            months=months,
            min_active_months=minimum,
            scenario=scenario,
        )
    )
    return {"handle": accepted.handle, "category": accepted.category_name}


def due_review(api: Api) -> dict:
    """Due, missed, and early scheduled occurrences, grouped by schedule."""
    return due_review_json(api.book.due_review())


def _leg_prices(payload: dict) -> tuple[LegPrice, ...]:
    """The share prices or shares typed for legs that buy or sell shares (#417)."""
    raw = payload.get("prices") or []
    if not isinstance(raw, list):
        raise ValueError("prices must be a list")
    found = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("each price must be an object")
        price, shares = item.get("price"), item.get("shares")
        found.append(
            LegPrice(
                str(item.get("schedule", "")),
                date.fromisoformat(str(item.get("date", ""))),
                str(item.get("account", "")),
                price=input_amount(payload, price) if price not in (None, "") else None,
                shares=input_amount(payload, shares) if shares not in (None, "") else None,
            )
        )
    return tuple(found)


def _plain(value: Money) -> str:
    """Up to six places with no trailing zeros, never in exponent form: ``12.5``."""
    return format(value.to_decimal(6).normalize(), "f")


def _fetch_quotes(api: Api, occurrences: tuple[tuple[str, date], ...]):
    from . import quote_resource

    return fetch_due_quotes(
        api.book,
        DueQuotes(occurrences),
        quote_resource.make_fetcher(quote_resource.alphavantage_key(quote_resource.settings())),
    )


def due_share_prices(api: Api, payload: dict) -> dict:
    """The legs of the occurrences about to be entered that buy or sell shares,
    after fetching any online quotes they need (#417)."""
    raw = payload.get("occurrences")
    if not isinstance(raw, list):
        raise ValueError("occurrences must be a list")
    occurrences = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("each occurrence must be an object")
        occurrences.append(
            (str(item.get("schedule", "")), date.fromisoformat(str(item.get("date", ""))))
        )
    needs, failures = _fetch_quotes(api, tuple(occurrences))
    return {
        "legs": [
            {
                "schedule": leg.schedule,
                "date": leg.when.isoformat(),
                "name": leg.name,
                "account": leg.account,
                "account_name": leg.account_name,
                "symbol": leg.mnemonic,
                "currency": leg.currency,
                "value": str(leg.value.to_decimal(2)),
                "price": price_text(leg.price) if leg.price is not None else None,
                "price_date": leg.price_date.isoformat() if leg.price_date else None,
                "price_source": leg.price_source,
                "shares": _plain(leg.shares) if leg.shares is not None else None,
            }
            for leg in needs.legs
        ],
        "failures": [{"symbol": item.symbol, "reason": item.reason} for item in failures],
    }


def due_review_resolve(api: Api, payload: dict) -> dict:
    raw = payload.get("decisions")
    if not isinstance(raw, list):
        raise ValueError("decisions must be a list")
    decisions: list[tuple[str, date, DueDecision]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("each decision must be an object")
        decisions.append(
            (
                str(item.get("schedule", "")),
                date.fromisoformat(str(item.get("date", ""))),
                DueDecision(str(item.get("decision"))),
            )
        )
    return resolution_json(
        api.book.resolve_due(ResolveDue(tuple(decisions), prices=_leg_prices(payload)))
    )


def post_scheduled(api: Api) -> dict:
    """Post every due occurrence, automatic or not, without a review.

    Online quotes are fetched first, so shares bought are priced; an occurrence
    nothing prices is left due for the review to ask about (#417).
    """
    _fetch_quotes(api, tuple((occ.schedule.handle, occ.when) for occ in api.book.due_occurrences()))
    return posted_due_json(api.book.post_due(PostDue(only_automatic=False)))


def _posting_details(payload: dict) -> dict:
    """The number, notes, and tags a schedule's postings carry; each left out keeps
    the stored value."""
    found: dict = {}
    for key in ("num", "notes"):
        value = payload.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{key} must be text")
        found[key] = value
    tags = payload.get("tags")
    if tags is not None and (
        not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags)
    ):
        raise ValueError("tags must be a list of text")
    found["tags"] = tuple(tags) if tags is not None else None
    return found


def _days(payload: dict, key: str) -> int | None:
    """An optional whole number of days; the service checks its range (#352)."""
    if key not in payload or payload[key] in (None, ""):
        return None
    raw = payload[key]
    if isinstance(raw, bool):
        raise ValueError(f"{key} must be a whole number of days")
    try:
        return int(str(raw))
    except ValueError:
        raise ValueError(f"{key} must be a whole number of days") from None


def scheduled_next(api: Api, payload: dict) -> dict:
    """Enter or skip a schedule's next occurrence before it is due (#351)."""
    raw_decision = str(payload.get("decision", ""))
    if raw_decision not in ("post", "skip"):
        raise ValueError("decision must be post or skip")
    raw_date = payload.get("date")
    when = date.fromisoformat(str(raw_date)) if raw_date else None
    request = ResolveNext(
        str(payload.get("schedule", "")),
        DueDecision(raw_decision),
        when=when,
        prices=_leg_prices(payload),
    )
    return resolution_json(api.book.resolve_next(request))


def _names(api: Api) -> dict[str, str]:
    """Every account's full name, by handle, for a draft's versions."""
    return {record.account.handle: record.full_name for record in api.book.accounts()}
