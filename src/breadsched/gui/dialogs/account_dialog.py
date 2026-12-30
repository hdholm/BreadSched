"""Add or edit an account.

Beyond the name and type, an account carries the relationships the rest of the
program needs and that a foreign book never states: which dashboard group it
belongs to, the asset a loan was borrowed against, and how a credit card is
actually used.

That last one matters more than it looks. A card cleared every month is a payment
channel and belongs nowhere in a debt forecast; a card carrying a balance is a debt
that compounds, and its usual payment is a real monthly outflow. Treating them the
same makes one household look poorer than it is and the other richer.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation

from ...api import ApiError
from ...api.local import book_server
from ...gen.lib import (
    Account,
    AccountClass,
    AccountType,
    FsaFundingYear,
    Money,
)
from ...gen.lib.account import DEFAULT_DEPRECIATION, Depreciation, GnuCashAccountField
from ...gen.services import (
    COST_BASIS_METHODS,
    SaveAccount,
)
from ...gen.services.contracts import ServiceError
from ...gen.utils.amount_input import parse_user_amount
from ...presentation.messages import service_error_message
from .. import hidden_accounts
from ..gi_setup import Gtk
from ..remote_book import OpenBook
from ..widgets.bounded import BoundedWindow, notes_view, scroll_body
from ..widgets.choice import bounded_dropdown
from ..widgets.confirm import delete_button
from ..widgets.date_entry import attach_date_keys, date_hint, parse_date_text, shown_date

__all__ = ["AccountDialog"]

_TYPES: list[AccountType] = [
    account_type
    for account_type in AccountType
    if account_type not in {AccountType.ROOT, AccountType.TECHNICAL}
]


def _refusal(code: str) -> str:
    """The wording the service refuses with, for the form to give first."""
    return service_error_message(ServiceError(code))


class AccountDialog(BoundedWindow):
    """Create a new account, or change one that exists."""

    def __init__(
        self,
        parent: Gtk.Window | None,
        db: OpenBook,
        account: Account | None = None,
        default_parent: str | None = None,
    ) -> None:
        editing = account is not None
        super().__init__(
            title="Edit account" if account is not None else "New account",
            transient_for=parent,
        )
        self.db = db
        self.account = account
        self.editing = editing
        self.set_default_size(600, 700)

        self._load_choices(account)

        # Built before anything that can emit: setting a dropdown's initial value
        # fires notify::selected, which reaches _validate long before the widgets
        # further down this method exist.
        self.status = Gtk.Label(xalign=0)
        self.save_button = Gtk.Button(label="Save")
        self._ready = False

        box = self.frame("accounts")

        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        box.append(grid)
        row = 0

        self.name_entry = Gtk.Entry(placeholder_text="Checking")
        self.name_entry.set_hexpand(True)
        self.name_entry.connect("changed", self._validate)
        if account is not None:
            self.name_entry.set_text(account.name)
        grid.attach(Gtk.Label(label="Name", xalign=0), 0, row, 1, 1)
        grid.attach(self.name_entry, 1, row, 1, 1)
        row += 1

        self.types = list(_TYPES)
        if account is not None and account.atype not in self.types:
            self.types.append(account.atype)
        self.type_picker = bounded_dropdown([t.value for t in self.types])
        if account is not None:
            self.type_picker.set_selected(self.types.index(account.atype))
        self.type_picker.connect("notify::selected", self._on_type_changed)
        self.type_picker.set_tooltip_text(
            "BreadSched account behavior; an imported GnuCash type is retained separately"
        )
        grid.attach(Gtk.Label(label="Account type", xalign=0), 0, row, 1, 1)
        grid.attach(self.type_picker, 1, row, 1, 1)
        row += 1

        self.source_summary = Gtk.Label(xalign=0, selectable=True)
        source_box = Gtk.Box(spacing=8)
        source_box.append(self.source_summary)
        self.source_button = Gtk.Button(label="Details…")
        self.source_button.set_tooltip_text("The other fields GnuCash keeps for this account")
        #: The GnuCash fields as changed in Details, saved with the account.
        self.source_fields = list(account.source_fields) if account is not None else []
        self.source_button.connect("clicked", self._show_source_details)
        source_box.append(self.source_button)
        imported = account is not None and bool(account.source_guid or account.source_type)
        if imported and account is not None:
            self.source_summary.set_text(account.source_type or "Unknown type")
        source_box.set_visible(imported)
        source_heading = Gtk.Label(label="GnuCash source", xalign=0)
        source_heading.set_visible(imported)
        grid.attach(source_heading, 0, row, 1, 1)
        grid.attach(source_box, 1, row, 1, 1)
        row += 1

        commodity_labels = ["(book/default)"] + [
            f"{commodity.mnemonic} ({commodity.namespace})" for commodity in self.commodities
        ]
        if account is not None and account.commodity not in self.commodity_handles:
            commodity_labels.append(f"Imported commodity ({account.commodity})")
            self.commodity_handles.append(account.commodity)
        self.commodity_picker = bounded_dropdown(commodity_labels)
        if account is not None and account.commodity:
            self.commodity_picker.set_selected(self.commodity_handles.index(account.commodity))
        self.commodity_picker.set_tooltip_text("Currency or security associated with this account")
        grid.attach(Gtk.Label(label="Commodity", xalign=0), 0, row, 1, 1)
        grid.attach(self.commodity_picker, 1, row, 1, 1)
        row += 1

        self.commodity_scu_entry = Gtk.Entry(placeholder_text="Commodity default")
        self.commodity_scu_entry.set_tooltip_text(
            "GnuCash account-specific smallest commodity unit (SCU); "
            "leave blank for the commodity default"
        )
        if account is not None and account.commodity_scu is not None:
            self.commodity_scu_entry.set_text(str(account.commodity_scu))
        self.commodity_scu_entry.connect("changed", self._validate)
        grid.attach(Gtk.Label(label="Commodity SCU", xalign=0), 0, row, 1, 1)
        grid.attach(self.commodity_scu_entry, 1, row, 1, 1)
        row += 1

        self.parent_picker = bounded_dropdown(
            [self._full_names.get(a.handle) or a.name for a in self.parents] or ["(none)"]
        )
        chosen = account.parent if account is not None else default_parent
        for index, candidate in enumerate(self.parents):
            if candidate.handle == chosen:
                self.parent_picker.set_selected(index)
                break
        grid.attach(Gtk.Label(label="Parent", xalign=0), 0, row, 1, 1)
        grid.attach(self.parent_picker, 1, row, 1, 1)
        row += 1

        self.code_entry = Gtk.Entry(placeholder_text="Optional")
        if account is not None:
            self.code_entry.set_text(account.code)
        grid.attach(Gtk.Label(label="Code", xalign=0), 0, row, 1, 1)
        grid.attach(self.code_entry, 1, row, 1, 1)
        row += 1

        self.description_entry = Gtk.Entry()
        if account is not None:
            self.description_entry.set_text(account.description)
        grid.attach(Gtk.Label(label="Description", xalign=0), 0, row, 1, 1)
        grid.attach(self.description_entry, 1, row, 1, 1)
        row += 1

        self.notes_view, notes_scroll = notes_view(72)
        self.notes_view.set_tooltip_text(
            "The account's notes. An import fills them from GnuCash and refreshes them only "
            "while you have not edited them here"
        )
        if account is not None and account.notes:
            self.notes_view.get_buffer().set_text(account.notes)
        grid.attach(
            Gtk.Label(label="Notes", xalign=0, valign=Gtk.Align.START),
            0,
            row,
            1,
            1,
        )
        grid.attach(notes_scroll, 1, row, 1, 1)
        row += 1

        self.group_entry = Gtk.Entry(placeholder_text="Investments:Plan A")
        self.group_entry.set_tooltip_text(
            "Colon-separated dashboard path; parent headings total their child groups"
        )
        if account is not None:
            self.group_entry.set_text(account.group)
        grid.attach(Gtk.Label(label="Dashboard group", xalign=0), 0, row, 1, 1)
        grid.attach(self.group_entry, 1, row, 1, 1)
        row += 1

        self.fsa_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.fsa_box.add_css_class("card")
        self.fsa_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        fsa_heading = Gtk.Label(label="FSA funding years", xalign=0)
        fsa_heading.add_css_class("summary-label")
        self.fsa_box.append(fsa_heading)
        fsa_note = Gtk.Label(
            label=(
                "Election availability is tracked separately from the ledger balance. "
                "Run-out allows explicitly assigned prior-year claims after year-end. "
                "A plan may have a carryover limit (unused election moves to the next "
                "year), a grace period (later services still use this year), or both."
            ),
            xalign=0,
            wrap=True,
        )
        fsa_note.add_css_class("dim")
        self.fsa_box.append(fsa_note)
        self.fsa_dependent_care = Gtk.CheckButton(
            label="Dependent care FSA",
            active=bool(account is not None and account.fsa.dependent_care),
        )
        self.fsa_dependent_care.set_tooltip_text(
            "Pays only what has been contributed so far; claims need no EOB; nothing carries over"
        )
        self.fsa_box.append(self.fsa_dependent_care)
        self.fsa_box.append(self.fsa_rows)
        add_fsa = Gtk.Button(label="Add funding year")
        add_fsa.connect("clicked", lambda *_: self._add_fsa_year_row())
        self.fsa_box.append(add_fsa)
        box.append(self.fsa_box)

        # How a sale's cost comes from a security's lots (Holdings and Cost Basis).
        self.cost_basis_box = Gtk.Box(spacing=8)
        self.cost_basis_box.append(Gtk.Label(label="Cost of shares sold", xalign=0))
        self.cost_basis_picker = bounded_dropdown(["First in, first out", "Average cost"])
        self.cost_basis_picker.set_tooltip_text(
            "First in, first out: a sale takes the oldest shares' cost. Average cost: "
            "each share sold costs the average of every share held."
        )
        if account is not None and account.investment.cost_basis_method == "average":
            self.cost_basis_picker.set_selected(1)
        self.cost_basis_box.append(self.cost_basis_picker)
        box.append(self.cost_basis_box)
        self._build_depreciation_controls(box, account)
        if account is not None:
            for funding_year in account.fsa.years:
                self._add_fsa_year_row(funding_year)

        self.placeholder_check = Gtk.CheckButton(label="Placeholder (holds no entries)")
        if account is not None:
            self.placeholder_check.set_active(account.placeholder)
        grid.attach(self.placeholder_check, 1, row, 1, 1)
        row += 1

        self.hidden_check = Gtk.CheckButton(label="Hidden")
        self.hidden_check.set_tooltip_text(
            "Hide this account from normal account lists unless hidden accounts are shown"
        )
        if account is not None:
            self.hidden_check.set_active(account.hidden)
        grid.attach(self.hidden_check, 1, row, 1, 1)
        row += 1

        if imported:
            # GnuCash is not the system of record: every imported field may be changed
            # here, and a re-import keeps the change (``gen.lib.imported``).
            self.source_summary.set_tooltip_text(
                "Imported from GnuCash; every field can be changed here, and a later "
                "import keeps your changes"
            )

        self.emergency_check = Gtk.CheckButton(label="Carry in emergency fund")
        self.emergency_check.set_tooltip_text(
            "Include recurring activity against this account when sizing the "
            "no-income emergency fund"
        )
        self.emergency_check.set_active(
            account.planning.emergency_fund is not False if account is not None else True
        )
        grid.attach(self.emergency_check, 1, row, 1, 1)
        row += 1

        self.opening_entry = Gtk.Entry(placeholder_text="0.00")
        self.opening_entry.set_sensitive(not editing)
        self.opening_entry.set_tooltip_text(
            "Posted against Opening Balances when the account is created"
        )
        grid.attach(Gtk.Label(label="Opening balance", xalign=0), 0, row, 1, 1)
        grid.attach(self.opening_entry, 1, row, 1, 1)

        self._build_loan_controls(box, account)
        self._build_card_controls(box, account)

        box.append(self.status)
        self._build_actions(box, account)
        # The form scrolls; its buttons stay on screen (dialog audit, #148).
        scroll_body(self)

        self._ready = True
        self._on_type_changed()
        self._validate()

    def _load_choices(self, account: Account | None) -> None:
        # Accounts and commodities through the book server (#358).
        book = book_server(self.db)
        records = book.accounts()
        self._full_names = {record.account.handle: record.full_name for record in records}
        all_accounts = [record.account for record in records]

        def by_name(item: Account) -> str:
            return self._full_names.get(item.handle, item.name)

        blocked_parents: set[str] = set()
        if account is not None:
            blocked_parents.add(account.handle)
            changed = True
            while changed:
                changed = False
                for candidate in all_accounts:
                    if (
                        candidate.handle not in blocked_parents
                        and candidate.parent in blocked_parents
                    ):
                        blocked_parents.add(candidate.handle)
                        changed = True
        self.parents = [a for a in all_accounts if a.handle not in blocked_parents]
        self.parents.sort(key=by_name)
        self.commodities = list(book.commodities())
        self.commodity_handles: list[str | None] = [None] + [
            commodity.handle for commodity in self.commodities
        ]
        self.assets = [
            a
            for a in all_accounts
            if a.account_class is AccountClass.ASSET and not a.is_root and not a.atype.is_cash_like
        ]
        self.assets.sort(key=by_name)
        current_payment = account.card.payment_account if account is not None else None
        self.payment_accounts = [
            a
            for a in all_accounts
            if a.atype.is_cash_like
            and not a.placeholder
            and (not a.hidden or hidden_accounts.shown() or a.handle == current_payment)
        ]
        self.payment_accounts.sort(key=by_name)

    def _build_depreciation_controls(self, box: Gtk.Box, account: Account | None) -> None:
        """How an ordinary asset (a car, furniture) loses value; nothing is posted."""
        terms = account.depreciation if account is not None else Depreciation()
        self.depreciation_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.depreciation_box.add_css_class("card")
        self.depreciates_check = Gtk.CheckButton(
            label="Loses value over time", active=terms.annual_rate > 0
        )
        self.depreciates_check.set_tooltip_text(
            "For a car, furniture, or appliances: net worth, the Dashboard, and the "
            "Projection use the reduced value; the register keeps what you paid"
        )
        self.depreciates_check.connect("toggled", self._on_depreciation_changed)
        self.depreciation_box.append(self.depreciates_check)
        self.depreciation_grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        proposed = terms.annual_rate or DEFAULT_DEPRECIATION
        self.depreciation_rate = Gtk.Entry(text=Depreciation.percent_text(proposed))
        self.depreciation_rate.set_tooltip_text(
            "The percent of what it is still worth that it loses each year. About 15 suits "
            "many cars; furniture and appliances often lose more"
        )
        self.stated_value = Gtk.Entry(placeholder_text="Optional")
        self.stated_value.set_tooltip_text(
            "If you know what it was worth on a date, it loses value from there instead"
        )
        if terms.stated_value is not None:
            self.stated_value.set_text(terms.stated_value.format())
        self.valued_on = attach_date_keys(Gtk.Entry(placeholder_text=date_hint("Date")))
        if terms.valued_on is not None:
            self.valued_on.set_text(shown_date(terms.valued_on))
        for row, (label, entry) in enumerate(
            (
                ("Percent a year", self.depreciation_rate),
                ("Known value", self.stated_value),
                ("Worth that on", self.valued_on),
            )
        ):
            entry.connect("changed", self._validate)
            self.depreciation_grid.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
            self.depreciation_grid.attach(entry, 1, row, 1, 1)
        self.depreciation_box.append(self.depreciation_grid)
        box.append(self.depreciation_box)
        self.depreciation_grid.set_sensitive(terms.annual_rate > 0)

    def _on_depreciation_changed(self, *_args) -> None:
        self.depreciation_grid.set_sensitive(self.depreciates_check.get_active())
        self._validate()

    def _depreciation(self) -> Depreciation:
        """What the form says; ValueError when it cannot be read."""
        if not self.depreciates_check.get_active():
            return Depreciation()
        try:
            text = self.depreciation_rate.get_text().strip().removesuffix("%")
            rate = Depreciation.rate_from_percent(parse_user_amount(text))
        except (ValueError, ArithmeticError):
            rate = Decimal(0)
        if not 0 < rate < 1:
            raise ValueError(_refusal("account.depreciation.rate.invalid"))
        value, when = self.stated_value.get_text().strip(), self.valued_on.get_text().strip()
        try:
            stated = Money(parse_user_amount(value)) if value else None
            valued_on = parse_date_text(when) if when else None
        except (ValueError, ArithmeticError):
            raise ValueError("enter a valid known value and date") from None
        if (stated is None) != (valued_on is None):
            raise ValueError(_refusal("account.depreciation.value.incomplete"))
        return Depreciation(rate, stated, valued_on)

    def _build_loan_controls(self, box: Gtk.Box, account: Account | None) -> None:
        self.loan_box = Gtk.Box(spacing=8)
        self.asset_picker = bounded_dropdown(
            ["(none)"] + [self._full_names.get(a.handle, a.name) for a in self.assets]
        )
        if account is not None and account.liability.linked_asset:
            for index, asset in enumerate(self.assets, start=1):
                if asset.handle == account.liability.linked_asset:
                    self.asset_picker.set_selected(index)
                    break
        self.loan_box.append(Gtk.Label(label="Secured on", xalign=0))
        self.loan_box.append(self.asset_picker)
        box.append(self.loan_box)

    def _build_card_controls(self, box: Gtk.Box, account: Account | None) -> None:
        self.card_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.card_box.add_css_class("card")
        self.full_check = Gtk.CheckButton(label="Cleared in full every month")
        self.full_check.set_active(account.card.pays_in_full if account is not None else True)
        self.full_check.connect("toggled", self._on_card_changed)
        self.card_box.append(self.full_check)

        card_grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        self.usual_entry = Gtk.Entry(placeholder_text="400.00")
        self.usual_entry.set_tooltip_text(
            "Carried as a scheduled estimate while a balance is outstanding"
        )
        if account is not None and account.card.usual_payment:
            self.usual_entry.set_text(f"{account.card.usual_payment.to_decimal():.2f}")
        card_grid.attach(Gtk.Label(label="Usual payment", xalign=0), 0, 0, 1, 1)
        card_grid.attach(self.usual_entry, 1, 0, 1, 1)

        self.day_spin = Gtk.SpinButton.new_with_range(1, 28, 1)
        if account is not None and account.card.payment_day:
            self.day_spin.set_value(account.card.payment_day)
        card_grid.attach(Gtk.Label(label="Payment day", xalign=0), 0, 1, 1, 1)
        card_grid.attach(self.day_spin, 1, 1, 1, 1)

        self.card_payment_picker = bounded_dropdown(
            ["(choose when recording payment)"]
            + [self._full_names.get(item.handle, item.name) for item in self.payment_accounts]
        )
        if account is not None and account.card.payment_account:
            for index, payment_account in enumerate(self.payment_accounts, start=1):
                if payment_account.handle == account.card.payment_account:
                    self.card_payment_picker.set_selected(index)
                    break
        card_grid.attach(Gtk.Label(label="Paid from", xalign=0), 0, 2, 1, 1)
        card_grid.attach(self.card_payment_picker, 1, 2, 1, 1)
        self.card_box.append(card_grid)
        box.append(self.card_box)

    def _build_actions(self, box: Gtk.Box, account: Account | None) -> None:
        delete = None
        if account is not None:
            delete = delete_button(
                f"the account {self._full_names.get(account.handle, account.name)}",
                lambda: self._on_delete(None),
            )
        self.save_button.connect("clicked", self._on_save)
        self.actions(box, dismiss="Cancel", primary=self.save_button, destructive=delete)

    # -------------------------------------------------------------- reactions

    def _show_source_details(self, _button) -> None:
        """The account's imported identity and its other GnuCash fields, each of which
        can be changed; the changes are saved with the account."""
        if self.account is None:
            return
        window = BoundedWindow(
            title="Imported account details",
            transient_for=self,
        )
        window.set_default_size(620, 420)
        box = window.frame("accounts")
        heading = Gtk.Label(label="Imported from GnuCash", xalign=0)
        heading.add_css_class("title-3")
        box.append(heading)
        identity = Gtk.Label(
            label=(
                f"Source GUID: {self.account.source_guid or '(not retained)'}\n"
                f"Source type: {self.account.source_type or '(unknown)'}"
            ),
            xalign=0,
            selectable=True,
        )
        box.append(identity)
        grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        entries: list[tuple[GnuCashAccountField, Gtk.Entry]] = []
        for row, field in enumerate(self.source_fields):
            label = Gtk.Label(label=f"{field.name} [{field.value_type}]", xalign=0)
            label.set_wrap(True)
            entry = Gtk.Entry(text=field.value, hexpand=True)
            entry.update_property([Gtk.AccessibleProperty.LABEL], [field.name])
            grid.attach(label, 0, row, 1, 1)
            grid.attach(entry, 1, row, 1, 1)
            entries.append((field, entry))
        if not entries:
            box.append(Gtk.Label(label="No other GnuCash fields were imported.", xalign=0))
        else:
            box.append(
                Gtk.Label(
                    label="Change any of these; they are saved with the account, and a "
                    "later import keeps your changes.",
                    xalign=0,
                    wrap=True,
                )
            )
        scroller = Gtk.ScrolledWindow(child=grid)
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        box.append(scroller)
        keep = Gtk.Button(label="Keep changes")

        def on_keep(*_args) -> None:
            self.source_fields = [
                replace(field, value=entry.get_text()) for field, entry in entries
            ]
            window.close()

        keep.connect("clicked", on_keep)
        window.actions(box, dismiss="Cancel", primary=keep)
        #: The open details window and its entries, for tests.
        self.details = (window, entries, keep)
        window.present()

    @property
    def selected_type(self) -> AccountType:
        return self.types[self.type_picker.get_selected()]

    def _add_fsa_year_row(self, funding_year: FsaFundingYear | None = None) -> None:
        # Two lines per year, so the plan rules do not widen the dialog.
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        dates = Gtk.Box(spacing=6)
        rules = Gtk.Box(spacing=6)
        row.append(dates)
        row.append(rules)
        start = attach_date_keys(Gtk.Entry(placeholder_text=date_hint("Start")))
        through = attach_date_keys(Gtk.Entry(placeholder_text=date_hint("Through")))
        election = Gtk.Entry(placeholder_text="Election")
        runout = attach_date_keys(Gtk.Entry(placeholder_text="Run-out through (optional)"))
        carryover = Gtk.Entry(placeholder_text="Carryover limit (optional)")
        carryover.set_tooltip_text(
            "The most unused election the plan carries into the next plan year"
        )
        grace = attach_date_keys(Gtk.Entry(placeholder_text="Grace through (optional)"))
        grace.set_tooltip_text("Services up to this date may still be claimed against this year")
        if funding_year is not None:
            start.set_text(shown_date(funding_year.start))
            through.set_text(shown_date(funding_year.through))
            election.set_text(f"{funding_year.election.to_decimal():.2f}")
            if funding_year.runout_through:
                runout.set_text(shown_date(funding_year.runout_through))
            if funding_year.carryover_limit is not None:
                carryover.set_text(f"{funding_year.carryover_limit.to_decimal():.2f}")
            if funding_year.grace_through:
                grace.set_text(shown_date(funding_year.grace_through))
        for line, widgets in (
            (dates, (start, through, election, runout)),
            (rules, (carryover, grace)),
        ):
            for widget in widgets:
                widget.connect("changed", self._validate)
                line.append(widget)
        remove = Gtk.Button(label="Remove")

        def remove_row(*_args) -> None:
            self.fsa_rows.remove(row)
            self._validate()

        remove.connect("clicked", remove_row)
        rules.append(remove)
        row._fsa_fields = (start, through, election, runout, carryover, grace)
        self.fsa_rows.append(row)
        self._validate()

    def _fsa_year_values(self) -> list[FsaFundingYear]:

        years: list[FsaFundingYear] = []
        child = self.fsa_rows.get_first_child()
        while child is not None:
            start, through, election, runout, carryover, grace = child._fsa_fields
            carryover_text = carryover.get_text().strip()
            grace_text = grace.get_text().strip()
            years.append(
                FsaFundingYear(
                    parse_date_text(start.get_text().strip()),
                    parse_date_text(through.get_text().strip()),
                    Money(parse_user_amount(election.get_text().strip())),
                    parse_date_text(runout.get_text().strip())
                    if runout.get_text().strip()
                    else None,
                    carryover_limit=(
                        Money(parse_user_amount(carryover_text)) if carryover_text else None
                    ),
                    grace_through=parse_date_text(grace_text) if grace_text else None,
                )
            )
            child = child.get_next_sibling()
        years.sort(key=lambda year: year.start)
        for earlier, later in zip(years, years[1:], strict=False):
            if later.start <= earlier.through:
                raise ValueError("FSA funding years cannot overlap")
        return years

    def _on_type_changed(self, *_args) -> None:
        """Only show fields that mean something for the selected account type."""
        if not self._ready:
            return
        account_type = self.selected_type
        self.fsa_box.set_visible(account_type is AccountType.FSA)
        self.cost_basis_box.set_visible(
            account_type in {AccountType.INVESTMENT, AccountType.RETIREMENT}
        )
        self.depreciation_box.set_visible(account_type is AccountType.ASSET)
        self.loan_box.set_visible(account_type is AccountType.LOAN)
        self.card_box.set_visible(account_type is AccountType.CREDIT)
        self._on_card_changed()
        self._refresh_emergency_control()
        self._validate()

    def _on_card_changed(self, *_args) -> None:
        if not self._ready:
            return
        carrying = not self.full_check.get_active()
        self.usual_entry.set_sensitive(carrying)
        self.day_spin.set_sensitive(True)
        self._refresh_emergency_control()

    def _refresh_emergency_control(self) -> None:
        if not self._ready:
            return
        eligible = self.selected_type.supports_emergency_fund and not (
            self.selected_type is AccountType.CREDIT and self.full_check.get_active()
        )
        self.emergency_check.set_visible(eligible)

    def _validate(self, *_args) -> None:
        if not self._ready:
            return
        problems = []
        if not self.name_entry.get_text().strip():
            problems.append("give it a name")
        if not self.parents:
            problems.append("this book has no parent account to hang it from")
        scu_text = self.commodity_scu_entry.get_text().strip()
        if scu_text:
            try:
                if int(scu_text) <= 0:
                    problems.append("commodity SCU must be a positive integer")
            except ValueError:
                problems.append("commodity SCU must be a positive integer")
        if self.selected_type is AccountType.FSA:
            try:
                self._fsa_year_values()
            except (ValueError, InvalidOperation, ArithmeticError) as exc:
                problems.append(str(exc))
        if self.selected_type is AccountType.ASSET:
            try:
                self._depreciation()
            except ValueError as exc:
                problems.append(str(exc))
        self.status.set_text("; ".join(problems).capitalize())
        self.save_button.set_sensitive(not problems)

    # ----------------------------------------------------------------- saving

    def build(self) -> Account:
        account = Account.from_dict(self.account.serialize()) if self.account else Account()
        account.name = self.name_entry.get_text().strip()
        account.atype = self.selected_type
        account.code = self.code_entry.get_text().strip()
        account.description = self.description_entry.get_text().strip()
        account.source_fields = list(self.source_fields)
        notes_buffer = self.notes_view.get_buffer()
        notes_start, notes_end = notes_buffer.get_bounds()
        account.notes = notes_buffer.get_text(notes_start, notes_end, True).strip()
        commodity_index = self.commodity_picker.get_selected()
        account.commodity = self.commodity_handles[commodity_index]
        scu_text = self.commodity_scu_entry.get_text().strip()
        account.commodity_scu = int(scu_text) if scu_text else None
        account.group = self.group_entry.get_text().strip()
        if account.atype is AccountType.FSA:
            account.fsa.years = self._fsa_year_values()
            account.fsa.dependent_care = self.fsa_dependent_care.get_active()
        if account.atype in {AccountType.INVESTMENT, AccountType.RETIREMENT}:
            account.investment.cost_basis_method = COST_BASIS_METHODS[
                self.cost_basis_picker.get_selected()
            ]
        if account.atype is AccountType.ASSET:
            account.depreciation = self._depreciation()
        account.placeholder = self.placeholder_check.get_active()
        account.hidden = self.hidden_check.get_active()
        if self.parents:
            account.parent = self.parents[self.parent_picker.get_selected()].handle

        index = self.asset_picker.get_selected()
        account.liability.linked_asset = (
            self.assets[index - 1].handle
            if account.atype is AccountType.LOAN and index > 0
            else None
        )

        if account.atype is AccountType.CREDIT:
            account.card.pays_in_full = self.full_check.get_active()
            text = self.usual_entry.get_text().strip()
            try:
                account.card.usual_payment = Money(parse_user_amount(text)) if text else None
            except (ValueError, InvalidOperation, ArithmeticError):
                account.card.usual_payment = None
            account.card.payment_day = int(self.day_spin.get_value())
            payment_index = self.card_payment_picker.get_selected()
            account.card.payment_account = (
                self.payment_accounts[payment_index - 1].handle if payment_index > 0 else None
            )
        else:
            account.card.payment_account = None
        if account.emergency_fund_eligible:
            account.planning.emergency_fund = self.emergency_check.get_active()
        return account

    def _on_save(self, _button) -> None:
        account = self.build()
        opening = self.opening_entry.get_text().strip()
        try:
            opening_value = Money(parse_user_amount(opening)) if opening else None
        except (ValueError, InvalidOperation, ArithmeticError):
            self.status.set_text("Enter a valid opening balance.")
            self.status.add_css_class("negative")
            return
        try:
            book_server(self.db).save_account(
                SaveAccount(
                    account,
                    existing_handle=account.handle if self.editing else None,
                    opening_balance=opening_value if not self.editing else None,
                    opening_date=date.today(),
                    source=self.account,
                ),
            )
        except ApiError as error:
            self.status.set_text(str(error))
            self.status.add_css_class("negative")
            return
        self.close()

    def _on_delete(self, _button) -> None:
        if not self.editing or self.account is None:
            return
        try:
            book_server(self.db).delete_account(self.account.handle)
        except ApiError as error:
            self.status.set_text(str(error))
            self.status.add_css_class("negative")
            return
        self.close()
