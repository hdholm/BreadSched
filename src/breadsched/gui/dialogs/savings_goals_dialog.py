"""Add, fund, close, and review savings goals through the book server.

A goal sets aside a prorated share of each income received until its target
date, like a pending bill; extra money can be allocated at any time. The goal
never creates transactions. Every write is one undo step, and a rejected save
leaves the stored goal unchanged.
"""

from __future__ import annotations

from datetime import date
from functools import partial

from ...api import ApiError
from ...api.local import book_server
from ...gen.engine.savings_goals import goals_chart
from ...gen.lib.money import Money
from ...gen.lib.savings_goal import SavingsGoal, goal_key
from ...gen.services.savings_goals import (
    AllocateToGoal,
    SaveSavingsGoal,
    SavingsGoalReport,
    SetGoalOverride,
)
from ...gen.utils.amount_input import parse_user_amount
from ...presentation import goal_override_text, goal_status_text
from ..gi_setup import Gio, GLib, Gtk
from ..remote_book import OpenBook
from ..widgets.bounded import BoundedWindow, action_row, scroll_body
from ..widgets.cells import clear_children, show_status
from ..widgets.choice import bounded_dropdown
from ..widgets.confirm import delete_button
from ..widgets.date_entry import (
    attach_date_keys,
    date_examples,
    date_hint,
    parse_date_text,
    shown_date,
    shown_text,
)
from ..widgets.model_chart import ModelChartView
from .match_dialog import OccurrenceMatchWindow

__all__ = ["SavingsGoalsDialog"]


class SavingsGoalsDialog(BoundedWindow):
    """Goal list with each goal's progress, above the goal editor."""

    def __init__(self, parent: Gtk.Window | None, db: OpenBook, today: date | None = None) -> None:
        super().__init__(title="Savings Goals", transient_for=parent)
        self.set_destroy_with_parent(True)
        self.set_default_size(900, 640)
        self.db = db
        self.today = today or date.today()
        #: The goal being edited, or ``None`` when the form adds a new one.
        self.editing: str | None = None
        self.report: SavingsGoalReport | None = None

        box = self.frame("goals")
        box.append(
            Gtk.Label(
                label=(
                    "From its start date, each income received sets aside a share of what a "
                    "goal still needs, so the whole target is set aside by its target date. "
                    "Extra money you add to a goal's jar is set aside in full. What the jar "
                    "holds is kept out of the Dashboard's Free to spend, as a bill's jar is; "
                    "nothing is spent on the "
                    "target date. Match a payment to the goal to spend from its jar, and close "
                    "the goal to release what is left."
                ),
                xalign=0,
                wrap=True,
            )
        )
        self.show_closed = Gtk.CheckButton(label="Show closed goals")
        self.show_closed.connect("toggled", lambda _b: self.refresh())
        box.append(self.show_closed)
        scroller = Gtk.ScrolledWindow(min_content_height=140, vexpand=True)
        self.goal_rows = Gtk.Grid(column_spacing=14, row_spacing=4)
        scroller.set_child(self.goal_rows)
        box.append(scroller)
        self.totals = Gtk.Label(xalign=0, wrap=True)
        box.append(self.totals)
        # Each open goal's set-aside against its target; the table above has the values.
        self.chart = ModelChartView(height=200)
        box.append(self.chart)

        box.append(Gtk.Label(label="Goal", xalign=0, css_classes=["heading"]))
        form = Gtk.Grid(column_spacing=10, row_spacing=6)
        self.name_entry = Gtk.Entry(hexpand=True, placeholder_text="New roof")
        self.account_picker = bounded_dropdown()
        self.target_entry = Gtk.Entry(placeholder_text="12000.00")
        self.start_entry = attach_date_keys(Gtk.Entry(placeholder_text=date_hint()))
        self.target_date_entry = attach_date_keys(Gtk.Entry(placeholder_text=date_hint()))
        # What the money is for; index 0 is "not said".
        self.for_picker = bounded_dropdown()
        self.for_picker.set_tooltip_text(
            "The expense or asset the money will be spent on: a payment there suggests "
            "this goal in Match to Plan"
        )
        self.description_entry = Gtk.Entry(placeholder_text="Optional")
        for row, (label, widget) in enumerate(
            (
                ("Name", self.name_entry),
                ("Held in", self.account_picker),
                ("Target amount", self.target_entry),
                ("Start saving", self.start_entry),
                ("Target date", self.target_date_entry),
                ("For", self.for_picker),
                ("Description", self.description_entry),
            )
        ):
            form.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
            form.attach(widget, 1, row, 1, 1)
        self.save_button = Gtk.Button(label="Add goal")
        self.save_button.connect("clicked", lambda _b: self.save())
        new_button = Gtk.Button(label="New goal")
        new_button.connect("clicked", lambda _b: self.edit(None))
        # The form's own row; the window's last row only closes.
        form.attach(action_row(extra=(new_button,), primary=self.save_button), 1, 7, 1, 1)
        box.append(form)

        allocate = Gtk.Box(spacing=8)
        allocate.append(Gtk.Label(label="Add extra money"))
        self.allocate_amount = Gtk.Entry(placeholder_text="Amount")
        self.allocate_date = attach_date_keys(Gtk.Entry(text=shown_date(self.today)))
        self.allocate_memo = Gtk.Entry(placeholder_text="Memo", hexpand=True)
        self.allocate_button = Gtk.Button(label="Add to jar")
        self.allocate_button.connect("clicked", lambda _b: self.allocate())
        for widget in (
            self.allocate_amount,
            self.allocate_date,
            self.allocate_memo,
            self.allocate_button,
        ):
            allocate.append(widget)
        box.append(allocate)

        # Goals apply to every scenario unless one changes them here.
        override = Gtk.Box(spacing=8)
        override.append(Gtk.Label(label="In scenario"))
        self.scenario_picker = bounded_dropdown()
        self.override_target = Gtk.Entry(placeholder_text="Target amount", width_chars=12)
        self.override_date = attach_date_keys(
            Gtk.Entry(placeholder_text="Target date", width_chars=12)
        )
        self.override_excluded = Gtk.CheckButton(label="Leave out")
        # Model the purchase in that scenario: the target is spent on this date.
        self.purchase_on = attach_date_keys(Gtk.Entry(placeholder_text="Buy on", width_chars=12))
        self.purchase_on.set_tooltip_text(
            "In this scenario, spend the target on this date (on or after the target date)"
        )
        self.purchase_picker = bounded_dropdown()
        self.override_button = Gtk.Button(label="Apply to scenario")
        self.override_button.set_tooltip_text(
            "Leave every field empty and Leave out unchecked to follow the goal unchanged"
        )
        self.override_button.connect("clicked", lambda _b: self.apply_override())
        for widget in (
            self.scenario_picker,
            self.override_target,
            self.override_date,
            self.override_excluded,
            self.override_button,
        ):
            override.append(widget)
        box.append(override)
        purchase = Gtk.Box(spacing=8)
        purchase.append(Gtk.Label(label="Purchase in that scenario"))
        purchase.append(self.purchase_on)
        purchase.append(self.purchase_picker)
        box.append(purchase)

        self.status = Gtk.Label(xalign=0, wrap=True, selectable=True)
        box.append(self.status)
        self.actions(box)
        # The list and three forms outgrow a laptop screen; the buttons stay put.
        scroll_body(self)
        self._accounts: list[str] = []
        self._scenarios: list[str] = []
        #: Accounts a purchase can go to; index 0 of the picker is "no purchase".
        self._purchase_accounts: list[str] = []
        self._load_accounts()
        self.edit(None)
        self.refresh()

    # ------------------------------------------------------------------ views

    def _load_accounts(self) -> None:
        view = book_server(self.db).savings_goals(self.today)
        choices = view.accounts
        self._accounts = [choice.handle for choice in choices]
        self.account_picker.set_model(Gtk.StringList.new([choice.name for choice in choices]))
        scenarios = view.scenarios
        self._scenarios = [scenario.handle for scenario in scenarios]
        self.scenario_picker.set_model(
            Gtk.StringList.new([scenario.name for scenario in scenarios])
        )
        purchases = view.purchase_accounts
        self._purchase_accounts = [choice.handle for choice in purchases]
        self.purchase_picker.set_model(
            Gtk.StringList.new(["No purchase", *(f"Buy into {item.name}" for item in purchases)])
        )
        self.for_picker.set_model(
            Gtk.StringList.new(["Not said", *(item.name for item in purchases)])
        )

    def refresh(self) -> None:
        """Reload every goal's progress on today's date."""
        view = book_server(self.db).savings_goals(
            self.today, include_closed=self.show_closed.get_active()
        )
        self.report = report = view.report
        clear_children(self.goal_rows)
        headings = (
            "Goal",
            "Held in",
            "Target date",
            "Target",
            "In the jar",
            "Spent",
            "Still to save",
            "Needed a month",
            "Status",
            "Scenario changes",
        )
        for column, heading in enumerate(headings):
            label = Gtk.Label(label=heading, xalign=1 if 3 <= column <= 7 else 0)
            label.add_css_class("dim")
            self.goal_rows.attach(label, column, 0, 1, 1)
        goals = report.goals if report is not None else ()
        if not goals:
            self.goal_rows.attach(Gtk.Label(label="No savings goals yet.", xalign=0), 0, 1, 10, 1)
        for row, item in enumerate(goals, start=1):
            cells = (
                (item.goal.name, False),
                (item.account_name, False),
                (shown_date(item.goal.target_date), False),
                (item.target.format(), True),
                (item.set_aside.format(), True),
                (item.spent.format(), True),
                (item.remaining.format(), True),
                (item.monthly.format() if item.monthly is not None else "—", True),
                (shown_text(goal_status_text(item)), False),
                (
                    "\n".join(
                        shown_text(goal_override_text(line.scenario_name, line.override))
                        for line in view.overrides.get(item.goal.handle, ())
                    )
                    or "—",
                    False,
                ),
            )
            for column, (text, numeric) in enumerate(cells):
                label = Gtk.Label(label=text, xalign=1 if numeric else 0, selectable=True)
                if numeric:
                    label.add_css_class("numeric")
                self.goal_rows.attach(label, column, row, 1, 1)
            handle = item.goal.handle
            edit = Gtk.Button(label="Edit")
            edit.connect("clicked", lambda _b, h=handle: self.edit(h))
            closed = item.goal.closed_on is not None
            toggle = Gtk.Button(label="Reopen" if closed else "Close")
            toggle.connect("clicked", lambda _b, h=handle, c=closed: self.toggle_closed(h, c))
            payments = Gtk.Button(label="Payments…")
            payments.set_tooltip_text("Match the payments that spent this goal's money")
            payments.connect("clicked", lambda _b, h=handle: self.match_payments(h))
            matched = (
                f", leaving the {item.payments} matched to it to match again"
                if item.payments
                else ""
            )
            delete = delete_button(
                f"the savings goal {item.goal.name}{matched}",
                partial(self.delete, handle),
            )
            for offset, button in enumerate((edit, toggle, payments, delete)):
                self.goal_rows.attach(button, 10 + offset, row, 1, 1)
        model = goals_chart(goals, view.currency)
        self.chart.set_model(model)
        self.chart.set_visible(not model.empty)
        if report is not None and goals:
            text = f"In goal jars: {report.set_aside.format()}"
            if report.held != report.set_aside:
                text += f"; held from spendable cash: {report.held.format()}"
            self.totals.set_text(text)
        else:
            self.totals.set_text("")

    def edit(self, handle: str | None) -> None:
        """Load a goal into the form, or clear it to add a new one."""
        goal = self._stored(handle) if handle is not None else None
        self.editing = goal.handle if goal is not None else None
        self.name_entry.set_text(goal.name if goal is not None else "")
        if goal is not None and goal.account in self._accounts:
            self.account_picker.set_selected(self._accounts.index(goal.account))
        self.target_entry.set_text(str(goal.target_amount.to_decimal()) if goal else "")
        self.start_entry.set_text(shown_date(goal.start_date if goal else self.today))
        self.target_date_entry.set_text(shown_date(goal.target_date) if goal else "")
        self.description_entry.set_text(goal.description if goal is not None else "")
        meant = goal.purchase_account if goal is not None else None
        self.for_picker.set_selected(
            self._purchase_accounts.index(meant) + 1 if meant in self._purchase_accounts else 0
        )
        self.save_button.set_label("Save changes" if goal is not None else "Add goal")
        self.allocate_button.set_sensitive(goal is not None)
        self.override_button.set_sensitive(goal is not None and bool(self._scenarios))

    def _stored(self, handle: str) -> SavingsGoal | None:
        try:
            return book_server(self.db).find_savings_goal(handle)
        except ApiError:
            return None

    # ----------------------------------------------------------------- writes

    def _date(self, entry: Gtk.Entry, label: str) -> date:
        try:
            return parse_date_text(entry.get_text().strip())
        except ValueError:
            raise ValueError(f"Enter the {label}, such as {date_examples()}.") from None

    def _money(self, entry: Gtk.Entry, label: str) -> Money:
        try:
            return Money(parse_user_amount(entry.get_text().strip()))
        except (ValueError, ArithmeticError):
            raise ValueError(f"Enter a valid {label}.") from None

    def save(self) -> SavingsGoal | None:
        """Add or update the goal in the form; None when refused."""
        if not self._accounts:
            self._message("Add an asset account to hold the goal's money first.", True)
            return None
        picked = self.for_picker.get_selected()
        try:
            request = SaveSavingsGoal(
                name=self.name_entry.get_text(),
                account=self._accounts[self.account_picker.get_selected()],
                target_amount=self._money(self.target_entry, "target amount"),
                start_date=self._date(self.start_entry, "start date"),
                target_date=self._date(self.target_date_entry, "target date"),
                description=self.description_entry.get_text(),
                handle=self.editing,
                purchase_account=(
                    self._purchase_accounts[picked - 1]
                    if 0 < picked <= len(self._purchase_accounts)
                    else None
                ),
            )
        except ValueError as exc:
            self._message(str(exc), True)
            return None
        try:
            goal = book_server(self.db).save_savings_goal(request)
        except ApiError as error:
            self._message(str(error), True)
            return None
        self.edit(goal.handle)
        self.refresh()
        self._message(f"Saved {goal.name}.", False)
        return goal

    def allocate(self) -> SavingsGoal | None:
        """Set extra money aside for the goal being edited."""
        if self.editing is None:
            self._message("Choose a goal to add money to.", True)
            return None
        try:
            request = AllocateToGoal(
                self.editing,
                self._money(self.allocate_amount, "amount to add"),
                self._date(self.allocate_date, "allocation date"),
                self.allocate_memo.get_text().strip(),
            )
        except ValueError as exc:
            self._message(str(exc), True)
            return None
        try:
            goal = book_server(self.db).allocate_to_goal(request)
        except ApiError as error:
            self._message(str(error), True)
            return None
        self.allocate_amount.set_text("")
        self.allocate_memo.set_text("")
        self.refresh()
        self._message(f"Added {request.amount.format()} to the {goal.name} jar.", False)
        return goal

    def apply_override(self) -> bool:
        """Change the goal being edited in the chosen scenario, or clear the change."""
        if self.editing is None or not self._scenarios:
            self._message("Choose a goal, and save a scenario first.", True)
            return False
        target_text = self.override_target.get_text().strip()
        date_text = self.override_date.get_text().strip()
        bought_text = self.purchase_on.get_text().strip()
        try:
            target = self._money(self.override_target, "target amount") if target_text else None
            when = self._date(self.override_date, "target date") if date_text else None
            bought = self._date(self.purchase_on, "purchase date") if bought_text else None
        except ValueError as exc:
            self._message(str(exc), True)
            return False
        scenario = self._scenarios[self.scenario_picker.get_selected()]
        picked = self.purchase_picker.get_selected()
        into = (
            self._purchase_accounts[picked - 1]
            if 0 < picked <= len(self._purchase_accounts)
            else None
        )
        try:
            changed = book_server(self.db).set_goal_override(
                SetGoalOverride(
                    scenario,
                    self.editing,
                    target,
                    when,
                    self.override_excluded.get_active(),
                    purchase_on=bought,
                    purchase_account=into,
                ),
            )
        except ApiError as error:
            self._message(str(error), True)
            return False
        override = changed.effective_goal_overrides.get(self.editing)
        self.refresh()
        self._message(
            shown_text(goal_override_text(changed.name, override))
            if override is not None
            else f"{changed.name} follows the goal unchanged.",
            False,
        )
        return True

    def toggle_closed(self, handle: str, closed: bool) -> SavingsGoal | None:
        book = book_server(self.db)
        try:
            goal = (
                book.reopen_savings_goal(handle)
                if closed
                else book.close_savings_goal(handle, self.today)
            )
        except ApiError as error:
            self._message(str(error), True)
            return None
        self.refresh()
        verb = "Reopened" if closed else "Closed"
        self._message(f"{verb} {goal.name}.", False)
        return goal

    def match_payments(self, handle: str) -> OccurrenceMatchWindow:
        """Open the Match window on what was, or could be, spent from the goal."""
        before = self._status_of(handle)
        window = OccurrenceMatchWindow(self, self.db, goal_key(handle))

        def closing(_window: Gtk.Window) -> bool:
            self.after_matching(handle, before)
            return False

        window.connect("close-request", closing)
        window.present()
        return window

    def _status_of(self, handle: str) -> str | None:
        goals = self.report.goals if self.report is not None else ()
        return next((item.status for item in goals if item.goal.handle == handle), None)

    def after_matching(self, handle: str, before: str | None) -> Gtk.AlertDialog | None:
        """Show what was matched, and offer to close a goal whose target it used up.

        A goal is never closed by itself: another bill may be coming.
        """
        self.refresh()
        if before == "spent" or self._status_of(handle) != "spent":
            return None
        goal = self._stored(handle)
        alert = Gtk.AlertDialog(
            message=f"Close {goal.name if goal else 'the goal'}?",
            detail="All of its target is spent. Keep it open if another bill is coming.",
            buttons=["Keep open", "Close goal"],
            cancel_button=0,
            default_button=0,
        )

        def chosen(dialog: Gtk.AlertDialog, result: Gio.AsyncResult) -> None:
            try:
                picked = dialog.choose_finish(result)
            except GLib.Error:
                return
            if picked == 1:
                self.toggle_closed(handle, closed=False)

        if self.get_mapped():
            alert.choose(self, None, chosen)
        return alert

    def delete(self, handle: str) -> bool:
        goal = self._stored(handle)
        try:
            book_server(self.db).delete_savings_goal(handle)
        except ApiError as error:
            self._message(str(error), True)
            return False
        if self.editing == handle:
            self.edit(None)
        self.refresh()
        name = goal.name if goal is not None else "the goal"
        self._message(f"Deleted {name}. Edit → Undo restores it.", False)
        return True

    def _message(self, text: str, error: bool = False) -> None:
        show_status(self.status, text, error)
