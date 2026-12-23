"""A breadlet's declared options as desktop widgets, and the text they hold.

Breadlet Reports and the setup guide both build their forms here, from each
option's kind (``gen.plug.BreadletOption``): a date, a whole number, an amount, a
percentage or text in an entry, one of its choices in a drop-down, any of them as
check buttons, and on/off as one check button. The text read back is what the
shared ``resolve_options`` validates, as in the browser. An option asked only
after an earlier answer (``shown_if``) shows once that answer asks for it, by the
shared ``asked_options``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date

from ...gen.plug import BreadletOption, asked_options
from ..gi_setup import Gtk
from .choice import bounded_dropdown
from .date_entry import attach_date_keys, parse_date_text, shown_text

__all__ = ["BreadletInputs"]

_TRUE = ("true", "yes", "1", "on")


class BreadletInputs:
    """One widget per option, by key, each with its label."""

    def __init__(
        self,
        options: Sequence[BreadletOption],
        today: date,
        *,
        on_activate: Callable[[], object] | None = None,
        on_change: Callable[[], object] | None = None,
    ) -> None:
        self.options = tuple(options)
        self.today = today
        self.widgets: dict[str, Gtk.Widget] = {}
        self.labels: dict[str, Gtk.Label] = {}
        self._on_change = on_change
        #: A ``choices`` option's check buttons, by option key: (value, button).
        self.checks: dict[str, list[tuple[str, Gtk.CheckButton]]] = {}
        for option in self.options:
            widget = self._widget(option, on_activate)
            widget.update_property([Gtk.AccessibleProperty.LABEL], [option.label])
            if option.help:
                widget.set_tooltip_text(option.help)
            label = Gtk.Label(label=option.label, xalign=0)
            if option.help:
                label.set_tooltip_text(option.help)
            self.widgets[option.key] = widget
            self.labels[option.key] = label

    def _changed(self, *_args) -> None:
        self.refresh()
        if self._on_change is not None:
            self._on_change()

    def _widget(
        self, option: BreadletOption, on_activate: Callable[[], object] | None
    ) -> Gtk.Widget:
        default = option.default_text(self.today)
        if option.kind == "choice":
            widget = bounded_dropdown([label for _value, label in option.choices])
            values = [value for value, _label in option.choices]
            if default in values:
                widget.set_selected(values.index(default))
            widget.connect("notify::selected", self._changed)
            return widget
        if option.kind == "flag":
            check = Gtk.CheckButton(active=default.lower() in _TRUE)
            check.connect("toggled", self._changed)
            return check
        if option.kind == "choices":
            chosen = {item.strip() for item in default.split(",")}
            box = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4)
            self.checks[option.key] = []
            for value, label in option.choices:
                button = Gtk.CheckButton(label=label, active=value in chosen)
                button.connect("toggled", self._changed)
                box.append(button)
                self.checks[option.key].append((value, button))
            return box
        entry = Gtk.Entry(
            text=default, width_chars=11 if option.kind in ("date", "integer") else 24
        )
        if option.kind == "date":
            attach_date_keys(entry)
            # The default is ISO; show it as the desktop shows dates.
            entry.set_text(shown_text(default))
        if option.help:
            entry.set_placeholder_text(option.help)
        if on_activate is not None:
            entry.connect("activate", lambda *_: on_activate())
        entry.connect("changed", self._changed)
        return entry

    def given(self) -> dict[str, str]:
        """The text of each option, as the shared option parser reads it."""
        given: dict[str, str] = {}
        for option in self.options:
            widget = self.widgets[option.key]
            if isinstance(widget, Gtk.DropDown):
                index = widget.get_selected()
                given[option.key] = option.choices[index][0] if index < len(option.choices) else ""
            elif isinstance(widget, Gtk.CheckButton):
                given[option.key] = "true" if widget.get_active() else "false"
            elif option.key in self.checks:
                given[option.key] = ",".join(
                    value for value, button in self.checks[option.key] if button.get_active()
                )
            elif option.kind == "date" and widget.get_text().strip():
                try:
                    given[option.key] = parse_date_text(widget.get_text(), self.today).isoformat()
                except ValueError:
                    given[option.key] = widget.get_text()
            else:
                given[option.key] = widget.get_text()
        return given

    def refresh(self) -> frozenset[str]:
        """Show each option asked by the answers before it, and hide the rest."""
        asked = asked_options(self.options, self.given(), self.today)
        for key, widget in self.widgets.items():
            widget.set_visible(key in asked)
            self.labels[key].set_visible(key in asked)
        return asked
