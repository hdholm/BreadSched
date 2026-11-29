"""A saved scenario's events: its estimates and changes to baseline schedules.

Each one the scenario has, its parent's included (marked as from the parent), is
listed. **Edit…** opens it in the scenario schedule editor (an inherited one is
saved as this scenario's own copy), and **Remove** takes it out of this scenario
only (``RemoveScenarioSchedule``); a removed change to a baseline schedule leaves
the baseline as it is in the book.
"""

from __future__ import annotations

from collections.abc import Callable

from ...api import ApiError
from ...api.local import book_server
from ...gen.lib import Scenario, ScenarioSchedule
from ...gen.lib.scenario import item_key
from ...gen.services import RemoveScenarioSchedule
from ..gi_setup import Gtk
from ..remote_book import OpenBook
from ..widgets.bounded import BoundedWindow
from ..widgets.choice import bounded_dropdown
from ..widgets.inherited import source_note

__all__ = ["ScenarioEventsDialog"]


class ScenarioEventsDialog(BoundedWindow):
    """List, edit, and remove one scenario's events."""

    def __init__(
        self,
        parent: Gtk.Window,
        db: OpenBook,
        scenario: Scenario,
        saved_callback: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(title=f"Scenario events — {scenario.name}", transient_for=parent)
        self.db = db
        self.scenario = scenario
        self.saved_callback = saved_callback
        self._events: list[ScenarioSchedule] = []
        self.set_default_size(720, 320)

        box = self.frame("plan")
        box.append(
            Gtk.Label(
                label=(
                    "Estimates of this scenario's own, and its changes to baseline "
                    "schedules. Add them from Plan (Add Estimate, Alter, Suppress)."
                ),
                xalign=0,
                wrap=True,
            )
        )
        row = Gtk.Box(spacing=8)
        self.picker = bounded_dropdown()
        self.picker.set_hexpand(True)
        row.append(self.picker)
        self.edit_button = Gtk.Button(label="Edit…")
        self.edit_button.connect("clicked", self._on_edit)
        row.append(self.edit_button)
        self.remove_button = Gtk.Button(label="Remove")
        self.remove_button.add_css_class("destructive-action")
        self.remove_button.connect("clicked", self._on_remove)
        row.append(self.remove_button)
        box.append(row)
        self.summary = Gtk.Label(xalign=0, wrap=True)
        self.summary.add_css_class("dim")
        box.append(self.summary)
        self.actions(box)
        self._reload()

    def _describe(self, event: ScenarioSchedule) -> str:
        if event.source_schedule is None:
            kind = "Estimate"
        else:
            source = self._baseline(event)
            name = source.name if source is not None else "a deleted schedule"
            kind = f"Changes {name}" if event.enabled else f"Suppresses {name}"
        note = source_note(
            self.scenario, "schedule_overrides", item_key("schedule_overrides", event)
        )
        return f"{event.name} — {kind}{note}"

    def _baseline(self, event: ScenarioSchedule):
        if event.source_schedule is None:
            return None
        try:
            return book_server(self.db).find_schedule(event.source_schedule)
        except ApiError:
            return None

    def _reload(self) -> None:
        self._events = list(self.scenario.effective_schedule_overrides)
        model = Gtk.StringList()
        for event in self._events:
            model.append(self._describe(event))
        self.picker.set_model(model)
        enabled = bool(self._events)
        self.edit_button.set_sensitive(enabled)
        self.remove_button.set_sensitive(enabled)
        self.summary.set_text(f"{len(self._events)} scenario event(s).")

    def _selected(self) -> ScenarioSchedule | None:
        index = self.picker.get_selected()
        return self._events[index] if index < len(self._events) else None

    def _on_edit(self, _button) -> None:
        event = self._selected()
        if event is None:
            return
        from .scenario_schedule_dialog import ScenarioScheduleDialog

        dialog = ScenarioScheduleDialog(
            self, self.db, self.scenario, source=self._baseline(event), current=event
        )
        dialog.connect("close-request", self._on_editor_closed)
        dialog.present()

    def _on_remove(self, _button) -> None:
        event = self._selected()
        if event is None:
            return
        try:
            self.scenario = book_server(self.db).remove_scenario_schedule(
                RemoveScenarioSchedule(self.scenario.handle, event.handle)
            )
        except ApiError as error:
            self.summary.set_text(str(error))
            return
        self._reload()
        if self.saved_callback is not None:
            self.saved_callback(self.scenario.handle)

    def _on_editor_closed(self, *_args) -> bool:
        self._refresh()
        return False

    def _refresh(self) -> None:
        try:
            self.scenario = book_server(self.db).find_scenario(self.scenario.handle)
        except ApiError:
            return
        self._reload()
        if self.saved_callback is not None:
            self.saved_callback(self.scenario.handle)
