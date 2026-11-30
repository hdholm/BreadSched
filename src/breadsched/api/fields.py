"""Fields of a request body, read one way by every adapter and codec.

The browser's adapters (``web/*_resource.py``) and the book server's codecs each
read text and dates from a JSON object; each had its own copy of these, with
small differences in what a missing field meant. A field that must be text and is
not is refused with the same message everywhere.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

__all__ = ["date_field", "optional_date", "optional_text", "stripped_text", "text_field"]


def text_field(payload: Mapping[str, Any], key: str, *, default: str | None = None) -> str:
    """``payload[key]`` as text; a missing (or null) field is ``default`` when one
    is given, and refused otherwise."""
    value = payload.get(key)
    if value is None and default is not None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    return value


def optional_text(payload: Mapping[str, Any], key: str) -> str | None:
    """``payload[key]`` as text, or None when it is missing or null."""
    if payload.get(key) is None:
        return None
    return text_field(payload, key)


def stripped_text(payload: Mapping[str, Any], key: str) -> str:
    """``payload[key]`` as text without surrounding spaces; empty when it is missing
    or null (an optional field a form may leave out, or send as null)."""
    return (optional_text(payload, key) or "").strip()


def date_field(payload: Mapping[str, Any], key: str) -> date:
    """``payload[key]`` as a ``YYYY-MM-DD`` date."""
    try:
        return date.fromisoformat(text_field(payload, key, default="").strip())
    except ValueError:
        raise ValueError(f"{key} must be YYYY-MM-DD") from None


def optional_date(payload: Mapping[str, Any], key: str) -> date | None:
    """``payload[key]`` as a date, or None when it is missing, null, or blank."""
    if not (optional_text(payload, key) or "").strip():
        return None
    return date_field(payload, key)
