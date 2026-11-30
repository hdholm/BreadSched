"""Request-body fields, read one way by every web adapter and book-server codec."""

from __future__ import annotations

from datetime import date

import pytest

from breadsched.api.fields import (
    date_field,
    optional_date,
    optional_text,
    stripped_text,
    text_field,
)


def test_text_is_required_unless_a_default_is_given():
    assert text_field({"name": "Rent"}, "name") == "Rent"
    assert text_field({}, "encoding", default="auto") == "auto"
    assert text_field({"encoding": None}, "encoding", default="auto") == "auto"
    for payload in ({}, {"name": None}, {"name": 3}):
        with pytest.raises(ValueError, match="name must be text"):
            text_field(payload, "name")


def test_optional_text_is_none_when_missing_and_refuses_what_is_not_text():
    assert optional_text({}, "memo") is None
    assert optional_text({"memo": None}, "memo") is None
    assert optional_text({"memo": ""}, "memo") == ""
    with pytest.raises(ValueError, match="memo must be text"):
        optional_text({"memo": 1}, "memo")


def test_dates_are_iso_and_an_optional_blank_is_none():
    assert date_field({"start": " 2026-12-01 "}, "start") == date(2026, 12, 1)
    assert optional_date({"start": "  "}, "start") is None
    assert optional_date({}, "start") is None
    for payload in ({}, {"start": "12/1/2026"}):
        with pytest.raises(ValueError, match="start must be YYYY-MM-DD"):
            date_field(payload, "start")


def test_stripped_text_reads_a_left_out_or_null_field_as_empty():
    assert stripped_text({"provider": "  Clinic "}, "provider") == "Clinic"
    assert stripped_text({"receivable": None}, "receivable") == ""
    assert stripped_text({}, "handle") == ""
    with pytest.raises(ValueError, match="note must be text"):
        stripped_text({"note": 5}, "note")
