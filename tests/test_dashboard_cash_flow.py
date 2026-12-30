"""The Dashboard's cash-flow chart: cash on hand over the liquidity period.

The synthetic sample book, seen on 2026-03-15, has cash in the bank, bills and
wages scheduled each month, and a liquidity period of 30 days. The chart starts
at liquid cash less overdue bills and moves on each bill's, each estimate's, and
each pay's date, using the same bills, estimates, and income the *Needed* figure
counts.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from breadsched.gen.db.sqlite import DbSQLite
from breadsched.gen.engine import dashboard
from breadsched.gen.engine.chart_model import LINE
from breadsched.gen.lib import Money
from breadsched.gen.sample_book import create_sample_book
from breadsched.plugins.export.report_layout import ModelChart, dashboard_layout

AS_OF = date(2026, 3, 15)


@pytest.fixture
def board(tmp_path):
    path = tmp_path / "sample.breadsched"
    create_sample_book(path, as_of=AS_OF)
    db = DbSQLite()
    db.load(str(path))
    yield dashboard.build(db, as_of=AS_OF)
    db.close()


def _expected_end(board) -> Money:
    horizon = AS_OF + timedelta(days=board.config.liquidity_days)
    bills = sum(
        (
            bill.amount
            for bill in board.jar_rows
            if bill.next_due <= horizon and not (bill.estimate and bill.next_due < AS_OF)
        ),
        Money(0),
    )
    return board.liquid - bills + board.income_within(board.config.liquidity_days)


def test_the_chart_runs_daily_from_today_through_the_liquidity_period(board):
    chart = board.cash_flow_chart("USD")

    assert (chart.kind, chart.currency) == (LINE, "USD")
    assert chart.title == "Cash flow over the next 30 days"
    assert chart.categories[0] == AS_OF.isoformat()
    assert chart.categories[-1] == (AS_OF + timedelta(days=30)).isoformat()
    assert len(chart.categories) == 31
    [series] = chart.series
    assert series.name == "Cash on hand"
    # Every bill, estimate, and pay inside the period has moved the line by its amount.
    assert series.values[-1] == _expected_end(board)
    assert not chart.empty


def test_each_bill_and_pay_moves_the_line_on_its_own_date(board):
    values = board.cash_flow_chart().series[0].values
    days = {(bill.next_due - AS_OF).days: bill for bill in board.bills if bill.next_due >= AS_OF}
    day, bill = min(days.items())
    assert 0 < day <= 30
    income = sum(
        (amount for when, amount in board._income_events if when == bill.next_due), Money(0)
    )
    others = sum(
        (item.amount for item in board.jar_rows if item.next_due == bill.next_due), Money(0)
    )
    assert values[day] - values[day - 1] == income - others


def test_the_line_steps_and_each_day_says_what_moved_it(board):
    """Cash falls on the day a bill is due, not gradually over the days before it."""
    chart = board.cash_flow_chart()
    assert chart.stepped
    assert len(chart.notes) == len(chart.categories)
    due = next(bill for bill in board.bills if AS_OF < bill.next_due)
    day = (due.next_due - AS_OF).days
    assert f"{due.name}: -{due.amount.format()}" in chart.notes[day].split("\n")
    quiet = next(i for i, note in enumerate(chart.notes) if i and not note)
    values = chart.series[0].values
    assert values[quiet] == values[quiet - 1]


def test_money_kept_for_goals_is_a_line_the_cash_should_stay_above(board):
    assert [series.key for series in board.cash_flow_chart().series] == ["cash"]
    board.config.reserve = Money("500")
    chart = board.cash_flow_chart()
    kept = chart.series[1]
    assert (kept.key, kept.name) == ("kept", "Kept for goals and reserve")
    assert set(kept.values) == {Money("500")}


def test_marker_labels_never_overlap():
    """Labels close together go on rows of their own, in every interface."""
    from breadsched.gen.engine.chart_model import ChartMarker, ChartModel, ChartSeries
    from breadsched.presentation import chart_line_layout

    model = ChartModel(
        "m",
        "M",
        LINE,
        tuple(str(i) for i in range(30)),
        (ChartSeries("a", "A", (Money(1),) * 30, 1),),
        markers=(
            ChartMarker(3, "Lowest: 1,000.00"),
            ChartMarker(4, "Mortgage -1,589.89"),
            ChartMarker(25, "Pay"),
        ),
    )
    assert chart_line_layout(model, 0, 0, 900, 200).marker_rows == (0, 1, 0)


def test_marker_labels_keep_clear_of_a_line_near_the_top():
    from breadsched.gen.engine.chart_model import ChartMarker, ChartModel, ChartSeries
    from breadsched.presentation import chart_line_layout

    def low(at_marker: int) -> bool:
        values = (Money(at_marker), Money(100))
        series = (ChartSeries("a", "A", values, 1),)
        model = ChartModel("m", "M", LINE, ("x", "y"), series, markers=(ChartMarker(0, "Here"),))
        return chart_line_layout(model, 0, 0, 900, 200).markers_low

    assert low(95) and not low(5)


def test_todays_cash_is_split_into_what_it_is_for(board):
    from breadsched.gen.engine.chart_model import SPLIT

    board.config.reserve = Money("500")
    chart = board.cash_split_chart("USD")
    parts = {series.key: series.values[0] for series in chart.series}
    assert chart.kind == SPLIT and not chart.empty
    assert parts["free"] == board.available
    assert parts["reserve"] == Money("500")
    # The parts are the whole of the cash, and nothing else.
    assert sum(parts.values(), Money(0)) == board.liquid == chart.totals[0]
    assert chart.title.startswith(f"{board.available.format()} free to spend")


def test_cash_that_does_not_cover_what_it_is_for_says_how_much_is_missing(board):
    board.config.reserve = board.liquid + Money("100")
    chart = board.cash_split_chart()
    assert "free" not in {series.key for series in chart.series}
    assert chart.title.startswith(f"{(-board.available).format()} short")


def test_cash_that_cannot_be_valued_is_not_drawn(board):
    board.liquid_missing_quotes = ("EUR",)
    assert board.cash_split_chart().empty
    text = dashboard_layout(board).text()
    assert "Free to spend" in text and "Missing reporting-currency quote" in text


def test_a_split_charts_legend_wraps_when_narrow(board):
    from breadsched.presentation import chart_own_height, chart_split_layout

    board.config.reserve = Money("500")
    chart = board.cash_split_chart()
    assert chart_own_height(chart, 200) > chart_own_height(chart, 1200)
    layout = chart_split_layout(chart, 1200)
    end = layout.segments[-1]
    assert round(end.x + end.width, 6) == 1200


def test_an_overdue_bill_lowers_the_first_day_and_the_lowest_day_is_marked(board):
    first = board.bills[0]
    late = replace(first, next_due=AS_OF - timedelta(days=3), amount=Money("20000.00"))
    board.pending = [late if row is first else row for row in board.pending]

    chart = board.cash_flow_chart()

    values = chart.series[0].values
    assert values[0] <= board.liquid - Money("20000.00")
    lowest = values.index(min(values))
    if lowest:
        assert chart.markers[0].index == lowest
        assert chart.markers[0].label.startswith("Lowest: ")
    else:
        assert not any(marker.label.startswith("Lowest") for marker in chart.markers)


def test_a_long_period_is_drawn_by_the_week(board):
    board.config.liquidity_days = 180
    chart = board.cash_flow_chart()

    assert len(chart.categories) == 26
    assert chart.categories[1] == (AS_OF + timedelta(days=7)).isoformat()
    assert chart.title == "Cash flow over the next 180 days"


def test_nothing_dated_in_the_period_draws_nothing(board):
    board.pending = []
    board.estimates = []
    board._income_events = []

    assert board.cash_flow_chart().empty


def test_the_printed_dashboard_carries_the_chart_unless_its_section_is_hidden(board):
    def charts(document):
        return [
            block
            for section in document.sections
            for block in section.blocks
            if isinstance(block, ModelChart)
        ]

    shown = dashboard_layout(board)
    assert [item.model.key for item in charts(shown)] == [
        "dashboard-cash-split",
        "dashboard-cash-flow",
    ]
    assert "Cash flow over the next 30 days" in shown.text()

    board.config.sections["cash_flow"] = False
    assert [item.model.key for item in charts(dashboard_layout(board))] == ["dashboard-cash-split"]


def test_the_browser_draws_every_kind_of_chart_an_engine_describes():
    from pathlib import Path

    import breadsched.web
    from breadsched.gen.engine import chart_model

    core = (Path(breadsched.web.__file__).parent / "static" / "core.js").read_text("utf-8")
    for kind in (chart_model.SPLIT, chart_model.RANKED, chart_model.PIE):
        assert f'model.kind === "{kind}"' in core
    assert "model.stepped" in core and "model.notes" in core


def test_a_short_marker_label_is_not_run_into_the_next():
    """ "Today" one column before a longer label reads as one word on the same row."""
    from breadsched.presentation.charts import _marker_rows

    assert _marker_rows(((100.0, "Today"), (135.0, "Lowest: 10.00")), 900.0) == (0, 1)
    assert _marker_rows(((100.0, "Today"), (150.0, "Lowest: 10.00")), 900.0) == (0, 0)
