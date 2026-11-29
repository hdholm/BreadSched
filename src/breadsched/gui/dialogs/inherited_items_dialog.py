"""Everything a child scenario inherits from its parent, to leave out or bring back.

A child scenario inherits its parent's dated assumptions, estimates and changes to
baseline schedules, retirement drawdowns, and savings-goal and reimbursement
changes, live. This window lists each one with the scenario it comes from: **Leave
out** removes it from this scenario only, and **Inherit again** brings back one it
leaves out. Changing an item is done in its own editor, which makes this
scenario's own copy.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ...api import ApiError
from ...api.local import book_server
from ...gen.lib import Money, Scenario
from ...gen.lib.scenario import INHERITED_ITEM_KINDS, item_key
from ...gen.services import SetInheritedItem
from ..gi_setup import Gtk
from ..remote_book import OpenBook
from ..widgets.bounded import BoundedWindow
from ..widgets.choice import bounded_dropdown
from ..widgets.date_entry import shown_date
from .drawdown_dialog import drawdown_summary

__all__ = ["InheritedItemsDialog", "describe_item"]

_KIND_LABELS = {
    "assumption_periods": "Dated assumptions",
    "schedule_overrides": "Scenario event",
    "one_offs": "One-off event",
    "opening_overrides": "Opening balance",
    "goal_overrides": "Savings goal change",
    "reimbursement_overrides": "Expected reimbursement change",
    "drawdowns": "Retirement drawdown",
}


def describe_item(db: OpenBook, kind: str, key: str, item: Any) -> str:
    """One line naming an inherited item of ``kind``."""
    label = _KIND_LABELS[kind]
    book = book_server(db)
    if kind == "drawdowns":
        return f"{label}: {drawdown_summary(db, item)}"
    if kind == "assumption_periods":
        through = shown_date(item.end) if item.end is not None else "onward"
        detail = f": {item.description}" if item.description.strip() else ""
        return f"{label}: {shown_date(item.start)} — {through}{detail}"
    if kind == "schedule_overrides":
        state = "" if item.enabled else " (suppresses the baseline schedule)"
        return f"{label}: {item.name}{state}"
    if kind == "one_offs":
        return f"{label}: {shown_date(item.when)} {item.description or ''} {item.amount}".strip()
    if kind == "opening_overrides":
        names = {record.account.handle: record.full_name for record in book.accounts()}
        amount = item if isinstance(item, Money) else Money(item)
        return f"{label}: {names.get(key, key)} {amount}"
    try:
        if kind == "goal_overrides":
            return f"{label}: {book.find_savings_goal(key).name}"
        return f"{label}: {book.find_receivable(key).payer}"
    except ApiError:
        return f"{label}: {key}"


class InheritedItemsDialog(BoundedWindow):
    """The items one scenario inherits, and those it leaves out."""

    def __init__(
        self,
        parent: Gtk.Window,
        db: OpenBook,
        scenario: Scenario,
        saved_callback: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(title=f"Inherited items — {scenario.name}", transient_for=parent)
        self.db = db
        self.scenario = scenario
        self.saved_callback = saved_callback
        self._inherited: list[tuple[str, str]] = []
        self._left_out: list[tuple[str, str]] = []
        self.set_default_size(760, 360)

        box = self.frame("plan")
        box.append(
            Gtk.Label(
                label=(
                    "This scenario has everything its parent has, including later changes "
                    "to the parent. Leave out an item to drop it from this scenario only; "
                    "change one in its own editor to make this scenario's own copy."
                ),
                xalign=0,
                wrap=True,
            )
        )
        row = Gtk.Box(spacing=8)
        self.inherited_picker = bounded_dropdown()
        self.inherited_picker.set_hexpand(True)
        row.append(self.inherited_picker)
        self.leave_out_button = Gtk.Button(label="Leave out")
        self.leave_out_button.connect("clicked", lambda _b: self._set(False))
        row.append(self.leave_out_button)
        box.append(row)

        box.append(Gtk.Label(label="Left out of this scenario", xalign=0))
        left = Gtk.Box(spacing=8)
        self.left_out_picker = bounded_dropdown()
        self.left_out_picker.set_hexpand(True)
        left.append(self.left_out_picker)
        self.restore_button = Gtk.Button(label="Inherit again")
        self.restore_button.connect("clicked", lambda _b: self._set(True))
        left.append(self.restore_button)
        box.append(left)

        self.summary = Gtk.Label(xalign=0, wrap=True)
        self.summary.add_css_class("dim")
        box.append(self.summary)
        self.actions(box)
        self._reload()

    def _items(self, kind: str) -> dict[str, Any]:
        items = self.scenario.inherited_items(kind)
        if isinstance(items, dict):
            return items
        return {item_key(kind, item): item for item in items}

    def _reload(self) -> None:
        self._inherited = []
        self._left_out = []
        shown = Gtk.StringList()
        left = Gtk.StringList()
        for kind in INHERITED_ITEM_KINDS:
            removed = self.scenario.inherited_removals.get(kind, set())
            for key, item in self._items(kind).items():
                text = describe_item(self.db, kind, key, item)
                source = self.scenario.inherited_source(kind, key) or "the parent"
                if key in removed:
                    self._left_out.append((kind, key))
                    left.append(f"{text} (from {source})")
                elif self.scenario.is_inherited(kind, key):
                    self._inherited.append((kind, key))
                    shown.append(f"{text} (from {source})")
                else:
                    # This scenario's own copy replaces the parent's.
                    self._inherited.append((kind, key))
                    shown.append(f"{text} (replaced here; from {source})")
        self.inherited_picker.set_model(shown)
        self.left_out_picker.set_model(left)
        self.leave_out_button.set_sensitive(bool(self._inherited))
        self.restore_button.set_sensitive(bool(self._left_out))
        if self.scenario.parent_handle is None:
            self.summary.set_text("This scenario's parent is Base, which has no scenario items.")
        else:
            self.summary.set_text(
                f"{len(self._inherited)} inherited item(s); {len(self._left_out)} left out."
            )

    def _set(self, inherit: bool) -> None:
        items = self._left_out if inherit else self._inherited
        picker = self.left_out_picker if inherit else self.inherited_picker
        index = picker.get_selected()
        if index >= len(items):
            return
        kind, key = items[index]
        try:
            self.scenario = book_server(self.db).set_inherited_item(
                SetInheritedItem(self.scenario.handle, kind, key, inherit)
            )
        except ApiError as error:
            self.summary.set_text(str(error))
            return
        self._reload()
        if self.saved_callback is not None:
            self.saved_callback(self.scenario.handle)
