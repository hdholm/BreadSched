"""The projection view.

Assumption sliders, each with its percentage to type instead, sit next to the chart
with the rule for months short of cash. Nothing is recalculated or saved until Apply,
so several controls can be changed for one projection.

Applied Base scenario assumptions are persisted in the open book. Applied changes to a selected
saved scenario are persisted with "Save scenario changes". Plan and Projection share
the same scenario selection so both views describe the same future. A scenario tab
(``pinned``) keeps the scenario it was opened with, so several futures can stay open
side by side; it still recalculates when shared Base assumptions change.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from time import monotonic

from ...api import ApiError
from ...api.local import book_server
from ...gen.engine import projection
from ...gen.engine.completeness import combine
from ...gen.engine.projection_result import projection_balances_chart, projection_chart
from ...gen.lib import Money, Rate, Scenario, ShortfallRule  # noqa: E402
from ...gen.services import (
    SaveScenarioAssumptions,
)
from ...gen.services.contracts import ServiceError
from ...gen.utils.amount_input import parse_user_amount
from ...gen.utils.cancellation import OperationCancelled
from ...gen.utils.logs import get_logger  # noqa: E402
from ...presentation import projection_notes, runway_comparison_text, service_error_message
from ..background import BackgroundJob
from ..gi_setup import GLib, Gtk
from ..planning_context import (
    baseline_scenario,
    notify_planning_scenario_changed,
    persist_baseline_assumptions,
    select_scenario,
    selected_scenario_handle,
)
from ..remote_book import OpenBook, worker_book
from ..widgets.bounded import BoundedWindow, action_row
from ..widgets.choice import bounded_dropdown
from ..widgets.date_entry import attach_date_keys, date_examples, read_date, shown_date
from ..widgets.model_chart import ModelChartView  # noqa: E402
from ._base import BaseView  # noqa: E402
from .scenario_events import ScenarioEvents

__all__ = ["ProjectionView"]

LOG = get_logger(__name__)

_PROGRESS_POPUP_DELAY_SECONDS = 0.5

_ASSUMPTIONS = [
    ("income_growth", "Income growth", -0.05, 0.15, 0.03),
    ("expense_inflation", "Expense inflation", -0.02, 0.15, 0.025),
    ("investment_return", "Investment return", -0.05, 0.15, 0.06),
    ("cash_interest", "Cash interest", 0.0, 0.10, 0.01),
    ("liability_interest", "Liability interest", 0.0, 0.30, 0.0),
]

#: The percentages of the rule for months short of cash: name, label, and its help.
_SHORTFALL_RATES = [
    (
        "investment_tax",
        "Tax on investment sales",
        "The part of each sale from a taxable account that goes in tax.",
    ),
    (
        "retirement_tax",
        "Tax on retirement withdrawals",
        "The part of each withdrawal from a retirement account that goes in tax.",
    ),
    (
        "borrowing_rate",
        "Borrowing rate on unfunded bills",
        "The yearly rate charged on bills that neither cash nor investments cover.",
    ),
]


def _percent_text(rate: Rate) -> str:
    """``rate`` to type over: at least two decimals, and any more that it has."""
    percent = rate.decimal * 100
    places = max(2, -int(percent.normalize().as_tuple().exponent))
    return f"{percent:.{places}f}%"


def _read_percent(entry: Gtk.Entry, label: str) -> Rate:
    """The percentage typed in ``entry``, with or without its sign."""
    text = entry.get_text().strip().removesuffix("%").strip()
    try:
        percent = Decimal(text)
        if not Decimal(-100) <= percent <= Decimal(100):
            raise ValueError
    except (ValueError, ArithmeticError):
        raise ValueError(f"{label}: enter a percentage from -100 to 100, such as 6.25.") from None
    return Rate(percent / 100)


#: The assumptions column's width, wide enough for each slider and its percentage.
_ASSUMPTIONS_WIDTH = 300


class ProjectionView(ScenarioEvents, BaseView):
    """Multi-year forecast with live assumptions and saved scenarios."""

    KEY = "projection"
    PRINTABLE = True

    WATCHES = (
        "database-changed",
        "scenario-add",
        "scenario-update",
        "scenario-delete",
        "transaction-add",
    )

    def __init__(
        self, manager, *, pinned: bool = False, scenario_handle: str | None = None
    ) -> None:
        super().__init__(manager)
        #: A scenario tab keeps its own scenario instead of following Plan.
        self.pinned = pinned
        self._baseline = baseline_scenario(manager)
        self.scenario = self._baseline
        self._scenario_handle: str | None = (
            scenario_handle if pinned else selected_scenario_handle(manager)
        )
        self._scenario_name = "Base scenario"
        self._scales: dict[str, Gtk.Scale] = {}
        #: Each percentage as text, which is what Apply reads; its slider follows it.
        self._entries: dict[str, Gtk.Entry] = {}
        #: Whether a control was changed since the projection shown was applied.
        self._pending = False
        self._comparison: projection.Projection | None = None
        self._result: projection.Projection | None = None
        # Controls report changes as they are given their first values.
        self._updating = True
        self._projection_dirty = True
        self._job: BackgroundJob[projection.Projection, projection.ProjectionProgress] | None = None
        self._job_generation = 0
        self._progress_started = 0.0
        self._progress_window: Gtk.Window | None = None
        self._progress_bar: Gtk.ProgressBar | None = None
        self._progress_label: Gtk.Label | None = None
        self._build()
        self._updating = False

    # ------------------------------------------------------------------ layout

    def _build(self) -> None:
        self.append_toolbar(self._build_toolbar())

        # The chart and summary take the width; the assumptions keep a narrow column
        # of their own, which the divider can still widen.
        split = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        split.set_resize_start_child(True)
        split.set_resize_end_child(False)
        split.set_shrink_end_child(False)
        split.set_vexpand(True)
        self.split = split
        self.append(split)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for side in ("top", "bottom", "start", "end"):
            getattr(right, f"set_margin_{side}")(12)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        # One row of summary cards: with the assumptions in a narrow column the
        # chart's side has room for them. (A wrapping box made the view's minimum
        # height that of the cards one per line, too tall for a small screen.)
        self.summary = Gtk.Box(spacing=18)
        self.summary.set_valign(Gtk.Align.START)
        for side in ("start", "end", "top"):
            getattr(self.summary, f"set_margin_{side}")(12)
        left.append(self.summary)

        self.chart = ModelChartView(height=300)
        self.chart.set_vexpand(True)
        # Each account's year-end balance stacked, debts below zero; it shares the
        # chart's space, chosen with the switcher above it.
        self.balances_chart = ModelChartView(height=300)
        self.balances_chart.set_vexpand(True)
        self.chart_stack = Gtk.Stack()
        self.chart_stack.add_titled(self.chart, "totals", "Totals by month")
        self.chart_stack.add_titled(self.balances_chart, "balances", "Balances by account")
        for side in ("start", "end", "bottom"):
            getattr(self.chart_stack, f"set_margin_{side}")(12)
        switcher = Gtk.StackSwitcher(stack=self.chart_stack, halign=Gtk.Align.START)
        switcher.set_margin_start(12)
        left.append(switcher)
        left.append(self.chart_stack)

        self.warning_label = Gtk.Label(xalign=0)
        self.warning_label.add_css_class("dim")
        self.warning_label.set_wrap(True)
        self.warning_label.set_selectable(True)
        self.warning_label.set_valign(Gtk.Align.START)
        for side in ("start", "end", "bottom"):
            getattr(self.warning_label, f"set_margin_{side}")(12)
        self.warning_scroller = Gtk.ScrolledWindow(child=self.warning_label)
        self.warning_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.warning_scroller.set_max_content_height(180)
        self.warning_scroller.set_propagate_natural_height(True)
        self.warning_scroller.set_vexpand(False)
        self.warning_scroller.set_visible(False)
        left.append(self.warning_scroller)

        split.set_start_child(left)
        split.set_end_child(self._build_controls(right))

    def _build_toolbar(self) -> Gtk.Box:
        bar = Gtk.Box(spacing=8)
        for side in ("top", "bottom", "start", "end"):
            getattr(bar, f"set_margin_{side}")(8)

        self.scenario_picker = bounded_dropdown()
        self.scenario_picker.connect("notify::selected", self._on_scenario_chosen)
        # Shown once a scenario is saved; Save Scenario, which makes one, always is.
        self.scenario_choice = Gtk.Box(spacing=8, visible=False)
        self.scenario_choice.append(Gtk.Label(label="Scenario"))
        self.scenario_choice.append(self.scenario_picker)
        bar.append(self.scenario_choice)

        # Explain Month, Compare, Save Scenario, the Plan's scenario commands, and
        # Export are toolbar icons and Actions menu items (view_catalog); the
        # scenario and the assumptions choose what the projection shows. This says
        # what Save Scenario does for the scenario shown.
        self.save_note = Gtk.Label(xalign=0, wrap=True)
        self.save_note.add_css_class("dim")
        self.save_note.set_hexpand(True)
        bar.append(self.save_note)
        self.enable_commands(explain_month=False)
        self._enable_scenario_events()
        return bar

    def _build_controls(self, box: Gtk.Box) -> Gtk.Widget:
        title = Gtk.Label(label="Assumptions", xalign=0)
        title.add_css_class("category-title")
        box.append(title)

        for key, label, low, high, default in _ASSUMPTIONS:
            box.append(self._scale_row(key, label, low, high, default))

        box.append(Gtk.Separator())

        years_box = Gtk.Box(spacing=8)
        years_box.append(Gtk.Label(label="Years", xalign=0))
        # Retirement and mortgage questions are asked in decades, so the range
        # runs to a hundred years rather than forty.
        self.years_spin = Gtk.SpinButton.new_with_range(1, 100, 1)
        self.years_spin.set_value(self.scenario.years)
        self.years_spin.connect("value-changed", self._on_input_changed)
        years_box.append(self.years_spin)
        box.append(years_box)

        box.append(Gtk.Separator())
        self._build_shortfall_controls(box)

        scroller = Gtk.ScrolledWindow(child=box, vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        # Apply stays in view below the controls, however far they are scrolled.
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        # A few sliders need little room: a narrow column, not half the window.
        column.set_size_request(_ASSUMPTIONS_WIDTH, -1)
        column.set_hexpand(False)
        column.append(scroller)
        foot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for side in ("top", "bottom", "start", "end"):
            getattr(foot, f"set_margin_{side}")(12)
        self.apply_note = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.apply_note.add_css_class("negative")
        foot.append(self.apply_note)
        self.apply_button = Gtk.Button(label="Apply", sensitive=False)
        self.apply_button.set_tooltip_text("Recalculate the projection with these values.")
        self.apply_button.connect("clicked", self._on_apply_clicked)
        foot.append(action_row(primary=self.apply_button))
        column.append(foot)
        return column

    def _build_shortfall_controls(self, box: Gtk.Box) -> None:
        title = Gtk.Label(label="When cash runs short", xalign=0)
        title.add_css_class("category-title")
        box.append(title)
        self.shortfall_check = Gtk.CheckButton(label="Pause contributions, then sell")
        self.shortfall_check.set_tooltip_text(
            "In a month without enough cash, skip contributions paid from cash, then sell "
            "investments. What is still missing shows as Unfunded. Turned off, cash goes "
            "below zero instead."
        )
        self.shortfall_check.connect("toggled", self._on_shortfall_toggled)
        box.append(self.shortfall_check)

        self.shortfall_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(self.shortfall_box)
        self.minimum_cash_entry = self._shortfall_entry(
            "Minimum cash", "Cash is kept at this amount while there is anything to sell."
        )
        for name, label, tip in _SHORTFALL_RATES[:2]:
            self._entries[name] = self._shortfall_entry(label, tip)
        self.retirement_from_entry = attach_date_keys(
            self._shortfall_entry(
                "Use retirement accounts from",
                "Retirement accounts are not used before this date; blank is never.",
            )
        )
        self.retirement_from_entry.set_placeholder_text("Never")
        name, label, tip = _SHORTFALL_RATES[2]
        self._entries[name] = self._shortfall_entry(label, tip)

    def _shortfall_entry(self, label: str, tip: str) -> Gtk.Entry:
        row = Gtk.Box(spacing=8)
        caption = Gtk.Label(label=label, xalign=0, wrap=True, hexpand=True)
        row.append(caption)
        entry = self._value_entry(label, 11)
        entry.set_tooltip_text(tip)
        row.append(entry)
        self.shortfall_box.append(row)
        return entry

    def _value_entry(self, label: str, width: int) -> Gtk.Entry:
        entry = Gtk.Entry(width_chars=width, max_width_chars=width, xalign=1)
        entry.set_valign(Gtk.Align.CENTER)
        entry.update_property([Gtk.AccessibleProperty.LABEL], [label])
        entry.connect("changed", self._on_input_changed)
        entry.connect("activate", self._on_apply_clicked)
        return entry

    def _on_shortfall_toggled(self, check: Gtk.CheckButton) -> None:
        self.shortfall_box.set_sensitive(check.get_active())
        self._on_input_changed()

    def _scale_row(self, key, label, low, high, default) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        caption = Gtk.Label(label=label, xalign=0)
        caption.add_css_class("summary-label")
        row.append(caption)

        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, 0.0025)
        scale.set_value(default)
        scale.set_draw_value(False)
        scale.set_hexpand(True)
        scale.update_property([Gtk.AccessibleProperty.LABEL], [label])
        entry = self._value_entry(f"{label} percentage", 7)
        entry.set_text(f"{default:.2%}")
        following = False

        def slider_moved(_scale) -> None:
            nonlocal following
            if not following:
                following = True
                entry.set_text(f"{scale.get_value():.2%}")
                following = False

        def text_changed(_entry) -> None:
            nonlocal following
            if following:
                return
            try:
                rate = _read_percent(entry, label)
            except ValueError:
                return  # Still being typed; Apply says what is wrong.
            # A value past the slider's end is kept as typed; the slider stops there.
            following = True
            scale.set_value(float(rate.decimal))
            following = False

        scale.connect("value-changed", slider_moved)
        entry.connect("changed", text_changed)
        self._scales[key] = scale
        self._entries[key] = entry
        line = Gtk.Box(spacing=6)
        line.append(scale)
        line.append(entry)
        row.append(line)
        return row

    # ------------------------------------------------------------------- model

    def set_db(self, db: OpenBook | None) -> None:
        """Attach a book and invalidate, but do not project while hidden."""
        self._cancel_projection(invalidate=True, wait=True)
        self._projection_dirty = True
        self._set_pending(False)
        self._comparison = None
        self._result = None
        self.enable_commands(explain_month=False)
        super().set_db(db)
        if db is not None:
            self._baseline = baseline_scenario(self.manager, db)
            if self._scenario_handle is None:
                self.scenario = self._baseline
            else:
                # A restored scenario tab is titled before it is first drawn (#389).
                try:
                    self._scenario_name = book_server(db).find_scenario(self._scenario_handle).name
                except ApiError:
                    pass

    def _is_visible(self) -> bool:
        """Return whether this is the category currently shown by the manager."""
        return self.manager.stack.get_visible_child() is self

    def is_current(self) -> bool:
        # A projection waits to be calculated until it is shown.
        return super().is_current() and not self._projection_dirty

    def _on_change(self, *args) -> None:
        """Invalidate projections without eagerly rebuilding a hidden view."""
        self._projection_dirty = True
        super()._on_change(*args)

    def refresh(self) -> None:
        if self.db is None:
            return
        if not self._is_visible():
            self._projection_dirty = True
            return
        if not self._projection_dirty:
            return
        self._updating = True
        try:
            self._populate_scenarios()
        finally:
            self._updating = False
        self.recompute()

    def _populate_scenarios(self) -> None:
        if self.db is None:
            return
        self._scenarios = book_server(self.db).scenarios()
        self.scenario_choice.set_visible(bool(self._scenarios))
        model = Gtk.StringList()
        model.append("Base scenario")
        selected = 0
        chosen = None
        for index, scenario in enumerate(self._scenarios, 1):
            model.append(scenario.name)
            if scenario.handle == self._scenario_handle:
                selected = index
                chosen = scenario
        if self._scenario_handle is not None and chosen is None:
            self._scenario_handle = None
            if not self.pinned:
                select_scenario(self.manager, None, source=self)
        self._baseline = baseline_scenario(self.manager, self.db)
        self.scenario = chosen.clone() if chosen is not None else self._baseline
        self.scenario_picker.set_model(model)
        self.scenario_picker.set_selected(selected)
        self._set_scenario_name(chosen.name if chosen is not None else "Base scenario")
        self._load_scenario_controls()
        self._show_save_note(chosen is not None)

    def _load_scenario_controls(self) -> None:
        """Show the scenario's values, unless changes are waiting for Apply."""
        assumptions = self.scenario.effective_assumptions()
        for key, scale in self._scales.items():
            source = self.scenario.assumption_sources(self.scenario.start)[key]
            for control in (scale, self._entries[key]):
                control.set_tooltip_text(f"Effective value from {source}.")
        if self._pending:
            return
        self.years_spin.set_value(self.scenario.years)
        for key in self._scales:
            self._entries[key].set_text(_percent_text(getattr(assumptions, key)))
        rule = assumptions.shortfall
        self.shortfall_check.set_active(rule.enabled)
        self.shortfall_box.set_sensitive(rule.enabled)
        self.minimum_cash_entry.set_text(rule.minimum_cash.format())
        self.retirement_from_entry.set_text(
            shown_date(rule.retirement_from) if rule.retirement_from else ""
        )
        for name, _label, _tip in _SHORTFALL_RATES:
            self._entries[name].set_text(_percent_text(getattr(rule, name)))

    @property
    def scenario_handle(self) -> str | None:
        """The saved scenario shown, or None for the Base scenario."""
        return self._scenario_handle

    @property
    def tab_title(self) -> str:
        """A scenario tab's title names its scenario."""
        return f"Projection: {self._scenario_name}"

    def _set_scenario_name(self, name: str) -> None:
        if name == self._scenario_name:
            return
        self._scenario_name = name
        if self.pinned:
            changed = getattr(self.manager, "tab_view_changed", None)
            if changed is not None:
                changed(self)

    def open_in_new_tab(self) -> None:
        """Keep the scenario shown here in a tab of its own."""
        opener = getattr(self.manager, "open_projection_tab", None)
        if opener is not None and self.db is not None:
            opener(self._scenario_handle)

    def planning_scenario_changed(self, handle: str | None) -> None:
        """Follow the scenario selected in Plan without eagerly projecting hidden data.

        A scenario tab keeps its scenario, but still recalculates, since Base
        assumptions changed elsewhere feed every scenario that inherits them.
        """
        if not self.pinned and handle != self._scenario_handle:
            self._scenario_handle = handle
            self._set_pending(False)
        self._projection_dirty = True
        if self._is_visible():
            self.schedule_refresh()

    def _read_shortfall(self, current: ShortfallRule) -> ShortfallRule:
        """The rule the controls show; ``ValueError`` says which value cannot be used."""
        if not self.shortfall_check.get_active():
            # Its values are out of reach while it is off, so they keep what they were.
            return replace(current, enabled=False)
        try:
            minimum = Money(parse_user_amount(self.minimum_cash_entry.get_text().strip() or "0"))
        except (ValueError, ArithmeticError):
            raise ValueError("Minimum cash: enter an amount, such as 2,000.") from None
        start = None
        if self.retirement_from_entry.get_text().strip():
            try:
                start = read_date(self.retirement_from_entry)
            except ValueError:
                raise ValueError(
                    f"Use retirement accounts from: enter a date, such as {date_examples()}, "
                    "or leave it blank."
                ) from None
        rates = {
            name: _read_percent(self._entries[name], label)
            for name, label, _tip in _SHORTFALL_RATES
        }
        rule = ShortfallRule(
            minimum_cash=minimum,
            investment_tax=rates["investment_tax"],
            retirement_tax=rates["retirement_tax"],
            retirement_from=start,
            borrowing_rate=rates["borrowing_rate"],
        )
        if rule.problems():
            raise ValueError(
                service_error_message(ServiceError("assumptions.shortfall.out_of_range"))
            )
        return rule

    def _collect(self) -> Scenario:
        """A detached copy of the scenario with what the controls show.

        Raises ``ValueError``, for people to read, when a control's text cannot be used."""
        scenario = self.scenario.clone()
        self._write_controls(scenario)
        return scenario

    def _write_controls(self, scenario: Scenario) -> None:
        previous = scenario.effective_assumptions()
        rates = {
            key: _read_percent(self._entries[key], label)
            for key, label, _low, _high, _default in _ASSUMPTIONS
        }
        rule = self._read_shortfall(previous.shortfall)
        scenario.years = int(self.years_spin.get_value())
        for key, value in rates.items():
            if not scenario.inherits_base_assumptions:
                setattr(scenario.assumptions, key, value)
            elif value != getattr(previous, key):
                scenario.set_assumption_override(key, value)
        scenario.set_shortfall(rule)
        if scenario.start is None:
            scenario.start = date.today().replace(day=1)

    def recompute(self) -> None:
        """Calculate the scenario as applied; changes not yet applied are left out."""
        if self.db is None:
            return
        self._projection_dirty = False
        self._calculate(self.scenario, self._render)

    def _calculate(
        self,
        scenario: Scenario,
        on_success: Callable[[projection.Projection], None],
    ) -> None:
        """Calculate from a read-only worker snapshot and deliver on GTK's loop."""
        if self.db is None:
            return
        self._cancel_projection()
        self._job_generation += 1
        generation = self._job_generation
        source_db = self.db
        snapshot = scenario.clone()
        self._progress_started = monotonic()
        self.warning_label.remove_css_class("negative")
        self._show_projection_notes(["Calculating projection…"])

        def work(cancel, report) -> projection.Projection:
            def progress_callback(update: projection.ProjectionProgress) -> None:
                if cancel.is_set():
                    raise OperationCancelled()
                report(update)

            # A snapshot of the file, or the host's book (#358); a host reports no
            # progress, only the finished projection.
            with worker_book(source_db) as book:
                return book.project(snapshot, progress=progress_callback)

        self._job = BackgroundJob()
        self._job.start(
            work,
            lambda update: self._projection_progress(generation, update),
            lambda result: self._projection_succeeded(generation, result, on_success),
            lambda exc: self._projection_failed(generation, exc),
        )

    def _projection_progress(self, generation: int, update: projection.ProjectionProgress) -> None:
        if generation != self._job_generation:
            return
        if self._progress_window is None:
            elapsed = monotonic() - self._progress_started
            if elapsed < _PROGRESS_POPUP_DELAY_SECONDS or update.fraction >= 1.0:
                return
            self._open_progress()
        assert self._progress_bar is not None
        assert self._progress_label is not None
        self._progress_bar.set_fraction(update.fraction)
        self._progress_bar.set_text(f"{update.fraction:.0%}")
        self._progress_label.set_text(
            f"{update.phase}: {update.current:%b %d, %Y} of {update.end:%b %d, %Y}"
        )

    def _projection_succeeded(
        self,
        generation: int,
        result: projection.Projection,
        on_success: Callable[[projection.Projection], None],
    ) -> None:
        if generation != self._job_generation:
            return
        self._close_progress()
        self.warning_label.remove_css_class("negative")
        on_success(result)

    def _projection_failed(self, generation: int, exc: BaseException) -> None:
        if generation != self._job_generation:
            return
        self._close_progress()
        if isinstance(exc, OperationCancelled):
            self._projection_dirty = True
            self._show_projection_notes(["Projection cancelled."])
            return
        LOG.error("projection failed", exc_info=(type(exc), exc, exc.__traceback__))
        self._result = None
        self.enable_commands(explain_month=False)
        self.chart.set_model(None)
        self.balances_chart.set_model(None)
        self._show_projection_notes([f"The projection could not be calculated: {exc}"])
        self.warning_label.add_css_class("negative")

    def _cancel_projection(self, invalidate: bool = False, wait: bool = False) -> None:
        job = self._job
        if job is not None and job.active:
            job.cancel()
        if invalidate:
            self._job_generation += 1
        self._close_progress()
        if wait and job is not None:
            job.wait()

    def _open_progress(self) -> None:
        """Create and paint the projection calculation popup."""
        root = self.get_root()
        window = BoundedWindow(title="Calculating projection…", modal=True)
        if isinstance(root, Gtk.Window):
            window.set_transient_for(root)
            window.set_destroy_with_parent(True)
        window.set_default_size(440, -1)
        window.set_resizable(False)

        box = window.frame("plan")
        label = Gtk.Label(label="Preparing projection…", xalign=0)
        label.set_wrap(True)
        box.append(label)
        bar = Gtk.ProgressBar(show_text=True)
        bar.set_text("0%")
        box.append(bar)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self._cancel_projection())
        window.actions(box, dismiss=cancel)
        window.present()
        self._progress_window = window
        self._progress_bar = bar
        self._progress_label = label

    def _close_progress(self) -> None:
        if self._progress_window is not None:
            self._progress_window.close()
        self._progress_window = None
        self._progress_bar = None
        self._progress_label = None

    def wait_for_background(self, timeout: float = 10.0) -> bool:
        """Wait for the current calculation; deterministic support for GUI tests."""
        return self._job is None or self._job.wait(timeout)

    def _account_names(self, result: projection.Projection) -> dict[str, str]:
        if self.db is None:
            return {}
        names = {
            record.account.handle: record.full_name for record in book_server(self.db).accounts()
        }
        projected = {
            handle
            for row in result.rows
            for handle in (*row.ledger.closing_holdings, *row.ledger.closing_liabilities)
        }
        return {handle: names.get(handle, handle) for handle in projected}

    def _currency_label(self) -> str:
        if self.db is None:
            return ""
        return book_server(self.db).reporting_currency()

    def _render(self, result: projection.Projection) -> None:
        self._result = result
        self.enable_commands(explain_month=bool(result.rows))
        self.chart.set_model(projection_chart(result, self._comparison, self._currency_label()))
        self.balances_chart.set_model(
            projection_balances_chart(result, self._account_names(result), self._currency_label())
            if result.rows
            else None
        )

        shortfall = result.first_shortfall()
        # A projection that leaves out an unconverted balance or event is a
        # labelled subtotal, and a comparison is only as complete as both (#236).
        coverage = combine(
            result.completeness,
            *(() if self._comparison is None else (self._comparison.completeness,)),
        )
        partial = "" if coverage.complete else " (partial)"
        cards = [
            ("Ending net worth", result.ending_net_worth.format(parens_negative=True) + partial),
            ("Ending cash", result.ending_cash.format(parens_negative=True) + partial),
            ("Lowest cash", result.minimum_cash.format(parens_negative=True) + partial),
            ("Total growth", result.total("investment_growth").format()),
            *(
                [("Depreciation", lost.format(parens_negative=True))]
                if (lost := result.total("depreciation"))
                else []
            ),
            *(
                [("Unfunded at the end", (-owed).format(parens_negative=True))]
                if result.rows and (owed := result.rows[-1].unfunded)
                else []
            ),
            (result.runs_out_label, shortfall.label if shortfall else "Never"),
        ]
        self._render_summary(cards, alarm=shortfall is not None)
        first_partial = next(
            (
                row.label
                for index, row in enumerate(result.rows)
                if not result.month_completeness(index).complete
            ),
            None,
        )
        coverage_notes = (
            []
            if coverage.complete
            else [
                f"{coverage.label}, from {first_partial or 'the first month'}: "
                + "; ".join(coverage.detail())
            ]
        )
        comparison_notes = (
            []
            if self._comparison is None
            else [
                runway_comparison_text(
                    result.scenario.name,
                    result.runway(),
                    self._comparison.scenario.name,
                    self._comparison.runway(),
                )
            ]
        )
        self._show_projection_notes(
            [*coverage_notes, *projection_notes(result), *comparison_notes, *result.warnings],
            bullets=True,
        )

    def _show_projection_notes(self, notes: list[str], *, bullets: bool = False) -> None:
        """Render readable notes without letting them dictate the window height."""
        visible = [note.strip() for note in notes if note.strip()]
        text = "\n\n".join(f"• {note}" if bullets else note for note in visible)
        self.warning_label.set_text(text)
        self.warning_scroller.set_visible(bool(text))

    def printable_report(self):
        """The current projection calculation and visible comparison, laid out."""
        if self._result is None:
            return None
        from ...plugins.export.report_layout import projection_layout

        return projection_layout(
            self._result,
            comparison=self._comparison,
            book_name=self.book_name(),
            currency=self._currency_label(),
            names=self._account_names(self._result),
        )

    def printable_html(self) -> str | None:
        """The same report as a web page, for printing from a browser."""
        from ...plugins.export.html_report import render_html

        document = self.printable_report()
        return render_html(document) if document is not None else None

    def _render_summary(self, cards, alarm: bool) -> None:
        child = self.summary.get_first_child()
        while child is not None:
            self.summary.remove(child)
            child = self.summary.get_first_child()
        for index, (label, value) in enumerate(cards):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.add_css_class("card")
            caption = Gtk.Label(label=label, xalign=0)
            caption.add_css_class("summary-label")
            amount = Gtk.Label(label=value, xalign=0)
            amount.add_css_class("summary-value")
            amount.add_css_class("numeric")
            if value.startswith(("(", "-")) or (alarm and index == len(cards) - 1):
                amount.add_css_class("negative")
            box.append(caption)
            box.append(amount)
            self.summary.append(box)

    # ----------------------------------------------------------------- actions

    def _on_input_changed(self, *_args) -> None:
        if not self._updating:
            self._set_pending(True)

    def _set_pending(self, pending: bool) -> None:
        self._pending = pending
        self.apply_button.set_sensitive(pending)
        self._refuse("")

    def _refuse(self, problem: str) -> None:
        """Say by Apply why the controls cannot be used, or clear it."""
        self.apply_note.set_text(problem)
        self.apply_note.set_visible(bool(problem))

    def _on_apply_clicked(self, *_args) -> None:
        if self._pending and self._apply():
            self.recompute()

    def _apply(self) -> bool:
        """Take what the controls show as the scenario; False when they cannot be used."""
        try:
            applied = self._collect()
        except ValueError as problem:
            self._refuse(str(problem))
            return False
        self._set_pending(False)
        if self._scenario_handle is not None:
            self.scenario = applied
            return True
        # Plan and every scenario tab share this Base scenario.
        self.scenario.years = applied.years
        self.scenario.assumptions = applied.assumptions
        if self.db is not None:
            persist_baseline_assumptions(self.manager, self.db)
            for saved in self._scenarios:
                saved.attach_base_assumptions(self.scenario.assumptions)
        notify_planning_scenario_changed(self.manager, source=self)
        return True

    def _on_scenario_chosen(self, picker, _param) -> None:
        if self._updating or self.db is None:
            return
        index = picker.get_selected()
        chosen = self._scenarios[index - 1] if index > 0 else None
        if chosen is not None:
            try:
                chosen = book_server(self.db).find_scenario(chosen.handle)
            except ApiError:
                self.schedule_refresh()
                return
        self._scenario_handle = chosen.handle if chosen is not None else None
        self._set_pending(False)
        if not self.pinned:
            select_scenario(self.manager, self._scenario_handle, source=self)
        self.scenario = chosen.clone() if chosen is not None else self._baseline
        self._set_scenario_name(chosen.name if chosen is not None else "Base scenario")
        self._updating = True
        try:
            self._load_scenario_controls()
            self._show_save_note(chosen is not None)
        finally:
            self._updating = False
        self.recompute()

    def _show_save_note(self, saved: bool) -> None:
        self._enable_scenario_events()
        self.save_note.set_text(
            "Save Scenario keeps these assumptions in this scenario."
            if saved
            else "Save Scenario keeps these assumptions as a new scenario."
        )

    def _on_explain_clicked(self, _button) -> None:
        if self.db is None or self._result is None:
            return
        from ..dialogs.projection_detail_dialog import ProjectionDetailDialog

        ProjectionDetailDialog(self.get_root(), book_server(self.db), self._result).present()

    def _on_compare_clicked(self, _button) -> None:
        if self.db is None or not getattr(self, "_scenarios", []):
            return
        names = [s.name for s in self._scenarios]
        picker = bounded_dropdown(["None", *names])
        dialog = BoundedWindow(title="Compare with", transient_for=self.get_root())
        box = dialog.frame("plan")
        box.append(Gtk.Label(label="Overlay another scenario's net worth"))
        box.append(picker)
        apply_button = Gtk.Button(label="Apply")

        def on_apply(_b) -> None:
            index = picker.get_selected()
            dialog.close()
            if index == 0:
                self._comparison = None
                self.recompute()
                return

            def comparison_ready(result: projection.Projection) -> None:
                self._comparison = result
                self.recompute()

            self._calculate(self._scenarios[index - 1], comparison_ready)

        apply_button.connect("clicked", on_apply)
        dialog.actions(box, dismiss="Cancel", primary=apply_button)
        dialog.present()

    # New Scenario, Manage Scenarios, and the scenario events (ScenarioEvents), as
    # in the Plan; they act on the scenario shown, a scenario tab's own included.
    def _selected_scenario(self) -> Scenario | None:
        if self._scenario_handle is None:
            return None
        return next(
            (
                item
                for item in getattr(self, "_scenarios", [])
                if item.handle == self._scenario_handle
            ),
            None,
        )

    def _new_scenario_range(self) -> tuple[date | None, int]:
        return date.today().replace(day=1), int(self.years_spin.get_value())

    def _say_scenario_needed(self, text: str) -> None:
        self.save_note.set_text(text)

    def _on_save_clicked(self, _button) -> None:
        if self.db is None:
            return
        if self._scenario_handle is not None:
            # Saving keeps what the controls show, so it applies them first.
            if self._pending:
                if not self._apply():
                    return
                self.recompute()
            try:
                book_server(self.db).save_scenario_assumptions(
                    SaveScenarioAssumptions(self.scenario, existing_handle=self._scenario_handle)
                )
            except ApiError:
                # The controls constrain the values; a vanished scenario refreshes.
                pass
            return

        from ..dialogs.scenario_dialog import SaveScenarioDialog

        # The new scenario follows Base except where the controls differ from it, so
        # changes can be kept as a scenario without applying them to Base.
        draft = Scenario.derived_from_base(
            self.scenario.effective_assumptions(), start=self.scenario.start
        )
        try:
            self._write_controls(draft)
        except ValueError as problem:
            self._refuse(str(problem))
            return
        draft.name = ""
        SaveScenarioDialog(self.get_root(), self.db, draft).present()

    def _on_export_clicked(self, _button) -> None:
        if self.db is None:
            return
        dialog = Gtk.FileDialog(title="Export projection", initial_name="projection.csv")

        def on_saved(file_dialog, result) -> None:
            try:
                file = file_dialog.save_finish(result)
            except GLib.Error:
                return
            from ...plugins.export.csv_export import export_projection

            def export(calculated: projection.Projection) -> None:
                export_projection(calculated, file.get_path())

            self._calculate(self.scenario, export)

        dialog.save(self.get_root(), None, on_saved)
