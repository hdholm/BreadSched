"""Representative schedule fidelity and source-ownership contracts.

The small generated fixtures in this module intentionally exercise several
features together.  Isolated parser tests are useful, but they do not prove that a
realistic definition remains coherent after persistence or source refresh.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from gnucash_xml_fixtures import create_xml_book

from breadsched.gen.engine import schedule
from breadsched.gen.lib import (
    Money,
    PeriodType,
    PlanningFlowKind,
    Recurrence,
    ScheduledSplit,
    ScheduledTransaction,
    ScheduledVersion,
    ScheduleGrowthPolicy,
    WeekendAdjust,
)
from breadsched.plugins.importer import gnucash_sqlite, gnucash_xml


def test_native_schedule_matrix_round_trips_without_normalization(db, book):
    source = ScheduledTransaction(
        name="Semi-monthly benefit funding",
        description="Native schedule with every supported local extension",
        recurrence=Recurrence(
            period=PeriodType.SEMI_MONTH,
            interval=2,
            start=date(2026, 1, 15),
            count=7,
            day_of_month=1,
            second_day_of_month=15,
            weekend_adjust=WeekendAdjust.NEXT,
        ),
        splits=[
            ScheduledSplit(
                book.savings,
                "525",
                memo="restricted contribution",
                planning_flow=PlanningFlowKind.BENEFIT_FUNDING,
            ),
            ScheduledSplit(book.checking, "-525", memo="cash funding"),
        ],
        auto_create=True,
        advance_days=9,
        growth_policy=ScheduleGrowthPolicy.NONE,
        skipped=[date(2026, 3, 2)],
    )
    source.versions = [
        ScheduledVersion.moving("from", source.splits, Money("550"), start=date(2026, 7, 1)),
        ScheduledVersion.moving("month", source.splits, Money("600"), month=12),
        ScheduledVersion.moving("once", source.splits, Money("575"), start=date(2026, 5, 1)),
    ]
    source.variables = {"employee_rate": "0.05"}
    source.last_posted = date(2026, 1, 15)

    with db.transaction("store fidelity fixture") as txn:
        db.add_scheduled(source, txn)

    restored = db.get_scheduled(source.handle)
    assert restored is not None
    assert restored.serialize() == source.serialize()
    assert restored.recurrence.occurrences(date(2026, 8, 31)) == [
        date(2026, 1, 15),
        date(2026, 3, 2),
        date(2026, 3, 16),
        date(2026, 5, 1),
        date(2026, 5, 15),
        date(2026, 7, 1),
        date(2026, 7, 15),
    ]


def test_sqlite_import_matrix_preserves_bounds_flags_formulas_and_adjustment(
    db, gnucash_sqlite_path
):
    with closing(sqlite3.connect(gnucash_sqlite_path.path)) as conn, conn:
        conn.execute(
            "UPDATE schedxactions SET auto_create=0, adv_creation=9, "
            "end_date='20260301', num_occur=4"
        )
        conn.execute(
            "UPDATE recurrences SET recurrence_mult=2, recurrence_period_type='week', "
            "recurrence_period_start='20260103', recurrence_weekend_adjust='forward'"
        )
        for split_guid, value in conn.execute(
            "SELECT guid, value_num FROM splits WHERE account_guid=?",
            (gnucash_sqlite_path.ids.template,),
        ):
            key = "debit-formula" if value > 0 else "credit-formula"
            conn.execute(
                "INSERT INTO slots (obj_guid,name,slot_type,string_val) VALUES (?,?,?,?)",
                (split_guid, f"sched-xaction/{key}", 4, "1800 + 25"),
            )

    gnucash_sqlite.import_book(db, gnucash_sqlite_path.path)
    imported = db.get_scheduled(gnucash_sqlite_path.ids.sched)

    assert imported is not None
    assert imported.auto_create is False
    assert imported.advance_days == 9
    assert imported.recurrence.period is PeriodType.WEEK
    assert imported.recurrence.interval == 2
    assert imported.recurrence.end == date(2026, 3, 1)
    assert imported.recurrence.count == 4
    assert imported.recurrence.weekend_adjust is WeekendAdjust.NEXT
    assert imported.recurrence.occurrences(date(2026, 3, 31)) == [
        date(2026, 1, 5),
        date(2026, 1, 19),
        date(2026, 2, 2),
        date(2026, 2, 16),
    ]
    assert {split.formula for split in imported.splits} == {
        "1800 + 25",
        "-(1800 + 25)",
    }
    assert imported.imbalance() == Money(0)


def test_xml_import_matrix_preserves_month_end_bounds_and_weekend_adjustment(db, tmp_path):
    source = create_xml_book(tmp_path / "matrix.gnucash", compress=False)
    body = source.body.replace(
        "<sx:start><gdate>2026-01-01</gdate></sx:start>",
        "<sx:start><gdate>2026-01-31</gdate></sx:start>\n"
        "    <sx:end><gdate>2026-04-30</gdate></sx:end>\n"
        "    <sx:num-occur>4</sx:num-occur>",
    ).replace(
        "<recurrence:period_type>month</recurrence:period_type>\n"
        "        <recurrence:start><gdate>2026-01-01</gdate></recurrence:start>",
        "<recurrence:period_type>end of month</recurrence:period_type>\n"
        "        <recurrence:start><gdate>2026-01-31</gdate></recurrence:start>\n"
        "        <recurrence:weekend_adj>back</recurrence:weekend_adj>",
    )
    (tmp_path / "matrix.gnucash").write_text(body, encoding="utf-8")

    gnucash_xml.import_book(db, tmp_path / "matrix.gnucash")
    imported = db.get_scheduled(source.schedule)

    assert imported is not None
    assert imported.recurrence.period is PeriodType.MONTH
    assert imported.recurrence.day_of_month == -1
    assert imported.recurrence.end == date(2026, 4, 30)
    assert imported.recurrence.count == 4
    assert imported.recurrence.weekend_adjust is WeekendAdjust.PREVIOUS
    assert imported.recurrence.occurrences(date(2026, 5, 31)) == [
        date(2026, 1, 30),
        date(2026, 2, 27),
        date(2026, 3, 31),
        date(2026, 4, 30),
    ]


@pytest.mark.parametrize(
    ("source_kind", "period_name", "start", "period", "expected"),
    [
        (
            "sqlite",
            "nth weekday",
            "20260113",
            PeriodType.NTH_WEEKDAY,
            [date(2026, 1, 13), date(2026, 2, 10), date(2026, 3, 10)],
        ),
        (
            "xml",
            "last weekday",
            "2026-01-06",
            PeriodType.LAST_WEEKDAY,
            [date(2026, 1, 27), date(2026, 2, 24), date(2026, 3, 31)],
        ),
    ],
)
def test_gnucash_advanced_recurrence_import_is_editable_and_convergent(
    db,
    tmp_path,
    gnucash_sqlite_path,
    source_kind,
    period_name,
    start,
    period,
    expected,
):
    if source_kind == "sqlite":
        path = gnucash_sqlite_path.path
        handle = gnucash_sqlite_path.ids.sched
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(
                "UPDATE recurrences SET recurrence_period_type=?, recurrence_period_start=?",
                (period_name, start),
            )
        importer = gnucash_sqlite.import_book
    else:
        source = create_xml_book(tmp_path / "advanced.gnucash", compress=False)
        path = Path(source.path)
        handle = source.schedule
        path.write_text(
            source.body.replace(
                "<recurrence:period_type>month</recurrence:period_type>",
                f"<recurrence:period_type>{period_name}</recurrence:period_type>",
            ).replace(
                "<recurrence:start><gdate>2026-01-01</gdate></recurrence:start>",
                f"<recurrence:start><gdate>{start}</gdate></recurrence:start>",
            ),
            encoding="utf-8",
        )
        importer = gnucash_xml.import_book

    importer(db, path)
    imported = db.get_scheduled(handle)
    assert imported is not None
    assert imported.recurrence.period is period
    assert imported.recurrence.occurrences(date(2026, 3, 31)) == expected
    assert schedule.schedule_edit_projection(db, imported).editability.mode is not (
        schedule.ScheduleEditorMode.READ_ONLY
    )

    serialized = imported.serialize()
    importer(db, path)
    refreshed = db.get_scheduled(handle)
    assert refreshed is not None
    assert refreshed.serialize() == serialized
    assert len(list(db.iter_scheduled())) == 1


@pytest.mark.parametrize(
    ("source_kind", "period_name", "mult", "unit", "period"),
    [
        ("sqlite", "week", 4, "weeks", PeriodType.WEEK),
        ("xml", "week", 4, "weeks", PeriodType.WEEK),
        ("sqlite", "month", 2, "months", PeriodType.MONTH),
        ("xml", "year", 3, "years", PeriodType.YEAR),
    ],
)
def test_any_imported_interval_is_an_ordinary_editable_rule(
    db, tmp_path, gnucash_sqlite_path, source_kind, period_name, mult, unit, period
):
    """#370: every 4 weeks (or 2 months, 3 years) round-trips the simple editors."""
    from breadsched.web.schedule_controls import (
        frequency_key,
        schedule_recurrence,
        simple_schedule_parts,
        weekend_key,
    )

    if source_kind == "sqlite":
        path = gnucash_sqlite_path.path
        handle = gnucash_sqlite_path.ids.sched
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(
                "UPDATE recurrences SET recurrence_mult=?, recurrence_period_type=?, "
                "recurrence_period_start='20260106'",
                (mult, period_name),
            )
        importer = gnucash_sqlite.import_book
    else:
        source = create_xml_book(tmp_path / "interval.gnucash", compress=False)
        path = Path(source.path)
        handle = source.schedule
        path.write_text(
            source.body.replace(
                "<recurrence:mult>1</recurrence:mult>", f"<recurrence:mult>{mult}</recurrence:mult>"
            )
            .replace(
                "<recurrence:period_type>month</recurrence:period_type>",
                f"<recurrence:period_type>{period_name}</recurrence:period_type>",
            )
            .replace(
                "<recurrence:start><gdate>2026-01-01</gdate></recurrence:start>",
                "<recurrence:start><gdate>2026-01-06</gdate></recurrence:start>",
            ),
            encoding="utf-8",
        )
        importer = gnucash_xml.import_book

    importer(db, path)
    imported = db.get_scheduled(handle)
    assert imported is not None
    assert (imported.recurrence.period, imported.recurrence.interval) == (period, mult)
    projection = schedule.schedule_edit_projection(db, imported)
    assert projection.editability.mode is schedule.ScheduleEditorMode.FIXED
    assert simple_schedule_parts(db, imported) is not None
    assert frequency_key(imported.recurrence) == unit

    # The editors' controls, as shown, give back exactly the imported rule.
    rule = imported.recurrence
    reproduced = schedule_recurrence(
        {
            "frequency": frequency_key(rule),
            "interval": rule.interval,
            "start": rule.start.isoformat(),
            "end": rule.end.isoformat() if rule.end else None,
            "count": rule.count,
            "weekend": weekend_key(rule.weekend_adjust),
        },
        imported,
    )
    assert reproduced.serialize() == rule.serialize()

    serialized = imported.serialize()
    importer(db, path)
    refreshed = db.get_scheduled(handle)
    assert refreshed is not None
    assert refreshed.serialize() == serialized


@pytest.mark.parametrize("source_kind", ["sqlite", "xml"])
def test_multiple_source_recurrences_are_preserved_but_never_executed(
    db, tmp_path, gnucash_sqlite_path, source_kind
):
    if source_kind == "sqlite":
        path = gnucash_sqlite_path.path
        handle = gnucash_sqlite_path.ids.sched
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(
                "INSERT INTO recurrences (obj_guid,recurrence_mult,"
                "recurrence_period_type,recurrence_period_start,"
                "recurrence_weekend_adjust) VALUES (?,?,?,?,?)",
                (handle, 1, "week", "20260115", "none"),
            )
        result = gnucash_sqlite.import_book(db, path)
    else:
        source = create_xml_book(tmp_path / "multiple.gnucash", compress=False)
        path = tmp_path / "multiple.gnucash"
        handle = source.schedule
        recurrence = (
            '      <gnc:recurrence version="1.0.0">\n'
            "        <recurrence:mult>1</recurrence:mult>\n"
            "        <recurrence:period_type>week</recurrence:period_type>\n"
            "        <recurrence:start><gdate>2026-01-15</gdate></recurrence:start>\n"
            "      </gnc:recurrence>\n"
        )
        path.write_text(
            source.body.replace("    </sx:schedule>", recurrence + "    </sx:schedule>"),
            encoding="utf-8",
        )
        result = gnucash_xml.import_book(db, path)

    imported = db.get_scheduled(handle)
    assert imported is not None
    assert isinstance(imported.source_recurrence, list)
    assert len(imported.source_recurrence) == 2
    assert "multiple recurrence rules" in imported.unsupported_reason
    assert imported.usable is False
    assert schedule.forecast_occurrences(db, date(2026, 1, 1), date(2027, 1, 1)) == []
    assert any("excluded from planning and posting" in item for item in result.warnings)


def _second_rule(source_kind, db, tmp_path, gnucash_sqlite_path, period, mult, start):
    """Import the fixture's monthly schedule (from the 1st) with a second rule."""
    if source_kind == "sqlite":
        path = gnucash_sqlite_path.path
        handle = gnucash_sqlite_path.ids.sched
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(
                "INSERT INTO recurrences (obj_guid,recurrence_mult,"
                "recurrence_period_type,recurrence_period_start,"
                "recurrence_weekend_adjust) VALUES (?,?,?,?,?)",
                (handle, mult, period, start.strftime("%Y%m%d"), "none"),
            )
        gnucash_sqlite.import_book(db, path)
        return db.get_scheduled(handle)
    source = create_xml_book(tmp_path / "twice.gnucash", compress=False)
    path = tmp_path / "twice.gnucash"
    recurrence = (
        '      <gnc:recurrence version="1.0.0">\n'
        f"        <recurrence:mult>{mult}</recurrence:mult>\n"
        f"        <recurrence:period_type>{period}</recurrence:period_type>\n"
        f"        <recurrence:start><gdate>{start.isoformat()}</gdate></recurrence:start>\n"
        "      </gnc:recurrence>\n"
    )
    path.write_text(
        source.body.replace("    </sx:schedule>", recurrence + "    </sx:schedule>"),
        encoding="utf-8",
    )
    gnucash_xml.import_book(db, path)
    return db.get_scheduled(source.schedule)


@pytest.mark.parametrize("source_kind", ["sqlite", "xml"])
def test_gnucash_twice_a_month_is_read_as_twice_a_month(
    db, tmp_path, gnucash_sqlite_path, source_kind
):
    """GnuCash has no twice-a-month period: it writes two monthly rules (the 1st and
    the 15th, or a day and the month end). Such a pair is read as twice a month, to
    plan and post like any other schedule, rather than kept for inspection only."""
    imported = _second_rule(
        source_kind, db, tmp_path, gnucash_sqlite_path, "month", 1, date(2026, 1, 15)
    )
    assert imported.unsupported_reason == "" and imported.usable
    assert imported.recurrence.period is PeriodType.SEMI_MONTH
    assert imported.recurrence.occurrences(date(2026, 2, 28)) == [
        date(2026, 1, 1),
        date(2026, 1, 15),
        date(2026, 2, 1),
        date(2026, 2, 15),
    ]


@pytest.mark.parametrize("source_kind", ["sqlite", "xml"])
def test_gnucash_twice_a_month_with_the_month_end(db, tmp_path, gnucash_sqlite_path, source_kind):
    imported = _second_rule(
        source_kind, db, tmp_path, gnucash_sqlite_path, "end of month", 1, date(2026, 1, 31)
    )
    assert imported.recurrence.period is PeriodType.SEMI_MONTH
    assert imported.recurrence.occurrences(date(2026, 2, 28))[-2:] == [
        date(2026, 2, 1),
        date(2026, 2, 28),
    ]


@pytest.mark.parametrize("source_kind", ["sqlite", "xml"])
def test_two_monthly_rules_that_are_not_twice_a_month_stay_for_inspection(
    db, tmp_path, gnucash_sqlite_path, source_kind
):
    # Every other month on the 15th beside monthly on the 1st is no single rule.
    imported = _second_rule(
        source_kind, db, tmp_path, gnucash_sqlite_path, "month", 2, date(2026, 1, 15)
    )
    assert "multiple recurrence rules" in imported.unsupported_reason
    assert imported.usable is False


def test_source_refresh_retains_only_breadsched_owned_schedule_state(db, gnucash_sqlite_path):
    gnucash_sqlite.import_book(db, gnucash_sqlite_path.path)
    imported = db.get_scheduled(gnucash_sqlite_path.ids.sched)
    assert imported is not None
    expense = next(split for split in imported.splits if split.resolve() > 0)
    expense.planning_flow = PlanningFlowKind.BENEFIT_FUNDING
    imported.description = "Local planning note"
    imported.growth_policy = ScheduleGrowthPolicy.NONE
    imported.versions = [
        ScheduledVersion(
            "from",
            [
                ScheduledSplit(split.account, "1950" if split is expense else "-1950")
                for split in imported.splits
            ],
            start=date(2026, 7, 1),
        ),
        ScheduledVersion.moving("month", imported.splits, Money("2000"), month=12),
        ScheduledVersion.moving("once", imported.splits, Money("1850"), start=date(2026, 5, 1)),
    ]
    imported.variables = {"annual_rate": "0.04"}
    imported.skipped = [date(2026, 2, 1)]
    imported.last_posted = date(2026, 1, 1)
    with db.transaction("add local schedule state") as txn:
        db.commit_scheduled(imported, txn)

    with closing(sqlite3.connect(gnucash_sqlite_path.path)) as conn, conn:
        conn.execute(
            "UPDATE schedxactions SET name='Rent refreshed by source', enabled=0, adv_creation=12"
        )
        conn.execute("UPDATE recurrences SET recurrence_mult=2")
    gnucash_sqlite.import_book(db, gnucash_sqlite_path.path)
    refreshed = db.get_scheduled(imported.handle)

    assert refreshed is not None
    assert refreshed.name == "Rent refreshed by source"
    assert refreshed.enabled is False
    assert refreshed.advance_days == 12
    assert refreshed.recurrence.interval == 2
    assert refreshed.description == "Local planning note"
    assert refreshed.growth_policy is ScheduleGrowthPolicy.NONE
    # Versions are BreadSched's own: a refresh keeps every one as it was.
    assert [version.serialize() for version in refreshed.versions] == [
        version.serialize() for version in imported.versions
    ]
    assert refreshed.variables == {"annual_rate": "0.04"}
    assert refreshed.skipped == [date(2026, 2, 1)]
    assert refreshed.last_posted == date(2026, 1, 1)
    retained_expense = next(split for split in refreshed.splits if split.resolve() > 0)
    assert retained_expense.planning_flow is PlanningFlowKind.BENEFIT_FUNDING


@pytest.mark.parametrize("source_kind", ["sqlite", "xml"])
def test_imported_formula_edits_round_trip_and_source_refresh_respects_ownership(
    db, tmp_path, gnucash_sqlite_path, source_kind
):
    if source_kind == "sqlite":
        path = gnucash_sqlite_path.path
        handle = gnucash_sqlite_path.ids.sched
        with closing(sqlite3.connect(path)) as conn, conn:
            for split_guid, value in conn.execute(
                "SELECT guid, value_num FROM splits WHERE account_guid=?",
                (gnucash_sqlite_path.ids.template,),
            ):
                key = "debit-formula" if value > 0 else "credit-formula"
                conn.execute(
                    "INSERT INTO slots (obj_guid,name,slot_type,string_val) VALUES (?,?,?,?)",
                    (split_guid, f"sched-xaction/{key}", 4, "100 + period"),
                )
        importer = gnucash_sqlite.import_book
    else:
        source = create_xml_book(tmp_path / "formula-matrix.gnucash", compress=False)
        path = source.path
        handle = source.schedule
        (tmp_path / "formula-matrix.gnucash").write_text(
            source.body.replace(">1800.00<", ">100 + period<"),
            encoding="utf-8",
        )
        importer = gnucash_xml.import_book

    importer(db, path)
    imported = db.get_scheduled(handle)
    assert imported is not None
    projection = schedule.schedule_edit_projection(db, imported)
    assert projection.editability.mode is schedule.ScheduleEditorMode.FORMULA
    assert set(projection.formula_split_indices) == {0, 1}

    positive = next(
        index
        for index in projection.formula_split_indices
        if imported.splits[index].resolve(imported.context(imported.recurrence.start)) > 0
    )
    formulas = {
        index: "base + period" if index == positive else "-(base + period)"
        for index in projection.formula_split_indices
    }
    legs = []
    for index, split in enumerate(imported.splits):
        leg = ScheduledSplit.from_dict(split.serialize())
        leg.formula = formulas[index]
        legs.append(leg)
    edited = schedule.apply_formula_legs(db, imported, legs, {"base": "120"})
    edited.skipped = [edited.recurrence.start]
    with db.transaction("Edit imported formula inputs") as txn:
        db.commit_scheduled(edited, txn)

    restored = db.get_scheduled(handle)
    assert restored is not None
    assert [split.formula for split in restored.splits] == [
        formulas[index] for index in range(len(restored.splits))
    ]
    assert restored.variables == {"base": "120"}
    assert restored.skipped == [restored.recurrence.start]

    importer(db, path)
    refreshed = db.get_scheduled(handle)
    assert refreshed is not None
    assert {split.formula for split in refreshed.splits} == {
        "100 + period",
        "-(100 + period)",
    }
    assert refreshed.variables == {"base": "120"}
    assert refreshed.skipped == [refreshed.recurrence.start]
