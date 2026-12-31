"""Printable report layouts, independent of how they are drawn.

A layout turns the engine results a view already shows (a Dashboard, a Plan
report, a Projection) into a small document of headings, summary cards, notes,
tables, and a chart. The browser print preview renders it as HTML
(``html_report``) and the desktop draws it natively through GTK printing
(``gui.printing``), so both describe the same applied view state with the same
words and numbers. Layouts never query the database or recalculate.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import zip_longest

from ...gen.engine.activity import PlanMeasure
from ...gen.engine.budget_jars import JarsReport
from ...gen.engine.category_report import CategoryReport
from ...gen.engine.chart_model import ChartModel
from ...gen.engine.completeness import Completeness, combine
from ...gen.engine.dashboard import Dashboard
from ...gen.engine.projection_result import Projection
from ...gen.engine.realized_gains import RealizedGainsReport
from ...gen.engine.schedule_lines import ScheduleLine
from ...gen.engine.setup import SetupProposal
from ...gen.engine.tax_year import TaxYearReport
from ...gen.lib.account import AccountClass
from ...gen.lib.money import Money
from ...gen.services.expense_explorer import ExpenseDrilldown, ExpenseExplorer, SpendingPoint
from ...gen.services.net_worth import NetWorthChange, NetWorthHistory
from ...gen.services.plan import PlanGoalMilestone
from ...gen.services.transaction_search import FindResult, FoundGroup
from ...presentation import (
    PLAN_REIMBURSABLE_HEADING,
    PLAN_SPREAD_NOTE,
    currency_totals_text,
    goal_status_text,
    plan_goal_text,
    plan_reimbursable_text,
    projection_goal_notes,
    reimbursement_outlook_text,
    runway_comparison_text,
    runway_lines,
    shortfall_rule_text,
)

__all__ = [
    "Card",
    "Cards",
    "Cell",
    "Column",
    "Heading",
    "Paragraph",
    "ReportDocument",
    "SCHEDULE_COLUMNS",
    "SCHEDULE_TABLES",
    "Section",
    "Table",
    "TableRow",
    "dashboard_layout",
    "schedule_cells",
    "schedule_columns",
    "schedule_table",
    "shown_table",
    "expense_explorer_layout",
    "net_worth_change_layout",
    "net_worth_history_layout",
    "money_text",
    "plan_layout",
    "projection_layout",
    "realized_gains_layout",
    "tax_year_layout",
    "budget_jars_layout",
    "setup_layout",
    "transaction_detail_layout",
    "chart_blocks",
    "chart_table",
    "ModelChart",
    "Action",
    "Actions",
    "LINK_KINDS",
    "dashboard_section_blocks",
    "signed_money_text",
]


# ------------------------------------------------------------------ model


@dataclass(frozen=True)
class Card:
    """One summary figure; ``alarm`` marks a value that needs attention.

    ``link`` is where choosing it goes on screen (see ``LINK_KINDS``)."""

    label: str
    value: str
    alarm: bool = False
    link: str = ""


#: What a document's links may name, as ``kind`` or ``kind:handle``. Each interface
#: follows them its own way (a register, a dialog, a page); printing ignores them.
LINK_KINDS = {
    "schedule": "open the scheduled transaction",
    "register": "open the account's register",
    "account": "edit the account (its payment behaviour, for a card)",
    "due-review": "review the due transactions",
    "goals": "open savings goals",
    "receivables": "open reimbursable expenses",
    "fsa-claims": "open the FSA claims",
    "report": "open a report by its key",
}


@dataclass(frozen=True)
class Action:
    """A command shown with a document on screen, such as Review due transactions."""

    label: str
    link: str


@dataclass(frozen=True)
class Actions:
    """Commands shown together; printing leaves them out."""

    items: tuple[Action, ...]


@dataclass(frozen=True)
class Cards:
    items: tuple[Card, ...]


@dataclass(frozen=True)
class Heading:
    text: str


@dataclass(frozen=True)
class Paragraph:
    """Explanatory text; a ``warning`` is drawn in the alarm colour."""

    text: str
    warning: bool = False
    bullet: bool = False


@dataclass(frozen=True)
class Column:
    label: str
    numeric: bool = False
    #: Shown until the person chooses otherwise; on paper, only shown columns print.
    shown: bool = True


@dataclass(frozen=True)
class Cell:
    """One table cell.

    ``indent`` is a nesting depth; ``note`` follows the text in a quieter style,
    and ``below`` puts it on its own line; ``hint`` is hover text on screen. Text
    may hold line breaks. ``span`` is how many columns the cell covers.
    """

    text: str
    numeric: bool = False
    negative: bool = False
    indent: int = 0
    note: str = ""
    below: bool = False
    hint: str = ""
    span: int = 1
    #: What the column sorts by on screen (a number or text); the text when None.
    sort: str | float | None = None


@dataclass(frozen=True)
class TableRow:
    """A row; ``style`` is "", "heading", "section", "total", or "grand".

    A "section" row has one cell, which spans the whole table.
    """

    cells: tuple[Cell, ...]
    style: str = ""
    #: Where choosing the row goes on screen (see ``LINK_KINDS``).
    link: str = ""


@dataclass(frozen=True)
class Table:
    columns: tuple[Column, ...]
    rows: tuple[TableRow, ...]
    #: Shown instead of the table when it has no rows.
    empty: str = ""
    #: A stable name for an interactive table: on screen its columns sort and the
    #: person chooses which show, remembered under this name. "" is a plain table.
    key: str = ""
    #: The table's name in a column chooser.
    title: str = ""


@dataclass(frozen=True)
class ModelChart:
    """A chart drawn from an engine's ``ChartModel``; ``chart_blocks`` adds its table."""

    model: ChartModel


Block = Heading | Paragraph | Cards | Table | ModelChart | Actions


@dataclass(frozen=True)
class Section:
    """Blocks printed together. ``optional`` ones print only when asked for,
    starting a new page."""

    blocks: tuple[Block, ...]
    name: str = ""
    optional: bool = False


@dataclass(frozen=True)
class ReportDocument:
    title: str
    subtitle: str
    sections: tuple[Section, ...]
    #: Label of the choice that includes optional sections, if any exist.
    optional_label: str = ""
    kind: str = field(default="")

    @property
    def has_optional(self) -> bool:
        return any(section.optional for section in self.sections)

    def text(self, *, include_optional: bool = False) -> str:
        """Every word the report prints, for tests and accessibility checks."""
        parts = [self.title, self.subtitle]
        for section in self.sections:
            if section.optional and not include_optional:
                continue
            for block in section.blocks:
                parts.extend(_block_text(block))
        return "\n".join(part for part in parts if part)


def _block_text(block: Block) -> list[str]:
    if isinstance(block, Heading):
        return [block.text]
    if isinstance(block, Paragraph):
        return [block.text]
    if isinstance(block, Cards):
        return [f"{card.label} {card.value}" for card in block.items]
    if isinstance(block, ModelChart):
        return [block.model.title, *(series.name for series in block.model.series)]
    if isinstance(block, Actions):
        return []
    if not block.rows:
        return [block.empty]
    block = shown_table(block)
    lines = [" | ".join(column.label for column in block.columns)]
    for row in block.rows:
        lines.append(
            " | ".join(f"{cell.text} {cell.note}".strip() for cell in row.cells if cell.text)
        )
    return lines


# ---------------------------------------------------------------- helpers


def money_text(value: Money | None) -> str:
    return "—" if value is None else value.format(parens_negative=True)


def signed_money_text(value: Money | None) -> str:
    if value is None:
        return "—"
    rendered = value.format(parens_negative=True)
    return f"+{rendered}" if value > 0 else rendered


def _amount(value: Money | None, *, signed: bool = False) -> Cell:
    text = signed_money_text(value) if signed else money_text(value)
    return Cell(text, numeric=True, negative=value is not None and value < 0)


def _text(text: object, **kwargs) -> Cell:
    return Cell(str(text), **kwargs)


def _columns(*specs: str) -> tuple[Column, ...]:
    """Columns from labels; a leading "#" marks a numeric column."""
    return tuple(Column(spec[1:], True) if spec.startswith("#") else Column(spec) for spec in specs)


def _notes(lines, *, warning: bool = False) -> tuple[Paragraph, ...]:
    return tuple(Paragraph(line, warning=warning) for line in lines if line)


def _completeness(coverage: Completeness, what: str) -> tuple[Paragraph, ...]:
    """A partial or withheld value's label, what it leaves out, and the fix (#236)."""
    if coverage.complete:
        return ()
    return (
        Paragraph(f"{what}: {coverage.label}.", warning=True),
        *_notes(coverage.detail(), warning=True),
    )


# -------------------------------------------------------------- Dashboard


def _cash_flow_blocks(board: Dashboard, currency: str = "") -> tuple[Block, ...]:
    """The Dashboard's cash-flow chart, under its heading, when it has anything."""
    chart = board.cash_flow_chart(currency)
    if chart.empty:
        return ()
    return (Heading(chart.title), ModelChart(chart))


def _money_sort(value: Money | None) -> float | None:
    return float(value.to_decimal()) if value is not None else None


def _summary_blocks(board: Dashboard, currency: str = "") -> tuple[Block, ...]:
    summary = board.summary()
    report = board.report_summary()

    def visible(field_name: str, value: Money) -> str:
        if report[field_name] is None:
            return board.unavailable_reason(field_name)
        return money_text(value)

    # Today's cash and what it is for is one sum, so it is one picture; without it
    # (cash that cannot be valued, or none and nothing to pay) its terms are cards.
    split = board.cash_split_chart(currency)
    cards = [Card("Net worth", visible("net_worth", summary["net_worth"]), link="report:net-worth")]
    if split.empty:
        cards += [
            Card("Cash", visible("liquid", summary["liquid"])),
            Card(
                f"Needed in {board.config.liquidity_days} days",
                money_text(summary["required_liquid"]),
            ),
            Card(
                "Free to spend",
                visible("available", summary["available"]),
                report["available"] is not None and summary["available"] < 0,
            ),
        ]
    cards += [
        Card(
            f"Emergency target ({board.config.emergency_months} mo)",
            visible("emergency_fund", summary["emergency_fund"]),
        ),
        Card(
            "Monthly needs",
            money_text(summary["emergency_monthly_outgoings_with_estimates"]),
        ),
        Card(
            "Months covered",
            f"{summary['months_covered']:g}"
            if report["months_covered"] is not None
            else board.unavailable_reason("months_covered"),
            report["months_covered"] is not None
            and summary["months_covered"] < board.config.emergency_months,
        ),
    ]
    if report["emergency_shortfall"] is not None and summary["emergency_shortfall"] > 0:
        cards.append(Card("Short of the target", money_text(summary["emergency_shortfall"]), True))
    if summary["receivables_owed"] > 0:
        owed = money_text(summary["receivables_owed"])
        if summary["receivables_attention"] > 0:
            owed += f" ({money_text(summary['receivables_attention'])} disputed or overdue)"
        cards.append(
            Card(
                "Reimbursements due",
                owed,
                summary["receivables_attention"] > 0,
                link="receivables",
            )
        )
    if summary["fsa_claims_attention"]:
        cards.append(
            Card(
                "FSA claims needing attention",
                str(summary["fsa_claims_attention"]),
                True,
                link="fsa-claims",
            )
        )
    if summary["goals_set_aside"] > 0:
        goals_value = money_text(summary["goals_set_aside"])
        if summary["goals_held"] != summary["goals_set_aside"]:
            goals_value += f" ({money_text(summary['goals_held'])} of it kept out of Free to spend)"
        cards.append(Card("In goal jars", goals_value, link="goals"))
    return (
        *(() if split.empty else (Heading(split.title), ModelChart(split))),
        Cards(tuple(cards)),
        *_notes(board.coverage_notes),
        *_completeness(board.completeness, "Net worth"),
        *(
            _completeness(board.liquid_completeness, "Liquid cash")
            if board.liquid_completeness.excluded != board.completeness.excluded
            else ()
        ),
    )


def _groups_blocks(board: Dashboard) -> tuple[Block, ...]:
    rows = []
    for group in board.groups:
        ratio = group.report_loan_to_value
        total = group.report_equity if group.report_equity is not None else group.report_total
        # A group of liabilities only owes: its total is under Owed, not Equity.
        owes = group.kind == "liability" and group.value is None
        owed = total if owes else group.report_debt
        if owes:
            total = None
        hint = "\n".join(
            [
                group.path or group.name,
                *([group.note] if group.note else []),
                *group.members,
                *group.completeness.detail(),
            ]
        )
        rows.append(
            TableRow(
                (
                    Cell(
                        group.name,
                        indent=group.depth,
                        note=f"— {group.note}" if group.note else "",
                        hint=hint,
                    ),
                    _amount(group.report_value),
                    _amount(owed),
                    _amount(total) if not owes else _text(""),
                    Cell(f"{ratio:.1%}" if ratio is not None else "", numeric=True),
                    _text(group.loan_end or ""),
                ),
                "heading" if group.heading else "",
            )
        )
        # Each account in the group, under it, with its own balance; an asset with
        # its linked loans in the group shows what they owe, its equity, and LTV.
        for account in group.accounts:
            withheld = bool(account.missing_quotes)
            debt = None if withheld else account.debt
            equity = None if withheld else account.equity
            ratio = None if withheld else account.loan_to_value
            rows.append(
                TableRow(
                    (
                        Cell(
                            account.name,
                            indent=group.depth + 1,
                            hint="\n".join(
                                [
                                    account.note,
                                    *account.members,
                                    *(f"Loan: {loan}" for loan in account.loans),
                                ]
                            ).strip(),
                        ),
                        # A liability's balance is what it owes; anything else's is
                        # its value.
                        _text("") if account.liability else _amount(account.total),
                        _amount(account.total)
                        if account.liability
                        else _amount(debt)
                        if account.loans
                        else _text(""),
                        _amount(equity) if account.loans else _text(""),
                        Cell(f"{ratio:.1%}" if ratio is not None else "", numeric=True),
                        _text(account.loan_end or ""),
                    )
                )
            )
    return (
        Heading("Balances"),
        Table(
            _columns("Group", "#Value", "#Owed", "#Equity / total", "#LTV", "Loan end"),
            tuple(rows),
            empty="No Dashboard groups are configured.",
        ),
    )


def _item_link(item) -> str:
    """A bill or income row goes to its schedule, else its account."""
    if item.schedule is not None:
        return f"schedule:{item.schedule.handle}"
    if item.account is None:
        return ""
    # A card's payment row is generated from the card: its behaviour is the account's.
    return f"account:{item.account}" if item.generated else f"register:{item.account}"


def _money_cell(value: Money | None) -> Cell:
    cell = _amount(value)
    return Cell(cell.text, numeric=True, negative=cell.negative, sort=_money_sort(value))


def _due_actions(board: Dashboard) -> tuple[Block, ...]:
    due = any(
        item.days_until(board.as_of) <= 0 for item in (*board.display_bills, *board.display_incomes)
    )
    return (Actions((Action("Review due transactions…", "due-review"),)),) if due else ()


# ------------------------------------------------------- lists of schedules

#: Every column a list of schedules can show, in the order a list adds the ones it
#: does not show at first: ``(key, label, numeric)``. The Dashboard's pending bills and
#: expected income and the Scheduled lists, in the desktop and the browser, all
#: choose from these, and ``schedule_cells`` words each the same way everywhere.
SCHEDULE_COLUMNS: tuple[tuple[str, str, bool], ...] = (
    ("name", "Name", False),
    ("due", "Due", False),
    ("due_in", "Due in", False),
    ("frequency", "Frequency", False),
    ("amount", "Amount", True),
    ("monthly", "Monthly", True),
    ("held", "In the jar", True),
    ("annual", "Annual", True),
    ("kind", "Kind", False),
    ("last_paid", "Last paid", False),
    ("last_amount", "Last amount", True),
    ("paid_from", "Paid from", False),
    ("paid_to", "Paid to", False),
    ("automatic", "Automatic", False),
    ("enabled", "Enabled", False),
    ("notes", "Notes", False),
)

#: Each list's columns shown until the person chooses, in order (the first names the
#: row and always shows), with the labels that list gives them; every other column of
#: ``SCHEDULE_COLUMNS`` follows, hidden. Income has no jar.
SCHEDULE_TABLES: dict[str, tuple[tuple[str, str], ...]] = {
    "bills": (
        ("name", "Item"),
        ("due", "Due"),
        ("due_in", "Due in"),
        ("frequency", "Frequency"),
        ("amount", "Amount"),
        ("monthly", "Monthly"),
        ("held", "In the jar"),
        ("annual", "Annual"),
        ("kind", "Kind"),
    ),
    "income": (
        ("name", "Item"),
        ("due", "Due"),
        ("due_in", "Due in"),
        ("frequency", "Frequency"),
        ("amount", "Amount"),
        ("monthly", "Monthly"),
        ("annual", "Annual"),
    ),
    "upcoming": (
        ("due", "Due"),
        ("name", "Schedule"),
        ("kind", "Kind"),
        ("frequency", "Frequency"),
        ("amount", "Amount"),
    ),
    "definitions": (
        ("name", "Name"),
        ("kind", "Kind"),
        ("frequency", "Frequency"),
        ("due", "Next"),
        ("amount", "Amount"),
        ("automatic", "Automatic"),
        ("enabled", "Enabled"),
    ),
}

#: Columns a list leaves out entirely, as meaningless for what it lists.
_LEFT_OUT = {"income": frozenset({"held"})}


def schedule_columns(table: str) -> tuple[tuple[str, Column], ...]:
    """``table``'s columns as ``(key, Column)``: those it shows first, then the rest
    of ``SCHEDULE_COLUMNS``, hidden until chosen."""
    catalog = {key: (label, numeric) for key, label, numeric in SCHEDULE_COLUMNS}
    first = SCHEDULE_TABLES[table]
    chosen = {key for key, _label in first}
    left_out = _LEFT_OUT.get(table, frozenset())
    return (
        *((key, Column(label, catalog[key][1])) for key, label in first),
        *(
            (key, Column(label, numeric, shown=False))
            for key, label, numeric in SCHEDULE_COLUMNS
            if key not in chosen and key not in left_out
        ),
    )


def _iso(when: date) -> str:
    return when.isoformat()


def _due_in(days: int) -> str:
    return f"{-days} days overdue" if days < 0 else "today" if days == 0 else f"{days} days"


def schedule_cells(
    line: ScheduleLine,
    as_of: date,
    *,
    date_text: Callable[[date], str] = _iso,
    mark_due: bool = False,
) -> dict[str, Cell]:
    """Each column's cell for ``line`` (``SCHEDULE_COLUMNS``), as every list words it.

    ``date_text`` writes a date (the desktop's own date format, say); with
    ``mark_due``, a date already due says so beside it, as Upcoming shows it.
    """
    if line.due is None:
        due, due_in = Cell("finished", sort="~finished"), Cell("", sort=None)
    elif line.missed:
        days = (line.due - as_of).days
        last = line.missed[-1][0]
        dates = ", ".join(f"{date_text(when)} {money_text(amount)}" for when, amount in line.missed)
        due = Cell(
            f"{date_text(line.due)} to {date_text(last)}",
            note=dates,
            below=True,
            sort=line.due.isoformat(),
        )
        due_in = Cell(f"{len(line.missed)} missed, {_due_in(days)}", sort=days)
    else:
        days = (line.due - as_of).days
        mark = ""
        if mark_due and days <= 0:
            mark = "  (overdue)" if days < 0 else "  (today)"
        due = Cell(f"{date_text(line.due)}{mark}", sort=line.due.isoformat())
        due_in = Cell(_due_in(days), sort=days)
    enabled = "" if line.enabled is None else "yes" if line.enabled else "no"
    return {
        "name": _text(line.name, sort=line.name.casefold()),
        "due": due,
        "due_in": due_in,
        "frequency": _text(line.frequency),
        "amount": _money_cell(line.amount),
        "monthly": _money_cell(line.monthly),
        "held": _money_cell(line.held),
        "annual": _money_cell(line.annual),
        "kind": _text(line.kind),
        "last_paid": Cell(
            date_text(line.last_paid) if line.last_paid else "—",
            sort=line.last_paid.isoformat() if line.last_paid else "",
        ),
        "last_amount": _money_cell(line.last_amount),
        "paid_from": _text(line.paid_from),
        "paid_to": _text(line.paid_to),
        "automatic": _text(line.automatic),
        "enabled": _text(enabled),
        "notes": _text(line.notes.replace("\n", " ")),
    }


def schedule_table(
    table: str,
    lines: Sequence[ScheduleLine],
    as_of: date,
    *,
    links: Sequence[str] = (),
    key: str = "",
    title: str = "",
    empty: str = "",
) -> Table:
    """A list of schedules with every column it can show (``schedule_columns``)."""
    columns = schedule_columns(table)
    rows = []
    for index, line in enumerate(lines):
        cells = schedule_cells(line, as_of)
        rows.append(
            TableRow(
                tuple(cells[name] for name, _column in columns),
                link=links[index] if index < len(links) else "",
            )
        )
    return Table(
        tuple(column for _name, column in columns),
        tuple(rows),
        empty=empty,
        key=key,
        title=title,
    )


def shown_table(table: Table) -> Table:
    """``table`` with only its shown columns, as paper and plain text show it."""
    if all(column.shown for column in table.columns):
        return table
    shown = [column.shown for column in table.columns]
    rows = []
    for row in table.rows:
        cells, position = [], 0
        for cell in row.cells:
            span = max(cell.span, 1)
            covered = shown[position : position + span]
            if any(covered):
                cells.append(cell if all(covered) else replace(cell, span=sum(covered)))
            position += span
        rows.append(replace(row, cells=tuple(cells)))
    return replace(
        table,
        columns=tuple(column for column in table.columns if column.shown),
        rows=tuple(rows),
    )


def _bills_blocks(board: Dashboard) -> tuple[Block, ...]:
    bills = board.display_bills
    table = schedule_table(
        "bills",
        board.bill_lines,
        board.as_of,
        links=[_item_link(item) for item in bills],
        key="dashboard",
        title="Pending bills",
        empty="No bills are pending.",
    )
    return (*_due_actions(board), Heading(f"Pending bills ({len(bills)})"), table)


def _income_blocks(board: Dashboard) -> tuple[Block, ...]:
    incomes = board.display_incomes
    table = schedule_table(
        "income",
        board.income_lines,
        board.as_of,
        links=[_item_link(item) for item in incomes],
        key="dashboard-income",
        title="Expected income",
        empty="No income is expected.",
    )
    return (Heading(f"Expected income ({len(incomes)})"), table)


def _reimbursables_blocks(board: Dashboard) -> tuple[Block, ...]:
    items = board.reimbursables
    table = Table(
        _columns("Expense", "Payer", "Incurred", "Expected", "#Still owed", "Status"),
        tuple(
            TableRow(
                (
                    _text(item.receivable.description or item.receivable.payer),
                    _text(item.receivable.payer),
                    _text(item.receivable.incurred_date.isoformat()),
                    _text(
                        item.receivable.expected_cash_date.isoformat()
                        if item.receivable.expected_cash_date
                        else "—"
                    ),
                    _money_cell(item.remaining),
                    _text(item.status.label),
                ),
                link="receivables",
            )
            for item in items
        ),
        empty="No reimbursable expenses are owed.",
        key="dashboard-reimbursables",
        title="Pending reimbursables",
    )
    return (Heading(f"Pending reimbursables ({len(items)})"), table)


def _claims_blocks(board: Dashboard) -> tuple[Block, ...]:
    if not board.claim_alerts:
        return ()
    return (
        Heading("FSA claims needing attention"),
        Table(
            _columns("Service date", "Provider", "Status", "#Remaining", "Needs attention"),
            tuple(
                TableRow(
                    (
                        Cell(line.summary.claim.service_date.isoformat()),
                        Cell(line.summary.claim.provider),
                        Cell(line.summary.status.label),
                        _money_cell(line.summary.remaining_reimbursable),
                        Cell("\n".join(item.text for item in line.attention)),
                    ),
                    link="fsa-claims",
                )
                for line in board.claim_alerts
            ),
        ),
    )


def _goals_blocks(board: Dashboard) -> tuple[Block, ...]:
    if not board.goals:
        return ()
    return (
        Heading(f"Savings goals ({len(board.goals)})"),
        Table(
            _columns(
                "Goal",
                "Target date",
                "#Target",
                "#In the jar",
                "#Spent",
                "#Still to save",
                "Status",
            ),
            tuple(
                TableRow(
                    (
                        _text(item.goal.name),
                        _text(item.goal.target_date.isoformat()),
                        _money_cell(item.target),
                        _money_cell(item.set_aside),
                        _money_cell(item.spent),
                        _money_cell(item.remaining),
                        _text(goal_status_text(item)),
                    ),
                    link="goals",
                )
                for item in board.goals
            ),
            key="dashboard-goals",
            title="Savings goals",
        ),
    )


#: Each Dashboard section's blocks, by the section's name (``dashboard.SECTIONS``).
#: Typed so that every mypy the project supports sees one callable type here, not
#: the bare ``function`` older ones join these signatures to.
DASHBOARD_SECTION_BLOCKS: dict[str, Callable[[Dashboard], tuple[Block, ...]]] = {
    "summary": _summary_blocks,
    "cash_flow": _cash_flow_blocks,
    "groups": _groups_blocks,
    "bills": _bills_blocks,
    "income": _income_blocks,
    "reimbursables": _reimbursables_blocks,
    "claims": _claims_blocks,
    "goals": _goals_blocks,
}


def dashboard_section_blocks(board: Dashboard, name: str, currency: str = "") -> tuple[Block, ...]:
    """One Dashboard section, as the screen and the printed Dashboard show it;
    ``currency`` labels its charts."""
    if name == "summary":
        return _summary_blocks(board, currency)
    if name == "cash_flow":
        return _cash_flow_blocks(board, currency)
    return DASHBOARD_SECTION_BLOCKS[name](board)


def dashboard_layout(
    board: Dashboard,
    *,
    book_name: str = "",
    extra: tuple[Section, ...] = (),
    currency: str = "",
) -> ReportDocument:
    """The Dashboard as shown: each section Configure Dashboard shows (#381), in order,
    then ``extra`` (the shown sections of other dashboard breadlets)."""
    blocks: list[Block] = []
    for name in DASHBOARD_SECTION_BLOCKS:
        if board.config.shows(name):
            blocks.extend(dashboard_section_blocks(board, name, currency))
    subtitle = f"{book_name + ' · ' if book_name else ''}As at {board.as_of.isoformat()}"
    return ReportDocument("Dashboard", subtitle, (Section(tuple(blocks)), *extra), kind="dashboard")


# ------------------------------------------------------------------- Plan


def _plan_chart(report: CategoryReport, currency: str) -> tuple[Block, ...]:
    from ...gen.engine.category_report import plan_cash_chart

    model = plan_cash_chart(report, currency)
    return () if len(model.categories) < 2 else (Heading(model.title), ModelChart(model))


def plan_layout(
    report: CategoryReport,
    measure: PlanMeasure,
    *,
    scenario_name: str,
    book_name: str = "",
    goal_milestones: Sequence[PlanGoalMilestone] = (),
    currency: str = "",
) -> ReportDocument:
    """The applied Plan horizon, grouping, measure, and scenario.

    The category detail is an optional section: it prints only when asked for.
    """
    del book_name  # the Plan subtitle names the horizon, not the book
    activity = report.activity
    position = report.cash_position
    cards = Cards(
        (
            Card("Cash at the start", money_text(position.opening), position.opening < 0),
            Card("Cash at the end", money_text(position.closing), position.closing < 0),
            Card(
                f"Lowest cash ({position.minimum_date.isoformat()})",
                money_text(position.minimum),
                position.minimum < 0,
            ),
            Card(
                "Planned change in cash",
                signed_money_text(activity.dated_cash_change),
                activity.dated_cash_change < 0,
            ),
            Card(
                f"Planned change through {report.as_of.isoformat()}",
                signed_money_text(report.planned_cash_through_as_of),
                (report.planned_cash_through_as_of or Money(0)) < 0,
            ),
            Card(
                f"Actual change through {report.as_of.isoformat()}",
                signed_money_text(report.actual_cash_through_as_of),
                (report.actual_cash_through_as_of or Money(0)) < 0,
            ),
            Card(
                "Variance through as-of date",
                signed_money_text(report.cash_variance_through_as_of),
                (report.cash_variance_through_as_of or Money(0)) < 0,
            ),
            Card("Expected unresolved", str(activity.unresolved_count)),
            Card("Actuals to review", str(activity.unresolved_actual_count)),
        )
    )
    period_columns = tuple(Column(period.label, True) for period in activity.periods)

    def values_row(
        label: Cell, values, total: Money | None, style: str = "", *, signed: bool = False
    ) -> TableRow:
        cells = tuple(_amount(value, signed=signed) for value in values)
        return TableRow((label, *cells, _amount(total, signed=signed)), style)

    def section_row(text: str) -> TableRow:
        return TableRow((Cell(text),), "section")

    summary_rows = [section_row("Spendable cash bridge")]
    for bridge in report.cash_bridge:
        summary_rows.append(
            values_row(
                Cell(bridge.name), bridge.values(measure), bridge.total(measure), signed=True
            )
        )
    summary_rows.append(
        values_row(
            Cell("Net change in spendable cash"),
            report.cash_bridge_totals(measure),
            report.cash_bridge_grand_total(measure),
            "grand",
            signed=True,
        )
    )

    detail_rows: list[TableRow] = []
    for section, categories, account_class in (
        ("Income", report.income, AccountClass.INCOME),
        ("Expenses", report.expenses, AccountClass.EXPENSE),
    ):
        detail_rows.append(section_row(section))
        for category in categories:
            label = Cell(category.name, indent=category.depth, hint=category.full_name)
            detail_rows.append(values_row(label, category.values(measure), category.total(measure)))
        detail_rows.append(
            values_row(
                Cell(f"{section} total"),
                report.category_totals(account_class, measure),
                report.category_grand_total(account_class, measure),
                "total",
            )
        )
    detail_rows.append(
        values_row(
            Cell("Income less expenses"),
            report.operating_net_totals(measure),
            report.operating_net_grand_total(measure),
            "grand",
            signed=True,
        )
    )
    if report.mortgage_payments:
        detail_rows.append(section_row("Cash requirements (informational)"))
        hint = (
            "Whole mortgage payment; classified components appear below and are not "
            "added to this row."
        )
        for payment in report.mortgage_payments:
            detail_rows.append(
                values_row(
                    Cell(payment.name, hint=hint), payment.values(measure), payment.total(measure)
                )
            )
        detail_rows.append(
            values_row(
                Cell("Mortgage cash required"),
                report.mortgage_payment_totals(measure),
                report.mortgage_payment_grand_total(measure),
                "total",
            )
        )
    if report.planning_flows:
        detail_rows.append(section_row("Balance-sheet classifications (informational)"))
        for flow in report.planning_flows:
            detail_rows.append(
                values_row(
                    Cell(flow.name, hint=flow.full_name), flow.values(measure), flow.total(measure)
                )
            )

    total_column = (Column("Total", True),)
    lead: list[Block] = [
        cards,
        *_plan_chart(report, currency),
        Paragraph(PLAN_SPREAD_NOTE),
        *_completeness(report.completeness, "Plan totals"),
        *_notes(report.currency_notes),
    ]
    sections = [Section(tuple(lead))]
    if report.reimbursable_categories:
        sections.append(
            Section(
                (
                    Heading(PLAN_REIMBURSABLE_HEADING),
                    *_notes(plan_reimbursable_text(row) for row in report.reimbursable_categories),
                ),
                name="plan-reimbursable",
            )
        )
    if goal_milestones:
        sections.append(
            Section(
                (
                    Heading("Savings goals reaching their target"),
                    *_notes(plan_goal_text(item) for item in goal_milestones),
                ),
                name="plan-goals",
            )
        )
    sections.append(
        Section(
            (
                Heading("Cash outlook"),
                Table(
                    (Column("Cash source / use"), *period_columns, *total_column),
                    tuple(summary_rows),
                ),
            ),
            name="plan-summary",
        )
    )
    sections.append(
        Section(
            (
                Heading("Budget and classifications"),
                Table((Column("Category"), *period_columns, *total_column), tuple(detail_rows)),
            ),
            name="plan-detail",
            optional=True,
        )
    )
    subtitle = (
        f"{activity.start.isoformat()} through {activity.end.isoformat()} · "
        f"{activity.period.value.title()} · {measure.value.title()} · {scenario_name}"
    )
    return ReportDocument(
        "Plan",
        subtitle,
        tuple(sections),
        optional_label="Include category detail when printing",
        kind="plan",
    )


# ------------------------------------------------------------- Projection


def projection_layout(
    result: Projection,
    *,
    comparison: Projection | None = None,
    book_name: str = "",
    currency: str = "",
    names: Mapping[str, str] | None = None,
) -> ReportDocument:
    """The current Projection result, comparison, and annual assumptions.

    The charts' values (monthly totals, and each account's year-end balance, named
    by ``names``) print in an optional section ("Projection chart values"); the
    year-end table is always printed.
    """
    from ...gen.engine.projection_result import projection_balances_chart, projection_chart

    chart = projection_chart(result, comparison, currency)
    balances = projection_balances_chart(result, names or {}, currency) if result.rows else None
    shortfall = result.first_shortfall()
    cards = Cards(
        (
            Card(
                "Ending net worth", money_text(result.ending_net_worth), result.ending_net_worth < 0
            ),
            Card("Ending cash", money_text(result.ending_cash), result.ending_cash < 0),
            Card("Lowest cash", money_text(result.minimum_cash), result.minimum_cash < 0),
            Card("Total growth", money_text(result.total("investment_growth"))),
            *(
                [Card("Depreciation", money_text(lost))]
                if (lost := result.total("depreciation"))
                else []
            ),
            Card("Contributions", money_text(result.total("contributions"))),
            Card("Taxable withdrawals", money_text(result.total("withdrawals"))),
            Card("Retirement distributions", money_text(result.total("retirement_distributions"))),
            Card("Investment income", money_text(result.total("investment_income"))),
            Card("Investment fees", money_text(result.total("investment_fees"))),
            Card("Retirement rollovers", money_text(result.total("rollovers"))),
            *(
                [Card("Unfunded at the end", money_text(result.rows[-1].unfunded), True)]
                if result.rows and result.rows[-1].unfunded
                else []
            ),
            Card(
                result.runs_out_label,
                shortfall.label if shortfall else "Never",
                shortfall is not None,
            ),
        )
    )
    assumptions = result.scenario.assumptions_for(result.scenario.start)
    sources = result.scenario.assumption_sources(result.scenario.start)
    assumption_table = Table(
        _columns("Assumption", "#Annual rate", "Source"),
        tuple(
            TableRow(
                (
                    Cell(label),
                    Cell(f"{getattr(assumptions, key):.2%}", numeric=True),
                    Cell(sources[key]),
                )
            )
            for key, label in (
                ("income_growth", "Income growth"),
                ("expense_inflation", "Expense inflation"),
                ("investment_return", "Investment return"),
                ("cash_interest", "Cash interest"),
                ("liability_interest", "Liability interest"),
            )
        ),
    )
    year_end = Table(
        _columns(
            "Month",
            "#Income",
            "#Expense",
            "#Cash",
            "#Investments and property",
            "#Liabilities",
            "#Net worth",
        ),
        tuple(
            TableRow(
                (
                    Cell(row.label),
                    _amount(row.income),
                    _amount(row.expense),
                    _amount(row.cash_close),
                    _amount(row.holdings),
                    _amount(row.liabilities),
                    _amount(row.net_worth),
                )
            )
            for row in result.rows[11::12]
        ),
    )
    blocks: list[Block] = [
        cards,
        *_completeness(
            combine(
                result.completeness, *(() if comparison is None else (comparison.completeness,))
            ),
            "Projection",
        ),
    ]
    if result.warnings:
        blocks.append(Paragraph("  ".join(result.warnings), warning=True))
    blocks += [Heading("Cash runway"), *_notes(runway_lines(result.runway()))]
    goal_notes = projection_goal_notes(result)
    if goal_notes:
        blocks += [Heading("Savings goals"), *_notes(goal_notes)]
    if result.reimbursements:
        blocks += [
            Heading("Reimbursable expenses: gross and net cost"),
            *_notes(reimbursement_outlook_text(item) for item in result.reimbursements),
        ]
    escrow = [
        f"{row.label}: {message}"
        for row in result.rows
        for message in row.ledger.escrow_explanations
    ]
    if escrow:
        blocks += [Heading("Escrow treatment"), *(Paragraph(item, bullet=True) for item in escrow)]
    blocks += [
        Heading("Projection chart"),
        ModelChart(chart),
        *_notes((chart.partial_note,) if chart.partial_note else ()),
        *(
            (Heading(balances.title), ModelChart(balances))
            if balances is not None and not balances.empty
            else ()
        ),
        Heading("Annual assumptions"),
        assumption_table,
        *_notes([shortfall_rule_text(result.scenario.effective_assumptions().shortfall)]),
    ]
    if comparison is not None:
        blocks += _projection_comparison(result, comparison)
    blocks += [Heading("Year-end values"), year_end]
    start = result.rows[0].month.isoformat() if result.rows else str(result.scenario.start or "")
    end = result.rows[-1].month.isoformat() if result.rows else ""
    prefix = f"{book_name} · " if book_name else ""
    subtitle = f"{prefix}{result.scenario.name} · {start} through {end}"
    values = chart_blocks(chart)[1:]
    if values and balances is not None and not balances.empty:
        values = (*values, Heading(balances.title), chart_table(balances))
    sections = [Section(tuple(blocks))]
    if values:
        sections.append(
            Section(
                (Heading("Projection chart values"), *values),
                name="Projection chart values",
                optional=True,
            )
        )
    return ReportDocument("Projection", subtitle, tuple(sections), kind="projection")


def _projection_comparison(result: Projection, comparison: Projection) -> list[Block]:
    rows = []
    for primary, compared in zip_longest(result.rows[11::12], comparison.rows[11::12]):
        if primary is None or compared is None:
            continue
        rows.append(
            TableRow(
                (
                    Cell(primary.label),
                    _amount(primary.cash_close),
                    _amount(compared.cash_close),
                    _amount(primary.cash_close - compared.cash_close),
                    _amount(primary.net_worth),
                    _amount(compared.net_worth),
                    _amount(primary.net_worth - compared.net_worth),
                    Cell(
                        combine(
                            result.month_completeness(primary.index),
                            comparison.month_completeness(compared.index),
                        ).label
                        or "—"
                    ),
                )
            )
        )
    name, other = result.scenario.name, comparison.scenario.name
    return [
        Heading(f"{name} versus {other}"),
        Table(
            _columns(
                "Month",
                f"#{name} cash",
                f"#{other} cash",
                "#Cash difference",
                f"#{name} net worth",
                f"#{other} net worth",
                "#Net worth difference",
                "Coverage",
            ),
            tuple(rows),
        ),
        *_notes([runway_comparison_text(name, result.runway(), other, comparison.runway())]),
    ]


# ------------------------------------------------------ Expense Explorer


def _over_time(
    title: str,
    points: tuple[SpendingPoint, ...],
    names: dict[str, str],
    as_of: str,
    charts: tuple[ChartModel, ...] = (),
) -> list[Block]:
    """Total plan and actual by period, with actual split by top-level category.

    ``charts`` (``spending_charts``) draw the table's values: the plan and actual
    lines and the stacked categories above it, and the share chart, with its
    percentages, below.
    """
    parts = points[0].categories if points else ()
    rows = []
    for point in points:
        notes = [
            text
            for flag, text in (
                (point.partial, "to date"),
                (point.future, "future"),
                (point.currency_incomplete, point.completeness.label or "missing quote"),
            )
            if flag
        ]
        rows.append(
            TableRow(
                (
                    Cell(point.label),
                    _amount(point.planned),
                    _amount(point.actual),
                    *(_amount(amount) for _handle, amount in point.categories),
                    Cell(", ".join(notes) or "—"),
                )
            )
        )
    return [
        Heading(title),
        Paragraph(
            "Total plan and actual by period, with actual split by top-level category. "
            f"Actual is posted through {as_of}."
        ),
        *(ModelChart(chart) for chart in charts[:2] if not chart.empty),
        *_notes((charts[0].partial_note,) if charts and charts[0].partial_note else ()),
        Table(
            (
                Column("Period"),
                Column("Plan", True),
                Column("Actual", True),
                *(Column(names.get(handle, handle), True) for handle, _ in parts),
                Column("Note"),
            ),
            tuple(rows),
        ),
        *(block for chart in charts[2:] for block in chart_blocks(chart)),
    ]


def _income_detail(explorer: ExpenseExplorer, detail: ExpenseDrilldown) -> list[Block]:
    """The dated planned occurrences and receipts behind one income period."""
    name = next(
        (row.full_name for row in explorer.income_categories if row.account == detail.account),
        detail.account,
    )
    return [
        Heading(f"Income detail — {name} — {detail.period.label}"),
        Table(
            _columns("Planned date", "Scheduled", "#Expected"),
            tuple(
                TableRow(
                    (
                        Cell(item.planned_date.isoformat()),
                        Cell(item.description),
                        _amount(item.expected),
                    )
                )
                for item in detail.planned_events
            ),
        ),
        Table(
            _columns("Received", "Payer", "#Actual"),
            tuple(
                TableRow((Cell(item.post_date.isoformat()), Cell(group.name), _amount(item.amount)))
                for group in detail.merchants
                for item in group.transactions
            ),
        ),
        Paragraph(
            f"Planned {money_text(detail.period.planned)}; "
            f"actual {money_text(detail.period.actual)}."
        ),
    ]


def expense_explorer_layout(
    explorer: ExpenseExplorer,
    income_detail: ExpenseDrilldown | None = None,
    currency: str = "",
) -> ReportDocument:
    """The selected expense cell and its shared Plan breakdown, with their charts.

    ``income_detail``, an income category's drilldown for the same period, adds the
    dated occurrences and receipts behind it. ``currency`` labels the charts.
    """
    from ...gen.services.expense_explorer import category_trend_chart, spending_charts

    detail = explorer.drilldown
    if detail is None:
        raise ValueError("expense printout requires a selected category and period")
    category = next(item for item in explorer.categories if item.account == detail.account)
    selected = detail.period

    def remaining(item) -> Cell:
        if item.remaining is not None:
            return _amount(item.remaining)
        return Cell(item.remaining_reason or "—", numeric=True)

    def values(label: str, item) -> TableRow:
        return TableRow(
            (
                Cell(label),
                _amount(item.planned),
                _amount(item.actual),
                _amount(item.variance),
                _amount(item.carry_in),
                remaining(item),
            )
        )

    index = next(i for i, item in enumerate(category.periods) if item.start == selected.start)
    value_columns = ("#Plan", "#Period actual", "#Period variance", "#Carry in", "#Remaining")
    as_of = explorer.plan.report.as_of.isoformat()
    blocks: list[Block] = [
        *_over_time(
            "Spending over time",
            explorer.spending,
            {row.account: row.full_name for row in explorer.categories},
            as_of,
            spending_charts(explorer, currency=currency),
        ),
        *_over_time(
            "Income over time",
            explorer.income,
            {row.account: row.full_name for row in explorer.income_categories},
            as_of,
            spending_charts(explorer, income=True, currency=currency),
        ),
        Heading("Category comparison"),
        Paragraph(
            "Remaining uses actual through the as-of date; Period actual and Period "
            "variance count everything dated in the period, even after that date. "
            "Carry in is shown only when rollover is enabled."
        ),
        Table(
            _columns("Category", *value_columns),
            tuple(values(row.full_name, row.periods[index]) for row in explorer.categories),
        ),
        Heading(f"{category.full_name} trend"),
        ModelChart(category_trend_chart(category, explorer.plan.report.as_of, currency)),
        Table(
            _columns("Period", *value_columns),
            tuple(values(item.label, item) for item in category.periods),
        ),
        Heading("Merchants — actual only"),
        Paragraph("Category plan is unallocated across merchants."),
        Table(
            _columns("Merchant", "#Actual", "Transactions"),
            tuple(
                TableRow(
                    (
                        Cell(group.name),
                        _amount(group.amount),
                        Cell(
                            "\n".join(
                                f"{item.post_date.isoformat()} · "
                                f"{item.description.strip() or 'Unknown merchant'} · "
                                f"{money_text(item.amount)}"
                                for item in group.transactions
                            )
                        ),
                    )
                )
                for group in detail.merchants
            ),
        ),
    ]
    if income_detail is not None and income_detail.income:
        blocks += _income_detail(explorer, income_detail)
    subtitle = (
        f"{explorer.plan.scenario.name} · {explorer.plan.start.isoformat()} through "
        f"{explorer.plan.end.isoformat()} · {selected.label}"
    )
    return ReportDocument(
        "Expense Explorer", subtitle, (Section(tuple(blocks)),), kind="expense-explorer"
    )


# -------------------------------------------------------------- Net worth


def net_worth_history_layout(history: NetWorthHistory, currency: str = "") -> ReportDocument:
    """Net worth at each period end, its charts, and each point's breakdown by group."""
    from ...gen.services.net_worth import net_worth_charts

    rows = []
    for point in history.points:
        notes = [
            text
            for text in (
                "to date" if point.partial else "",
                f"missing quote: {', '.join(point.missing)}" if point.missing else "",
                *point.completeness.detail(),
            )
            if text
        ]
        breakdown = "\n".join(
            f"{line.name} ({line.kind}): {money_text(line.value)}" for line in point.groups
        )
        rows.append(
            TableRow(
                (
                    Cell(point.label),
                    Cell(point.valued_on.isoformat()),
                    _amount(point.assets),
                    _amount(point.debts),
                    _amount(point.net_worth),
                    _amount(point.change, signed=True),
                    Cell("; ".join(notes) or "—"),
                    Cell(breakdown or "—"),
                )
            )
        )
    charts = net_worth_charts(history, currency)
    blocks: tuple[Block, ...] = (
        Paragraph(
            "Assets less debts, market-valued at each period end. A point with a missing "
            "quote shows — and names the account rather than guessing a conversion. What came "
            "in and went out are transactions; changes in value are prices, exchange rates, "
            "and assets losing value."
        ),
        *(ModelChart(chart) for chart in charts[:1] if not chart.empty),
        *_notes((charts[0].partial_note,) if charts and charts[0].partial_note else ()),
        Table(
            _columns(
                "Period",
                "Valued on",
                "#Assets",
                "#Debts",
                "#Net worth",
                "#Change",
                "Note",
                "Groups",
            ),
            tuple(rows),
        ),
        *(block for chart in charts[1:] for block in (Heading(chart.title), *chart_blocks(chart))),
    )
    subtitle = (
        f"{history.start.isoformat()} through {history.end.isoformat()} · "
        f"by {history.period.value} · valued through {history.as_of.isoformat()}"
    )
    return ReportDocument(
        "Net worth history", subtitle, (Section(blocks),), kind="net-worth-history"
    )


def net_worth_change_layout(change: NetWorthChange) -> ReportDocument:
    """The postings behind one net worth change and what they reconcile to."""
    rows = [
        TableRow(
            (
                Cell(posting.posted.isoformat()),
                Cell(posting.description),
                Cell("; ".join(posting.accounts)),
                Cell(posting.currency),
                _amount(posting.effect),
                Cell("missing quote" if posting.effect is None else ""),
            )
        )
        for posting in change.postings
    ]
    for number, (label, value) in enumerate(
        (
            (f"Opening net worth ({change.opening_on.isoformat()})", change.opening),
            ("Postings", change.posted),
            *([("Depreciation", change.depreciation)] if change.depreciation else []),
            ("Market and exchange-rate changes", change.revaluation),
            (f"Closing net worth ({change.closing_on.isoformat()})", change.closing),
            ("Change", change.change),
        )
    ):
        rows.append(
            TableRow(
                (Cell(label, span=4), _amount(value), Cell("")),
                "total" if number == 0 else "heading",
            )
        )
    notes = [
        "Each posting is the net of its splits in asset and debt accounts, converted "
        "with the quote applicable on its date. Market and exchange-rate changes are "
        "the rest of the change."
    ]
    if change.transfers:
        notes.append(
            f"{change.transfers} transfer(s) between your own accounts left out: "
            "they do not change net worth."
        )
    if change.missing:
        notes.append(f"Missing quote: {', '.join(change.missing)}. Totals are withheld.")
    blocks: tuple[Block, ...] = (
        *_notes(notes),
        *_completeness(change.completeness, "Change"),
        Table(
            _columns("Date", "Description", "Accounts", "Currency", "#Net worth effect", "Note"),
            tuple(rows),
        ),
    )
    subtitle = f"{change.start.isoformat()} through {change.closing_on.isoformat()}" + (
        " · to date" if change.partial else ""
    )
    return ReportDocument("Net worth change", subtitle, (Section(blocks),), kind="net-worth-change")


def realized_gains_layout(
    report: RealizedGainsReport,
    currencies: dict[str | None, str],
    *,
    year: int | None = None,
    account_name: str = "",
) -> ReportDocument:
    """Realized gains by year, then every sale with the lots it took."""
    from ...gen.engine.cost_basis import shares_text
    from ...presentation import lot_text

    totals = tuple(
        TableRow(
            (
                Cell(str(total.year)),
                Cell(currencies.get(total.currency, "mixed")),
                Cell(str(total.sales), numeric=True),
                _amount(total.proceeds),
                _amount(total.cost),
                _amount(total.gain, signed=True),
            )
        )
        for total in report.years
    )
    sales = tuple(
        TableRow(
            (
                Cell(item.sold.isoformat()),
                Cell(item.account_name),
                Cell(shares_text(item.sale.quantity), numeric=True),
                _amount(item.sale.proceeds),
                _amount(item.sale.cost),
                _amount(item.sale.gain, signed=True),
                Cell("\n".join(lot_text(lot) for lot in item.lots) or "—"),
                Cell("named lots" if item.sale.specific else "account's method"),
            )
        )
        for item in report.sales
    )
    blocks: list[Block] = [
        Paragraph(
            "Each sale's gain is its proceeds less the cost of the lots it took: the lots "
            "it names, or otherwise the oldest first (or the average cost where the account "
            "says so). Amounts in different currencies are totalled separately."
        ),
        Heading("By year"),
        Table(
            _columns("Year", "Currency", "#Sales", "#Proceeds", "#Cost", "#Gain"),
            totals,
            empty="No sales.",
        ),
        Heading("Sales"),
        Table(
            _columns(
                "Sold", "Account", "#Shares", "#Proceeds", "#Cost", "#Gain", "Lots", "Chosen by"
            ),
            sales,
            empty="No sales.",
        ),
        *_notes(report.problems, warning=True),
    ]
    subtitle = " · ".join(
        part for part in (str(year) if year is not None else "All years", account_name) if part
    )
    return ReportDocument(
        "Realized gains", subtitle, (Section(tuple(blocks)),), kind="realized-gains"
    )


def tax_year_layout(report: TaxYearReport, currencies: dict[str | None, str]) -> ReportDocument:
    """One calendar year: gains by term, tax-relevant accounts and tags, income by source."""
    from ...gen.engine.cost_basis import shares_text

    def label(handle: str | None) -> str:
        return currencies.get(handle, handle or "")

    gain_totals = tuple(
        TableRow(
            (
                Cell(total.term.label),
                Cell(label(total.currency)),
                Cell(str(total.lines), numeric=True),
                _amount(total.proceeds),
                _amount(total.cost),
                _amount(total.gain, signed=True),
            )
        )
        for total in report.gain_totals
    )
    gains = tuple(
        TableRow(
            (
                Cell(line.account_name),
                Cell(shares_text(line.quantity), numeric=True),
                Cell(line.acquired.isoformat() if line.acquired else "Various"),
                Cell(line.sold.isoformat()),
                Cell(line.term.label),
                _amount(line.proceeds),
                _amount(line.cost),
                _amount(line.gain, signed=True),
            )
        )
        for line in report.gains
    )
    accounts = tuple(
        TableRow(
            (
                Cell(item.full_name),
                Cell(label(item.currency)),
                Cell(str(item.transactions), numeric=True),
                _amount(item.amount, signed=True),
                Cell(item.marked_by),
            )
        )
        for item in report.accounts
    )
    tags = tuple(
        TableRow(
            (
                Cell(item.tag),
                Cell(label(item.currency)),
                Cell(str(item.transactions), numeric=True),
                _amount(item.spent),
                _amount(item.received),
            )
        )
        for item in report.tags
    )
    income = tuple(
        TableRow(
            (
                Cell(item.full_name),
                Cell(label(item.currency)),
                Cell(str(item.transactions), numeric=True),
                _amount(item.amount, signed=True),
            )
        )
        for item in report.income
    ) + tuple(
        TableRow(
            (Cell("Total"), Cell(label(currency)), Cell(""), _amount(total, signed=True)),
            style="total",
        )
        for currency, total in report.income_totals
    )
    blocks: list[Block] = [
        Paragraph(
            "Calendar year, US rules: a lot is long-term when sold more than a year after "
            "its purchase. Amounts in different currencies are totalled separately. This "
            "summarizes the book; it is not tax advice or a tax form."
        ),
        Heading("Realized gains by term"),
        Table(
            _columns("Term", "Currency", "#Lines", "#Proceeds", "#Cost", "#Gain"),
            gain_totals,
            empty="No sales this year.",
        ),
        Table(
            _columns(
                "Security", "#Shares", "Acquired", "Sold", "Term", "#Proceeds", "#Cost", "#Gain"
            ),
            gains,
            empty="No sales this year.",
        ),
        Heading("Tax-relevant accounts"),
        Table(
            _columns("Account", "Currency", "#Transactions", "#Total", "Marked by"),
            accounts,
            empty="No account is marked tax-relevant.",
        ),
        Heading("Tax-relevant tags"),
        Table(
            _columns("Tag", "Currency", "#Transactions", "#Spent", "#Received"),
            tags,
            empty="No tag is marked tax-relevant.",
        ),
        Heading("Income by source"),
        Table(
            _columns("Source", "Currency", "#Transactions", "#Amount"),
            income,
            empty="No income this year.",
        ),
        *_notes(report.problems, warning=True),
    ]
    return ReportDocument(
        f"Tax year {report.year}", "Calendar year", (Section(tuple(blocks)),), kind="tax-year"
    )


def budget_jars_layout(report: JarsReport, currencies: dict[str | None, str]) -> ReportDocument:
    """Jars by account and period: filled, planned and actual draws, and the level."""
    from ...gen.engine.budget_jars import jar_charts, jar_kind_label

    # Two charts per account, in the report's account order.
    charts = jar_charts(report, currencies)

    def periods_table(periods, empty: str) -> Table:
        return Table(
            _columns("Period", "#Filled", "#Planned", "#Actual", "#Variance", "#Lapsed", "#Level"),
            tuple(
                TableRow(
                    (
                        Cell(item.label),
                        _amount(item.filled),
                        _amount(item.planned),
                        _amount(item.actual),
                        _amount(item.variance, signed=True),
                        _amount(item.lapsed, signed=True),
                        _amount(item.level, signed=True),
                    )
                )
                for item in periods
            ),
            empty=empty,
        )

    blocks: list[Block] = [
        Paragraph(
            "Each scheduled payment and estimate, and each savings goal, is a jar. It "
            "fills from each income in its cycle by that income's share, and is drawn "
            "by the actual transaction matched to it. Periods only group dated events. "
            "A bill's level carries in every earlier fill and draw; what an estimate's "
            "period leaves lapses the day after it ends."
        )
    ]
    for total in report.totals:
        label = currencies.get(total.currency, "")
        blocks.append(Heading("All jars" + (f" ({label})" if label else "")))
        blocks.append(periods_table(total.periods, "No jars."))
    for index, bundle in enumerate(report.accounts):
        label = currencies.get(bundle.currency, "")
        blocks.append(Heading(f"{bundle.account_name}{f' ({label})' if label else ''}"))
        blocks.append(
            Paragraph(
                "Jars: "
                + "; ".join(
                    f"{jar.name} ({jar_kind_label(jar.kind).lower()})" for jar in bundle.jars
                )
            )
        )
        blocks.append(periods_table(bundle.periods, "No activity."))
        for chart in charts[index * 2 : index * 2 + 2]:
            blocks.extend(chart_blocks(chart))
    if not report.accounts:
        blocks.append(Paragraph("No scheduled payments, estimates, or goals in this range."))
    blocks.extend(_notes(report.problems, warning=True))
    subtitle = f"{report.start.isoformat()} to {report.end.isoformat()} by {report.period.value}"
    return ReportDocument("Budget jars", subtitle, (Section(tuple(blocks)),), kind="budget-jars")


def chart_blocks(model: ChartModel) -> tuple[Block, ...]:
    """A chart and, beside it, the table of its exact values.

    A chart with totals adds a Total column; a share chart's cells are each value's
    percentage of that total.
    """
    if model.empty:
        return ()
    return (ModelChart(model), chart_table(model))


def chart_table(model: ChartModel) -> Table:
    """The exact values behind ``model``, one row per category."""
    from ...gen.engine.chart_model import PIE, SHARE

    if model.kind == PIE:
        values = model.series[0].values if model.series else ()

        def share(index: int) -> Cell:
            found = model.slice_share(index)
            return Cell("—" if found is None else f"{found:.1f}%", numeric=True)

        return Table(
            _columns("Category", "#Amount", "#Share"),
            tuple(
                TableRow((Cell(category), _amount(values[index]), share(index)))
                for index, category in enumerate(model.categories)
            )
            + (
                (TableRow((Cell("Total"), _amount(model.totals[0]), Cell("")), "total"),)
                if model.totals
                else ()
            ),
        )

    def cell(series: int, category: int) -> Cell:
        if model.kind != SHARE:
            return _amount(model.series[series].values[category])
        share = model.share(series, category)
        return Cell("—" if share is None else f"{share:.1f}%", numeric=True)

    totals = bool(model.totals)
    return Table(
        _columns(
            "Category",
            *(f"#{series.name}" for series in model.series),
            *(("#Total",) if totals else ()),
            *(("Notes",) if any(model.notes) else ()),
        ),
        tuple(
            TableRow(
                (
                    Cell(category),
                    *(cell(series, index) for series in range(len(model.series))),
                    *((_amount(model.totals[index]),) if totals else ()),
                    *((Cell(model.notes[index].replace("\n", "; ")),) if any(model.notes) else ()),
                )
            )
            for index, category in enumerate(model.categories)
        ),
    )


#: Each grouping's name as a report heading says it (#408).
SUBTOTAL_LABELS = {
    "account": "account",
    "month": "month",
    "year": "year",
    "tag": "tag",
    "description": "description",
    "notes": "notes",
}


def transaction_detail_layout(
    result: FindResult, title: str = "Transaction detail", criteria: str = ""
) -> ReportDocument:
    """Found transactions as a report: each group's heading, its transactions with all
    their legs or its inner groups, and its subtotal, nested in the order chosen; then
    the grand total (#408). The totals add the Amount column, the legs found."""
    rows: list[TableRow] = []

    def total_row(label: str, totals, depth: int, style: str) -> TableRow:
        return TableRow(
            (
                Cell(label, indent=depth, span=4),
                Cell(currency_totals_text(totals), numeric=True),
                Cell(""),
            ),
            style,
        )

    def split_rows(group: FoundGroup, depth: int) -> None:
        for entry in result.entries(group):
            head = entry.head
            rows.append(
                TableRow(
                    (
                        Cell(head.date.isoformat(), indent=depth),
                        Cell(head.num),
                        Cell(head.description, span=2),
                        Cell(""),
                        Cell(""),
                    )
                )
            )
            for leg in entry.legs:
                amount = _amount(leg.amount, signed=True)
                found = leg.split in entry.matched
                rows.append(
                    TableRow(
                        (
                            Cell(""),
                            Cell(""),
                            Cell(leg.memo, indent=1),
                            Cell(leg.account_name, indent=1),
                            amount if found else Cell(""),
                            Cell("") if found else amount,
                        )
                    )
                )

    def group_rows(group: FoundGroup) -> None:
        rows.append(TableRow((Cell(group.key, indent=group.depth, span=6),), "heading"))
        if group.children:
            for child in group.children:
                group_rows(child)
        else:
            split_rows(group, group.depth + 1)
        rows.append(total_row(f"Subtotal: {group.key}", group.totals, group.depth, "total"))

    if result.query.levels:
        for group in result.groups:
            group_rows(group)
    else:
        for group in result.groups:
            split_rows(group, 0)
    rows.append(
        total_row(
            f"Total: {result.splits} split(s) in {result.transactions} transaction(s)",
            result.totals,
            0,
            "grand",
        )
    )
    levels = result.query.levels
    subtitle = criteria or "Every transaction found, with its legs"
    if levels:
        subtitle += "; subtotals by " + ", then ".join(SUBTOTAL_LABELS[level] for level in levels)
    table = Table(
        _columns("Date", "Num", "Description", "Account", "#Amount", "#Other legs"),
        tuple(rows),
        empty="Nothing found.",
    )
    blocks: list[Block] = [table]
    return ReportDocument(title, subtitle, (Section(tuple(blocks)),), kind="transaction-detail")


def setup_layout(proposal: SetupProposal, existing: frozenset[str] = frozenset()) -> ReportDocument:
    """What a setup breadlet proposes, before it is written: the accounts, by
    outline, with today's balances, then the plan. ``existing`` holds the full
    names (folded) of accounts the book already has, which are used as they are."""
    from ...gen.lib.account import SEPARATOR

    def kind(item) -> str:
        return item.kind.value.title() + (" heading" if item.placeholder else "")

    accounts = Table(
        _columns("Account", "Type", "#Balance today", "Note"),
        tuple(
            TableRow(
                (
                    Cell(item.path.rpartition(SEPARATOR)[2], indent=item.path.count(SEPARATOR)),
                    Cell(kind(item)),
                    _amount(item.opening_balance) if item.opening_balance else Cell(""),
                    Cell(
                        "Already in the book"
                        if item.path.casefold() in existing
                        else "Paid in full from " + item.pays_from
                        if item.pays_from
                        else f"Elected {money_text(item.fsa_election)}"
                        if item.fsa_election is not None
                        else ""
                    ),
                ),
                style="heading" if item.placeholder else "",
            )
            for item in sorted(proposal.accounts, key=lambda item: item.path.casefold())
        ),
        empty="No accounts.",
    )
    plan_rows: list[TableRow] = []
    for paycheck in proposal.paychecks:
        plan_rows.append(
            TableRow(
                (
                    Cell(paycheck.name),
                    Cell(f"{paycheck.recurrence.describe()}, first {paycheck.recurrence.start}"),
                    Cell(f"{paycheck.income_account} to {paycheck.deposit_account}"),
                    _amount(paycheck.gross),
                )
            )
        )
        for line in paycheck.lines:
            share = f"{line.percent.normalize()}% of gross" if line.percent is not None else ""
            plan_rows.append(
                TableRow(
                    (
                        Cell(line.memo or line.account, indent=1),
                        Cell(share),
                        Cell(line.account),
                        _amount(line.amount) if line.amount is not None else Cell(""),
                    )
                )
            )
    for bill in proposal.schedules:
        plan_rows.append(
            TableRow(
                (
                    Cell(bill.name, note="estimate" if bill.estimate else ""),
                    Cell(f"{bill.recurrence.describe()}, first {bill.recurrence.start}"),
                    Cell(f"{bill.funding} to {bill.category}"),
                    _amount(bill.amount),
                )
            )
        )
    for loan in proposal.loans:
        escrow = f", with {money_text(loan.escrow)} escrow" if loan.escrow is not None else ""
        plan_rows.append(
            TableRow(
                (
                    Cell(loan.name, note="loan"),
                    Cell(
                        f"monthly for {loan.years} years at "
                        f"{(loan.annual_rate * 100).normalize()}%, first {loan.start}{escrow}"
                    ),
                    Cell(f"{loan.payment_account} to {loan.liability}"),
                    _amount(loan.principal),
                )
            )
        )
    plan = Table(
        _columns("Plan", "When", "Accounts", "#Amount"),
        tuple(plan_rows),
        empty="Nothing to plan yet: no amounts were given.",
    )
    subtitle = f"Balances as of {proposal.opening_date}"
    if proposal.currency:
        subtitle += f"; amounts in {proposal.currency}"
    blocks: list[Block] = [
        Heading("Accounts"),
        accounts,
        Heading("Beginning plan"),
        plan,
    ]
    if proposal.notes:
        blocks.append(Heading("Next steps"))
        blocks += [Paragraph(note, bullet=True) for note in proposal.notes]
    return ReportDocument(proposal.title, subtitle, (Section(tuple(blocks)),), kind="setup")
