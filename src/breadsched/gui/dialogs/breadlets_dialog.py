"""Reports → Breadlet Reports: choose a report breadlet, set its options, and print it.

The options form is built from the breadlet's declared options; the text typed is
validated by the shared ``resolve_options``, and the breadlet reads the book only
through the book server, as it does in the browser and on the command line.
"""

from __future__ import annotations

from datetime import date

from ...api import ApiError
from ...api.local import book_server
from ...gen.plug import REPORT, BreadletOptionError, Plugin, PluginManager
from .. import printing
from ..gi_setup import Gtk
from ..remote_book import OpenBook
from ..widgets.bounded import BoundedWindow
from ..widgets.breadlet_inputs import BreadletInputs
from ..widgets.choice import bounded_dropdown
from ..widgets.document_view import DocumentView

__all__ = ["BreadletReportsDialog"]


class BreadletReportsDialog(BoundedWindow):
    """Every report breadlet, one at a time, with its options and its document."""

    def __init__(
        self,
        parent: Gtk.Window | None,
        db: OpenBook,
        breadlet: str | None = None,
        *,
        today: date | None = None,
        fixed: bool = False,
    ) -> None:
        super().__init__(title="Breadlet Reports", transient_for=parent)
        self.db = db
        self.today = today or date.today()
        self.set_default_size(960, 680)
        manager = PluginManager.instance()
        self.breadlets: list[Plugin] = manager.by_category(REPORT)
        #: The option widgets of the chosen breadlet, by option key.
        self.inputs: dict[str, Gtk.Widget] = {}
        self.form = BreadletInputs((), self.today)

        outer = self.frame("reports")
        for problem in manager.problems:
            note = Gtk.Label(
                label=f"Add-on {problem.name} did not load: {problem.reason}", xalign=0, wrap=True
            )
            note.add_css_class("error")
            outer.append(note)

        chooser = Gtk.Box(spacing=8)
        chooser.append(Gtk.Label(label="Report"))
        self.choice = bounded_dropdown([plugin.name for plugin in self.breadlets])
        self.choice.update_property([Gtk.AccessibleProperty.LABEL], ["Report"])
        chooser.append(self.choice)
        self.print_button = Gtk.Button(label="Print…")
        self.print_button.connect("clicked", lambda *_: self.print_report())
        outer.append(chooser)
        self.description = Gtk.Label(xalign=0, wrap=True)
        self.description.add_css_class("dim")
        outer.append(self.description)
        self.options = Gtk.Box(spacing=8)
        outer.append(self.options)
        self.message = Gtk.Label(xalign=0, wrap=True)
        self.message.add_css_class("error")
        outer.append(self.message)

        self.view = DocumentView()
        scroller = Gtk.ScrolledWindow(child=self.view, vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(320)
        outer.append(scroller)
        self.actions(outer, extra=(self.print_button,))

        ids = [plugin.id for plugin in self.breadlets]
        if breadlet in ids:
            self.choice.set_selected(ids.index(breadlet))
            if fixed:
                # A tab of the Reports window shows one report; its tab names it.
                self.choice.set_visible(False)
                chooser.get_first_child().set_visible(False)
                self.set_title(self.breadlets[ids.index(breadlet)].name)
        self.choice.connect("notify::selected", lambda *_: self.choose())
        if self.breadlets:
            self.choose()
        else:
            self.description.set_text("No report breadlets are installed.")

    @property
    def breadlet(self) -> Plugin | None:
        index = self.choice.get_selected()
        if index == Gtk.INVALID_LIST_POSITION or index >= len(self.breadlets):
            return None
        return self.breadlets[index]

    def choose(self) -> None:
        """Show the chosen breadlet's options, with their defaults, and run it."""
        plugin = self.breadlet
        while (child := self.options.get_first_child()) is not None:
            self.options.remove(child)
        self.inputs = {}
        if plugin is None:
            return
        self.description.set_text(plugin.description)
        self.form = BreadletInputs(plugin.options, self.today, on_activate=self.run)
        for option in plugin.options:
            self.options.append(self.form.labels[option.key])
            self.options.append(self.form.widgets[option.key])
        self.inputs = self.form.widgets
        run = Gtk.Button(label="Run")
        run.connect("clicked", lambda *_: self.run())
        self.options.append(run)
        self.run()

    def given(self) -> dict[str, str]:
        """The text of each option, as the shared option parser reads it."""
        return self.form.given() if self.breadlet is not None else {}

    def run(self) -> bool:
        """Run the chosen breadlet; a refused option or book error is shown, not raised."""
        plugin = self.breadlet
        if plugin is None:
            return False
        try:
            document = plugin.produce(book_server(self.db), self.given(), self.today)
        except (BreadletOptionError, ApiError) as error:
            self.message.set_text(str(error))
            return False
        self.message.set_text("")
        self.view.show_document(document)
        return True

    def print_report(self) -> None:
        if self.view.document is not None:
            printing.print_document(self, self.view.document)
