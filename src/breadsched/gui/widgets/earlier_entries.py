"""A running search's list of earlier entries under a description or notes field.

As in GnuCash's register, typing into a description, note, or memo lists the earlier
entries that match what has been typed so far, narrowing with each key; Down and Up
choose one, Enter or a click takes it, and Escape closes the list. Nothing is chosen
until the person picks, so what they typed is never replaced behind their back.

The register grid draws its own list beneath the cell it edits; this is the same list
for a plain ``Gtk.Entry`` or ``Gtk.TextView`` (the transaction editor's description
and notes). Both are filled from ``autocomplete.entry_choices`` through the book
server, so every field lists the same entries in the same order.
"""

from __future__ import annotations

from collections.abc import Callable

from ..gi_setup import Gdk, Gtk, Pango

__all__ = ["EarlierEntries", "attach_earlier_entries"]

#: Rows shown before the list scrolls.
_ROWS = 8


class EarlierEntries:
    """The list under one field. ``choices(text)`` gives the entries for what is
    typed; ``on_pick(text)``, when given, runs after one is taken."""

    def __init__(
        self,
        field: Gtk.Entry | Gtk.TextView,
        choices: Callable[[str], list[str]],
        on_pick: Callable[[str], object] | None = None,
    ) -> None:
        self.field = field
        self.choices = choices
        self.on_pick = on_pick
        #: Set while the field's text is changed here, so that change lists nothing.
        self._quiet = False

        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.list.set_can_focus(False)
        self.list.update_property([Gtk.AccessibleProperty.LABEL], ["Earlier entries like it"])
        self.list.connect("row-activated", lambda _box, row: self.pick(row.text))
        scroller = Gtk.ScrolledWindow(
            child=self.list, propagate_natural_height=True, max_content_height=_ROWS * 28
        )
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        # Not modal and never focused: typing stays in the field while it is open.
        self.popover = Gtk.Popover(
            child=scroller, autohide=False, has_arrow=False, position=Gtk.PositionType.BOTTOM
        )
        self.popover.set_can_focus(False)
        self.popover.set_parent(field)
        field.connect("destroy", lambda *_: self.popover.unparent())

        if isinstance(field, Gtk.TextView):
            field.get_buffer().connect("changed", lambda *_: self._changed())
        else:
            field.connect("changed", lambda *_: self._changed())
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key)
        field.add_controller(keys)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self.hide())
        field.add_controller(focus)

    # ------------------------------------------------------------------ text

    def text(self) -> str:
        if isinstance(self.field, Gtk.TextView):
            buffer = self.field.get_buffer()
            return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        return self.field.get_text()

    def _set_text(self, text: str) -> None:
        self._quiet = True
        try:
            if isinstance(self.field, Gtk.TextView):
                buffer = self.field.get_buffer()
                buffer.set_text(text)
                buffer.place_cursor(buffer.get_end_iter())
            else:
                self.field.set_text(text)
                self.field.set_position(-1)
        finally:
            self._quiet = False

    # ------------------------------------------------------------------ list

    def _changed(self) -> None:
        # Only what the person types lists anything: a proposal or a pick filling
        # the field, or a field not being typed in, does not.
        if self._quiet or not self.typing():
            return
        self.show(self.choices(self.text()))

    def typing(self) -> bool:
        """Whether the field has the keyboard focus (a ``Gtk.Entry`` keeps it on the
        text inside it)."""
        return bool(self.field.get_state_flags() & Gtk.StateFlags.FOCUS_WITHIN)

    def show(self, entries: list[str]) -> None:
        """List ``entries`` under the field, none chosen; none closes the list."""
        while (row := self.list.get_first_child()) is not None:
            self.list.remove(row)
        if not entries:
            self.hide()
            return
        for entry in entries:
            row = Gtk.ListBoxRow()
            row.text = entry
            label = Gtk.Label(
                label=entry.replace("\n", " "), xalign=0, ellipsize=Pango.EllipsizeMode.END
            )
            for side in ("start", "end"):
                getattr(label, f"set_margin_{side}")(8)
            row.set_child(label)
            self.list.append(row)
        self.list.unselect_all()
        self.popover.set_size_request(max(self.field.get_width(), 240), -1)
        self.popover.popup()

    def hide(self) -> None:
        self.popover.popdown()

    def shown(self) -> list[str]:
        """The entries listed, while the list is open."""
        if not self.popover.get_visible():
            return []
        found = []
        row = self.list.get_first_child()
        while row is not None:
            found.append(row.text)
            row = row.get_next_sibling()
        return found

    def chosen(self) -> str | None:
        row = self.list.get_selected_row() if self.popover.get_visible() else None
        return row.text if row is not None else None

    def step(self, by: int) -> None:
        """Choose the entry ``by`` rows down (up when negative)."""
        row = self.list.get_selected_row()
        index = row.get_index() + by if row is not None else (0 if by > 0 else -1)
        target = self.list.get_row_at_index(max(0, index))
        if target is not None:
            self.list.select_row(target)

    def pick(self, text: str) -> None:
        """Take ``text`` into the field, close the list, and tell ``on_pick``."""
        self._set_text(text)
        self.hide()
        self.field.grab_focus()
        if self.on_pick is not None:
            self.on_pick(text)

    def _key(self, _controller, keyval: int, _code: int, state: Gdk.ModifierType) -> bool:
        if not self.popover.get_visible():
            return False
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down):
            self.step(1)
            return True
        if keyval in (Gdk.KEY_Up, Gdk.KEY_KP_Up):
            self.step(-1)
            return True
        if keyval == Gdk.KEY_Escape:
            self.hide()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter):
            chosen = self.chosen()
            if chosen is not None:
                self.pick(chosen)
                return True
        return False


def attach_earlier_entries(
    field: Gtk.Entry | Gtk.TextView,
    choices: Callable[[str], list[str]],
    on_pick: Callable[[str], object] | None = None,
) -> EarlierEntries:
    """Give ``field`` the list of earlier entries; returns it."""
    return EarlierEntries(field, choices, on_pick)
