"""Create a scheduled transaction, or a planning-only estimate.

The two are the same object with one flag between them, and the dialog says so
plainly rather than hiding it: a *commitment* is posted to the ledger when it falls
due, while an *estimate* shapes plans and forecasts and is never posted. Choosing
wrongly is the difference between a forecast and a fabricated ledger, so the choice
is made explicitly here rather than inferred.

The recurrence controls are the ones that change which month a payment lands in --
frequency, interval, start date, and weekend adjustment. Those are the settings a
cash-flow forecast is actually sensitive to.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import date

from ...api import ApiError
from ...api.local import book_server
from ...gen.lib import (
    FormulaError,
    Money,
    PeriodType,
    Recurrence,
    ScheduledSplit,
    ScheduledTransaction,
    ScheduleGrowthPolicy,
    WeekendAdjust,
    evaluate,
    occurrence_preview,
)
from ...gen.lib.schedule_versions import change_timeline, shown_schedule
from ...gen.services import (
    FixedScheduleInput,
    FormulaScheduleInput,
    SaveFixedSchedule,
    ShownCurrent,
)
from .. import hidden_accounts
from ..gi_setup import Gtk
from ..remote_book import OpenBook
from ..split_sheet import SplitSheet
from ..version_sheet import VersionSheet
from ..widgets.bounded import BoundedWindow, notes_view
from ..widgets.choice import bounded_dropdown
from ..widgets.date_entry import attach_date_keys, date_hint, parse_date_text, shown_date
from ..widgets.editor_parts import DocumentsPage, SplitsPanel
from ..widgets.form_pages import FormGrid, FormPages
from ..widgets.frequency import FrequencyPicker
from ..widgets.schedule_timeline import (
    DateListEditor,
)
from ..widgets.transaction_editor import MORE
from ..widgets.versions_editor import VersionsEditor, version_label

__all__ = ["FUTURE_CHANGES", "ScheduleDialog", "update_schedule_pages"]

#: The page of changes from a date onward; its tab counts what it holds (#383).
FUTURE_CHANGES = "Future changes"


def update_schedule_pages(dialog) -> None:
    """Count a schedule editor's future changes on their tab, and show investment
    activity only for an investment or retirement account or once chosen (#383).

    Shared by the schedule and scenario schedule editors, whose fields match.
    """
    # Earlier changes are folded away and not counted with those to come.
    dialog.pages.set_count(
        FUTURE_CHANGES, len(dialog.versions_editor) + len(dialog.skipped_editor.values())
    )
    if getattr(dialog, "category", None) is None:
        return  # investment activity is a column of the split grid
    accounts = dialog._accounts
    investing = any(
        index < len(accounts) and accounts[index].atype.is_investment
        for index in (dialog.category.get_selected(), dialog.funding.get_selected())
    )
    shown = investing or dialog.investment_activity.get_selected() != 0
    dialog.investment_activity.set_visible(shown)
    if dialog.investment_activity_label is not None:
        dialog.investment_activity_label.set_visible(shown)


_WEEKEND = [
    ("Leave on the day", WeekendAdjust.NONE),
    ("Move to the Friday before", WeekendAdjust.PREVIOUS),
    ("Move to the Monday after", WeekendAdjust.NEXT),
]

_GROWTH_POLICIES = [
    ("Automatic from schedule contents", ScheduleGrowthPolicy.AUTO),
    ("No growth - fixed nominal amount", ScheduleGrowthPolicy.NONE),
    ("Income growth", ScheduleGrowthPolicy.INCOME),
    ("Expense inflation", ScheduleGrowthPolicy.INFLATION),
]


class ScheduleDialog(BoundedWindow):
    """Enter a recurring transaction.

    The scenario schedule editor (``scenario_schedule_dialog``) is this editor for
    an estimate that is never posted: :attr:`POSTS` false leaves out what only a
    posting carries or needs.
    """

    #: Whether what is edited posts to the ledger: its kind, number, notes, tags,
    #: documents, automatic posting, and days in advance are only for one that does.
    POSTS = True
    #: Whether a saved schedule's main form shows its current transaction, with the
    #: changes to come under Future changes and those already entered folded away
    #: under Earlier changes (``schedule_versions.change_timeline``). A scenario's
    #: estimate is never entered, and its editor lists every change as before.
    SHOWS_CURRENT = True

    def __init__(
        self,
        parent: Gtk.Window | None,
        db: OpenBook,
        source: ScheduledTransaction | None = None,
        read_only_reason: str | None = None,
        creating: bool = False,
        repeats_after: date | None = None,
    ) -> None:
        """``repeats_after`` is the date of the recorded transaction a new schedule
        is made from: its first due date follows the frequency (#517)."""
        self.creating = source is None or creating
        self._repeats_after = repeats_after
        #: The first due date last worked out from the frequency; one typed over it
        #: is kept. None until the source is loaded, and for any other schedule.
        self._proposed: Recurrence | None = None
        super().__init__(
            title=(
                "Scheduled transaction details"
                if source is not None and read_only_reason
                else "New scheduled transaction"
                if self.creating
                else "Edit scheduled transaction"
            ),
            transient_for=parent,
        )
        self.db = db
        self.source = source
        self.read_only_reason = read_only_reason
        self._formula_mode = bool(
            source is not None
            and read_only_reason is None
            and any(split.formula for split in source.splits)
        )
        #: The saved schedule's changes by time, and the schedule as the main form
        #: shows it (the current transaction's legs); None for a new schedule.
        self.timeline = (
            change_timeline(source, date.today(), fixed=not self._formula_mode)
            if source is not None
            and self.SHOWS_CURRENT
            and not self.creating
            and read_only_reason is None
            else None
        )
        self._shown = (
            shown_schedule(source, self.timeline)
            if source is not None and self.timeline is not None
            else source
        )
        self.set_default_size(760, 640)
        self._load_choices(source)

        box, content = self._build_shell()
        # The fields most schedules need first; the rest a tab away (#383). Its
        # splits and its tags and documents are the transaction editor's own parts.
        self.pages = FormPages()
        content.append(self.pages)
        basics = self.pages.page("Basics")
        more = self.pages.page(MORE) if self.POSTS else None
        changes = self.pages.page(FUTURE_CHANGES)
        advanced = self.pages.page("Advanced")
        self._build_transaction_fields(basics, advanced)
        if more is not None:
            self._build_documents(more)
        # The splits stay in sight beneath the pages, as in the transaction editor.
        self._build_splits(box)
        # Timeline editors before the recurrence: its signals validate them.
        self._build_timeline_fields(changes)
        self._build_recurrence_fields(basics, advanced)
        self._build_supplemental_content(content)
        self._build_actions(box, read_only_reason)
        self._load_initial_state(source, read_only_reason, self.pages)

    def _load_choices(self, source: ScheduledTransaction | None) -> None:
        referenced = {split.account for split in source.splits} if source is not None else set()
        # Accounts and their names through the book server (#358).
        records = book_server(self.db).accounts()
        self._by_handle = {record.account.handle: record.account for record in records}
        self._full_names = {record.account.handle: record.full_name for record in records}
        chosen = sorted(
            (
                record
                for record in records
                if not record.account.is_root
                and not record.account.placeholder
                and (
                    not record.account.hidden
                    or hidden_accounts.shown()
                    or record.account.handle in referenced
                )
            ),
            key=lambda record: record.full_name,
        )
        self._accounts = [record.account for record in chosen]
        self._names = [
            f"{record.full_name} (hidden)" if record.account.hidden else record.full_name
            for record in chosen
        ]

    def _build_shell(self) -> tuple[Gtk.Box, Gtk.Box]:
        box = self.frame("scheduled")

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.content_scroller = Gtk.ScrolledWindow(child=content)
        self.content_scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.content_scroller.set_vexpand(True)
        self.content_scroller.set_min_content_height(220)
        box.append(self.content_scroller)
        return box, content

    def _build_transaction_fields(self, basics: FormGrid, advanced: FormGrid) -> None:
        self.name_entry = Gtk.Entry(placeholder_text="Rent")
        self.name_entry.connect("changed", self._validate)
        basics.add("Name", self.name_entry)
        if self.POSTS:
            self._build_posting_fields(basics)

        # Defaults set once and rarely revisited (#383).
        self.growth_policy = bounded_dropdown([label for label, _policy in _GROWTH_POLICIES])
        self.growth_policy.set_tooltip_text(
            "Automatic uses income growth when a schedule contains income and "
            "expense inflation for expense-only schedules. A schedule with formula "
            "legs (a loan payment) grows only its fixed legs, such as escrow; the "
            "paying leg pays the difference."
        )
        advanced.add("Projection growth", self.growth_policy)

    def _build_posting_fields(self, basics: FormGrid) -> None:
        self.kind = bounded_dropdown(
            [
                "Commitment - posted to the ledger when due",
                "Estimate - shapes plans only, never posted",
            ]
        )
        basics.add("Kind", self.kind)
        # Choosing the kind checks the form again, as every other field does.
        self.kind.connect("notify::selected", self._validate)

        # What every posting carries, as a transaction's Entry page has them.
        self.num_entry = Gtk.Entry(placeholder_text="Cheque or reference")
        basics.add("Number", self.num_entry)
        self.notes_view, notes_scroll = notes_view()
        basics.add("Notes", notes_scroll)

    def _build_documents(self, more: FormGrid) -> None:
        """Tags and documents, as a transaction's are; every posting carries them."""
        source = self.source
        book = book_server(self.db)
        stored = None
        if source is not None and not self.creating:
            try:
                stored = book.find_schedule(source.handle)
            except ApiError:
                stored = None
        self.docs = DocumentsPage(
            more,
            book,
            "schedule",
            stored,
            folder=book.transaction_editor(None).folder,
            on_count=self._count_more,
            on_error=self._document_error,
            on_changed=lambda _changed: None,
        )
        if source is not None:
            # A draft from Make scheduled… brings its transaction's tags.
            self.docs.tags_entry.set_text(", ".join(source.tags))
        self.tags_entry = self.docs.tags_entry
        self._count_more()

    def _count_more(self) -> None:
        if hasattr(self, "docs"):
            self.pages.set_count(MORE, self.docs.count())

    def _document_error(self, text: str) -> bool:
        if hasattr(self, "status"):
            self.status.set_text(text)
        return False

    def _build_splits(self, box: Gtk.Box) -> None:
        """The splits on the register's grid, as the transaction editor shows them.

        A formula schedule's legs are on it too, a formula typed in an amount column
        as a version's is (``VersionSheet``): a loan payment's ``ipmt`` and ``ppmt``
        legs beside its escrow, a fixed amount changed as the escrow changes."""
        book = book_server(self.db)
        context = book.transaction_editor(None)
        sheet_kind = VersionSheet if self._formula_mode else SplitSheet
        self.sheet = sheet_kind(
            self.db,
            book.accounts(),
            security_accounts=context.security_accounts,
            transaction=None,
            # Its amount columns named for its first split, as a stored transaction's are.
            account=(
                self.source.splits[0].account
                if self.source is not None and self.source.splits
                else None
            ),
            currency=self._stored_currency(),
        )
        self.sheet.on_enter = lambda: False
        self.sheet.on_escape = self.close
        if isinstance(self.sheet, VersionSheet):
            self.sheet.NOUN = "schedule"
            assert self._shown is not None
            self.sheet.load(self._shown.splits)
        elif self._shown is not None:
            self.sheet.schedule_lines(self._shown)
        self.splits_panel = SplitsPanel(self.sheet, self._validate)
        self.grid = self.splits_panel.grid
        self.detail_toggle = self.splits_panel.detail_toggle
        box.append(self.splits_panel)

    def _build_timeline_fields(self, changes: FormGrid) -> None:
        changes.note(
            "Versions of the whole transaction: from a date on, on one date, or in a "
            "month every year. Most schedules need none."
        )
        self.versions_editor = VersionsEditor(
            self.db,
            book_server(self.db).accounts(),
            self._validate,
            self._versions_draft,
            currency=self._stored_currency(),
        )
        changes.add("Versions", self.versions_editor)
        self.skipped_editor = DateListEditor(
            self._validate, "Add skipped occurrence", self._occurrence_options
        )
        changes.add("Skip occurrences", self.skipped_editor)
        self._build_earlier_changes(changes)

    def _build_earlier_changes(self, changes: FormGrid) -> None:
        """The changes already entered, folded away: the template once a version
        replaced it, earlier versions, and earlier skipped dates. Each stays
        editable; saving a change to one asks first (:meth:`_on_save`)."""
        self.template_sheet: VersionSheet | None = None
        self.earlier_editor: VersionsEditor | None = None
        self.earlier_skipped_editor: DateListEditor | None = None
        self.earlier_expander: Gtk.Expander | None = None
        timeline = self.timeline
        if timeline is None:
            return
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        entered = getattr(self.source, "last_posted", None)
        note = Gtk.Label(
            label=(
                (f"Occurrences through {shown_date(entered)} are entered. " if entered else "")
                + "The plan keeps these for the dates they covered. Changing one changes "
                "the plan's figures for those dates; transactions already entered stay "
                "as they are."
            ),
            xalign=0,
            wrap=True,
        )
        note.add_css_class("dim-label")
        box.append(note)
        accounts = book_server(self.db).accounts()
        if timeline.current is not None:
            assert self.source is not None
            until = timeline.template_until
            box.append(
                Gtk.Label(
                    label=(
                        f"Original, in force until {shown_date(until)}" if until else "Original"
                    ),
                    xalign=0,
                )
            )
            self.template_sheet = VersionSheet(self.db, accounts, currency=self._stored_currency())
            self.template_sheet.NOUN = "schedule"
            self.template_sheet.load(self.source.splits)
            box.append(SplitsPanel(self.template_sheet, self._validate))
        self.earlier_editor = VersionsEditor(
            self.db,
            accounts,
            self._validate,
            self._versions_draft,
            currency=self._stored_currency(),
            adding=False,
        )
        self.earlier_editor.set_versions(timeline.earlier)
        box.append(self.earlier_editor)
        self.earlier_skipped_editor = DateListEditor(
            self._validate, "Add skipped occurrence", self._occurrence_options
        )
        box.append(self.earlier_skipped_editor)
        held = (
            len(timeline.earlier)
            + len(timeline.earlier_skips)
            + (1 if timeline.current is not None else 0)
        )
        self.earlier_expander = Gtk.Expander(
            label=f"Earlier changes ({held})" if held else "Earlier changes"
        )
        self.earlier_expander.set_child(box)
        changes.wide(self.earlier_expander)

    def _all_versions(self) -> list | None:
        """Every version as typed, to come and earlier; None when one cannot be read."""
        future = self.versions_editor.values()
        earlier = self.earlier_editor.values() if self.earlier_editor is not None else []
        if future is None or earlier is None:
            return None
        return [*future, *earlier]

    def _shown_current(self) -> ShownCurrent | None:
        """What the main form showed, for the book server to place an edit of it."""
        timeline = self.timeline
        if timeline is None or not timeline.places_edits:
            return None
        template = None
        if self.template_sheet is not None:
            template = self.template_sheet.legs(quiet=True)
            if template is None:
                raise ValueError(f"Original: {self.template_sheet.problem or 'check its legs.'}")
        return ShownCurrent(
            start=timeline.current.start if timeline.current is not None else None,
            template=tuple(template) if template is not None else None,
        )

    def _versions_draft(self) -> ScheduledTransaction | None:
        """The schedule as the form describes it now, for a new version to start
        from; None when it cannot be read."""
        try:
            return self.build()
        except (ApiError, ValueError, AssertionError):
            return ScheduledTransaction.from_dict(self.source.serialize()) if self.source else None

    def _build_recurrence_fields(self, basics: FormGrid, advanced: FormGrid) -> None:
        # Every N days, weeks, months, or years (#370): any interval GnuCash
        # imports is an ordinary choice, not an uneditable "imported rule".
        self.frequency = FrequencyPicker(PeriodType.MONTH, 1)
        self.frequency.connect_changed(self._frequency_changed)
        basics.add("Frequency", self.frequency)

        self.start_entry = attach_date_keys(Gtk.Entry(text=shown_date(date.today().replace(day=1))))
        self.start_entry.connect("changed", self._recurrence_changed)
        basics.add("First due", self.start_entry)

        self.ends = bounded_dropdown(["Never", "On date", "After occurrences"])
        self.ends.connect("notify::selected", self._recurrence_changed)
        basics.add("Ends", self.ends)

        self.end_entry = attach_date_keys(Gtk.Entry(placeholder_text=date_hint()))
        self.end_entry.connect("changed", self._recurrence_changed)
        basics.add("End date", self.end_entry)

        self.count_entry = Gtk.Entry(placeholder_text="12")
        self.count_entry.connect("changed", self._recurrence_changed)
        basics.add("Occurrences", self.count_entry)

        if self.POSTS:
            self.enabled_check = Gtk.CheckButton(label="Active — include in upcoming and plans")
            self.enabled_check.set_active(True)
            basics.add(None, self.enabled_check)

        self.weekend = bounded_dropdown([w[0] for w in _WEEKEND])
        self.weekend.connect("notify::selected", self._recurrence_changed)
        self.weekend.set_tooltip_text(
            "A payment moved off a weekend can land in a different month, which "
            "changes the forecast for both."
        )
        advanced.add("If it falls on a weekend", self.weekend)
        if self.POSTS:
            self._build_posting_timing(advanced)

    def _build_posting_timing(self, advanced: FormGrid) -> None:
        self.auto_check = Gtk.CheckButton(label="Post automatically once the date arrives")
        advanced.add(None, self.auto_check)

        # GnuCash's create and remind in advance (#352).
        self.advance_spin = Gtk.SpinButton.new_with_range(0, 999, 1)
        self.advance_spin.set_tooltip_text(
            "Days before its date that an occurrence joins the due review to be "
            "entered (an automatic schedule posts it then)"
        )
        self.advance_spin.update_property([Gtk.AccessibleProperty.LABEL], ["Enter in advance"])
        advanced.add("Enter in advance (days)", self.advance_spin)
        self.remind_spin = Gtk.SpinButton.new_with_range(0, 999, 1)
        self.remind_spin.set_tooltip_text(
            "Days before its date that an occurrence joins the due review as a reminder"
        )
        self.remind_spin.update_property([Gtk.AccessibleProperty.LABEL], ["Remind in advance"])
        advanced.add("Remind in advance (days)", self.remind_spin)

    def _build_supplemental_content(self, content: Gtk.Box) -> None:
        self.formula_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.formula_box.set_visible(False)
        content.append(self.formula_box)

        self.details = Gtk.Label(xalign=0, yalign=0, wrap=True, selectable=True)
        self.details.set_visible(False)
        content.append(self.details)

        self.preview = Gtk.Label(xalign=0, wrap=True)
        self.preview.add_css_class("dim")
        content.append(self.preview)

    def _build_actions(self, box: Gtk.Box, read_only_reason: str | None) -> None:
        self.status = Gtk.Label(xalign=0)
        box.append(self.status)

        self.save_button = Gtk.Button(label="Save")
        self.save_button.set_sensitive(False)
        self.save_button.connect("clicked", self._on_save)
        self.button_box = self.actions(
            box, dismiss="Close" if read_only_reason else "Cancel", primary=self.save_button
        )

    def _load_initial_state(
        self,
        source: ScheduledTransaction | None,
        read_only_reason: str | None,
        grid: Gtk.Widget,
    ) -> None:
        if source is not None and read_only_reason:
            grid.set_visible(False)
            self.splits_panel.set_visible(False)
            self.preview.set_visible(False)
            self.details.set_text(self._detail_text(source, read_only_reason))
            self.details.set_visible(True)
            self.save_button.set_visible(False)
            self.status.set_text(
                "Read-only: this schedule is preserved exactly as imported/stored."
            )
        else:
            if source is not None:
                if self._formula_mode:
                    # Loading recurrence controls emits validation callbacks. Build
                    # the variables first so those callbacks never observe a
                    # half-constructed dialog.
                    self._build_formula_variables(source)
                self._load_source(source)
            self._validate()

    def _detail_text(self, source: ScheduledTransaction, reason: str) -> str:
        """Return a lossless human-readable summary for an unsupported schedule."""
        recurrence = source.recurrence
        lines = [
            reason,
            "",
            f"Name: {source.name}",
            f"Description: {source.description}",
            *(
                [
                    f"Kind: {'Estimate' if source.placeholder else 'Commitment'}",
                    f"Enabled: {'yes' if source.enabled else 'no'}",
                    f"Automatic posting: {'yes' if source.auto_create else 'no'}",
                    f"Enter in advance: {source.advance_days} day(s)",
                    f"Remind in advance: {source.remind_days} day(s)",
                ]
                if self.POSTS
                else []
            ),
            f"Currency: {self._stored_currency() or '(book/default)'}",
            f"Recurrence: {recurrence.describe()}",
            f"First due: {shown_date(recurrence.start)}",
            f"End date: {shown_date(recurrence.end) if recurrence.end else '(none)'}",
            (f"Occurrence limit: {recurrence.count if recurrence.count is not None else '(none)'}"),
            (
                "Day of month: "
                f"{recurrence.day_of_month if recurrence.day_of_month is not None else '(default)'}"
            ),
            (
                "Second day of month: "
                + (
                    str(recurrence.second_day_of_month)
                    if recurrence.second_day_of_month is not None
                    else "(none)"
                )
            ),
            f"Weekend adjustment: {recurrence.weekend_adjust.value}",
            *(
                [
                    "Last posted: "
                    + (shown_date(source.last_posted) if source.last_posted else "(none)")
                ]
                if self.POSTS
                else []
            ),
            "",
            "Splits:",
        ]
        for index, split in enumerate(source.splits, 1):
            account_name = self._full_names.get(split.account, split.account)
            value = f"formula {split.formula!r}" if split.formula else str(split.amount or Money(0))
            purpose = split.planning_flow.label if split.planning_flow is not None else "(none)"
            activity = (
                split.investment_activity.label
                if split.investment_activity is not None
                else "(none)"
            )
            memo = split.memo or "(none)"
            lines.append(
                f"  {index}. {account_name}: {value}; planning purpose {purpose}; "
                f"investment activity {activity}; memo {memo}"
            )
        if source.variables:
            lines.extend(["", "Formula variables:"])
            lines.extend(f"  {key} = {value}" for key, value in sorted(source.variables.items()))
        if source.versions:
            lines.extend(["", "Versions:"])
            for version in source.versions:
                lines.append(f"  {version_label(version)}:")
                lines.extend(
                    f"    {self._full_names.get(leg.account, leg.account)}: "
                    + (f"formula {leg.formula!r}" if leg.formula else str(leg.amount or Money(0)))
                    for leg in version.splits
                )
        if source.skipped:
            lines.extend(["", "Skipped occurrences:"])
            lines.extend(f"  {shown_date(when)}" for when in source.skipped)
        if getattr(source, "source_recurrence", None) is not None:
            lines.extend(["", "Original source recurrence:", f"  {source.source_recurrence}"])
        return "\n".join(lines)

    def _load_basics(self, source: ScheduledTransaction) -> None:
        """What the fixed and the formula form both show: its name, growth,
        recurrence, and, for one that posts, how and when it posts."""
        self.name_entry.set_text(source.name)
        self.growth_policy.set_selected(
            next(
                index
                for index, (_label, policy) in enumerate(_GROWTH_POLICIES)
                if policy is source.growth_policy
            )
        )
        self.frequency.set_value(source.recurrence.period, source.recurrence.interval)
        self.start_entry.set_text(shown_date(source.recurrence.start))
        if source.recurrence.end is not None:
            self.ends.set_selected(1)
            self.end_entry.set_text(shown_date(source.recurrence.end))
        elif source.recurrence.count is not None:
            self.ends.set_selected(2)
            self.count_entry.set_text(str(source.recurrence.count))
        for index, (_label, adjustment) in enumerate(_WEEKEND):
            if source.recurrence.weekend_adjust is adjustment:
                self.weekend.set_selected(index)
                break
        if self.POSTS:
            self.kind.set_selected(1 if source.placeholder else 0)
            self.num_entry.set_text(source.num)
            self.notes_view.get_buffer().set_text(source.notes)
            self.enabled_check.set_active(source.enabled)
            self.auto_check.set_active(source.auto_create)
            self.advance_spin.set_value(source.advance_days)
            self.remind_spin.set_value(source.remind_days)

    def _build_formula_variables(self, source: ScheduledTransaction) -> None:
        """The named values its formulas use (a loan's principal and rate), typed as
        ``name=value; other=value``."""
        self.formula_box.set_visible(True)
        heading = Gtk.Label(label="Formula variables", xalign=0)
        heading.add_css_class("heading")
        self.formula_box.append(heading)
        note = Gtk.Label(
            label=(
                "A leg's amount may be a formula, typed in either amount column, such as "
                "ipmt(rate/12, period, 360, principal); the rest are fixed amounts, such "
                "as an escrow payment. The legs must balance on the next occurrence."
            ),
            xalign=0,
            wrap=True,
        )
        note.add_css_class("dim")
        self.formula_box.append(note)
        self.formula_variables_entry = Gtk.Entry()
        self.formula_variables_entry.set_placeholder_text("name=value; other=value")
        self.formula_variables_entry.set_text(
            "; ".join(f"{key}={value}" for key, value in sorted(source.variables.items()))
        )
        self.formula_variables_entry.update_property(
            [Gtk.AccessibleProperty.LABEL], ["Formula variables"]
        )
        self.formula_variables_entry.connect("changed", self._validate)
        self.formula_box.append(self.formula_variables_entry)

    def _formula_variables(self) -> dict[str, str] | None:
        """Parse the compact ``name=value`` formula-variable editor."""
        text = self.formula_variables_entry.get_text().strip()
        if not text:
            return {}
        variables: dict[str, str] = {}
        for item in text.split(";"):
            if "=" not in item:
                return None
            name, value = (part.strip() for part in item.split("=", 1))
            if not re.fullmatch(r"[A-Za-z_]\w*", name) or not value:
                return None
            try:
                evaluate(value, {})
            except FormulaError:
                return None
            variables[name] = value
        return variables

    def _load_source(self, source: ScheduledTransaction) -> None:
        """Populate the editor from the schedule; its splits are on the grid
        already (``_build_splits``)."""
        self._load_basics(source)
        if self.timeline is not None:
            assert self.earlier_skipped_editor is not None
            self.earlier_skipped_editor.set_values(list(self.timeline.earlier_skips))
            self.skipped_editor.set_values(list(self.timeline.future_skips))
            self.versions_editor.set_versions(self.timeline.future)
        else:
            self.skipped_editor.set_values(source.skipped)
            self.versions_editor.set_versions(source.versions)
        if self._repeats_after is not None:
            self._proposed = source.recurrence

    # ------------------------------------------------------------- validation

    def _recurrence(self) -> Recurrence | None:
        try:
            start = parse_date_text(self.start_entry.get_text().strip())
        except ValueError:
            return None
        period, interval = self.frequency.value()
        end = None
        count = None
        if period is not PeriodType.ONCE:
            if self.ends.get_selected() == 1:
                try:
                    end = parse_date_text(self.end_entry.get_text().strip())
                except ValueError:
                    return None
                if end < start:
                    return None
            elif self.ends.get_selected() == 2:
                try:
                    count = int(self.count_entry.get_text().strip())
                except ValueError:
                    return None
                if count < 1:
                    return None
        day_of_month = None
        second_day_of_month = None
        if self._proposed is not None:
            # The days worked out with the first due date, unless another was typed.
            if start == self._proposed.start:
                period = self._proposed.period
                day_of_month = self._proposed.day_of_month
                second_day_of_month = self._proposed.second_day_of_month
        elif (
            self.source is not None
            and period is self.source.recurrence.period
            and interval == self.source.recurrence.interval
        ):
            # Imported GnuCash rules can carry recurrence details that are not
            # separate controls in the simple editor (notably end-of-month and
            # semi-month firing days).  Preserve them whenever the user keeps the
            # same recurrence kind so editing another field is lossless.
            day_of_month = self.source.recurrence.day_of_month
            second_day_of_month = self.source.recurrence.second_day_of_month
        return Recurrence(
            period=period,
            interval=interval,
            start=start,
            end=end,
            count=count,
            day_of_month=day_of_month,
            second_day_of_month=second_day_of_month,
            weekend_adjust=_WEEKEND[self.weekend.get_selected()][1],
        )

    def _occurrence_options(self) -> list[date]:
        recurrence = self._recurrence()
        if recurrence is None:
            return []
        horizon = date(min(recurrence.start.year + 10, 9999), 12, 31)
        return recurrence.occurrences(horizon)[:500]

    def _frequency_changed(self, *_args) -> None:
        """Move an untouched first due date to one repeat after the transaction."""
        if self._proposed is not None and self._repeats_after is not None:
            untouched = self.start_entry.get_text().strip() == shown_date(self._proposed.start)
            if untouched:
                self._proposed = Recurrence.repeating_after(
                    self._repeats_after, *self.frequency.value()
                )
                # Its own signal follows the new date.
                self.start_entry.set_text(shown_date(self._proposed.start))
        self._recurrence_changed()

    def _recurrence_changed(self, *_args) -> None:
        self.skipped_editor.refresh_date_choices()
        earlier_skips = getattr(self, "earlier_skipped_editor", None)
        if earlier_skips is not None:
            earlier_skips.refresh_date_choices()
        self._validate()

    def _stored_currency(self) -> str | None:
        """The currency stored with what is edited; a scenario estimate has none."""
        return getattr(self.source, "currency", None)

    def _currency(self) -> str:
        return self._stored_currency() or book_server(self.db).transaction_currency()

    def _skipped(self, recurrence: Recurrence | None) -> list[date] | None:
        values = list(self.skipped_editor.values())
        if self.earlier_skipped_editor is not None:
            values += self.earlier_skipped_editor.values()
        if not values:
            return []
        if recurrence is None:
            return None
        try:
            skipped = [parse_date_text(raw) for raw in values]
        except ValueError:
            return None
        if len(set(skipped)) != len(skipped):
            return None
        if any(when not in recurrence.occurrences(when, since=when) for when in skipped):
            return None
        return sorted(skipped)

    def _validate(self, *_args) -> None:
        if not hasattr(self, "save_button"):
            return  # the split grid draws before the rest of the dialog is built
        update_schedule_pages(self)
        problems = []
        if not self.name_entry.get_text().strip():
            problems.append("give it a name")
        recurrence = self._recurrence()
        period = self.frequency.value()[0]
        bounded = period is not PeriodType.ONCE
        self.ends.set_sensitive(bounded)
        self.end_entry.set_sensitive(bounded and self.ends.get_selected() == 1)
        self.count_entry.set_sensitive(bounded and self.ends.get_selected() == 2)
        if recurrence is None:
            problems.append("check the schedule dates/count")
        skipped = self._skipped(recurrence)
        if skipped is None:
            problems.append("check skipped occurrence dates")
        if self.versions_editor.values() is None:
            problems.append(self.versions_editor.problem.rstrip(".").lower())
        if self.earlier_editor is not None and self.earlier_editor.values() is None:
            problems.append(self.earlier_editor.problem.rstrip(".").lower())
        if self.template_sheet is not None and self.template_sheet.legs(quiet=True) is None:
            problems.append(f"original: {self.template_sheet.problem}".rstrip(".").lower())
        if self._formula_mode:
            if self._formula_variables() is None:
                problems.append("check formula variables")
            split_problem = None
            try:
                self._formula_legs()
            except ValueError as error:
                split_problem = str(error)
        else:
            split_problem = self.sheet.check(self._currency())
        if split_problem is not None:
            problems.append(split_problem.rstrip(".").lower())
        draft: ScheduledTransaction | None = None
        if not problems:
            try:
                # The book server drafts it, so the form refuses what a save would:
                # a formula schedule's legs out of balance, and by how much.
                draft = self.build() if self._formula_mode else self._draft_fixed()
            except (ApiError, ValueError) as error:
                problems.append(str(error).rstrip(".").lower())

        self.save_button.set_sensitive(not problems)
        self.status.set_text("; ".join(problems).capitalize() if problems else "")

        if draft is not None and not problems:
            rows = occurrence_preview(draft, date.today())
            self.preview.set_text(
                "Upcoming:\n"
                + "\n".join(
                    f"{shown_date(when)}   {value.format()}   {status}"
                    for when, value, status in rows
                )
            )
        else:
            self.preview.set_text("")

    # ----------------------------------------------------------------- saving

    def _draft_fixed(self):
        """What the form describes, drafted by the book server for the preview."""
        return book_server(self.db).draft_fixed_schedule(self._fixed_request())

    def _formula_legs(self) -> list[ScheduledSplit]:
        """A formula schedule's legs as typed on the grid; ``ValueError`` with the
        reason when they cannot be read, leaving the cursor where it is."""
        sheet = self.sheet
        assert isinstance(sheet, VersionSheet)
        legs = sheet.legs(quiet=True)
        if legs is None:
            raise ValueError(sheet.problem or "Check the legs.")
        return legs

    def _formula_request(self, confirm_entered: bool | None = None) -> FormulaScheduleInput:
        recurrence = self._recurrence()
        variables = self._formula_variables()
        legs = self._formula_legs()
        assert self.source is not None and recurrence is not None and variables is not None
        return FormulaScheduleInput(
            existing_handle=self.source.handle if not self.creating else None,
            name=self.name_entry.get_text().strip(),
            recurrence=recurrence,
            splits=tuple(legs),
            variables=variables,
            enabled=self.enabled_check.get_active(),
            auto_create=self.auto_check.get_active(),
            placeholder=self.kind.get_selected() == 1,
            growth_policy=_GROWTH_POLICIES[self.growth_policy.get_selected()][1],
            skipped=tuple(self._skipped(recurrence) or ()),
            source=self.source,
            versions=tuple(self._all_versions() or ()),
            advance_days=self.advance_spin.get_value_as_int(),
            remind_days=self.remind_spin.get_value_as_int(),
            **self._posting_details(),
            current=self._shown_current(),
            confirm_entered=confirm_entered,
        )

    def _posting_details(self) -> dict:
        """The number, notes, and tags every posting carries (schema 15)."""
        start, end = self.notes_view.get_buffer().get_bounds()
        return {
            "num": self.num_entry.get_text().strip(),
            "notes": self.notes_view.get_buffer().get_text(start, end, True).strip(),
            "tags": self.docs.tags(),
        }

    def _fixed_request(self, confirm_entered: bool | None = None) -> SaveFixedSchedule:
        """The form as a fixed definition, its splits as typed on the grid;
        ``ValueError`` with the reason when they cannot be saved."""
        return SaveFixedSchedule(
            dataclasses.replace(self._definition(), confirm_entered=confirm_entered),
            existing_handle=(
                self.source.handle if self.source is not None and not self.creating else None
            ),
            source=self.source,
        )

    def _definition(self) -> FixedScheduleInput:
        """The fixed definition the form describes (``ValueError`` with the reason
        when its splits cannot be saved), shared by both editors."""
        recurrence = self._recurrence()
        assert recurrence is not None
        splits = self.sheet.splits(self._currency())
        if splits is None:
            raise ValueError(self.sheet.message or "Check the splits.")
        posting = (
            {
                "enabled": self.enabled_check.get_active(),
                "auto_create": self.auto_check.get_active(),
                "placeholder": self.kind.get_selected() == 1,
                "advance_days": self.advance_spin.get_value_as_int(),
                "remind_days": self.remind_spin.get_value_as_int(),
                **self._posting_details(),
            }
            if self.POSTS
            else {}
        )
        return FixedScheduleInput(
            name=self.name_entry.get_text().strip(),
            recurrence=recurrence,
            # Signed ledger amounts, as the split grid types them.
            ledger_splits=splits,
            growth_policy=_GROWTH_POLICIES[self.growth_policy.get_selected()][1],
            versions=tuple(self._all_versions() or ()),
            skipped=tuple(self._skipped(recurrence) or ()),
            current=self._shown_current(),
            **posting,
        )

    def build(self) -> ScheduledTransaction:
        """The schedule the current form describes."""
        recurrence = self._recurrence()
        assert recurrence is not None
        book = book_server(self.db)
        if self._formula_mode:
            return book.draft_formula_schedule(self._formula_request())
        return book.draft_fixed_schedule(self._fixed_request())

    def ask_entered(self, detail: str, proceed) -> None:
        """Ask before a save that redefines occurrences already entered; call
        ``proceed`` if the person agrees."""
        alert = Gtk.AlertDialog(
            message="Change the plan for occurrences already entered?",
            detail=f"{detail}.",
            buttons=["Cancel", "Save"],
            cancel_button=0,
            default_button=1,
        )

        def answered(dialog, result) -> None:
            try:
                if dialog.choose_finish(result) == 1:
                    proceed()
            except Exception:  # noqa: BLE001 - dismissed
                return

        alert.choose(self, None, answered)

    def _on_save(self, _button, confirm_entered: bool = False) -> None:
        # Through the book server, as the browser saves (#359).
        book = book_server(self.db)
        confirm = confirm_entered if self.timeline is not None else None
        try:
            if self._formula_mode and self.source is not None:
                book.save_formula_schedule(self._formula_request(confirm))
            else:
                book.save_fixed_schedule(self._fixed_request(confirm))
        except ValueError as error:
            self.status.set_text(str(error))
            return
        except ApiError as error:
            if error.code == "schedule.entered.unconfirmed":
                self.ask_entered(str(error), lambda: self._on_save(None, True))
                return
            messages = {
                "schedule.versions.unbalanced": (
                    "A version does not balance on its first occurrence; check its legs."
                ),
                "schedule.estimate.invalid": "Check the historical-estimate amounts.",
                "schedule.investment.invalid": "Check the investment activity splits.",
                "schedule.read_only": (
                    "This schedule cannot be edited without changing its meaning."
                ),
            }
            self.status.set_text(messages.get(error.code, str(error)))
            return
        self.close()
