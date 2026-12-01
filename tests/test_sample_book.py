"""The learning book is synthetic, reproducible in meaning, and isolated."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from breadsched.cli.main import main as cli
from breadsched.gen.db.sqlite import DbSQLite
from breadsched.gen.engine import dashboard, schedule, valuation
from breadsched.gen.lib import Money
from breadsched.gen.sample_book import create_sample_book


def test_sample_book_has_dated_ledger_dashboard_and_plan(tmp_path):
    path = tmp_path / "sample.breadsched"
    create_sample_book(path, as_of=date(2026, 1, 15))
    db = DbSQLite()
    db.load(str(path), "r")
    try:
        assert db.get_metadata("book_name") == "SYNTHETIC SAMPLE — no real financial data"
        assert sum(1 for _ in db.iter_transactions()) == 7
        assert valuation.aggregate_value(
            db, as_of=date(2026, 1, 15), net_worth=True
        ).amount.value == Money(13400)
        board = dashboard.build(db, as_of=date(2026, 1, 15))
        assert board.report_summary()["net_worth"] == Money(13400)
        assert board.report_summary()["months_covered"] is not None
        occurrences = schedule.forecast_occurrences(db, date(2026, 2, 1), date(2026, 2, 28))
        assert len(occurrences) == 4
        assert {item.when for item in occurrences} == {date(2026, 2, day) for day in (5, 6, 12, 20)}
        assert sum(1 for item in db.iter_scheduled() if item.placeholder) == 1
    finally:
        db.close()


def test_sample_cli_reports_identity_and_does_not_replace_an_existing_book(tmp_path, capsys):
    path = tmp_path / "learning.breadsched"
    assert cli(["sample", str(path), "--as-of", "2026-12-31", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["synthetic"] is True
    assert payload["reference_date"] == "2026-12-31"
    db = DbSQLite()
    db.load(str(path), "r")
    try:
        assert {
            item.when
            for item in schedule.forecast_occurrences(db, date(2027, 1, 1), date(2027, 1, 31))
        } == {date(2027, 1, day) for day in (5, 6, 12, 20)}
    finally:
        db.close()
    original = path.read_bytes()
    assert cli(["sample", str(path), "--as-of", "2026-12-31"]) == 2
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("as_of", "wages", "rent"),
    [
        # Each item recurs from its next date on or after the day the sample is made.
        (date(2026, 12, 1), date(2026, 12, 5), date(2026, 12, 6)),
        (date(2026, 12, 6), date(2027, 1, 5), date(2026, 12, 6)),
        (date(2026, 12, 7), date(2027, 1, 5), date(2027, 1, 6)),
        (date(2026, 12, 31), date(2027, 1, 5), date(2027, 1, 6)),
    ],
)
def test_the_dashboard_always_shows_the_samples_bills_and_pay(tmp_path, as_of, wages, rent):
    """Whatever day a sample is made, its bills and pay fall in the Dashboard's 30 days."""
    path = tmp_path / "sample.breadsched"
    create_sample_book(path, as_of=as_of)
    db = DbSQLite()
    db.load(str(path), "r")
    try:
        starts = {item.name: item.recurrence.start for item in db.iter_scheduled()}
        assert (starts["Sample wages"], starts["Sample rent"]) == (wages, rent)
        assert all(as_of <= when <= as_of + timedelta(days=30) for when in starts.values())
        board = dashboard.build(db, as_of=as_of)
        assert board.due_within(30) and board.income_within(30) == Money(4200)
        assert not board.cash_flow_chart().empty
        # The recorded month stays the one before the date.
        assert {t.post_date.month for t in db.iter_transactions()} == {
            (as_of.replace(day=1) - timedelta(days=1)).month
        }
    finally:
        db.close()
