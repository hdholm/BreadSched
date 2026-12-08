"""File → Setup Guide: a setup breadlet's questions, a page at a time, then what it
proposes, written only when the household chooses **Set up the book**.

The questions are the breadlet's declared options (``BreadletInputs``, as Breadlet
Reports builds them); the answers are validated by the shared ``resolve_options``,
the proposal and its document come from ``setup_preview.propose_setup``, and the
book server's ``apply_setup`` checks and writes it in one undoable step, as the
browser's setup guide does.
"""

from __future__ import annotations

from datetime import date

from ...api import ApiError
from ...api.local import book_server
from ...gen.engine.setup import SetupProposal
from ...gen.plug import SETUP, BreadletOptionError, Plugin, PluginManager
from ...gen.services.setup import ApplySetup
from ..gi_setup import Gtk
from ..remote_book import OpenBook
from ..widgets.bounded import BoundedWindow
from ..widgets.breadlet_inputs import BreadletInputs
from ..widgets.document_view import DocumentView
from ..widgets.form_pages import FormGrid

__all__ = ["SetupGuideDialog"]

_REVIEW = "review"


class SetupGuideDialog(BoundedWindow):
    """The household setup breadlet's pages of questions, a review, and the result."""

    def __init__(
        self,
        parent: Gtk.Window | None,
        db: OpenBook,
        breadlet: str = "household-setup",
        *,
        today: date | None = None,
    ) -> None:
        super().__init__(title="Setup Guide", transient_for=parent)
        self.db = db
        self.today = today or date.today()
        self.set_default_size(820, 680)
        manager = PluginManager.instance()
        plugin: Plugin | None = manager.get(SETUP, breadlet) or next(
            iter(manager.by_category(SETUP)), None
        )
        self.plugin = plugin
        #: The proposal shown on the review page, once the answers have been read.
        self.proposal: SetupProposal | None = None

        outer = self.frame("setup")
        self.description = Gtk.Label(xalign=0, wrap=True)
        self.description.add_css_class("dim")
        outer.append(self.description)
        self.heading = Gtk.Label(xalign=0)
        self.heading.add_css_class("total-row")
        outer.append(self.heading)
        self.message = Gtk.Label(xalign=0, wrap=True)
        self.message.add_css_class("error")
        outer.append(self.message)

        self.stack = Gtk.Stack(vexpand=True)
        outer.append(self.stack)
        options = plugin.options if plugin is not None else ()
        self.form = BreadletInputs(options, self.today, on_activate=self.forward)
        self.inputs = self.form.widgets
        #: The pages of questions, in order, each with the option keys on it.
        self.pages: list[str] = []
        grids: dict[str, FormGrid] = {}
        for option in options:
            page = option.page or (plugin.name if plugin else "")
            if page not in grids:
                self.pages.append(page)
                grids[page] = FormGrid()
                scroller = Gtk.ScrolledWindow(child=grids[page], vexpand=True)
                scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
                self.stack.add_named(scroller, page)
            grids[page].add_labelled(self.form.labels[option.key], self.form.widgets[option.key])
        self.form.refresh()

        self.review_note = Gtk.Label(
            label="Nothing is written until you choose Set up the book. Accounts the "
            "book already has are used as they are, and the whole setup is one step "
            "Undo takes back.",
            xalign=0,
            wrap=True,
        )
        self.review_note.add_css_class("dim")
        self.view = DocumentView()
        review = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        review.append(self.review_note)
        scroller = Gtk.ScrolledWindow(child=self.view, vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        review.append(scroller)
        self.stack.add_named(review, _REVIEW)

        self.back_button = Gtk.Button(label="Back")
        self.back_button.connect("clicked", lambda *_: self.back())
        self.next_button = Gtk.Button(label="Next")
        self.next_button.connect("clicked", lambda *_: self.forward())
        self.actions(outer, dismiss="Cancel", primary=self.next_button, extra=(self.back_button,))
        self.set_primary(self.next_button)

        self.step = 0
        if plugin is None or not self.pages:
            self.description.set_text("No setup guide is installed.")
            self.next_button.set_sensitive(False)
            self.back_button.set_sensitive(False)
            return
        self.description.set_text(plugin.description)
        self._show()

    # ------------------------------------------------------------------ steps

    @property
    def steps(self) -> int:
        """The pages of questions and the review."""
        return len(self.pages) + 1

    def _show(self) -> None:
        reviewing = self.step == len(self.pages)
        name = "Review" if reviewing else self.pages[self.step]
        self.heading.set_text(f"Step {self.step + 1} of {self.steps}: {name}")
        self.stack.set_visible_child_name(_REVIEW if reviewing else self.pages[self.step])
        self.back_button.set_sensitive(self.step > 0)
        last = self.step == len(self.pages) - 1
        self.next_button.set_label("Set up the book" if reviewing else "Review" if last else "Next")

    def back(self) -> None:
        if self.step > 0:
            self.step -= 1
            self.message.set_text("")
            self._show()

    def forward(self) -> bool:
        """The next page; from the last questions, the review; from the review, apply."""
        if self.step == len(self.pages):
            return self.apply()
        if self.step == len(self.pages) - 1:
            return self.review()
        self.step += 1
        self.message.set_text("")
        self._show()
        return True

    def review(self) -> bool:
        """Read the answers into a proposal and show it; a refused answer is said on
        its page."""
        from ...plugins.breadlets.setup_preview import propose_setup

        assert self.plugin is not None
        try:
            preview = propose_setup(
                book_server(self.db), self.plugin, self.form.given(), self.today
            )
        except BreadletOptionError as error:
            option = next((item for item in self.plugin.options if item.key == error.key), None)
            if option is not None and option.page in self.pages:
                self.step = self.pages.index(option.page)
            self._show()
            self.message.set_text(str(error))
            return False
        except ApiError as error:
            self.message.set_text(str(error))
            return False
        self.proposal = preview.proposal
        self.view.show_document(preview.document)
        self.step = len(self.pages)
        self.message.set_text("")
        self._show()
        return True

    def apply(self) -> bool:
        """Write the proposal shown; a refusal is said and nothing is written."""
        if self.proposal is None:
            return False
        try:
            applied = book_server(self.db).apply_setup(ApplySetup(self.proposal))
        except ApiError as error:
            self.message.set_text(str(error))
            return False
        self.message.set_text("")
        self.heading.set_text("The book is set up")

        def count(items, noun: str) -> str:
            return f"{len(items)} {noun}{'' if len(items) == 1 else 's'}"

        summary = (
            f"Added {count(applied.created, 'account')} and "
            f"{count(applied.schedules, 'scheduled transaction')}"
        )
        if applied.existing:
            summary += f"; {count(applied.existing, 'account')} already in the book were used."
        self.review_note.set_text(summary + ".")
        self.next_button.set_visible(False)
        self.back_button.set_visible(False)
        self.dismiss_button.set_label("Close")
        self.set_primary(self.dismiss_button)
        return True
