"""Web Plan query and response projection over the shared service, and its saved controls."""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Callable, Sequence
from datetime import date
from typing import TYPE_CHECKING

from ..api.contract import ApiError
from ..api.protocol import BookApi
from ..gen.engine.activity import PlanMeasure, PlanSettings, ReportingPeriod
from ..gen.engine.category_report import CategoryReport, PlanRow, plan_cash_chart
from ..gen.engine.completeness import combine
from ..gen.lib import AccountClass, Money
from ..gen.services import PlanComparison, PlanQuery
from ..presentation import (
    PLAN_REIMBURSABLE_HEADING,
    PLAN_SPREAD_NOTE,
    plan_goal_text,
    plan_reimbursable_text,
)
from .controls import ResourceError

if TYPE_CHECKING:
    from .context import Api


def _difference(ours: Sequence[Money | None], theirs: Sequence[Money | None]) -> list[Money | None]:
    """Ours less theirs, period by period; unknown where either is."""
    return [
        value - other if value is not None and other is not None else None
        for value, other in zip(ours, theirs, strict=True)
    ]


def _figures(row: PlanRow) -> dict[str, object]:
    """A row's values by period under each measure, and its total under each."""
    return {
        "planned": row.planned,
        "actual": row.actual,
        "variance": row.variance,
        "expected": row.expected,
        "totals": {item.value: row.total(item) for item in PlanMeasure},
    }


def _compared(row: PlanRow, other: PlanRow | None) -> dict[str, object]:
    """The compared scenario's values for ``row`` (nothing planned when it has no such
    row), and what the active scenario's differ from them by."""
    result: dict[str, object] = {}
    differences: dict[str, object] = {}
    for measure in PlanMeasure:
        ours = row.values(measure)
        theirs = other.values(measure) if other is not None else [Money(0) for _ in ours]
        result[measure.value] = theirs
        differences[f"{measure.value}_delta"] = _difference(ours, theirs)
    return {**result, **differences}


def _comparison(report: CategoryReport, compared: PlanComparison) -> dict[str, object]:
    """The scenario the Plan is compared with, row for row with the active one."""
    other = compared.report
    categories = {row.account: row for row in other.categories}
    bridges = {row.kind: row for row in other.cash_bridge}
    flows = {(row.kind, row.account): row for row in other.planning_flows}
    mortgages = {row.account: row for row in other.mortgage_payments}
    [actual_delta] = _difference(
        [report.actual_cash_through_as_of], [other.actual_cash_through_as_of]
    )
    [variance_delta] = _difference(
        [report.cash_variance_through_as_of], [other.cash_variance_through_as_of]
    )
    return {
        "handle": compared.scenario.handle,
        "name": compared.scenario.name,
        "assumption_sources": compared.assumption_sources,
        "currency_notes": list(other.currency_notes),
        # A difference is only as complete as both of its inputs (#236).
        "completeness": combine(report.completeness, other.completeness).as_dict(),
        "summary": {
            **_cash_summary(other),
            "planned_cash_delta": (
                report.activity.dated_cash_change - other.activity.dated_cash_change
            ),
            "actual_cash_delta": actual_delta,
            "variance_delta": variance_delta,
        },
        "categories": [
            {"account": row.account, **_compared(row, categories.get(row.account))}
            for row in report.categories
        ],
        "cash_bridge": [
            {"kind": row.kind.value, **_compared(row, bridges.get(row.kind))}
            for row in report.cash_bridge
        ],
        "mortgage_payments": [
            {"account": row.account, **_compared(row, mortgages.get(row.account))}
            for row in report.mortgage_payments
        ],
        "planning_flows": [
            {
                "kind": row.kind.value,
                "account": row.account,
                **_compared(row, flows.get((row.kind, row.account))),
            }
            for row in report.planning_flows
        ],
    }


def _cash_summary(report: CategoryReport) -> dict[str, object]:
    """The cash figures above the Plan's tables."""
    return {
        "planned_cash": report.activity.dated_cash_change,
        "planned_cash_through_as_of": report.planned_cash_through_as_of,
        "actual_cash": report.actual_cash_through_as_of,
        "variance": report.cash_variance_through_as_of,
        "opening_cash": report.cash_position.opening,
        "ending_cash": report.cash_position.closing,
        "minimum_cash": report.cash_position.minimum,
        "minimum_cash_date": report.cash_position.minimum_date,
    }


def _column_totals(report: CategoryReport) -> dict[str, object]:
    """Each table's totals by period and over the whole Plan, under each measure."""

    def totals(
        periods: Callable[[PlanMeasure], object], total: Callable[[PlanMeasure], object]
    ) -> dict[str, object]:
        return {
            item.value: {"periods": periods(item), "total": total(item)} for item in PlanMeasure
        }

    def of_class(account_class: AccountClass) -> dict[str, object]:
        return totals(
            lambda item: report.category_totals(account_class, item),
            lambda item: report.category_grand_total(account_class, item),
        )

    return {
        "income": of_class(AccountClass.INCOME),
        "expense": of_class(AccountClass.EXPENSE),
        "operating_net": totals(report.operating_net_totals, report.operating_net_grand_total),
        "cash_bridge": totals(report.cash_bridge_totals, report.cash_bridge_grand_total),
        "planning_flows": totals(report.planning_flow_totals, report.planning_flow_grand_total),
        "mortgage_payments": totals(
            report.mortgage_payment_totals, report.mortgage_payment_grand_total
        ),
        "net_cash": totals(report.cash_totals, report.grand_total),
    }


def plan_report(
    book: BookApi,
    start_month: str | None = None,
    through_month: str | None = None,
    period: str | None = None,
    scenario_handle: str | None = None,
    compare_handle: str | None = None,
    measure: str | None = None,
) -> dict:
    """Derived category Plan using the same event stream as the GTK view."""
    use_saved = all(
        value is None
        for value in (
            start_month,
            through_month,
            period,
            scenario_handle,
            compare_handle,
            measure,
        )
    )
    start = date.fromisoformat(f"{start_month}-01") if start_month is not None else None
    through = date.fromisoformat(f"{through_month}-01") if through_month is not None else None
    end = (
        date(through.year, through.month, monthrange(through.year, through.month)[1])
        if through is not None
        else None
    )
    try:
        plan = book.plan(
            PlanQuery(
                start=start,
                end=end,
                period=ReportingPeriod(period) if period is not None else None,
                measure=PlanMeasure(measure) if measure is not None else None,
                scenario=scenario_handle,
                compare=compare_handle,
                use_saved=use_saved,
            )
        )
    except ApiError as error:
        messages = {
            "plan.scenario.not_found": "Scenario was not found.",
            "plan.comparison.not_found": "Comparison scenario was not found.",
            "plan.start.before_book_data": "From cannot be earlier than the first book data.",
            "plan.end.before_start": "Through must be the same month as From or later.",
            "plan.end.after_maximum": "Through exceeds the supported planning horizon.",
            "plan.comparison.same": "Plan comparison must use a different scenario.",
        }
        status = 404 if error.code.endswith(".not_found") else 400
        raise ResourceError(
            status,
            error.code,
            error.fields,
            messages.get(error.code, str(error)),
        ) from None
    report = plan.report
    totals = report.activity

    return {
        "spread_note": PLAN_SPREAD_NOTE,
        "controls": {
            "from": plan.start.strftime("%Y-%m"),
            "through": plan.end.strftime("%Y-%m"),
            "minimum": plan.minimum.strftime("%Y-%m"),
            "maximum": plan.maximum.strftime("%Y-%m"),
            "period": plan.period.value,
            "measure": plan.measure.value,
            "scenario": plan.scenario.handle,
            "compare": plan.compare_handle,
            "scenarios": [{"handle": item.handle, "name": item.name} for item in plan.scenarios],
            "assumption_sources": plan.assumption_sources,
        },
        "goal_milestones": [
            {
                "goal": item.goal.handle,
                "name": item.goal.name,
                "target": item.target,
                "target_date": item.target_date,
                "overridden": item.overridden,
                "set_aside": item.set_aside,
                "spent": item.spent,
                "remaining": item.remaining,
                "text": plan_goal_text(item),
            }
            for item in plan.goal_milestones
        ],
        "reimbursable": {
            "heading": PLAN_REIMBURSABLE_HEADING,
            "categories": [
                {
                    "account": row.account,
                    "full_name": row.full_name,
                    "gross": sum(row.gross, start=Money(0)),
                    "reimbursable": row.reimbursable_total,
                    "net": sum(row.actual, start=Money(0)),
                    "text": plan_reimbursable_text(row),
                }
                for row in report.reimbursable_categories
            ],
        },
        "periods": [
            {
                "label": item.label,
                "start": item.start,
                "end": item.end,
                "completeness": item.completeness.as_dict(),
            }
            for item in totals.periods
        ],
        # Plan totals are subtotals of what converted, labelled partial (#236).
        "completeness": {
            "horizon": report.completeness.as_dict(),
            "through_as_of": report.completeness_through_as_of.as_dict(),
        },
        "summary": {
            **_cash_summary(report),
            "unresolved_expected": totals.unresolved_count,
            "unresolved_actuals": totals.unresolved_actual_count,
        },
        "chart": plan_cash_chart(report, book.reporting_currency()).as_dict(),
        "comparison": (
            _comparison(report, plan.comparison) if plan.comparison is not None else None
        ),
        "currency": {
            "as_of": report.activity.as_of,
            "conversions": [item.as_dict() for item in report.activity.conversions],
            "unconverted": [item.as_dict() for item in report.activity.unconverted],
            "notes": list(report.currency_notes),
        },
        "cash_bridge": [
            {
                "kind": row.kind.value,
                "name": row.name,
                **_figures(row),
            }
            for row in report.cash_bridge
        ],
        "categories": [
            {
                "account": row.account,
                "name": row.name,
                "full_name": row.full_name,
                "class": row.account_class.value,
                "depth": row.depth,
                **_figures(row),
                "complete": [
                    report.cell_complete(row.account, index) for index in range(len(row.planned))
                ],
            }
            for row in report.categories
        ],
        "mortgage_payments": [
            {
                "account": row.account,
                "account_name": row.account_name,
                "full_name": row.full_name,
                "name": row.name,
                **_figures(row),
            }
            for row in report.mortgage_payments
        ],
        "planning_flows": [
            {
                "kind": row.kind.value,
                "account": row.account,
                "account_name": row.account_name,
                "full_name": row.full_name,
                "name": row.name,
                **_figures(row),
            }
            for row in report.planning_flows
        ],
        "column_totals": _column_totals(report),
    }


def plan_settings_save(api: Api, payload: dict) -> dict:
    """Validate and persist the shared per-book Plan presentation."""
    result = plan_report(
        api.book,
        str(payload.get("from", "")) or None,
        str(payload.get("through", "")) or None,
        str(payload.get("period", "")) or None,
        str(payload["scenario"]) if payload.get("scenario") else None,
        str(payload["compare"]) if payload.get("compare") else None,
        str(payload.get("measure", "")) or None,
    )
    controls = result["controls"]
    start = date.fromisoformat(f"{controls['from']}-01")
    through = date.fromisoformat(f"{controls['through']}-01")
    api.book.save_plan_settings(
        PlanSettings(
            start=start,
            end=date(through.year, through.month, monthrange(through.year, through.month)[1]),
            period=ReportingPeriod(str(controls["period"])),
            measure=PlanMeasure(str(controls["measure"])),
            scenario=controls["scenario"],
            compare=(str(payload.get("compare")) if payload.get("compare") else None),
        )
    )
    return controls
