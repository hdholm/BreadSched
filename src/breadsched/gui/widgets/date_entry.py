"""Date entry fields that read dates as the register does.

:func:`attach_date_keys` gives a field the register's shortcut keys (through the
one :func:`~breadsched.gui.date_text.date_key`), and :func:`read_date` and
:func:`parse_date_text` read what it holds. When the field is left it shows the
date it holds as every desktop date is shown. The rules themselves, and the
style dates are shown in, are :mod:`breadsched.gui.date_text`'s, which this module
re-exports for the fields that import them from here.
"""

from __future__ import annotations

from datetime import date

from ...gen.engine.entry_input import EntryInputError
from ..date_text import (
    SETTING,
    date_examples,
    date_hint,
    date_key,
    date_style,
    parse_date_text,
    set_date_style,
    shown_date,
    shown_document,
    shown_text,
)
from ..gi_setup import Gdk, Gtk

__all__ = [
    "SETTING",
    "attach_date_keys",
    "date_examples",
    "date_hint",
    "date_key",
    "date_style",
    "parse_date_text",
    "read_date",
    "set_date_style",
    "shown_date",
    "shown_document",
    "shown_text",
]


def read_date(entry: Gtk.Editable, base: date | None = None) -> date:
    """The date typed in ``entry`` (see :func:`parse_date_text`)."""
    return parse_date_text(entry.get_text(), base)


def attach_date_keys(entry: Gtk.Entry) -> Gtk.Entry:
    """Give ``entry`` the register's date shortcuts, and tidy what it holds on leaving."""
    keys = Gtk.EventControllerKey()
    # The entry's own text widget takes a typed character before it would bubble up
    # to the entry, so the shortcuts are read first, on the way down to it.
    keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

    def on_key(_controller, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        character = chr(Gdk.keyval_to_unicode(keyval) or 0)
        # A key changes the date the field holds (or today, when empty); while a
        # date is only partly typed, the key is typed like any other.
        changed = date_key(entry.get_text(), character)
        if changed is None:
            return False
        entry.set_text(changed)
        entry.set_position(-1)
        return True

    keys.connect("key-pressed", on_key)
    entry.add_controller(keys)

    focus = Gtk.EventControllerFocus()

    def on_leave(*_args) -> None:
        text = entry.get_text()
        if not text.strip():
            return
        try:
            shown = shown_date(parse_date_text(text))
        except EntryInputError:
            return
        if shown != text:
            entry.set_text(shown)

    focus.connect("leave", on_leave)
    entry.add_controller(focus)
    return entry
