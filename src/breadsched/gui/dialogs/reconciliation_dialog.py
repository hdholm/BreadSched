"""Reconcile one account against a dated statement balance.

The window follows GnuCash's reconcile window (#362): before a statement starts
it shows the account's reconciled balance on the statement date, to compare with
the statement's previous balance, and adds a missing charge such as interest in
one step. A started statement lists Funds In and Funds Out side by side, each with
its checked total, under a running reconciled balance and difference. Several
rows can be selected and checked or unchecked together, from the buttons or the
rows' right-click menu (which also edits one row's transaction in its register),
and an entry dated after the statement is listed below a heading, shaded, in case
its date is wrong. The start page's charge-and-credit lines are added and removed
with + and −, where − also stops offering a line for that account on the next
statement (#505), and an amount typed but not added is asked about before starting.

The window is not modal, nor kept above the main window, and there is one per
account: while it is open the rest of the application can still be used and brought
in front of it, for example to enter a missed scheduled
transaction, and the lists follow every change to the book. Each check is saved
with the open statement at once, so **Postpone** simply closes the window and the
statement resumes when it is reopened; **Abandon** cancels the statement, which
never changed a ledger split.
"""

from __future__ import annotations

import weakref
from collections.abc import Callable
from datetime import date

from ...api import ApiError
from ...api.local import book_server
from ...gen.engine import reconciliation
from ...gen.lib import Account, AccountType, Money, ReconciliationStatus
from ...gen.services import (
    AddStatementEntry,
    CardPaymentOffer,
    ForgetStatementLine,
    PaidCardStatement,
    PayCardStatement,
    SaveTransaction,
    StartReconciliation,
    UpdateReconciliation,
)
from ...gen.utils.amount_input import parse_user_amount
from ...presentation import claim_link_notice, reimbursement_notice
from .. import hidden_accounts
from ..gi_setup import Gdk, Gio, GLib, Gtk, Pango
from ..remote_book import OpenBook
from ..views._base import attach_menu
from ..widgets.bounded import BoundedWindow, action_row, fill_action_row
from ..widgets.choice import bounded_dropdown
from ..widgets.date_entry import attach_date_keys, parse_date_text, shown_date

__all__ = ["ReconciliationDialog"]

#: The open window for each book and account, so Reconcile brings it forward.
_OPEN: weakref.WeakValueDictionary[tuple[int, str], ReconciliationDialog] = (
    weakref.WeakValueDictionary()
)

ABANDON = 1


def _candidate_key(candidate: reconciliation.ReconciliationCandidate) -> tuple:
    """What a row shows, apart from its check: unchanged keys keep the lists."""
    return (
        candidate.split,
        candidate.post_date,
        candidate.num,
        candidate.description,
        candidate.amount,
        candidate.after_statement,
        candidate.funds_in,
    )


#: The sort buttons above each list, and what each orders by (#377).
_SORT_LABELS = {
    "checked": "✓",
    "date": "Date",
    "num": "Num",
    "description": "Description",
    "amount": "Amount",
}


class _Column:
    """One side of the statement: its heading, sort buttons, rows, and checked total."""

    def __init__(self, title: str, on_sort) -> None:
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        heading = Gtk.Label(label=title, xalign=0)
        heading.add_css_class("heading")
        self.box.append(heading)
        #: The list's order; choosing the same button again reverses it.
        self.sort = "date"
        self.descending = False
        self._on_sort = on_sort
        self.sort_buttons: dict[str, Gtk.Button] = {}
        sorts = Gtk.Box(spacing=2)
        sorts.append(Gtk.Label(label="Sort:", xalign=0))
        for key in reconciliation.CANDIDATE_SORTS:
            button = Gtk.Button(label=_SORT_LABELS[key])
            button.set_has_frame(False)
            button.set_tooltip_text(
                "Checked first"
                if key == "checked"
                else "Order by number"
                if key == "num"
                else f"Order by {_SORT_LABELS[key].lower()}"
            )
            button.connect("clicked", lambda _b, k=key: self.sort_by(k))
            self.sort_buttons[key] = button
            sorts.append(button)
        self.box.append(sorts)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE)
        self.list.set_activate_on_single_click(False)
        self.list.add_css_class("boxed-list")
        scroller = Gtk.ScrolledWindow(child=self.list, vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(160)
        self.box.append(scroller)
        self.total = Gtk.Label(xalign=1)
        self.total.add_css_class("numeric")
        self.box.append(self.total)
        #: Each row's split handle; the heading of later entries has none.
        self.splits: dict[Gtk.ListBoxRow, str] = {}

    def selected_splits(self) -> list[str]:
        return [self.splits[row] for row in self.list.get_selected_rows() if row in self.splits]

    def sort_by(self, key: str) -> None:
        """Order the list by ``key``; the current key again reverses the order."""
        self.descending = not self.descending if key == self.sort else False
        self.sort = key
        self._show_sort()
        self._on_sort()

    def _show_sort(self) -> None:
        for key, button in self.sort_buttons.items():
            arrow = (" ▼" if self.descending else " ▲") if key == self.sort else ""
            button.set_label(_SORT_LABELS[key] + arrow)


class StatementLineRow:
    """One quick-add line: description, account, amount, and Add…, which opens the
    transaction editor on them.

    ``remembered`` is the (description, other account) the book offers this line
    as (#403), or None for a line to type into. The section's minus button stops
    the book offering a line for its account (#492), and for each account an entry
    added from it used (#505).
    """

    def __init__(
        self,
        names: list[str],
        description: str,
        selected: int | None,
        remembered: tuple[str, str] | None = None,
    ) -> None:
        self.remembered = remembered
        #: Added for this statement: a remembered line is offered once.
        self.added = False
        #: The other account of each entry added from this line (#505).
        self.added_accounts: list[str] = []
        #: The list row that holds the line on the start page.
        self.holder: Gtk.ListBoxRow | None = None
        self.box = Gtk.Box(spacing=8)
        self.description = Gtk.Entry(text=description, hexpand=True)
        self.description.set_width_chars(12)
        self.account = bounded_dropdown(names or ["(none)"])
        self.account.set_hexpand(True)
        if selected is not None:
            self.account.set_selected(selected)
        self.amount = Gtk.Entry(placeholder_text="0.00", xalign=1)
        self.amount.set_width_chars(10)
        self.amount.set_tooltip_text(
            "Positive raises the balance, as interest charged on a card or earned on savings"
        )
        self.add = Gtk.Button(label="Add…")
        self.add.set_tooltip_text(
            "Open the entry in the transaction editor, dated on the statement; "
            "change the date or the splits there"
        )
        for widget in (self.description, self.account, self.amount, self.add):
            self.box.append(widget)

    def done(self) -> None:
        self.added = True
        for widget in (self.description, self.account, self.amount):
            widget.set_sensitive(False)
        self.add.set_label("Added")
        self.add.set_sensitive(False)

    def unadded_amount(self) -> str:
        """The amount typed on a line not yet added, or ""."""
        return "" if self.added else self.amount.get_text().strip()


class ReconciliationDialog(BoundedWindow):
    """Thin GTK presentation over the book server's reconciliation workflow."""

    @classmethod
    def present_for(
        cls, parent: Gtk.Window | None, db: OpenBook, account: Account
    ) -> ReconciliationDialog:
        """Show the account's reconcile window, opening one only if none is open."""
        existing = _OPEN.get((id(db), account.handle))
        if existing is not None and existing.db is db:
            existing.present()
            return existing
        dialog = cls(parent, db, account)
        dialog.present()
        return dialog

    def __init__(self, parent: Gtk.Window | None, db: OpenBook, account: Account) -> None:
        # Not transient for the main window: a transient window is kept above its
        # parent, and the main window must be able to come in front of this one
        # while a statement is worked through. It still belongs to the application
        # and closes with the window that opened it.
        super().__init__(
            title=f"Reconcile {book_server(db).account(account.handle).full_name}", modal=False
        )
        self.opener = parent
        # A window group of its own: a dialog opened over this window (editing a
        # transaction, adding a statement entry) is modal to this window only, so
        # the main window stays usable even when it covers this one and the dialog
        # with it (#397).
        self.window_group = Gtk.WindowGroup()
        self.window_group.add_window(self)
        if parent is not None:
            application = parent.get_application()
            if application is not None:
                self.set_application(application)
            self._opener_handler: int | None = parent.connect(
                "close-request", lambda *_: self.close() or False
            )
        else:
            self._opener_handler = None
        self.db = db
        self.book = book_server(db)
        self.account = account
        self.set_default_size(900, 640)
        _OPEN[(id(db), account.handle)] = self

        outer = self.frame("reconcile")
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, vexpand=True)
        outer.append(self.body)
        #: The window's action row; each page fills it in the one order.
        self.footer = action_row()
        outer.append(self.footer)

        #: The open statement shown, or None on the start page.
        self.session: str | None = None
        #: True while a finished statement's payment is offered in place of the
        #: start page, until the window closes or the statement is reopened (#518).
        self._offering = False
        self._keys: tuple = ()
        self._checks: dict[str, Gtk.CheckButton] = {}
        self._updating = False
        #: True while a click or a rebuild sets the selection in both lists.
        self._extending = False
        #: The list and row a Shift-click extends from, and the row clicked last.
        self._anchor: tuple[_Column, Gtk.ListBoxRow] | None = None
        self._last_split: str | None = None
        self._refresh_source = 0
        # The rows' right-click menu (#492): check or uncheck every selected row,
        # or edit the one selected in its register.
        self.row_actions = Gio.SimpleActionGroup()
        for name, run in (
            ("check", lambda: self.check_selected(True)),
            ("uncheck", lambda: self.check_selected(False)),
            ("edit-in-register", lambda: self.edit_in_register()),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_a, run=run: run())
            self.row_actions.add_action(action)
        self.insert_action_group("reconcile", self.row_actions)
        self._row_menu = Gio.Menu()
        self._row_menu.append("Check", "reconcile.check")
        self._row_menu.append("Uncheck", "reconcile.uncheck")
        self._row_menu.append("Edit in register", "reconcile.edit-in-register")
        self._unsubscribe: Callable[[], None] | None = book_server(db).subscribe(
            self._on_book_changed
        )
        self.connect("destroy", self._on_destroy)
        self.connect("close-request", self._on_close_request)
        self._render()

    # ----------------------------------------------------------------- life

    def _on_close_request(self, *_args) -> bool:
        self._disconnect()
        return False

    def _on_destroy(self, *_args) -> None:
        self._disconnect()

    def _disconnect(self) -> None:
        if self._refresh_source:
            GLib.source_remove(self._refresh_source)
            self._refresh_source = 0
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        if self._opener_handler is not None and self.opener is not None:
            self.opener.disconnect(self._opener_handler)
            self._opener_handler = None
        if _OPEN.get((id(self.db), self.account.handle)) is self:
            del _OPEN[(id(self.db), self.account.handle)]

    def _on_book_changed(self, *_args) -> None:
        # Coalesce a burst of changes, and never redraw inside a signal handler.
        if not self._refresh_source:
            self._refresh_source = GLib.idle_add(self._idle_refresh)

    def _idle_refresh(self) -> bool:
        self._refresh_source = 0
        self.refresh()
        return False

    #: What the statement counts in (the account commodity's symbol, empty for the
    #: book's currency) and its decimal places; set from the book on each render.
    unit = ""
    places = 2
    line_rows: list[StatementLineRow] = []

    def _shown(self, amount: Money, *, parens: bool = False) -> str:
        """An amount as the statement gives it: in the account's own commodity."""
        text = amount.format(places=self.places, parens_negative=parens)
        return f"{text} {self.unit}" if self.unit else text

    def _ending_label(self) -> str:
        return f"Ending balance ({self.unit})" if self.unit else "Ending balance"

    def refresh(self) -> None:
        """Follow the book: the statement's lists and totals, or its start page."""
        if not self.db.is_open:
            return
        try:
            state = self.book.reconciliation(self.account.handle).current
        except ApiError as error:
            if error.status != 404:
                raise
            # The account was deleted while the window was open.
            self.close()
            return
        handle = state.reconciliation.handle if state is not None else None
        if handle != self.session or state is None:
            if handle is None and self._offering:
                # Finishing the statement, and paying it, change the book too: the
                # offer stays until it is answered.
                return
            if handle is None and self.session is None:
                self._show_starting_balance()
                return
            self._render()
            return
        if tuple(_candidate_key(item) for item in state.candidates) != self._keys:
            self._fill(state)
        else:
            self._set_checks(state)
        self._show_totals(state)

    # --------------------------------------------------------------- layout

    def _clear(self, box: Gtk.Box) -> None:
        child = box.get_first_child()
        while child is not None:
            box.remove(child)
            child = box.get_first_child()

    def _render(self) -> None:
        self._offering = False
        self._clear(self.body)
        self._clear(self.footer)
        self.set_primary(None)
        view = self.book.reconciliation(self.account.handle)
        # A fund reconciles in shares, a foreign account in its own currency.
        self.unit, self.places = view.unit, view.places
        notice = reimbursement_notice(view.reimbursement_proposals)
        #: Points at waiting reimbursement proposals: a deposit on this statement
        #: may be money back on a reimbursable expense.
        self.reimbursement_note: Gtk.Label | None = None
        if notice:
            self.reimbursement_note = Gtk.Label(label=notice, xalign=0, wrap=True)
            self.reimbursement_note.add_css_class("dim")
            self.body.append(self.reimbursement_note)
        # An FSA statement line may belong on a claim.
        self.claim_link_note: Gtk.Label | None = None
        if claim_notice := claim_link_notice(view.claim_link_proposals):
            self.claim_link_note = Gtk.Label(label=claim_notice, xalign=0, wrap=True)
            self.claim_link_note.add_css_class("dim")
            self.body.append(self.claim_link_note)
        current = view.current
        self.session = current.reconciliation.handle if current is not None else None
        if current is None:
            self._render_start(view)
        else:
            self._render_session(current)

    def _render_start(self, view) -> None:
        history = view.history
        explanation = Gtk.Label(
            label=(
                "Enter the statement date and ending balance. Compare the starting "
                "balance with the statement's previous balance before you start: a "
                "difference there was made before this statement. Already-cleared "
                "entries start checked; no ledger state changes until the difference "
                "is zero and the reconciliation is finished."
            ),
            xalign=0,
            wrap=True,
        )
        explanation.add_css_class("dim")
        self.body.append(explanation)
        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        # A month after the last statement, or the latest month end (#403).
        proposed = view.default_statement_date or date.today()
        self.statement_date = attach_date_keys(Gtk.Entry(text=shown_date(proposed)))
        self.statement_date.connect("changed", lambda *_: self._show_starting_balance())
        self.starting_balance = Gtk.Label(xalign=1)
        self.starting_balance.add_css_class("numeric")
        self.ending_balance = Gtk.Entry(
            placeholder_text=Money(0).format(places=self.places), xalign=1
        )
        grid.attach(Gtk.Label(label="Statement date", xalign=0), 0, 0, 1, 1)
        grid.attach(self.statement_date, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label="Starting balance", xalign=0), 0, 1, 1, 1)
        grid.attach(self.starting_balance, 1, 1, 1, 1)
        grid.attach(Gtk.Label(label=self._ending_label(), xalign=0), 0, 2, 1, 1)
        grid.attach(self.ending_balance, 1, 2, 1, 1)
        self.body.append(grid)
        self._show_starting_balance()

        self.line_rows = []
        if not self.unit:
            # Quick charges and credits are amounts in the book's currency; shares
            # or another currency are entered in the register.
            self.body.append(self._statement_entry_form(view.remembered_lines))
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.body.append(self.status)

        completed = [item for item in history if item.status is ReconciliationStatus.COMPLETED]
        self.reopen_button: Gtk.Button | None = None
        if completed:
            latest = max(completed, key=lambda item: item.statement_date)
            through = shown_date(latest.statement_date)
            reopen = Gtk.Button(label=f"Reopen statement through {through}")
            reopen.connect("clicked", lambda *_: self._on_reopen(latest.handle))
            self.reopen_button = reopen
        close = Gtk.Button(label="Close")
        close.connect("clicked", lambda *_: self.close())
        self.start_button = Gtk.Button(label="Start reconciliation")
        self.start_button.connect("clicked", lambda *_: self.start())
        fill_action_row(
            self.footer,
            extra=(self.reopen_button,) if self.reopen_button is not None else (),
            dismiss=close,
            primary=self.start_button,
        )

    def _statement_entry_form(self, remembered=()) -> Gtk.Widget:
        """Quick adds for statement lines not yet in the book, such as interest.

        The lines added to recent statements come back first, with their
        description and account but no amount (#403), then a line to type into;
        no description and account appear twice. **+** adds another line to type
        into and **−** removes the chosen one (the line last clicked or typed in),
        and the next statement offers no line for its account or for an account an
        entry added from it used (#492, #505).
        """
        frame = Gtk.Frame(label="Add a charge or credit from the statement")
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for side in ("top", "bottom", "start", "end"):
            getattr(outer, f"set_margin_{side}")(8)
        records = sorted(
            (
                record
                for record in self.book.accounts()
                if not record.account.is_root
                and not record.account.placeholder
                and (not record.account.hidden or hidden_accounts.shown())
                and record.account.handle != self.account.handle
            ),
            key=lambda record: record.full_name,
        )
        self.entry_accounts = [record.account for record in records]
        self._entry_names = [record.full_name for record in records]
        handles = [account.handle for account in self.entry_accounts]

        controls = Gtk.Box(spacing=2, halign=Gtk.Align.END)
        self.add_line_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self.add_line_button.set_tooltip_text("Add a line to type a charge or credit into")
        self.add_line_button.update_property([Gtk.AccessibleProperty.LABEL], ["Add a line"])
        self.add_line_button.connect("clicked", lambda *_: self.add_line())
        self.remove_line_button = Gtk.Button.new_from_icon_name("list-remove-symbolic")
        self.remove_line_button.set_tooltip_text(
            "Remove the chosen line; its account is not offered on the next statement"
        )
        self.remove_line_button.update_property(
            [Gtk.AccessibleProperty.LABEL], ["Remove the chosen line"]
        )
        self.remove_line_button.connect("clicked", lambda *_: self.remove_line())
        controls.append(self.add_line_button)
        controls.append(self.remove_line_button)
        outer.append(controls)

        self.line_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.line_list.connect("selected-rows-changed", lambda *_: self._show_line_controls())
        outer.append(self.line_list)
        self.line_rows = []
        for description, other, _name in remembered:
            if other not in handles:
                continue
            self._append_line(
                StatementLineRow(
                    self._entry_names, description, handles.index(other), (description, other)
                )
            )
        taken = {(row.description.get_text(), row.account.get_selected()) for row in self.line_rows}
        interest = next(
            (index for index, name in enumerate(self._entry_names) if "interest" in name.lower()),
            None,
        )
        blank = StatementLineRow(self._entry_names, "Interest", interest)
        if (blank.description.get_text(), blank.account.get_selected()) in taken:
            blank.description.set_text("")
        self._append_line(blank)
        self._show_line_controls()
        frame.set_child(outer)
        return frame

    @property
    def remembered_rows(self) -> list[StatementLineRow]:
        """The lines offered from recent statements (#403)."""
        return [row for row in self.line_rows if row.remembered is not None]

    def _typing_line(self) -> StatementLineRow | None:
        """The first line to type into, which Add… without a line uses."""
        return next((row for row in self.line_rows if row.remembered is None), None)

    # The line to type into's fields, as the start page's tests and Add… use them.
    entry_description = property(lambda self: self._typing_line().description)
    entry_account = property(lambda self: self._typing_line().account)
    entry_amount = property(lambda self: self._typing_line().amount)

    def _append_line(self, row: StatementLineRow) -> Gtk.ListBoxRow:
        holder = Gtk.ListBoxRow(child=row.box, activatable=False)
        holder.line = row
        row.holder = holder
        # Clicking or typing in a line chooses it, for the minus button.
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_: self.line_list.select_row(holder))
        row.box.add_controller(focus)
        row.add.connect("clicked", lambda _b: self.add_statement_entry(row))
        self.line_list.append(holder)
        self.line_rows.append(row)
        return holder

    def _show_line_controls(self) -> None:
        self.remove_line_button.set_sensitive(self.line_list.get_selected_row() is not None)

    def add_line(self) -> StatementLineRow:
        """Another line to type a charge or credit into, chosen and with the cursor."""
        row = StatementLineRow(self._entry_names, "", None)
        self.line_list.select_row(self._append_line(row))
        row.description.grab_focus()
        return row

    def remove_line(self, row: StatementLineRow | None = None) -> bool:
        """Take ``row``, else the chosen line, off the start page (#492).

        The book stops offering a line for the account of a line from a recent
        statement, and for the account of each entry added from the line, so the
        next statement does not offer them (#505); each is one change, which Undo
        takes back. An entry it added stays. Returns whether a line was removed.
        """
        if row is None:
            chosen = self.line_list.get_selected_row()
            row = getattr(chosen, "line", None)
        if row is None or row not in self.line_rows:
            return False
        description = row.description.get_text().strip()
        others = [row.remembered[1]] if row.remembered is not None else []
        others += [other for other in row.added_accounts if other not in others]
        for other in others:
            try:
                self.book.forget_statement_line(
                    ForgetStatementLine(self.account.handle, description, other)
                )
            except ApiError as error:
                self.status.set_text(str(error))
                return False
        self.line_rows.remove(row)
        if row.holder is not None:
            self.line_list.remove(row.holder)
        self._show_line_controls()
        return True

    def _render_session(self, state: reconciliation.ReconciliationSummary) -> None:
        session = state.reconciliation
        handle = session.handle
        through = shown_date(session.statement_date)
        heading = Gtk.Label(label=f"Statement through {through}", xalign=0)
        heading.add_css_class("title-3")
        self.body.append(heading)

        target_row = Gtk.Box(spacing=8)
        target_row.append(Gtk.Label(label=self._ending_label(), xalign=0))
        self.target_entry = Gtk.Entry(
            text=f"{session.ending_balance.to_decimal(self.places):.{self.places}f}", xalign=1
        )
        target_row.append(self.target_entry)
        update = Gtk.Button(label="Update")
        update.connect("clicked", lambda *_: self._on_update_target(handle))
        target_row.append(update)
        self.body.append(target_row)

        columns = Gtk.Box(spacing=12, homogeneous=True, vexpand=True)
        self.funds_in = _Column("Funds In", lambda: self._resort(handle))
        self.funds_out = _Column("Funds Out", lambda: self._resort(handle))
        for column in (self.funds_in, self.funds_out):
            column._show_sort()
            column.list.connect("row-activated", self._on_row_activated)
            column.list.connect("selected-rows-changed", self._on_selection_changed)
            # Clicks are the dialog's own (#374, #375): one click checks a row and
            # selects only it, Ctrl or Shift selects without checking, and a
            # double-click edits. A click on the check itself is the check's.
            clicks = Gtk.GestureClick(button=1)
            clicks.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            clicks.connect("pressed", self._on_list_pressed, column)
            column.list.add_controller(clicks)
            # A right-click (or the Menu key) offers the selected rows' commands.
            attach_menu(
                column.box,
                column.list,
                self._row_menu,
                select_at=lambda _x, y, c=column: self.select_for_menu(c.list.get_row_at_y(int(y))),
                before=self._enable_row_commands,
            )
            columns.append(column.box)
        self.body.append(columns)

        commands = Gtk.Box(spacing=8)
        check = Gtk.Button(label="Check selected")
        check.set_tooltip_text("Ctrl- or Shift-click rows to select several")
        check.connect("clicked", lambda *_: self.check_selected(True))
        uncheck = Gtk.Button(label="Uncheck selected")
        uncheck.connect("clicked", lambda *_: self.check_selected(False))
        new = Gtk.Button(label="New transaction…")
        new.connect("clicked", lambda *_: self.new_transaction())
        edit = Gtk.Button(label="Edit transaction…")
        edit.connect("clicked", lambda *_: self.edit_transaction())
        for button in (check, uncheck, new, edit):
            commands.append(button)
        self.body.append(commands)

        self.totals = Gtk.Label(xalign=0, wrap=True)
        self.body.append(self.totals)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.body.append(self.status)

        abandon = Gtk.Button(label="Abandon")
        abandon.add_css_class("destructive-action")
        abandon.set_tooltip_text("Cancel this statement; no transaction has been changed")
        abandon.connect("clicked", lambda *_: self.confirm_abandon())
        close = Gtk.Button(label="Close")
        close.set_tooltip_text("The statement and its checks are kept to resume later")
        close.connect("clicked", lambda *_: self.close())
        self.finish = Gtk.Button(label="Finish")
        self.finish.connect("clicked", lambda *_: self._on_finish(handle))
        fill_action_row(self.footer, destructive=abandon, dismiss=close, primary=self.finish)
        self._fill(state)
        self._show_totals(state)

    def _fill(self, state: reconciliation.ReconciliationSummary) -> None:
        """Rebuild both lists, keeping the rows that were selected."""
        selected = set(self.selected_splits()) if self._checks else set()
        self._checks = {}
        self._anchor = None
        self._extending = True
        try:
            self._fill_lists(state, selected)
        finally:
            self._extending = False

    def _resort(self, handle: str) -> None:
        """Rebuild the lists in their chosen order; checks and selection are kept."""
        state = self.book.reconciliation(self.account.handle).current
        if state is not None and state.reconciliation.handle == handle:
            self._fill(state)

    def _fill_lists(self, state: reconciliation.ReconciliationSummary, selected: set) -> None:
        statement = state.reconciliation.statement_date
        for column, funds_in in ((self.funds_in, True), (self.funds_out, False)):
            column.list.remove_all()
            column.splits = {}
            later_heading = False
            ordered = reconciliation.sort_candidates(
                state.candidates, column.sort, column.descending
            )
            for candidate in ordered:
                if candidate.funds_in is not funds_in:
                    continue
                if candidate.after_statement and not later_heading:
                    later_heading = True
                    header = Gtk.ListBoxRow(selectable=False, activatable=False)
                    label = Gtk.Label(label=f"After {statement}", xalign=0)
                    label.add_css_class("dim")
                    header.set_child(label)
                    column.list.append(header)
                row = self._row(candidate)
                column.splits[row] = candidate.split
                column.list.append(row)
                if candidate.split in selected:
                    column.list.select_row(row)
        self._keys = tuple(_candidate_key(item) for item in state.candidates)

    def _row(self, candidate: reconciliation.ReconciliationCandidate) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        box = Gtk.Box(spacing=8)
        for side in ("start", "end"):
            getattr(box, f"set_margin_{side}")(4)
        check = Gtk.CheckButton(active=candidate.selected)
        check.connect("toggled", self._on_check_toggled)
        check.update_property([Gtk.AccessibleProperty.LABEL], [f"Check {candidate.description}"])
        self._checks[candidate.split] = check
        when = Gtk.Label(label=shown_date(candidate.post_date), xalign=0)
        # The check number: sometimes all a statement lists for an entry.
        num = Gtk.Label(label=candidate.num, xalign=0)
        num.set_width_chars(5)
        num.set_ellipsize(Pango.EllipsizeMode.END)
        num.add_css_class("numeric")
        description = Gtk.Label(
            label=candidate.description or "(no description)", xalign=0, hexpand=True
        )
        description.set_ellipsize(Pango.EllipsizeMode.END)
        description.set_width_chars(8)
        amount = Gtk.Label(label=self._shown(abs(candidate.amount)), xalign=1)
        amount.add_css_class("numeric")
        for widget in (check, when, num, description, amount):
            box.append(widget)
        row.set_child(box)
        if candidate.after_statement:
            row.add_css_class("after-statement")
            row.set_tooltip_text("Dated after the statement: check it only if its date is wrong")
        return row

    def _set_checks(self, state: reconciliation.ReconciliationSummary) -> None:
        self._updating = True
        try:
            for candidate in state.candidates:
                check = self._checks.get(candidate.split)
                if check is not None and check.get_active() != candidate.selected:
                    check.set_active(candidate.selected)
        finally:
            self._updating = False

    def _show_starting_balance(self) -> None:
        if self.session is not None or not hasattr(self, "starting_balance"):
            return
        try:
            when = parse_date_text(self.statement_date.get_text().strip())
        except ValueError:
            self.starting_balance.set_text("—")
            return
        balance = self.book.reconciled_balance(self.account.handle, when)
        self.starting_balance.set_text(self._shown(balance, parens=True))

    def _show_totals(self, state: reconciliation.ReconciliationSummary) -> None:
        self.funds_in.total.set_text(f"Checked {self._shown(state.selected_in)}")
        self.funds_out.total.set_text(f"Checked {self._shown(state.selected_out)}")
        self.totals.set_text(
            f"Starting {self._shown(state.opening_balance, parens=True)}  ·  "
            f"Reconciled {self._shown(state.selected_balance, parens=True)}  ·  "
            f"Ending {self._shown(state.reconciliation.ending_balance, parens=True)}  ·  "
            f"Difference {self._shown(state.difference, parens=True)}"
        )
        self.finish.set_sensitive(state.balanced)

    # -------------------------------------------------------------- commands

    def selected_splits(self) -> list[str]:
        """The rows selected in either list, as split handles."""
        return [*self.funds_in.selected_splits(), *self.funds_out.selected_splits()]

    def _save_checks(self, checked: set[str]) -> None:
        if self.session is None:
            return
        ordered = [split for split in self._checks if split in checked]
        try:
            state = self.book.update_reconciliation(
                UpdateReconciliation(self.session, selected_splits=tuple(ordered))
            )
        except ApiError as error:
            self.status.set_text(str(error))
            return
        self.status.set_text("")
        self._set_checks(state)
        self._show_totals(state)

    def _on_check_toggled(self, *_args) -> None:
        if self._updating:
            return
        self._save_checks({split for split, check in self._checks.items() if check.get_active()})

    def _on_row_activated(self, _list, row: Gtk.ListBoxRow) -> None:
        # Enter (or Space) on a row toggles its check; the mouse is _on_list_pressed's.
        split = self.funds_in.splits.get(row) or self.funds_out.splits.get(row)
        if split is not None:
            self._checks[split].set_active(not self._checks[split].get_active())

    def _on_list_pressed(self, gesture, n_press: int, x: float, y: float, column) -> None:
        target = column.list.pick(x, y, Gtk.PickFlags.DEFAULT)
        while target is not None and target is not column.list:
            if isinstance(target, Gtk.CheckButton):
                return
            target = target.get_parent()
        row = column.list.get_row_at_y(int(y))
        if row is None or row not in column.splits:
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        state = gesture.get_current_event_state()
        self.click_row(
            row,
            n_press,
            ctrl=bool(state & Gdk.ModifierType.CONTROL_MASK),
            shift=bool(state & Gdk.ModifierType.SHIFT_MASK),
        )

    def click_row(
        self, row: Gtk.ListBoxRow, n_press: int = 1, *, ctrl: bool = False, shift: bool = False
    ):
        """A mouse click on a row, as either list receives it (#374, #375).

        A plain click selects only that row, in both lists, and toggles its check.
        Ctrl adds or removes the row from the selection and Shift extends it from
        the last row clicked in the same list; neither checks anything. The second
        click of a double-click puts the check back and opens the transaction.
        """
        column = self.funds_in if row in self.funds_in.splits else self.funds_out
        split = column.splits.get(row)
        if split is None:
            return None
        if n_press >= 2:
            if ctrl or shift:
                return None
            self._toggle(split)
            return self.edit_transaction(split)
        self._extending = ctrl or shift
        try:
            if shift and self._anchor is not None and self._anchor[0] is column:
                column.list.unselect_all()
                first, last = sorted((self._anchor[1].get_index(), row.get_index()))
                for index in range(first, last + 1):
                    item = column.list.get_row_at_index(index)
                    if item is not None and item in column.splits:
                        column.list.select_row(item)
            elif shift:
                column.list.select_row(row)
                self._anchor = (column, row)
            elif ctrl:
                if row.is_selected():
                    column.list.unselect_row(row)
                else:
                    column.list.select_row(row)
                self._anchor = (column, row)
            else:
                for other in (self.funds_in, self.funds_out):
                    other.list.unselect_all()
                column.list.select_row(row)
                self._anchor = (column, row)
                self._toggle(split)
        finally:
            self._extending = False
        self._last_split = split
        row.grab_focus()
        return None

    def _toggle(self, split: str) -> None:
        check = self._checks.get(split)
        if check is not None:
            check.set_active(not check.get_active())

    def _on_selection_changed(self, changed: Gtk.ListBox) -> None:
        # Moving the selection in one list by keyboard leaves the other empty, so
        # the selected row is always the one the commands act on (#375).
        if self._extending or not changed.get_selected_rows():
            return
        for column in (self.funds_in, self.funds_out):
            if column.list is not changed:
                column.list.unselect_all()

    def check_selected(self, checked: bool) -> None:
        """Check, or uncheck, every selected row in one change."""
        chosen = set(self.selected_splits())
        if not chosen:
            self.status.set_text("Select rows first; Ctrl- or Shift-click selects several.")
            return
        current = {split for split, check in self._checks.items() if check.get_active()}
        self._save_checks(current | chosen if checked else current - chosen)

    def select_for_menu(self, row: Gtk.ListBoxRow | None) -> bool:
        """Choose the rows a right-click on ``row`` acts on: the selection when it
        holds the row, else only the row. Returns whether a row was there."""
        if row is None:
            return False
        column = self.funds_in if row in self.funds_in.splits else self.funds_out
        split = column.splits.get(row)
        if split is None:
            return False
        if not row.is_selected():
            self._extending = True
            try:
                for other in (self.funds_in, self.funds_out):
                    other.list.unselect_all()
                column.list.select_row(row)
            finally:
                self._extending = False
            self._anchor = (column, row)
        self._last_split = split
        return True

    def _enable_row_commands(self) -> None:
        chosen = len(self.selected_splits())
        for name in ("check", "uncheck"):
            self.row_actions.lookup_action(name).set_enabled(chosen > 0)
        # Editing in the register is for one transaction at a time.
        self.row_actions.lookup_action("edit-in-register").set_enabled(chosen == 1)

    def edit_in_register(self) -> bool:
        """Show the one selected row's transaction in this account's register, in
        the main window, the checks kept and this window left open (#492)."""
        chosen = self.selected_splits()
        state = self._statement()
        if len(chosen) != 1 or state is None:
            self.status.set_text("Select one row to edit its transaction in the register.")
            return False
        candidate = next((item for item in state.candidates if item.split == chosen[0]), None)
        opener = self.opener
        open_at = getattr(opener, "open_register_at", None)
        if candidate is None or opener is None or open_at is None:
            return False
        open_at(self.account.handle, candidate.transaction)
        opener.present()
        return True

    def _statement(self) -> reconciliation.ReconciliationSummary | None:
        return self.book.reconciliation(self.account.handle).current if self.session else None

    def new_transaction(self) -> Gtk.Window:
        """Enter a transaction in this account, dated on the statement."""
        from .transaction_dialog import TransactionDialog

        state = self._statement()
        when = state.reconciliation.statement_date if state is not None else None
        dialog = TransactionDialog(
            self, self.db, default_account=self.account.handle, default_date=when
        )
        dialog.present()
        return dialog

    def edit_transaction(self, split: str | None = None) -> Gtk.Window | None:
        """Edit the transaction of ``split``, else of the row clicked last among the
        selected ones; the lists follow the change."""
        from .transaction_dialog import TransactionDialog

        chosen = self.selected_splits()
        if split is None:
            split = self._last_split if self._last_split in chosen else next(iter(chosen), None)
        state = self._statement()
        if split is None or state is None:
            self.status.set_text("Select a row to edit its transaction.")
            return None
        candidate = next((item for item in state.candidates if item.split == split), None)
        if candidate is None:
            return None
        try:
            transaction = self.book.find_transaction(candidate.transaction)
        except ApiError:
            return None
        dialog = TransactionDialog(self, self.db, transaction=transaction)
        dialog.present()
        return dialog

    def add_statement_entry(self, row: StatementLineRow | None = None) -> Gtk.Window | None:
        """Open a quick-add line in the transaction editor: a remembered ``row``, or
        the line to type into.

        The entry starts dated on the statement date, with this account's split and
        the line's account (and its amount, when typed); every field, the date
        included, can change there, and more splits can be added. Saving adds it as
        a statement entry: its split here cleared and, when dated within the
        statement, checked on it.
        """
        from .transaction_dialog import TransactionDialog

        row = row if row is not None else self._typing_line()
        if row is None:
            self.status.set_text("Add a line with + to type a charge or credit into.")
            return None
        amount_entry, account_choice, description_entry = row.amount, row.account, row.description
        try:
            when = parse_date_text(self.statement_date.get_text().strip())
        except ValueError:
            when = date.today()
        index = account_choice.get_selected()
        other = (
            self.entry_accounts[index]
            if self.entry_accounts and 0 <= index < len(self.entry_accounts)
            else None
        )
        value = None
        text = amount_entry.get_text().strip()
        if text:
            try:
                # Typed in the account's own terms: positive raises its balance.
                value = Money(parse_user_amount(text)) * self.account.sign()
            except (ValueError, ArithmeticError):
                self.status.set_text("Enter an amount such as 2.50, or leave it empty.")
                return None
        own = self.account.handle

        def add(request: SaveTransaction) -> str:
            definition = request.definition
            others = [split.account for split in definition.splits if split.account != own]
            saved = self.book.add_statement_entry(
                AddStatementEntry(
                    own,
                    others[0] if others else own,
                    definition.post_date,
                    definition.description,
                    Money(0),
                    definition=definition,
                )
            )
            if others and others[0] not in row.added_accounts:
                row.added_accounts.append(others[0])
            return saved.handle

        editor = TransactionDialog(
            self,
            self.db,
            default_account=own,
            default_date=when,
            title="Add from the statement",
            save_with=add,
        )
        editor.prefill(
            description=description_entry.get_text().strip(),
            splits=[
                (own, value, ""),
                (other.handle if other is not None else None, -value if value else None, ""),
            ],
        )

        def closed(*_args) -> bool:
            if editor.saved:
                stored = editor.editor.date_entry.get_text().strip()
                amount_entry.set_text("")
                if row.remembered is not None:
                    # Added once for this statement; a line to type into stays.
                    row.done()
                try:
                    within = parse_date_text(stored) <= when
                except ValueError:
                    within = True
                self.status.set_text(
                    f"Added {editor.editor.description_entry.get_text().strip()} on {stored}, "
                    + (
                        "cleared; it starts checked."
                        if within
                        else "cleared; dated after the statement, so not checked."
                    )
                )
                self._show_starting_balance()
                if self.session is not None:
                    self._render()
            return False

        editor.connect("close-request", closed)
        editor.present()
        return editor

    def confirm_abandon(self) -> Gtk.AlertDialog:
        alert = Gtk.AlertDialog(
            message="Abandon this reconciliation?",
            detail=(
                "The statement and its checks are discarded. No transaction has been "
                "changed by reconciling it."
            ),
            buttons=["Keep reconciling", "Abandon"],
            cancel_button=0,
            default_button=0,
        )

        def answered(dialog, result) -> None:
            try:
                choice = dialog.choose_finish(result)
            except GLib.Error:
                return
            if choice == ABANDON:
                self.abandon()

        alert.choose(self, None, answered)
        return alert

    def abandon(self) -> bool:
        if self.session is None:
            return False
        try:
            self.book.cancel_reconciliation(self.session)
        except ApiError as error:
            self.status.set_text(str(error))
            return False
        self._render()
        return True

    def unadded_lines(self) -> list[StatementLineRow]:
        """The start page's lines with an amount typed but not added."""
        return [row for row in self.line_rows if row.unadded_amount()]

    def start(self, *, discard_unadded: bool = False) -> Gtk.AlertDialog | None:
        """Start the statement; a charge or credit typed but not added asks first
        whether to go back and add it or to start without it (#492). Returns that
        question, when asked."""
        pending = self.unadded_lines()
        if pending and not discard_unadded:
            return self._ask_about_unadded(pending)
        for row in pending:
            row.amount.set_text("")
        self._on_start()
        return None

    def _ask_about_unadded(self, pending: list[StatementLineRow]) -> Gtk.AlertDialog:
        names = ", ".join(
            f"“{row.description.get_text().strip() or 'a line'}” ({row.unadded_amount()})"
            for row in pending
        )
        alert = Gtk.AlertDialog(
            message="Add the charge or credit you typed?",
            detail=(
                f"{names} has an amount that is not in the book yet. Go back and choose "
                "Add… to enter it, or start without it and discard the amount."
            ),
            buttons=["Go back", "Start without it"],
            cancel_button=0,
            default_button=0,
        )

        def answered(dialog, result) -> None:
            try:
                choice = dialog.choose_finish(result)
            except GLib.Error:
                return
            if choice == 1:
                self.start(discard_unadded=True)
            else:
                pending[0].add.grab_focus()

        alert.choose(self, None, answered)
        return alert

    def _on_start(self) -> None:
        try:
            statement_date = parse_date_text(self.statement_date.get_text().strip())
            ending = Money(parse_user_amount(self.ending_balance.get_text().strip()))
            self.book.start_reconciliation(
                StartReconciliation(self.account.handle, statement_date, ending)
            )
        except ApiError as exc:
            self.status.set_text(str(exc))
            if exc.code == "reconciliation.statement_date.not_after_completed":
                self._point_at_reopen()
            return
        except (ValueError, ArithmeticError) as exc:
            self.status.set_text(str(exc))
            return
        self._render()

    def _point_at_reopen(self) -> None:
        """A statement already reconciled is changed by reopening it, not by
        starting it again: say so and show the button (#403)."""
        reopen = self.reopen_button
        if reopen is None:
            return
        self.status.set_text(
            "That statement is already reconciled. To change it, reopen it with "
            f"“{reopen.get_label()}”."
        )
        reopen.add_css_class("attention")
        reopen.grab_focus()

    def _on_update_target(self, handle: str) -> None:
        try:
            ending = Money(parse_user_amount(self.target_entry.get_text().strip()))
        except (ValueError, ArithmeticError):
            self.status.set_text("Enter a valid ending balance")
            self.finish.set_sensitive(False)
            return
        try:
            state = self.book.update_reconciliation(
                UpdateReconciliation(handle, ending_balance=ending)
            )
        except ApiError as error:
            self.status.set_text(str(error))
            self.finish.set_sensitive(False)
            return
        self.status.set_text("")
        self._show_totals(state)

    def _on_finish(self, handle: str) -> None:
        try:
            self.book.complete_reconciliation(handle)
        except ApiError as error:
            self.status.set_text(str(error))
            return
        offer = None
        if self.account.atype is AccountType.CREDIT:
            try:
                offer = self.book.card_payment_offer(handle)
            except ApiError:
                offer = None
        if offer is None or offer.amount <= 0:
            self.close()
            return
        self._show_payment_offer(offer)

    # ------------------------------------------------------------ the payment

    def _show_payment_offer(self, offer: CardPaymentOffer) -> None:
        """A card statement just reconciled still owes something: offer its payment."""
        self.offer = offer
        self._offering = True
        # No statement is open now; one reopened elsewhere takes the offer's place.
        self.session = None
        #: The statement's minimum, once asked for, to save the payment with.
        self.minimum_payment: Money | None = offer.minimum_payment
        self._clear(self.body)
        self.set_primary(None)
        heading = Gtk.Label(label="Pay the statement?", xalign=0)
        heading.add_css_class("heading")
        self.body.append(heading)
        due = f"{offer.amount.format()} is due on {shown_date(offer.due_date)}"
        if offer.schedule_name is not None:
            due += f" ({offer.schedule_name})"
        source = f", paid from {offer.pay_from_name}" if offer.pay_from_name else ""
        self.payment_note = Gtk.Label(
            label=(
                f"The statement through {shown_date(offer.statement_date)} is reconciled. "
                f"{due}{source}. Pay statement… opens the payment to change before saving; "
                "paying less than the statement asks for its minimum payment."
            ),
            xalign=0,
            wrap=True,
        )
        self.body.append(self.payment_note)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.body.append(self.status)
        close = Gtk.Button(label="Close")
        close.set_tooltip_text("The statement is reconciled; pay it later from a register")
        close.connect("clicked", lambda *_: self.close())
        self.pay_button = Gtk.Button(label="Pay statement…")
        self.pay_button.connect("clicked", lambda *_: self.pay_statement())
        fill_action_row(self.footer, dismiss=close, primary=self.pay_button)

    def pay_statement(self) -> Gtk.Window:
        """Open the statement's payment in the transaction editor, to change and save."""
        from .transaction_dialog import TransactionDialog

        offer = self.offer
        editor = TransactionDialog(
            self,
            self.db,
            default_account=offer.account,
            default_date=offer.post_date,
            title="Pay the statement",
            save_with=self._pay,
        )
        editor.prefill(
            description=offer.description,
            splits=[(offer.account, offer.amount, ""), (offer.pay_from, -offer.amount, "")],
        )
        editor.present()
        self.payment_editor = editor
        return editor

    def _pay(self, request: SaveTransaction) -> str:
        """Save the payment; a payment short of the statement first asks its minimum."""
        try:
            paid = self.book.pay_card_statement(
                PayCardStatement(
                    self.offer.statement,
                    request.definition,
                    minimum_payment=(
                        self.minimum_payment
                        if self.minimum_payment != self.offer.minimum_payment
                        else None
                    ),
                )
            )
        except ApiError as error:
            if error.code == "card.payment.minimum_needed":
                self.ask_minimum()
            raise
        self._after_payment(paid)
        return paid.transaction.handle

    def ask_minimum(self) -> BoundedWindow:
        """Ask the statement's minimum payment, then save the payment again."""
        window = BoundedWindow(title="Minimum payment", transient_for=self)
        box = window.frame("reconcile")
        box.append(
            Gtk.Label(
                label=(
                    "This pays less than the statement. What is the statement's minimum "
                    "payment? At or above it, the payment due is settled; below it, the "
                    "rest of the statement stays due."
                ),
                xalign=0,
                wrap=True,
            )
        )
        entry = Gtk.Entry(placeholder_text="0.00")
        entry.update_property([Gtk.AccessibleProperty.LABEL], ["Minimum payment"])
        box.append(entry)
        problem = Gtk.Label(xalign=0, wrap=True)
        problem.add_css_class("negative")
        box.append(problem)
        save = Gtk.Button(label="Save payment")

        def answered(*_args) -> None:
            try:
                minimum = Money(parse_user_amount(entry.get_text().strip()))
            except (ValueError, ArithmeticError):
                problem.set_text("Enter the minimum payment, such as 35.00.")
                return
            self.minimum_payment = minimum
            window.close()
            if getattr(self, "payment_editor", None) is not None:
                self.payment_editor.editor.save()

        save.connect("clicked", answered)
        window.actions(box, dismiss="Cancel", primary=save)
        window.present()
        self.minimum_window = (window, entry, save)
        return window

    def _after_payment(self, paid: PaidCardStatement) -> None:
        if paid.settled:
            text = f"Paid {paid.paid.format()}: the payment due is settled."
            if paid.remaining > 0:
                text += f" {paid.remaining.format()} of the statement carries forward."
        else:
            text = (
                f"Paid {paid.paid.format()}, below the minimum payment: "
                f"{paid.remaining.format()} of the statement is still due."
            )
        self.status.set_text(text)
        if paid.remaining <= 0 or paid.settled:
            self.pay_button.set_sensitive(False)

    def _on_reopen(self, handle: str) -> None:
        try:
            self.book.reopen_reconciliation(handle)
        except ApiError as error:
            self.status.set_text(str(error))
            return
        self._render()
