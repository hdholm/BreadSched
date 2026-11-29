"""Commands over projections, scenarios, net worth history, and the dashboard."""

from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal, InvalidOperation

from ..api.protocol import BookApi
from ..gen.engine import (
    activity,
    projection,
)
from ..gen.engine import (
    dashboard as dashboard_engine,
)
from ..gen.engine.projection_bridge import month_bridges, projection_bridges
from ..gen.lib import (
    Assumptions,
    Drawdown,
    Money,
    Scenario,
)
from ..gen.lib.scenario import INHERITED_ITEM_KINDS, item_key
from ..gen.services import (
    SaveDrawdown,
    SaveScenario,
    SaveScenarioAssumptions,
    SetInheritedItem,
)
from ..presentation import (
    goal_milestone_text,
    projection_notes,
    reimbursement_outlook_text,
    runway_comparison_text,
)
from .common import (
    AddCommand,
    CommandError,
    add_server_options,
    book_api,
    emit,
    parse_date,
    table,
)


def _due_cell(item: object, as_of: date) -> str:
    """A due date, or a grouped schedule's missed range and count."""
    if isinstance(item, dashboard_engine.MissedGroup):
        return item.missed_label(as_of)
    assert isinstance(item, dashboard_engine.BillRow)
    return item.next_due.isoformat()


def _missed_json(group: dashboard_engine.MissedGroup) -> dict[str, object]:
    return {
        "name": group.name,
        "schedule": group.schedule.handle if group.schedule is not None else None,
        "frequency": group.frequency,
        "missed": group.count,
        "first_due": group.next_due,
        "last_due": group.last_due,
        "total": group.amount,
        "occurrences": [{"date": when, "amount": amount} for when, amount in group.occurrences],
    }


def cmd_net_worth(args: argparse.Namespace) -> int:
    """Show market-valued net worth at each period end through the as-of date."""
    from dataclasses import asdict

    from ..gen.engine.activity import ReportingPeriod

    start = parse_date(args.start)
    end = parse_date(args.end)
    with book_api(args, "r") as book:
        if start is None or end is None:
            raise CommandError("net-worth requires --start and --end")
        history = book.net_worth_history(
            start, end, ReportingPeriod(args.period), parse_date(args.as_of)
        )

        def money(value: Money | None) -> str:
            return "—" if value is None else value.format(parens_negative=True)

        rows = [
            [
                point.label,
                point.valued_on.isoformat(),
                money(point.assets),
                money(point.debts),
                money(point.net_worth),
                money(point.change),
                "; ".join(
                    part
                    for part in (
                        "to date" if point.partial else "",
                        f"missing quote: {', '.join(point.missing)}" if point.missing else "",
                    )
                    if part
                )
                or "—",
            ]
            for point in history.points
        ]
        text = table(
            rows,
            ["period", "valued on", "assets", "debts", "net worth", "change", "note"],
            right={2, 3, 4, 5},
        )
        # Each withheld point's evidence and corrective action (#236).
        for point in history.points:
            if not point.completeness.complete:
                text += f"\n{point.label} withheld: " + "; ".join(point.completeness.detail())
        emit(asdict(history), args, text)
        return 0


def cmd_net_worth_change(args: argparse.Namespace) -> int:
    """List the postings behind a net worth change and the market movement beside them."""
    from dataclasses import asdict

    from ..plugins.export.csv_export import export_net_worth_change

    start = parse_date(args.start)
    end = parse_date(args.end)
    with book_api(args, "r") as book:
        if start is None or end is None:
            raise CommandError("net-worth-change requires --start and --end")
        change = book.net_worth_change(start, end, parse_date(args.as_of))
        if args.csv:
            export_net_worth_change(change, args.csv)

        def money(value: Money | None) -> str:
            return "missing quote" if value is None else value.format(parens_negative=True)

        rows = [
            [
                posting.posted.isoformat(),
                posting.description,
                "; ".join(posting.accounts),
                posting.currency,
                money(posting.effect),
            ]
            for posting in change.postings
        ]
        rows += [
            ["", label, "", "", money(value)]
            for label, value in (
                (f"Opening net worth {change.opening_on.isoformat()}", change.opening),
                ("Postings", change.posted),
                ("Market and exchange-rate changes", change.revaluation),
                (f"Closing net worth {change.closing_on.isoformat()}", change.closing),
                ("Change", change.change),
            )
        ]
        text = table(rows, ["date", "description", "accounts", "currency", "effect"], right={4})
        if change.transfers:
            text += (
                f"\n{change.transfers} transfer(s) between your own accounts left out: "
                "they do not change net worth."
            )
        if change.missing:
            text += f"\nMissing quote: {', '.join(change.missing)}; totals withheld."
            text += "\n" + "\n".join(change.completeness.detail())
        emit(asdict(change), args, text)
        return 0


def cmd_project(args: argparse.Namespace) -> int:
    with book_api(args, "r") as book:
        scenario = _scenario_for(book, args)
        result = book.project(scenario)

        if args.csv:
            from ..plugins.export.csv_export import export_projection

            export_projection(result, args.csv)

        if args.monthly:
            rows = [
                [
                    row.label,
                    row.income.format(),
                    row.expense.format(),
                    row.cash_close.format(parens_negative=True),
                    row.holdings.format(),
                    row.net_worth.format(parens_negative=True),
                ]
                for row in result.rows
            ]
            text = table(
                rows,
                ["month", "income", "expense", "cash", "holdings", "net worth"],
                right={1, 2, 3, 4, 5},
            )
        else:
            years = result.year_end("net_worth")
            cash = result.year_end("cash_close")
            income = result.annual("income")
            expense = result.annual("expense")
            start_year = scenario.start.year
            text = table(
                [
                    [
                        f"Year {i + 1} ({start_year + i})",
                        income[i].format(),
                        expense[i].format(),
                        cash[i].format(parens_negative=True),
                        years[i].format(parens_negative=True),
                    ]
                    for i in range(len(years))
                ],
                ["period", "income", "expense", "cash", "net worth"],
                right={1, 2, 3, 4},
            )

        bridges = _projection_bridges(result, args.bridge) if args.bridge else None
        if bridges is not None:
            text += "\n\n" + _bridge_text(bridges[0], bridges[1])

        summary = result.summary()
        if not args.json:
            assumptions = scenario.effective_assumptions()
            print(f"Scenario: {scenario.name}  ({scenario.years} years from {scenario.start})")
            print(
                f"  income growth {assumptions.income_growth:.1%}   "
                f"expense inflation {assumptions.expense_inflation:.1%}   "
                f"investment return {assumptions.investment_return:.1%}"
            )
            print()
        milestones = [
            {**item.as_dict(), "text": goal_milestone_text(item)} for item in result.goal_milestones
        ]
        emit(
            {
                "summary": summary,
                "completeness": result.completeness,
                "rows": [
                    {**r.as_dict(), "completeness": result.month_completeness(index)}
                    for index, r in enumerate(result.rows)
                ],
                "goal_milestones": milestones,
                "runway": result.runway().as_dict(),
                "reimbursements": [
                    {**item.as_dict(), "text": reimbursement_outlook_text(item)}
                    for item in result.reimbursements
                ],
                **(
                    {
                        "bridge_period": bridges[0],
                        "bridges": [item.as_dict() for item in bridges[1]],
                    }
                    if bridges is not None
                    else {}
                ),
            },
            args,
            text,
        )

        if not args.json:
            print()
            for note in projection_notes(result):
                print(f"  {note}")
            if not result.completeness.complete:
                print(f"  {result.completeness.label}: the figures above leave out:")
                for line in result.completeness.detail():
                    print(f"    {line}")
            for warning in result.warnings:
                print(f"  warning: {warning}")
            if args.csv:
                print(f"  Wrote {args.csv}")
        return 0


def _projection_bridges(result, which: str):
    """(period label, bridges) for ``which``: "all" or a month as YYYY-MM."""
    if which == "all":
        whole = projection_bridges(result)
        if whole is None:
            raise CommandError("the projection has no months")
        first, last = result.rows[0], result.rows[-1]
        return f"{first.label} through {last.label}", whole
    index = next((row.index for row in result.rows if f"{row.month:%Y-%m}" == which), None)
    if index is None:
        raise CommandError(f"no projected month {which!r}; use YYYY-MM within the projection")
    return result.rows[index].label, month_bridges(result, index)


def _bridge_text(period: str, bridges) -> str:
    lines = [f"How the projection reconciles, {period}:"]
    for bridge in bridges:
        rows = [[term.label, term.amount.format(parens_negative=True)] for term in bridge.terms]
        rows.append(
            [
                "Unexplained",
                bridge.unexplained.format(parens_negative=True)
                + ("" if bridge.reconciles else "  (does not reconcile)"),
            ]
        )
        lines.append("")
        lines.append(table(rows, [bridge.label, "amount"], right={1}))
    return "\n".join(lines)


def _scenario_for(book: BookApi, args: argparse.Namespace) -> Scenario:
    """Load a saved scenario, or build a throwaway one from the flags."""
    if args.scenario:
        scenario = _named_scenario(book, args.scenario)
        if args.years:
            scenario.years = args.years
        return scenario

    return Scenario(
        name=args.name or "ad hoc",
        start=parse_date(args.start) or date.today().replace(day=1),
        years=args.years or 5,
        assumptions=Assumptions(
            income_growth=args.income_growth,
            expense_inflation=args.inflation,
            investment_return=args.investment_return,
            cash_interest=args.cash_interest,
        ),
    )


def _named_scenario(book: BookApi, name: str) -> Scenario:
    found = next((item for item in book.scenarios() if item.name == name), None)
    if found is None:
        raise CommandError(f"no scenario named {name!r}")
    return found


def _inherited_rows(scenario: Scenario) -> list[dict[str, object]]:
    """Every item ``scenario`` inherits, and whether it keeps, replaces, or leaves it out."""
    rows: list[dict[str, object]] = []
    for kind in INHERITED_ITEM_KINDS:
        items = scenario.inherited_items(kind)
        keys = list(items) if isinstance(items, dict) else [item_key(kind, i) for i in items]
        removed = scenario.inherited_removals.get(kind, set())
        for key in keys:
            state = (
                "left out"
                if key in removed
                else "inherited"
                if scenario.is_inherited(kind, key)
                else "replaced"
            )
            rows.append(
                {
                    "kind": kind,
                    "key": key,
                    "from": scenario.inherited_source(kind, key) or "",
                    "state": state,
                }
            )
    return rows


def _cmd_inherited(args: argparse.Namespace) -> int:
    if args.leave_out and args.inherit:
        raise CommandError("give --leave-out or --inherit, not both")
    change = args.leave_out or args.inherit
    with book_api(args, "w" if change else "r") as book:
        if not args.name:
            raise CommandError("inherited needs --name")
        scenario = _named_scenario(book, args.name)
        if change:
            kind, _sep, key = change.partition(":")
            rows = [
                row
                for row in _inherited_rows(scenario)
                if row["kind"] == kind and str(row["key"]).startswith(key)
            ]
            exact = [row for row in rows if row["key"] == key]
            if len(exact or rows) != 1:
                raise CommandError(f"no single inherited {kind} item matches {key!r}")
            (row,) = exact or rows
            scenario = book.set_inherited_item(
                SetInheritedItem(scenario.handle, kind, str(row["key"]), bool(args.inherit))
            )
        rows = _inherited_rows(scenario)
        emit(
            rows,
            args,
            table(
                [[str(r["kind"]), str(r["key"]), str(r["from"]), str(r["state"])] for r in rows],
                ["kind", "key", "from", "state"],
            )
            if rows
            else f"{scenario.name!r} inherits nothing from a parent scenario",
        )
    return 0


def cmd_scenario(args: argparse.Namespace) -> int:
    if args.action == "inherited":
        return _cmd_inherited(args)
    if args.action == "list":
        with book_api(args, "r") as book:
            scenarios = book.scenarios()
        effective = {s.handle: s.effective_assumptions() for s in scenarios}
        names: dict[str | None, str] = {
            None: "Base",
            **{s.handle: s.name for s in scenarios},
        }
        emit(
            [
                {
                    "name": s.name,
                    "parent": names.get(s.parent_handle, "Base"),
                    "years": s.years,
                    "income_growth": effective[s.handle].income_growth,
                    "expense_inflation": effective[s.handle].expense_inflation,
                    "investment_return": effective[s.handle].investment_return,
                    "assumption_sources": s.assumption_sources(),
                }
                for s in scenarios
            ],
            args,
            table(
                [
                    [
                        s.name,
                        names.get(s.parent_handle, "Base"),
                        str(s.years),
                        f"{effective[s.handle].income_growth:.1%}",
                        f"{effective[s.handle].expense_inflation:.1%}",
                        f"{effective[s.handle].investment_return:.1%}",
                    ]
                    for s in scenarios
                ],
                ["name", "parent", "years", "income", "inflation", "return"],
                right={2, 3, 4, 5},
            ),
        )
        return 0

    with book_api(args, "w") as book:
        if args.action == "save":
            existing = next((item for item in book.scenarios() if item.name == args.name), None)
            given = {
                field: value
                for field, value in (
                    ("income_growth", args.income_growth),
                    ("expense_inflation", args.inflation),
                    ("investment_return", args.investment_return),
                    ("cash_interest", args.cash_interest),
                )
                if value is not None
            }
            if existing is None and args.parent:
                # A child of Base or a saved scenario: it inherits everything, its
                # assumptions included, except the rates given here.
                parent_name = str(args.parent).strip()
                parent = (
                    None if parent_name.casefold() == "base" else _named_scenario(book, parent_name)
                )
                scenario = Scenario.derived_from_base(
                    book.base_assumptions() if parent is None else parent.effective_assumptions(),
                    name=args.name,
                    parent_handle=parent.handle if parent is not None else None,
                )
                if parent is not None:
                    scenario.start, scenario.years = parent.start, parent.years
                scenario.years = args.years or scenario.years
                scenario.start = parse_date(args.start) or scenario.start
                for field, value in given.items():
                    scenario.set_assumption_override(field, value)
            elif existing is not None and existing.inherits_base_assumptions:
                scenario = existing
                scenario.years = args.years or scenario.years
                scenario.start = parse_date(args.start) or scenario.start
                for field, value in given.items():
                    scenario.set_assumption_override(field, value)
            else:
                scenario = existing or Scenario(name=args.name)
                scenario.years = args.years or scenario.years
                scenario.start = parse_date(args.start) or scenario.start
                updated = Assumptions(
                    income_growth=args.income_growth or _ASSUMPTION_DEFAULTS["income_growth"],
                    expense_inflation=args.inflation or _ASSUMPTION_DEFAULTS["inflation"],
                    investment_return=(
                        args.investment_return or _ASSUMPTION_DEFAULTS["investment_return"]
                    ),
                    cash_interest=args.cash_interest or _ASSUMPTION_DEFAULTS["cash_interest"],
                )
                scenario.assumptions = updated
                scenario.assumption_overrides.update(
                    {
                        "income_growth",
                        "expense_inflation",
                        "investment_return",
                        "cash_interest",
                        "liability_interest",
                    }
                )
            saved = book.save_scenario_assumptions(
                SaveScenarioAssumptions(
                    scenario,
                    existing_handle=existing.handle if existing is not None else None,
                ),
            )
            emit(
                {"name": saved.name, "handle": saved.handle},
                args,
                f"Saved scenario {saved.name!r}",
            )
        elif args.action == "reparent":
            reparented = _named_scenario(book, args.name)
            parent_name = str(args.parent or "").strip()
            if not parent_name or parent_name.casefold() == "base":
                reparented.parent_handle = None
                resolved_parent = "Base"
            else:
                parent = _named_scenario(book, parent_name)
                reparented.parent_handle = parent.handle
                resolved_parent = parent.name
            reparented.inherits_base_assumptions = True
            book.save_scenario(SaveScenario(reparented, existing_handle=reparented.handle))
            emit(
                {"name": reparented.name, "parent": resolved_parent},
                args,
                f"Scenario {reparented.name!r} now inherits from {resolved_parent!r}",
            )
        elif args.action == "delete":
            book.delete_scenario(_named_scenario(book, args.name).handle)
            emit({"deleted": args.name}, args, f"Deleted scenario {args.name!r}")
        return 0


def _drawdown_json(names: dict[str, str], drawdown: Drawdown) -> dict[str, object]:
    return {
        "handle": drawdown.handle,
        "account": names.get(drawdown.account, drawdown.account),
        "into": names.get(drawdown.into, drawdown.into),
        "start": drawdown.start,
        "end": drawdown.end,
        "annual_amount": drawdown.annual_amount,
        "annual_rate": drawdown.annual_rate,
        "escalate": drawdown.escalate,
    }


def _drawdown_rate(text: str | None) -> Decimal | None:
    if text is None:
        return None
    try:
        return Decimal(text.strip().rstrip("%")) / (100 if text.strip().endswith("%") else 1)
    except InvalidOperation as exc:
        raise CommandError(f"not a rate: {text!r}") from exc


def cmd_drawdown(args: argparse.Namespace) -> int:
    with book_api(args, "r" if args.action == "list" else "w") as book:
        scenario = _named_scenario(book, args.scenario)
        names = {record.account.handle: record.full_name for record in book.accounts()}
        if args.action == "list":
            rows = [
                {
                    **_drawdown_json(names, item),
                    "scenario_source": scenario.item_source("drawdowns", item.handle),
                    "inherited": scenario.is_inherited("drawdowns", item.handle),
                }
                for item in scenario.effective_drawdowns
            ]
            emit(
                rows,
                args,
                table(
                    [
                        [
                            str(row["handle"])[:8],
                            str(row["account"]),
                            str(row["into"]),
                            str(row["start"]),
                            str(row["end"] or ""),
                            (
                                f"{row['annual_rate']:%}/yr of balance"
                                if row["annual_rate"] is not None
                                else f"{row['annual_amount']}/yr"
                                + (" + inflation" if row["escalate"] else "")
                            ),
                            str(row["scenario_source"]),
                        ]
                        for row in rows
                    ],
                    ["handle", "from", "into", "start", "end", "withdraws", "source"],
                ),
            )
            return 0
        if args.action == "remove":
            if not args.handle:
                raise CommandError("remove needs --handle")
            matches = [
                item.handle
                for item in scenario.effective_drawdowns
                if item.handle.startswith(args.handle)
            ]
            if len(matches) != 1:
                raise CommandError(f"no single drawdown matches {args.handle!r}")
            book.remove_drawdown(scenario.handle, matches[0])
            emit({"removed": matches[0]}, args, f"Removed drawdown {matches[0][:8]}")
            return 0
        if not (args.account and args.into and args.start):
            raise CommandError("save needs --account, --into and --start")
        handle = None
        if args.handle:
            matches = [
                item.handle
                for item in scenario.effective_drawdowns
                if item.handle.startswith(args.handle)
            ]
            if len(matches) != 1:
                raise CommandError(f"no single drawdown matches {args.handle!r}")
            handle = matches[0]
        start = parse_date(args.start)
        assert start is not None
        saved = book.save_drawdown(
            SaveDrawdown(
                scenario.handle,
                book.find_account(args.account).handle,
                book.find_account(args.into).handle,
                start,
                annual_amount=Money(args.annual_amount) if args.annual_amount else None,
                annual_rate=_drawdown_rate(args.annual_rate),
                end=parse_date(args.end),
                escalate=not args.level,
                handle=handle,
            ),
        )
        emit(
            _drawdown_json(names, saved),
            args,
            f"Saved drawdown {saved.handle[:8]} in {scenario.name!r}",
        )
        return 0


def cmd_compare(args: argparse.Namespace) -> int:
    with book_api(args, "r") as book:
        left_scenario = _named_scenario(book, args.base)
        right_scenario = _named_scenario(book, args.other)
        left = book.project(left_scenario)
        right = book.project(right_scenario)
        rows = projection.compare(left, right)
        yearly = [row for row in rows if (row["index"] + 1) % 12 == 0]
        emit(
            yearly,
            args,
            table(
                [
                    [
                        row["label"],
                        row["base_net_worth"].format(parens_negative=True),
                        row["other_net_worth"].format(parens_negative=True),
                        row["net_worth_delta"].format(parens_negative=True),
                        row["completeness"].label,
                    ]
                    for row in yearly
                ],
                ["month", args.base, args.other, "difference", "coverage"],
                right={1, 2, 3},
            ),
        )
        if not args.json:
            print()
            print(
                "  "
                + runway_comparison_text(
                    left_scenario.name, left.runway(), right_scenario.name, right.runway()
                )
            )
        return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    """The overview: what is owned, what is owed, and what must stay liquid."""
    with book_api(args, "r") as book:
        board = book.dashboard(parse_date(args.as_of), args.liquidity_days, args.emergency_months)
        config = board.config
        summary = board.summary()
        report = board.report_summary()

        def shown(field: str, amount: Money) -> str:
            return (
                board.unavailable_reason(field)
                if report[field] is None
                else amount.format(parens_negative=True)
            )

        if args.json:
            emit(
                {
                    "summary": report,
                    "unavailable_reasons": {
                        key: board.unavailable_reason(key)
                        for key, value in report.items()
                        if value is None
                    },
                    "missing_quotes": list(board.missing_quotes),
                    "liquid_missing_quotes": list(board.liquid_missing_quotes),
                    "completeness": board.completeness,
                    "liquid_completeness": board.liquid_completeness,
                    "coverage_notes": list(board.coverage_notes),
                    "groups": [
                        {
                            "name": g.name,
                            "path": g.path,
                            "depth": g.depth,
                            "heading": g.heading,
                            "note": g.note,
                            "members": list(g.members),
                            "kind": g.kind,
                            "total": g.report_total,
                            "value": g.report_value,
                            "debt": g.report_debt,
                            "equity": g.report_equity,
                            "loan_to_value": g.report_loan_to_value,
                            "missing_quotes": list(g.missing_quotes),
                            "completeness": g.completeness,
                            "loan_end": g.loan_end,
                            "accounts": [
                                {
                                    "name": account.name,
                                    "balance": account.total,
                                    "source": account.source,
                                    "note": account.note,
                                }
                                for account in g.accounts
                            ],
                        }
                        for g in board.groups
                    ],
                    "bills": [
                        {
                            "name": item.name,
                            "next_due": item.next_due,
                            "frequency": item.frequency,
                            "cycle_months": item.cycle_months,
                            "amount": item.amount,
                            "monthly": item.monthly,
                            "annual": item.annual,
                            "hold": item.hold(board.as_of),
                            "reserve_for": item.reserve_for,
                            "estimate": item.estimate,
                            "generated": item.generated,
                        }
                        for item in board.bills
                    ],
                    "income": [
                        {
                            "name": item.name,
                            "next_due": item.next_due,
                            "frequency": item.frequency,
                            "cycle_months": item.cycle_months,
                            "amount": item.amount,
                            "monthly": item.monthly,
                            "annual": item.annual,
                        }
                        for item in board.incomes
                    ],
                    "missed_bills": [
                        _missed_json(item)
                        for item in board.display_bills
                        if isinstance(item, dashboard_engine.MissedGroup)
                    ],
                    "missed_income": [
                        _missed_json(item)
                        for item in board.display_incomes
                        if isinstance(item, dashboard_engine.MissedGroup)
                    ],
                    # Each reimbursable expense still owed, soonest expected first (#381).
                    "reimbursables": [
                        {
                            "handle": item.receivable.handle,
                            "description": item.receivable.description,
                            "payer": item.receivable.payer,
                            "incurred": item.receivable.incurred_date,
                            "expected": item.receivable.expected_cash_date,
                            "remaining": item.remaining,
                            "status": item.status.value,
                            # Disputed or past its expected date (``reimbursable_overdue``).
                            "attention": item.status.value == "disputed"
                            or (
                                item.receivable.expected_cash_date is not None
                                and item.receivable.expected_cash_date < board.as_of
                            ),
                        }
                        for item in board.reimbursables
                    ],
                    # Which sections Configure Dashboard shows; the text output follows it.
                    "sections": dict(config.sections),
                },
                args,
            )
            return 0

        print(f"Dashboard as at {board.as_of}\n")
        rows = []
        for group in board.groups:
            group_label = f"{'  ' * group.depth}{group.name}"
            if group.note:
                group_label = f"{group_label} — {group.note}"
            loan_to_value = group.report_loan_to_value
            equity = group.report_equity
            if (
                not group.missing_quotes
                and loan_to_value is not None
                and group.report_value is not None
                and group.report_debt is not None
                and equity is not None
            ):
                rows.append(
                    [
                        group_label,
                        group.report_value.format(),
                        group.report_debt.format(),
                        equity.format(parens_negative=True),
                        f"{loan_to_value:.1%}",
                        str(group.loan_end or ""),
                    ]
                )
            else:
                rows.append(
                    [
                        group_label,
                        "",
                        "",
                        "Missing reporting-currency quote"
                        if group.missing_quotes
                        else group.total.format(parens_negative=True),
                        "",
                        str(group.loan_end or ""),
                    ]
                )
        print(
            table(
                rows,
                ["group", "value", "owed", "equity / total", "LTV", "loan end"],
                right={1, 2, 3, 4},
            )
        )

        print()
        for note in board.coverage_notes:
            print(note)
        if not board.completeness.complete:
            print("Net worth withheld: " + "; ".join(board.completeness.detail()))
        if board.coverage_notes or not board.completeness.complete:
            print()
        headline = [
            ["Net worth", shown("net_worth", summary["net_worth"])],
            ["Liquid", shown("liquid", summary["liquid"])],
            [
                f"Needed within {config.liquidity_days} days",
                summary["required_liquid"].format(parens_negative=True),
            ],
            ["Available", shown("available", summary["available"])],
            *(
                [
                    [
                        "In goal jars",
                        summary["goals_set_aside"].format()
                        + (
                            f" ({summary['goals_held'].format()} held from spendable cash)"
                            if summary["goals_held"] != summary["goals_set_aside"]
                            else ""
                        ),
                    ]
                ]
                if summary["goals_set_aside"] > 0
                else []
            ),
            *(
                [
                    [
                        "Reimbursements due",
                        summary["receivables_owed"].format()
                        + (
                            f" ({summary['receivables_attention'].format()} disputed or overdue)"
                            if summary["receivables_attention"] > 0
                            else ""
                        ),
                    ]
                ]
                if summary["receivables_owed"] > 0
                else []
            ),
            *(
                [
                    [
                        "FSA claims needing attention",
                        f"{summary['fsa_claims_attention']} (breadsched claims --attention)",
                    ]
                ]
                if summary["fsa_claims_attention"]
                else []
            ),
            [
                f"Emergency fund ({config.emergency_months} months)",
                shown("emergency_fund", summary["emergency_fund"]),
            ],
            [
                "Months covered",
                board.unavailable_reason("months_covered")
                if report["months_covered"] is None
                else f"{summary['months_covered']}",
            ],
            ["Committed outgoings, monthly", summary["monthly_outgoings"].format()],
            [
                "Outgoings including estimates, monthly",
                summary["monthly_outgoings_with_estimates"].format(),
            ],
            [
                "Committed emergency outgoings, monthly",
                summary["emergency_monthly_outgoings"].format(),
            ],
            [
                "Emergency outgoings including estimates, monthly",
                summary["emergency_monthly_outgoings_with_estimates"].format(),
            ],
            ["Committed income, monthly", summary["income_per_month"].format()],
            [
                "Income including estimates, monthly",
                summary["income_per_month_with_estimates"].format(),
            ],
        ]
        print(table(headline, ["measure", "amount"], right={1}))

        if board.bills and config.shows("bills"):
            print()
            print("Pending bills")
            display_bills = board.display_bills
            bill_rows = [
                [
                    item.name[:32],
                    _due_cell(item, board.as_of),
                    item.frequency,
                    item.amount.format(),
                    "" if item.generated else item.monthly.format(),
                    item.held.format(),
                    "" if item.generated else item.annual.format(),
                    "account" if item.generated else "",
                ]
                for item in display_bills[: args.limit]
            ]
            print(
                table(
                    bill_rows,
                    [
                        "item",
                        "due",
                        "frequency",
                        "amount",
                        "monthly",
                        "hold",
                        "annual",
                        "",
                    ],
                    right={3, 4, 5, 6},
                )
            )
            if len(display_bills) > args.limit:
                print(f"... and {len(display_bills) - args.limit} more")
        if board.incomes and config.shows("income"):
            print()
            print("Expected income")
            display_incomes = board.display_incomes
            income_rows = [
                [
                    item.name[:32],
                    _due_cell(item, board.as_of),
                    item.frequency,
                    item.amount.format(),
                    item.monthly.format(),
                    item.annual.format(),
                ]
                for item in display_incomes[: args.limit]
            ]
            print(
                table(
                    income_rows,
                    ["item", "due", "frequency", "amount", "monthly", "annual"],
                    right={3, 4, 5},
                )
            )
            if len(display_incomes) > args.limit:
                print(f"... and {len(display_incomes) - args.limit} more")
        if board.reimbursables and config.shows("reimbursables"):
            print()
            print("Pending reimbursables")
            rows = [
                [
                    (item.receivable.description or item.receivable.payer)[:32],
                    item.receivable.payer[:24],
                    str(item.receivable.expected_cash_date or "—"),
                    item.remaining.format(),
                    item.status.label,
                ]
                for item in board.reimbursables[: args.limit]
            ]
            print(table(rows, ["expense", "payer", "expected", "still owed", "status"], right={3}))
            if len(board.reimbursables) > args.limit:
                print(f"... and {len(board.reimbursables) - args.limit} more")
        return 0


#: The rates an assumption flag left out stands for, where nothing is inherited.
_ASSUMPTION_DEFAULTS = {
    "income_growth": "0.03",
    "inflation": "0.025",
    "investment_return": "0.06",
    "cash_interest": "0.01",
}


def assumption_flags(sub: argparse.ArgumentParser, *, defaults: bool = True) -> None:
    """The rate flags; without ``defaults`` a flag left out is None (not given)."""

    def default(name: str) -> str | None:
        return _ASSUMPTION_DEFAULTS[name] if defaults else None

    sub.add_argument("--income-growth", default=default("income_growth"), help="annual, e.g. 0.03")
    sub.add_argument("--inflation", default=default("inflation"), help="annual expense inflation")
    sub.add_argument(
        "--investment-return", default=default("investment_return"), help="annual, nominal"
    )
    sub.add_argument("--cash-interest", default=default("cash_interest"))


def register(add: AddCommand) -> None:
    """Add the projection subcommands."""
    project_cmd = add("project", "Run a multi-year projection")
    project_cmd.add_argument("--scenario", help="use a saved scenario")
    project_cmd.add_argument("--name", help="label for an ad hoc scenario")
    project_cmd.add_argument("--years", type=int)
    project_cmd.add_argument("--start")
    project_cmd.add_argument(
        "--monthly", action="store_true", help="month by month instead of yearly"
    )
    project_cmd.add_argument("--csv", help="also write the monthly rows to this file")
    assumption_flags(project_cmd)
    project_cmd.add_argument(
        "--bridge",
        nargs="?",
        const="all",
        metavar="YYYY-MM",
        help="show how opening balances, planned events, and interest and performance "
        "reach each closing balance (the whole projection, or one month)",
    )
    add_server_options(project_cmd)
    project_cmd.set_defaults(func=cmd_project)

    scenario = add("scenario", "Save, list, reparent or delete projection scenarios")
    scenario.add_argument("action", choices=["list", "save", "reparent", "delete", "inherited"])
    scenario.add_argument("--name")
    scenario.add_argument(
        "--leave-out",
        metavar="KIND:KEY",
        help="with inherited: leave this inherited item out of the scenario",
    )
    scenario.add_argument(
        "--inherit",
        metavar="KIND:KEY",
        help="with inherited: inherit again an item the scenario leaves out",
    )
    scenario.add_argument("--parent", help="parent scenario name, or Base")
    scenario.add_argument("--years", type=int)
    scenario.add_argument("--start")
    assumption_flags(scenario, defaults=False)
    add_server_options(scenario)
    scenario.set_defaults(func=cmd_scenario)

    drawdown = add("drawdown", "List, save or remove a scenario's retirement drawdowns")
    drawdown.add_argument("action", choices=["list", "save", "remove"])
    drawdown.add_argument("--scenario", required=True, help="saved scenario name")
    drawdown.add_argument("--account", help="holding account withdrawn from")
    drawdown.add_argument("--into", help="spendable cash account paid into")
    drawdown.add_argument("--start", help="first withdrawal; later ones fall on its day")
    drawdown.add_argument("--end", help="last day withdrawals happen")
    drawdown.add_argument("--annual-amount", help="fixed yearly amount, taken monthly")
    drawdown.add_argument("--annual-rate", help="yearly share of the balance, e.g. 0.04 or 4%%")
    drawdown.add_argument(
        "--level", action="store_true", help="do not grow a fixed amount with inflation"
    )
    drawdown.add_argument("--handle", help="drawdown to replace or remove (prefix)")
    add_server_options(drawdown)
    drawdown.set_defaults(func=cmd_drawdown)

    compare = add("compare", "Compare two saved scenarios year by year")
    compare.add_argument("base")
    compare.add_argument("other")
    add_server_options(compare)
    compare.set_defaults(func=cmd_compare)

    net_worth_cmd = add(
        "net-worth",
        "Market-valued net worth at each period end, with missing quotes named",
    )
    net_worth_cmd.add_argument("--start", required=True, help="first date (YYYY-MM-DD)")
    net_worth_cmd.add_argument("--end", required=True, help="last date (YYYY-MM-DD)")
    net_worth_cmd.add_argument(
        "--period",
        default="month",
        choices=[period.value for period in activity.ReportingPeriod],
        help="value the book at the end of each of these periods",
    )
    net_worth_cmd.add_argument(
        "--as-of",
        help="last date to value; later periods are omitted (default today)",
    )
    add_server_options(net_worth_cmd)
    net_worth_cmd.set_defaults(func=cmd_net_worth)

    net_worth_change_cmd = add(
        "net-worth-change",
        "The postings behind a net worth change, reconciled to market movement",
    )
    net_worth_change_cmd.add_argument("--start", required=True, help="first date (YYYY-MM-DD)")
    net_worth_change_cmd.add_argument("--end", required=True, help="last date (YYYY-MM-DD)")
    net_worth_change_cmd.add_argument(
        "--as-of", help="value on this date instead when --end is later (default today)"
    )
    net_worth_change_cmd.add_argument(
        "--csv", metavar="PATH", help="also write the postings and totals as CSV"
    )
    add_server_options(net_worth_change_cmd)
    net_worth_change_cmd.set_defaults(func=cmd_net_worth_change)

    dash = add("dashboard", "Overview of balances, bills and liquidity")
    dash.add_argument("--as-of")
    dash.add_argument(
        "--liquidity-days", type=int, help="days of bills that must be covered by cash"
    )
    dash.add_argument(
        "--emergency-months", type=int, help="months of outgoings the emergency fund should cover"
    )
    dash.add_argument("--limit", type=int, default=40, help="bills and income rows to list")
    add_server_options(dash)
    dash.set_defaults(func=cmd_dashboard)
