"""Shared plumbing for views.

Every view is a ``Gtk.Box`` that knows how to attach itself to a database and
repaint.  Signal connections are made once, in :meth:`set_db`, and the handlers do
nothing but call :meth:`refresh` -- a view that recomputed partial state in response
to individual signals would drift out of step with the ledger the first time an
import fired a hundred of them.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

from ...api.local import book_server
from ...api.protocol import Change
from ...gen.lib.money import Money  # noqa: E402
from ...gen.utils.logs import get_logger  # noqa: E402
from ..gi_setup import GLib, GObject, Gtk, Pango
from ..remote_book import OpenBook
from ..widgets.points import point_in

__all__ = [
    "BaseView",
    "Row",
    "attach_menu",
    "attach_row_menu",
    "column_view_row_at",
    "mark_row",
    "row_position",
    "money_label",
    "column",
    "column_menu",
    "host_widget",
    "scroll_to_row",
    "sorted_model",
    "table_section",
    "toolbar",
    "unwrap",
]


LOG = get_logger(__name__)


class Row(GObject.Object):
    """Wraps a plain Python object so it can live in a ``Gio.ListStore``."""

    __gtype_name__ = "BreadSchedRow"

    def __init__(self, payload: object, children: list | None = None) -> None:
        super().__init__()
        self.payload = payload
        self.children = children or []


def _today() -> date:
    """Today's date; a view drawn on an earlier day is out of date."""
    return date.today()


class BaseView(Gtk.Box):
    """A category view: owns a database reference and knows how to repaint."""

    #: What should trigger a repaint, as the storage signals name it: a kind's
    #: ``-add``/``-update``/``-delete``, or ``database-changed`` for every change.
    WATCHES: tuple[str, ...] = ("database-changed",)
    #: Draw even the first time in the background (``background_refresh``), saying
    #: "Loading…", for a view whose first read can take long enough to look like a
    #: freeze (the FSA Dashboard); others draw the first time in place.
    FIRST_DRAW_IN_BACKGROUND = False
    #: The view's key among the window's views (``view_catalog.CATEGORIES``); its
    #: commands are ``view_catalog.VIEW_ACTIONS[KEY]``.
    KEY = ""

    def __init__(self, manager) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.manager = manager
        #: Which of this view's commands can be used now, by name; one not named can
        #: unless it acts on a selected row (``ViewAction.row``).
        self._commands: dict[str, bool] = {}
        self.db: OpenBook | None = None
        self._unsubscribe: Callable[[], None] | None = None
        self._refresh_pending = False
        self._refresh_source_id: int | None = None
        #: The book changed while the view was hidden (or it was never drawn): it
        #: refreshes when next shown, and only then.
        self._stale = True
        #: The day the view was last drawn; showing it on a later day redraws it.
        self._drawn_on: date | None = None
        self._full_refresh_pending = False
        #: Changes to the book seen so far; a background read started before the
        #: latest one leaves the view out of date.
        self._changes = 0
        self._background_running = False
        #: Shown above the view while a background read redraws it (#389).
        self.updating_label = Gtk.Label(label="Updating…", xalign=0, visible=False)
        self.updating_label.add_css_class("dim")
        self.append(self.updating_label)
        self.connect("map", self._on_map)

    def enable_commands(self, **states: bool) -> None:
        """Say which of this view's commands can be used now, by name (``-`` written
        as ``_``), for its toolbar icons, menu items, and right-click menus."""
        named = {name.replace("_", "-"): bool(on) for name, on in states.items()}
        if all(self._commands.get(name) == on for name, on in named.items()):
            return
        self._commands.update(named)
        apply = getattr(self.manager, "apply_view_commands", None)
        if apply is not None:
            apply(self)
        # A view in a window of its own (a register window) holds its own actions.
        own = getattr(self, "own_actions", None)
        if own is not None:
            for name, on in named.items():
                action = own.lookup_action(f"{self.KEY}-{name}")
                if action is not None:
                    action.set_enabled(on)

    def command_enabled(self, item) -> bool:
        """Whether ``item`` (a ``ViewAction`` of this view) can be used now."""
        return self._commands.get(item.name, not item.row)

    def append_toolbar(self, bar: Gtk.Widget) -> Gtk.ScrolledWindow:
        """Add a row of controls that scrolls sideways on a narrow window.

        A plain row sets the window's minimum width to the width of every control
        in it; in a horizontal scroller it no longer does.
        """
        scroller = Gtk.ScrolledWindow(child=bar)
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        scroller.set_propagate_natural_height(True)
        scroller.set_propagate_natural_width(True)
        self.append(scroller)
        return scroller

    def book_name(self) -> str:
        """The open book's file name, for report subtitles."""
        book_path = getattr(self.manager.get_application(), "book_path", None)
        return Path(book_path).name if book_path else ""

    def open_report(self, key: str) -> None:
        """Open report ``key`` in the Reports window, over this view's window."""
        if self.db is None:
            return
        from ..reports_window import open_report

        open_report(self.get_root(), self.db, key)

    def set_db(self, db: OpenBook | None) -> None:
        """Attach to ``db``, or detach when ``None`` is supplied.

        A view can have an idle repaint queued when a book is switched or a window
        is destroyed.  Cancel that source *before* disconnecting the old database:
        otherwise a later GTK main-context iteration can repaint the orphaned view
        against a database that has already been closed.
        """
        self.cancel_refresh()
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        self.db = db
        self._drawn_on = None
        self._background_running = False
        self.updating_label.set_visible(False)
        if db is None:
            return
        # The view follows the book through its server's change notices (#356).
        self._unsubscribe = book_server(db).subscribe(self._on_book_change)
        if self._defers_refresh():
            # A view in a tab nobody is looking at is drawn when shown, or in the
            # background; drawing every remembered tab made opening a book slow (#389).
            self._stale = True
            self._full_refresh_pending = True
            return
        if self.FIRST_DRAW_IN_BACKGROUND and self.refresh_in_background():
            return
        self.refresh()
        self._mark_fresh()

    def _defers_refresh(self) -> bool:
        defers = getattr(self.manager, "defers_refresh", None)
        return bool(callable(defers) and defers(self))

    def _mark_fresh(self) -> None:
        self._stale = False
        self._full_refresh_pending = False
        self._drawn_on = _today()

    def is_current(self) -> bool:
        """Whether the view shows the book as it is, as of today."""
        return not self._stale and self._drawn_on == _today()

    def ensure_current(self) -> None:
        """Redraw the view when shown only if something changed since it was drawn.

        Switching to a view used to rebuild it every time, which on a long book
        recalculated the whole Plan or reread a whole register for nothing.
        """
        if self.db is None or not self.db.is_open or self.is_current():
            return
        if self._background_running:
            # Already being redrawn in the background; it shows when ready.
            return
        if (
            self._drawn_on is not None or self.FIRST_DRAW_IN_BACKGROUND
        ) and self.refresh_in_background():
            # Out of date but drawn before: keep showing that, greyed, while it
            # updates; never drawn, it says it is loading.
            return
        self._on_map_refresh()
        self._mark_fresh()

    # ------------------------------------------------------------- background

    def background_refresh(self) -> tuple[Callable[[Any], Any], Callable[[Any], None]] | None:
        """``(read, show)`` for a background redraw, or None to redraw in place.

        ``read`` runs on the snapshot reader's thread against a read-only book
        server and must not touch widgets or ``self.db``; ``show`` draws its answer
        on GTK's loop. A view whose calculation is slow overrides this (#389).
        """
        return None

    def _snapshot_reader(self):
        return getattr(self.manager, "snapshot_reader", None)

    @property
    def refreshing_in_background(self) -> bool:
        return self._background_running

    def refresh_in_background(self) -> bool:
        """Start a background redraw; False when this view or book cannot have one."""
        reader = self._snapshot_reader()
        db = self.db
        if reader is None or db is None or not db.is_open:
            return False
        if self._background_running:
            return True
        job = self.background_refresh()
        if job is None:
            return False
        read, show = job
        changes = self._changes
        self._background_running = True
        self.updating_label.set_label("Loading…" if self._drawn_on is None else "Updating…")
        self.updating_label.set_visible(True)
        self.show_stale(True)

        def answer(result: Any, error: BaseException | None) -> None:
            if self.db is not db or not db.is_open:
                return
            self._background_running = False
            self.updating_label.set_visible(False)
            self.show_stale(False)
            if error is not None:
                LOG.warning("background redraw failed; redrawing in place: %s", error)
                self.refresh()
                self._mark_fresh()
                return
            show(result)
            if self._changes == changes:
                self._mark_fresh()
            elif self.get_mapped():
                # The book changed while this was read: read it again.
                self.refresh_in_background()

        reader.submit(db.revision(), read, answer)
        return True

    def show_stale(self, stale: bool) -> None:
        """While a background redraw runs, show that what is drawn is out of date; a
        view whose content is not one widget overrides this. By default nothing
        changes but the "Updating…" line."""

    def invalidate(self) -> None:
        """Something every view shows changed (a setting): redraw now or when shown."""
        if self.get_mapped():
            self.refresh()
            self._mark_fresh()
        else:
            self._stale = True
            self._full_refresh_pending = True

    def _watched_kinds(self) -> frozenset[str] | None:
        """The change kinds that repaint this view, or ``None`` for every change."""
        if "database-changed" in self.WATCHES:
            return None
        return frozenset(signal.rsplit("-", 1)[0] for signal in self.WATCHES)

    def _on_book_change(self, change: Change) -> None:
        watched = self._watched_kinds()
        if watched is None or change.kinds & watched:
            self._on_change()
        else:
            # Whatever a hidden view does not watch for, it is still redrawn when
            # shown after any change.
            self._on_any_change()

    def _on_any_change(self, *_args) -> None:
        self._changes += 1
        if not self.get_mapped():
            self._stale = True
            self._full_refresh_pending = True

    def _on_change(self, *_args) -> None:
        """Repaint now if the view is on screen; otherwise when it is next shown.

        Rebuilding every view after each save, including those in tabs nobody
        is looking at, made entering a transaction take seconds on a long book
        (#319). A hidden view only notes that it is out of date.
        """
        self._changes += 1
        if not self.get_mapped():
            self._stale = True
            self._full_refresh_pending = True
            return
        # One commit raises a signal per table it touched and then
        # database-changed, and a dialog may commit several times in a row
        # (saving each quote source): repaint once, after the event (#317).
        self.schedule_refresh()

    def _on_map(self, *_args) -> None:
        self.ensure_current()

    def _on_map_refresh(self) -> None:
        """Bring a view that was hidden during changes up to date."""
        self.refresh()

    def schedule_refresh(self) -> None:
        """Repaint once the current event has finished being handled.

        Rebuilding a view from inside an event handler destroys the very widget
        whose gesture is still running: GTK then continues that gesture against a
        disposed widget and complains that it has no event, which is where
        ``gdk_event_triggers_context_menu: assertion 'event != NULL' failed`` comes
        from. Editing a cell and clicking straight into the next one is exactly
        that sequence.

        Repeated calls before the idle runs collapse into one repaint.
        """
        if self._refresh_pending:
            return
        self._refresh_pending = True
        scheduled_db = self.db

        def run() -> bool:
            # Clear ownership before repainting. A refresh can itself arrange a new
            # repaint, and that new source must not be mistaken for this one.
            self._refresh_pending = False
            self._refresh_source_id = None

            # Cancellation is the normal lifecycle path, but a GLib source can
            # already be ready for dispatch when teardown removes it.  Never let a
            # stale callback repaint a replacement book, or a book whose SQLite
            # connection has since been closed.  The database identity is captured
            # when the work is scheduled so switching books cannot retarget it.
            if scheduled_db is not None and self.db is scheduled_db and scheduled_db.is_open:
                # A slow view keeps what it shows and redraws in the background.
                if self._drawn_on is not None and self.refresh_in_background():
                    return GLib.SOURCE_REMOVE
                self.refresh()
                self._mark_fresh()
            return GLib.SOURCE_REMOVE

        self._refresh_source_id = GLib.idle_add(run, priority=GLib.PRIORITY_DEFAULT_IDLE)

    def cancel_refresh(self) -> None:
        """Cancel a queued idle repaint without touching the database."""
        source_id = self._refresh_source_id
        self._refresh_source_id = None
        self._refresh_pending = False
        if source_id is not None:
            GLib.source_remove(source_id)

    def flush_refresh(self) -> None:
        """Carry out a scheduled repaint now. For callers with no main loop.

        Removing the GLib source is essential: merely clearing
        ``_refresh_pending`` leaves its callback registered, allowing it to fire
        later after the view's book has been closed.
        """
        if self._refresh_pending:
            self.cancel_refresh()
            if self.db is not None and self.db.is_open:
                self.refresh()
                self._mark_fresh()

    def refresh_on_close(self, *_args) -> bool:
        """Refresh after a child dialog closes and allow its default close action."""
        self.refresh()
        return False

    def refresh(self) -> None:
        """Rebuild from the database.  Subclasses override."""


def money_label(amount: Money, symbol: str = "", bold: bool = False) -> Gtk.Label:
    """A right-aligned, tabular-figure amount, coloured when negative."""
    label = Gtk.Label(label=amount.format(symbol, parens_negative=True), xalign=1)
    label.add_css_class("numeric")
    if amount < 0:
        label.add_css_class("negative")
    if bold:
        label.add_css_class("total-row")
    return label


def unwrap(item):
    """Get the payload out of whatever the list model handed back.

    A ``Gtk.TreeListModel`` built with ``passthrough=False`` wraps each item in a
    ``Gtk.TreeListRow``, so a cell factory shared between flat and tree views sees
    two different things. Unwrapping in one place lets the same ``column()`` helper
    serve both.
    """
    if isinstance(item, Gtk.TreeListRow):
        item = item.get_item()
    return item.payload if isinstance(item, Row) else item


def scroll_to_row(view: Gtk.ColumnView, position: int) -> bool:
    """Scroll ``view`` to show a row; False on GTK before 4.12, which cannot."""
    scroll = getattr(view, "scroll_to", None)
    flags = getattr(Gtk, "ListScrollFlags", None)  # GTK 4.12 and later
    if scroll is None or flags is None:
        return False
    scroll(position, None, flags.NONE, None)
    return True


def column(
    title: str,
    bind,
    expand: bool = False,
    numeric: bool = False,
    sort_key=None,
    cell=None,
    classes=None,
):
    """Build a ``Gtk.ColumnViewColumn`` whose cells are labels.

    ``bind`` receives the row's payload and returns the display string. ``cell``,
    when given, receives the payload first and may return a widget to show in
    place of the label (the register's blank entry row, #158); ``bind`` is then
    not called for that row. ``classes``, when given, receives the payload and
    returns the CSS classes its label has in that row.
    """
    factory = Gtk.SignalListItemFactory()

    def on_setup(_factory, item) -> None:
        label = Gtk.Label(xalign=1 if numeric else 0)
        if numeric:
            # An amount is never truncated: its minimum width is its full text, so
            # text columns give up width first when the window narrows (#154).
            label.add_css_class("numeric")
        else:
            label.set_ellipsize(Pango.EllipsizeMode.END)
        if cell is None:
            item.set_child(label)
            return
        host = Gtk.Box()
        host.label = label
        host.append(label)
        item.set_child(host)

    def on_bind(_factory, item) -> None:
        payload = unwrap(item.get_item())
        label = item.get_child()
        mark_row(item)
        if cell is not None:
            host = label
            label = host.label
            if host_widget(host, cell(payload)):
                return
        value = bind(payload)
        label.set_text(str(value))
        if classes is not None:
            for name in getattr(label, "row_classes", ()):
                label.remove_css_class(name)
            label.row_classes = tuple(classes(payload))
            for name in label.row_classes:
                label.add_css_class(name)
        if numeric:
            negative = str(value).startswith(("-", "("))
            if negative:
                label.add_css_class("negative")
            else:
                label.remove_css_class("negative")

    factory.connect("setup", on_setup)
    factory.connect("bind", on_bind)
    col = Gtk.ColumnViewColumn(title=title, factory=factory)
    col.set_expand(expand)
    # Every column in every view drags to resize and clicks to sort. Doing this
    # here rather than per view is what keeps the three list views behaving the
    # same as each other.
    col.set_resizable(True)
    col.set_sorter(Gtk.CustomSorter.new(_compare_by(bind, sort_key, numeric)))
    return col


def mark_row(item) -> None:
    """Note on a cell's widget which row it shows, so a right-click finds the row.

    The row's item is noted, not its position: rows inserted above it (a
    schedule's splits opening) move it without drawing it again, which would
    leave a noted position pointing at another row. The model's item holds no
    reference back to the widget, so nothing is kept alive by it.
    """
    child = item.get_child()
    if child is not None:
        child.row_item = item.get_item()


def row_position(widget: Gtk.Widget | None, model, stop: Gtk.Widget | None = None) -> int | None:
    """Where in ``model`` the row shown by ``widget`` (or by a widget it is inside,
    up to ``stop``) is now, or None when it shows no row of ``model``."""
    while widget is not None and widget is not stop:
        row = getattr(widget, "row_item", None)
        if row is not None:
            return next(
                (index for index in range(model.get_n_items()) if model.get_item(index) is row),
                None,
            )
        widget = widget.get_parent()
    return None


def column_view_row_at(view: Gtk.ColumnView, x: float, y: float) -> int | None:
    """The position of the row under a point of ``view``, or None (its header, or
    below its last row). Each cell's widget carries its row (``mark_row``)."""
    model = view.get_model()
    if model is None:
        return None
    return row_position(view.pick(x, y, Gtk.PickFlags.DEFAULT), model, view)


def _column_view_select(view: Gtk.ColumnView):
    def select_at(x: float, y: float) -> bool:
        position = column_view_row_at(view, x, y)
        selection = view.get_model()
        if position is None or selection is None:
            return False
        selection.set_selected(position)
        return True

    return select_at


def _list_box_select(box: Gtk.ListBox):
    def select_at(_x: float, y: float) -> bool:
        row = box.get_row_at_y(int(y))
        if row is None or not row.get_selectable():
            return False
        box.select_row(row)
        return True

    return select_at


def attach_row_menu(owner: BaseView, widget: Gtk.Widget, names=None, select_at=None):
    """Give ``widget``'s rows a menu of ``owner``'s commands on a row.

    ``owner`` is the view (a ``Gtk.Box``) and holds the menu. ``names`` narrows the
    view's row commands (``view_catalog.row_commands``) to those that apply to this
    table, in the order given. The rest is :func:`attach_menu`'s. Returns the
    popover.
    """
    from ..gi_setup import Gio
    from ..view_catalog import row_commands, view_action_name

    commands = {item.name: item for item in row_commands(owner.KEY)}
    menu = Gio.Menu()
    for name in names if names is not None else commands:
        item = commands[name]
        menu.append(item.label, f"win.{view_action_name(owner.KEY, item)}")
    return attach_menu(owner, widget, menu, select_at)


def attach_menu(owner: Gtk.Box, widget: Gtk.Widget, menu, select_at=None, before=None):
    """Open ``menu`` (a ``Gio.Menu``) on ``widget``'s rows: the one row-menu
    behaviour of every view and of the reconcile window (#492).

    A right-click selects the row under the pointer and opens the menu there;
    Shift+F10 or the Menu key opens it for the row already selected. ``owner``, a
    ``Gtk.Box`` that outlives the rows, holds the menu. A ``Gtk.ColumnView`` or
    ``Gtk.ListBox`` needs no ``select_at``; any other widget passes one, taking a
    point and returning whether it selected a row there. ``before``, if given,
    runs as the menu opens, to enable the commands that apply. Returns the popover.
    """
    from ..gi_setup import Gdk

    popover = Gtk.PopoverMenu.new_from_model(menu)
    # The menu belongs to the view, not to the table: a Gtk.Box lets go of every
    # child as it goes, while a list box going spins forever trying to remove a
    # popover that is not one of its rows, and other tables leave it behind.
    popover.set_parent(owner)
    popover.set_has_arrow(False)
    popover.set_halign(Gtk.Align.START)
    if select_at is None:
        if isinstance(widget, Gtk.ColumnView):
            select_at = _column_view_select(widget)
        elif isinstance(widget, Gtk.ListBox):
            select_at = _list_box_select(widget)
        else:
            raise TypeError(f"{type(widget).__name__} needs select_at")

    def open_at(x: float, y: float) -> None:
        """Open the menu at a point of ``widget`` (the view's own coordinates)."""
        if before is not None:
            before()
        place = point_in(widget, owner, x, y) or (x, y)
        rectangle = Gdk.Rectangle()
        rectangle.x, rectangle.y = int(place[0]), int(place[1])
        rectangle.width = rectangle.height = 1
        popover.set_pointing_to(rectangle)
        popover.popup()

    def on_pressed(gesture, _presses: int, x: float, y: float) -> None:
        if select_at(x, y):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            open_at(x, y)

    click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
    # Ahead of a child's own menu, as the keys below are: a right-click on the
    # register's cell editor showed the text field's Cut/Copy/Paste menu instead of
    # the row's commands, so the right menu appeared only off the edited cell.
    click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    click.connect("pressed", on_pressed)
    widget.add_controller(click)

    def on_key(*_args) -> bool:
        focus = widget.get_root().get_focus() if widget.get_root() is not None else None
        x, y = 12.0, 12.0
        if focus is not None and (focus is widget or focus.is_ancestor(widget)):
            place = point_in(focus, widget, 0, 0)
            if place is not None:
                x, y = place[0] + 12, place[1] + focus.get_height() / 2
        open_at(x, y)
        return True

    keys = Gtk.ShortcutController()
    keys.set_scope(Gtk.ShortcutScope.LOCAL)
    # Ahead of a focused child's own menu (the register's cell editor has a text
    # menu on the same keys): these keys open the row's commands.
    keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    keys.add_shortcut(
        Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string("<Shift>F10|Menu"), Gtk.CallbackAction.new(on_key)
        )
    )
    widget.add_controller(keys)
    widget.row_menu = popover
    return popover


def host_widget(host: Gtk.Box, widget: Gtk.Widget | None) -> bool:
    """Show ``widget`` in a cell's host box instead of its label; True if shown.

    The hosted widget is persistent and may still sit in the cell that showed it
    last, so it is moved rather than recreated: that keeps what was typed in it
    when the list repaints. Passing None puts the label back.
    """
    label = host.label
    child = host.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        if child is not label and child is not widget:
            host.remove(child)
        child = following
    if widget is None:
        label.set_visible(True)
        return False
    parent = widget.get_parent()
    if parent is not host:
        if parent is not None:
            parent.remove(widget)
        host.append(widget)
    label.set_visible(False)
    return True


def _compare_by(bind, sort_key, numeric: bool):
    """Comparison over a column's values, ordering numbers as numbers."""
    key_of = sort_key or bind

    def compare(left, right, _data=None) -> int:
        try:
            first, second = key_of(unwrap(left)), key_of(unwrap(right))
        except Exception:  # noqa: BLE001 - an unsortable row compares equal
            return 0
        if numeric and not isinstance(first, (int, float)):
            first, second = _numeric(first), _numeric(second)
        if first == second:
            return 0
        try:
            return -1 if first < second else 1
        except TypeError:
            return -1 if str(first) < str(second) else 1

    return compare


def _numeric(value) -> float:
    """Read a formatted amount back as a number, so 1,000 sorts above 900."""
    text = str(value).strip().replace(",", "")
    negative = text.startswith("(") or text.startswith("-")
    text = text.strip("()-$ ")
    try:
        number = float(text or 0)
    except ValueError:
        return 0.0
    return -number if negative else number


def sorted_model(column_view: Gtk.ColumnView, model):
    """Wrap a model so clicking a column header actually reorders the rows.

    Setting a sorter on a column only tells the header what to draw; nothing moves
    until the model itself is sorted by the view's sorter. For a tree, the sorter
    has to be wrapped in a ``Gtk.TreeListRowSorter`` so each level is sorted within
    its parent — sorting the flattened list would tear children away from the rows
    they belong to.
    """
    sorter = column_view.get_sorter()
    if sorter is None:
        return model
    if isinstance(model, Gtk.TreeListModel):
        sorter = Gtk.TreeListRowSorter.new(sorter)
    return Gtk.SortListModel.new(model, sorter)


def remember_sort(column_view: Gtk.ColumnView, section: str, settings=None) -> None:
    """Keep the column a table is sorted by, and its order, between runs.

    The column is remembered by its title, as :func:`column_menu` remembers the
    rest of a table's layout; a title no longer shown sorts by nothing.
    """
    if settings is None:
        return
    columns = column_view.get_columns()
    by_title = {
        columns.get_item(i).get_title(): columns.get_item(i) for i in range(columns.get_n_items())
    }
    restoring = {"busy": True}
    chosen = by_title.get(settings.get(section, "sort") or "")
    if chosen is not None and chosen.get_sorter() is not None:
        descending = settings.get(section, "sort-order") == "descending"
        column_view.sort_by_column(
            chosen, Gtk.SortType.DESCENDING if descending else Gtk.SortType.ASCENDING
        )
    restoring["busy"] = False
    sorter = column_view.get_sorter()
    if sorter is None:
        return

    def remember(*_args) -> None:
        if restoring["busy"]:
            return
        primary = sorter.get_primary_sort_column()
        if primary is None:
            settings.remove(section, "sort")
            settings.remove(section, "sort-order")
        else:
            settings.set(section, "sort", primary.get_title())
            descending = sorter.get_primary_sort_order() == Gtk.SortType.DESCENDING
            settings.set(section, "sort-order", "descending" if descending else "ascending")
        settings.save()

    sorter.connect("changed", remember)


def _columns_of(column_view: Gtk.ColumnView) -> list[Gtk.ColumnViewColumn]:
    columns = column_view.get_columns()
    return [columns.get_item(i) for i in range(columns.get_n_items())]


def _optional(column_view: Gtk.ColumnView) -> frozenset[str]:
    """The titles of ``column_view``'s columns hidden until the person shows them."""
    return getattr(column_view, "optional_columns", frozenset())


def show_chosen_columns(view_id: str, column_view: Gtk.ColumnView, settings=None) -> None:
    """Show the columns the person chose for ``view_id``: every column but those they
    hid, and of the columns hidden at first (``optional_columns``), those they showed."""
    optional = _optional(column_view)
    section = f"columns:{view_id}"
    hidden = set(settings.get_list(section, "hidden")) if settings is not None else set()
    shown = set(settings.get_list(section, "shown")) if settings is not None else set()
    for column in _columns_of(column_view):
        title = column.get_title()
        column.set_visible(title in shown if title in optional else title not in hidden)


def remember_chosen_columns(view_id: str, column_view: Gtk.ColumnView, settings=None) -> None:
    """Keep which columns show, by title (#406): those hidden of the columns shown at
    first, and those shown of the columns hidden at first, so a column added in a
    later release starts as that release sets it."""
    if settings is None:
        return
    optional = _optional(column_view)
    section = f"columns:{view_id}"
    columns = _columns_of(column_view)
    settings.set(
        section,
        "hidden",
        [c.get_title() for c in columns if not c.get_visible() and c.get_title() not in optional],
    )
    settings.set(
        section,
        "shown",
        [c.get_title() for c in columns if c.get_visible() and c.get_title() in optional],
    )
    settings.save()


def column_choices(view_id: str, column_view: Gtk.ColumnView, settings=None) -> Gtk.Box:
    """A list of one table's columns to show, hide, and order: a check box and an
    earlier and a later arrow for each. Each table's column menu holds one, and so
    does Preferences → Dashboard for the Dashboard's tables, so both work alike.

    Moving a column moves it in the table, which remembers its order
    (:func:`arrange_columns`); ``box.fill()`` redraws the list from the table.
    """
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)

    def move(column: Gtk.ColumnViewColumn, step: int) -> None:
        current = _columns_of(column_view)
        index = current.index(column)
        target = index + step
        if index > 0 and 0 < target < len(current):
            column_view.insert_column(target, column)
        fill()

    def fill() -> None:
        while (child := box.get_first_child()) is not None:
            box.remove(child)
        current = _columns_of(column_view)
        for index, column in enumerate(current):
            title = column.get_title()
            line = Gtk.Box(spacing=4)
            check = Gtk.CheckButton(label=title or f"Column {index + 1}", hexpand=True)
            check.set_active(column.get_visible())
            if index == 0:
                # Hiding the first column leaves a view with nothing to read, and in a
                # tree view it takes the expander with it.
                check.set_sensitive(False)

            def on_toggled(button, target=column) -> None:
                target.set_visible(button.get_active())
                remember_chosen_columns(view_id, column_view, settings)

            check.connect("toggled", on_toggled)
            line.append(check)
            # The first column stays first; every other moves among the rest, as
            # dragging its heading does.
            for icon, step, tip in (
                ("go-up-symbolic", -1, "Move earlier"),
                ("go-down-symbolic", 1, "Move later"),
            ):
                arrow = Gtk.Button(icon_name=icon, has_frame=False, tooltip_text=tip)
                target = index + step
                arrow.set_sensitive(index > 0 and 0 < target < len(current))
                arrow.connect("clicked", lambda _b, c=column, st=step: move(c, st))
                arrow.update_property(
                    [Gtk.AccessibleProperty.LABEL], [f"{tip}: {title or index + 1}"]
                )
                line.append(arrow)
            box.append(line)

    box.fill = fill
    fill()
    return box


def column_menu(
    view_id: str,
    column_view: Gtk.ColumnView,
    settings=None,
    table_label: str | None = None,
) -> Gtk.MenuButton:
    """A menu for showing, hiding, and ordering one table's columns.

    It belongs in that table's own header (see :func:`table_section`), never in a
    view's toolbar, and its tooltip names the table: two identical icons in one
    toolbar could not be told apart (#153).

    Hidden columns, their order, and the widths they are dragged to are remembered
    by *title* rather than by position, so adding a column in a later release cannot
    shuffle a saved layout onto the wrong ones — which would make remembering worse
    than not remembering (#406). A column listed in the table's ``optional_columns``
    is hidden until the person shows it.
    """
    arrange_columns(column_view, f"columns:{view_id}", settings)
    show_chosen_columns(view_id, column_view, settings)

    popover = Gtk.Popover()
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    for side in ("top", "bottom", "start", "end"):
        getattr(box, f"set_margin_{side}")(8)
    caption = Gtk.Label(label="Columns", xalign=0)
    caption.add_css_class("summary-label")
    box.append(caption)
    choices = column_choices(view_id, column_view, settings)
    box.append(choices)
    popover.set_child(box)
    popover.connect("show", lambda *_: choices.fill())
    button = Gtk.MenuButton(icon_name="view-more-symbolic", popover=popover)
    button.set_has_frame(False)
    button.set_valign(Gtk.Align.CENTER)
    button.set_tooltip_text(
        f"Choose {table_label} columns" if table_label else "Show or hide columns"
    )
    button.column_view = column_view
    return button


def arrange_columns(column_view: Gtk.ColumnView, section: str, settings=None) -> None:
    """Columns drag into a new order and to a new width; both are remembered (#406).

    Only one column takes the table's spare width (the last one marked to expand),
    so narrowing any other column widens that one rather than its neighbour, and a
    column dragged to a width keeps it.
    """
    columns = column_view.get_columns()

    def items() -> list[Gtk.ColumnViewColumn]:
        return [columns.get_item(i) for i in range(columns.get_n_items())]

    column_view.set_reorderable(True)
    expanding = [column for column in items() if column.get_expand()]
    for column in expanding[:-1]:
        column.set_expand(False)
    if settings is None:
        return
    restoring = {"busy": True}
    first = items()[0] if items() else None
    by_title = {column.get_title(): column for column in items()}
    position = 1
    for title in settings.get_list(section, "order"):
        column = by_title.get(title)
        if column is None or column is first:
            continue
        column_view.insert_column(position, column)
        position += 1
    for column in items():
        width = settings.get_int(section, f"width:{column.get_title()}", 0)
        if width > 0:
            column.set_fixed_width(width)

    def remember_order(_model, _position: int, removed: int, added: int) -> None:
        # Moving a column removes it and then inserts it again; act on the insert.
        if restoring["busy"] or (removed and not added):
            return
        current = items()
        if current and first is not None and current[0] is not first:
            # The first column holds the tree's expander and what the row is: keep it.
            restoring["busy"] = True
            column_view.insert_column(0, first)
            restoring["busy"] = False
            current = items()
        settings.set(section, "order", [column.get_title() for column in current])
        settings.save()

    def remember_width(column: Gtk.ColumnViewColumn, _param) -> None:
        if restoring["busy"]:
            return
        width = column.get_fixed_width()
        key = f"width:{column.get_title()}"
        if width > 0:
            settings.set(section, key, width)
        else:
            settings.remove(section, key)
        settings.save()

    columns.connect("items-changed", remember_order)
    for column in items():
        column.connect("notify::fixed-width", remember_width)
    restoring["busy"] = False


def table_section(
    column_view: Gtk.ColumnView,
    view_id: str,
    settings=None,
    *,
    title: str = "",
    table_label: str | None = None,
) -> Gtk.Box:
    """A table with its own header: a heading and the table's column chooser.

    Returns a vertical box holding the header row and a ``Gtk.ScrolledWindow``
    around ``column_view``; ``section.heading``, ``section.chooser``, and
    ``section.scroller`` expose the parts so a view can size them.
    """
    section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    section.add_css_class("table-section")
    header = Gtk.Box(spacing=8)
    heading = Gtk.Label(label=title, xalign=0)
    heading.add_css_class("total-row")
    heading.set_hexpand(True)
    header.append(heading)
    chooser = column_menu(view_id, column_view, settings, table_label or title or None)
    header.append(chooser)
    section.append(header)
    scroller = Gtk.ScrolledWindow(child=column_view)
    # No horizontal scrolling: when the window narrows, the table's columns
    # shrink toward their minimums (text ellipsizes, amounts stay whole) so every
    # visible column stays on screen (#154). Below the sum of those minimums the
    # window itself stops shrinking.
    scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    section.append(scroller)
    section.heading = heading
    section.chooser = chooser
    section.scroller = scroller
    return section


def toolbar(*widgets: Gtk.Widget) -> Gtk.Box:
    box = Gtk.Box(spacing=8)
    for margin in ("top", "bottom", "start", "end"):
        getattr(box, f"set_margin_{margin}")(8)
    for widget in widgets:
        box.append(widget)
    return box
