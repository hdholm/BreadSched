"""Manage saved planning scenarios, base assumptions, and dated overrides."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from ...api import ApiError
from ...api.local import book_server
from ...gen.lib import AccountClass, AssumptionPeriod, Rate, Scenario
from ...gen.lib.scenario import item_key
from ...gen.services import DuplicateScenario, SaveScenarioAssumptions, SetInheritedItem
from ..gi_setup import Gtk
from ..planning_context import (
    baseline_scenario,
    notify_planning_scenario_changed,
    persist_baseline_assumptions,
)
from ..remote_book import OpenBook
from ..widgets.bounded import BoundedWindow, scroll_body
from ..widgets.choice import bounded_dropdown
from ..widgets.confirm import delete_button
from ..widgets.date_entry import attach_date_keys, parse_date_text, shown_date
from ..widgets.inherited import LeftOutItems, source_note
from .drawdown_dialog import DrawdownsDialog

__all__ = ["ScenarioManagerDialog"]


_ASSUMPTIONS = (
    ("Income growth", "income_growth"),
    ("Expense inflation", "expense_inflation"),
    ("Investment return", "investment_return"),
    ("Cash interest", "cash_interest"),
    ("Liability interest", "liability_interest"),
)


class ScenarioManagerDialog(BoundedWindow):
    """Rename, duplicate, delete, and edit a saved scenario's assumptions and drawdowns."""

    def __init__(self, parent: Gtk.Window | None, db: OpenBook, manager) -> None:
        super().__init__(title="Manage scenarios", transient_for=parent)
        self.db = db
        self.manager = manager
        self._baseline = baseline_scenario(manager, db)
        self._scenarios: list[Scenario] = []
        self._loading = False
        self._account_rates: dict[str, Rate] = {}
        self._original_account_rates: dict[str, Rate] = {}
        self.set_default_size(620, 520)

        box = self.frame("plan")

        box.append(
            Gtk.Label(
                label=(
                    "Base scenario assumptions apply to the default plan. Saved scenarios can "
                    "inherit assumptions from Base or another saved scenario, then keep "
                    "deliberate local overrides. Dated assumptions and scenario events remain "
                    "local."
                ),
                xalign=0,
                wrap=True,
            )
        )

        picker_row = Gtk.Box(spacing=8)
        picker_row.append(Gtk.Label(label="Scenario"))
        self.picker = bounded_dropdown()
        self.picker.set_hexpand(True)
        self.picker.connect("notify::selected", self._on_selected)
        picker_row.append(self.picker)
        self.duplicate_button = Gtk.Button(label="Duplicate…")
        self.duplicate_button.connect("clicked", self._on_duplicate)
        picker_row.append(self.duplicate_button)
        self.delete_button = Gtk.Button(label="Delete…")
        self.delete_button.add_css_class("destructive-action")
        self.delete_button.connect("clicked", self._on_delete)
        picker_row.append(self.delete_button)
        box.append(picker_row)

        self.editor = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(self.editor)

        self.editor.append(Gtk.Label(label="Name", xalign=0))
        self.name_entry = Gtk.Entry()
        self.editor.append(self.name_entry)

        self.editor.append(Gtk.Label(label="Description", xalign=0))
        self.description_entry = Gtk.Entry()
        self.editor.append(self.description_entry)

        parent_row = Gtk.Box(spacing=8)
        self.parent_label = Gtk.Label(label="Inherit assumptions from", xalign=0)
        parent_row.append(self.parent_label)
        self.parent_picker = bounded_dropdown()
        self.parent_picker.set_hexpand(True)
        parent_row.append(self.parent_picker)
        self.editor.append(parent_row)
        self._parent_handles: list[str | None] = [None]

        self.editor.append(Gtk.Label(label="Base annual assumptions", xalign=0))
        rates = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.rate_controls: dict[str, Gtk.SpinButton] = {}
        self.inherit_controls: dict[str, Gtk.CheckButton] = {}
        for row, (label, attribute) in enumerate(_ASSUMPTIONS):
            rates.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
            control = Gtk.SpinButton.new_with_range(-100.0, 100.0, 0.1)
            control.set_digits(2)
            control.set_tooltip_text("Annual percentage; 6.00 means 6% per year")
            rates.attach(control, 1, row, 1, 1)
            rates.attach(Gtk.Label(label="%", xalign=0), 2, row, 1, 1)
            override = Gtk.CheckButton(label="Override parent")
            override.connect("toggled", self._on_override_toggled, attribute)
            rates.attach(override, 3, row, 1, 1)
            self.rate_controls[attribute] = control
            self.inherit_controls[attribute] = override
        self.editor.append(rates)

        account_row = Gtk.Box(spacing=8)
        self.account_summary = Gtk.Label(xalign=0, wrap=True)
        self.account_summary.add_css_class("dim")
        self.account_summary.set_hexpand(True)
        account_row.append(self.account_summary)
        self.account_button = Gtk.Button(label="Edit account-specific rates…")
        self.account_button.connect("clicked", self._on_edit_account_rates)
        account_row.append(self.account_button)
        self.editor.append(account_row)

        timeline_row = Gtk.Box(spacing=8)
        self.timeline_summary = Gtk.Label(xalign=0, wrap=True)
        self.timeline_summary.add_css_class("dim")
        self.timeline_summary.set_hexpand(True)
        timeline_row.append(self.timeline_summary)
        self.timeline_button = Gtk.Button(label="Edit dated assumptions…")
        self.timeline_button.connect("clicked", self._on_edit_timeline)
        timeline_row.append(self.timeline_button)
        self.editor.append(timeline_row)

        event_row = Gtk.Box(spacing=8)
        self.event_summary = Gtk.Label(xalign=0, wrap=True)
        self.event_summary.add_css_class("dim")
        self.event_summary.set_hexpand(True)
        event_row.append(self.event_summary)
        self.events_button = Gtk.Button(label="Scenario events…")
        self.events_button.set_tooltip_text(
            "This scenario's estimates and changes to baseline schedules: edit or remove"
        )
        self.events_button.connect("clicked", self._on_scenario_events)
        event_row.append(self.events_button)
        self.inherited_button = Gtk.Button(label="Inherited items…")
        self.inherited_button.set_tooltip_text(
            "What this scenario inherits from its parent: leave items out, or inherit again"
        )
        self.inherited_button.connect("clicked", self._on_inherited_items)
        event_row.append(self.inherited_button)
        self.editor.append(event_row)

        drawdown_row = Gtk.Box(spacing=8)
        self.drawdown_summary = Gtk.Label(xalign=0, wrap=True)
        self.drawdown_summary.add_css_class("dim")
        self.drawdown_summary.set_hexpand(True)
        drawdown_row.append(self.drawdown_summary)
        self.drawdown_button = Gtk.Button(label="Edit retirement drawdowns…")
        self.drawdown_button.connect("clicked", self._on_edit_drawdowns)
        drawdown_row.append(self.drawdown_button)
        self.editor.append(drawdown_row)

        self.status = Gtk.Label(xalign=0, wrap=True)
        box.append(self.status)

        self.save_button = Gtk.Button(label="Save changes")
        self.save_button.connect("clicked", self._on_save)
        self.actions(box, primary=self.save_button)
        # The form scrolls; its buttons stay on screen (dialog audit, #148).
        scroll_body(self)

        self._reload()

    def _reload(self, select_handle: str | None = None) -> None:
        self._scenarios = book_server(self.db).scenarios()
        model = Gtk.StringList()
        model.append("Base scenario")
        selected = 0
        for index, scenario in enumerate(self._scenarios, 1):
            model.append(scenario.name)
            if scenario.handle == select_handle:
                selected = index
        self._loading = True
        try:
            self.picker.set_model(model)
            self.picker.set_selected(selected)
        finally:
            self._loading = False
        self._load_selected()

    def _base_selected(self) -> bool:
        return self.picker.get_selected() == 0

    def _selected(self) -> Scenario | None:
        selected = self.picker.get_selected()
        if selected == 0:
            return self._baseline
        if selected > len(self._scenarios):
            return None
        return self._scenarios[selected - 1]

    def _on_selected(self, *_args) -> None:
        if not self._loading:
            self._load_selected()

    def _load_selected(self) -> None:
        scenario = self._selected()
        enabled = scenario is not None
        base = enabled and self._base_selected()
        self.editor.set_sensitive(enabled)
        self.save_button.set_sensitive(enabled)
        self.duplicate_button.set_sensitive(enabled)
        self.delete_button.set_sensitive(enabled and not base)
        self.timeline_button.set_sensitive(enabled and not base)
        self.drawdown_button.set_sensitive(enabled and not base)
        self.inherited_button.set_sensitive(
            enabled and not base and scenario is not None and scenario.parent_handle is not None
        )
        self.events_button.set_sensitive(enabled and not base)
        self.name_entry.set_sensitive(enabled and not base)
        self.description_entry.set_sensitive(enabled and not base)
        self.parent_label.set_visible(enabled and not base)
        self.parent_picker.set_visible(enabled and not base)
        if scenario is None:
            self.name_entry.set_text("")
            self.description_entry.set_text("")
            self.timeline_summary.set_text("No saved scenarios yet.")
            self.account_summary.set_text("")
            self.event_summary.set_text("")
            self.drawdown_summary.set_text("")
            return

        self.name_entry.set_text("Base scenario" if base else scenario.name)
        self.description_entry.set_text("" if base else scenario.description)
        self._load_parent_picker(scenario, bool(base))
        effective = scenario.effective_assumptions()
        for _label, attribute in _ASSUMPTIONS:
            value = getattr(effective, attribute) * Decimal("100")
            self.rate_controls[attribute].set_value(float(value))
            override = self.inherit_controls[attribute]
            override.set_visible(not base)
            override.set_active(attribute in scenario.assumption_overrides)
            self.rate_controls[attribute].set_sensitive(
                base or attribute in scenario.assumption_overrides
            )
        self._account_rates = dict(effective.per_account)
        self._original_account_rates = dict(self._account_rates)
        self._update_account_summary()
        periods = len(scenario.effective_assumption_periods)
        changes = len(scenario.effective_schedule_overrides)
        if base:
            self.timeline_summary.set_text("Dated assumption periods belong to saved scenarios.")
            self.event_summary.set_text(
                "Base scenario uses the book's baseline scheduled and estimated activity."
            )
            self.drawdown_summary.set_text("Retirement drawdowns belong to saved scenarios.")
        else:
            self.timeline_summary.set_text(f"{periods} dated assumption period(s).")
            self.event_summary.set_text(
                f"{changes} scenario-specific recurring event change(s), with those "
                "inherited from the parent."
            )
            self.drawdown_summary.set_text(
                f"{len(scenario.effective_drawdowns)} retirement drawdown(s)."
            )
        self.status.set_text("")
        self.status.remove_css_class("negative")

    def _load_parent_picker(self, scenario: Scenario, base: bool) -> None:
        model = Gtk.StringList()
        model.append("Base scenario")
        self._parent_handles = [None]
        selected = 0
        if not base:
            by_handle = {item.handle: item for item in self._scenarios}
            for candidate in self._scenarios:
                if candidate.handle == scenario.handle:
                    continue
                ancestor = candidate
                seen: set[str] = set()
                while ancestor.parent_handle is not None and ancestor.handle not in seen:
                    if ancestor.parent_handle == scenario.handle:
                        break
                    seen.add(ancestor.handle)
                    next_ancestor = by_handle.get(ancestor.parent_handle)
                    if next_ancestor is None:
                        break
                    ancestor = next_ancestor
                if ancestor.parent_handle == scenario.handle:
                    continue
                self._parent_handles.append(candidate.handle)
                model.append(candidate.name)
                if candidate.handle == scenario.parent_handle:
                    selected = len(self._parent_handles) - 1
        self.parent_picker.set_model(model)
        self.parent_picker.set_selected(selected)

    def _on_override_toggled(self, control, attribute: str) -> None:
        if self._loading or self._base_selected():
            return
        self.rate_controls[attribute].set_sensitive(control.get_active())

    def _on_save(self, _button) -> None:
        scenario = self._selected()
        if scenario is None:
            return
        if self._base_selected():
            for _label, attribute in _ASSUMPTIONS:
                value = Decimal(str(self.rate_controls[attribute].get_value())) / Decimal("100")
                setattr(self._baseline.assumptions, attribute, value)
            self._baseline.assumptions.per_account = dict(self._account_rates)
            persist_baseline_assumptions(self.manager, self.db)
            self._scenarios = book_server(self.db).scenarios()
            notify_planning_scenario_changed(self.manager)
            self.status.set_text("Base scenario assumptions saved in this book.")
            self.status.remove_css_class("negative")
            return
        name = self.name_entry.get_text().strip()
        if not name:
            self._error("Give the scenario a name first.")
            return
        duplicate = next((item for item in self._scenarios if item.name == name), None)
        if duplicate is not None and duplicate.handle != scenario.handle:
            self._error(f'A scenario named "{name}" already exists.')
            return

        scenario.name = name
        scenario.description = self.description_entry.get_text().strip()
        parent_index = self.parent_picker.get_selected()
        scenario.parent_handle = (
            self._parent_handles[parent_index] if parent_index < len(self._parent_handles) else None
        )
        scenario.inherits_base_assumptions = True
        for _label, attribute in _ASSUMPTIONS:
            value = Decimal(str(self.rate_controls[attribute].get_value())) / Decimal("100")
            if self.inherit_controls[attribute].get_active():
                scenario.set_assumption_override(attribute, value)
            else:
                scenario.inherit_assumption(attribute)
        changed_accounts = set(self._account_rates) | set(self._original_account_rates)
        for handle in changed_accounts:
            if self._account_rates.get(handle) == self._original_account_rates.get(handle):
                continue
            if handle in self._account_rates:
                scenario.set_account_assumption_override(handle, self._account_rates[handle])
            else:
                scenario.inherit_account_assumption(handle)
        try:
            book_server(self.db).save_scenario_assumptions(
                SaveScenarioAssumptions(scenario, existing_handle=scenario.handle)
            )
        except ApiError as error:
            self._error(str(error))
            return
        self._reload(scenario.handle)
        notify_planning_scenario_changed(self.manager)
        self.status.set_text("Scenario saved.")
        self.status.remove_css_class("negative")

    def _projection_accounts(self):
        """Liabilities and investments, by full name, through the book server (#358)."""
        records = sorted(
            book_server(self.db).accounts(), key=lambda record: record.full_name.casefold()
        )
        return [
            record.account
            for record in records
            if record.account.account_class is AccountClass.LIABILITY
            or (
                record.account.account_class is AccountClass.ASSET
                and record.account.atype.is_investment
            )
        ]

    def _update_account_summary(self) -> None:
        count = len(self._account_rates)
        scenario = self._selected()
        if scenario is not None and not self._base_selected():
            local = len(scenario.account_assumption_overrides)
            inherited = len(set(self._account_rates) - scenario.account_assumption_overrides)
            self.account_summary.set_text(
                f"{local} account rate(s) overridden here; {inherited} inherited from the "
                "parent chain."
            )
        else:
            self.account_summary.set_text(
                f"{count} Base account-specific projection rate(s)."
                if count
                else "No Base account-specific projection rates."
            )

    def _on_edit_account_rates(self, _button) -> None:
        AccountAssumptionsDialog(
            self,
            self.db,
            self._projection_accounts(),
            self._account_rates,
            self._account_rates_saved,
        ).present()

    def _account_rates_saved(self, values: dict[str, Decimal]) -> None:
        self._account_rates = {handle: Rate(value) for handle, value in values.items()}
        self._update_account_summary()

    def _on_duplicate(self, _button) -> None:
        scenario = self._selected()
        if scenario is None:
            return
        try:
            saved = book_server(self.db).duplicate_scenario(
                DuplicateScenario(scenario, from_base=self._base_selected())
            )
        except ApiError as error:
            self._error(str(error))
            return
        self._reload(saved.handle)
        self.status.set_text(f'Created "{saved.name}". Rename it or adjust assumptions as needed.')
        self.status.remove_css_class("negative")

    def _on_edit_timeline(self, _button) -> None:
        scenario = self._selected()
        if scenario is None or self._base_selected():
            return
        AssumptionTimelineDialog(self, self.db, scenario, self._timeline_saved).present()

    def _on_edit_drawdowns(self, _button) -> None:
        scenario = self._selected()
        if scenario is None or self._base_selected():
            return
        DrawdownsDialog(self, self.db, scenario, self._drawdowns_saved).present()

    def _on_scenario_events(self, _button) -> None:
        scenario = self._selected()
        if scenario is None or self._base_selected():
            return
        from .scenario_events_dialog import ScenarioEventsDialog

        ScenarioEventsDialog(self, self.db, scenario, self._inherited_saved).present()

    def _on_inherited_items(self, _button) -> None:
        scenario = self._selected()
        if scenario is None or self._base_selected():
            return
        from .inherited_items_dialog import InheritedItemsDialog

        InheritedItemsDialog(self, self.db, scenario, self._inherited_saved).present()

    def _inherited_saved(self, handle: str) -> None:
        self._reload(handle)
        self.status.set_text("Inherited items saved.")
        self.status.remove_css_class("negative")

    def _drawdowns_saved(self, handle: str) -> None:
        self._reload(handle)
        self.status.set_text("Retirement drawdowns saved.")
        self.status.remove_css_class("negative")

    def _timeline_saved(self, handle: str) -> None:
        self._reload(handle)
        self.status.set_text("Dated assumptions saved.")
        self.status.remove_css_class("negative")

    def _on_delete(self, _button) -> None:
        scenario = self._selected()
        if scenario is None or self._base_selected():
            return
        ScenarioDeleteDialog(self, self.db, scenario, self._after_delete).present()

    def _after_delete(self) -> None:
        self._reload()
        self.status.set_text("Scenario deleted. Base scenario was not changed.")
        self.status.remove_css_class("negative")

    def _error(self, message: str) -> None:
        self.status.set_text(message)
        self.status.add_css_class("negative")


class AccountAssumptionsDialog(BoundedWindow):
    """Edit optional annual Projection rates for individual accounts."""

    def __init__(self, parent, db, accounts, values, callback) -> None:
        super().__init__(title="Account-specific projection rates", transient_for=parent)
        self.db = db
        self.accounts = accounts
        self.callback = callback
        self.entries: dict[str, Gtk.Entry] = {}
        self.set_default_size(620, 480)

        outer = self.frame("plan")
        outer.append(
            Gtk.Label(
                label=(
                    "Blank values inherit the account's own annual rate when present, then "
                    "the scenario's investment or liability default."
                ),
                xalign=0,
                wrap=True,
            )
        )
        grid = Gtk.Grid(column_spacing=12, row_spacing=6)
        names = {record.account.handle: record.full_name for record in book_server(db).accounts()}
        for row, account in enumerate(accounts):
            label = names.get(account.handle, account.name)
            grid.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
            entry = Gtk.Entry(placeholder_text="inherit")
            if account.handle in values:
                entry.set_text(str(values[account.handle] * Decimal("100")))
            grid.attach(entry, 1, row, 1, 1)
            grid.attach(Gtk.Label(label="%", xalign=0), 2, row, 1, 1)
            self.entries[account.handle] = entry
        scroll = Gtk.ScrolledWindow(child=grid)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        outer.append(scroll)
        self.status = Gtk.Label(xalign=0, wrap=True)
        outer.append(self.status)
        save = Gtk.Button(label="Use these rates")
        save.connect("clicked", self._on_save)
        self.actions(outer, dismiss="Cancel", primary=save)

    def _on_save(self, _button) -> None:
        values: dict[str, Decimal] = {}
        try:
            for handle, entry in self.entries.items():
                raw = entry.get_text().strip()
                if not raw:
                    continue
                rate = Decimal(raw) / Decimal("100")
                if rate < Decimal("-1") or rate > Decimal("1"):
                    raise ValueError("Rates must be between -100% and 100%.")
                values[handle] = rate
        except (InvalidOperation, ValueError) as error:
            self.status.set_text(str(error) or "Enter valid annual percentages.")
            self.status.add_css_class("negative")
            return
        self.callback(values)
        self.close()


class AssumptionTimelineDialog(BoundedWindow):
    """List and edit dated overrides for one saved scenario."""

    def __init__(
        self,
        parent: Gtk.Window,
        db: OpenBook,
        scenario: Scenario,
        saved_callback,
    ) -> None:
        super().__init__(
            title=f"Dated assumptions — {scenario.name}",
            transient_for=parent,
        )
        self.db = db
        self.scenario = scenario
        self.saved_callback = saved_callback
        self._periods: list[AssumptionPeriod] = []
        self.set_default_size(720, 420)

        box = self.frame("plan")
        box.append(
            Gtk.Label(
                label=(
                    "Dated values override the scenario's base annual assumptions only for "
                    "their date range. Leave a rate blank to inherit the value already in force. "
                    "The parent's dated values apply here too: editing one makes this "
                    "scenario's own copy, and deleting one leaves it out of this scenario only."
                ),
                xalign=0,
                wrap=True,
            )
        )

        row = Gtk.Box(spacing=8)
        self.picker = bounded_dropdown()
        self.picker.set_hexpand(True)
        row.append(self.picker)
        add = Gtk.Button(label="Add…")
        add.connect("clicked", self._on_add)
        row.append(add)
        self.edit_button = Gtk.Button(label="Edit…")
        self.edit_button.connect("clicked", self._on_edit)
        row.append(self.edit_button)
        self.delete_button = delete_button(
            "the selected dated assumption", lambda: self._on_delete(None)
        )
        row.append(self.delete_button)
        box.append(row)

        self.left_out = LeftOutItems(db, "assumption_periods", self._describe, self._restored)
        box.append(self.left_out)

        self.summary = Gtk.Label(xalign=0, wrap=True)
        self.summary.add_css_class("dim")
        box.append(self.summary)
        self.actions(box)
        self._reload()

    def _describe(self, period: AssumptionPeriod) -> str:
        through = shown_date(period.end) if period.end is not None else "onward"
        detail = period.description.strip() or self._changed_rates(period)
        return f"{shown_date(period.start)} — {through}: {detail}"

    def _restored(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self.saved_callback(scenario.handle)
        self._reload()

    def _key(self, period: AssumptionPeriod) -> str:
        return item_key("assumption_periods", period)

    def _inherited(self, period: AssumptionPeriod) -> bool:
        return self.scenario.is_inherited("assumption_periods", self._key(period))

    def _leave_out(self, key: str) -> bool:
        try:
            book_server(self.db).set_inherited_item(
                SetInheritedItem(self.scenario.handle, "assumption_periods", key, False)
            )
        except ApiError:
            return False
        return True

    def _reload(self, selected: int = 0) -> None:
        self._periods = sorted(
            self.scenario.effective_assumption_periods,
            key=lambda period: (period.start, period.end or date.max),
        )
        model = Gtk.StringList()
        for period in self._periods:
            model.append(
                self._describe(period)
                + source_note(self.scenario, "assumption_periods", self._key(period))
            )
        self.picker.set_model(model)
        self.left_out.show_for(self.scenario)
        if self._periods:
            self.picker.set_selected(min(selected, len(self._periods) - 1))
        enabled = bool(self._periods)
        self.edit_button.set_sensitive(enabled)
        self.delete_button.set_sensitive(enabled)
        self.summary.set_text(
            f"{len(self._periods)} dated assumption period(s). Later-starting overlapping "
            "periods win for values they override."
        )

    @staticmethod
    def _changed_rates(period: AssumptionPeriod) -> str:
        names = [
            label for label, attribute in _ASSUMPTIONS if getattr(period, attribute) is not None
        ]
        return ", ".join(names) if names else "no rate overrides"

    def _selected_index(self) -> int | None:
        index = self.picker.get_selected()
        return index if index < len(self._periods) else None

    def _on_add(self, _button) -> None:
        AssumptionPeriodDialog(self, self.db, None, self._save_new).present()

    def _on_edit(self, _button) -> None:
        index = self._selected_index()
        if index is None:
            return
        AssumptionPeriodDialog(self, self.db, self._periods[index], self._save_edit).present()

    def _save_new(self, period: AssumptionPeriod) -> None:
        try:
            book_server(self.db).save_assumption_period(self.scenario.handle, period)
        except ApiError:
            return
        self._after_commit(len(self.scenario.assumption_periods))

    def _save_edit(self, period: AssumptionPeriod) -> None:
        index = self._selected_index()
        if index is None:
            return
        old = self._periods[index]
        if self._inherited(old):
            # This scenario's own copy; at other dates the inherited one is left out.
            try:
                book_server(self.db).save_assumption_period(self.scenario.handle, period)
            except ApiError:
                return
            if self._key(period) != self._key(old) and not self._leave_out(self._key(old)):
                return
            self._after_commit(index)
            return
        original_index = self.scenario.assumption_periods.index(old)
        try:
            book_server(self.db).save_assumption_period(
                self.scenario.handle, period, original_index
            )
        except ApiError:
            return
        self._after_commit(index)

    def _on_delete(self, _button) -> None:
        index = self._selected_index()
        if index is None:
            return
        period = self._periods[index]
        key = self._key(period)
        if not self._inherited(period):
            original_index = self.scenario.assumption_periods.index(period)
            try:
                book_server(self.db).delete_assumption_period(self.scenario.handle, original_index)
            except ApiError:
                return
        # Deleting leaves the period out of this scenario entirely, the parent's too.
        inherited = {
            self._key(item) for item in self.scenario.inherited_items("assumption_periods")
        }
        if key in inherited and not self._leave_out(key):
            return
        self._after_commit(max(0, index - 1))

    def _after_commit(self, selected: int) -> None:
        try:
            self.scenario = book_server(self.db).find_scenario(self.scenario.handle)
        except ApiError:
            pass
        self.saved_callback(self.scenario.handle)
        self._reload(selected)


class AssumptionPeriodDialog(BoundedWindow):
    """Edit one dated set of optional annual-rate overrides."""

    def __init__(
        self, parent: Gtk.Window, db: OpenBook, period: AssumptionPeriod | None, callback
    ) -> None:
        super().__init__(
            title="Edit dated assumptions" if period is not None else "Add dated assumptions",
            transient_for=parent,
        )
        self.db = db
        self.period = period
        self.callback = callback
        self._account_rates = dict(period.per_account) if period is not None else {}
        self.set_default_size(520, -1)
        box = self.frame("plan")

        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        box.append(grid)
        grid.attach(Gtk.Label(label="Start", xalign=0), 0, 0, 1, 1)
        self.start_entry = attach_date_keys(Gtk.Entry())
        self.start_entry.set_text(shown_date(period.start) if period else shown_date(date.today()))
        grid.attach(self.start_entry, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label="Through (blank = onward)", xalign=0), 0, 1, 1, 1)
        self.end_entry = attach_date_keys(Gtk.Entry())
        if period is not None and period.end is not None:
            self.end_entry.set_text(shown_date(period.end))
        grid.attach(self.end_entry, 1, 1, 1, 1)
        grid.attach(Gtk.Label(label="Description", xalign=0), 0, 2, 1, 1)
        self.description_entry = Gtk.Entry()
        self.description_entry.set_text(period.description if period else "")
        grid.attach(self.description_entry, 1, 2, 1, 1)

        self.rate_entries: dict[str, Gtk.Entry] = {}
        for row, (label, attribute) in enumerate(_ASSUMPTIONS, 3):
            grid.attach(Gtk.Label(label=f"{label} %", xalign=0), 0, row, 1, 1)
            entry = Gtk.Entry(placeholder_text="inherit")
            value = getattr(period, attribute) if period is not None else None
            if value is not None:
                entry.set_text(str(value * Decimal("100")))
            grid.attach(entry, 1, row, 1, 1)
            self.rate_entries[attribute] = entry

        account_row = Gtk.Box(spacing=8)
        self.account_summary = Gtk.Label(xalign=0, wrap=True)
        self.account_summary.add_css_class("dim")
        self.account_summary.set_hexpand(True)
        account_row.append(self.account_summary)
        account_button = Gtk.Button(label="Edit dated account rates…")
        account_button.connect("clicked", self._on_edit_account_rates)
        account_row.append(account_button)
        box.append(account_row)
        self._update_account_summary()

        self.status = Gtk.Label(xalign=0, wrap=True)
        box.append(self.status)
        save = Gtk.Button(label="Save")
        save.connect("clicked", self._on_save)
        self.actions(box, dismiss="Cancel", primary=save)

    def _projection_accounts(self):
        """Liabilities and investments, by full name, through the book server (#358)."""
        records = sorted(
            book_server(self.db).accounts(), key=lambda record: record.full_name.casefold()
        )
        return [
            record.account
            for record in records
            if record.account.account_class is AccountClass.LIABILITY
            or (
                record.account.account_class is AccountClass.ASSET
                and record.account.atype.is_investment
            )
        ]

    def _update_account_summary(self) -> None:
        count = len(self._account_rates)
        self.account_summary.set_text(
            f"{count} dated account-rate override(s)."
            if count
            else "No dated account-rate overrides."
        )

    def _on_edit_account_rates(self, _button) -> None:
        AccountAssumptionsDialog(
            self,
            self.db,
            self._projection_accounts(),
            self._account_rates,
            self._account_rates_saved,
        ).present()

    def _account_rates_saved(self, values: dict[str, Decimal]) -> None:
        self._account_rates = {handle: Rate(value) for handle, value in values.items()}
        self._update_account_summary()

    def _on_save(self, _button) -> None:
        try:
            start = parse_date_text(self.start_entry.get_text().strip())
            end_text = self.end_entry.get_text().strip()
            end = parse_date_text(end_text) if end_text else None
            values: dict[str, Decimal | None] = {}
            for attribute, entry in self.rate_entries.items():
                text = entry.get_text().strip()
                values[attribute] = None if not text else Decimal(text) / Decimal("100")
            period = AssumptionPeriod(
                start,
                end,
                description=self.description_entry.get_text().strip(),
                income_growth=values["income_growth"],
                expense_inflation=values["expense_inflation"],
                investment_return=values["investment_return"],
                cash_interest=values["cash_interest"],
                liability_interest=values["liability_interest"],
                per_account=dict(self._account_rates),
            )
        except (ValueError, InvalidOperation) as exc:
            self.status.set_text(f"Check the dates and percentages: {exc}")
            self.status.add_css_class("negative")
            return
        self.callback(period)
        self.close()


class ScenarioDeleteDialog(BoundedWindow):
    """Confirm destructive removal of one saved scenario."""

    def __init__(
        self,
        parent: Gtk.Window,
        db: OpenBook,
        scenario: Scenario,
        deleted_callback,
    ) -> None:
        super().__init__(title="Delete scenario", transient_for=parent, modal=True)
        self.db = db
        self.scenario = scenario
        self.deleted_callback = deleted_callback
        self.children = [
            item.name
            for item in book_server(db).scenarios()
            if item.parent_handle == scenario.handle
        ]

        box = self.frame("plan")
        box.append(
            Gtk.Label(
                label=(
                    (
                        f'Cannot delete "{scenario.name}" while these scenarios inherit from '
                        f"it: {', '.join(self.children)}. Reparent them first."
                    )
                    if self.children
                    else (
                        f'Delete scenario "{scenario.name}"? This removes its assumptions and '
                        f"{len(scenario.schedule_overrides)} scenario-specific recurring "
                        "change(s). Baseline transactions and schedules are not modified."
                    )
                ),
                xalign=0,
                wrap=True,
            )
        )
        self.delete_button = Gtk.Button(label="Delete scenario")
        self.delete_button.add_css_class("destructive-action")
        self.delete_button.set_sensitive(not self.children)
        self.delete_button.connect("clicked", self._confirm)
        self.actions(box, dismiss="Cancel", primary=self.delete_button)

    def _confirm(self, _button) -> None:
        try:
            book_server(self.db).delete_scenario(self.scenario.handle)
        except ApiError:
            return
        self.close()
        self.deleted_callback()
