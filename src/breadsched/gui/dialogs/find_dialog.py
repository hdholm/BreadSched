"""Find and replace: search one register or all, sort, group, total, replace (#382, #512).

The register's filter searches one account; this window searches the whole book
through the book server's ``find`` (``services.transaction_search``), the same
search the browser's Find view runs. Each transaction found is shown as a register
shows it: its line, then every leg. The search matches legs, so an amount or an
account picks out the leg that has it; matched legs are bold with their amounts in
the Amount column, which the totals add, and the rest are in Other legs. Subtotals
nest in the order chosen (account, month, year, tag, description, or notes), several
accounts can be searched at once, and the last line is the grand total, per
currency (#408). Opened from a register (Ctrl+F) it starts with that account chosen;
**All accounts** widens it. **Replace** names what to change in what the criteria find;
**List changes…** opens :class:`ReplaceDialog`, where each change is shown before and
after and nothing is written until **Replace checked**. Activating a row opens its
register on that transaction. **Print…** prints the result; opened from the Reports
menu the same window is the Transaction Detail report.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import InvalidOperation

from ...api import ApiError
from ...api.local import book_server
from ...gen.engine.transaction_query import (
    DIRECTIONS,
    GROUPINGS,
    RECONCILED,
    SORTS,
    TransactionQuery,
)
from ...gen.lib import Money
from ...gen.services import ServiceError
from ...gen.services.transaction_replace import (
    REPLACE_FIELDS,
    ReplaceChange,
    ReplaceChoice,
    ReplacedTransactions,
    ReplacePreview,
    ReplaceRequest,
    ReplaceTransactions,
)
from ...gen.services.transaction_search import FindResult, FoundGroup
from ...presentation import currency_totals_text, service_error_message
from .. import printing
from ..gi_setup import Gio, Gtk
from ..remote_book import OpenBook
from ..views._base import Row, column
from ..widgets.bounded import BoundedWindow
from ..widgets.cells import show_status
from ..widgets.choice import bounded_dropdown
from ..widgets.date_entry import (
    attach_date_keys,
    date_examples,
    date_hint,
    parse_date_text,
    shown_date,
)
from ..widgets.form_pages import FormGrid

__all__ = ["FindDialog", "ReplaceDialog", "ResultLine"]

_DIRECTION_LABELS = {
    "any": "In or out",
    "debit": "Money in (debit)",
    "credit": "Money out (credit)",
}
_RECONCILED_LABELS = {"any": "Yes or no", "yes": "Yes", "no": "No"}
_SORT_LABELS = {
    "date": "Date",
    "amount": "Amount",
    "account": "Account",
    "description": "Description",
}
_GROUP_LABELS = {
    "none": "No groups",
    "account": "Account",
    "month": "Month",
    "year": "Year",
    "tag": "Tag",
    "description": "Description",
    "notes": "Notes",
}
_REPLACE_LABELS = {
    "description": "Description",
    "notes": "Notes",
    "memo": "Memo",
    "tag": "Tag",
    "account": "Account",
}
#: How many subtotals can be nested.
SUBTOTAL_LEVELS = 3


@dataclass(frozen=True, slots=True)
class ResultLine:
    """One line of the results: a transaction, one of its legs, a group's heading or
    subtotal, or the grand total."""

    kind: str  # "transaction", "leg", "heading", "subtotal", or "total"
    date: str = ""
    num: str = ""
    description: str = ""
    account: str = ""
    amount: str = ""
    other: str = ""  # the amount of a leg the search did not match
    handle: str | None = None  # the account whose register the line opens
    transaction: str | None = None  # the transaction it opens on
    matched: bool = False  # a leg the search matched, which the totals add


def result_lines(result: FindResult) -> list[ResultLine]:
    """The rows as shown: each group's heading, its transactions (with their legs) or
    inner groups, and its subtotal, nested in the order chosen, then the total."""
    lines: list[ResultLine] = []

    def splits(group: FoundGroup) -> None:
        for entry in result.entries(group):
            head = entry.head
            lines.append(
                ResultLine(
                    "transaction",
                    shown_date(head.date),
                    head.num,
                    head.description,
                    handle=head.account,
                    transaction=head.transaction,
                )
            )
            for leg in entry.legs:
                amount = leg.amount.format(parens_negative=True)
                matched = leg.split in entry.matched
                lines.append(
                    ResultLine(
                        "leg",
                        description=f"    {leg.memo}" if leg.memo else "",
                        account=leg.account_name,
                        amount=amount if matched else "",
                        other="" if matched else amount,
                        handle=leg.account,
                        transaction=head.transaction,
                        matched=matched,
                    )
                )

    def nested(group: FoundGroup) -> None:
        indent = "    " * group.depth
        if group.depth or group.children:
            lines.append(ResultLine("heading", description=f"{indent}{group.key}"))
        if group.children:
            for child in group.children:
                nested(child)
        else:
            splits(group)
        lines.append(
            ResultLine(
                "subtotal",
                description=f"{indent}Subtotal: {group.key}",
                amount=currency_totals_text(group.totals),
            )
        )

    for group in result.groups:
        if result.query.levels:
            nested(group)
        else:
            splits(group)
    lines.append(
        ResultLine(
            "total",
            description=(
                f"Total: {result.splits} split(s) in {result.transactions} transaction(s)"
            ),
            amount=currency_totals_text(result.totals),
        )
    )
    return lines


def _line_classes(line: ResultLine) -> tuple[str, ...]:
    """Matched legs, headings, and totals are bold; the other legs are quieter."""
    if line.kind == "transaction":
        return ()
    return ("dim",) if line.kind == "leg" and not line.matched else ("total-row",)


class FindDialog(BoundedWindow):
    """Criteria above, results below; Find runs the search."""

    def __init__(
        self,
        parent: Gtk.Window | None,
        db: OpenBook,
        open_transaction: Callable[[str, str], None] | None = None,
        *,
        report: bool = False,
        account: str | None = None,
        text: str = "",
        replacing: bool = False,
    ) -> None:
        #: Opened from the Reports menu: the Transaction Detail report (#408).
        self.title = "Transaction Detail" if report else "Find and replace"
        super().__init__(title=self.title, transient_for=parent, modal=False)
        self.db = db
        self.book = book_server(db)
        #: Shows an account's register with the cursor on a transaction.
        self.open_transaction = open_transaction
        self.result: FindResult | None = None
        self.set_default_size(900, 860)
        records = sorted(
            (record for record in self.book.accounts() if not record.account.is_root),
            key=lambda record: record.full_name,
        )
        self.accounts = [record.account for record in records]

        box = self.frame("find")

        form = FormGrid()
        self.text_entry = Gtk.Entry(placeholder_text="Anything a transaction holds")
        self.text_entry.connect("activate", lambda *_: self.find())
        form.add("Text", self.text_entry)
        # Any collection of accounts (#408); none chosen searches every one.
        self.account_checks: dict[str, Gtk.CheckButton] = {}
        self.accounts_button = Gtk.MenuButton(label="All accounts")
        self.accounts_button.set_tooltip_text("Choose the accounts to search")
        picker = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for side in ("top", "bottom", "start", "end"):
            getattr(picker, f"set_margin_{side}")(8)
        filter_entry = Gtk.SearchEntry(placeholder_text="Filter accounts")
        picker.append(filter_entry)
        listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for record in records:
            check = Gtk.CheckButton(label=record.full_name)
            check.connect("toggled", lambda *_: self._show_chosen())
            self.account_checks[record.account.handle] = check
            listing.append(check)
        scroll = Gtk.ScrolledWindow(child=listing, propagate_natural_width=True)
        scroll.set_min_content_height(240)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        picker.append(scroll)
        clear = Gtk.Button(label="All accounts")
        clear.connect("clicked", lambda *_: self.choose_accounts(()))
        picker.append(clear)

        def narrow(entry) -> None:
            needle = entry.get_text().casefold()
            for check in self.account_checks.values():
                check.set_visible(needle in (check.get_label() or "").casefold())

        filter_entry.connect("search-changed", narrow)
        popover = Gtk.Popover(child=picker)
        self.accounts_button.set_popover(popover)
        form.add("Accounts", self.accounts_button)
        self.subaccounts_check = Gtk.CheckButton(label="Include subaccounts")
        self.subaccounts_check.set_active(True)
        form.add(None, self.subaccounts_check)
        dates = Gtk.Box(spacing=6)
        self.start_entry = attach_date_keys(Gtk.Entry(placeholder_text=date_hint("From")))
        self.end_entry = attach_date_keys(Gtk.Entry(placeholder_text=date_hint("To")))
        dates.append(self.start_entry)
        dates.append(self.end_entry)
        form.add("Dates", dates)
        amounts = Gtk.Box(spacing=6)
        self.amount_entry = Gtk.Entry(placeholder_text="Exactly")
        self.min_entry = Gtk.Entry(placeholder_text="At least")
        self.max_entry = Gtk.Entry(placeholder_text="At most")
        for entry in (self.amount_entry, self.min_entry, self.max_entry):
            entry.connect("activate", lambda *_: self.find())
            amounts.append(entry)
        form.add(
            "Amount",
            amounts,
            tooltip="A split's size, either direction: 67 finds a 67.00 leg, never check 1067",
        )
        self.direction = bounded_dropdown([_DIRECTION_LABELS[name] for name in DIRECTIONS])
        form.add("Direction", self.direction)
        self.reconciled = bounded_dropdown([_RECONCILED_LABELS[name] for name in RECONCILED])
        form.add(
            "Reconciled",
            self.reconciled,
            tooltip="Whether a statement has been agreed with the split; cleared is not reconciled",
        )
        self.tag_entry = Gtk.Entry(placeholder_text="Comma-separated; every one must be present")
        form.add("Tags", self.tag_entry)
        order = Gtk.Box(spacing=6)
        self.sort = bounded_dropdown([_SORT_LABELS[name] for name in SORTS])
        self.descending_check = Gtk.CheckButton(label="Descending")
        order.append(self.sort)
        order.append(self.descending_check)
        form.add("Sort by", order)
        # Subtotals nest in the order chosen: by this, then by that (#408).
        subtotals = Gtk.Box(spacing=6)
        self.group_by = bounded_dropdown([_GROUP_LABELS[name] for name in GROUPINGS])
        subtotals.append(self.group_by)
        self.then_by: list[Gtk.DropDown] = []
        for _level in range(SUBTOTAL_LEVELS - 1):
            then = bounded_dropdown(["(no more)", *(_GROUP_LABELS[name] for name in GROUPINGS[1:])])
            then.update_property([Gtk.AccessibleProperty.LABEL], ["Then subtotal by"])
            self.then_by.append(then)
            subtotals.append(Gtk.Label(label="then"))
            subtotals.append(then)
        form.add("Subtotal by", subtotals)
        # The criteria scroll on a short screen, so the results always show.
        criteria_scroller = Gtk.ScrolledWindow(child=form, propagate_natural_height=True)
        criteria_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        criteria_scroller.set_min_content_height(80)
        box.append(criteria_scroller)
        self._build_replace(box, records)

        self.status = Gtk.Label(xalign=0, wrap=True)
        box.append(self.status)
        self.find_button = Gtk.Button(label="Find")
        self.find_button.connect("clicked", lambda *_: self.find())
        self.print_button = Gtk.Button(label="Print…")
        self.print_button.set_sensitive(False)
        self.print_button.connect("clicked", lambda *_: self.print_report())

        self.results = Gtk.ColumnView()
        self.results.add_css_class("data-table")
        self.results.set_show_row_separators(True)
        self.results.connect("activate", self._on_activate)
        for title, attribute, expand, numeric in (
            ("Date", "date", False, False),
            ("Num", "num", False, False),
            ("Description", "description", True, False),
            ("Account", "account", True, False),
            ("Amount", "amount", False, True),
            ("Other legs", "other", False, True),
        ):
            self.results.append_column(
                column(
                    title,
                    lambda line, a=attribute: getattr(line, a),
                    expand,
                    numeric,
                    classes=_line_classes,
                )
            )
        scroller = Gtk.ScrolledWindow(child=self.results)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        scroller.set_min_content_height(90)
        box.append(scroller)

        self.actions(box, primary=self.find_button, extra=(self.print_button,))
        self.lines: list[ResultLine] = []
        if account is not None and account in self.account_checks:
            # From a register: that account alone, until widened.
            self.choose_accounts((account,))
            self.subaccounts_check.set_active(False)
        self.text_entry.set_text(text)
        self.replace_section.set_expanded(replacing)
        if replacing:
            self.replace_find.grab_focus()

    # -------------------------------------------------------------- replacing

    def _build_replace(self, box: Gtk.Box, records) -> None:
        """What to change in what is found: a folded section under the criteria."""
        self.replace_section = Gtk.Expander(label="Replace")
        form = FormGrid()
        self.replace_field = bounded_dropdown([_REPLACE_LABELS[name] for name in REPLACE_FIELDS])
        form.add("Change", self.replace_field)
        self.replace_find = Gtk.Entry()
        self.replace_with = Gtk.Entry()
        # Only accounts that can hold a transaction can be moved to or from.
        self.movable = [record for record in records if not record.account.placeholder]
        names = [record.full_name for record in self.movable] or ["(no accounts)"]
        self.replace_from = bounded_dropdown(names)
        self.replace_to = bounded_dropdown(names)
        for label, entry, picker in (
            ("Find", self.replace_find, self.replace_from),
            ("Replace with", self.replace_with, self.replace_to),
        ):
            both = Gtk.Box()
            for widget in (entry, picker):
                widget.set_hexpand(True)
                widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
                both.append(widget)
            form.add(label, both)
        options = Gtk.Box(spacing=12)
        self.match_case = Gtk.CheckButton(label="Match case")
        self.whole_field = Gtk.CheckButton(label="Replace the whole field")
        self.whole_field.set_tooltip_text(
            "Replace all of a field that contains the text, not only the text found"
        )
        self.list_button = Gtk.Button(label="List changes…", hexpand=True, halign=Gtk.Align.END)
        self.list_button.connect("clicked", lambda *_: self.list_changes())
        for widget in (self.match_case, self.whole_field, self.list_button):
            options.append(widget)
        form.add(None, options)
        self.replace_section.set_child(form)
        box.append(self.replace_section)
        self.replace_field.connect("notify::selected", lambda *_: self._show_replace_field())
        self._show_replace_field()

    def _show_replace_field(self) -> None:
        name = REPLACE_FIELDS[self.replace_field.get_selected()]
        for entry, picker in (
            (self.replace_find, self.replace_from),
            (self.replace_with, self.replace_to),
        ):
            entry.set_visible(name != "account")
            picker.set_visible(name == "account")
        self.match_case.set_visible(name != "account")
        self.whole_field.set_visible(name not in ("account", "tag"))
        self.replace_find.set_placeholder_text("Blank adds the tag" if name == "tag" else "")
        self.replace_with.set_placeholder_text("Blank removes what is found")
        if name == "account":
            chosen = self.chosen_accounts()
            handles = [record.account.handle for record in self.movable]
            if len(chosen) == 1 and chosen[0] in handles:
                self.replace_from.set_selected(handles.index(chosen[0]))

    def replacement(self) -> ReplaceRequest:
        """What to replace as typed; ``ValueError`` when the criteria cannot be read."""
        name = REPLACE_FIELDS[self.replace_field.get_selected()]
        if name == "account":
            find, new = (
                self.movable[picker.get_selected()].account.handle if self.movable else ""
                for picker in (self.replace_from, self.replace_to)
            )
            return ReplaceRequest(self.query(), name, find, new)
        return ReplaceRequest(
            self.query(),
            name,
            self.replace_find.get_text(),
            self.replace_with.get_text(),
            match_case=self.match_case.get_active(),
            whole=name != "tag" and self.whole_field.get_active(),
        )

    def list_changes(self) -> ReplaceDialog | None:
        """Show every change the replacement would make; None when there are none."""
        try:
            request = self.replacement()
            preview = self.book.preview_replacements(request)
        except (ApiError, ValueError) as exc:
            show_status(self.status, f"Cannot replace: {exc}.", True)
            return None
        if not preview.changes:
            show_status(self.status, "Nothing to replace in what these choices find.")
            return None
        dialog = ReplaceDialog(self, self.db, request, preview, replaced=self._replaced)
        dialog.present()
        return dialog

    def _replaced(self, done: ReplacedTransactions) -> None:
        self.find()
        show_status(
            self.status,
            f"Made {done.changes} change(s) in {done.transactions} transaction(s). "
            "Edit → Undo puts them back.",
        )

    # ---------------------------------------------------------------- reading

    @staticmethod
    def _date(entry: Gtk.Entry, label: str) -> date | None:
        text = entry.get_text().strip()
        if not text:
            return None
        try:
            return parse_date_text(text)
        except ValueError:
            raise ValueError(
                f"check the {label} date: enter one such as {date_examples()}"
            ) from None

    @staticmethod
    def _money(entry: Gtk.Entry, label: str) -> Money | None:
        text = entry.get_text().strip().replace(",", "")
        if not text:
            return None
        try:
            return Money(text)
        except (InvalidOperation, ValueError):
            raise ValueError(f"check the {label} amount") from None

    def chosen_accounts(self) -> tuple[str, ...]:
        return tuple(handle for handle, check in self.account_checks.items() if check.get_active())

    def choose_accounts(self, handles) -> None:
        wanted = set(handles)
        for handle, check in self.account_checks.items():
            check.set_active(handle in wanted)
        self._show_chosen()

    def _show_chosen(self) -> None:
        chosen = [
            check.get_label() or "" for check in self.account_checks.values() if check.get_active()
        ]
        self.accounts_button.set_label(
            "All accounts"
            if not chosen
            else chosen[0]
            if len(chosen) == 1
            else f"{len(chosen)} accounts"
        )

    def subtotals(self) -> tuple[str, ...]:
        """The subtotals in the order chosen, each once."""
        first = GROUPINGS[self.group_by.get_selected()]
        if first == "none":
            return ()
        found = [first]
        for then in self.then_by:
            index = then.get_selected()
            if index == 0:
                break
            name = GROUPINGS[index]
            if name in found:
                raise ValueError(f"choose {_GROUP_LABELS[name].lower()} as a subtotal only once")
            found.append(name)
        return tuple(found)

    def query(self) -> TransactionQuery:
        """The criteria as typed; ``ValueError`` naming one that cannot be read."""
        accounts = self.chosen_accounts()
        tags = tuple(part.strip() for part in self.tag_entry.get_text().split(",") if part.strip())
        return TransactionQuery(
            text=self.text_entry.get_text().strip(),
            accounts=accounts,
            subaccounts=self.subaccounts_check.get_active(),
            start=self._date(self.start_entry, "first"),
            end=self._date(self.end_entry, "last"),
            amount=self._money(self.amount_entry, "exact"),
            amount_min=self._money(self.min_entry, "smallest"),
            amount_max=self._money(self.max_entry, "largest"),
            direction=DIRECTIONS[self.direction.get_selected()],
            tags=tags,
            reconcile=tuple(RECONCILED.values())[self.reconciled.get_selected()],
            sort=SORTS[self.sort.get_selected()],
            descending=self.descending_check.get_active(),
            group_by=GROUPINGS[self.group_by.get_selected()],
            subtotals=self.subtotals(),
        )

    def find(self) -> FindResult | None:
        """Run the search and show it; None, with the reason shown, if it cannot run."""
        try:
            result = self.book.find(self.query())
        except (ApiError, ValueError) as exc:
            self.status.set_text(f"Cannot search: {exc}.")
            self.status.add_css_class("negative")
            return None
        self.status.remove_css_class("negative")
        self.status.set_text(
            f"{result.splits} split(s) in {result.transactions} transaction(s). "
            "Double-click a row to open its register on that transaction."
        )
        self.result = result
        self.lines = result_lines(result)
        store = Gio.ListStore.new(Row)
        for line in self.lines:
            store.append(Row(line))
        self.results.set_model(Gtk.SingleSelection(model=store))
        self.print_button.set_sensitive(True)
        return result

    def layout(self):
        """The last result as a printable report (#408)."""
        from ...plugins.export.report_layout import transaction_detail_layout

        assert self.result is not None
        return transaction_detail_layout(self.result, self.title)

    def print_report(self) -> None:
        if self.result is not None:
            printing.print_document(self, self.layout())

    def _on_activate(self, _view, position: int) -> None:
        line = self.lines[position] if position < len(self.lines) else None
        if line is None or self.open_transaction is None:
            return
        if line.handle and line.transaction:
            self.open_transaction(line.handle, line.transaction)


class ReplaceDialog(BoundedWindow):
    """Every change a replacement would make, before and after, each with a check.

    A change that cannot be made says why and cannot be checked. **Replace checked**
    writes the checked ones as one change (one Undo), or none if any is refused.
    """

    def __init__(
        self,
        parent: Gtk.Window | None,
        db: OpenBook,
        request: ReplaceRequest,
        preview: ReplacePreview,
        *,
        replaced: Callable[[ReplacedTransactions], None] | None = None,
    ) -> None:
        super().__init__(title="Changes to make", transient_for=parent)
        # Closing Find closes its list. The book may change meanwhile: a change that no
        # longer applies is refused when replacing.
        self.set_destroy_with_parent(True)
        self.book = book_server(db)
        self.request = request
        self.changes = preview.changes
        self.replaced = replaced
        #: The changes to make, by position.
        self.chosen = {i for i, change in enumerate(self.changes) if change.problem is None}
        self.checks: dict[int, Gtk.CheckButton] = {}
        self.set_default_size(960, 620)
        box = self.frame("find")
        self.status = Gtk.Label(xalign=0, wrap=True)
        box.append(self.status)

        view = Gtk.ColumnView()
        view.add_css_class("data-table")
        view.set_show_row_separators(True)
        view.append_column(
            column(
                "Make",
                lambda row: "",
                cell=lambda row: self._check(row[0]),
                sort_key=lambda row: row[0] in self.chosen,
            )
        )

        def shown(title, text, expand=False, numeric=False, sort_key=None) -> None:
            view.append_column(
                column(
                    title,
                    lambda row: text(row[1]),
                    expand,
                    numeric,
                    sort_key=(lambda row: sort_key(row[1])) if sort_key else None,
                )
            )

        shown("Date", lambda c: shown_date(c.date), sort_key=lambda c: c.date)
        if request.field != "description":
            shown("Description", lambda c: c.description, True)
        if request.field != "account":
            shown("Account", lambda c: c.account_name, True)
        shown(
            "Amount",
            lambda c: c.amount.format(parens_negative=True),
            numeric=True,
            sort_key=lambda c: c.amount,
        )
        shown("Before", lambda c: c.before, True)
        shown("After", lambda c: c.after, True)
        shown("Cannot change", self._problem, True)
        store = Gio.ListStore.new(Row)
        for index, change in enumerate(self.changes):
            store.append(Row((index, change)))
        view.set_model(
            Gtk.NoSelection(model=Gtk.SortListModel(model=store, sorter=view.get_sorter()))
        )
        scroller = Gtk.ScrolledWindow(child=view, vexpand=True)
        scroller.set_min_content_height(200)
        box.append(scroller)

        self.all_button = Gtk.Button(label="Check all")
        self.all_button.connect("clicked", lambda *_: self.check_all(True))
        self.none_button = Gtk.Button(label="Check none")
        self.none_button.connect("clicked", lambda *_: self.check_all(False))
        self.replace_button = Gtk.Button(label="Replace checked")
        self.replace_button.connect("clicked", lambda *_: self.apply())
        self.actions(
            box,
            dismiss="Cancel",
            primary=self.replace_button,
            extra=(self.all_button, self.none_button),
        )
        self._count()

    @staticmethod
    def _problem(change: ReplaceChange) -> str:
        return service_error_message(ServiceError(change.problem)) if change.problem else ""

    def _check(self, index: int) -> Gtk.CheckButton:
        """The check box of one change, kept so scrolling never loses its state."""
        check = self.checks.get(index)
        if check is None:
            check = Gtk.CheckButton(active=index in self.chosen)
            check.set_sensitive(self.changes[index].problem is None)
            check.update_property([Gtk.AccessibleProperty.LABEL], ["Make this change"])
            check.connect("toggled", lambda button: self.choose(index, button.get_active()))
            self.checks[index] = check
        return check

    def choose(self, index: int, on: bool) -> None:
        if on and self.changes[index].problem is None:
            self.chosen.add(index)
        else:
            self.chosen.discard(index)
        check = self.checks.get(index)
        if check is not None and check.get_active() != (index in self.chosen):
            check.set_active(index in self.chosen)
        self._count()

    def check_all(self, on: bool) -> None:
        for index in range(len(self.changes)):
            self.choose(index, on)

    def _count(self) -> None:
        blocked = sum(change.problem is not None for change in self.changes)
        text = f"{len(self.chosen)} of {len(self.changes)} change(s) checked."
        if blocked:
            text += f" {blocked} cannot be made; each says why."
        show_status(self.status, text)
        self.replace_button.set_sensitive(bool(self.chosen))

    def apply(self) -> ReplacedTransactions | None:
        """Make the checked changes; None, with the reason shown, when refused."""
        choices = tuple(
            ReplaceChoice(change.transaction, change.split, change.before)
            for index, change in enumerate(self.changes)
            if index in self.chosen
        )
        try:
            done = self.book.replace_transactions(ReplaceTransactions(self.request, choices))
        except ApiError as exc:
            show_status(self.status, f"Nothing was changed: {exc}.", True)
            return None
        self.close()
        if self.replaced is not None:
            self.replaced(done)
        return done
