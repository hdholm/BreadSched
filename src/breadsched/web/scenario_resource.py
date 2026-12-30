"""HTTP input and output for scenarios: assumptions, dated periods, events, drawdowns.

This adapter parses browser assumption and schedule controls and translates the
shared scenario services' results. Validation and every write stay in
``services.scenarios``, ``services.assumptions``, and ``services.schedules``, so a
rejected request never changes the book. ``management_base_scenario`` and
``assumptions_from_payload`` are also what the projection endpoints build their
detached drafts from.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from ..api.contract import ApiError
from ..api.protocol import BookApi
from ..gen.lib import (
    AccountClass,
    AssumptionPeriod,
    Assumptions,
    Drawdown,
    InvestmentActivityKind,
    Money,
    PlanningFlowKind,
    Rate,
    Scenario,
    ScheduleGrowthPolicy,
    ShortfallRule,
)
from ..gen.lib.scenario import item_key
from ..gen.lib.schedule_versions import starting_version
from ..gen.services import (
    DuplicateScenario,
    FixedScheduleInput,
    SaveBaseAssumptions,
    SaveDrawdown,
    SaveFixedScenarioSchedule,
    SaveScenarioAssumptions,
    SetInheritedItem,
    SuppressScenarioSchedule,
)
from ..gen.services.contracts import ServiceError
from ..gen.services.schedule_editing import ScenarioChangeView
from ..gen.services.schedules import RemoveScenarioSchedule
from ..presentation import service_error_message
from .controls import input_amount, input_money
from .schedule_controls import (
    frequency_key,
    parse_additional_splits,
    parse_new_version,
    parse_skipped,
    parse_versions,
    schedule_recurrence,
    simple_parts,
    versions_json,
    weekend_key,
)
from .schedule_resource import _names, preview_rows

if TYPE_CHECKING:
    from .context import Api


_MISSING = object()


def _stored(api: Api, handle: str, missing: object = _MISSING) -> Scenario:
    """A saved scenario by handle, through the book server.

    A missing one is a ``KeyError`` (a 404), or ``missing`` when one is given.
    """
    try:
        found = api.book.find_scenario(handle)
    except ApiError as exc:
        if exc.status != 404:
            raise
        if missing is _MISSING:
            raise KeyError(handle) from None
        return missing  # type: ignore[return-value]
    if found.handle != handle:
        # Found by name: the caller asked for a handle.
        if missing is _MISSING:
            raise KeyError(handle)
        return missing  # type: ignore[return-value]
    return found


def scenario_payload(scenario: Scenario, *, base: bool = False) -> dict:
    """Serialize effective assumptions and their inheritance evidence."""
    assumptions = scenario.effective_assumptions()
    return {
        "handle": None if base else scenario.handle,
        "base": base,
        "name": "Base scenario" if base else scenario.name,
        "description": "" if base else scenario.description,
        "parent_handle": None if base else scenario.parent_handle,
        "assumptions": assumptions_json(assumptions),
        "assumption_sources": scenario.assumption_sources(),
        "account_assumption_sources": scenario.account_assumption_sources(),
        "assumption_overrides": sorted(scenario.assumption_overrides),
        "periods": [] if base else _period_rows(scenario),
        "schedule_changes": 0 if base else len(scenario.effective_schedule_overrides),
        "drawdowns": (
            []
            if base
            else [
                {**drawdown_payload(item), **_origin(scenario, "drawdowns", item.handle)}
                for item in scenario.effective_drawdowns
            ]
        ),
        "left_out": {} if base else _left_out(scenario),
    }


def _origin(scenario: Scenario, kind: str, key: str) -> dict:
    """Where an effective item comes from: this scenario, or (inherited) a parent."""
    return {
        "key": key,
        "scenario_source": scenario.item_source(kind, key),
        "inherited": scenario.is_inherited(kind, key),
    }


def _period_rows(scenario: Scenario) -> list[dict]:
    """Every dated period in force: this scenario's own (with its ``index``) and
    those it inherits (``index`` null), each with its origin."""
    own = list(scenario.assumption_periods)
    rows = []
    for period in scenario.effective_assumption_periods:
        key = item_key("assumption_periods", period)
        index = next((i for i, item in enumerate(own) if item is period), None)
        origin = _origin(scenario, "assumption_periods", key)
        rows.append({"index": index, **period.serialize(), **origin})
    return rows


def _left_out(scenario: Scenario) -> dict[str, list[dict]]:
    """The inherited items the scenario leaves out, by kind, each with its key."""
    found: dict[str, list[dict]] = {}
    for kind, keys in scenario.inherited_removals.items():
        inherited = scenario.inherited_items(kind)
        items = (
            inherited
            if isinstance(inherited, dict)
            else {item_key(kind, item): item for item in inherited}
        )
        for key in sorted(keys):
            if key not in items:
                continue
            item = items[key]
            found.setdefault(kind, []).append(
                {
                    "key": key,
                    "scenario_source": scenario.inherited_source(kind, key) or "",
                    "item": (
                        drawdown_payload(item)
                        if kind == "drawdowns"
                        else item.serialize()
                        if hasattr(item, "serialize")
                        else str(item)
                    ),
                    "name": getattr(item, "name", ""),
                }
            )
    return found


def _left_out_names(api: Api, scenarios: list[Scenario]) -> dict[str, str]:
    """Names for the goals and expected reimbursements whose inherited changes some
    scenario leaves out, by handle: the goal's name, or the payer's."""
    names: dict[str, str] = {}
    for scenario in scenarios:
        for kind in ("goal_overrides", "reimbursement_overrides"):
            for key in scenario.inherited_removals.get(kind, ()):
                if key in names:
                    continue
                try:
                    names[key] = (
                        api.book.find_savings_goal(key).name
                        if kind == "goal_overrides"
                        else api.book.find_receivable(key).payer
                    )
                except ApiError:
                    continue
    return names


def scenario_event_remove(api: Api, payload: dict) -> dict:
    """Take one estimate, or change to a baseline schedule, out of a scenario."""
    request = RemoveScenarioSchedule(
        _events_handle(payload.get("handle")), str(payload.get("event") or "").strip()
    )
    api.book.remove_scenario_schedule(request)
    return scenario_events(api, request.scenario)


def scenario_inherited_set(api: Api, payload: dict) -> dict:
    """Leave out, or inherit again, one item the scenario inherits from its parent."""
    handle = str(payload.get("handle", "")).strip()
    request = SetInheritedItem(
        handle,
        str(payload.get("kind", "")),
        str(payload.get("key", "")),
        bool(payload.get("inherit")),
    )
    return scenario_payload(api.book.set_inherited_item(request))


def drawdown_payload(drawdown: Drawdown) -> dict:
    """One drawdown rule; the JSON encoder writes its amount and rate as exact text."""
    return {
        "handle": drawdown.handle,
        "account": drawdown.account,
        "into": drawdown.into,
        "start": drawdown.start.isoformat(),
        "end": drawdown.end.isoformat() if drawdown.end else None,
        "annual_amount": drawdown.annual_amount,
        "annual_rate": str(drawdown.annual_rate) if drawdown.annual_rate is not None else None,
        "escalate": drawdown.escalate,
    }


def scenarios_report(api: Api, base: Scenario) -> dict:
    """Project Base, saved scenarios, and eligible rate accounts."""
    projection_accounts: list[dict[str, object]] = []
    names = {}
    for record in api.book.accounts():
        account = record.account
        names[account.handle] = record.full_name
        if not account.takes_projection_rate:
            continue
        projection_accounts.append(
            {
                "handle": account.handle,
                "name": record.full_name,
                "class": account.account_class.value,
                "account_rate": (
                    account.liability.annual_interest
                    if account.account_class is AccountClass.LIABILITY
                    else account.investment.annual_return
                ),
            }
        )
    projection_accounts.sort(key=lambda item: str(item["name"]).casefold())
    sources, targets = api.book.drawdown_accounts()

    def choices(handles: list[str]) -> list[dict]:
        named = [{"handle": handle, "name": names.get(handle, handle)} for handle in handles]
        return sorted(named, key=lambda item: item["name"].casefold())

    saved = list(api.book.scenarios())
    return {
        "scenarios": [
            scenario_payload(base, base=True),
            *(scenario_payload(item) for item in saved),
        ],
        "left_out_names": _left_out_names(api, saved),
        "projection_accounts": projection_accounts,
        "drawdown_sources": choices(sources),
        "drawdown_targets": choices(targets),
    }


def base_scenario(assumptions: Assumptions, start: date, end: date) -> Scenario:
    scenario = Scenario(
        name="Base scenario",
        start=start,
        years=max(1, end.year - start.year + 1),
    )
    scenario.assumptions = assumptions
    return scenario


def management_base_scenario(assumptions: Assumptions) -> Scenario:
    today = date.today()
    return base_scenario(
        assumptions,
        date(today.year, 1, 1),
        date(today.year + 9, 12, 31),
    )


def per_account_rates(
    book: BookApi,
    payload: object,
    existing: Mapping[str, Decimal | Rate] | None = None,
) -> dict[str, Decimal]:
    if payload is None:
        return {
            handle: value.decimal if isinstance(value, Rate) else value
            for handle, value in (existing or {}).items()
        }
    if not isinstance(payload, dict):
        raise ValueError("per_account assumptions must be an object")
    per_account: dict[str, Decimal] = {}
    records = {record.account.handle: record for record in book.accounts()} if payload else {}
    for handle, raw_rate in payload.items():
        record = records.get(str(handle))
        if record is None:
            raise ValueError(f"unknown account assumption: {handle}")
        account = record.account
        if not account.takes_projection_rate:
            raise ValueError(
                f"account-specific projection rate is not valid for {record.full_name}"
            )
        if raw_rate is None or str(raw_rate).strip() == "":
            continue
        rate = Decimal(str(raw_rate))
        if rate < Decimal("-1") or rate > Decimal("1"):
            raise ValueError("account-specific rates must be between -1 and 1")
        per_account[account.handle] = rate
    return per_account


def assumptions_json(assumptions: Assumptions) -> dict:
    """Assumptions as the browser shows and sends them back: money as an amount."""
    data = assumptions.serialize()
    data["shortfall"]["minimum_cash"] = str(assumptions.shortfall.minimum_cash.to_decimal())
    return data


def shortfall_from_payload(payload: object, existing: ShortfallRule) -> ShortfallRule:
    """The rule for months short of cash; what is not given keeps its value."""
    if payload is None:
        return existing
    if not isinstance(payload, dict):
        raise ValueError("shortfall must be an object")
    values = existing.serialize()
    unknown = set(payload) - set(values)
    if unknown:
        raise ValueError(f"unknown shortfall setting: {', '.join(sorted(unknown))}")
    enabled = payload.get("enabled", existing.enabled)
    if not isinstance(enabled, bool):
        raise ValueError("shortfall enabled must be true or false")

    def number(name: str) -> Decimal:
        try:
            value = Decimal(str(payload[name]).strip() or "0")
        except InvalidOperation:
            raise ValueError(f"shortfall {name} must be a number") from None
        if not value.is_finite():
            raise ValueError(f"shortfall {name} must be a number")
        return value

    start = payload.get("retirement_from", values["retirement_from"])
    rule = ShortfallRule(
        enabled=enabled,
        minimum_cash=(
            Money(number("minimum_cash")) if "minimum_cash" in payload else existing.minimum_cash
        ),
        retirement_from=date.fromisoformat(str(start)) if start else None,
        **{
            name: Rate(number(name)) if name in payload else getattr(existing, name)
            for name in ("investment_tax", "retirement_tax", "borrowing_rate")
        },
    )
    if rule.problems():
        raise ValueError(service_error_message(ServiceError("assumptions.shortfall.out_of_range")))
    return rule


def assumptions_from_payload(
    book: BookApi, payload: object, existing: Assumptions | None = None
) -> Assumptions:
    if not isinstance(payload, dict):
        raise ValueError("assumptions must be an object")
    fields = (
        "income_growth",
        "expense_inflation",
        "investment_return",
        "cash_interest",
        "liability_interest",
    )
    values: dict[str, Decimal] = {}
    for field in fields:
        if field not in payload:
            raise ValueError(f"missing assumption: {field}")
        value = Decimal(str(payload[field]))
        if value < Decimal("-1") or value > Decimal("1"):
            raise ValueError(f"{field} must be between -1 and 1")
        values[field] = value
    per_account = per_account_rates(
        book,
        payload.get("per_account") if "per_account" in payload else None,
        existing.per_account if existing is not None else None,
    )
    return Assumptions(
        income_growth=values["income_growth"],
        expense_inflation=values["expense_inflation"],
        investment_return=values["investment_return"],
        cash_interest=values["cash_interest"],
        liability_interest=values["liability_interest"],
        per_account=per_account,
        shortfall=shortfall_from_payload(
            payload.get("shortfall"),
            existing.shortfall if existing is not None else ShortfallRule(),
        ),
    )


def optional_rate(value: object) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    rate = Decimal(str(value))
    if rate < Decimal("-1") or rate > Decimal("1"):
        raise ValueError("dated assumption rates must be between -1 and 1")
    return rate


def _events_handle(handle: object) -> str:
    value = str(handle or "").strip()
    if not value:
        raise ValueError("scenario event changes require a saved scenario")
    return value


def scenario_event_payload(change: ScenarioChangeView, names: dict[str, str] | None = None) -> dict:
    item = change.schedule
    simple = simple_parts(change)
    return {
        "handle": item.handle,
        "name": item.name,
        "source_schedule": item.source_schedule,
        "source_name": change.source_name,
        "key": change.key,
        "scenario_source": change.scenario_source,
        "inherited": change.inherited,
        "enabled": item.enabled,
        "growth_policy": item.growth_policy.value,
        "simple": (simple is not None and frequency_key(item.recurrence) is not None),
        "category": simple["category"] if simple else None,
        "funding": simple["funding"] if simple else None,
        "amount": simple["amount"] if simple else None,
        "planning_flow": simple["planning_flow"] if simple else None,
        "category_planning_flow": (simple["category_planning_flow"] if simple else None),
        "investment_activity": simple["investment_activity"] if simple else None,
        "additional_splits": simple["additional_splits"] if simple else [],
        "frequency": frequency_key(item.recurrence),
        "interval": item.recurrence.interval,
        "start": item.recurrence.start.isoformat(),
        "end": item.recurrence.end.isoformat() if item.recurrence.end else None,
        "count": item.recurrence.count,
        "weekend": weekend_key(item.recurrence.weekend_adjust),
        "versions": versions_json(item.versions, names or {}),
        "skipped": [when.isoformat() for when in item.skipped],
        "estimate_evidence": item.estimate_evidence,
    }


def scenarios(api: Api) -> dict:
    """Base and saved planning scenarios for the management surface."""
    return scenarios_report(api, management_base_scenario(api.book.base_assumptions()))


def scenario_save(api: Api, payload: dict) -> dict:
    handle = payload.get("handle")
    if not handle:
        base = management_base_scenario(api.book.base_assumptions())
        assumptions = assumptions_from_payload(
            api.book, payload.get("assumptions"), base.assumptions
        )
        api.book.save_base_assumptions(SaveBaseAssumptions(assumptions))
        return scenario_payload(management_base_scenario(api.book.base_assumptions()), base=True)

    scenario = _stored(api, str(handle))
    name = str(payload.get("name", "")).strip()
    if not name:
        raise ValueError("give the scenario a name first")
    duplicate = next((item for item in api.book.scenarios() if item.name == name), None)
    if duplicate is not None and duplicate.handle != scenario.handle:
        raise ValueError(f'a scenario named "{name}" already exists')
    scenario.name = name
    scenario.description = str(payload.get("description", "")).strip()
    previous = scenario.effective_assumptions()
    updated = assumptions_from_payload(api.book, payload.get("assumptions"), previous)
    if "parent_handle" in payload:
        requested_parent = payload.get("parent_handle")
        scenario.parent_handle = str(requested_parent).strip() if requested_parent else None
        scenario.inherits_base_assumptions = True
    if scenario.inherits_base_assumptions:
        requested = payload.get("assumption_overrides")
        if requested is not None:
            if not isinstance(requested, list):
                raise ValueError("assumption_overrides must be a list")
            fields = {
                "income_growth",
                "expense_inflation",
                "investment_return",
                "cash_interest",
                "liability_interest",
            }
            overrides = {str(item) for item in requested}
            if not overrides <= fields:
                raise ValueError("unknown assumption override")
            scenario.assumption_overrides = overrides
        else:
            for field in scenario.assumption_sources():
                if getattr(updated, field) != getattr(previous, field):
                    scenario.assumption_overrides.add(field)
        changed_accounts = set(updated.per_account) | set(previous.per_account)
        for account_handle in changed_accounts:
            if updated.per_account.get(account_handle) == previous.per_account.get(account_handle):
                continue
            if account_handle in updated.per_account:
                scenario.set_account_assumption_override(
                    account_handle, updated.per_account[account_handle]
                )
            else:
                scenario.inherit_account_assumption(account_handle)
    scenario.assumptions = updated
    api.book.save_scenario_assumptions(
        SaveScenarioAssumptions(scenario, existing_handle=scenario.handle)
    )
    return scenario_payload(_stored(api, scenario.handle))


def scenario_duplicate(api: Api, payload: dict) -> dict:
    handle = payload.get("handle")
    if handle:
        source = _stored(api, str(handle))
    else:
        source = management_base_scenario(api.book.base_assumptions())
    saved = api.book.duplicate_scenario(DuplicateScenario(source, from_base=not bool(handle)))
    return scenario_payload(_stored(api, saved.handle))


def scenario_delete(api: Api, payload: dict) -> dict:
    handle = str(payload.get("handle") or "").strip()
    if not handle:
        raise ValueError("Base scenario cannot be deleted")
    api.book.delete_scenario(handle)
    return {"deleted": handle}


def scenario_period_save(api: Api, payload: dict) -> dict:
    handle = str(payload.get("handle", "")).strip()
    scenario = _stored(api, handle, missing=None) if handle else None
    if scenario is None:
        raise ValueError("dated assumptions belong to a saved scenario")
    start = date.fromisoformat(str(payload.get("start", "")))
    end_value = str(payload.get("end", "")).strip()
    end = date.fromisoformat(end_value) if end_value else None
    index_value = payload.get("index")
    existing_period = None
    if index_value is not None and index_value != "":
        index = int(index_value)
        if index < 0 or index >= len(scenario.assumption_periods):
            raise ValueError("dated assumption period no longer exists")
        existing_period = scenario.assumption_periods[index]
    period = AssumptionPeriod(
        start=start,
        end=end,
        description=str(payload.get("description", "")).strip(),
        income_growth=optional_rate(payload.get("income_growth")),
        expense_inflation=optional_rate(payload.get("expense_inflation")),
        investment_return=optional_rate(payload.get("investment_return")),
        cash_interest=optional_rate(payload.get("cash_interest")),
        liability_interest=optional_rate(payload.get("liability_interest")),
        per_account=per_account_rates(
            api.book,
            payload.get("per_account") if "per_account" in payload else None,
            existing_period.per_account if existing_period is not None else None,
        ),
    )
    api.book.save_assumption_period(
        scenario.handle, period, None if existing_period is None else index
    )
    replaced = str(payload.get("inherited_key") or "")
    if replaced and replaced != item_key("assumption_periods", period):
        # An inherited period edited at other dates: this scenario's own copy
        # replaces it, so the inherited one is left out here.
        api.book.set_inherited_item(
            SetInheritedItem(scenario.handle, "assumption_periods", replaced, False)
        )
    return scenario_payload(_stored(api, scenario.handle))


def scenario_period_delete(api: Api, payload: dict) -> dict:
    handle = str(payload.get("handle", "")).strip()
    scenario = _stored(api, handle, missing=None) if handle else None
    if scenario is None:
        raise ValueError("dated assumptions belong to a saved scenario")
    key = str(payload.get("inherited_key") or "")
    if not key:
        index = int(payload.get("index", -1))
        if index < 0 or index >= len(scenario.assumption_periods):
            raise ValueError("dated assumption period no longer exists")
        key = item_key("assumption_periods", scenario.assumption_periods[index])
        api.book.delete_assumption_period(scenario.handle, index)
    # Deleting leaves the period out of this scenario entirely, the parent's too.
    inherited = {
        item_key("assumption_periods", item)
        for item in scenario.inherited_items("assumption_periods")
    }
    if key in inherited:
        api.book.set_inherited_item(
            SetInheritedItem(scenario.handle, "assumption_periods", key, False)
        )
    return scenario_payload(_stored(api, scenario.handle))


def _drawdown_rate(fraction: str, percent: str) -> Decimal | None:
    """A yearly share of the balance, as a fraction or an exact percent (4 is 0.04).

    The service checks its range.
    """
    text = percent or fraction
    if not text:
        return None
    try:
        value = Decimal(text.rstrip("%").strip())
    except InvalidOperation as exc:
        raise ValueError("the yearly share must be a number such as 4") from exc
    return (value / 100).normalize() if percent else value


def scenario_drawdown_save(api: Api, payload: dict) -> dict:
    """Add or replace one drawdown; the service validates and writes it."""
    method = str(payload.get("method") or "amount")
    if method not in {"amount", "rate"}:
        raise ValueError("choose a fixed amount or a share of the balance")
    amount_text = str(payload.get("annual_amount") or "").strip()
    rate_text = str(payload.get("annual_rate") or "").strip()
    percent_text = str(payload.get("annual_percent") or "").strip()
    end_text = str(payload.get("end") or "").strip()
    handle = str(payload.get("drawdown") or "").strip() or None
    api.book.save_drawdown(
        SaveDrawdown(
            str(payload.get("handle") or "").strip(),
            str(payload.get("account") or "").strip(),
            str(payload.get("into") or "").strip(),
            date.fromisoformat(str(payload.get("start") or "")),
            annual_amount=(
                input_money(payload, amount_text) if method == "amount" and amount_text else None
            ),
            annual_rate=_drawdown_rate(rate_text, percent_text) if method == "rate" else None,
            end=date.fromisoformat(end_text) if end_text else None,
            escalate=bool(payload.get("escalate", True)),
            handle=handle,
        ),
    )
    return scenario_payload(_stored(api, str(payload.get("handle"))))


def scenario_drawdown_delete(api: Api, payload: dict) -> dict:
    scenario_handle = str(payload.get("handle") or "").strip()
    api.book.remove_drawdown(scenario_handle, str(payload.get("drawdown") or "").strip())
    return scenario_payload(_stored(api, scenario_handle))


def scenario_events(api: Api, handle: str | None) -> dict:
    """A scenario's estimates beside the baseline, from one book-server read (#358)."""
    view = api.book.scenario_events(_events_handle(handle))
    scenario = view.scenario
    names = {account.handle: account.name for account in view.accounts}
    return {
        "scenario": {"handle": scenario.handle, "name": scenario.name},
        "accounts": [
            {
                "handle": account.handle,
                "name": account.name,
                "class": account.account_class.value,
            }
            for account in view.accounts
        ],
        "baseline": [
            {
                "handle": item.handle,
                "name": item.name,
                "growth_policy": item.growth_policy.value,
                "simple": (parts := simple_parts(editor)) is not None
                and (frequency := frequency_key(item.recurrence)) is not None,
                "category": parts["category"] if parts else None,
                "funding": parts["funding"] if parts else None,
                "amount": parts["amount"] if parts else None,
                "category_planning_flow": (parts["category_planning_flow"] if parts else None),
                "frequency": frequency if parts else None,
                "interval": item.recurrence.interval,
                "start": item.recurrence.start.isoformat(),
                "end": item.recurrence.end.isoformat() if item.recurrence.end else None,
                "count": item.recurrence.count,
                "weekend": weekend_key(item.recurrence.weekend_adjust),
                "versions": versions_json(item.versions, names),
                "skipped": [when.isoformat() for when in item.skipped],
                "estimate_evidence": item.estimate_evidence,
            }
            for editor in view.baseline
            for item in (editor.schedule,)
        ],
        "changes": [scenario_event_payload(change, names) for change in view.changes],
        "left_out": _left_out(scenario).get("schedule_overrides", []),
    }


def scenario_event_suppress(api: Api, payload: dict) -> dict:
    handle = _events_handle(payload.get("handle"))
    scenario = api.book.find_scenario(handle)
    api.book.suppress_scenario_schedule(
        SuppressScenarioSchedule(scenario.handle, str(payload.get("source_schedule", "")).strip())
    )
    return scenario_events(api, scenario.handle)


def _scenario_schedule_request(api: Api, payload: dict) -> SaveFixedScenarioSchedule:
    """The scenario schedule an editor's fields describe."""
    view = api.book.scenario_events(_events_handle(payload.get("handle")))
    scenario = view.scenario
    source_handle = str(payload.get("source_schedule") or "").strip() or None
    source_editor = (
        next((item for item in view.baseline if item.schedule.handle == source_handle), None)
        if source_handle
        else None
    )
    if source_handle and source_editor is None:
        raise KeyError(source_handle)
    source = source_editor.schedule if source_editor is not None else None
    if source_editor is not None and simple_parts(source_editor) is None:
        raise ValueError("complex schedules can only be suppressed for now")

    name = str(payload.get("name", "")).strip()
    if not name:
        raise ValueError("give the scenario estimate a name")
    category_handle = str(payload.get("category", "")).strip()
    funding_handle = str(payload.get("funding", "")).strip()
    investment_activity_raw = str(payload.get("investment_activity") or "").strip()
    try:
        investment_activity = (
            InvestmentActivityKind(investment_activity_raw) if investment_activity_raw else None
        )
    except ValueError:
        raise ValueError("choose a valid investment activity") from None
    category_planning_flow_raw = str(payload.get("category_planning_flow") or "").strip()
    try:
        category_planning_flow = (
            PlanningFlowKind(category_planning_flow_raw) if category_planning_flow_raw else None
        )
    except ValueError:
        raise ValueError("choose a valid category planning purpose") from None
    try:
        amount = abs(input_amount(payload, payload.get("amount", "")))
    except (ValueError, ArithmeticError):
        raise ValueError("enter a valid amount") from None
    recurrence = schedule_recurrence(payload)
    skipped = parse_skipped(payload, recurrence)
    planning_flow_raw = str(payload.get("planning_flow") or "").strip()
    try:
        planning_flow = PlanningFlowKind(planning_flow_raw) if planning_flow_raw else None
    except ValueError:
        raise ValueError("choose a valid planning purpose") from None
    additional_splits = parse_additional_splits(payload)
    estimate_handle = str(payload.get("estimate") or "").strip() or None
    existing_change = (
        next(
            (
                item
                for item in scenario.effective_schedule_overrides
                if item.source_schedule == source_handle and item.enabled
            ),
            None,
        )
        if source_handle is not None
        else next(
            (
                item
                for item in scenario.effective_schedule_overrides
                if item.source_schedule is None and item.handle == estimate_handle
            ),
            None,
        )
        if estimate_handle is not None
        else None
    )
    if estimate_handle is not None and source_handle is None and existing_change is None:
        raise KeyError(estimate_handle)
    default_growth_policy = (
        existing_change.growth_policy
        if existing_change is not None
        else source.growth_policy
        if source is not None
        else ScheduleGrowthPolicy.AUTO
    )
    try:
        growth_policy = ScheduleGrowthPolicy(
            str(payload.get("growth_policy") or default_growth_policy.value)
        )
    except ValueError:
        raise ValueError("choose a valid projection growth policy") from None
    return SaveFixedScenarioSchedule(
        scenario_handle=scenario.handle,
        source_schedule=source_handle,
        # An estimate being edited keeps its identity (``build_fixed_scenario_schedule``).
        current=existing_change if source_handle is None else None,
        definition=FixedScheduleInput(
            name=name,
            recurrence=recurrence,
            category=category_handle,
            funding=funding_handle,
            amount=amount,
            category_planning_flow=category_planning_flow,
            funding_planning_flow=planning_flow,
            investment_activity=investment_activity,
            additional_splits=additional_splits,
            enabled=True,
            placeholder=source.placeholder if source is not None else True,
            growth_policy=growth_policy,
            # A request without versions keeps the event's, else its schedule's.
            versions=tuple(
                parse_versions(payload)
                if "versions" in payload
                else existing_change.versions
                if existing_change is not None
                else source.versions
                if source is not None
                else ()
            ),
            skipped=tuple(skipped),
            estimate_evidence=(
                payload.get("estimate_evidence")
                if isinstance(payload.get("estimate_evidence"), dict)
                else existing_change.estimate_evidence
                if existing_change is not None
                else source.estimate_evidence
                if source is not None
                else None
            ),
        ),
    )


def scenario_event_save(api: Api, payload: dict) -> dict:
    """Save a scenario schedule through the shared service; return the scenario's events."""
    request = _scenario_schedule_request(api, payload)
    api.book.save_fixed_scenario_schedule(request)
    return scenario_events(api, request.scenario_handle)


def scenario_event_preview(api: Api, payload: dict) -> dict:
    """The upcoming occurrences of the scenario schedule a save would store, unsaved."""
    draft = api.book.draft_fixed_scenario_schedule(_scenario_schedule_request(api, payload))
    return {"preview": preview_rows(draft, payload)}


def scenario_event_version_start(api: Api, payload: dict) -> dict:
    """A new version for the scenario schedule an editor describes, unsaved."""
    kind, start, month = parse_new_version(payload)
    # A version can be added before the schedule is named; the draft needs a name.
    payload = {**payload, "name": str(payload.get("name") or "").strip() or "New schedule"}
    draft = api.book.draft_fixed_scenario_schedule(_scenario_schedule_request(api, payload))
    return {"version": versions_json([starting_version(draft, kind, start, month)], _names(api))[0]}
