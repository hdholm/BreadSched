"""What a child scenario inherits from its parent, as the scenario editors show it.

Every scenario item (drawdowns, dated assumptions, estimates and changes to
baseline schedules, goal and reimbursement changes) is inherited from the parent,
live. An editor names the source of each item it lists (:func:`source_note`), and
:class:`LeftOutItems` lists the inherited items the scenario leaves out, each of
which **Inherit again** brings back (``SetInheritedItem``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ...api import ApiError
from ...api.local import book_server
from ...gen.lib import Scenario
from ...gen.lib.scenario import item_key
from ...gen.services import SetInheritedItem
from ..gi_setup import Gtk
from ..remote_book import OpenBook
from .choice import bounded_dropdown

__all__ = ["LeftOutItems", "source_note"]


def _keys(scenario: Scenario, kind: str) -> dict[str, Any]:
    items = scenario.inherited_items(kind)
    if isinstance(items, dict):
        return dict(items)
    return {item_key(kind, item): item for item in items}


def source_note(scenario: Scenario, kind: str, key: str) -> str:
    """`` (from Parent)`` for an inherited item, `` (replaces Parent's)`` for this
    scenario's own copy of one, and nothing for an item only this scenario has."""
    if scenario.is_inherited(kind, key):
        return f" (from {scenario.item_source(kind, key)})"
    if key in _keys(scenario, kind):
        return f" (replaces {scenario.inherited_source(kind, key) or 'the parent'}'s)"
    return ""


class LeftOutItems(Gtk.Box):
    """The inherited items of one kind the scenario leaves out, with Inherit again."""

    def __init__(
        self,
        db: OpenBook,
        kind: str,
        describe: Callable[[Any], str],
        changed: Callable[[Scenario], None],
    ) -> None:
        super().__init__(spacing=8)
        self.db = db
        self.kind = kind
        self.describe = describe
        self.changed = changed
        self.scenario: Scenario | None = None
        self._keys: list[str] = []
        self.append(Gtk.Label(label="Left out of this scenario", xalign=0))
        self.picker = bounded_dropdown()
        self.picker.set_hexpand(True)
        self.append(self.picker)
        self.restore_button = Gtk.Button(label="Inherit again")
        self.restore_button.connect("clicked", self._on_restore)
        self.append(self.restore_button)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.append(self.status)

    def show_for(self, scenario: Scenario) -> None:
        """List what ``scenario`` leaves out; hidden when it leaves nothing out."""
        self.scenario = scenario
        inherited = _keys(scenario, self.kind)
        self._keys = [
            key for key in inherited if key in scenario.inherited_removals.get(self.kind, set())
        ]
        model = Gtk.StringList()
        for key in self._keys:
            source = scenario.inherited_source(self.kind, key) or "the parent"
            model.append(f"{self.describe(inherited[key])} (from {source})")
        self.picker.set_model(model)
        self.set_visible(bool(self._keys))

    def _on_restore(self, _button) -> None:
        index = self.picker.get_selected()
        if self.scenario is None or index >= len(self._keys):
            return
        try:
            restored = book_server(self.db).set_inherited_item(
                SetInheritedItem(self.scenario.handle, self.kind, self._keys[index], True)
            )
        except ApiError as error:
            self.status.set_text(str(error))
            return
        self.changed(restored)
