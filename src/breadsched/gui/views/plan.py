"""Derived event-driven planning view.

Scheduled occurrences and actual ledger transactions are authoritative.  Month,
quarter and year are presentation buckets only; changing the grouping never writes
planning data back to the book.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date

from ...api import ApiError
from ...api.local import book_server
from ...gen.engine.activity import PlanMeasure, PlanSettings, ReportingPeriod
from ...gen.engine.category_report import CategoryReport, plan_cash_chart
from ...gen.lib import Money, Scenario
from ...gen.services import (
    PlanQuery,
    SuppressScenarioSchedule,
)
from ...gen.services.contracts import ServiceError
from ...gen.services.plan import PlanBounds, too_many_periods
from ...gen.services.plan_cells import PlanCellQuery
from ...presentation import (
    PLAN_REIMBURSABLE_HEADING,
    PLAN_SPREAD_NOTE,
    plan_goal_text,
    plan_reimbursable_text,
    service_error_message,
)
from ..gi_setup import GLib, Gtk, Pango
from ..planning_context import (
    baseline_scenario,
    select_scenario,
    selected_scenario_handle,
)
from ..widgets.choice import bounded_dropdown
from ..widgets.date_entry import shown_text
from ..widgets.model_chart import ModelChartView
from ._base import BaseView

__all__ = ["PlanView"]

_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def _signed_money(value: Money | None) -> str:
    if value is None:
        return "Not applicable"
    rendered = value.format(parens_negative=True)
    return f"+{rendered}" if value > 0 else rendered


#: What the table can show, as Show names it.
_MEASURES = (
    (PlanMeasure.PLANNED, "Plan"),
    (PlanMeasure.ACTUAL, "Period actual"),
    (PlanMeasure.VARIANCE, "Period variance"),
    (PlanMeasure.EXPECTED, "Expected"),
)


class PlanView(BaseView):
    """Category-oriented plan versus actual view derived from transaction events."""

    KEY = "plan"
    PRINTABLE = True

    WATCHES = (
        "database-changed",
        "transaction-add",
        "transaction-update",
        "transaction-delete",
        "scheduled-add",
        "scheduled-update",
        "scheduled-delete",
        "scenario-add",
        "scenario-update",
        "scenario-delete",
    )

    def __init__(self, manager) -> None:
        super().__init__(manager)
        self._report: CategoryReport | None = None
        today = date.today()
        self._start_date = date(today.year, 1, 1)
        self._end_date = date(today.year + 1, 12, 31)
        self._period_index = list(ReportingPeriod).index(ReportingPeriod.MONTH)
        self._measure_index = 0
        self._bounds_initialized = False
        self._bounds_cache: tuple[int, PlanBounds] | None = None
        self._updating_controls = False
        self._scenarios: list[Scenario] = []
        self._scenario_handle: str | None = selected_scenario_handle(manager)
        self._compare_handle: str | None = None
        self._updating_scenarios = False
        self._build()

    def _build(self) -> None:
        bar = Gtk.Box(spacing=8)
        for side in ("top", "bottom", "start", "end"):
            getattr(bar, f"set_margin_{side}")(8)
        title = Gtk.Label(label="Plan", xalign=0)
        title.add_css_class("category-title")
        bar.append(title)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        bar.append(spacer)
        # New Scenario, Manage Scenarios, the scenario events (Add Estimate, Alter,
        # Suppress), Resolve Actuals, and Expense Explorer are toolbar icons and
        # menu items (view_catalog); these controls choose what the Plan shows.
        # The scenario and its events show once one is saved; New Scenario always does.
        self.scenario_choice = Gtk.Box(spacing=8, visible=False)
        self.scenario_choice.append(Gtk.Label(label="Scenario"))
        self.scenario = bounded_dropdown()
        self.scenario.connect("notify::selected", self._on_scenario_changed)
        self.scenario_choice.append(self.scenario)
        bar.append(self.scenario_choice)
        bar.append(Gtk.Label(label="From"))
        self.start_month = bounded_dropdown(list(_MONTHS))
        self.start_month.set_selected(self._start_date.month - 1)
        self.start_month.connect("notify::selected", self._on_controls_changed)
        bar.append(self.start_month)
        self.start_year = Gtk.SpinButton.new_with_range(1, date.today().year + 150, 1)
        self.start_year.set_value(self._start_date.year)
        self.start_year.connect("value-changed", self._on_controls_changed)
        bar.append(self.start_year)
        bar.append(Gtk.Label(label="Through"))
        self.end_month = bounded_dropdown(list(_MONTHS))
        self.end_month.set_selected(self._end_date.month - 1)
        self.end_month.connect("notify::selected", self._on_controls_changed)
        bar.append(self.end_month)
        self.end_year = Gtk.SpinButton.new_with_range(1, date.today().year + 150, 1)
        self.end_year.set_value(self._end_date.year)
        self.end_year.connect("value-changed", self._on_controls_changed)
        bar.append(self.end_year)
        bar.append(Gtk.Label(label="Group by"))
        self.period = bounded_dropdown([item.label for item in ReportingPeriod])
        self.period.set_selected(self._period_index)
        self.period.connect("notify::selected", self._on_controls_changed)
        bar.append(self.period)
        bar.append(Gtk.Label(label="Show"))
        self.measure = bounded_dropdown([label for _measure, label in _MEASURES])
        self.measure.set_selected(self._measure_index)
        self.measure.connect("notify::selected", self._on_controls_changed)
        bar.append(self.measure)
        self.apply_button = Gtk.Button(label="Apply")
        self.apply_button.connect("clicked", self._on_apply)
        bar.append(self.apply_button)
        self.append_toolbar(bar)

        self.control_status = Gtk.Label(xalign=0, wrap=True)
        self.control_status.set_margin_start(12)
        self.control_status.set_margin_end(12)
        self.control_status.set_margin_bottom(4)
        self.append(self.control_status)

        scenario_bar = Gtk.Box(spacing=8)
        self.scenario_events_box = scenario_bar
        self.scenario_events_box.set_sensitive(False)
        self.scenario_events_box.set_visible(False)
        for side in ("bottom", "start", "end"):
            getattr(scenario_bar, f"set_margin_{side}")(8)
        scenario_bar.append(Gtk.Label(label="Scenario events:", xalign=0))
        self.scenario_hint = Gtk.Label(xalign=0, wrap=True)
        self.scenario_hint.add_css_class("dim")
        self.scenario_hint.set_hexpand(True)
        scenario_bar.append(self.scenario_hint)
        self.append(scenario_bar)

        self.summary = Gtk.Label(xalign=0, wrap=True)
        self.summary.set_margin_start(12)
        self.summary.set_margin_end(12)
        self.summary.set_margin_bottom(8)
        self.append(self.summary)
        # Cash through the range; the heading folds it away for a taller table.
        self.chart = ModelChartView(height=150)
        self.chart_section = Gtk.Expander(label="Cash through the plan", expanded=True)
        self.chart_section.set_child(self.chart)
        self.chart_section.set_visible(False)
        for side in ("start", "end", "bottom"):
            getattr(self.chart_section, f"set_margin_{side}")(12)
        self.append(self.chart_section)
        # How many actuals in the range still need matching (Resolve Actuals…).
        self.actuals_note = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.actuals_note.add_css_class("dim")
        self.actuals_note.set_margin_start(12)
        self.actuals_note.set_margin_end(12)
        self.actuals_note.set_margin_bottom(8)
        self.append(self.actuals_note)
        # Quote used for each foreign currency, or amounts left out for lack of one.
        self.currency_note = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.currency_note.set_margin_start(12)
        self.currency_note.set_margin_end(12)
        self.currency_note.set_margin_bottom(8)
        self.append(self.currency_note)
        # Savings goals whose target date falls in the applied range.
        self.goal_note = Gtk.Label(xalign=0, wrap=True, visible=False, selectable=True)
        self.goal_note.set_margin_start(12)
        self.goal_note.set_margin_end(12)
        self.goal_note.set_margin_bottom(8)
        self.append(self.goal_note)
        self.reimbursable_note = Gtk.Label(xalign=0, wrap=True, visible=False, selectable=True)
        self.reimbursable_note.set_margin_start(12)
        self.reimbursable_note.set_margin_end(12)
        self.reimbursable_note.set_margin_bottom(8)
        self.append(self.reimbursable_note)

        note = Gtk.Label(
            label=(
                f"{PLAN_SPREAD_NOTE} "
                "Income and expense values are derived from exact-dated scheduled/estimated "
                "and actual transaction splits; reporting periods do not store planning values."
            ),
            xalign=0,
            wrap=True,
        )
        note.add_css_class("dim")
        counted = Gtk.Expander(label="How these figures are counted")
        counted.set_child(note)
        for side in ("start", "end", "bottom"):
            getattr(counted, f"set_margin_{side}")(12)
        self.append(counted)

        self.grid = Gtk.Grid(column_spacing=12, row_spacing=3)
        self.grid.set_margin_bottom(12)
        self.grid.set_margin_start(12)
        self.grid.set_margin_end(12)
        # Each row's name keeps its place while the periods scroll sideways: a grid of
        # their own beside the scroller, scrolled up and down with it, each row kept
        # as tall as the one beside it by a size group (_put).
        self.name_grid = Gtk.Grid(row_spacing=3)
        self.name_grid.set_margin_bottom(12)
        self.name_grid.set_margin_start(12)
        scroll = Gtk.ScrolledWindow(child=self.grid, hexpand=True)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        self._across = scroll.get_hadjustment()
        name_scroll = Gtk.ScrolledWindow(child=self.name_grid, vadjustment=scroll.get_vadjustment())
        name_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.EXTERNAL)
        name_scroll.set_propagate_natural_width(True)
        # The period headings stay put while the rows scroll: a grid of their own
        # above the scroller, scrolled sideways with it, each column kept as wide
        # as the one below by a size group (_put).
        self.header_grid = Gtk.Grid(column_spacing=12)
        self.header_grid.add_css_class("plan-header")
        self.header_grid.set_margin_top(8)
        self.header_grid.set_margin_bottom(4)
        self.header_grid.set_margin_start(12)
        self.header_grid.set_margin_end(12)
        header_scroll = Gtk.ScrolledWindow(
            child=self.header_grid, hadjustment=scroll.get_hadjustment(), hexpand=True
        )
        header_scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        header_scroll.set_propagate_natural_height(True)
        self.header_name = Gtk.Label(label="Category", xalign=0)
        self.header_name.add_css_class("heading")
        self.header_name.set_margin_start(12)
        header_row = Gtk.Box()
        header_row.append(self.header_name)
        header_row.append(header_scroll)
        self.append(header_row)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        body = Gtk.Box()
        body.append(name_scroll)
        body.append(scroll)
        self.append(body)
        self._names = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        self._names.add_widget(self.header_name)
        self._names.add_widget(name_scroll)
        #: One vertical size group per row, shared by its name and its amounts.
        self._rows: list[Gtk.SizeGroup] = []
        #: The range and grouping the table was last scrolled to today for.
        self._scrolled_for: tuple | None = None
        #: One horizontal size group per column, shared by the headings and rows.
        self._columns: list[Gtk.SizeGroup] = []

    def set_db(self, db) -> None:
        """Attach a book and restore its last applied Plan presentation."""
        if db is None:
            super().set_db(None)
            return
        today = date.today()
        settings = book_server(db).plan_settings(
            date(today.year, 1, 1), date(today.year + 1, 12, 31)
        )
        self._start_date = settings.start
        self._end_date = settings.end
        self._period_index = list(ReportingPeriod).index(settings.period)
        self._measure_index = [measure for measure, _label in _MEASURES].index(settings.measure)
        self._scenario_handle = settings.scenario
        self._compare_handle = settings.compare
        self._bounds_initialized = False
        self._bounds_cache = None
        self._updating_controls = True
        try:
            self.start_year.set_value(self._start_date.year)
            self.start_month.set_selected(self._start_date.month - 1)
            self.end_year.set_value(self._end_date.year)
            self.end_month.set_selected(self._end_date.month - 1)
            self.period.set_selected(self._period_index)
            self.measure.set_selected(self._measure_index)
        finally:
            self._updating_controls = False
        super().set_db(db)

    def _populate_scenarios(self) -> None:
        if self.db is None:
            return
        self._scenarios = book_server(self.db).scenarios()
        self.scenario_choice.set_visible(bool(self._scenarios))
        self.scenario_events_box.set_visible(bool(self._scenarios))
        model = Gtk.StringList()
        model.append("Base scenario")
        selected = 0
        for index, scenario in enumerate(self._scenarios, 1):
            model.append(scenario.name)
            if scenario.handle == self._scenario_handle:
                selected = index
        self._updating_scenarios = True
        try:
            self.scenario.set_model(model)
            self.scenario.set_selected(selected)
        finally:
            self._updating_scenarios = False
        if selected == 0 and self._scenario_handle is not None:
            self._scenario_handle = None
            select_scenario(self.manager, None, source=self)

    def _scenario_at_selection(self):
        selected = self.scenario.get_selected()
        if selected == 0 or selected > len(self._scenarios):
            return None
        return self._scenarios[selected - 1]

    def _selected_scenario(self):
        if self._scenario_handle is None:
            return None
        return next(
            (scenario for scenario in self._scenarios if scenario.handle == self._scenario_handle),
            None,
        )

    def _on_scenario_changed(self, *_args) -> None:
        if self._updating_scenarios:
            return
        selected = self._scenario_at_selection()
        self._scenario_handle = selected.handle if selected is not None else None
        select_scenario(self.manager, self._scenario_handle, source=self)
        self._update_scenario_actions()
        self._validate_controls(show_message=True)

    def planning_scenario_changed(self, handle: str | None) -> None:
        """Follow scenario selections made in another planning view."""
        self._scenario_handle = handle
        self._populate_scenarios()
        self._update_scenario_actions()
        self.schedule_refresh()

    def _update_scenario_actions(self) -> None:
        selected = self._selected_scenario()
        enabled = self.db is not None and selected is not None
        self.scenario_events_box.set_sensitive(enabled)
        self.enable_commands(
            add_estimate=enabled, alter_baseline=enabled, suppress_baseline=enabled
        )
        if selected is None:
            self.scenario_hint.set_text(
                "Base scenario is unchanged by scenario events. Choose a saved scenario "
                "to add an estimate, or alter or suppress a baseline schedule."
            )
        else:
            count = len(selected.effective_schedule_overrides)
            inherited = sum(
                source != selected.name for source in selected.assumption_sources().values()
            )
            overridden = len(selected.assumption_overrides)
            self.scenario_hint.set_text(
                f"{count} recurring change(s); {inherited} annual assumption(s) inherited "
                f"through the parent chain and {overridden} overridden here."
            )

    def _on_new_scenario(self, _button) -> None:
        if self.db is None:
            return
        from ...gen.lib import Scenario
        from ..dialogs.scenario_dialog import SaveScenarioDialog

        base = baseline_scenario(self.manager, self.db)
        scenario = Scenario.derived_from_base(
            base.assumptions,
            start=self._start_date,
            years=max(1, self._end_date.year - self._start_date.year + 1),
        )
        SaveScenarioDialog(self.get_root(), self.db, scenario).present()

    def _on_manage_scenarios(self, _button) -> None:
        if self.db is None:
            return
        from ..dialogs.scenario_manager_dialog import ScenarioManagerDialog

        ScenarioManagerDialog(self.get_root(), self.db, self.manager).present()

    def _require_scenario(self):
        selected = self._selected_scenario()
        if selected is None:
            self.scenario_hint.set_text(
                "Select a saved scenario first; Base scenario itself is never modified by "
                "scenario events."
            )
        return selected

    def _on_add_estimate(self, _button) -> None:
        scenario = self._require_scenario()
        if scenario is None or self.db is None:
            return
        from ..dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        ScenarioScheduleDialog(self.get_root(), self.db, scenario).present()

    def _on_alter_schedule(self, _button) -> None:
        scenario = self._require_scenario()
        if scenario is None or self.db is None:
            return
        from ..dialogs.scenario_schedule_dialog import ScenarioSchedulePickerDialog

        ScenarioSchedulePickerDialog(
            self.get_root(),
            self.db,
            "Alter baseline in scenario",
            "Alter…",
            self._edit_baseline_schedule,
        ).present()

    def _edit_baseline_schedule(self, schedule) -> None:
        scenario = self._require_scenario()
        if scenario is None or self.db is None:
            return
        from ..dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        current = next(
            (
                item
                for item in scenario.effective_schedule_overrides
                if item.source_schedule == schedule.handle
            ),
            None,
        )
        ScenarioScheduleDialog(
            self.get_root(),
            self.db,
            scenario,
            source=schedule,
            current=current,
        ).present()

    def _on_suppress_schedule(self, _button) -> None:
        scenario = self._require_scenario()
        if scenario is None or self.db is None:
            return
        from ..dialogs.scenario_schedule_dialog import ScenarioSchedulePickerDialog

        ScenarioSchedulePickerDialog(
            self.get_root(),
            self.db,
            "Suppress baseline in scenario",
            "Suppress",
            self._suppress_baseline_schedule,
        ).present()

    def _suppress_baseline_schedule(self, schedule) -> None:
        scenario = self._require_scenario()
        if scenario is None or self.db is None:
            return
        try:
            book_server(self.db).suppress_scenario_schedule(
                SuppressScenarioSchedule(scenario.handle, schedule.handle)
            )
        except ApiError:
            # The schedule or scenario is gone; the refresh shows what is left.
            pass

    def _grouping(self) -> ReportingPeriod:
        return list(ReportingPeriod)[self._period_index]

    def _measure(self) -> PlanMeasure:
        return _MEASURES[self._measure_index][0]

    @staticmethod
    def _month_end(year: int, month: int) -> date:
        return date(year, month, monthrange(year, month)[1])

    @staticmethod
    def _previous_month(when: date) -> date:
        if when.month == 1:
            return date(when.year - 1, 12, 1)
        return date(when.year, when.month - 1, 1)

    def _plan_bounds(self) -> PlanBounds:
        """The months the server's Plan accepts, read once per change to the book."""
        assert self.db is not None
        cached = self._bounds_cache
        if cached is None or cached[0] != self._changes:
            cached = (self._changes, book_server(self.db).plan_bounds())
            self._bounds_cache = cached
        return cached[1]

    def _earliest_data_date(self) -> date:
        if self.db is None:
            return date(date.today().year, 1, 1)
        return self._plan_bounds().minimum

    def _maximum_through_month(self) -> date:
        if self.db is None:
            return date(date.today().year + 149, 1, 1)
        return self._plan_bounds().maximum

    def _initialize_range_bounds(self) -> None:
        if self.db is None or self._bounds_initialized:
            return
        minimum = self._earliest_data_date().replace(day=1)
        maximum = self._maximum_through_month()
        self.start_year.set_range(minimum.year, maximum.year)
        self.end_year.set_range(minimum.year, maximum.year)
        if self._start_date < minimum:
            self._start_date = minimum
        if self._end_date < self._start_date:
            self._end_date = self._month_end(self._start_date.year, self._start_date.month)
        maximum_end = self._month_end(maximum.year, maximum.month)
        if self._end_date > maximum_end:
            self._end_date = maximum_end
        self._updating_controls = True
        try:
            self.start_year.set_value(self._start_date.year)
            self.start_month.set_selected(self._start_date.month - 1)
            self.end_year.set_value(self._end_date.year)
            self.end_month.set_selected(self._end_date.month - 1)
        finally:
            self._updating_controls = False
        self._bounds_initialized = True

    def _pending_range(self) -> tuple[date, date]:
        start_year = self.start_year.get_value_as_int()
        start_month = self.start_month.get_selected() + 1
        end_year = self.end_year.get_value_as_int()
        end_month = self.end_month.get_selected() + 1
        start = date(start_year, start_month, 1)
        end = self._month_end(end_year, end_month)
        return start, end

    def _validate_controls(self, *, show_message: bool) -> bool:
        if self.db is None:
            return False
        start, end = self._pending_range()
        minimum = self._earliest_data_date().replace(day=1)
        maximum_month = self._maximum_through_month()
        maximum = self._month_end(maximum_month.year, maximum_month.month)
        message = ""
        if start < minimum:
            message = f"From cannot be earlier than the first book data ({minimum:%b %Y})."
        elif end < start:
            message = "Through must be the same month as From or later."
        elif end > maximum:
            message = f"Through cannot be later than {maximum_month:%b %Y}."
        elif too_many_periods(start, end, list(ReportingPeriod)[self.period.get_selected()]):
            message = f"{service_error_message(ServiceError('plan.period.too_many'))}."
        self.apply_button.set_sensitive(not message)
        if show_message:
            self.control_status.set_text(message)
            if message:
                self.control_status.add_css_class("negative")
            else:
                self.control_status.remove_css_class("negative")
        return not message

    def _on_controls_changed(self, *_args) -> None:
        if not self._updating_controls:
            self._validate_controls(show_message=True)

    def _on_apply(self, _button) -> None:
        if self.db is None:
            return
        if not self._validate_controls(show_message=True):
            return
        self._start_date, self._end_date = self._pending_range()
        self._period_index = self.period.get_selected()
        self._measure_index = self.measure.get_selected()
        try:
            book_server(self.db).save_plan_settings(
                PlanSettings(
                    start=self._start_date,
                    end=self._end_date,
                    period=self._grouping(),
                    measure=self._measure(),
                    scenario=self._scenario_handle,
                    compare=self._compare_handle,
                )
            )
        except ApiError as error:
            self.control_status.set_text(str(error))
            self.control_status.add_css_class("negative")
            return
        self.control_status.set_text(
            f"Showing {self._start_date:%b %Y} through {self._end_date:%b %Y}."
        )
        self.control_status.remove_css_class("negative")
        # A redraw already running answers the selection before this one: counting this
        # as a change has it read again, with this one, when it ends.
        self._changes += 1
        if not self.refresh_in_background():
            self.refresh()

    def _plan_query(self) -> PlanQuery:
        """The applied selection, read from the controls on GTK's loop."""
        assert self.db is not None
        self._initialize_range_bounds()
        self._populate_scenarios()
        return PlanQuery(
            start=self._start_date,
            end=self._end_date,
            period=self._grouping(),
            measure=self._measure(),
            scenario=self._scenario_handle,
            baseline=baseline_scenario(self.manager, self.db),
        )

    def refresh(self) -> None:
        if self.db is None:
            return
        query = self._plan_query()
        try:
            plan = book_server(self.db).plan(query)
        except ApiError as error:
            self._show_plan_error(error)
            return
        self._show_plan(plan)

    def background_refresh(self):
        """The Plan is calculated from a snapshot; only drawing it uses GTK's loop (#389)."""
        if self.db is None:
            return None
        query = self._plan_query()

        def show(plan) -> None:
            if isinstance(plan, ApiError):
                self._show_plan_error(plan)
            else:
                self._show_plan(plan)

        def read(book):
            try:
                return book.plan(query)
            except ApiError as error:
                return error

        return read, show

    def _show_plan_error(self, error: ApiError) -> None:
        self.control_status.set_text(str(error))
        self.control_status.add_css_class("negative")

    def _show_plan(self, plan) -> None:
        self._report = plan.report
        activity = self._report.activity
        position = self._report.cash_position
        minimum_date = (
            f"{position.minimum_date:%b} {position.minimum_date.day}, {position.minimum_date.year}"
        )
        as_of_date = f"{self._report.as_of:%b} {self._report.as_of.day}, {self._report.as_of.year}"
        horizon = self._report.completeness
        through = self._report.completeness_through_as_of
        self.summary.set_text(
            (f"{horizon.label} (see the currency note)   ·   " if not horizon.complete else "")
            + f"Cash at the start {position.opening.format(parens_negative=True)}   ·   "
            f"at the end {position.closing.format(parens_negative=True)}   ·   "
            f"lowest {position.minimum.format(parens_negative=True)} on {minimum_date}   ·   "
            f"planned change {_signed_money(activity.dated_cash_change)}   ·   "
            f"Through {as_of_date}: planned "
            f"{_signed_money(self._report.planned_cash_through_as_of)}, actual "
            f"{_signed_money(self._report.actual_cash_through_as_of)}, variance "
            f"{_signed_money(self._report.cash_variance_through_as_of)}"
            + (f" ({through.label.lower()})" if not through.complete else "")
            + "   ·   "
            f"{activity.unresolved_count} expected occurrences pending   ·   "
            f"{activity.unresolved_actual_count} actuals to review"
        )
        self.chart.set_model(plan_cash_chart(self._report, self._currency_label()))
        self.chart_section.set_visible(len(activity.periods) > 1)
        notes = self._report.currency_notes
        self.currency_note.set_text("\n".join(notes))
        self.currency_note.set_visible(bool(notes))
        if any(line.startswith("Not included") for line in notes):
            self.currency_note.add_css_class("negative")
        else:
            self.currency_note.remove_css_class("negative")
        self.goal_milestones = plan.goal_milestones
        self.goal_note.set_text(
            "Savings goals reaching their target:\n"
            + "\n".join(shown_text(plan_goal_text(item)) for item in self.goal_milestones)
        )
        self.goal_note.set_visible(bool(self.goal_milestones))
        reimbursable = self._report.reimbursable_categories
        self.reimbursable_note.set_text(
            f"{PLAN_REIMBURSABLE_HEADING}:\n"
            + "\n".join(plan_reimbursable_text(row) for row in reimbursable)
        )
        self.reimbursable_note.set_visible(bool(reimbursable))
        unmatched = activity.unresolved_actual_count
        self.enable_commands(resolve_actuals=unmatched > 0)
        self.actuals_note.set_text(
            f"{unmatched} actual transaction(s) in this range not yet matched to the plan: "
            "Resolve Actuals… reviews them."
        )
        self.actuals_note.set_visible(unmatched > 0)
        self._update_scenario_actions()
        self._render()

    def _on_resolve_actuals(self, _button=None) -> None:
        """Review the actuals not yet matched to the plan."""
        self.manager.show_category("resolution")

    def _open_budget_jars(self, _button) -> None:
        """Budget Jars over this Plan's range and grouping, in the Reports window."""
        self.open_report("budget-jars")

    def _open_expense_explorer(self, _button) -> None:
        """The Expense Explorer for this Plan's range, grouping and scenario, in a report tab."""
        self.open_report("expense-explorer")

    def _currency_label(self) -> str:
        return book_server(self.db).reporting_currency() if self.db is not None else ""

    def printable_report(self):
        """The applied Plan state, not un-applied control edits, laid out."""
        if self._report is None:
            return None
        from ...plugins.export.report_layout import plan_layout

        selected = self._selected_scenario()
        return plan_layout(
            self._report,
            self._measure(),
            scenario_name=selected.name if selected is not None else "Base scenario",
            book_name=self.book_name(),
            goal_milestones=getattr(self, "goal_milestones", ()),
            currency=self._currency_label(),
        )

    def printable_html(self) -> str | None:
        """The same report as a web page, for printing from a browser."""
        from ...plugins.export.html_report import render_html

        document = self.printable_report()
        return render_html(document) if document is not None else None

    def _clear_grid(self) -> None:
        for grid in (self.grid, self.header_grid, self.name_grid):
            child = grid.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                grid.remove(child)
                child = nxt
        for group in self._columns:
            for widget in list(group.get_widgets()):
                group.remove_widget(widget)
        self._columns = []
        for group in self._rows:
            for widget in list(group.get_widgets()):
                group.remove_widget(widget)
        self._rows = []

    def _put(self, widget: Gtk.Widget, column: int, row: int, *, header: bool = False) -> None:
        """Place one cell, kept as wide as its column's heading and other cells."""
        if not header:
            while len(self._rows) <= row:
                self._rows.append(Gtk.SizeGroup(mode=Gtk.SizeGroupMode.VERTICAL))
        if column == 0:
            if isinstance(widget, Gtk.Label):
                # A long name is cut short, whole in its tooltip, to leave the amounts room.
                widget.set_ellipsize(Pango.EllipsizeMode.END)
                widget.set_max_width_chars(44)
                if not widget.get_tooltip_text():
                    widget.set_tooltip_text(widget.get_text().strip())
            self._rows[row].add_widget(widget)
            self.name_grid.attach(widget, 0, row, 1, 1)
            return
        if not header and column == 1:
            self._rows[row].add_widget(widget)
        while len(self._columns) <= column:
            self._columns.append(Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL))
        self._columns[column].add_widget(widget)
        (self.header_grid if header else self.grid).attach(
            widget, column, 0 if header else row, 1, 1
        )

    def _attach_section(self, title: str, row: int) -> int:
        """A section's title in a row of its own, larger, with a rule across the
        table and space above it, so the total before it does not read as part of
        its title. The title is among the names, which stay in sight."""
        width = len(self._report.activity.periods) + 2 if self._report is not None else 1
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.add_css_class("plan-section")
        if row > 0:
            box.set_margin_top(14)
            box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        label = Gtk.Label(label=title, xalign=0)
        label.add_css_class("heading")
        label.add_css_class("plan-section-title")
        box.append(label)
        beside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        if row > 0:
            beside.set_margin_top(14)
            beside.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        self._put(box, 0, row)
        self._rows[row].add_widget(beside)
        self.grid.attach(beside, 1, row, width - 1, 1)
        return row + 1

    def _render(self, *_args) -> None:
        self._clear_grid()
        if self._report is None:
            return
        periods = self._report.activity.periods
        for col, period in enumerate(periods, 1):
            coverage = period.completeness
            label = Gtk.Label(
                label=period.label if coverage.complete else f"{period.label} (partial)",
                xalign=1,
            )
            label.add_css_class("heading")
            label.add_css_class("numeric")
            if not coverage.complete:
                label.add_css_class("negative")
                label.set_tooltip_text("\n".join((coverage.label, *coverage.detail())))
            if period.start <= self._report.as_of <= period.end:
                label.add_css_class("plan-current")
                if coverage.complete:
                    label.set_tooltip_text("The period that holds today")
            self._put(label, col, 0, header=True)
        total_heading = Gtk.Label(label="Total", xalign=1)
        total_heading.add_css_class("heading")
        total_heading.add_css_class("numeric")
        self._put(total_heading, len(periods) + 1, 0, header=True)

        row_index = 0
        measure = self._measure()
        row_index = self._attach_section("Spendable cash bridge", row_index)
        for bridge in self._report.cash_bridge:
            name = Gtk.Label(label=bridge.name, xalign=0)
            self._put(name, 0, row_index)
            for col, value in enumerate(bridge.values(measure), 1):
                # Each cell opens the occurrences and transactions it sums, as a
                # category's does; a transfer names the account its cash moved to.
                period = periods[col - 1]
                label = Gtk.Label(label=_signed_money(value), xalign=1)
                label.add_css_class("numeric")
                button = Gtk.Button()
                button.set_child(label)
                button.set_tooltip_text(f"Explain {bridge.name} — {period.label}")
                button.connect("clicked", self._on_bridge_cell_clicked, bridge, period)
                self._put(button, col, row_index)
            self._attach_total(bridge.total(measure), len(periods) + 1, row_index, signed=True)
            row_index += 1
        row_index = self._attach_summary_row(
            "Net change in spendable cash",
            self._report.cash_bridge_totals(measure),
            row_index,
            signed=True,
        )

        sections = (("Income", self._report.income), ("Expenses", self._report.expenses))
        for section_name, rows in sections:
            row_index = self._attach_section(section_name, row_index)
            for category in rows:
                name = Gtk.Label(label=("   " * category.depth) + category.name, xalign=0)
                name.set_tooltip_text(category.full_name)
                self._put(name, 0, row_index)
                values = category.values(measure)
                for col, value in enumerate(values, 1):
                    period = periods[col - 1]
                    complete = self._report.cell_complete(category.account, col - 1)
                    text = value.format(parens_negative=True) if value is not None else "—"
                    label = Gtk.Label(
                        label=text if complete or value is None else f"{text} partial",
                        xalign=1,
                    )
                    label.add_css_class("numeric")
                    if not complete:
                        label.add_css_class("negative")
                    button = Gtk.Button()
                    button.set_child(label)
                    button.set_tooltip_text(
                        f"Explain {category.full_name} — {period.label}"
                        + ("" if complete else f"\n{period.completeness.label}")
                    )
                    button.connect("clicked", self._on_plan_cell_clicked, category, period)
                    self._put(button, col, row_index)
                self._attach_total(category.total(measure), len(periods) + 1, row_index)
                row_index += 1
            account_class = rows[0].account_class if rows else None
            if account_class is not None:
                row_index = self._attach_summary_row(
                    f"{section_name} total",
                    self._report.category_totals(account_class, measure),
                    row_index,
                )

        row_index = self._attach_summary_row(
            "Income less expenses",
            self._report.operating_net_totals(measure),
            row_index,
            signed=True,
        )

        if self._report.mortgage_payments:
            row_index = self._attach_section("Cash requirements (informational)", row_index)
            for payment in self._report.mortgage_payments:
                name = Gtk.Label(label=payment.name, xalign=0)
                name.set_tooltip_text(
                    "Whole mortgage payment; classified components appear below and are "
                    "not added to this row."
                )
                self._put(name, 0, row_index)
                for col, value in enumerate(payment.values(measure), 1):
                    period = periods[col - 1]
                    label = Gtk.Label(
                        label=(value.format(parens_negative=True) if value is not None else "—"),
                        xalign=1,
                    )
                    label.add_css_class("numeric")
                    button = Gtk.Button()
                    button.set_child(label)
                    button.set_tooltip_text(f"Explain {payment.name} — {period.label}")
                    button.connect("clicked", self._on_mortgage_cell_clicked, payment, period)
                    self._put(button, col, row_index)
                self._attach_total(payment.total(measure), len(periods) + 1, row_index)
                row_index += 1
            row_index = self._attach_summary_row(
                "Mortgage cash required",
                self._report.mortgage_payment_totals(measure),
                row_index,
            )

        if self._report.planning_flows:
            row_index = self._attach_section(
                "Balance-sheet classifications (informational)", row_index
            )
            for flow in self._report.planning_flows:
                name = Gtk.Label(label=flow.name, xalign=0)
                name.set_tooltip_text(flow.full_name)
                self._put(name, 0, row_index)
                values = flow.values(measure)
                for col, value in enumerate(values, 1):
                    period = periods[col - 1]
                    label = Gtk.Label(
                        label=(value.format(parens_negative=True) if value is not None else "—"),
                        xalign=1,
                    )
                    label.add_css_class("numeric")
                    button = Gtk.Button()
                    button.set_child(label)
                    button.set_tooltip_text(f"Explain {flow.name} — {period.label}")
                    button.connect("clicked", self._on_flow_cell_clicked, flow, period)
                    self._put(button, col, row_index)
                self._attach_total(flow.total(measure), len(periods) + 1, row_index)
                row_index += 1
        self._show_today()

    def _show_today(self) -> None:
        """Scroll sideways to the period that holds today, when the range or grouping
        is new; otherwise stay where the reader was."""
        assert self._report is not None
        activity, as_of = self._report.activity, self._report.as_of
        key = (activity.start, activity.end, activity.period)
        column = next(
            (i for i, item in enumerate(activity.periods, 1) if item.start <= as_of <= item.end),
            1,
        )
        kept = self._across.get_value() if key == self._scrolled_for else None
        self._scrolled_for = key
        tries = 0

        def scroll() -> bool:
            nonlocal tries
            tries += 1
            heading = self.header_grid.get_child_at(column, 0)
            if heading is None or tries > 40:
                return False
            if not heading.get_width():
                return True  # not laid out yet
            found, box = heading.compute_bounds(self.header_grid)
            self._across.set_value(kept if kept is not None else box.get_x() if found else 0)
            return False

        GLib.timeout_add(25, scroll)

    def _attach_total(
        self,
        value,
        column: int,
        row: int,
        *,
        heading: bool = False,
        signed: bool = False,
    ) -> None:
        label = Gtk.Label(
            label=(
                _signed_money(value)
                if signed
                else value.format(parens_negative=True)
                if value is not None
                else "—"
            ),
            xalign=1,
        )
        label.add_css_class("numeric")
        if heading:
            label.add_css_class("heading")
            label.add_css_class("plan-total")
        self._put(label, column, row)

    def _attach_summary_row(
        self,
        name: str,
        values,
        row: int,
        *,
        signed: bool = False,
    ) -> int:
        label = Gtk.Label(label=name, xalign=0)
        label.add_css_class("heading")
        label.add_css_class("plan-total")
        self._put(label, 0, row)
        for column, value in enumerate(values, 1):
            self._attach_total(value, column, row, heading=True, signed=signed)
        present = [value for value in values if value is not None]
        total = None
        if present:
            total = Money(0)
            for value in present:
                total = total + value
        self._attach_total(total, len(values) + 1, row, heading=True, signed=signed)
        return row + 1

    def _on_bridge_cell_clicked(self, _button, bridge, period) -> None:
        self._explain(period, bridge_kind=bridge.kind)

    def _on_flow_cell_clicked(self, _button, flow, period) -> None:
        self._explain(period, account=flow.account, flow_kind=flow.kind)

    def _on_mortgage_cell_clicked(self, _button, payment, period) -> None:
        self._explain(period, account=payment.account, requirement_kind="mortgage")

    def _on_plan_cell_clicked(self, _button, category, period) -> None:
        self._explain(period, account=category.account)

    def _explain(
        self, period, *, account: str = "", flow_kind=None, requirement_kind=None, bridge_kind=None
    ) -> None:
        """Explain one cell of the Plan through the book server, which reads the saved
        scenario (or the Base assumptions as saved) itself."""
        if self.db is None:
            return
        try:
            explained = book_server(self.db).explain_plan_cell(
                PlanCellQuery(
                    account=account,
                    start=period.start,
                    end=period.end,
                    scenario=self._scenario_handle,
                    flow_kind=flow_kind,
                    requirement_kind=requirement_kind,
                    bridge_kind=bridge_kind,
                    period=self._report.activity.period if self._report is not None else None,
                )
            )
        except ApiError as error:
            self.control_status.set_text(str(error))
            self.control_status.add_css_class("negative")
            return
        detail = explained.category or explained.flow or explained.mortgage or explained.bridge
        if detail is None:
            return
        from ..dialogs.plan_detail_dialog import PlanDetailDialog

        PlanDetailDialog(
            self.get_root(),
            self.db,
            detail,
            period_label=period.label,
            scenario_name=explained.scenario_name,
        ).present()
