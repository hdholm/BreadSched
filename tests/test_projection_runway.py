"""How long projected cash lasts, and how two scenarios' runways compare."""

from __future__ import annotations

from datetime import date

from test_drawdown import flat, nest_egg  # noqa: F401 - the fixture is used by name

from breadsched.api.local import book_server
from breadsched.gen.engine import projection
from breadsched.gen.lib import (
    Drawdown,
    Money,
    PeriodType,
    Recurrence,
    Scenario,
    ScheduledSplit,
    ScheduledTransaction,
    ShortfallRule,
    Transaction,
)
from breadsched.presentation import projection_notes, runway_comparison_text, runway_lines

START = date(2026, 1, 1)


def _spend(db, book, monthly: str) -> None:
    rent = ScheduledTransaction(
        name="Rent",
        recurrence=Recurrence(PeriodType.MONTH, interval=1, start=date(2026, 1, 15)),
        splits=[
            ScheduledSplit(book.rent, Money(monthly)),
            ScheduledSplit(book.checking, Money(f"-{monthly}")),
        ],
    )
    with db.transaction("Rent and opening cash") as txn:
        db.add_scheduled(rent, txn)
        db.add_transaction(
            Transaction.simple(date(2025, 12, 1), "Opening", book.checking, book.opening, "3000"),
            txn,
        )


def _scenario(name: str = "Base", *drawdowns: Drawdown) -> Scenario:
    scenario = Scenario(name=name, start=START, years=1, assumptions=flat())
    scenario.drawdowns = list(drawdowns)
    # Cash alone: how shortfalls are covered is test_projection_shortfall's.
    scenario.assumptions.shortfall = ShortfallRule(enabled=False)
    return scenario


def test_cash_that_runs_out_reports_the_month_and_months_covered(db, book):
    _spend(db, book, "1000")
    runway = projection.project(db, _scenario()).runway()

    assert runway.months == 12
    assert runway.months_covered == 3
    assert runway.first_shortfall == date(2026, 4, 1)
    assert (runway.lowest_cash, runway.lowest_month) == (Money("-9000"), date(2026, 12, 1))
    assert not runway.lasts
    assert runway_lines(runway) == [
        "Cash runs out in Apr 2026, after 3 months.",
        "Lowest cash: (9,000.00) in Dec 2026.",
    ]
    assert runway.as_dict()["first_shortfall"] == date(2026, 4, 1)


def test_cash_that_lasts_says_so(db, book):
    _spend(db, book, "100")
    result = projection.project(db, _scenario())
    runway = result.runway()

    assert runway.lasts and runway.months_covered == 12
    assert runway_lines(runway)[0] == "Cash lasts the whole projection (12 months)."
    assert projection_notes(result)[:2] == runway_lines(runway)


def test_a_drawdown_that_empties_its_account_is_a_depletion(db, nest_egg):  # noqa: F811
    rule = Drawdown(nest_egg.ira, nest_egg.checking, START, annual_amount=Money("600000"))
    runway = projection.project(db, _scenario("Spend fast", rule)).runway()

    assert runway.depletions == (("IRA", date(2026, 3, 1)),)
    assert "IRA runs out in Mar 2026." in runway_lines(runway)


def test_two_runways_say_which_lasts_longer(db, book):
    _spend(db, book, "1000")
    short = projection.project(db, _scenario("Base")).runway()
    long = projection.project(db, _scenario("Frugal")).runway()
    assert runway_comparison_text("Base", short, "Frugal", long) == (
        "Base: cash runs out in Apr 2026 (3 months); Frugal: cash runs out in Apr 2026 "
        "(3 months); the same runway."
    )
    lasting = projection.Projection(scenario=_scenario("Lasting"), rows=[]).runway()
    assert runway_comparison_text("Base", short, "Lasting", lasting).endswith(
        "Lasting: cash lasts the whole 0 months; Base lasts 3 months longer."
    )


def test_web_and_print_show_the_runway(db, book):
    from breadsched.plugins.export.html_report import projection_report as projection_html
    from breadsched.web.projection_resource import (
        projection_comparison_report,
        projection_report,
    )

    _spend(db, book, "1000")
    scenario = _scenario()
    payload = projection_report(book_server(db), scenario)
    assert payload["runway"]["months_covered"] == 3
    assert payload["runway_notes"][0] == "Cash runs out in Apr 2026, after 3 months."

    compared = projection_comparison_report(
        book_server(db), scenario, _scenario("Other"), primary_base=False, comparison_base=False
    )
    assert compared["comparison"]["runway"]["months_covered"] == 3
    assert compared["comparison"]["runway_comparison"].endswith("the same runway.")

    result = projection.project(db, scenario)
    html = projection_html(result, comparison=projection.project(db, _scenario("Other")))
    assert "Cash runway" in html
    assert "Cash runs out in Apr 2026, after 3 months." in html
    assert "the same runway." in html


def test_the_projection_chart_marks_the_first_shortfall_and_overlays_a_comparison(db, book):
    from breadsched.gen.engine.chart_model import LINE
    from breadsched.gen.engine.projection_result import projection_chart
    from breadsched.plugins.export.html_report import model_chart_svg
    from breadsched.presentation import chart_line_layout

    _spend(db, book, "1000")
    result = projection.project(db, _scenario())
    calmer = projection.project(db, _scenario("Calmer"))
    chart = projection_chart(result, calmer, "USD")
    assert (chart.kind, len(chart.categories), chart.currency) == (LINE, 12, "USD")
    assert [series.name for series in chart.series] == [
        "Cash",
        "Investments",
        "Net worth",
        "Calmer net worth",
    ]
    assert [series.slot for series in chart.series] == [1, 2, 3, 4]
    # The chart's values are the projection's own.
    assert chart.series[0].values == tuple(row.cash_close for row in result.rows)
    [marker] = chart.markers
    assert (marker.index, marker.label) == (3, "First shortfall: Apr 2026")
    assert chart.partial_from is None and chart.partial_note == ""

    layout = chart_line_layout(chart, 0, 0, 1100, 200)
    assert layout.xs[0] == 0 and layout.xs[-1] == 1100
    assert layout.markers == ((layout.xs[3], "First shortfall: Apr 2026"),)
    svg = model_chart_svg(chart)
    assert svg.count("<polyline") == 4 and "First shortfall: Apr 2026" in svg
    assert "Apr 2026\nCash: (1,000.00) USD" in svg.replace("&#x27;", "'")

    plain = projection_chart(result)
    assert len(plain.series) == 3


def test_projection_prints_its_chart_and_optionally_every_value(db, book):
    from breadsched.plugins.export.report_layout import ModelChart, Table, projection_layout

    _spend(db, book, "1000")
    result = projection.project(db, _scenario())
    document = projection_layout(result, currency="USD")
    main, values = document.sections
    assert any(isinstance(block, ModelChart) for block in main.blocks)
    assert values.optional and values.name == "Projection chart values"
    # The monthly values, then each year end's account balances.
    table, balances = [block for block in values.blocks if isinstance(block, Table)]
    assert len(table.rows) == 12
    assert len(balances.rows) == 1
    assert "Apr 2026 | (1,000.00)" in document.text(include_optional=True)


def test_year_end_balances_stack_each_account_and_sum_to_net_worth(db, nest_egg):  # noqa: F811
    from breadsched.gen.engine.chart_model import STACKED
    from breadsched.gen.engine.projection import projected_account_names
    from breadsched.gen.engine.projection_result import projection_balances_chart
    from breadsched.plugins.export.report_layout import ModelChart, Table, projection_layout

    book = nest_egg
    _spend(db, book, "1000")
    with db.transaction("A card balance") as txn:
        db.add_transaction(
            Transaction.simple(date(2025, 12, 5), "Dinner", book.groceries, book.card, "250"),
            txn,
        )
    scenario = _scenario("Two years")
    scenario.years = 2
    result = projection.project(db, scenario)
    names = projected_account_names(db, result)
    assert names[book.ira] == "Assets:IRA"
    chart = projection_balances_chart(result, names, "USD")
    assert (chart.key, chart.kind, chart.currency) == ("projection_balances", STACKED, "USD")
    # One column per projection year, at its last month, like the year-end table.
    assert chart.categories == ("Dec 2026", "Dec 2027")
    assert [series.name for series in chart.series] == [
        "Cash",
        "Assets:IRA",
        "Liabilities:Credit Card (debt)",
    ]
    assert [series.slot for series in chart.series] == [1, 2, 3]
    year_ends = [result.rows[11], result.rows[23]]
    assert chart.series[0].values == tuple(row.cash_close for row in year_ends)
    assert chart.series[1].values == (Money(120000), Money(120000))
    # The card accrues its own interest; it stacks below zero as its projected balance.
    assert chart.series[2].values == tuple(
        -row.ledger.closing_liabilities[book.card] for row in year_ends
    )
    assert chart.series[2].values[0] < Money(-250)
    assert chart.totals == tuple(row.net_worth for row in year_ends)
    for index, row in enumerate(year_ends):
        assert sum((s.values[index] for s in chart.series), Money(0)) == row.net_worth

    # Printed beside the totals chart; its values join the optional section.
    document = projection_layout(result, currency="USD", names=names)
    main, values = document.sections
    charts = [block.model.key for block in main.blocks if isinstance(block, ModelChart)]
    assert charts == ["projection", "projection_balances"]
    tables = [block for block in values.blocks if isinstance(block, Table)]
    assert [column.label for column in tables[-1].columns][-1] == "Total"
    assert "Assets:IRA" in document.text(include_optional=True)


def test_accounts_past_the_seventh_combine_as_other(db, book):
    from decimal import Decimal

    from breadsched.gen.engine.projection_result import projection_balances_chart
    from breadsched.gen.lib import Account, AccountType

    _spend(db, book, "10")
    handles = []
    with db.transaction("Many investments") as txn:
        for number in range(9):
            account = Account(
                name=f"Fund {number}", atype=AccountType.INVESTMENT, parent=book.assets
            )
            account.investment.annual_return = Decimal(0)
            db.add_account(account, txn)
            db.add_transaction(
                Transaction.simple(
                    date(2025, 12, 1), "Buy", account.handle, book.opening, str(1000 * (number + 1))
                ),
                txn,
            )
            handles.append(account.handle)
    result = projection.project(db, _scenario())
    chart = projection_balances_chart(result, {})
    keys = [series.key for series in chart.series]
    # Cash, the six largest funds, then Other: eight slots.
    assert keys[0] == "cash" and keys[-1] == "other" and len(keys) == 8
    assert chart.series[1].key == f"holding:{handles[8]}"
    assert chart.series[-1].values == (Money(1000 + 2000 + 3000),)
    assert sum((s.values[0] for s in chart.series), Money(0)) == result.rows[-1].net_worth


def test_the_projection_chart_names_what_changes_the_course(db, nest_egg):  # noqa: F811
    """A home is not an investment; a loan paid off and withdrawals starting are marked."""
    from breadsched.gen.engine.projection_result import projection_chart, projection_events
    from breadsched.gen.lib import Account, AccountType, Transaction

    book = nest_egg
    with db.transaction("Home and loan") as txn:
        home = Account(name="Home", atype=AccountType.ASSET, parent=book.assets)
        loan = Account(name="Car loan", atype=AccountType.LOAN, parent=book.liabilities)
        card = Account(name="Card", atype=AccountType.CREDIT, parent=book.liabilities)
        for account in (home, loan, card):
            db.add_account(account, txn)
        for when, into, out, amount in (
            (date(2025, 12, 1), home.handle, book.opening, "300000"),
            (date(2025, 12, 1), book.checking, book.opening, "9000"),
            (date(2025, 12, 1), book.checking, loan.handle, "4000"),
            (date(2025, 12, 1), book.checking, card.handle, "50"),
            (date(2026, 3, 10), loan.handle, book.checking, "4000"),
            (date(2026, 3, 10), card.handle, book.checking, "50"),
        ):
            db.add_transaction(Transaction.simple(when, "Posted", into, out, amount), txn)
    rule = Drawdown(book.ira, book.checking, date(2026, 6, 1), annual_amount=Money("1200"))
    result = projection.project(db, _scenario("Retire", rule))
    chart = projection_chart(result, currency="USD")

    assert [series.name for series in chart.series] == [
        "Cash",
        "Investments",
        "Other assets",
        "Net worth",
    ]
    assert chart.series[1].values[0] == Money(120000)
    assert set(chart.series[2].values) == {Money(300000)}
    assert projection_events(result) == [(2, "Car loan paid off"), (5, "IRA withdrawals start")]
    assert [(item.index, item.label) for item in chart.markers] == projection_events(result)
    assert (chart.notes[2], chart.notes[3]) == ("Car loan paid off", "")


def test_only_the_first_events_are_labelled_and_the_rest_stay_in_the_notes(db, book):
    from breadsched.gen.engine import projection_result

    result = projection.project(db, _scenario())
    result.withdrawals = [(f"Fund {n}", date(2026, n, 1)) for n in range(1, 9)]
    chart = projection_result.projection_chart(result)
    assert [item.index for item in chart.markers] == [0, 1, 2, 3, 4]
    assert chart.notes[7] == "Fund 8 withdrawals start"
