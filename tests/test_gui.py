"""Tests that build real widgets against a live GTK 4 runtime.

Skipped automatically where GTK is unavailable, so the suite still passes on a
headless build machine — but where GTK *is* present these are the only tests that
can catch the failures that matter most in this layer: a relative import that
resolves to nothing, a GTK method that was renamed, a cell factory handed a
wrapper object it did not expect. None of those are visible to a compile check.

The application is registered rather than run, so widgets are constructed and
bound without entering a main loop and no test can hang waiting for one.
"""

from __future__ import annotations

import gc
import importlib
import itertools
import json
import os
import re
import shutil
import sys
import threading
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from html import escape
from pathlib import Path

import pytest

# Import through the project's own entry point rather than reaching for
# gi.repository here: that is where versions are pinned and where PyGObject's
# import-time noise is suppressed. A test that imports gi directly reintroduces
# both problems for the whole session, since the first import is the one that counts.
try:
    gi_setup = importlib.import_module("breadsched.gui.gi_setup")
except (ImportError, ValueError) as exc:
    # PyGObject can be installed while the GTK 4 typelib is absent. In that case
    # gi.require_version raises ValueError rather than ImportError; it is still an
    # unavailable GTK runtime, not a test-collection failure.
    pytest.skip(f"GTK 4 unavailable: {exc}", allow_module_level=True)
Gdk, GLib, Gtk, Pango = gi_setup.Gdk, gi_setup.GLib, gi_setup.Gtk, gi_setup.Pango

try:
    # Gtk.init_check() reports True even with no display, so it cannot be trusted
    # as a probe. Gtk.init() raises RuntimeError in that case, and a real display
    # connection is what these tests actually need.
    Gtk.init()
    _DISPLAY_OK = Gdk.Display.get_default() is not None
except RuntimeError:  # pragma: no cover - machine dependent
    _DISPLAY_OK = False

pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(not _DISPLAY_OK, reason="no GTK 4 runtime or display"),
]

from breadsched import APP_ID  # noqa: E402
from breadsched.gen.db.sqlite import DbSQLite  # noqa: E402
from breadsched.gen.engine.periods import ReportingPeriod  # noqa: E402
from breadsched.gen.lib import (  # noqa: E402
    Account,
    AccountType,
    Money,
    PeriodType,
    PlanningFlowKind,
    Recurrence,
    ScheduledSplit,
    ScheduledTransaction,
    ScheduledVersion,
    Split,
    Transaction,
)
from breadsched.gui.app import BreadSchedApplication  # noqa: E402
from breadsched.gui.viewmanager import CATEGORIES, ViewManager  # noqa: E402
from breadsched.gui.views._base import unwrap  # noqa: E402

CATEGORY_KEYS = [key for key, _label, _icon in CATEGORIES]


_APP_IDS = itertools.count()


def _gtk_descendants(widget):
    """Every widget under ``widget``, depth first."""
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _gtk_descendants(child)
        child = child.get_next_sibling()


def _projection(window):
    """Return the Projection view after its worker has delivered the result."""
    view = window._views["projection"]
    assert view.wait_for_background()
    return view


@pytest.fixture
def app(tmp_path):
    """A registered application with an identity of its own.

    Every test builds a new application in the same process. Reusing one id makes
    the second register() fail with "an object is already exported" wherever a
    session bus exists — which is a developer's machine, not a CI runner, so the
    failure only shows up where it is least expected.
    """
    # The xdist worker keeps identities distinct between processes sharing a bus.
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main").replace("gw", "Worker")
    identifier = f"{APP_ID}.{worker.capitalize()}.Test{next(_APP_IDS)}"
    application = BreadSchedApplication(
        application_id=identifier,
        unique=False,
        settings_directory=tmp_path / "config",
    )
    application.register()
    application.do_startup()
    yield application
    for window in list(application.get_windows()):
        window.destroy()
    if application.db is not None:
        application.db.close()
    gc.collect()


@pytest.fixture
def window(app):
    # Most GUI tests exercise views and book lifecycle, not the startup due
    # review. A modal due window can iterate the main context and consume idle
    # repaint sources, making those tests order-dependent. DueDialog behavior has
    # dedicated tests below; production windows still prompt by default.
    return ViewManager(app, prompt_due_on_open=False)


def _imported_book(directory: Path, gnucash: str) -> Path:
    from breadsched.cli.main import main as cli

    path = directory / "gui.breadsched"
    cli(["init", str(path)])
    cli(["import", str(path), gnucash])
    return path


@pytest.fixture(scope="session")
def _populated_template(tmp_path_factory, gnucash_sqlite_writer):
    """The populated book, imported once for the whole run (each test copies it)."""
    directory = tmp_path_factory.mktemp("populated-template")
    source = gnucash_sqlite_writer(directory / "household.gnucash")
    return _imported_book(directory, source.path)


@pytest.fixture
def populated_book(request, tmp_path):
    """A real book on disk with imported data and a schedule, a test's own.

    Each test gets a copy of one book imported once per run: initialising and
    importing it for every test was most of the GTK suite's time. A test that also
    asks for ``gnucash_sqlite_path`` gets a book imported from that very file, so
    the import source the book remembers is the one the test holds.
    """
    if "gnucash_sqlite_path" in request.fixturenames:
        source = request.getfixturevalue("gnucash_sqlite_path")
        return str(_imported_book(tmp_path, source.path))
    template = request.getfixturevalue("_populated_template")
    path = tmp_path / template.name
    shutil.copy2(template, path)
    for suffix in ("-wal", "-shm"):
        sidecar = template.with_name(template.name + suffix)
        if sidecar.exists():
            shutil.copy2(sidecar, path.with_name(path.name + suffix))
    return str(path)


class TestModulesImport:
    def test_every_gui_module_imports_against_real_gtk(self):
        """The check that would have caught a relative import pointing nowhere."""
        import importlib
        import pkgutil

        import breadsched.gui

        failures = {}
        for module in pkgutil.walk_packages(breadsched.gui.__path__, "breadsched.gui."):
            try:
                importlib.import_module(module.name)
            except Exception as exc:  # noqa: BLE001 - reporting all of them at once
                failures[module.name] = f"{type(exc).__name__}: {exc}"
        assert failures == {}


class TestApplicationIdentity:
    """Two applications in one process must not fight over the session bus."""

    def test_two_applications_can_be_registered_at_once(self, app):
        second = BreadSchedApplication(application_id=f"{APP_ID}.Second", unique=False)
        second.register()
        assert second.get_is_registered()
        assert app.get_is_registered()

    def test_test_identities_are_valid_and_distinct_per_xdist_worker(self, app):
        from breadsched.gui.gi_setup import Gio

        identifier = app.get_application_id()
        assert Gio.Application.id_is_valid(identifier)
        worker = os.environ.get("PYTEST_XDIST_WORKER", "main").replace("gw", "Worker")
        assert f".{worker.capitalize()}.Test" in identifier

    def test_ci_runs_gtk_tests_serially_and_in_bounded_parallel(self):
        workflow = (Path(__file__).resolve().parent.parent / ".github/workflows/ci.yml").read_text(
            encoding="utf-8"
        )
        assert "xvfb-run -a .venv/bin/pytest -m gui -v" in workflow
        assert "dbus-run-session -- xvfb-run -a .venv/bin/pytest -m gui -n 4" in workflow
        # The rest of the suite runs with a display too, without a third GTK run.
        assert 'xvfb-run -a .venv/bin/pytest -m "not gui and not performance" -n auto' in workflow
        assert "run: xvfb-run -a .venv/bin/pytest\n" not in workflow

    def test_windows_use_the_installed_application_icon(self, app):
        assert Gtk.Window.get_default_icon_name() == APP_ID

    def test_the_default_identity_is_unchanged(self):
        application = BreadSchedApplication()
        assert application.get_application_id() == APP_ID


class TestEmptyWindow:
    def test_opens_with_a_placeholder(self, window):
        assert window.stack.get_visible_child_name() == "empty"

    def test_the_toolbar_has_an_icon_for_each_main_work_area(self, window):
        from breadsched.gui.view_catalog import TOOLBAR_VIEWS

        # The FSA Dashboard and Review are on the View menu only.
        assert list(window.view_buttons) == list(TOOLBAR_VIEWS)
        assert set(TOOLBAR_VIEWS) == set(CATEGORY_KEYS) - {"fsa-dashboard", "resolution"}

    def test_selecting_a_category_without_a_book_does_not_crash(self, window):
        window.lookup_action("show-category").activate(GLib.Variant.new_string("dashboard"))
        assert window.stack.get_visible_child_name() == "empty"


class TestDuePromptPolicy:
    def test_production_window_prompts_when_a_book_opens(self, app, populated_book, monkeypatch):
        calls = []
        production_window = ViewManager(app)
        monkeypatch.setattr(production_window, "prompt_for_due", lambda: calls.append(None))
        try:
            app.open_book(populated_book)
            assert calls == []

            # Due review waits until the parent window is mapped, so its modal
            # child cannot be covered when the parent appears (#295).
            _spin(lambda: False, seconds=0.3)
            assert calls == []
            production_window.present()
            assert _spin(lambda: bool(calls))
            assert calls == [None]
        finally:
            production_window.destroy()

    def test_prompt_can_be_suppressed_for_test_or_embedded_windows(
        self, app, populated_book, monkeypatch
    ):
        calls = []
        quiet_window = ViewManager(app, prompt_due_on_open=False)
        monkeypatch.setattr(quiet_window, "prompt_for_due", lambda: calls.append(None))
        try:
            app.open_book(populated_book)
            assert calls == []
        finally:
            quiet_window.destroy()


def _spin(done, seconds: float = 10.0) -> bool:
    """Run the GLib main loop until ``done()`` or ``seconds`` pass; return ``done()``."""
    import time

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        if not context.iteration(False):
            time.sleep(0.01)
    return done()


def _old_book(directory: Path) -> Path:
    """A book of the oldest supported schema, which opening must upgrade."""
    import sqlite3

    fixture = Path(__file__).parent / "fixtures" / "native" / "schema-13.sql"
    book = directory / "old.breadsched"
    with closing(sqlite3.connect(book)) as raw, raw:
        raw.executescript(fixture.read_text(encoding="utf-8"))
    return book


class TestDialogsStayInFront:
    """#295: a modal dialog must never be shown behind the window it blocks."""

    def test_an_alert_waits_until_its_window_is_on_screen(self, app, window, monkeypatch):
        shown = []
        monkeypatch.setattr(
            app,
            "_show_alert",
            lambda parent, message, done: shown.append((parent.get_mapped(), message)),
        )
        app._report("Something to say")
        _spin(lambda: False, seconds=0.3)
        assert shown == []  # the window is not on screen yet
        window.present()
        assert _spin(lambda: bool(shown))
        assert shown == [(True, "Something to say")]

    def test_a_remembered_old_book_is_upgraded_on_a_presented_window(
        self, app, window, tmp_path, monkeypatch
    ):
        book = _old_book(tmp_path)
        app.settings.set("general", "last_book_path", str(book))
        app.settings.save()
        seen = {}
        real_open = app.open_book

        def open_book(path):
            seen["mapped"] = window.get_mapped()
            seen["page"] = window.stack.get_visible_child_name()
            seen["text"] = window.busy_label.get_text()
            real_open(path)

        monkeypatch.setattr(app, "open_book", open_book)
        alerts = []
        monkeypatch.setattr(
            app,
            "_show_alert",
            lambda parent, message, done: alerts.append((parent.get_mapped(), message)),
        )

        app.do_activate()
        # The upgrade has not started: the window comes up first and says why.
        assert app.db is None
        assert window.stack.get_visible_child_name() == "busy"
        assert _spin(lambda: app.db is not None and bool(alerts))

        assert seen["mapped"] is True and seen["page"] == "busy"
        assert seen["text"].startswith("Upgrading old.breadsched from an earlier")
        assert "(schema 13)" in seen["text"]
        assert window.stack.get_visible_child_name() != "busy"
        [(parent_mapped, message)] = alerts
        assert parent_mapped and "upgraded to the current format" in message

    def test_a_remembered_book_opens_behind_an_opening_page(self, app, window, populated_book):
        """#389: the window comes up at once and says what it is doing."""
        app.settings.set("general", "last_book_path", populated_book)
        app.settings.save()
        app.do_activate()
        # Never the empty-book chooser: the "Opening…" page, then the book.
        assert window.stack.get_visible_child_name() == "busy"
        assert window.busy_label.get_text() == "Opening gui.breadsched…"
        # The page is the start-up splash: it shows the logo.
        from breadsched.gui.widgets.brand import LogoPicture

        busy = window.stack.get_child_by_name("busy")
        assert any(
            isinstance(item, LogoPicture) and item.size == (320, 272) for item in _descendants(busy)
        )
        assert _spin(lambda: app.db is not None)
        assert _spin(lambda: window.stack.get_visible_child_name() != "busy")
        assert window.stack.get_visible_child_name() != "empty"

    def test_opening_an_old_book_shows_progress_then_the_book(
        self, app, window, tmp_path, monkeypatch
    ):
        book = _old_book(tmp_path)
        monkeypatch.setattr(app, "_show_alert", lambda *_: None)
        window.present()
        assert _spin(window.get_mapped)
        app.open_book_announced(str(book), window=window, failure="Could not open the book")
        assert window.stack.get_visible_child_name() == "busy"
        assert _spin(lambda: app.db is not None)
        assert app.book_path == str(book)
        assert window.stack.get_visible_child_name() != "busy"

    def test_an_upgrade_tells_the_watchdog_it_is_slow_on_purpose(
        self, app, window, tmp_path, monkeypatch
    ):
        from contextlib import contextmanager

        from breadsched.gui import watchdog

        announced = []

        @contextmanager
        def busy(doing, allow=watchdog.BUSY_SECONDS):
            announced.append((doing, allow, app.db is None))
            yield

        monkeypatch.setattr(watchdog, "busy", busy)
        monkeypatch.setattr(app, "_show_alert", lambda *_: None)
        window.present()
        assert _spin(window.get_mapped)
        app.open_book_announced(
            str(_old_book(tmp_path)), window=window, failure="Could not open the book"
        )
        assert _spin(lambda: app.db is not None)
        # Announced before the book was opened, with the longer allowance.
        assert announced == [("upgrading your book", watchdog.BUSY_SECONDS, True)]

    def test_a_failed_upgrade_returns_to_the_start_screen_and_says_why(
        self, app, window, tmp_path, monkeypatch
    ):
        book = _old_book(tmp_path)
        reported = []
        monkeypatch.setattr(app, "_report", reported.append)

        def fail(_path):
            raise RuntimeError("disk full")

        monkeypatch.setattr(app, "open_book", fail)
        window.present()
        app.open_book_announced(str(book), window=window, failure="Could not open the book")
        assert _spin(lambda: bool(reported))
        assert reported == ["Could not open the book: disk full"]
        assert window.stack.get_visible_child_name() == "empty"

    def test_a_lock_that_may_be_stale_can_be_removed(self, app, window, tmp_path, monkeypatch):
        """#501: the desktop names the lock file and offers to remove it."""
        import json

        from breadsched.gen.db.book_lock import BookWriterLock
        from breadsched.gen.db.sqlite import DbSQLite

        book = tmp_path / "book.breadsched"
        db = DbSQLite()
        db.load(str(book))
        db.close()
        lock = BookWriterLock.lock_path(str(book))
        lock.write_text(json.dumps({"pid": 1, "host": "elsewhere", "token": "x"}))
        offered = []
        monkeypatch.setattr(app, "_offer_unlock", lambda *args: offered.append(args))
        # As at start-up, which otherwise only logs a book it cannot open.
        app.open_book_announced(str(book), window=window, failure=None)
        ((path, locked, message),) = offered
        assert app.db is None and str(lock) in message
        app.remove_lock_and_open(path, locked)
        assert app.db is not None and app.book_path == str(book)


class TestBranding:
    """The application icon and the BreadSched logo come from the package itself."""

    def test_the_packaged_icon_is_found_without_an_installed_one(self, app):
        from breadsched import APP_ID
        from breadsched.gui.gi_setup import Gdk, Gtk

        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        assert theme.has_icon(APP_ID)
        assert Gtk.Window.get_default_icon_name() == APP_ID

    def test_the_about_dialog_and_start_screen_show_the_logo(self, app, window, monkeypatch):
        from breadsched.gui.gi_setup import Gtk
        from breadsched.gui.widgets.brand import LogoPicture

        shown = []
        monkeypatch.setattr(Gtk.AboutDialog, "present", lambda dialog: shown.append(dialog))
        app.on_about()
        [about] = shown
        logo = about.get_logo()
        assert logo is not None and (logo.get_width(), logo.get_height()) == (640, 545)
        # With no book, the start screen leads with the logo in place of a title.
        empty = window.stack.get_child_by_name("empty")
        assert any(
            isinstance(item, LogoPicture) and item.size == (240, 204)
            for item in _descendants(empty)
        )


def settings_checked(dialog, row):
    """The accounts checked to add to a Preferences Dashboard group."""
    return dialog.dashboard.checked(row)


class TestDialogsDoNotBlock:
    """A dialog moves on its own and leaves the main window working (a modal
    dialog is attached to its window by some window managers and blocks every
    other window of the application); only a confirmation or a progress window is
    modal."""

    #: The windows that stay modal: they ask a question to answer first, or show
    #: work that must finish (file, then what the line opens).
    MODAL = {
        ("app.py", "Gtk.AlertDialog"),
        ("undo.py", "Undoing"),
        ("views/projection.py", "Calculating projection"),
        ("views/scheduled.py", "Duplicate scheduled transaction"),
        ("views/scheduled.py", "Delete scheduled transaction"),
        ("dialogs/scenario_manager_dialog.py", "Delete scenario"),
        ("widgets/confirm.py", "Gtk.AlertDialog"),
    }

    def test_only_confirmations_and_progress_windows_are_modal(self):
        root = Path(__file__).resolve().parents[1] / "src" / "breadsched" / "gui"
        found = set()
        for path in root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"modal=True|set_modal\(True\)", text):
                # The call the keyword belongs to: the nearest opening before it.
                start = max(
                    text.rfind("AlertDialog(", 0, match.start()),
                    text.rfind("title=", 0, match.start()),
                )
                opened = text[start : match.start()]
                name = path.relative_to(root).as_posix()
                if opened.startswith("AlertDialog("):
                    found.add((name, "Gtk.AlertDialog"))
                else:
                    found.add((name, opened.split('"')[1].rstrip("…")))
        assert found == self.MODAL

    def test_a_dialog_is_not_modal_and_closes_with_its_window(self, app, window, populated_book):
        from breadsched.gui.dialogs.rules_dialog import RulesDialog

        app.open_book(populated_book)
        window.present()
        dialog = RulesDialog(window, app.db)
        dialog.present()
        try:
            assert _spin(dialog.get_mapped)
            assert dialog.get_modal() is False
            assert dialog.get_destroy_with_parent() is True
            assert window.get_sensitive()
        finally:
            dialog.destroy()

    def test_the_dialogs_over_a_window_close_with_its_book_and_the_guide_stays(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.rules_dialog import RulesDialog
        from breadsched.gui.user_guide import UserGuideWindow
        from breadsched.gui.widgets.bounded import BoundedWindow

        app.open_book(populated_book)
        window.present()
        dialog = RulesDialog(window, app.db)
        dialog.present()
        child = BoundedWindow(title="Child", transient_for=dialog)
        child.present()
        guide = UserGuideWindow(app, window)
        guide.present()
        try:
            assert _spin(dialog.get_mapped)
            # A dialog still open when the book closes reads the closed book.
            window.book_closing()
            open_now = Gtk.Window.list_toplevels()
            assert dialog not in open_now and child not in open_now
            assert guide in open_now
        finally:
            guide.destroy()
            window.destroy()


class TestStartupDialogsTakeTurns:
    """One modal dialog at a time over the main window.

    Upgrading a book that also had schedules due opened the upgrade notice and the
    due review together: the notice, hidden behind the review, took every input,
    so the review's buttons did nothing and the main window stayed greyed out.
    """

    def _recording_alerts(self, app, monkeypatch):
        alerts: list[tuple[str, object]] = []
        monkeypatch.setattr(
            app,
            "_show_alert",
            lambda parent, message, done: alerts.append((message, done)),
        )
        return alerts

    def test_the_upgrade_notice_comes_first_and_the_due_review_waits_for_it(
        self, app, populated_book, monkeypatch
    ):
        from breadsched.gui import app as app_module

        monkeypatch.setattr(app_module, "book_open_notice", lambda *_a, **_k: "Upgraded.")
        alerts = self._recording_alerts(app, monkeypatch)
        window = ViewManager(app)
        reviews = []

        def due():
            review = Gtk.Window(transient_for=window, modal=True, title="Due")
            review.present()
            reviews.append(review)
            return review

        monkeypatch.setattr(window, "prompt_for_due", due)
        monkeypatch.setattr(window, "prompt_for_held_imports", lambda: None)
        try:
            app.open_book(populated_book)
            window.present()
            assert _spin(lambda: bool(alerts))
            assert [message for message, _done in alerts] == ["Upgraded."]
            _spin(lambda: False, seconds=0.3)
            assert reviews == []  # the review waits while the notice is open
            alerts[0][1]()  # dismiss the notice
            assert _spin(lambda: bool(reviews))
            reviews[0].close()
            assert _spin(lambda: not window._modal_active)
        finally:
            for review in reviews:
                review.destroy()
            window.destroy()

    def test_alerts_over_the_main_window_open_one_after_another(self, app, monkeypatch):
        alerts = self._recording_alerts(app, monkeypatch)
        window = ViewManager(app, prompt_due_on_open=False)
        try:
            window.present()
            app._report("first")
            app._report("second")
            assert _spin(lambda: bool(alerts))
            _spin(lambda: False, seconds=0.3)
            assert [message for message, _done in alerts] == ["first"]
            alerts[0][1]()
            assert _spin(lambda: len(alerts) == 2)
            assert alerts[1][0] == "second"
            alerts[1][1]()
            assert _spin(lambda: not window._modal_active)
        finally:
            window.destroy()

    def test_a_real_alert_reports_its_dismissal(self, app, monkeypatch):
        """The production alert calls back when dismissed, so the queue moves on."""
        window = ViewManager(app, prompt_due_on_open=False)
        dismissed = []
        try:
            window.present()
            assert _spin(window.get_mapped)
            app._show_alert(window, "Dismiss me", lambda: dismissed.append(True))

            def shown_dialogs():
                return [
                    w
                    for w in Gtk.Window.list_toplevels()
                    if w is not window and w.get_transient_for() is window and w.get_visible()
                ]

            assert _spin(lambda: bool(shown_dialogs()))
            for dialog in shown_dialogs():
                dialog.close()
            assert _spin(lambda: dismissed == [True])
        finally:
            window.destroy()


class TestOpeningABook:
    def test_opening_leaves_the_placeholder_behind(self, app, window, populated_book):
        app.open_book(populated_book)
        # Whatever is first in CATEGORIES is what a book opens on.
        assert window.stack.get_visible_child_name() == CATEGORIES[0][0]

    def test_the_header_reports_the_contents(self, app, window, populated_book):
        app.open_book(populated_book)
        accounts, transactions = window.status.get_text().split("\n")
        assert accounts.endswith(" accounts") and transactions.endswith(" transactions")
        # Stacked right after the view's own commands, not pushed to the far end.
        assert window.view_tools.get_next_sibling() is window.status
        assert window.status.get_hexpand() is False

    def test_the_book_counts_show_only_on_the_summary_views(self, app, window, populated_book):
        """#361: the counts belong with the Dashboard and Accounts."""
        from breadsched.gui.viewmanager import SUMMARY_VIEWS

        app.open_book(populated_book)
        for key, _label, _icon in CATEGORIES:
            window.show_category(key)
            assert window.status.get_visible() is (key in SUMMARY_VIEWS), key
        assert SUMMARY_VIEWS == {"dashboard", "accounts"}

    def test_open_and_import_are_menu_commands_not_toolbar_icons(self, app, window):
        """#361: Open and Import are reached from the File menu and start screen."""
        actions = {button.get_action_name() for button in window.tool_buttons.values()}
        assert not {"app.open", "app.import", "win.open", "win.import"} & actions

    def test_the_title_names_the_file(self, app, window, populated_book):
        app.open_book(populated_book)
        assert "gui.breadsched" in window.get_title()

    def test_a_new_empty_book_also_opens(self, app, window, tmp_path):
        """The reported failure: New Book wrote the file but never displayed it."""
        from breadsched.cli.main import main as cli

        path = tmp_path / "fresh.breadsched"
        cli(["init", str(path)])
        app.open_book(str(path))
        assert window.stack.get_visible_child_name() == CATEGORIES[0][0]

    def test_opening_a_second_book_switches_cleanly(self, app, window, populated_book, tmp_path):
        from breadsched.cli.main import main as cli

        app.open_book(populated_book)
        second = tmp_path / "second.breadsched"
        cli(["init", str(second)])
        app.open_book(str(second))
        assert "second.breadsched" in window.get_title()
        assert window.stack.get_visible_child_name() == CATEGORIES[0][0]

    def test_reopening_the_same_category_still_repaints(self, app, window, populated_book):
        """Row 0 is already selected the second time, so selection cannot be relied on."""
        app.open_book(populated_book)
        assert window.stack.get_visible_child_name() == CATEGORIES[0][0]
        window.show_category("plan")
        app.open_book(populated_book)
        # A book opens on the Dashboard, its pinned first tab; the Plan tab comes
        # back behind it on the reopened book, not left as a stale page.
        assert window.stack.get_visible_child_name() == "dashboard"
        assert ("plan", "Plan") in window.tabs
        assert window._views["plan"].db is app.db


class TestDashboardIsHome:
    """The Dashboard is where a book opens: pinned first, with its cash-flow chart."""

    def test_a_book_opens_on_the_pinned_dashboard_with_its_cash_flow_chart(
        self, app, window, tmp_path
    ):
        from breadsched.gen.sample_book import create_sample_book

        path = tmp_path / "sample.breadsched"
        create_sample_book(path, as_of=date.today())
        app.open_book(str(path))

        assert window.tabs[0] == ("dashboard", "Dashboard")
        assert window._tabs[0].pinned and window._current_tab() is window._tabs[0]
        view = window._views["dashboard"]
        from breadsched.gui.widgets.model_chart import ModelChartView

        cash_flow = view.section("cash_flow")
        [chart_view] = [w for w in _descendants(cash_flow) if isinstance(w, ModelChartView)]
        chart = chart_view.model
        assert chart is not None and chart.key == "dashboard-cash-flow"
        # The sample book has bills and pay inside the period, so the chart shows,
        # under its title, as wide as the Dashboard below the summary figures.
        assert not chart.empty
        assert chart.title in cash_flow.text()
        assert view.placement("cash_flow") == (0, 2, 4, 2)

        # Hiding its section in Configure Dashboard hides the chart.
        from breadsched.api.local import book_server
        from breadsched.gen.services import SaveDashboardConfig

        book_server(app.db).save_dashboard_settings(
            SaveDashboardConfig(sections={"cash_flow": False})
        )
        view.refresh()
        assert view.section("cash_flow") is None

    def test_the_dashboard_draws_its_breadlets_until_they_are_hidden(self, app, window, tmp_path):
        from breadsched.api.local import book_server
        from breadsched.gen.sample_book import create_sample_book
        from breadsched.gen.services import SaveDashboardConfig

        path = tmp_path / "sample.breadsched"
        create_sample_book(path, as_of=date.today())
        app.open_book(str(path))
        view = window._views["dashboard"]
        # Every item is a breadlet, the Dashboard's own sections first, in order.
        assert view.shown_sections()[:2] == ["summary", "cash_flow"]
        assert view.shown_sections()[-2:] == [
            "recent-income-and-spending",
            "spending-this-month",
        ]
        assert view.section("bills").get_name() == "breadlet-bills"
        # Printing the Dashboard prints its breadlets after its own sections.
        printed = view.printable_report()
        assert "Income and spending, last six months" in printed.text()

        book_server(app.db).save_dashboard_settings(
            SaveDashboardConfig(sections={"breadlet:spending-this-month": False})
        )
        view.refresh()
        assert "spending-this-month" not in view.shown_sections()
        assert "recent-income-and-spending" in view.shown_sections()

    def test_configure_dashboard_lists_the_breadlets_beside_the_sections(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.dashboard_settings import DashboardSettings

        app.open_book(populated_book)
        dialog = DashboardSettings(app.db)
        check = dialog.section_checks["breadlet:spending-this-month"]
        assert check.get_label() == "Spending this month" and check.get_active()


class TestArrangeDashboard:
    """Arrange Dashboard: move, resize, hide and add items on the Dashboard's grid."""

    @pytest.fixture
    def view(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("dashboard")
        return window._views["dashboard"]

    @staticmethod
    def _saved(app):
        from user_fixtures import own_preference

        from breadsched.gen.services.dashboard_config import dashboard_settings

        return dashboard_settings(app.db, own_preference(app.db, "dashboard"))

    def test_arrange_is_a_toolbar_action_and_shows_each_tiles_controls(self, view, window):
        from breadsched.gui.view_catalog import VIEW_ACTIONS

        arrange = next(item for item in VIEW_ACTIONS["dashboard"] if item.name == "arrange")
        assert arrange.toolbar and arrange.handler == "_on_arrange"
        assert view.arrange_bar.get_visible() is False
        window.lookup_action("dashboard-arrange").activate(None)
        assert view.arranging and view.arrange_bar.get_visible()
        tile = view.tiles["bills"]
        assert "arranging" in tile.get_css_classes()
        assert int(tile.width_spin.get_value()) == 2 and int(tile.height_spin.get_value()) == 3
        # While arranging, a row or card opens nothing.
        opened = []
        view.manager.open_schedule = opened.append
        view.follow("schedule:x")
        assert opened == []
        # The same action finishes arranging.
        window.lookup_action("dashboard-arrange").activate(None)
        assert not view.arranging and view.arrange_bar.get_visible() is False

    def test_items_move_resize_and_are_saved_as_ones_own(self, view, app):
        view.start_arranging()
        groups = view.placement("groups")
        view.move("bills", -1)  # before Account groups
        assert view.placement("bills")[:2] == groups[:2]
        # Dropping an item on the right half of another puts it after that one.
        tile = view.tiles["income"]
        assert view._on_drop(None, "goals", tile.get_width() + 1, 0, tile) is True
        keys = [item.key for item in view.items if item.shown]
        assert keys.index("goals") == keys.index("income") + 1
        assert view._on_drop(None, "nothing", 0, 0, tile) is False
        # The spin buttons and the corner both resize; the grid bounds them.
        view.tiles["bills"].width_spin.set_value(4)
        assert view.placement("bills")[2] == 4
        view.resize("bills", height=99)
        assert view.placement("bills")[3] == 8
        assert int(view.tiles["bills"].height_spin.get_value()) == 8
        view._resizing = (4, 8, 200.0)
        view._on_resize_update(None, -2 * (200 + 12), -3 * (120 + 12), "bills")
        assert view.placement("bills")[2:] == (2, 5)

        assert view.finish_arranging() is True
        saved = self._saved(app)
        bills = next(item for item in saved.breadlets if item.key == "bills")
        assert (bills.width, bills.height) == (2, 5)
        order = [item.key for item in saved.breadlets]
        assert order.index("bills") < order.index("groups")
        # The book's own Dashboard is unchanged; the view draws the saved one.
        from breadsched.gen.services.dashboard_config import dashboard_settings

        assert dashboard_settings(app.db).breadlets[3].key == "bills"
        assert view.placement("bills")[2:] == (2, 5)

    def test_hiding_and_adding_items_and_cancelling(self, view, app):
        view.start_arranging()
        view.show_item("income", False)
        assert "income" not in view.shown_sections()
        names = [child.get_label() for child in _children(view.add_list)]
        assert "Expected income" in names and "Pending reimbursables" in names
        [add] = [
            child
            for child in _children(view.add_list)
            if child.get_label() == "Pending reimbursables"
        ]
        add.emit("clicked")
        assert view.shown_sections()[-1] == "reimbursables"
        view.cancel_arranging()
        assert "income" in view.shown_sections()
        assert "reimbursables" not in view.shown_sections()
        assert self._saved(app).breadlets[0].key == "summary"

        view.start_arranging()
        view.show_item("income", False)
        view.resize("summary", width=1)
        assert view.finish_arranging() is True
        assert "income" not in view.shown_sections()
        view.start_arranging()
        view.reset_layout()
        assert view.placement("summary")[2] == 4
        assert view.finish_arranging() is True
        # Putting the layout back keeps a hidden item hidden.
        assert "income" not in view.shown_sections()
        assert self._saved(app).breadlets[0].width == 4

    def test_a_refused_arrangement_is_kept_on_screen_with_the_reason(self, view, monkeypatch):
        from dataclasses import replace

        view.start_arranging()
        view.items[0] = replace(view.items[0], width=9)
        assert view.finish_arranging() is False
        assert "1 to 4 columns" in view.arrange_status.get_text()
        assert view.arranging

    def test_a_narrow_window_stacks_the_same_items_in_one_column(self, view):
        adjustment = view.outer.get_hadjustment()
        adjustment.set_page_size(400)
        view._on_width(adjustment)
        assert view.columns == 1
        rows = [view.placement(key) for key in ("summary", "groups", "bills")]
        assert all(place[0] == 0 and place[2] == 1 for place in rows)
        assert rows[0][1] < rows[1][1] < rows[2][1]
        adjustment.set_page_size(1400)
        view._on_width(adjustment)
        assert view.columns == 4
        assert view.placement("summary")[2] == 4


class TestSetupGuide:
    """File → Setup Guide: questions a page at a time, a review, then one write."""

    def _fresh(self, app, tmp_path):
        from argparse import Namespace

        from breadsched.cli.book_commands import cmd_init

        path = tmp_path / "new.breadsched"
        cmd_init(Namespace(book=str(path), json=False))
        app.open_book(str(path))

    def test_the_guide_asks_page_by_page_and_sets_the_book_up(self, app, window, tmp_path):
        from breadsched.gui.dialogs.setup_dialog import SetupGuideDialog

        self._fresh(app, tmp_path)
        assert app.lookup_action("setup-guide").get_enabled()
        dialog = SetupGuideDialog(window, app.db, today=date(2026, 12, 8))
        try:
            assert dialog.heading.get_text() == "Step 1 of 7: Where you live"
            # The state is asked only in the United States.
            assert dialog.inputs["state"].get_visible()
            countries = [value for value, _label in dialog.plugin.options[0].choices]
            dialog.inputs["country"].set_selected(countries.index("CA"))
            assert not dialog.inputs["state"].get_visible()
            assert dialog.forward()
            assert dialog.heading.get_text() == "Step 2 of 7: Your home"
            assert dialog.inputs["rent"].get_visible()
            assert not dialog.inputs["mortgage_balance"].get_visible()
            dialog.inputs["rent"].set_text("a lot")
            # Transit, not a car: the pass is asked, the car loan is not.
            for value, button in dialog.form.checks["transport"]:
                button.set_active(value == "transit")
            assert dialog.inputs["transit_pass"].get_visible()
            assert not dialog.inputs["car_loan"].get_visible()
            while dialog.step < len(dialog.pages) - 1:
                dialog.forward()
            assert dialog.next_button.get_label() == "Review"
            dialog.inputs["banks"].set_text("Everyday: 900")

            # An answer it cannot use is said on its own page.
            assert not dialog.forward()
            assert dialog.heading.get_text() == "Step 2 of 7: Your home"
            assert dialog.message.get_text() == "Monthly rent must be an amount."
            dialog.inputs["rent"].set_text("1,250")
            while dialog.step < len(dialog.pages) - 1:
                dialog.forward()
            assert dialog.forward()
            assert dialog.heading.get_text() == "Step 7 of 7: Review"
            assert dialog.next_button.get_label() == "Set up the book"
            text = dialog.view.text()
            assert "Beginning plan" in text and "Everyday" in text and "1,250.00" in text
            assert dialog.proposal is not None and dialog.proposal.currency == "CAD"
            # Nothing is written until the household chooses to.
            assert app.db.get_account_by_name("Assets:Bank:Everyday") is None

            assert dialog.forward()
            assert dialog.heading.get_text() == "The book is set up"
            assert app.db.get_account_by_name("Assets:Bank:Everyday") is not None
            assert {item.name for item in app.db.iter_scheduled()} == {"Rent"}
            assert dialog.dismiss_button.get_label() == "Close"
            assert not dialog.next_button.get_visible()
        finally:
            dialog.destroy()

    def test_the_guide_is_offered_for_a_new_book_and_on_the_file_menu(self, app, window):
        from breadsched.gui.app import build_menu_model

        actions = _menu_actions(build_menu_model())
        assert {"app.new-guided", "app.setup-guide"} <= set(actions)
        # Without a book there is nothing to set up.
        assert not app.lookup_action("setup-guide").get_enabled()
        assert app.on_setup_guide() is None


class TestBreadletReports:
    """Reports → Breadlet Reports: a report breadlet's options, document and print."""

    def test_a_report_runs_with_its_options_and_prints(self, app, window, tmp_path, monkeypatch):
        from breadsched.gen.sample_book import create_sample_book
        from breadsched.gui import printing
        from breadsched.gui.dialogs.breadlets_dialog import BreadletReportsDialog
        from breadsched.gui.widgets.model_chart import ModelChartView

        path = tmp_path / "sample.breadsched"
        create_sample_book(path, as_of=date(2026, 3, 15))
        app.open_book(str(path))
        printed = []
        monkeypatch.setattr(printing, "print_document", lambda parent, doc: printed.append(doc))
        dialog = BreadletReportsDialog(
            window, app.db, "spending-by-category", today=date(2026, 3, 15)
        )
        try:
            assert dialog.breadlet.id == "spending-by-category"
            assert dialog.given() == {"start": "2026-03-01", "end": "2026-03-31"}
            dialog.inputs["start"].set_text("2026-02-01")
            assert dialog.run()
            assert dialog.view.document.subtitle == "2026-02-01 through 2026-03-31"
            assert "Housing | 1,450.00 | 74.4%" in dialog.view.text()
            charts = [
                child for child in _children(dialog.view) if isinstance(child, ModelChartView)
            ]
            assert [chart.model.kind for chart in charts] == ["pie"]
            dialog.print_report()
            assert [item.kind for item in printed] == ["spending-by-category"]

            # A refused option is said, and the report shown stays.
            dialog.inputs["end"].set_text("2026-01-01")
            assert not dialog.run()
            assert dialog.message.get_text() == "The end date is before the start date."
            assert dialog.view.document.kind == "spending-by-category"

            # Choosing another report shows its options and runs it.
            ids = [plugin.id for plugin in dialog.breadlets]
            dialog.choice.set_selected(ids.index("income-and-spending"))
            assert set(dialog.inputs) == {"start", "end", "period"}
            assert dialog.view.document.kind == "income-and-spending"
        finally:
            dialog.destroy()

    def test_reports_open_side_by_side_in_tabs_and_close(self, app, window, tmp_path):
        from breadsched.gen.sample_book import create_sample_book

        path = tmp_path / "sample.breadsched"
        create_sample_book(path, as_of=date.today())
        app.open_book(str(path))
        app.activate_action("open-report", GLib.Variant.new_string("spending-by-category"))
        app.activate_action("open-report", GLib.Variant.new_string("expense-explorer"))
        app.activate_action("open-report", GLib.Variant.new_string("tax-year"))
        reports = window.reports_window
        assert [tab.label for tab in reports.tabs] == [
            "Spending by category",
            "Expense Explorer",
            "Tax Year",
        ]
        assert reports.notebook.get_n_pages() == 3
        assert reports.current is reports.tabs[-1]
        # A breadlet's tab shows only that report: its chooser is hidden.
        spending = reports.tabs[0].report
        assert spending.choice.get_visible() is False and spending.view.document is not None
        # The report's own Close button closes its tab, and the tab's close button too.
        reports.tabs[-1].report.close()
        assert [tab.label for tab in reports.tabs] == ["Spending by category", "Expense Explorer"]
        reports.close_tab(reports.tabs[0])
        assert [tab.label for tab in reports.tabs] == ["Expense Explorer"]
        assert reports.notebook.get_n_pages() == 1
        # Opening another book closes the reports, which read the old one.
        app.open_book(str(path))
        assert window.reports_window is None


class TestEveryViewBuilds:
    @pytest.mark.parametrize("category", CATEGORY_KEYS)
    def test_view_survives_an_empty_book(self, app, window, tmp_path, category):
        from breadsched.cli.main import main as cli

        path = tmp_path / "empty.breadsched"
        cli(["init", str(path)])
        app.open_book(str(path))
        window.show_category(category)
        assert window.stack.get_visible_child_name() == category

    def test_switching_back_and_forth_is_safe(self, app, window, populated_book):
        """Every view, shown and left again and again on one book."""
        app.open_book(populated_book)
        for category in CATEGORY_KEYS:
            for _ in range(3):
                window.show_category("accounts")
                window.show_category(category)
            assert window.stack.get_visible_child_name() == category


class TestAccountTree:
    def test_the_tree_is_populated(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        model = view.column_view.get_model()
        assert model.get_n_items() > 0

    @staticmethod
    def _row_named(model, name):
        for index in range(model.get_n_items()):
            row = model.get_item(index)
            if unwrap(row).name == name:
                return row
        return None

    def test_a_collapsed_branch_stays_collapsed_through_refreshes_and_restarts(
        self, app, window, populated_book
    ):
        """Every redraw rebuilt the tree fully expanded, so a collapsed group opened
        again after any change, tab switch, or restart."""
        from breadsched.gen.utils.settings import Settings
        from breadsched.gui.views.accounts import COLLAPSED_SECTION

        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        assets = self._row_named(view.column_view.get_model(), "Assets")
        assert assets is not None and assets.get_expanded()  # branches open by default
        assets.set_expanded(False)
        view.refresh()  # what any change to the book does
        assert not self._row_named(view.column_view.get_model(), "Assets").get_expanded()
        window.show_category("dashboard")
        window.show_category("accounts")
        assert not self._row_named(view.column_view.get_model(), "Assets").get_expanded()
        # Kept on disk for this book, so the next run has it.
        stored = Settings(app.view_settings.path.stem, app.view_settings.directory)
        _settings, key = window.book_state_key()
        assert app.db.get_account_by_name("Assets").handle in stored.get(COLLAPSED_SECTION, key)
        # A window opened later (as after a restart) starts with it collapsed.
        later = ViewManager(app, prompt_due_on_open=False)
        try:
            later.show_category("accounts")
            model = later._views["accounts"].column_view.get_model()
            assert not self._row_named(model, "Assets").get_expanded()
            assert self._row_named(model, "Expenses").get_expanded()
            # Expanding it again is remembered too.
            self._row_named(model, "Assets").set_expanded(True)
            view._collapsed_loaded_for = None  # read again, as a new run would
            view.refresh()
            assert self._row_named(view.column_view.get_model(), "Assets").get_expanded()
        finally:
            later.destroy()

    def test_the_sort_column_and_order_are_remembered(self, app, window, populated_book):
        from breadsched.gui.gi_setup import Gtk

        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        columns = view.column_view.get_columns()
        balance = next(
            columns.get_item(i)
            for i in range(columns.get_n_items())
            if columns.get_item(i).get_title() == "Balance"
        )
        view.column_view.sort_by_column(balance, Gtk.SortType.DESCENDING)
        assert app.view_settings.get("columns:accounts", "sort") == "Balance"
        assert app.view_settings.get("columns:accounts", "sort-order") == "descending"
        view.refresh()
        sorter = view.column_view.get_sorter()
        assert sorter.get_primary_sort_column() is balance
        later = ViewManager(app, prompt_due_on_open=False)
        try:
            later.show_category("accounts")
            restored = later._views["accounts"].column_view.get_sorter()
            assert restored.get_primary_sort_column().get_title() == "Balance"
            assert restored.get_primary_sort_order() == Gtk.SortType.DESCENDING
        finally:
            later.destroy()

    def test_summary_cards_are_rendered(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        assert view.summary.get_first_child() is not None

    def test_double_clicking_an_account_opens_its_register(self, app, window, populated_book):
        """The register is the thing opened dozens of times a day, so it gets the
        gesture; editing has its own button."""
        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        model = view.column_view.get_model()

        first = unwrap(model.get_item(0))
        was_expanded = model.get_item(0).get_expanded()
        view._on_activated(view.column_view, 0)

        if first.placeholder:
            # A placeholder holds no entries of its own; it expands instead.
            assert model.get_item(0).get_expanded() is not was_expanded
            assert window.stack.get_visible_child_name() == "accounts"
        else:
            assert window.stack.get_visible_child_name() == "register"

    def test_a_leaf_account_opens_its_register(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        model = view.column_view.get_model()

        for index in range(model.get_n_items()):
            model.get_item(index).set_expanded(True)
        position = next(
            (
                index
                for index in range(model.get_n_items())
                if not unwrap(model.get_item(index)).placeholder
            ),
            None,
        )
        assert position is not None, "the book has no ordinary accounts"
        account = unwrap(model.get_item(position))

        view._on_activated(view.column_view, position)
        assert window.stack.get_visible_child_name() == "register"
        assert window._views["register"].account_handle == account.handle


class TestRegister:
    def test_rows_appear_for_an_account_with_history(self, app, window, populated_book):
        app.open_book(populated_book)
        handle = app.db.get_account_by_name("Assets:Checking Account").handle
        window.open_register(handle)
        view = window._views["register"]
        # Three transactions, then the blank transaction at the end (#158).
        assert len(view.sheet.rows) == 4
        assert view.sheet.rows[-1].kind == "blank"

    def test_column_headings_follow_the_account_type(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("register")
        view = window._views["register"]
        view.show_account(app.db.get_account_by_name("Assets:Checking Account").handle)
        assert view.sheet.headings()["increase"] == "Deposit"
        view.show_account(app.db.get_account_by_name("Credit Card").handle)
        assert view.sheet.headings()["increase"] == "Payment"

    def test_reconciliation_is_available_for_statement_accounts(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("register")
        view = window._views["register"]
        view.show_account(app.db.get_account_by_name("Assets:Checking Account").handle)
        _spin(lambda: view.sheet is not None)
        assert window.lookup_action("register-reconcile").get_enabled() is True

        view.show_account(app.db.get_account_by_name("Expenses:Rent").handle)
        _spin(lambda: not window.lookup_action("register-reconcile").get_enabled())
        assert window.lookup_action("register-reconcile").get_enabled() is False

    def test_the_blank_row_posts_one_balanced_two_split_transaction(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        assert checking is not None and rent is not None
        window.open_register(checking.handle)
        view = window._views["register"]
        grid = view.grid
        for column, text in (
            ("date", "2026-04-01"),
            ("num", "101"),
            ("description", "Blank-row rent"),
            ("transfer", "Expenses:Rent"),
            ("decrease", "25.50"),
        ):
            view.sheet.column = column
            grid.sync()
            grid.editor.set_text(text)
        assert grid.key(Gdk.KEY_Return, 0)

        posted = next(
            transaction
            for transaction in app.db.iter_transactions()
            if transaction.description == "Blank-row rent"
        )
        assert posted.imbalance() == Money(0)
        assert posted.num == "101"
        assert posted.split_for(checking.handle).value == Money("-25.50")
        assert posted.split_for(rent.handle).value == Money("25.50")
        draft = view.sheet.draft
        assert (draft.description, draft.decrease, draft.num) == ("", "", "")
        # A run of same-day entries needs no retyping.
        assert draft.date == "2026-04-01"
        assert "Posted Blank-row rent" in view.entry_status.get_text()

    def test_separate_register_windows_keep_independent_accounts(self, app, window, populated_book):
        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account")
        card = app.db.get_account_by_name("Credit Card")
        assert checking is not None and card is not None
        window.open_register(checking.handle)
        main_register = window._views["register"]

        child = window.open_register_window(checking.handle)
        assert child is not None
        assert len(window._register_windows) == 1
        child_register = window._register_windows[0][1]
        child_register.show_account(card.handle)
        main_register.filter_entry.set_text("rent")
        child_register.filter_entry.set_text("payment")

        assert main_register.account_handle == checking.handle
        assert child_register.account_handle == card.handle
        assert main_register.filter_entry.get_text() == "rent"
        assert child_register.filter_entry.get_text() == "payment"
        assert "Credit Card" in child.get_title()

        child.close()
        assert window._register_windows == []


class TestRegisterSelection:
    """Repopulating the account picker must not silently change the account."""

    def test_show_account_survives_the_picker_reset(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("register")
        view = window._views["register"]
        card = app.db.get_account_by_name("Credit Card").handle
        view.show_account(card)
        assert view.account_handle == card
        # The picker shows it too.
        assert view._pickable[view.account_picker.get_selected()].handle == card


def _grid_register(app, window, populated_book, *, extra=0, split=False):
    """The checking register drawn at 900x320, optionally with more history."""
    from breadsched.gen.lib import Split

    app.open_book(populated_book)
    db = app.db
    checking = db.get_account_by_name("Assets:Checking Account").handle
    rent = db.get_account_by_name("Expenses:Rent").handle
    with db.transaction("History") as txn:
        for day in range(extra):
            db.add_transaction(
                Transaction.simple(
                    date(2025, 1, 1) + timedelta(days=day), f"Filler {day}", rent, checking, "1"
                ),
                txn,
            )
        if split:
            three = Transaction(
                post_date=date(2025, 1, 1) + timedelta(days=extra // 2), description="Three-way"
            )
            savings = db.get_account_by_name("Assets:Savings Account") or db.get_account_by_name(
                "Credit Card"
            )
            three.splits = [
                Split(checking, Money(-70), memo="From checking"),
                Split(rent, Money(50)),
                Split(savings.handle, Money(20)),
            ]
            db.add_transaction(three, txn)
    window.open_register(checking)
    view = window._views["register"]
    view.grid.paint(900, 320)
    return view


def _security_account(db):
    """A fund account with one buy of 10.123 shares for 250.00, as GnuCash imports it."""
    from breadsched.gen.lib import Account, AccountType, Commodity, Split

    checking = db.get_account_by_name("Assets:Checking Account")
    usd = next(item for item in db.iter_commodities() if item.is_currency)
    fund = Commodity(namespace="FUND", mnemonic="VTTHX", fullname="Target 2035", fraction=1000)
    account = Account(
        name="VTTHX",
        atype=AccountType.INVESTMENT,
        parent=db.get_account_by_name("Assets").handle,
        commodity=fund.handle,
        commodity_scu=1000,
    )
    buy = Transaction(post_date=date(2026, 2, 3), description="Fund buy")
    buy.currency = usd.handle
    buy.splits = [
        Split(account.handle, Money("250"), quantity=Money("10.123")),
        Split(checking.handle, Money("-250")),
    ]
    with db.transaction("Fund") as txn:
        db.add_commodity(fund, txn)
        db.add_account(account, txn)
        db.add_transaction(buy, txn)
    return account, buy


def _assert_choices_whole(root):
    """Every short drop-down choice is shown whole: neither shortened nor squeezed."""
    from breadsched.gui.widgets.choice import CHOICE_CHARS

    dropdowns = [w for w in _descendants(root) if isinstance(w, Gtk.DropDown)]
    assert dropdowns
    for dropdown in dropdowns:
        model = dropdown.get_model()
        choices = [model.get_item(i).get_string() for i in range(model.get_n_items())]
        if not choices or max(map(len, choices)) > CHOICE_CHARS:
            continue
        labels = [w for w in _descendants(dropdown) if isinstance(w, Gtk.Label) and w.get_mapped()]
        assert labels, choices
        # A mapped label has no width until the window's first layout, which a busy
        # machine may not have reached yet: wait for it rather than for a fixed time.
        assert _spin(lambda labels=labels: all(label.get_width() > 0 for label in labels))
        for label in labels:
            assert label.get_ellipsize() == Pango.EllipsizeMode.NONE, label.get_label()
            layout = label.create_pango_layout(label.get_label())
            assert label.get_width() >= layout.get_pixel_size()[0], label.get_label()


def _row_y(grid, index):
    return grid.row_height * (index - grid.first_row + 1) + grid.row_height / 2


def _type(grid, text):
    """Type ``text`` key by key, as GTK would insert what the grid does not take."""
    for character in text:
        if grid.key(Gdk.unicode_to_keyval(ord(character)), 0):
            continue
        editor = grid.editor
        bounds = editor.get_selection_bounds()
        current = editor.get_text()
        start, end = bounds if bounds else (editor.get_position(), editor.get_position())
        editor.set_text(current[:start] + character + current[end:])
        editor.set_position(start + 1)


def _double_line(window, on: bool) -> None:
    """Choose View → Double Line on or off (#333)."""
    window.lookup_action("double-line").change_state(GLib.Variant.new_boolean(on))


class TestRegisterGrid:
    """The GnuCash-style grid: plain ruled rows, one editor at the cursor."""

    def test_cancel_abandons_a_new_entry_and_an_edit(self, app, window, populated_book):
        # #344: Escape was the only way to give up on typing.
        view = _grid_register(app, window, populated_book)
        sheet, grid = view.sheet, view.grid
        count = len(list(app.db.iter_transactions()))
        sheet.to_blank()
        sheet.column = "description"
        sheet.set_text("Never mind")
        grid.sync()
        assert view.cancel_button.get_focus_on_click() is False
        view.cancel_button.emit("clicked")
        assert sheet.draft.description == "" and not sheet.draft.dirty()
        assert len(list(app.db.iter_transactions())) == count

        index = next(i for i, row in enumerate(sheet.rows) if row.kind == "transaction")
        sheet.move_to(index, "description")
        stored = sheet.draft.source
        sheet.set_text("Changed my mind")
        view.cancel_transaction()
        assert sheet.draft.description == stored.description
        assert app.db.get_transaction(stored.handle).description == stored.description

    def test_blank_moves_to_the_new_transaction_from_anywhere(self, app, window, populated_book):
        """GnuCash's Blank: the toolbar's Blank, Ctrl+End, and Shift+Page Down all
        move to the blank transaction at the end."""
        from breadsched.gui.gi_setup import Gdk

        view = _grid_register(app, window, populated_book)
        sheet, grid = view.sheet, view.grid
        first = next(i for i, row in enumerate(sheet.rows) if row.kind == "transaction")

        def on_blank() -> bool:
            return sheet.draft.source is None and sheet.column == "date"

        for move in (
            lambda: grid.key(Gdk.KEY_Page_Down, Gdk.ModifierType.SHIFT_MASK),
            lambda: grid.key(Gdk.KEY_End, Gdk.ModifierType.CONTROL_MASK),
            lambda: window.activate_action("win.register-blank-transaction", None),
        ):
            sheet.move_to(first, "description")
            assert not on_blank()
            move()
            assert on_blank()
        # Plain Page Down still moves a page, not to the end.
        sheet.move_to(first, "description")
        grid.key(Gdk.KEY_Page_Down, Gdk.ModifierType(0))
        assert sheet.draft.source is not None or len(sheet.rows) <= grid.visible_rows

    def test_the_enter_button_saves_like_the_key(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        sheet = view.sheet
        sheet.to_blank()
        for column, text in (
            ("description", "Hardware"),
            ("transfer", "Expenses:Rent"),
            ("decrease", "5"),
        ):
            sheet.column = column
            sheet.set_text(text)
        view.grid.sync()
        assert view.enter_button.get_focus_on_click() is False
        view.enter_button.emit("clicked")
        assert any(t.description == "Hardware" for t in app.db.iter_transactions())
        assert sheet.rows[sheet.cursor].kind == "blank" and not sheet.draft.dirty()

    def test_a_right_click_on_the_edited_cell_opens_the_rows_commands(
        self, app, window, populated_book
    ):
        """The row menu sometimes showed only the text field's Cut/Copy/Paste/Delete:
        a right-click on the cell being edited went to the cell editor's own menu
        first. The row menu's click now runs ahead of it, as its keys do."""
        from breadsched.gui.gi_setup import Gdk

        view = _grid_register(app, window, populated_book)
        clicks = [
            controller
            for controller in view.grid.observe_controllers()
            if isinstance(controller, Gtk.GestureClick)
            and controller.get_button() == Gdk.BUTTON_SECONDARY
        ]
        assert clicks
        assert all(
            click.get_propagation_phase() is Gtk.PropagationPhase.CAPTURE for click in clicks
        )
        # The editor sits inside the grid, so the grid's capture phase sees its clicks.
        assert view.grid.editor.is_ancestor(view.grid)
        # Every row command is in that menu, Track as FSA Claim included.
        labels = _menu_labels(view.grid.row_menu.get_menu_model())
        assert "Track as _FSA Claim…" in labels.values()
        assert "Track as Rei_mbursable…" in labels.values()

    def test_cancel_is_a_register_action_and_enter_a_key(self, app, window, populated_book):
        labels = _menu_labels(app.get_menubar())
        assert labels["win.register-cancel"] == "_Cancel Transaction"
        # Entering and editing in place are the register's own keys and Enter
        # button; as menu commands they added nothing.
        assert "win.register-enter" not in labels
        assert "win.register-edit-in-place" not in labels
        view = _grid_register(app, window, populated_book)
        view.sheet.to_blank()
        view.sheet.column = "description"
        view.sheet.set_text("Typed")
        window.lookup_action("register-cancel").activate(None)
        assert view.sheet.draft.description == ""

    def test_double_line_shows_and_edits_notes_and_is_remembered(self, app, window, populated_book):
        # #319: notes could not be typed in the register.
        from breadsched.gui.register_sheet import NOTES

        view = _grid_register(app, window, populated_book)
        sheet, grid = view.sheet, view.grid
        assert window.lookup_action("double-line").get_state().get_boolean() is False
        assert NOTES not in {row.kind for row in sheet.rows}
        _double_line(window, True)
        grid.paint(900, 320)
        assert sheet.rows[-1].kind == NOTES and sheet.rows[-2].kind == "blank"
        # Tab from the blank transaction's last cell reaches its notes line.
        sheet.to_blank()
        for column, text in (
            ("description", "Hardware"),
            ("transfer", "Expenses:Rent"),
            ("decrease", "5"),
        ):
            sheet.column = column
            sheet.set_text(text)
        grid.sync()
        assert grid.key(Gdk.KEY_Tab, 0)
        assert sheet.rows[sheet.cursor].kind == NOTES
        # The notes editor spans the line up to the balance column.
        x, _w = grid.column_x("description")
        assert grid.editor.get_margin_start() == int(x)
        assert grid.editor.get_size_request()[0] >= int(grid.column_x("balance")[0] - x - 1)
        _type(grid, "Gate hinges")
        assert grid.key(Gdk.KEY_Return, 0)
        [saved] = [t for t in app.db.iter_transactions() if t.description == "Hardware"]
        assert saved.notes == "Gate hinges"
        # The notes line is drawn, dimmed, under its transaction.
        index = next(
            i
            for i, row in enumerate(sheet.rows)
            if row.kind == NOTES
            and row.register_row is not None
            and row.register_row.transaction.handle == saved.handle
        )
        assert sheet.text(index, "description") == "Gate hinges"
        grid.paint(900, 320)
        # The choice is remembered for the next register.
        settings = app.view_settings
        assert settings.get_bool("register", "double_line") is True
        _double_line(window, False)
        assert settings.get_bool("register", "double_line") is False
        assert NOTES not in {row.kind for row in sheet.rows}

    def test_a_security_register_draws_shares_price_and_shares_held(
        self, app, window, populated_book
    ):
        # #323: an imported fund showed only dollar amounts.
        from breadsched.gui.register_sheet import SECURITY_COLUMNS

        app.open_book(populated_book)
        account, _fund = _security_account(app.db)
        window.open_register(account.handle)
        view = window._views["register"]
        grid, sheet = view.grid, view.sheet
        grid.paint(1100, 320)
        assert grid.columns == SECURITY_COLUMNS
        x, width = grid.column_x("share_balance")
        assert width > 0 and x + width <= 1100 + 1
        index = next(i for i, row in enumerate(sheet.rows) if row.register_row is not None)
        assert [sheet.text(index, c) for c in ("shares", "price", "share_balance")] == [
            "10.123",
            "24.696236",
            "10.123",
        ]
        assert view.balance_label.get_text() == (
            "10.123 VTTHX shares · no quote; ledger amount 250.00"
        )
        # Typing shares and a price in the grid fills the amount and saves the shares.
        sheet.to_blank()
        for column, text in (("description", "Grid buy"), ("transfer", "Assets:Checking Account")):
            sheet.column = column
            sheet.set_text(text)
            assert sheet.settle()
        sheet.column = "shares"
        grid.sync()
        _type(grid, "4")
        assert grid.key(Gdk.KEY_Tab, 0)
        assert sheet.column == "price"
        _type(grid, "25")
        assert grid.key(Gdk.KEY_Tab, 0)
        assert sheet.draft.increase == "100.00"
        assert grid.key(Gdk.KEY_Return, 0), sheet.message
        [saved] = [t for t in app.db.iter_transactions() if t.description == "Grid buy"]
        assert saved.split_for(account.handle).quantity == Money(4)
        assert view.balance_label.get_text().startswith("14.123 VTTHX shares")
        # A register kept in a currency keeps its columns.
        window.open_register(app.db.get_account_by_name("Assets:Checking Account").handle)
        assert window._views["register"].grid.columns[-1] == "balance"

    def test_a_register_whose_book_closed_neither_focuses_nor_fails(
        self, app, window, populated_book, monkeypatch
    ):
        # A focus request still waiting when the book closed read the closed book: a
        # security register's footer asked a book of None for its account.
        app.open_book(populated_book)
        account, _fund = _security_account(app.db)
        window.present()
        assert _spin(window.get_mapped)
        window.open_register(account.handle)
        view = window._views["register"]
        assert _spin(lambda: view.grid.get_mapped() and view.grid._height > 0, 3.0)
        failures = []
        monkeypatch.setattr(sys, "excepthook", lambda *error: failures.append(error))
        view.focus_entry()
        view.set_db(None)
        _spin(lambda: False, 0.3)
        assert failures == [] and view._focus_source == 0
        # Even a request made after the book closed does nothing.
        view.focus_entry()
        _spin(lambda: False, 0.3)
        assert failures == []

    def test_reaching_a_cell_selects_all_of_it(self, app, window, populated_book):
        # #332: a proposed value had to be erased character by character.
        view = _grid_register(app, window, populated_book)
        window.present()
        assert _spin(window.get_mapped)
        _spin(lambda: False, 0.2)
        grid, sheet = view.grid, view.sheet
        sheet.to_blank()
        sheet.column = "description"
        sheet.set_text("Groceries")
        grid.sync()
        assert grid.key(Gdk.KEY_Tab, 0)
        sheet.column = "description"
        grid.sync()
        assert grid.editor.get_text() == "Groceries"
        assert grid.editor.get_selection_bounds() == (0, len("Groceries"))
        # Typing within the same cell keeps what was typed, not reselected.
        grid.editor.set_position(-1)
        grid.sync()
        assert not grid.editor.get_selection_bounds()

    def test_the_account_list_scrolls_to_follow_the_choice(self, app, window, populated_book):
        # #334: Down moved the choice past the visible rows of the list.
        from breadsched.gen.lib import Account, AccountType

        app.open_book(populated_book)
        expenses = app.db.get_account_by_name("Expenses")
        with app.db.transaction("Many") as txn:
            for number in range(30):
                app.db.add_account(
                    Account(
                        name=f"Errand {number:02d}",
                        atype=AccountType.EXPENSE,
                        parent=expenses.handle,
                    ),
                    txn,
                )
        window.present()
        assert _spin(window.get_mapped)
        window.open_register(app.db.get_account_by_name("Assets:Checking Account").handle)
        view = window._views["register"]
        grid, sheet = view.grid, view.sheet
        _spin(lambda: False, 0.3)
        sheet.to_blank()
        sheet.column = "transfer"
        grid.sync()
        _type(grid, "errand")
        _spin(lambda: False, 0.2)
        assert len(grid.match_names()) >= 20
        for _ in range(15):
            assert grid.key(Gdk.KEY_Down, 0)
        _spin(lambda: False, 0.2)
        row = grid.matches.get_selected_row()
        adjustment = grid.match_frame.get_vadjustment()
        found, bounds = row.compute_bounds(grid.matches)
        assert found and adjustment.get_value() > 0
        assert adjustment.get_value() <= bounds.get_y()
        assert bounds.get_y() + bounds.get_height() <= adjustment.get_value() + (
            adjustment.get_page_size() + 1
        )

    def test_shading_alternates_by_transaction_and_is_a_remembered_choice(
        self, app, window, populated_book
    ):
        # #325: Double Line gave every transaction the same shade.
        from breadsched.gui.register_sheet import NOTES
        from breadsched.gui.views.register import BANDING_CHOICES

        view = _grid_register(app, window, populated_book)
        sheet, grid = view.sheet, view.grid
        _double_line(window, True)
        grid.paint(900, 320)
        assert grid.banding == "transactions"
        bands = [grid.banded(i) for i in range(len(sheet.rows))]
        for index, row in enumerate(sheet.rows):
            if row.kind == NOTES:
                assert bands[index] == bands[index - 1]
        headers = [bands[i] for i, row in enumerate(sheet.rows) if row.kind != NOTES]
        assert headers[:4] == [False, True, False, True]
        # Row shading is a Preferences choice (#333), applied to open registers.
        keys = [key for key, _label in BANDING_CHOICES]
        for choice in ("lines", "none"):
            preferences = app.on_preferences()
            preferences.banding.set_selected(keys.index(choice))
            assert preferences.save()
            preferences.destroy()
            assert grid.banding == choice
            if choice == "lines":
                assert [grid.banded(i) for i in range(4)] == [False, True, False, True]
        assert not any(grid.banded(i) for i in range(len(sheet.rows)))
        grid.paint(900, 320)
        assert app.view_settings.get("register", "banding") == "none"

    def test_display_changes_leave_the_keyboard_in_the_register(self, app, window, populated_book):
        # #325: after Double Line the keys went to the toolbar button.
        view = _grid_register(app, window, populated_book)
        window.present()
        assert _spin(window.get_mapped)
        assert view.split_button.get_focus_on_click() is False
        view.grid.sync()
        view.split_button.grab_focus()
        _double_line(window, True)
        _spin(lambda: False, 0.2)
        focus = window.get_focus()
        assert focus is not None and focus.is_ancestor(view.grid.editor)

    def test_a_register_opens_on_the_blank_entry_at_the_bottom(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book, extra=80)
        grid, sheet = view.grid, view.sheet
        # The cursor waits on the blank transaction, the last row, ready for input.
        assert sheet.cursor == len(sheet.rows) - 1 and sheet.rows[-1].kind == "blank"
        assert sheet.column == "date"
        assert grid.first_row == len(sheet.rows) - grid.visible_rows
        assert grid.editor.get_visible()
        assert grid.editor.get_text() == sheet.draft.date
        assert grid.editor.get_margin_top() == grid.row_height * (grid.visible_rows)

    def test_rows_are_drawn_text_with_one_editor_and_no_entry_boxes(
        self, app, window, populated_book
    ):
        view = _grid_register(app, window, populated_book)
        grid = view.grid
        # One frameless editor over the cursor cell; every other cell is drawn text.
        entries = [w for w in _descendants(grid) if isinstance(w, Gtk.Entry)]
        assert entries == [grid.editor]
        assert grid.editor.get_has_frame() is False
        assert grid.editor.has_css_class("register-editor")
        surface = grid.paint(900, 320)
        assert surface.get_width() == 900
        assert grid.cell_at(10, 2) is None  # the header row
        assert grid.cell_at(10, _row_y(grid, 0)) == (0, "date")

    def test_jump_opens_the_other_accounts_register_on_the_same_transaction(
        self, app, window, populated_book
    ):
        """Jump, as GnuCash's: from the transaction line to its one other account,
        and from a split line to that line's account; a transaction with several
        other accounts asks for a split line."""
        view = _grid_register(app, window, populated_book, split=True)
        db, sheet = app.db, view.sheet
        checking = db.get_account_by_name("Assets:Checking Account").handle
        rent = db.get_account_by_name("Expenses:Rent").handle
        filler = Transaction.simple(date(2025, 3, 1), "Rent", rent, checking, "1200")
        with db.transaction("Rent") as txn:
            db.add_transaction(filler, txn)
        view.refresh()
        sheet = view.sheet
        assert sheet.select_transaction(filler.handle)
        view.grid.sync()
        assert window.lookup_action("register-jump").get_enabled()
        window.lookup_action("register-jump").activate(None)
        jumped = window._views["register"]
        assert jumped is not view and jumped.account_handle == rent
        assert jumped.cursor_transaction().handle == filler.handle

        # Several other accounts: the transaction line asks for a split line.
        three = next(t for t in db.iter_transactions() if t.description == "Three-way")
        window.open_register(checking)
        view = window._views["register"]
        assert view.sheet.select_transaction(three.handle)
        assert view.jump_to_other_account() is False
        assert "several other accounts" in view.entry_status.get_text()
        assert window._views["register"] is view
        # On the rent split's line, Jump opens Rent on the same transaction.
        view.toggle_split()
        index = next(
            i
            for i, row in enumerate(view.sheet.rows)
            if row.kind == "split" and view.sheet.draft.lines[row.line].account == "Expenses:Rent"
        )
        assert view.sheet.move_to(index)
        assert view.jump_to_other_account() is True
        jumped = window._views["register"]
        assert jumped.account_handle == rent
        assert jumped.cursor_transaction().handle == three.handle

    def test_typing_an_account_path_completes_each_segment(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        grid, sheet = view.grid, view.sheet
        sheet.column = "transfer"
        grid.sync()
        _type(grid, "ex")
        # The segment completes, the added letters selected, and the list narrows.
        assert grid.editor.get_text() == "Expenses"
        assert grid.editor.get_selection_bounds() == (2, 8)
        listed = grid.match_names()
        assert listed and all(name.startswith("Expenses") for name in listed)
        assert grid.match_frame.get_visible()
        _type(grid, ":")
        assert grid.editor.get_text() == "Expenses:"
        _type(grid, "r")
        assert grid.editor.get_text().startswith("Expenses:R")
        assert grid.match_names()[0] == "Expenses:Rent"
        # Down chooses within the list without leaving the cell; Tab takes the choice.
        grid.key(Gdk.KEY_Down, 0)
        assert sheet.column == "transfer"
        grid.key(Gdk.KEY_Up, 0)
        assert grid.key(Gdk.KEY_Tab, 0)
        assert sheet.draft.transfer == "Expenses:Rent"
        # #369: an expense goes to the money-out column (Withdrawal).
        assert sheet.column == "decrease" and not grid.match_frame.get_visible()

    def test_the_account_list_opens_above_the_last_row(self, app, window, populated_book):
        """#406: on the bottom row (the blank transaction) the list opened below
        the register's edge, showing only a row or two."""
        from breadsched.gui.widgets.register_grid import match_list_placement

        # 26-pixel rows in a 300-pixel register: rows 0-9 under the heading line.
        assert match_list_placement(0, 208, 26, 300) == (True, 208)
        assert match_list_placement(9, 208, 26, 300) == (False, 208)
        # A short list opens below wherever it fits, and above the last row.
        assert match_list_placement(3, 52, 26, 300) == (True, 52)
        assert match_list_placement(9, 48, 26, 300) == (False, 48)
        # With little room either way, the larger side wins and the list scrolls.
        assert match_list_placement(2, 208, 26, 130) == (False, 78)

        view = _grid_register(app, window, populated_book)
        grid, sheet = view.grid, view.sheet
        grid._height = grid.row_height * 6
        sheet.cursor = grid.first_row + 4
        sheet.column = "transfer"
        grid.show_matches(["Expenses:Rent", "Expenses:Groceries", "Assets:Checking Account"])
        row_top = grid.row_height * 5
        assert grid.match_frame.get_valign() == Gtk.Align.END
        assert grid.match_frame.get_margin_bottom() == grid._height - row_top
        grid.hide_matches()

    @pytest.mark.parametrize("entries", [1, 3, 30])
    def test_the_list_never_covers_the_line_being_typed(self, app, window, populated_book, entries):
        """#524: a short list opened above a line was taller than the room worked out
        for it, so it covered the text being typed."""
        view = _grid_register(app, window, populated_book, extra=40)
        window.present()
        grid, sheet = view.grid, view.sheet
        assert _spin(lambda: grid.area.get_height() > 200 and grid.editor.get_visible())
        sheet.column = "description"
        for index in (sheet.cursor, grid.first_row):  # the last row, then the first shown
            sheet.cursor = index
            grid.sync()
            grid.show_matches([f"Earlier {n}" for n in range(entries)], select=False)

            def side():
                """Where the list is drawn, or None while it covers the line."""
                found, line = grid.editor.compute_bounds(grid.overlay)
                listed, box = grid.match_frame.compute_bounds(grid.overlay)
                if not (found and listed and box.get_height() > 1):
                    return None
                if box.get_y() >= line.get_y() + line.get_height() - 1:
                    return "below"
                return "above" if box.get_y() + box.get_height() <= line.get_y() + 1 else None

            # The first row has room below, wherever the list last opened.
            wanted = {"below"} if index == grid.first_row else {"above", "below"}
            _spin(lambda: False, seconds=0.3)  # past the layout it had before
            assert _spin(lambda side=side, wanted=wanted: side() in wanted, seconds=3)
            grid.hide_matches()

    def test_a_proposed_memo_stays_selected_until_typed_over(self, app, window, populated_book):
        """#524: Backspace on a proposed leg took one character, because returning to
        the cell (or, under X11, GTK losing the primary selection) dropped the
        selection made on arriving."""
        view = _grid_register(app, window, populated_book, split=True)
        window.present()
        grid, sheet = view.grid, view.sheet
        assert _spin(lambda: grid.area.get_height() > 200 and grid.editor.get_visible())
        sheet.to_blank()
        sheet.column = "description"
        grid.sync()

        def settle():
            # GTK hears back about the primary selection a moment after a change.
            _spin(lambda: False, seconds=0.3)

        for character in "Three":
            _type(grid, character)
            settle()
        assert grid.editor.get_text() == "Three-way"
        assert grid.editor.get_selection_bounds() == (5, 9)
        grid.key(Gdk.KEY_Tab, 0)
        settle()
        whole = (0, len("From checking"))
        assert sheet.rows[sheet.cursor].kind == "split"
        assert grid.editor.get_text() == "From checking"
        assert grid.editor.get_selection_bounds() == whole
        view.filter_entry.grab_focus()
        view.focus_entry()
        settle()
        grid.editor.get_root().set_focus(None)
        grid.sync()  # the keyboard comes back to the same cell
        settle()
        assert grid.editor.get_selection_bounds() == whole
        grid.editor.delete_selection()
        assert sheet.cell_text() == ""

    def test_a_whole_entry_by_keyboard(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        grid, sheet, db = view.grid, view.sheet, app.db
        grid.editor.set_text("2026-04-02")
        _type(grid, "+")  # a date key moves the day
        assert grid.editor.get_text() == "2026-04-03"
        grid.key(Gdk.KEY_Tab, 0)
        _type(grid, "+")  # Num continues from the register's last number
        grid.key(Gdk.KEY_Tab, 0)
        _type(grid, "Keyboard entry")
        grid.key(Gdk.KEY_Tab, 0)
        _type(grid, "ex:re")
        grid.key(Gdk.KEY_Tab, 0)  # an expense: straight to the decrease column (#369)
        assert sheet.column == "decrease"
        _type(grid, "20+5")
        assert grid.key(Gdk.KEY_Return, 0)
        posted = next(t for t in db.iter_transactions() if t.description == "Keyboard entry")
        checking = db.get_account_by_name("Assets:Checking Account").handle
        assert posted.post_date == date(2026, 4, 3)
        assert posted.split_for(checking).value == Money(-25)
        assert sheet.rows[sheet.cursor].kind == "blank" and grid.editor.get_visible()
        assert "Posted Keyboard entry" in view.entry_status.get_text()

    def test_a_description_quickfills_and_proposes_the_last_entry(
        self, app, window, populated_book
    ):
        view = _grid_register(app, window, populated_book)
        grid, sheet = view.grid, view.sheet
        earlier = sheet.descriptions[0]
        sheet.column = "description"
        grid.sync()
        _type(grid, earlier[:2].lower())
        assert grid.editor.get_text() == earlier
        assert grid.editor.get_selection_bounds() == (2, len(earlier))
        grid.key(Gdk.KEY_Tab, 0)
        assert sheet.draft.transfer and (sheet.draft.increase or sheet.draft.decrease)
        assert "Proposed from" in view.entry_status.get_text()

    def test_a_completion_that_stops_matching_gives_back_the_typed_case(
        self, app, window, populated_book
    ):
        """#363: typing past a completion keeps the letters as they were typed."""
        view = _grid_register(app, window, populated_book)
        grid, sheet = view.grid, view.sheet
        earlier = sheet.descriptions[0]
        assert earlier[:2] != earlier[:2].lower()  # the completion changes the case
        sheet.column = "description"
        grid.sync()
        _type(grid, earlier[:2].lower())
        assert grid.editor.get_text() == earlier
        _type(grid, "\u00e9zz")  # no earlier description continues this way
        assert grid.editor.get_text() == earlier[:2].lower() + "\u00e9zz"
        assert sheet.draft.description == earlier[:2].lower() + "\u00e9zz"

    def test_a_proposal_fills_empty_notes_from_the_last_entry(self, app, window, populated_book):
        """#363: the matched transaction's notes come too, never over typed ones."""
        from breadsched.gui.register_sheet import RegisterSheet

        view = _grid_register(app, window, populated_book)
        db = view.sheet.db
        earlier_text = view.sheet.descriptions[0]
        earlier = next(t for t in db.iter_transactions() if t.description == earlier_text)
        earlier.notes = "Ask for the receipt"
        with db.transaction("Notes") as txn:
            db.commit_transaction(earlier, txn)
        sheet = RegisterSheet(db, view.sheet.account)
        sheet.column = "description"
        sheet.set_text(earlier_text)
        assert sheet.propose()
        assert sheet.draft.notes == "Ask for the receipt"
        assert "its notes" in sheet.message
        typed = RegisterSheet(db, view.sheet.account)
        typed.draft.notes = "My own"
        typed.column = "description"
        typed.set_text(earlier_text)
        typed.propose()
        assert typed.draft.notes == "My own"

    def test_typing_a_note_completes_from_earlier_notes(self, app, window, populated_book):
        """#407, GnuCash-style: the notes line completes in place from a note that
        begins with what is typed, and lists every earlier note like it (a word in
        it beginning with what is typed, or containing it), none chosen; Down and
        Enter take one."""
        from breadsched.gui.gi_setup import Gdk

        view = _grid_register(app, window, populated_book)
        grid, sheet, db = view.grid, view.sheet, view.sheet.db
        earlier_text = sheet.descriptions[0]
        earlier = next(t for t in db.iter_transactions() if t.description == earlier_text)
        earlier.notes = "Receipt in the blue folder"
        with db.transaction("Notes") as txn:
            db.commit_transaction(earlier, txn)
        sheet.set_double_line(True)
        sheet.draft.description = earlier_text
        notes_row = next(
            index for index, row in enumerate(sheet.rows) if row.kind == "notes" and row.current
        )
        sheet.cursor, sheet.column = notes_row, "description"
        grid.sync()
        _type(grid, "rec")
        assert grid.editor.get_text() == "Receipt in the blue folder"
        assert grid.editor.get_selection_bounds() == (3, len("Receipt in the blue folder"))
        assert grid.match_names() == ["Receipt in the blue folder"]
        grid.editor.set_text("")
        _type(grid, "blue")
        # A word inside the note is not completed in place: it is listed to pick.
        assert grid.editor.get_text() == "blue"
        assert grid.match_names() == ["Receipt in the blue folder"]
        assert grid.selected_match() is None
        assert grid.key(Gdk.KEY_Down, Gdk.ModifierType(0)) is True
        assert grid.selected_match() == "Receipt in the blue folder"
        assert grid.key(Gdk.KEY_Return, Gdk.ModifierType(0)) is True
        assert sheet.draft.notes == "Receipt in the blue folder"
        assert grid.match_names() == []

    def test_a_description_lists_earlier_entries_and_a_pick_fills_the_transaction(
        self, app, window, populated_book
    ):
        """GnuCash-style running search in the description cell: typing lists this
        register's earlier descriptions that begin with it, have a word that does, or
        contain it, narrowing with each key, none chosen so what is typed stays;
        picking one with Down and Enter takes it and moves on, which fills the
        transfer and amount from its latest use."""
        from breadsched.gui.gi_setup import Gdk

        view = _grid_register(app, window, populated_book)
        grid, sheet = view.grid, view.sheet
        sheet.to_blank()
        sheet.column = "description"
        grid.sync()
        earlier = sheet.descriptions[0]
        inner = earlier[1:4]  # inside the description, not its beginning
        _type(grid, inner)
        assert earlier in grid.match_names()
        assert grid.selected_match() is None and grid.editor.get_text() == inner
        # Escape closes the list and keeps the typing.
        assert grid.key(Gdk.KEY_Escape, Gdk.ModifierType(0)) is True
        assert grid.match_names() == [] and grid.editor.get_text() == inner
        grid.editor.set_text("")
        _type(grid, inner)
        while grid.selected_match() != earlier:
            assert grid.key(Gdk.KEY_Down, Gdk.ModifierType(0)) is True
        assert grid.key(Gdk.KEY_Return, Gdk.ModifierType(0)) is True
        assert sheet.draft.description == earlier
        assert sheet.column != "description"  # moved on, as Tab does
        assert sheet.draft.transfer and (sheet.draft.increase or sheet.draft.decrease)

    def test_escape_puts_the_entry_back(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        grid, sheet = view.grid, view.sheet
        sheet.column = "description"
        grid.sync()
        _type(grid, "Never mind")
        grid.key(Gdk.KEY_Escape, 0)
        assert sheet.draft.description == "" and not view.has_unsaved()

    def test_up_and_down_save_and_move_between_transactions(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        grid, sheet, db = view.grid, view.sheet, app.db
        grid.key(Gdk.KEY_Up, 0)
        above = sheet.rows[sheet.cursor]
        assert above.kind == "transaction" and sheet.draft.source is not None
        sheet.column = "description"
        grid.sync()
        grid.editor.set_text("Edited by grid")
        grid.key(Gdk.KEY_Down, 0)
        assert db.get_transaction(above.handle).description == "Edited by grid"
        assert sheet.rows[sheet.cursor].kind == "blank"

    def test_an_edit_that_cannot_be_saved_stays_and_says_why(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        grid, sheet = view.grid, view.sheet
        grid.key(Gdk.KEY_Up, 0)
        here = sheet.cursor
        sheet.column = "description"
        grid.sync()
        grid.editor.set_text("")
        grid.key(Gdk.KEY_Up, 0)
        assert sheet.cursor == here
        assert view.entry_status.get_text() == "Enter a description."
        assert view.entry_status.has_css_class("negative")

    def test_clicking_a_cell_moves_the_cursor_there(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        grid, sheet = view.grid, view.sheet
        x, width = grid.column_x("description")
        assert grid.click(x + width / 2, _row_y(grid, 0))
        assert sheet.header_index() == 0 and sheet.column == "description"
        assert grid.editor.get_text() == sheet.ledger_rows[0].description

    def test_clicking_a_split_transaction_keeps_it_in_view(self, app, window, populated_book):
        """Regression: choosing a split entry must not jump to the top of the register."""
        view = _grid_register(app, window, populated_book, extra=60, split=True)
        grid, sheet = view.grid, view.sheet
        index = next(
            i
            for i, row in enumerate(sheet.rows)
            if row.kind == "transaction" and row.register_row.description == "Three-way"
        )
        grid.adjustment.set_value(max(0, index - 3))
        first = grid.first_row
        x, width = grid.column_x("description")
        assert grid.click(x + width / 2, _row_y(grid, index))
        header = sheet.header_index()
        assert sheet.rows[header].register_row.description == "Three-way"
        assert sheet.cursor == header and header > 0
        # The view stays where it was, the split lines open beneath, the editor is on it.
        assert grid.first_row == first
        lines = [row for row in sheet.rows[header + 1 : header + 5] if row.kind == "split"]
        assert len(lines) == 4
        assert grid.editor.get_visible()
        assert grid.editor.get_margin_top() == grid.row_height * (header - first + 1)
        # Every split line is drawn with its memo; only the cursor's own cell is
        # left to the editor.
        assert sheet.column == "description"
        assert grid.under_editor(header, "description")
        assert not grid.under_editor(header + 1, "description")
        assert sheet.text(header + 1, "description") == "From checking"
        # Moving down walks its lines; the cursor stays inside the transaction.
        grid.key(Gdk.KEY_Down, 0)
        assert sheet.rows[sheet.cursor].kind == "split" and sheet.cursor == header + 1

    def test_the_r_column_marks_a_split_cleared(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        grid, sheet = view.grid, view.sheet
        x, width = grid.column_x("reconcile")
        before = sheet.text(0, "reconcile")
        assert grid.click(x + width / 2, _row_y(grid, 0))
        assert sheet.text(0, "reconcile") != before
        assert "Marked" in view.entry_status.get_text()

    def test_the_split_button_opens_lines_for_the_entry(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        sheet = view.sheet
        sheet.column = "decrease"
        sheet.set_text("30")
        assert view.toggle_split()
        assert sheet.rows[sheet.cursor].kind == "split"
        assert sheet.text(sheet.header_index() + 1, "decrease") == "30.00"

    def test_a_hidden_account_takes_no_typing_and_says_why(self, app, window, populated_book):
        app.open_book(populated_book)
        account = app.db.get_account_by_name("Credit Card")
        account.hidden = True
        with app.db.transaction("Hide") as txn:
            app.db.commit_account(account, txn)
        window.open_register(account.handle)
        view = window._views["register"]
        view.grid.paint(900, 320)
        assert not view.grid.editor.get_visible()
        assert view.sheet.disabled_reason.startswith("Hidden accounts take no new transactions")
        # With hidden accounts shown, the account takes transactions like any other.
        window.show_category("accounts")
        window._views["accounts"].set_show_hidden(True)
        window.open_register(account.handle)
        view = window._views["register"]
        view.refresh()
        assert view.sheet.enabled is True

    @pytest.mark.parametrize(
        ("answer", "switches", "saved"),
        [("cancel", False, False), ("discard", True, False), ("save", True, True)],
    )
    def test_switching_accounts_with_unsaved_typing_asks_first(
        self, app, window, populated_book, answer, switches, saved
    ):
        from breadsched.gui.widgets import confirm as unsaved_answers

        view = _grid_register(app, window, populated_book)
        sheet = view.sheet
        checking = view.account_handle
        for column, text in (
            ("description", "Unsaved entry"),
            ("transfer", "Expenses:Rent"),
            ("decrease", "5"),
        ):
            sheet.column = column
            sheet.set_text(text)
        choice = {"cancel": unsaved_answers.CANCEL, "discard": unsaved_answers.DISCARD}.get(
            answer, unsaved_answers.SAVE
        )
        view.ask_unsaved = lambda done: done(choice)
        card = app.db.get_account_by_name("Credit Card").handle
        view.show_account(card)
        assert (view.account_handle == card) is switches
        assert any(t.description == "Unsaved entry" for t in app.db.iter_transactions()) is saved
        if not switches:
            assert (
                view.account_handle == checking and view.sheet.draft.description == "Unsaved entry"
            )

    def test_the_pencil_prefills_the_full_editor_from_the_entry(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        sheet = view.sheet
        for column, text in (
            ("description", "Needs notes"),
            ("transfer", "Expenses:Rent"),
            ("decrease", "9"),
        ):
            sheet.column = column
            sheet.set_text(text)
        dialog = view.open_full_editor()
        try:
            assert dialog.editor.description_entry.get_text() == "Needs notes"
            rent = app.db.get_account_by_name("Expenses:Rent").handle
            assert dialog.editor.split_values() == [
                (view.account_handle, -Money("9"), ""),
                (rent, Money("9"), ""),
            ]
            assert dialog.save_button.get_sensitive() is True
        finally:
            dialog.destroy()
        # Cancelling the editor keeps the typing.
        assert sheet.draft.description == "Needs notes"

    def test_the_filter_keeps_the_blank_entry_last(self, app, window, populated_book):
        view = _grid_register(app, window, populated_book)
        view.filter_entry.set_text("zzz-no-such-thing")
        view.filter_entry.emit("search-changed")
        assert [row.kind for row in view.sheet.rows] == ["blank"]
        view.filter_entry.set_text("")
        view.filter_entry.emit("search-changed")
        assert len(view.sheet.rows) > 1

    def test_only_the_visible_rows_are_drawn(self, app, window, populated_book, monkeypatch):
        view = _grid_register(app, window, populated_book, extra=500)
        grid = view.grid
        drawn = []
        original = view.sheet.text
        monkeypatch.setattr(view.sheet, "text", lambda i, c: drawn.append(i) or original(i, c))
        grid.paint(900, 320)
        assert drawn and len(set(drawn)) <= grid.visible_rows + 1


class TestLiveUpdates:
    def test_posting_a_transaction_repaints_the_open_view(self, app, window, populated_book):
        app.open_book(populated_book)
        handle = app.db.get_account_by_name("Assets:Checking Account").handle
        window.present()
        window.open_register(handle)
        view = window._views["register"]
        assert _spin(view.get_mapped)
        before = len(view.sheet.rows)

        other = app.db.get_account_by_name("Expenses:Rent").handle
        with app.db.transaction("New rent") as txn:
            rent = Transaction.simple(
                date(2026, 4, 1), "April rent", other, handle, Money("1800.00")
            )
            app.db.add_transaction(rent, txn)
        assert len(view.sheet.rows) == before + 1
        assert rent.handle in {row.transaction.handle for row in view.sheet.ledger_rows}

    def test_switching_back_redraws_a_view_only_when_something_changed(
        self, app, window, populated_book, monkeypatch
    ):
        # Switching to a view rebuilt it every time, recalculating the whole Plan
        # (or rereading a whole register) even when nothing had changed.
        from breadsched.gen.lib import Commodity
        from breadsched.gui.views import _base

        app.open_book(populated_book)
        window.present()
        window.show_category("dashboard")
        dashboard = window._views["dashboard"]
        assert _spin(dashboard.get_mapped)
        window.show_category("accounts")
        assert _spin(lambda: not dashboard.get_mapped())
        repaints = []
        monkeypatch.setattr(dashboard, "refresh", lambda: repaints.append(1))
        window.show_category("dashboard")
        assert _spin(dashboard.get_mapped)
        _spin(lambda: False, 0.2)
        assert repaints == []  # nothing changed: shown as it was
        window.show_category("accounts")
        assert _spin(lambda: not dashboard.get_mapped())
        with app.db.transaction("Fund") as txn:
            app.db.add_commodity(Commodity(namespace="FUND", mnemonic="X", fullname="X"), txn)
        assert repaints == []  # hidden: not redrawn for the change
        window.show_category("dashboard")
        assert _spin(lambda: repaints == [1])
        _spin(lambda: False, 0.2)
        assert repaints == [1]  # once, by showing it
        # A view left open past midnight is redrawn when next shown.
        window.show_category("accounts")
        assert _spin(lambda: not dashboard.get_mapped())
        tomorrow = _base._today().fromordinal(_base._today().toordinal() + 1)
        monkeypatch.setattr(_base, "_today", lambda: tomorrow)
        window.show_category("dashboard")
        assert _spin(lambda: repaints == [1, 1])
        # A setting change redraws the shown view now and the others when shown.
        accounts = window._views["accounts"]
        drawn = []
        # Accounts is drawn from a background read (#389): count its drawing.
        monkeypatch.setattr(accounts, "_show_chart", lambda *_a: drawn.append(1))
        assert _spin(lambda: not accounts.get_mapped())
        window.refresh_views()
        assert repaints == [1, 1, 1] and drawn == []
        window.show_category("accounts")
        assert _spin(lambda: drawn == [1])

    def test_a_view_watching_few_signals_still_redraws_after_any_change(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import Commodity
        from breadsched.gui.views._base import BaseView

        class Narrow(BaseView):
            WATCHES = ("transaction-add",)

            def __init__(self, manager):
                super().__init__(manager)
                self.drawn = 0

            def refresh(self):
                self.drawn += 1

        app.open_book(populated_book)
        view = Narrow(window)
        view.set_db(app.db)
        assert view.drawn == 1 and view.is_current()
        with app.db.transaction("Fund") as txn:
            app.db.add_commodity(Commodity(namespace="FUND", mnemonic="Y", fullname="Y"), txn)
        assert not view.is_current() and view.drawn == 1
        view.ensure_current()
        assert view.drawn == 2 and view.is_current()
        view.ensure_current()
        assert view.drawn == 2
        view.set_db(None)

    def test_a_shown_view_repaints_once_after_several_commits(
        self, app, window, populated_book, monkeypatch
    ):
        # #317: saving each quote source committed separately, and the Accounts
        # view rebuilt itself after every one of them while the dialog waited.
        from breadsched.gen.lib import Commodity

        app.open_book(populated_book)
        window.present()
        window.show_category("accounts")
        accounts = window._views["accounts"]
        assert _spin(accounts.get_mapped)
        _spin(lambda: False, 0.2)
        repaints = []
        # Accounts is drawn from a background read (#389): count its drawing.
        monkeypatch.setattr(accounts, "_show_chart", lambda *_a: repaints.append(1))
        for number in range(3):
            fund = Commodity(namespace="FUND", mnemonic=f"F{number}", fullname="Fund")
            with app.db.transaction(f"Fund {number}") as txn:
                app.db.add_commodity(fund, txn)
        assert repaints == []
        assert _spin(lambda: repaints == [1])
        _spin(lambda: False, 0.3)
        assert repaints == [1]

    def test_hidden_views_wait_until_shown_and_saves_reload_one_transaction(
        self, app, window, populated_book, monkeypatch
    ):
        # #319: every built view, shown or not, rebuilt itself after each save, and
        # the register read its whole ledger several times.
        from breadsched.gen.engine import ledger

        app.open_book(populated_book)
        handle = app.db.get_account_by_name("Assets:Checking Account").handle
        window.present()
        window.show_category("dashboard")
        dashboard = window._views["dashboard"]
        assert _spin(dashboard.get_mapped)
        window.open_register(handle)
        view = window._views["register"]
        assert _spin(lambda: view.get_mapped() and not dashboard.get_mapped())
        repaints = []
        monkeypatch.setattr(dashboard, "refresh", lambda: repaints.append(1))
        full = []
        real = ledger.register
        monkeypatch.setattr(ledger, "register", lambda *a, **k: full.append(1) or real(*a, **k))
        sheet = view.sheet
        sheet.to_blank()
        for column, text in (
            ("description", "Corner store"),
            ("transfer", "Expenses:Rent"),
            ("decrease", "12"),
        ):
            sheet.column = column
            sheet.set_text(text)
        assert sheet.enter(), sheet.message
        assert full == [] and repaints == []

        def key(rows):
            return [(r.transaction.handle, r.split.handle, r.running) for r in rows]

        assert key(sheet.ledger_rows) == key(real(app.db, handle))
        window.show_category("dashboard")
        assert _spin(lambda: repaints == [1])
        _spin(lambda: False, 0.3)
        assert repaints == [1]

    def test_undo_action_follows_availability(self, app, window, populated_book):
        app.open_book(populated_book)
        assert app.actions["undo"].get_enabled() is False
        handle = app.db.get_account_by_name("Assets:Checking Account").handle
        other = app.db.get_account_by_name("Expenses:Rent").handle
        with app.db.transaction("Something") as txn:
            app.db.add_transaction(
                Transaction.simple(date(2026, 4, 1), "x", other, handle, Money("1")), txn
            )
        assert app.actions["undo"].get_enabled() is True
        assert window.tool_buttons["app.undo"].get_tooltip_text() == "Undo: Something"
        # A step someone else made through the shared book says whose it is (0004).
        from breadsched.gen.db.base import authored_by

        with authored_by("Eddie"), app.db.transaction("Their change") as txn:
            app.db.add_transaction(
                Transaction.simple(date(2026, 4, 2), "y", other, handle, Money("2")), txn
            )
        assert window.tool_buttons["app.undo"].get_tooltip_text() == "Undo: Their change (Eddie)"
        # The window follows the book server's change notices for undo and redo too.
        while app.db.undo_stack:
            app.db.undo()
        assert app.actions["undo"].get_enabled() is False
        assert window.tool_buttons["app.undo"].get_tooltip_text() == "Nothing to undo"
        assert app.actions["redo"].get_enabled() is True
        app.db.redo()
        assert app.actions["undo"].get_enabled() is True


class TestProjectionView:
    def test_projection_uses_a_read_only_worker(self, app, window, populated_book, monkeypatch):
        from breadsched.gen.engine import projection as engine

        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        observed = []
        original = engine.project

        def inspect_worker(db, scenario, progress=None):
            observed.append((threading.get_ident(), db.readonly))
            return original(db, scenario, progress)

        monkeypatch.setattr(engine, "project", inspect_worker)
        view.recompute()
        assert view.wait_for_background()

        assert len(observed) == 1
        assert observed[0][1] is True
        assert observed[0][0] != threading.get_ident()

    def test_collect_preserves_account_rates_without_sharing_the_original_map(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import Account, AccountType, Rate

        app.open_book(populated_book)
        root = app.db.root_account()
        account = Account(
            name="Generic investment", atype=AccountType.INVESTMENT, parent=root.handle
        )
        with app.db.transaction("Add generic projection account") as txn:
            app.db.add_account(account, txn)
        window.show_category("projection")
        view = _projection(window)
        original = view.scenario.assumptions
        original.per_account[account.handle] = Rate("0.0375")

        collected = view._collect().assumptions

        assert collected.per_account == {account.handle: Rate("0.0375")}
        assert collected.per_account is not original.per_account
        assert isinstance(collected.per_account[account.handle], Rate)

    def test_the_chart_receives_series(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        assert len(view.chart.series) >= 3
        assert len(view.chart.series[0].values) == view.scenario.years * 12
        # The shared chart: hovering a month lists every line's exact amount there.
        import cairo

        model = view.chart.model
        assert model.kind == "line" and model.series[0].name == "Cash"
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 300)
        view.chart._draw(None, cairo.Context(surface), 800, 300)
        x = view.chart.layout.xs[0]
        tip = view.chart.tooltip_at(x, 120)
        first = model.series[0].values[0].format(parens_negative=True)
        assert tip.splitlines()[0] == model.categories[0]
        assert tip.splitlines()[1].startswith(f"Cash: {first}")
        assert view.chart.tooltip_at(1, 120) is None
        document = view.printable_report()
        assert "Projected cash, investments, and net worth" in document.text()
        # Each account's year-end balance, stacked, sums to that year end's net worth.
        balances = view.balances_chart.model
        assert balances.kind == "stacked" and balances.series[0].name == "Cash"
        assert len(balances.categories) == view.scenario.years
        last = view._result.rows[-1]
        assert balances.totals[-1] == last.net_worth
        assert "Year-end balances by account" in document.text()

    def test_changing_an_assumption_recomputes(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        before = list(view.chart.series[2].values)
        # This fixture imports a monthly rent schedule but no scheduled income.
        # Scheduled-event projections therefore respond to expense inflation;
        # income growth is intentionally inert until an income schedule exists.
        view._scales["expense_inflation"].set_value(0.10)
        assert view.wait_for_background()
        assert list(view.chart.series[2].values) == before
        view.apply_button.emit("clicked")
        assert view.wait_for_background()
        assert list(view.chart.series[2].values) != before

    def test_nothing_changes_until_apply(self, app, window, populated_book, monkeypatch):
        """Several controls change together, and Base is not saved before Apply."""
        from breadsched.gen.lib import Money, Rate
        from breadsched.gen.services.assumptions import base_assumptions

        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        saved = base_assumptions(app.db).serialize()
        calculated = []
        monkeypatch.setattr(view, "recompute", lambda: calculated.append(None))
        assert not view.apply_button.get_sensitive()

        view._scales["expense_inflation"].set_value(0.04)
        view._entries["investment_return"].set_text("7.125%")
        view.years_spin.set_value(3)
        view.minimum_cash_entry.set_text("2,000")
        view._entries["investment_tax"].set_text("15")
        view.retirement_from_entry.set_text("2040-06-01")
        assert view.apply_button.get_sensitive() and not calculated
        assert base_assumptions(app.db).serialize() == saved
        # A change elsewhere redraws the view; what is being edited stays.
        view._projection_dirty = True
        view.refresh()
        calculated.clear()
        assert view._entries["investment_return"].get_text() == "7.125%"
        assert view.scenario.years == 10

        view._entries["investment_return"].emit("activate")
        assert calculated == [None] and not view.apply_button.get_sensitive()
        applied = base_assumptions(app.db)
        assert applied.expense_inflation == Rate("0.04")
        assert applied.investment_return == Rate("0.07125")
        assert applied.shortfall.minimum_cash == Money(2000)
        assert applied.shortfall.investment_tax == Rate("0.15")
        assert applied.shortfall.retirement_from == date(2040, 6, 1)
        assert view.scenario.years == 3

    def test_a_percentage_can_be_typed_and_follows_its_slider(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        scale, entry = view._scales["investment_return"], view._entries["investment_return"]
        scale.set_value(0.08)
        assert entry.get_text() == "8.00%"
        entry.set_text("5.5")
        assert abs(scale.get_value() - 0.055) < 1e-9
        # Past the slider's end, the typed value is kept and the slider stops there.
        entry.set_text("22.5%")
        assert abs(scale.get_value() - 0.15) < 1e-9
        assert entry.get_text() == "22.5%"
        assert view._collect().effective_assumptions().investment_return == Decimal("0.225")

    @pytest.mark.parametrize(
        ("control", "text", "said"),
        [
            ("investment_return", "lots", "Investment return: enter a percentage"),
            ("borrowing_rate", "-4", "borrowing rate from 0% to 100%"),
            ("minimum", "abc", "Minimum cash: enter an amount"),
            ("retirement", "someday", "Use retirement accounts from: enter a date"),
        ],
    )
    def test_apply_says_what_cannot_be_used_and_changes_nothing(
        self, app, window, populated_book, control, text, said
    ):
        from breadsched.gen.services.assumptions import base_assumptions

        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        saved = base_assumptions(app.db).serialize()
        entry = {
            "minimum": view.minimum_cash_entry,
            "retirement": view.retirement_from_entry,
        }.get(control) or view._entries[control]
        entry.set_text(text)
        view.apply_button.emit("clicked")
        assert view.apply_note.get_visible() and said in view.apply_note.get_text()
        assert view.apply_button.get_sensitive()
        assert base_assumptions(app.db).serialize() == saved
        entry.set_text("1")
        assert not view.apply_note.get_visible()

    def test_turning_the_cover_off_puts_its_settings_out_of_reach(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        assert view.shortfall_check.get_active() and view.shortfall_box.get_sensitive()
        view.shortfall_check.set_active(False)
        assert not view.shortfall_box.get_sensitive()
        view.apply_button.emit("clicked")
        assert view.wait_for_background()
        assert view._result.cover is None

    def test_changes_can_become_a_scenario_without_changing_base(
        self, app, window, populated_book, monkeypatch
    ):
        from breadsched.gen.lib import Rate
        from breadsched.gen.services.assumptions import base_assumptions
        from breadsched.gui.dialogs import scenario_dialog

        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        saved = base_assumptions(app.db).serialize()
        dialogs = []
        monkeypatch.setattr(
            scenario_dialog.SaveScenarioDialog, "present", lambda self: dialogs.append(self)
        )
        view._entries["investment_return"].set_text("3%")
        view._entries["borrowing_rate"].set_text("20%")
        view._on_save_clicked(None)
        [dialog] = dialogs
        dialog.name_entry.set_text("Careful")
        dialog._on_save(None)
        [scenario] = list(app.db.iter_scenarios())
        effective = scenario.effective_assumptions()
        assert effective.investment_return == Rate("0.03")
        assert effective.shortfall.borrowing_rate == Rate("0.20")
        assert scenario.assumption_overrides == {"investment_return"}
        assert base_assumptions(app.db).serialize() == saved

    def test_hidden_projection_is_only_invalidated_until_viewed(
        self, app, window, populated_book, monkeypatch
    ):
        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        window.show_category("register")

        recomputes = []
        monkeypatch.setattr(view, "recompute", lambda: recomputes.append(None))

        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        rent = app.db.get_account_by_name("Expenses:Rent").handle
        with app.db.transaction("new actual") as txn:
            app.db.add_transaction(
                Transaction.simple(date(2026, 5, 1), "May rent", rent, checking, Money("1800")),
                txn,
            )

        assert recomputes == []
        assert view._projection_dirty is True

        window.show_category("projection")
        assert recomputes == [None]

    def test_the_chart_draws_without_error(self, app, window, populated_book):
        """Exercise the Cairo draw path, which no other test touches."""
        import cairo

        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 400)
        view.chart._draw(view.chart, cairo.Context(surface), 800, 400)

    def test_projection_month_explanation_is_available(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)

        assert view._result is not None
        assert window.lookup_action("projection-explain-month").get_enabled() is True

    def test_the_assumptions_keep_a_narrow_column_and_the_summary_fits(
        self, app, window, populated_book
    ):
        """The chart and summary take the width; the assumptions keep a column about
        300 pixels wide, however wide the window, and the summary cards fit beside
        them."""
        app.open_book(populated_book)
        window.set_default_size(1400, 900)
        window.present()
        assert _spin(window.get_mapped)
        window.show_category("projection")
        view = _projection(window)
        split = next(child for child in _gtk_descendants(view) if isinstance(child, Gtk.Paned))
        assert _spin(lambda: split.get_width() > 0)
        controls = split.get_end_child()
        results = split.get_start_child()
        # It was the window less 880 pixels: about half a 1920-pixel screen.
        assert controls.get_width() <= 320
        assert results.get_width() > split.get_width() / 2
        assert view.summary.get_first_child() is not None
        assert view.summary.get_width() <= results.get_width()

    def test_projection_explanation_shows_each_stock_reconciling(self, app, window, populated_book):
        from breadsched.api.local import book_server
        from breadsched.gui.dialogs.projection_detail_dialog import (
            ProjectionDetailDialog,
            _children,
        )

        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        dialog = ProjectionDetailDialog(window, book_server(app.db), view._result)
        try:

            def texts(widget):
                for child in _children(widget):
                    if isinstance(child, Gtk.Label):
                        yield child.get_text()
                    yield from texts(child)

            shown = list(texts(dialog.content))
            assert "How this month reconciles" in shown
            assert "Across the whole projection" in shown
            for label in ("Cash", "Investments and property", "Debts", "Net worth"):
                assert label in shown
            assert shown.count("Reconciles exactly") == 8
            assert "Investment performance" in shown
            dialog.month_picker.set_selected(0)
            assert list(texts(dialog.content)).count("Reconciles exactly") == 8
        finally:
            dialog.destroy()

    def test_projection_explanation_shows_shares_at_the_modeled_price(
        self, app, window, populated_book
    ):
        """A schedule selling ten shares a month: the month's holding row shows the
        shares left at the modeled price and the shares sold."""
        from breadsched.api.local import book_server
        from breadsched.gen.engine import projection
        from breadsched.gen.lib import (
            Account,
            AccountType,
            Assumptions,
            Commodity,
            CommodityPrice,
            Scenario,
            Split,
        )
        from breadsched.gen.services import SaveSchedule, save_schedule
        from breadsched.gui.dialogs.projection_detail_dialog import (
            ProjectionDetailDialog,
            _children,
        )

        app.open_book(populated_book)
        db = app.db
        assets = next(item for item in db.iter_accounts() if item.name == "Assets")
        checking = db.get_account_by_name("Assets:Checking Account")
        equity = next(item for item in db.iter_accounts() if item.atype is AccountType.EQUITY)
        usd = db.get_commodity_by_mnemonic("USD")
        fund = Commodity(namespace="FUND", mnemonic="IDX", fullname="Index fund", fraction=1000)
        with db.transaction("Fund") as txn:
            db.add_commodity(fund, txn)
            ira = Account(
                name="IRA",
                atype=AccountType.RETIREMENT,
                parent=assets.handle,
                commodity=fund.handle,
            )
            db.add_account(ira, txn)
            bought = Transaction(post_date=date(2025, 12, 1), description="Buy")
            bought.add_split(Split(ira.handle, Money("15000"), quantity=Money("100")))
            bought.add_split(Split(equity.handle, Money("-15000")))
            db.add_transaction(bought, txn)
            db.add_price(
                CommodityPrice(
                    commodity=fund.handle,
                    currency=usd.handle,
                    quote_date=date(2025, 12, 1),
                    value=Money("150"),
                    source="breadsched",
                ),
                txn,
            )
        schedule = ScheduledTransaction(
            name="Sell shares",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 15)),
            splits=[
                ScheduledSplit(checking.handle, formula="10 * price"),
                ScheduledSplit(
                    ira.handle,
                    formula="10 * price",
                    direction=-1,
                    investment_activity="retirement_distribution",
                ),
            ],
        )
        schedule.placeholder = True
        assert save_schedule(db, SaveSchedule(schedule)).ok
        flat = Assumptions(
            income_growth="0",
            expense_inflation="0",
            investment_return="0",
            cash_interest="0",
            liability_interest="0",
        )
        scenario = Scenario(name="Sell", start=date(2026, 1, 1), years=1, assumptions=flat)
        result = projection.project(db, scenario, today=date(2026, 1, 1))
        dialog = ProjectionDetailDialog(window, book_server(db), result)
        try:

            def texts(widget):
                for child in _children(widget):
                    if isinstance(child, Gtk.Label):
                        yield child.get_text()
                    yield from texts(child)

            dialog.month_picker.set_selected(0)
            shown = list(texts(dialog.content))
            assert "Shares (modeled price)" in shown
            assert "90 shares at 150.00; sold 10" in shown
        finally:
            dialog.destroy()

    def test_many_projection_notes_are_separated_and_height_bounded(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        assert view._result is not None
        view._result.warnings = [f"Projection note {index}" for index in range(30)]

        view._render(view._result)

        assert view.warning_scroller.get_visible() is True
        assert view.warning_scroller.get_max_content_height() == 180
        assert view.warning_scroller.get_propagate_natural_height() is True
        assert "• Projection note 0\n\n• Projection note 1" in view.warning_label.get_text()


class TestDialogs:
    def test_book_verification_runs_read_only_in_the_background(self, app, window, populated_book):
        from breadsched.gui.dialogs.verification_dialog import VerificationDialog

        app.open_book(populated_book)
        dialog = VerificationDialog(window, populated_book)
        assert dialog.wait_for_background()
        assert dialog.heading.get_text() == "No problems found"
        assert "relationships are clean" in dialog.details.get_text()

    def test_hidden_accounts_are_choices_while_they_are_shown(self, app, window, populated_book):
        from breadsched.gui import hidden_accounts
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        rent = app.db.get_account_by_name("Expenses:Rent")
        rent.hidden = True
        with app.db.transaction("Hide rent") as txn:
            app.db.commit_account(rent, txn)
        dialog = TransactionDialog(window, app.db)
        assert "Expenses:Rent" not in dialog.editor.sheet.account_names
        dialog.destroy()
        window.show_category("accounts")
        window._views["accounts"].set_show_hidden(True)
        assert hidden_accounts.shown()
        dialog = TransactionDialog(window, app.db)
        assert "Expenses:Rent" in dialog.editor.sheet.account_names
        dialog.destroy()

    def test_dialog_date_fields_take_the_registers_dates_and_keys(self, app, window):
        from breadsched.gui.gi_setup import Gdk, Gtk
        from breadsched.gui.widgets.date_entry import attach_date_keys, read_date

        entry = attach_date_keys(Gtk.Entry(text="2030-01-31"))
        controllers = list(entry.observe_controllers())
        keys = next(c for c in controllers if isinstance(c, Gtk.EventControllerKey))
        focus = next(c for c in controllers if isinstance(c, Gtk.EventControllerFocus))
        # The entry's inner text widget inserts a typed "+" before it could bubble up
        # to the entry, so the shortcuts must be read on the way down (the capture
        # phase). Checked with a real key press under Xvfb: in the bubble phase "+"
        # replaced the date; in capture it moved it a day.
        assert keys.get_propagation_phase() == Gtk.PropagationPhase.CAPTURE
        assert keys.emit("key-pressed", Gdk.KEY_plus, 0, 0) is True
        assert entry.get_text() == "2030-02-01"
        assert keys.emit("key-pressed", Gdk.KEY_bracketright, 0, 0) is True
        assert entry.get_text() == "2030-03-01"
        # A partly typed date takes the key as typed text.
        entry.set_text("2030-0")
        assert keys.emit("key-pressed", Gdk.KEY_minus, 0, 0) is False
        entry.set_text("3/15/30")
        assert read_date(entry) == date(2030, 3, 15)
        focus.emit("leave")
        assert entry.get_text() == "2030-03-15"
        assert read_date(Gtk.Entry(text="15"), date(2030, 4, 1)) == date(2030, 4, 15)

    def test_the_transaction_dialog_starts_with_the_register_account(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        handle = app.db.get_account_by_name("Assets:Checking Account").handle
        dialog = TransactionDialog(window, app.db, default_account=handle)
        # The register's account on the first line, an empty line for the other side.
        assert [line.account for line in dialog.editor.sheet.lines] == [
            "Assets:Checking Account",
            "",
        ]
        assert dialog.save_button.get_sensitive() is False

    def test_the_transaction_editor_keeps_detail_out_of_the_way(self, app, window, populated_book):
        """#383: tags and documents on a second page; planning detail on request."""
        from breadsched.gui.dialogs.transaction_dialog import MORE, TransactionDialog

        app.open_book(populated_book)
        _add_brokerage(app.db)
        dialog = TransactionDialog(window, app.db)
        editor = dialog.editor
        assert editor.pages.get_current_page() == 0
        assert editor.tags_entry.get_parent() is editor.pages.get_nth_page(1)
        assert editor.pages.tab_label(MORE) == MORE
        editor.tags_entry.set_text("Tax, Home")
        assert editor.pages.tab_label(MORE) == f"{MORE} (2)"

        sheet = editor.sheet
        editor.type_line(0, account="Assets:Checking Account")
        assert "purpose" not in sheet.columns
        assert "purpose" not in sheet.editable_columns(0)
        editor.detail_toggle.set_active(True)
        assert sheet.columns[-2:] == ("purpose", "activity")
        assert "purpose" in sheet.editable_columns(0)
        # Investment activity needs an investment or retirement account too.
        assert "activity" not in sheet.editable_columns(0)
        editor.type_line(0, account="Test Brokerage")
        assert "activity" in sheet.editable_columns(0)
        # Each completes from its list, as an account does.
        sheet.column = "activity"
        assert sheet.quickfill("Contr") == ("Contribution", ["Contribution"])
        editor.type_line(0, activity="contribution")
        assert sheet.lines[0].activity == "Contribution"
        dialog.destroy()

        # Detail already set is never hidden: an edited split that has it opens with it.
        checking = app.db.get_account_by_name("Assets:Checking Account")
        brokerage = app.db.get_account_by_name("Test Brokerage")
        from breadsched.gen.lib import InvestmentActivityKind, Split

        existing = Transaction(post_date=date(2026, 3, 1), description="Contribution")
        existing.add_split(
            Split(
                brokerage.handle,
                Money("5"),
                investment_activity=InvestmentActivityKind.CONTRIBUTION,
            )
        )
        existing.add_split(Split(checking.handle, Money("-5")))
        with app.db.transaction("Add") as txn:
            app.db.add_transaction(existing, txn)
        dialog = TransactionDialog(window, app.db, transaction=existing)
        assert dialog.editor.detail_toggle.get_active() is True
        assert "activity" in dialog.editor.sheet.columns
        dialog.destroy()

    def test_one_amount_is_enough_for_a_two_split_entry(self, app, window, populated_book):
        """The common case, as in the register: one amount, then the other account,
        which takes the rest."""
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        dialog = TransactionDialog(window, app.db, default_account=checking)
        editor = dialog.editor
        editor.type_line(0, decrease="125.00")
        assert dialog.save_button.get_sensitive() is False
        assert editor.sheet.text(1, "increase") == "125.00"  # the rest, waiting
        editor.type_line(1, account="Expenses:Groceries")
        assert editor.lines()[1] == ("Expenses:Groceries", "", "125.00", "")
        assert dialog.save_button.get_sensitive() is True

    def test_split_rows_name_their_columns_and_hold_the_rest(self, app, window, populated_book):
        """#369: the amount columns are named as the register opened from names them,
        and the rest of an unbalanced entry waits on the empty last line."""
        from breadsched.gen.lib import Money
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        db = app.db
        card = db.get_account_by_name("Credit Card")
        rent = db.get_account_by_name("Expenses:Rent")
        checking = db.get_account_by_name("Assets:Checking Account")
        dialog = TransactionDialog(window, db, default_account=card.handle)
        editor = dialog.editor
        try:
            sheet = editor.sheet
            headings = sheet.headings()
            assert (headings["increase"], headings["decrease"]) == ("Payment", "Charge")
            assert editor.lines()[0][0] == sheet.full_names[card.handle]
            # A charge: no signs to get right.
            editor.type_line(0, decrease="60")
            # The empty line shows what balances it, until it has an account.
            assert sheet.text(1, "increase") == "60.00"
            editor.type_line(1, account="Expenses:Rent", increase="45")
            # Out of balance: the next empty line holds the 15 left.
            assert sheet.text(2, "increase") == "15.00"
            assert dialog.save_button.get_sensitive() is False
            editor.type_line(2, account="Assets:Checking Account")
            assert dialog.save_button.get_sensitive() is True
            editor.description_entry.set_text("Rest on a new split")
            assert editor.save() is True
            saved = next(
                t for t in db.iter_transactions() if t.description == "Rest on a new split"
            )
            assert {s.account: s.value for s in saved.splits} == {
                card.handle: Money("-60"),
                rent.handle: Money("45"),
                checking.handle: Money("15"),
            }
        finally:
            dialog.destroy()

    def test_the_splits_take_the_registers_keys(self, app, window, populated_book):
        """Tab past the last split cell leaves the grid; Enter saves; Escape closes."""
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog
        from breadsched.gui.gi_setup import Gdk

        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        dialog = TransactionDialog(window, app.db, default_account=checking)
        editor = dialog.editor
        try:
            dialog.present()
            assert _spin(dialog.get_mapped)
            editor.description_entry.set_text("Keyed in")
            editor.type_line(0, decrease="3")
            editor.type_line(1, account="Expenses:Groceries")
            grid, sheet = editor.grid, editor.sheet
            sheet.cursor, sheet.column = sheet._tab_order()[-1]
            grid.sync()
            assert grid.key(Gdk.KEY_Tab, Gdk.ModifierType(0)) is True
            assert sheet.leaving == 0 and not grid.editor.get_visible()
            focus = dialog.get_focus()
            assert focus is None or not focus.is_ancestor(grid)
            before = app.db.summary()["txn"]
            sheet.move_to(0, "description")
            grid.sync()
            assert grid.key(Gdk.KEY_Return, Gdk.ModifierType(0)) is True
            assert app.db.summary()["txn"] == before + 1
            assert editor.saved is True
        finally:
            dialog.destroy()
        closed = TransactionDialog(window, app.db, default_account=checking)
        closed.present()
        assert _spin(closed.get_mapped)
        closed.editor.grid.sync()
        assert closed.editor.grid.key(Gdk.KEY_Escape, Gdk.ModifierType(0)) is True
        assert _spin(lambda: not closed.get_visible())

    def test_the_transaction_editor_lists_earlier_descriptions_and_notes(
        self, app, window, populated_book
    ):
        """The editor's Description and Notes list earlier entries as the register
        does, from the same book-server list: typing narrows it, none is chosen, and
        Down and Enter take one; a description picked fills the splits."""
        from breadsched.gen.lib import Split
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog
        from breadsched.gui.gi_setup import Gdk

        app.open_book(populated_book)
        db = app.db
        checking = db.get_account_by_name("Assets:Checking Account").handle
        groceries = db.get_account_by_name("Expenses:Groceries").handle
        earlier = Transaction(post_date=date(2026, 3, 1), description="Corner Grocer")
        earlier.notes = "Weekly shop, card"
        earlier.splits = [Split(groceries, Money(12)), Split(checking, Money(-12))]
        with db.transaction("Add") as txn:
            db.add_transaction(earlier, txn)
        dialog = TransactionDialog(window, db, default_account=checking)
        editor = dialog.editor
        try:
            dialog.present()
            assert _spin(dialog.get_mapped)
            entry, listed = editor.description_entry, editor.description_list
            entry.grab_focus()
            assert _spin(listed.typing)
            entry.set_text("grocer")  # a word inside the description
            assert "Corner Grocer" in listed.shown() and listed.chosen() is None
            assert entry.get_text() == "grocer"
            key = listed._key
            assert key(None, Gdk.KEY_Down, 0, Gdk.ModifierType(0)) is True
            assert key(None, Gdk.KEY_Return, 0, Gdk.ModifierType(0)) is True
            assert entry.get_text() == "Corner Grocer" and listed.shown() == []
            # Picking proposed the splits of its latest use.
            assert "Expenses:Groceries" in [line.account for line in editor.sheet.draft.lines]
            notes = editor.notes_view
            notes.grab_focus()
            assert _spin(editor.notes_list.typing)
            notes.get_buffer().set_text("card")
            assert editor.notes_list.shown() == ["Weekly shop, card"]
            editor.notes_list.pick("Weekly shop, card")
            buffer = notes.get_buffer()
            assert buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False) == (
                "Weekly shop, card"
            )
        finally:
            dialog.destroy()

    def test_deleting_in_a_memo_stops_its_completion(self, app, window, populated_book):
        """A memo completes in place from an earlier one beginning with what is typed,
        and lists those containing it; once part of it is deleted, typing on keeps the
        text as edited instead of bringing the deleted part back."""
        from breadsched.gen.lib import Split
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog
        from breadsched.gui.gi_setup import Gdk

        app.open_book(populated_book)
        db = app.db
        checking = db.get_account_by_name("Assets:Checking Account").handle
        groceries = db.get_account_by_name("Expenses:Groceries").handle
        earlier = Transaction(post_date=date(2026, 3, 1), description="Corner Grocer")
        earlier.splits = [
            Split(groceries, Money(12), memo="Paid by card: weekly shop"),
            Split(checking, Money(-12)),
        ]
        with db.transaction("Add") as txn:
            db.add_transaction(earlier, txn)
        dialog = TransactionDialog(window, db, default_account=checking)
        editor = dialog.editor
        try:
            dialog.present()
            assert _spin(dialog.get_mapped)
            editor.description_entry.set_text("Corner Grocer")
            grid, sheet = editor.grid, editor.sheet
            sheet.cursor, sheet.column = 1, "description"
            grid.sync()
            assert grid.key(Gdk.KEY_w, Gdk.ModifierType(0)) is True
            # A word inside the memo is listed, not completed in place.
            assert sheet.cell_text() == "w"
            assert grid.match_names() == ["Paid by card: weekly shop"]
            grid.editor.set_text("")
            assert grid.key(Gdk.KEY_P, Gdk.ModifierType(0)) is True
            assert sheet.cell_text() == "Paid by card: weekly shop"  # completed
            # The start does not apply here: delete it, then type on at the end.
            grid.editor.delete_text(0, len("Paid by card: "))  # as Delete does
            assert sheet.cell_text() == "weekly shop"
            grid.editor.set_position(-1)
            assert grid.key(Gdk.KEY_space, Gdk.ModifierType(0)) is False  # typed as is
            grid.editor.insert_text(" x", -1)
            assert sheet.cell_text() == "weekly shop x"
            # Emptied, the cell is begun again and completes again.
            grid.editor.set_text("")
            assert grid._deleted is False
            assert grid.key(Gdk.KEY_P, Gdk.ModifierType(0)) is True
            assert sheet.cell_text() == "Paid by card: weekly shop"
            # A new cell completes again.
            sheet.cursor = 0
            grid.sync()
            assert grid._deleted is False
        finally:
            dialog.destroy()

    def test_a_reconciled_split_asks_before_its_first_change(self, app, window, populated_book):
        """#403: as in GnuCash, the first keystroke into a reconciled split's amount
        asks; Cancel keeps the cell, Change it allows the edit and Save asks no more."""
        from breadsched.gen.lib import ReconcileState
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        db = app.db
        target = next(t for t in db.iter_transactions() if t.description == "Rent")
        checking = db.get_account_by_name("Assets:Checking Account").handle
        target.split_for(checking).reconcile = ReconcileState.RECONCILED
        with db.transaction("Reconcile") as txn:
            db.commit_transaction(target, txn)
        dialog = TransactionDialog(window, db, transaction=target, default_account=checking)
        editor = dialog.editor
        try:
            dialog.present()
            assert _spin(dialog.get_mapped)
            grid, sheet = editor.grid, editor.sheet
            mine = next(
                i
                for i, line in enumerate(sheet.lines)
                if line.handle and (target.split_for(checking).handle == line.handle)
            )
            column = "decrease" if sheet.lines[mine].decrease else "increase"
            before = sheet.lines[mine].cell(column)
            sheet.cursor, sheet.column = mine, column
            grid.sync()
            grid.editor.set_text("1")
            assert grid.reconciled_alert is not None
            assert sheet.lines[mine].cell(column) == before  # the keystroke waits
            grid.answer_reconciled(False)
            grid.editor.set_text("1")
            assert grid.reconciled_alert is not None
            grid.answer_reconciled(True)
            grid.editor.set_text("1900.00")
            assert sheet.lines[mine].cell(column) == "1900.00"
            assert grid.reconciled_alert is None
            other = 1 - mine
            editor.type_line(
                other, **{("increase" if column == "decrease" else "decrease"): "1900.00"}
            )
            assert editor.save() is True  # asked once, before the change
            assert editor.reconciled_question is None
            assert abs(db.get_transaction(target.handle).value_for(checking)) == Money("1900")
        finally:
            dialog.destroy()

    def test_a_rest_row_goes_again_once_the_entry_balances(self, app, window, populated_book):
        """The empty last line holds the rest only while the entry is out of balance,
        as the register's does (#369)."""
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        dialog = TransactionDialog(window, app.db, default_account=checking)
        editor = dialog.editor
        try:
            editor.type_line(0, increase="10")
            editor.type_line(1, account="Expenses:Groceries", decrease="4")
            sheet = editor.sheet
            # Out of balance: the empty last line shows the 6 left.
            assert sheet.balancing_line() == 2
            assert sheet.text(2, "decrease") == "6.00"
            assert "Out of balance by" in editor.status.get_text()
            editor.type_line(1, decrease="10+0")
            assert sheet.balancing_line() is None
            assert sheet.text(2, "decrease") == ""
            assert editor.status.get_text() == "Balanced."
        finally:
            dialog.destroy()

    def test_transaction_amount_accepts_comma_decimal_input(self, app, window, populated_book):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        dialog = TransactionDialog(window, app.db, default_account=checking)
        dialog.editor.type_line(0, increase="45,67")
        dialog.editor.type_line(1, account="Income:Salary")

        assert dialog.editor.sheet.residual() == Money(0)
        assert dialog.editor.lines()[1][3] == "45.67"
        assert dialog.save_button.get_sensitive() is True

    def test_the_transaction_dialog_posts(self, app, window, populated_book):
        from breadsched.gen.lib import Money
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        groceries = app.db.get_account_by_name("Expenses:Groceries").handle
        dialog = TransactionDialog(window, app.db, default_account=checking)
        editor = dialog.editor
        editor.description_entry.set_text("Test entry")
        # As in the register: the first line names the account it was opened from;
        # its amount, then an account for the empty line, which takes the rest.
        editor.type_line(0, decrease="42.00")
        assert dialog.save_button.get_sensitive() is False
        editor.type_line(1, account="Expenses:Groceries")
        assert dialog.save_button.get_sensitive() is True
        before = app.db.summary()["txn"]
        dialog.save_button.emit("clicked")

        assert app.db.summary()["txn"] == before + 1
        posted = next(t for t in app.db.iter_transactions() if t.description == "Test entry")
        assert posted.is_balanced()
        assert posted.value_for(checking) == Money("-42.00")
        assert posted.value_for(groceries) == Money("42.00")

    def test_the_transaction_editor_saves_tags_and_links_documents(
        self, app, window, populated_book, tmp_path, monkeypatch
    ):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog
        from breadsched.gui.widgets import editor_parts as transaction_editor

        app.open_book(populated_book)
        fresh = TransactionDialog(window, app.db).editor
        assert fresh.document_rows == [] and fresh.link_entry is None
        target = next(t for t in app.db.iter_transactions() if t.description == "Supermarket")
        dialog = TransactionDialog(window, app.db, transaction=target)
        editor = dialog.editor
        editor.tags_entry.set_text("tax, Groceries ,tax")
        receipt = tmp_path / "receipt.pdf"
        receipt.write_bytes(b"%PDF")
        assert editor.attach_path(receipt) is True
        assert editor.link_location("https://example.com/r") is True
        folder = tmp_path / "gui attachments"
        (folder / "receipt.pdf").unlink()
        editor._show_documents()
        states = [(item.location, item.missing) for item, _row in editor.document_rows]
        assert states == [("receipt.pdf", True), ("https://example.com/r", False)]
        opened = []
        monkeypatch.setattr(
            transaction_editor.Gio.AppInfo,
            "launch_default_for_uri",
            lambda uri, _context: opened.append(uri),
        )
        assert editor.open_document(editor.document_rows[0][0]) is None
        assert "cannot be found" in editor.status.get_text()
        assert editor.relink_document("receipt.pdf", receipt) is True
        assert editor.open_document(editor.document_rows[0][0]) == receipt.resolve().as_uri()
        assert editor.remove_document("https://example.com/r") is True
        assert editor.save() is True
        saved = app.db.get_transaction(target.handle)
        assert saved.tags == ["tax", "Groceries"]
        assert saved.attachments == [str(receipt.resolve())]
        assert opened == [receipt.resolve().as_uri()]

    def test_the_import_dialog_preselects_the_last_successful_source(
        self, app, window, populated_book, gnucash_sqlite_path
    ):
        from breadsched.gui.dialogs.import_dialog import ImportDialog

        app.open_book(populated_book)
        dialog = ImportDialog(window, app.db)
        assert dialog.path == str(Path(gnucash_sqlite_path.path).resolve())
        assert dialog.import_button.get_sensitive() is True

    def test_the_import_dialog_starts_at_the_last_import_and_limits_by_account(
        self, app, window, populated_book, gnucash_sqlite_path
    ):
        # A file imported before starts at that day; dates and accounts narrow it.
        from breadsched.gui.dialogs.import_dialog import ImportDialog

        app.open_book(populated_book)
        before = len(list(app.db.iter_transactions()))
        dialog = ImportDialog(window, app.db)
        try:
            assert dialog.since_entry.get_text() == date.today().isoformat()
            assert "last imported" in dialog.detected_label.get_text()
            assert dialog.accounts_button.get_label() == "All accounts"
            checking = app.db.get_account_by_name("Assets:Checking Account")
            dialog.account_checks[checking.handle].set_active(True)
            assert dialog.accounts_button.get_label() == "1 account"
            assert dialog.chosen_accounts() == (checking.handle,)

            dialog.since_entry.set_text("not a date")
            dialog._on_import(None)
            assert "Check the dates" in dialog.result_view.get_text()

            dialog.set_limit(None, None)
            assert dialog.since_entry.get_text() == ""
            dialog.until_entry.set_text("1999-12-31")
            dialog._on_import(None)
            assert dialog.wait_for_background()
            assert _spin(lambda: "Limited to transactions" in dialog.result_view.get_text())
            text = dialog.result_view.get_text()
            assert "dated through 1999-12-31 in 1 chosen account" in text
            assert len(list(app.db.iter_transactions())) == before
        finally:
            dialog.destroy()

    def test_hidden_accounts_are_only_offered_when_an_edited_split_uses_them(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import Account, AccountType, Split
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        root = app.db.root_account()
        visible = app.db.get_account_by_name("Assets:Checking Account")
        assert root is not None and visible is not None
        hidden = Account(name="Archived category", atype=AccountType.EXPENSE, hidden=True)
        hidden.parent = root.handle
        existing = Transaction(post_date=date(2026, 3, 1), description="Archived entry")
        existing.add_split(Split(hidden.handle, Money("10.00")))
        existing.add_split(Split(visible.handle, Money("-10.00")))
        with app.db.transaction("Add hidden-account example") as txn:
            app.db.add_account(hidden, txn)
            app.db.add_transaction(existing, txn)

        fresh = TransactionDialog(window, app.db)
        assert hidden.handle not in fresh.editor.sheet.account_names.values()

        editing = TransactionDialog(window, app.db, transaction=existing)
        assert editing.editor.sheet.account_names["Archived category"] == hidden.handle
        assert editing.editor.lines()[0][0] == "Archived category"

    def test_transaction_editor_preserves_split_metadata_and_edits_planning_purpose(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import (
            Account,
            AccountType,
            InvestmentActivityKind,
            PlanningFlowKind,
            ReconcileState,
            Split,
        )
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        root = app.db.root_account()
        bank = app.db.get_account_by_name("Assets:Checking Account")
        assert root is not None and bank is not None
        holding = Account(
            name="Generic fund",
            atype=AccountType.INVESTMENT,
            parent=root.handle,
        )
        with app.db.transaction("Add investment fixture") as txn:
            app.db.add_account(holding, txn)

        classified = Split(
            holding.handle,
            Money("12.34"),
            quantity=Money("1.2345"),
            memo="Exact holding leg",
            action="Buy",
            reconcile=ReconcileState.CLEARED,
            planning_flow=PlanningFlowKind.RETIREMENT_SAVING,
            investment_activity=InvestmentActivityKind.CONTRIBUTION,
            fsa_year_start=date(2026, 1, 1),
        )
        classified.reconcile_date = date(2026, 2, 1)
        existing = Transaction(post_date=date(2026, 2, 1), description="Invest")
        existing.add_split(classified)
        existing.add_split(Split(bank.handle, Money("-12.34")))

        dialog = TransactionDialog(window, app.db, transaction=existing)
        editor = dialog.editor
        assert editor.detail_toggle.get_active() is True
        assert editor.sheet.lines[0].purpose == "Retirement saving"
        editor.type_line(0, purpose="Benefit")
        assert editor.sheet.lines[0].purpose == "Benefit / FSA funding"
        rebuilt = editor.build()
        preserved = rebuilt.split_for(holding.handle)

        assert preserved is not None
        assert preserved.quantity == Money("1.2345")
        assert preserved.action == "Buy"
        assert preserved.reconcile is ReconcileState.CLEARED
        assert preserved.reconcile_date == date(2026, 2, 1)
        assert preserved.planning_flow is PlanningFlowKind.BENEFIT_FUNDING
        assert preserved.investment_activity is InvestmentActivityKind.CONTRIBUTION
        assert preserved.fsa_year_start == date(2026, 1, 1)
        # A purpose no list holds is refused where it was typed.
        editor.type_line(0, purpose="Holiday fund")
        assert "No purpose matches" in editor.status.get_text()

    def test_a_purpose_cell_lists_every_purpose_as_it_is_entered(self, app, window, populated_book):
        """Arriving in a planning purpose (or activity) cell lists its choices at
        once: the list waited for a letter, or Backspace, to be typed."""
        from breadsched.gen.lib import PlanningFlowKind
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        dialog = TransactionDialog(window, app.db)
        try:
            editor = dialog.editor
            editor.detail_toggle.set_active(True)
            grid, sheet = editor.grid, editor.sheet
            sheet.move_to(0, "purpose")
            grid.sync()
            assert grid.match_frame.get_visible()
            assert grid.match_names() == [kind.label for kind in PlanningFlowKind]
            # An account is listed once letters are typed, as before.
            sheet.move_to(0, "transfer")
            grid.sync()
            assert not grid.match_frame.get_visible()
        finally:
            dialog.destroy()

    def test_transaction_editor_shows_and_edits_shares_of_a_security_split(
        self, app, window, populated_book
    ):
        # #323: the editor kept a split's shares but could not show or change them.
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        account, buy = _security_account(app.db)
        dialog = TransactionDialog(window, app.db, transaction=buy)
        editor = dialog.editor
        sheet = editor.sheet
        fund = next(i for i, line in enumerate(sheet.lines) if line.account == "Assets:VTTHX")
        cash = next(i for i, line in enumerate(sheet.lines) if line.account and i != fund)
        # Shares and price, as the register's stock columns (#323).
        assert "shares" in sheet.columns and "price" in sheet.columns
        assert sheet.lines[fund].shares == "10.123"
        assert "shares" in sheet.editable_columns(fund)
        assert "shares" not in sheet.editable_columns(cash)
        assert editor.build().split_for(account.handle).quantity == Money("10.123")

        editor.type_line(fund, shares="abc")
        assert editor.save() is False
        assert "shares" in editor.status.get_text().lower()
        editor.type_line(fund, shares="10.5")
        assert editor.save() is True
        assert app.db.get_transaction(buy.handle).split_for(account.handle).quantity == Money(
            "10.5"
        )

    def test_a_register_purchase_opens_its_splits_for_the_funds_shares(
        self, app, window, populated_book
    ):
        """Entered on one line of a cash register, a fund purchase had nowhere to type
        its shares: the grid opens the splits with its cursor on that cell."""
        app.open_book(populated_book)
        account, _buy = _security_account(app.db)
        checking = app.db.get_account_by_name("Assets:Checking Account")
        window.open_register(checking.handle)
        grid = window._views["register"].grid
        sheet = grid.sheet
        sheet.to_blank()
        for column, text in (
            ("description", "Fund exchange"),
            ("transfer", "Assets:VTTHX"),
            ("decrease", "100"),
        ):
            sheet.column = column
            sheet.set_text(text)
            assert sheet.settle(), sheet.message
        assert grid.enter() is False
        assert (sheet.rows[sheet.cursor].line, sheet.column) == (1, "shares")
        assert "shares" in sheet.columns
        grid.editor.set_text("4")
        assert grid.enter() is True, sheet.message
        saved = next(t for t in app.db.iter_transactions() if t.description == "Fund exchange")
        assert saved.split_for(account.handle).quantity == Money(4)

    def test_transaction_editor_explains_an_escrow_balance_adjustment(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import Account, AccountType, Split
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        root = app.db.root_account()
        assert root is not None
        adjustment = Account(
            name="Balance adjustment",
            atype=AccountType.EQUITY,
            parent=root.handle,
        )
        escrow = Account(name="Property escrow", atype=AccountType.ESCROW, parent=root.handle)
        correction = Transaction(post_date=date(2026, 2, 1), description="Escrow correction")
        correction.add_split(Split(escrow.handle, Money("25")))
        correction.add_split(Split(adjustment.handle, Money("-25")))
        with app.db.transaction("Escrow correction") as txn:
            app.db.add_account(adjustment, txn)
            app.db.add_account(escrow, txn)
            app.db.add_transaction(correction, txn)

        dialog = TransactionDialog(window, app.db, transaction=correction)

        assert dialog.editor.escrow_treatment is not None
        assert "manual balance adjustment" in dialog.editor.escrow_treatment.get_text()


class TestImportDialogState:
    """Selecting a second file must not leave the first file's outcome on screen."""

    @pytest.fixture
    def dialog(self, app, window, populated_book):
        from breadsched.gui.dialogs.import_dialog import ImportDialog

        app.open_book(populated_book)
        return ImportDialog(window, app.db)

    def test_selecting_a_file_detects_its_format(self, dialog, gnucash_sqlite_path):
        dialog.set_source(gnucash_sqlite_path.path)
        assert "SQLite" in dialog.detected_label.get_text()
        assert dialog.import_button.get_sensitive() is True

    def test_qif_exposes_number_and_date_format_choices(self, dialog, tmp_path):
        path = tmp_path / "ambiguous.qif"
        path.write_text("!Type:Bank\nD03/04/2026\nT12,50\nPExample\n^\n")

        dialog.set_source(str(path))

        assert dialog.format_box.get_visible() is True
        assert dialog.number_format.get_visible() is True
        assert dialog.date_format.get_visible() is True
        dialog.number_format.set_selected(2)
        dialog.date_format.set_selected(2)
        assert dialog.number_format.get_selected() == 2
        assert dialog.date_format.get_selected() == 2

    def test_gnucash_source_shows_the_quiet_reimport_note(
        self, dialog, tmp_path, gnucash_sqlite_path
    ):
        dialog.set_source(gnucash_sqlite_path.path)
        assert dialog.gnucash_reimport_note.get_visible() is True
        assert dialog.gnucash_reimport_note.has_css_class("dim")
        assert not dialog.gnucash_reimport_note.has_css_class("negative")

        qif = tmp_path / "statement.qif"
        qif.write_text("!Type:Bank\nD09/01/2026\nT-1.00\nPExample\n^\n")
        dialog.set_source(str(qif))
        assert dialog.gnucash_reimport_note.get_visible() is False

    def test_ofx_exposes_number_but_not_qif_date_choice(self, dialog, tmp_path):
        path = tmp_path / "statement.ofx"
        path.write_text(
            "OFXHEADER:100\nDATA:OFXSGML\n\n<OFX><BANKMSGSRSV1>"
            "<STMTTRNRS><STMTRS><BANKTRANLIST><STMTTRN>"
            "<TRNTYPE>DEBIT<DTPOSTED>20260304<TRNAMT>-12.50"
            "</STMTTRN></BANKTRANLIST></STMTRS></STMTTRNRS>"
            "</BANKMSGSRSV1></OFX>"
        )

        dialog.set_source(str(path))

        assert dialog.format_box.get_visible() is True
        assert dialog.number_format.get_visible() is True
        assert dialog.date_format.get_visible() is False

    def test_possible_ofx_duplicates_are_held_unless_included(self, dialog, tmp_path):
        def statement(name, fitid):
            path = tmp_path / name
            path.write_text(
                "OFXHEADER:100\n\n<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>USD"
                "<BANKACCTFROM><BANKID>1<ACCTID>00009999<ACCTTYPE>CHECKING</BANKACCTFROM>"
                "<BANKTRANLIST><STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260304<TRNAMT>-12.50"
                f"<FITID>{fitid}<NAME>Shop</STMTTRN></BANKTRANLIST></STMTRS></STMTTRNRS>"
                "</BANKMSGSRSV1></OFX>"
            )
            return str(path)

        assert dialog.duplicates_check.get_active() is False
        dialog.set_source(statement("a.ofx", "a1"))
        dialog._on_import(None)
        assert dialog.wait_for_background()
        count = len(list(dialog.db.iter_transactions()))
        dialog.set_source(statement("b.ofx", "b1"))
        dialog._on_import(None)
        assert dialog.wait_for_background()
        assert "Possible duplicates: 1 held back" in dialog.result_view.get_text()
        assert len(list(dialog.db.iter_transactions())) == count
        dialog.duplicates_check.set_active(True)
        dialog.set_source(statement("b.ofx", "b1"))
        dialog._on_import(None)
        assert dialog.wait_for_background()
        assert len(list(dialog.db.iter_transactions())) == count + 1

    def test_a_result_is_cleared_when_another_file_is_chosen(
        self, dialog, gnucash_sqlite_path, gnucash_xml_path
    ):
        dialog.set_source(gnucash_sqlite_path.path)
        dialog._on_import(None)
        assert dialog.wait_for_background()
        assert dialog.result_view.get_text() != ""

        dialog.set_source(gnucash_xml_path.path)
        assert dialog.result_view.get_text() == ""
        assert dialog.import_button.get_label() == "Import"

    def test_an_error_state_is_cleared_when_another_file_is_chosen(
        self, dialog, tmp_path, gnucash_sqlite_path
    ):
        junk = tmp_path / "notes.txt"
        junk.write_text("not a book")
        dialog.set_source(str(junk))
        assert dialog.import_button.get_sensitive() is False
        assert dialog.detected_label.has_css_class("negative")

        dialog.set_source(gnucash_sqlite_path.path)
        assert dialog.import_button.get_sensitive() is True
        assert not dialog.detected_label.has_css_class("negative")
        assert not dialog.result_view.has_css_class("negative")

    def test_an_unrecognised_file_cannot_be_imported(self, dialog, tmp_path):
        junk = tmp_path / "notes.txt"
        junk.write_text("not a book")
        dialog.set_source(str(junk))
        assert dialog.import_button.get_sensitive() is False

    def test_a_successful_import_reports_what_arrived(self, dialog, gnucash_sqlite_path):
        dialog.set_source(gnucash_sqlite_path.path)
        dialog._on_import(None)
        assert dialog.wait_for_background()
        text = dialog.result_view.get_text()
        assert "transactions" in text
        assert "undo step" in text

    def test_the_debug_option_writes_a_log_beside_the_source(self, dialog, gnucash_sqlite_path):
        from pathlib import Path

        dialog.debug_check.set_active(True)
        dialog.set_source(gnucash_sqlite_path.path)
        dialog._on_import(None)
        assert dialog.wait_for_background()
        log = Path(gnucash_sqlite_path.path).with_suffix(".import-log.txt")
        assert log.exists()
        assert "importing GnuCash SQLite book" in log.read_text()
        assert str(log) in dialog.result_view.get_text()

    def test_a_damaged_book_reports_rather_than_failing(self, dialog, tmp_path):
        from gnucash_fixtures import create_book, new_guid, write_transaction

        chart = [
            ("root", "Root Account", "ROOT", None, 0),
            ("bank", "Checking", "BANK", "root", 0),
            ("food", "Groceries", "EXPENSE", "root", 0),
        ]
        book = create_book(
            tmp_path / "damaged.gnucash",
            chart,
            [(date(2026, 1, 5), "Shop", [("food", 1000, 100, ""), ("bank", -1000, 100, "")])],
        )
        import sqlite3

        conn = sqlite3.connect(book.path)
        write_transaction(
            conn,
            new_guid(),
            book.currency,
            date(2026, 2, 2),
            "Lonely",
            [(book.bank, 5000, 100, "")],
        )
        conn.commit()
        conn.close()

        dialog.set_source(book.path)
        dialog._on_import(None)
        assert dialog.wait_for_background()
        text = dialog.result_view.get_text()
        assert "Import failed" not in text
        assert "Lonely" in text

    def test_the_scenario_dialog_saves(self, app, window, populated_book):
        from breadsched.gen.lib import Scenario
        from breadsched.gui.dialogs.scenario_dialog import SaveScenarioDialog

        app.open_book(populated_book)
        dialog = SaveScenarioDialog(window, app.db, Scenario(name="Trial", years=7))
        dialog.name_entry.set_text("Trial")
        dialog._on_save(None)
        assert app.db.get_scenario_by_name("Trial").years == 7


class TestImportNoise:
    """PyGObject warns during its own import; that is what gi_setup exists to absorb."""

    def test_a_fresh_interpreter_imports_the_gui_without_warnings(self):
        """Only a first import proves anything, so run one in a subprocess.

        Re-importing in-process would be worse than useless: PyGObject registers a
        GObject type per class, and importing the same module twice re-registers
        those types and corrupts every test that follows.
        """
        import json
        import subprocess
        import sys
        import textwrap

        script = textwrap.dedent(
            """
            import importlib, json, pkgutil, sys, warnings
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                import breadsched.gui
                from breadsched.gui.gi_setup import UPSTREAM_NOISE
                for module in pkgutil.walk_packages(
                    breadsched.gui.__path__, "breadsched.gui."
                ):
                    importlib.import_module(module.name)
            print(json.dumps([
                {"message": str(w.message), "file": str(w.filename)} for w in caught
            ]))
            """
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
        )
        warnings_seen = json.loads(completed.stdout.strip().splitlines()[-1])

        import re

        from breadsched.gui.gi_setup import UPSTREAM_NOISE

        # Two things are failures: noise the guard was supposed to absorb, and any
        # warning raised from this project's own files. New upstream warnings we
        # have not seen before are left alone, so this does not become brittle
        # against every PyGObject release.
        escaped_noise = [
            w for w in warnings_seen if any(re.match(p, w["message"]) for p in UPSTREAM_NOISE)
        ]
        ours = [w for w in warnings_seen if "breadsched" in w["file"]]
        assert escaped_noise == [], "the suppression in gi_setup is not working"
        assert ours == [], "this project's own code emitted a warning on import"

    def test_the_suppression_targets_the_reported_message(self):
        """Guard the pattern itself: a typo would silently stop matching."""
        import re
        import warnings

        from breadsched.gui import gi_setup

        reported = "GLib.unix_signal_add_full is deprecated; use GLibUnix.signal_add_full instead"
        assert any(re.match(p, reported) for p in gi_setup.UPSTREAM_NOISE)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            for pattern in gi_setup.UPSTREAM_NOISE:
                warnings.filterwarnings("ignore", message=pattern, category=DeprecationWarning)
            warnings.warn(reported, DeprecationWarning, stacklevel=1)
        assert caught == []

    def test_an_unrelated_gtk_deprecation_is_not_suppressed(self):
        """The filter must stay narrow enough to let real deprecations through."""
        import warnings

        from breadsched.gui import gi_setup

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            for pattern in gi_setup.UPSTREAM_NOISE:
                warnings.filterwarnings("ignore", message=pattern, category=DeprecationWarning)
            warnings.warn(
                "Gtk.CssProvider.load_from_data is deprecated",
                DeprecationWarning,
                stacklevel=1,
            )
        assert len(caught) == 1

    def test_every_namespace_used_is_pinned(self):
        """An unpinned namespace loads whatever is installed, with a warning."""
        from breadsched.gui import gi_setup

        for name in ("Gtk", "Gdk", "Pango"):
            assert getattr(gi_setup, name) is not None


class TestMenuBarAndToolbar:
    """A conventional menu bar and icon toolbar, as GnuCash and Gramps present."""

    def test_the_application_supplies_a_menu_bar(self, app):
        menu = app.get_menubar()
        assert menu is not None
        labels = []
        for index in range(menu.get_n_items()):
            value = menu.get_item_attribute_value(index, "label", None)
            labels.append(value.get_string() if value else "")
        assert [label.replace("_", "") for label in labels] == [
            "File",
            "Edit",
            "View",
            "Actions",
            "Reports",
            "Help",
        ]

    def test_the_window_shows_it(self, window):
        assert window.get_show_menubar() is True

    def test_help_menu_opens_the_packaged_user_guide(self, app):
        from breadsched.gui.user_guide import UserGuideWindow, read_user_guide

        menu = app.get_menubar()
        actions = _menu_actions(menu)
        assert "app.user-guide" in actions
        assert read_user_guide()

        app.activate_action("user-guide")
        guides = [window for window in app.get_windows() if isinstance(window, UserGuideWindow)]
        assert len(guides) == 1
        assert guides[0].text_view.get_buffer().get_char_count() > 0

        app.activate_action("user-guide")
        assert len([w for w in app.get_windows() if isinstance(w, UserGuideWindow)]) == 1

    def test_the_guide_shows_every_part_and_follows_links_between_them(self, app):
        from breadsched.gui.user_guide import UserGuideWindow

        guide = UserGuideWindow(app, None)
        try:
            buffer = guide.text_view.get_buffer()
            assert guide.part == "overview"
            assert list(guide.part_buttons) == ["overview", "desktop", "web"]
            # The command line is the overview's own section.
            assert buffer.get_mark("h:command-line") is not None

            # A link to another part opens it at that heading.
            guide.part_buttons["desktop"].set_active(True)
            assert "../USER_GUIDE.md" in guide.link_targets()
            target = guide.follow("../USER_GUIDE.md#reimbursable-expenses")
            assert (target.part, target.anchor) == ("overview", "reimbursable-expenses")
            assert guide.part == "overview" and guide.part_buttons["overview"].get_active()
            assert buffer.get_mark("h:reimbursable-expenses") is not None
            guide.follow("guide/web.md#categorization-rules")
            assert guide.part == "web"
        finally:
            guide.destroy()

    def test_a_help_topic_opens_the_desktop_guide_at_its_heading(self, app):
        from breadsched.gui.user_guide import UserGuideWindow

        guide = app.show_guide("csv-import")
        try:
            assert isinstance(guide, UserGuideWindow)
            assert guide.part == "desktop"
            assert guide.text_view.get_buffer().get_mark("h:import-a-csv-statement") is not None
            assert app.show_guide("payroll") is guide
            assert [w for w in app.get_windows() if isinstance(w, UserGuideWindow)] == [guide]
        finally:
            guide.destroy()

    def test_workflow_dialogs_have_a_help_button_for_their_topic(self, app, window, populated_book):
        from breadsched.gui.dialogs.csv_import_dialog import CsvImportDialog
        from breadsched.gui.dialogs.rules_dialog import RulesDialog
        from breadsched.gui.gi_setup import Gtk
        from breadsched.gui.user_guide import UserGuideWindow

        app.open_book(populated_book)
        for make, heading in (
            (CsvImportDialog, "h:import-a-csv-statement"),
            (RulesDialog, "h:categorization-rules"),
        ):
            dialog = make(window, app.db)
            try:
                buttons = [
                    widget
                    for widget in _descendants(dialog)
                    if isinstance(widget, Gtk.Button) and widget.get_label() == "Help"
                ]
                assert len(buttons) == 1, make.__name__
                buttons[0].emit("clicked")
                guides = [w for w in app.get_windows() if isinstance(w, UserGuideWindow)]
                assert len(guides) == 1 and guides[0].part == "desktop"
                assert guides[0].text_view.get_buffer().get_mark(heading) is not None
                # Above the dialog, and outside any modal grab it holds (#314).
                assert guides[0].get_transient_for() is dialog
                assert guides[0].get_group() is not dialog.get_group()
            finally:
                dialog.destroy()
        for guide in [w for w in app.get_windows() if isinstance(w, UserGuideWindow)]:
            guide.destroy()

    def test_help_from_a_dialog_opens_a_usable_guide_at_its_topic(
        self, app, window, populated_book
    ):
        # #314: a guide opened from a modal dialog shared its grab, so no control
        # in it took input; it also opened at the part's beginning, not the topic.
        # Dialogs are no longer modal, but confirmations are, and the guide keeps a
        # window group of its own; it opens scrolled to the topic.
        from breadsched.gui.dialogs.import_dialog import ImportDialog
        from breadsched.gui.gi_setup import Gtk
        from breadsched.gui.user_guide import UserGuideWindow

        app.open_book(populated_book)
        window.present()
        dialog = ImportDialog(window, app.db)
        dialog.present()
        guide = None
        try:
            assert _spin(dialog.get_mapped)
            [button] = [
                widget
                for widget in _descendants(dialog)
                if isinstance(widget, Gtk.Button) and widget.get_label() == "Help"
            ]
            button.emit("clicked")
            [guide] = [w for w in app.get_windows() if isinstance(w, UserGuideWindow)]
            # Its own window group: the dialog's modal grab cannot hold it.
            assert guide.get_group() is not dialog.get_group()
            assert guide.get_group() is not window.get_group()
            # Stacked over the dialog that asked for it.
            assert guide.get_transient_for() is dialog
            buffer = guide.text_view.get_buffer()
            mark = buffer.get_mark("h:import-files")
            assert mark is not None

            def shows_topic() -> bool:
                if not guide.get_mapped():
                    return False
                where = guide.text_view.get_iter_location(buffer.get_iter_at_mark(mark))
                seen = guide.text_view.get_visible_rect()
                return seen.y <= where.y < seen.y + seen.height and seen.y > 0

            assert _spin(shows_topic), "the guide did not scroll to the import heading"
            # A second topic, with the guide already open, scrolls there too.
            guide.show_part("desktop", "categorization-rules")
            rules = buffer.get_mark("h:categorization-rules")

            def shows_rules() -> bool:
                where = guide.text_view.get_iter_location(buffer.get_iter_at_mark(rules))
                seen = guide.text_view.get_visible_rect()
                return seen.y <= where.y < seen.y + seen.height

            assert _spin(shows_rules)
        finally:
            dialog.destroy()
            if guide is not None:
                guide.destroy()

    def test_there_is_a_separate_icon_toolbar(self, window):
        children = []
        child = window.toolbar.get_first_child()
        while child is not None:
            children.append(child)
            child = child.get_next_sibling()
        assert len(children) >= 6

    def test_dashboard_plan_and_projection_print_their_applied_state(
        self, app, window, populated_book, monkeypatch
    ):
        from breadsched.gui import printing

        opened = []
        printed = []
        monkeypatch.setattr(printing, "open_print_preview", opened.append)
        monkeypatch.setattr(
            printing, "print_report", lambda parent, document, **_kw: printed.append(document)
        )
        app.open_book(populated_book)

        for key, heading in (
            ("dashboard", "Dashboard"),
            ("plan", "Plan"),
            ("projection", "Projection"),
        ):
            window.show_category(key)
            assert window.print_action.get_enabled() is True
            assert window.print_browser_action.get_enabled() is True
            window.print_action.activate(None)
            # Print goes through GTK printing with the view's report layout ...
            assert printed[-1].title == heading
            # ... and the browser route (macOS's menu item) renders the same layout.
            window.print_browser_action.activate(None)
            assert f"<h1>{heading}</h1>" in opened[-1]
            cards = next(b for b in printed[-1].sections[0].blocks if hasattr(b, "items"))
            for card in cards.items:
                assert escape(card.label) in opened[-1] and escape(card.value) in opened[-1]
        assert len(printed) == len(opened) == 3

        window.show_category("accounts")
        assert window.print_action.get_enabled() is False
        assert window.print_browser_action.get_enabled() is False

    def test_every_menu_action_is_registered(self, app):
        """A menu item pointing at a missing action is silently dead on screen."""
        menu = app.get_menubar()
        missing = []

        def walk(model):
            for index in range(model.get_n_items()):
                target = model.get_item_attribute_value(index, "action", None)
                if target is not None:
                    name = target.get_string()
                    if name.startswith("app.") and not app.has_action(name[4:]):
                        missing.append(name)
                for link in ("submenu", "section"):
                    child = model.get_item_link(index, link)
                    if child is not None:
                        walk(child)

        walk(menu)
        assert missing == []

    def test_print_in_browser_is_offered_only_on_macos(self, monkeypatch):
        from breadsched.gui.app import build_menu_model

        def targets(model):
            found = []
            for index in range(model.get_n_items()):
                target = model.get_item_attribute_value(index, "action", None)
                if target is not None:
                    found.append(target.get_string())
                for link in ("submenu", "section"):
                    child = model.get_item_link(index, link)
                    if child is not None:
                        found.extend(targets(child))
            return found

        monkeypatch.setattr("sys.platform", "linux")
        assert "win.print-browser" not in targets(build_menu_model())
        assert "win.print-view" in targets(build_menu_model())
        monkeypatch.setattr("sys.platform", "win32")
        assert "win.print-browser" not in targets(build_menu_model())
        monkeypatch.setattr("sys.platform", "darwin")
        assert "win.print-browser" in targets(build_menu_model())


class TestReplacingABook:
    """Item 1: answering 'replace' in the file chooser must actually replace."""

    def test_an_existing_book_is_cleared_before_recreating(self, app, tmp_path):
        from breadsched.cli.main import main as cli
        from breadsched.gen.db.sqlite import DbSQLite
        from breadsched.gen.lib import Account, AccountType

        path = tmp_path / "book.breadsched"
        cli(["init", str(path)])
        db = DbSQLite()
        db.load(str(path))
        with db.transaction("Add") as txn:
            db.add_account(Account(name="Leftover", atype=AccountType.BANK), txn)
        db.close()

        app._remove_book(path)
        assert not path.exists()

    def test_the_sidecar_files_go_too(self, app, tmp_path):
        """A stale -wal reattaches to the new database and carries old pages in."""
        path = tmp_path / "book.breadsched"
        path.write_text("x")
        for suffix in ("-wal", "-shm", "-journal"):
            (tmp_path / f"book.breadsched{suffix}").write_text("x")

        app._remove_book(path)
        assert list(tmp_path.glob("book.breadsched*")) == []


class TestColumnBehaviour:
    """Item 9 (part): every column resizes and sorts."""

    def _columns(self, view):
        columns = view.column_view.get_columns()
        return [columns.get_item(i) for i in range(columns.get_n_items())]

    def test_register_columns_share_the_width_like_gnucash(self, app, window, populated_book):
        """Dates and amounts keep their width; description and transfer take the rest."""
        app.open_book(populated_book)
        window.show_category("register")
        grid = window._views["register"].grid
        grid.paint(900, 400)
        narrow = dict(grid._widths)
        grid.paint(1400, 400)
        wide = dict(grid._widths)
        assert sum(wide.values()) == pytest.approx(1400, abs=1)
        for column in ("date", "num", "reconcile", "increase", "decrease", "balance"):
            assert wide[column] == narrow[column]
        assert wide["description"] > narrow["description"] > 0
        assert wide["description"] > wide["transfer"] > 0

    def test_account_columns_resize_and_sort(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("accounts")
        columns = self._columns(window._views["accounts"])
        assert [column.get_title() for column in columns] == [
            "Account",
            "Type",
            "Description",
            "Balance",
            "Value",
            "Price",
            "Last Quote Update",
        ]
        for column in columns:
            assert column.get_resizable() is True
            assert column.get_sorter() is not None
        # #406: only Description takes spare width, so narrowing Account widens it.
        assert [column.get_title() for column in columns if column.get_expand()] == ["Description"]

    def test_scheduled_names_sort_after_sorting_another_column(self, app, window, tmp_path):
        """#427: the Name heading sorts, even after sorting by Frequency."""
        from breadsched.gen.sample_book import create_sample_book
        from breadsched.gui.views._base import unwrap

        path = tmp_path / "sample.breadsched"
        create_sample_book(path, as_of=date.today())
        app.open_book(str(path))
        window.show_category("scheduled")
        view = window._views["scheduled"]
        table = view.definitions_view
        columns = {
            table.get_columns().get_item(i).get_title(): table.get_columns().get_item(i)
            for i in range(table.get_columns().get_n_items())
        }

        def names() -> list[str]:
            model = table.get_model()
            rows = [model.get_item(i) for i in range(model.get_n_items())]
            return [unwrap(row).name for row in rows if row.get_depth() == 0]

        assert len(names()) >= 3
        table.sort_by_column(columns["Frequency"], Gtk.SortType.ASCENDING)
        table.sort_by_column(columns["Name"], Gtk.SortType.ASCENDING)
        assert names() == sorted(names(), key=str.casefold)
        table.sort_by_column(columns["Name"], Gtk.SortType.DESCENDING)
        assert names() == sorted(names(), key=str.casefold, reverse=True)

    def test_every_table_column_in_every_view_sorts(self, app, window, populated_book):
        """Every column's heading sorts, however the view built the column (#427)."""
        app.open_book(populated_book)
        unsorted = []
        for key, _label, _icon in CATEGORIES:
            window.show_category(key)
            view = window._views[key]
            for table in _descendants(view):
                if not isinstance(table, Gtk.ColumnView):
                    continue
                columns = table.get_columns()
                for index in range(columns.get_n_items()):
                    column = columns.get_item(index)
                    if column.get_sorter() is None:
                        unsorted.append((key, column.get_title()))
        assert unsorted == []

    def test_columns_reorder_and_resize_and_are_remembered(self, app, window, populated_book):
        """#406: columns move (by dragging or the column menu) and keep their widths."""
        from breadsched.gui.views._base import column, column_menu

        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        settings = app.view_settings
        section = "columns:accounts"

        def titles(column_view):
            columns = column_view.get_columns()
            return [columns.get_item(i).get_title() for i in range(columns.get_n_items())]

        balance = next(c for c in self._columns(view) if c.get_title() == "Balance")
        assert view.column_view.get_reorderable() is True
        # Dragging Balance's heading next to Account.
        view.column_view.insert_column(1, balance)
        assert titles(view.column_view)[:3] == ["Account", "Balance", "Type"]
        assert settings.get_list(section, "order")[:3] == ["Account", "Balance", "Type"]
        balance.set_fixed_width(130)
        assert settings.get_int(section, "width:Balance") == 130
        # Account, which holds the tree's expander, stays first.
        view.column_view.insert_column(2, self._columns(view)[0])
        assert titles(view.column_view)[0] == "Account"

        # The column menu moves a column too.
        chooser = view.table.chooser
        chooser.get_popover().emit("show")
        box = chooser.get_popover().get_child()
        lines = [
            line for line in _descendants(box) if isinstance(line, Gtk.Box) and line is not box
        ]
        type_line = next(
            line
            for line in lines
            if isinstance(line.get_first_child(), Gtk.CheckButton)
            and line.get_first_child().get_label() == "Type"
        )
        later = [w for w in _descendants(type_line) if isinstance(w, Gtk.Button)][-1]
        later.emit("clicked")
        assert titles(view.column_view)[:4] == ["Account", "Balance", "Description", "Type"]

        # The next time the table is built, it comes back as left.
        rebuilt = Gtk.ColumnView()
        for title in ("Account", "Type", "Description", "Balance"):
            rebuilt.append_column(column(title, str, expand=title == "Description"))
        column_menu("accounts", rebuilt, settings)
        assert titles(rebuilt) == ["Account", "Balance", "Description", "Type"]
        restored = next(
            rebuilt.get_columns().get_item(i)
            for i in range(4)
            if rebuilt.get_columns().get_item(i).get_title() == "Balance"
        )
        assert restored.get_fixed_width() == 130

    def test_account_balance_value_and_price_columns(self, app, window, populated_book):
        """#407: what an account holds, its reporting-currency value, and its price."""
        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        line = next(iter(view._lines.values()))
        account = line.record.account
        assert view._format_value(account) == line.balance.format(parens_negative=True)
        assert view._format_balance(account).startswith(
            line.book_balance.format(places=line.book_balance_places, parens_negative=True)
        )
        assert view._format_price(account) == ""

    def test_quote_evidence_shows_date_and_source_without_age(self, app, window, populated_book):
        """Issue #151: the quote date is enough; no "N days old"."""
        from breadsched.gen.lib import (
            Account,
            AccountType,
            Commodity,
            CommodityPrice,
            Money,
            Split,
            Transaction,
        )

        app.open_book(populated_book)
        db = app.db
        usd = db.get_commodity_by_mnemonic("USD")
        euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
        # In the tree, where the Accounts view shows it.
        root = db.root_account().handle
        cash = Account(name="Euro cash", atype=AccountType.BANK, commodity=euro.handle, parent=root)
        opening = next(a for a in db.iter_accounts() if a.atype is AccountType.EQUITY)
        entry = Transaction(post_date=date(2026, 1, 2), description="Euro opening")
        entry.currency = euro.handle
        entry.splits = [Split(cash.handle, Money(10)), Split(opening.handle, Money(-10))]
        with db.transaction("Euro cash") as txn:
            db.add_commodity(euro, txn)
            db.add_account(cash, txn)
            db.add_transaction(entry, txn)
            db.add_price(
                CommodityPrice(
                    commodity=euro.handle,
                    currency=usd.handle,
                    quote_date=date(2026, 1, 3),
                    value=Money("1.10"),
                    source="bank",
                ),
                txn,
            )
        window.show_category("accounts")
        assert window.wait_for_background()
        evidence = window._views["accounts"]._quote_evidence(db.get_account(cash.handle))
        assert evidence == "2026-01-03 · bank"

        # A security quoted only in euros names both quotes it was valued with.
        fund = Commodity(namespace="FUND", mnemonic="EUFND", fullname="Euro fund")
        holding = Account(
            name="Euro fund", atype=AccountType.INVESTMENT, commodity=fund.handle, parent=root
        )
        dollars = next(
            item
            for item in db.iter_accounts()
            if item.atype is AccountType.BANK and item.commodity == usd.handle
        )
        purchase = Transaction(post_date=date(2026, 1, 2), description="Fund purchase")
        purchase.currency = usd.handle
        purchase.splits = [
            Split(holding.handle, Money(100), quantity=Money(2)),
            Split(dollars.handle, Money(-100)),
        ]
        with db.transaction("Euro fund") as txn:
            db.add_commodity(fund, txn)
            db.add_account(holding, txn)
            db.add_transaction(purchase, txn)
            db.add_price(
                CommodityPrice(
                    commodity=fund.handle,
                    currency=euro.handle,
                    quote_date=date(2026, 1, 4),
                    value=Money(60),
                    source="ofx",
                ),
                txn,
            )
        view = window._views["accounts"]
        expected = "2026-01-04 · ofx; EUR→USD 2026-01-03 · bank"
        # Shown again, it redraws from a background read after the change (#389).
        window.show_category("accounts")
        assert _spin(lambda: view._quote_evidence(db.get_account(holding.handle)) == expected)

    def test_amounts_sort_as_numbers_not_text(self):
        from breadsched.gui.views._base import _numeric

        assert _numeric("1,000.00") > _numeric("900.00")
        assert _numeric("(50.00)") < _numeric("0.00")


class TestProjectionRobustness:
    """Item 3: a failed projection must say so, not draw 'nothing to plot'."""

    def test_a_long_projection_is_allowed(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)
        view.years_spin.set_value(100)
        view.apply_button.emit("clicked")
        assert view.wait_for_background()
        assert view.years_spin.get_value() == 100
        assert len(view.chart.series[0].values) == 1200

    def test_a_failure_is_reported_rather_than_left_blank(
        self, app, window, populated_book, monkeypatch
    ):
        from breadsched.gen.engine import projection as engine

        app.open_book(populated_book)
        window.show_category("projection")
        view = _projection(window)

        def explode(*args, **kwargs):
            raise RuntimeError("simulated projection failure")

        monkeypatch.setattr(engine, "project", explode)
        view.recompute()
        assert view.wait_for_background()
        assert "could not be calculated" in view.warning_label.get_text()
        assert "simulated projection failure" in view.warning_label.get_text()


class TestScheduledDetail:
    """Item 4: schedules must show their splits and categories."""

    def test_the_splits_column_names_the_accounts(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        sched = next(iter(app.db.iter_scheduled()))
        summary = view._splits_summary(sched)
        for split in sched.splits:
            assert app.db.full_name(split.account) in summary
        # Each amount beside its account.
        assert "1,800.00" in summary

    def test_the_legs_beneath_a_schedule_are_its_next_occurrence(self, app, window, populated_book):
        """A change in force by the next date shows in the amount and in every leg
        beneath it, not the template's figures."""
        from datetime import timedelta

        from breadsched.gen.lib import ScheduledVersion

        app.open_book(populated_book)
        rent = app.db.get_account_by_name("Expenses:Rent")
        bank = app.db.get_account_by_name("Assets:Checking Account")
        assert rent is not None and bank is not None
        start = date.today() + timedelta(days=10)
        lease = ScheduledTransaction(
            name="Lease with a raise",
            recurrence=Recurrence(PeriodType.MONTH, start=start),
            splits=[ScheduledSplit(rent.handle, Money("1800")),
                    ScheduledSplit(bank.handle, Money("-1800"))],
            versions=[ScheduledVersion(
                "from",
                [ScheduledSplit(rent.handle, Money("2000")),
                 ScheduledSplit(bank.handle, Money("-2000"))],
                start=start,
            )],
        )  # fmt: skip
        with app.db.transaction("Lease") as txn:
            app.db.add_scheduled(lease, txn)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        view.refresh()
        assert view._amount_of(lease) == "2,000.00"
        store = view._split_children(lease)
        legs = [store.get_item(i).payload.amount_text() for i in range(store.get_n_items())]
        assert legs == ["2,000.00", "(2,000.00)"]
        assert "1,800.00" not in view._splits_summary(lease)

    def test_the_lists_offer_the_dashboards_columns_and_when_each_was_last_paid(
        self, app, window, populated_book
    ):
        """The Scheduled lists offer every column Pending bills shows (Due in, Monthly,
        In the jar, Annual) and more (Last paid, the accounts...), hidden until
        chosen in each list's column menu; the default columns are as before."""
        from datetime import timedelta

        from breadsched.gen.engine import schedule as schedule_engine
        from breadsched.gui.widgets.date_entry import shown_date

        app.open_book(populated_book)
        rent = app.db.get_account_by_name("Expenses:Rent")
        bank = app.db.get_account_by_name("Assets:Checking Account")
        start = date.today() - timedelta(days=40)
        water = ScheduledTransaction(
            name="Water bill",
            recurrence=Recurrence(PeriodType.MONTH, start=start),
            splits=[ScheduledSplit(rent.handle, Money("60")),
                    ScheduledSplit(bank.handle, Money("-60"))],
        )  # fmt: skip
        water.auto_create = True
        with app.db.transaction("Water") as txn:
            app.db.add_scheduled(water, txn)
        schedule_engine.post_due(app.db, as_of=start)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        view.refresh()

        def columns(table):
            found = table.get_columns()
            return [found.get_item(i) for i in range(found.get_n_items())]

        shown = [c.get_title() for c in columns(view.definitions_view) if c.get_visible()]
        assert shown == [
            "Name",
            "Kind",
            "Frequency",
            "Next",
            "Amount",
            "Planning purpose",
            "Automatic",
            "Enabled",
        ]
        shown = [c.get_title() for c in columns(view.upcoming_view) if c.get_visible()]
        assert shown == ["Due", "Schedule", "Kind", "Frequency", "Amount"]
        for table in (view.upcoming_view, view.definitions_view, view.estimates_view):
            hidden = {c.get_title() for c in columns(table) if not c.get_visible()}
            assert {"Due in", "Monthly", "In the jar", "Annual", "Last paid"} <= hidden
        # Worded as the Dashboard words them, in the desktop's own date format.
        cells = view._definition_cells(app.db.get_scheduled(water.handle))
        assert cells["last_paid"].text == shown_date(start)
        assert cells["last_amount"].text == "60.00"
        assert cells["paid_from"].text == "Assets:Checking Account"
        # The column menu shows a column hidden at first, and remembers it.
        [last_paid] = [c for c in columns(view.definitions_view) if c.get_title() == "Last paid"]
        section = next(
            widget
            for widget in _descendants(view)
            if getattr(widget, "chooser", None) is not None
            and widget.chooser.column_view is view.definitions_view
        )
        section.chooser.get_popover().emit("show")
        [check] = [
            widget
            for widget in _descendants(section.chooser.get_popover())
            if isinstance(widget, Gtk.CheckButton) and widget.get_label() == "Last paid"
        ]
        check.set_active(True)
        assert last_paid.get_visible() is True
        settings = app.view_settings
        assert "Last paid" in settings.get_list("columns:scheduled-commitments", "shown")
        check.set_active(False)

    def test_a_schedule_without_splits_says_so(self, app, window, populated_book):
        from breadsched.gen.lib import ScheduledTransaction

        app.open_book(populated_book)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        assert view._splits_summary(ScheduledTransaction(name="empty")) == "(no splits)"


class TestScheduledKeepsTheSelection:
    """Editing a schedule leaves it selected, not the list's first row."""

    @pytest.fixture
    def view(self, app, window, tmp_path):
        from breadsched.gen.sample_book import create_sample_book

        path = tmp_path / "sample.breadsched"
        create_sample_book(path, as_of=date.today())
        app.open_book(str(path))
        window.show_category("scheduled")
        return window._views["scheduled"]

    @staticmethod
    def _select(table, name: str) -> int:
        from breadsched.gui.views._base import unwrap

        selection = table.get_model()
        for index in range(selection.get_n_items()):
            row = selection.get_item(index)
            if row.get_depth() == 0 and unwrap(row).name == name:
                selection.set_selected(index)
                return index
        raise AssertionError(name)

    @staticmethod
    def _selected_name(view) -> str:
        return view._selected_item().name

    def test_closing_the_editor_keeps_the_edited_schedule_selected(self, view):
        from breadsched.gui.views._base import unwrap

        table = view.definitions_view
        selection = table.get_model()
        rows = [selection.get_item(i) for i in range(selection.get_n_items())]
        last = [unwrap(row).name for row in rows if row.get_depth() == 0][-1]
        assert self._select(table, last) > 0
        view._on_edit_clicked(None)
        dialogs = [w for w in Gtk.Window.list_toplevels() if type(w).__name__ == "ScheduleDialog"]
        assert dialogs
        dialogs[-1].close()
        assert _spin(lambda: not dialogs[-1].get_visible(), 2)
        assert self._selected_name(view) == last
        assert view._active_selection is table.get_model()

    def test_one_row_is_selected_across_both_tables(self, view):
        """The commands act on the row that shows as selected, whichever table."""
        commitments, estimates = view.definitions_view.get_model(), view.estimates_view.get_model()
        # Newer GTK (4.20, say) keeps a row selected unless the selection can be
        # unselected; GTK 4.14 clears it either way.
        assert commitments.get_can_unselect() and estimates.get_can_unselect()
        assert commitments.get_selected() == 0
        assert estimates.get_selected() == Gtk.INVALID_LIST_POSITION
        self._select(view.estimates_view, "Sample groceries plan")
        assert commitments.get_selected() == Gtk.INVALID_LIST_POSITION
        assert self._selected_name(view) == "Sample groceries plan"
        self._select(view.definitions_view, "Sample rent")
        assert estimates.get_selected() == Gtk.INVALID_LIST_POSITION
        assert self._selected_name(view) == "Sample rent"

    def test_a_table_too_old_to_scroll_to_a_row_still_selects_it(self, view, monkeypatch):
        """ColumnView.scroll_to is GTK 4.12 and later; before it, selecting a
        schedule selects it without scrolling."""
        from breadsched.gui.views import _base, scheduled

        assert _base.scroll_to_row(object(), 0) is False
        monkeypatch.setattr(scheduled, "scroll_to_row", lambda *_args: False)
        index = self._select(view.estimates_view, "Sample groceries plan")
        handle = view._selected_item().handle
        self._select(view.definitions_view, "Sample rent")
        view.select_schedule(handle)
        assert view.estimates_view.get_model().get_selected() == index
        assert self._selected_name(view) == "Sample groceries plan"

    def test_any_refresh_keeps_an_estimate_selected(self, view):
        table = view.estimates_view
        self._select(table, "Sample groceries plan")
        view.refresh()
        assert self._selected_name(view) == "Sample groceries plan"
        assert view._active_selection is table.get_model()
        assert view.manager.lookup_action("scheduled-edit").get_enabled()


def _schedule_lines(
    dialog, amount, category="Expenses:Rent", funding="Assets:Checking Account"
) -> None:
    """Type a two-split schedule on the schedule editor's split grid: the amount on
    the category, the account paying it on the line holding the rest."""
    dialog.splits_panel.type_line(0, account=category, increase=amount)
    dialog.splits_panel.type_line(1, account=funding)
    dialog._validate()


class TestScheduleEntry:
    """Item 6: scheduled transactions must be enterable."""

    @pytest.fixture
    def dialog(self, app, window, populated_book):
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        return ScheduleDialog(window, app.db)

    def test_it_refuses_an_incomplete_form(self, dialog):
        assert dialog.save_button.get_sensitive() is False

    def test_it_accepts_a_complete_one(self, dialog):
        dialog.name_entry.set_text("Council tax")
        _schedule_lines(dialog, "180.00")
        assert dialog.save_button.get_sensitive() is True

    def test_saving_creates_a_two_split_schedule(self, dialog, app):
        before = len(list(app.db.iter_scheduled()))
        dialog.name_entry.set_text("Council tax")
        _schedule_lines(dialog, "180.00")
        dialog._on_save(None)
        schedules = list(app.db.iter_scheduled())
        assert len(schedules) == before + 1
        created = next(s for s in schedules if s.name == "Council tax")
        assert len(created.splits) == 2
        assert created.instantiate(date(2026, 6, 1)).is_balanced()

    def test_the_editor_opens_on_its_basics_with_the_rest_a_tab_away(self, dialog):
        """#383: future changes and defaults are on their own pages."""
        from breadsched.gui.dialogs.schedule_dialog import FUTURE_CHANGES
        from breadsched.gui.widgets.transaction_editor import MORE

        pages = dialog.pages
        titles = [pages.get_tab_label(pages.get_nth_page(i)).get_label() for i in range(4)]
        # Its tags and documents, and its splits, are the transaction editor's.
        assert titles == ["Basics", MORE, FUTURE_CHANGES, "Advanced"]
        assert dialog.splits_panel.get_parent() is dialog.get_child()
        assert pages.get_current_page() == 0
        basics = pages.get_nth_page(0)
        assert dialog.name_entry.get_parent() is basics
        assert dialog.frequency.get_parent() is basics
        assert dialog.growth_policy.get_parent() is pages.get_nth_page(3)
        assert dialog.skipped_editor.get_parent() is pages.get_nth_page(2)
        # The tab says how many future changes there are.
        dialog.versions_editor.set_versions(
            [
                ScheduledVersion("from", [], start=date(2027, 1, 1)),
                ScheduledVersion("month", [], month=12),
            ]
        )
        dialog._validate()
        assert pages.tab_label(FUTURE_CHANGES) == f"{FUTURE_CHANGES} (2)"

    def test_investment_activity_shows_only_for_an_investment_account(self, dialog, app):
        """Planning detail on the split grid, as in the transaction editor."""
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        _add_brokerage(app.db)
        dialog = ScheduleDialog(dialog.get_transient_for(), app.db)
        sheet = dialog.sheet
        dialog.splits_panel.type_line(0, account="Assets:Checking Account")
        dialog.detail_toggle.set_active(True)
        assert "purpose" in sheet.editable_columns(0)
        assert "activity" not in sheet.editable_columns(0)
        dialog.splits_panel.type_line(0, account="Test Brokerage")
        assert "activity" in sheet.editable_columns(0)
        dialog.destroy()

    def test_enter_and_remind_in_advance_days_are_saved(self, dialog):
        # #352: GnuCash's create- and remind-in-advance days.
        dialog.name_entry.set_text("Council tax")
        _schedule_lines(dialog, "180.00")
        dialog.advance_spin.set_value(3)
        dialog.remind_spin.set_value(10)
        built = dialog.build()
        assert (built.advance_days, built.remind_days) == (3, 10)

    def test_an_estimate_is_never_posted(self, dialog):
        dialog.name_entry.set_text("Groceries")
        _schedule_lines(dialog, "600.00")
        dialog.kind.set_selected(1)
        built = dialog.build()
        assert built.placeholder is True
        assert built.postable is False

    def test_a_commitment_is_postable(self, dialog):
        dialog.name_entry.set_text("Rent")
        _schedule_lines(dialog, "1800.00")
        dialog.kind.set_selected(0)
        assert dialog.build().postable is True

    def test_fortnightly_is_offered_and_works(self, dialog):
        dialog.name_entry.set_text("Pay")
        _schedule_lines(dialog, "1500.00")
        dialog.frequency.set_value(PeriodType.WEEK, 2)
        dialog.start_entry.set_text("2026-01-02")
        built = dialog.build()
        assert built.recurrence.occurrences(date(2026, 2, 1))[:3] == [
            date(2026, 1, 2),
            date(2026, 1, 16),
            date(2026, 1, 30),
        ]

    def test_any_interval_is_offered_with_a_calculated_amount(self, dialog):
        """#370: every N days, weeks, months, or years; amounts may be arithmetic."""
        from breadsched.presentation import FREQUENCY_UNITS

        dialog.name_entry.set_text("Water")
        _schedule_lines(dialog, "76.84*1.06")
        dialog.start_entry.set_text("2026-01-06")
        dialog.frequency.unit.set_selected(
            [key for key, _label, _period in FREQUENCY_UNITS].index("weeks")
        )
        dialog.frequency.every.set_value(4)
        built = dialog.build()
        assert built.amount() == Money("81.45")
        assert (built.recurrence.period, built.recurrence.interval) == (PeriodType.WEEK, 4)
        assert built.recurrence.occurrences(date(2026, 3, 3)) == [
            date(2026, 1, 6),
            date(2026, 2, 3),
            date(2026, 3, 3),
        ]
        # Twice a month and once take no number, so it is hidden.
        dialog.frequency.unit.set_selected(
            [key for key, _label, _period in FREQUENCY_UNITS].index("once")
        )
        assert dialog.frequency.every.get_visible() is False

    def test_an_imported_four_weekly_rule_is_an_ordinary_editable_choice(
        self, app, window, populated_book
    ):
        """#370: no more "(imported rule)": every 4 weeks shows, and saves, as such."""
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        db = app.db
        rent = db.get_account_by_name("Expenses:Rent")
        checking = db.get_account_by_name("Assets:Checking Account")
        imported = ScheduledTransaction(
            name="Four-weekly",
            recurrence=Recurrence(PeriodType.WEEK, interval=4, start=date(2026, 1, 6)),
            splits=[
                ScheduledSplit(rent.handle, Money("40")),
                ScheduledSplit(checking.handle, Money("-40")),
            ],
        )
        with db.transaction("Import") as txn:
            db.add_scheduled(imported, txn)
        dialog = ScheduleDialog(window, db, source=db.get_scheduled(imported.handle))
        try:
            assert dialog.frequency.unit_key() == "weeks"
            assert dialog.frequency.every.get_value() == 4
            model = dialog.frequency.unit.get_model()
            labels = [model.get_string(i) for i in range(model.get_n_items())]
            assert not any("imported rule" in label for label in labels)
            dialog.frequency.every.set_value(6)
            dialog.splits_panel.type_line(0, increase="40+2.5")
            dialog.splits_panel.type_line(1, decrease="42.50")
            dialog._on_save(None)
            saved = db.get_scheduled(imported.handle)
            assert (saved.recurrence.period, saved.recurrence.interval) == (PeriodType.WEEK, 6)
            assert saved.amount() == Money("42.50")
        finally:
            dialog.destroy()

    def test_schedule_can_end_on_a_date(self, dialog):
        dialog.name_entry.set_text("Temporary rent")
        _schedule_lines(dialog, "1800.00")
        dialog.start_entry.set_text("2026-01-01")
        dialog.ends.set_selected(1)
        dialog.end_entry.set_text("2026-03-31")
        built = dialog.build()
        assert built.recurrence.end == date(2026, 3, 31)
        assert built.recurrence.count is None

    def test_schedule_can_end_after_occurrences(self, dialog):
        dialog.name_entry.set_text("Six payments")
        _schedule_lines(dialog, "1800.00")
        dialog.start_entry.set_text("2026-01-01")
        dialog.ends.set_selected(2)
        dialog.count_entry.set_text("6")
        built = dialog.build()
        assert built.recurrence.count == 6
        assert built.recurrence.end is None

    def test_existing_simple_schedule_can_be_edited_in_place(self, app, window, populated_book):
        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        assert bank is not None and rent is not None
        source = ScheduledTransaction(
            name="Rent plan",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(rent.handle, Money("1800.00")),
                ScheduledSplit(bank.handle, Money("-1800.00")),
            ],
            growth_policy="income",
        )
        with app.db.transaction("add editable schedule") as txn:
            app.db.add_scheduled(source, txn)
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        dialog = ScheduleDialog(window, app.db, source=source)
        assert dialog.growth_policy.get_selected() == 2
        dialog.name_entry.set_text("Rent revised")
        dialog.splits_panel.type_line(0, increase="1850.00")
        dialog.splits_panel.type_line(1, decrease="1850.00")
        dialog.growth_policy.set_selected(1)
        dialog._on_save(None)
        edited = app.db.get_scheduled(source.handle)
        assert edited is not None
        assert edited.name == "Rent revised"
        assert edited.amount() == Money("1850.00")
        assert edited.growth_policy.value == "none"
        same_handle = [item for item in app.db.iter_scheduled() if item.handle == source.handle]
        assert len(same_handle) == 1

    def test_upcoming_follows_every_future_change(self, app, window, populated_book):
        """The editor's Upcoming list began at the schedule's first date and knew only
        the schedule-wide future amounts, so a per-leg change never showed."""
        from breadsched.gen.lib.recurrence import add_months
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        assert bank is not None and rent is not None
        this_month = date.today().replace(day=1)
        change = add_months(this_month, 2)
        source = ScheduledTransaction(
            name="Long-running rent",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2019, 1, 1)),
            splits=[
                ScheduledSplit(rent.handle, Money("1800.00")),
                ScheduledSplit(bank.handle, Money("-1800.00")),
            ],
        )
        source.versions = [
            ScheduledVersion(
                "from",
                [
                    ScheduledSplit(rent.handle, Money("1900.00")),
                    ScheduledSplit(bank.handle, Money("-1900.00")),
                ],
                start=change,
            )
        ]
        source.last_posted = add_months(this_month, -1)
        with app.db.transaction("add long-running schedule") as txn:
            app.db.add_scheduled(source, txn)

        dialog = ScheduleDialog(window, app.db, source=source)
        dialog._validate()
        lines = dialog.preview.get_text().splitlines()
        assert lines[0] == "Upcoming:"
        # It starts after the last occurrence posted, not in 2019.
        assert lines[1].startswith(this_month.isoformat())
        assert f"{change.isoformat()}   {Money('1900.00').format()}   Changed version" in lines
        dialog.destroy()

    def test_versions_are_typed_as_the_registers_splits(self, app, window, populated_book):
        """One editor for every change: a version from a date starts as the legs
        then in force, one on a single date as that occurrence's amounts, and a
        month's as every leg base * 1.0. A leg is added by typing on the grid."""
        from breadsched.gen.lib import VersionKind
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        assert bank is not None and rent is not None
        source = ScheduledTransaction(
            name="Rent with versions",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(rent.handle, Money("1800.00")),
                ScheduledSplit(bank.handle, Money("-1800.00")),
            ],
        )
        with app.db.transaction("add schedule") as txn:
            app.db.add_scheduled(source, txn)
        dialog = ScheduleDialog(window, app.db, source=source)
        editor = dialog.versions_editor

        editor.kind.set_selected(0)  # From a date on
        editor.when_entry.set_text("2027-01-01")
        dated = editor.add_version()
        assert dated is not None and dated.kind is VersionKind.FROM
        assert [(leg.account, leg.amount) for leg in dated.splits] == [
            (rent.handle, Money("1800.00")),
            (bank.handle, Money("-1800.00")),
        ]
        # Raise the rent and add a fee leg, typed as a register's splits.
        editor.panel.type_line(0, increase="1900")
        editor.panel.type_line(1, decrease="1950")
        editor.panel.type_line(2, account="Expenses:Rent", increase="50")
        editor.when_entry.set_text("")
        editor.kind.set_selected(2)  # Every year in a month
        editor.month.set_selected(11)
        december = editor.add_version()
        assert december is not None
        assert [(leg.formula, leg.direction) for leg in december.splits] == [
            ("base * 1.0", 1),
            ("base * 1.0", -1),
        ]
        editor.kind.set_selected(1)  # On one date only
        editor.when_entry.set_text("2027-03-01")
        once = editor.add_version()
        assert once is not None
        assert [leg.amount for leg in once.splits] == [
            Money("1900.00"),
            Money("-1950.00"),
            Money("50.00"),
        ]
        assert dialog.pages.tab_label("Future changes") == "Future changes (3)"

        dialog._on_save(None)
        saved = app.db.get_scheduled(source.handle)
        assert [version.label() for version in saved.versions] == [
            "from 2027-01-01",
            "every December",
            "on 2027-03-01 only",
        ]
        assert [leg.value for leg in saved.legs_at(date(2027, 2, 1))] == [
            Money("1900.00"),
            Money("-1950.00"),
            Money("50.00"),
        ]
        assert [leg.value for leg in saved.legs_at(date(2026, 6, 1))] == [
            Money("1800.00"),
            Money("-1800.00"),
        ]

    def _entered_bill(self, app, populated_book, *, versions=(), skipped=()):
        """$100 on the 8th of each month from January 2026, entered through
        December 8th 2026 (so January 8th 2027 is next)."""
        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        assert bank is not None and rent is not None
        source = ScheduledTransaction(
            name="Bill on the 8th",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 8)),
            splits=[
                ScheduledSplit(rent.handle, Money("100.00")),
                ScheduledSplit(bank.handle, Money("-100.00")),
            ],
        )
        source.versions = [version(rent.handle, bank.handle) for version in versions]
        source.skipped = list(skipped)
        source.last_posted = date(2026, 12, 8)
        with app.db.transaction("add schedule") as txn:
            app.db.add_scheduled(source, txn)
        return app.db.get_scheduled(source.handle), rent.handle, bank.handle

    @staticmethod
    def _dated(kind, amount, **when):
        from breadsched.gen.lib import ScheduledVersion

        def make(rent, bank):
            return ScheduledVersion(
                kind,
                [ScheduledSplit(rent, Money(amount)), ScheduledSplit(bank, Money(f"-{amount}"))],
                **when,
            )

        return make

    def test_the_editor_sorts_changes_by_time(self, app, window, populated_book):
        """The main grid shows the version in force for the next occurrence; the
        changes to come are under Future changes (and counted on its tab); the
        template, the version it replaced, a one-off, and a skip already entered
        are folded away under Earlier changes."""
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog
        from breadsched.gui.widgets.date_entry import parse_date_text

        source, rent, _bank = self._entered_bill(
            app,
            populated_book,
            versions=(
                self._dated("from", "110", start=date(2026, 3, 8)),
                self._dated("from", "120", start=date(2026, 6, 8)),
                self._dated("once", "300", start=date(2026, 9, 8)),
                self._dated("once", "400", start=date(2027, 2, 8)),
                self._dated("month", "150", month=12),
            ),
            skipped=(date(2026, 4, 8), date(2027, 3, 8)),
        )
        dialog = ScheduleDialog(window, app.db, source=source)
        assert [split.value.value for split in dialog.sheet.splits(dialog._currency())] == [
            Money("120.00"),
            Money("-120.00"),
        ]
        assert [version.label() for version in dialog.versions_editor.versions] == [
            "every December",
            "on 2027-02-08 only",
        ]
        assert [parse_date_text(text) for text in dialog.skipped_editor.values()] == [
            date(2027, 3, 8)
        ]
        assert dialog.pages.tab_label("Future changes") == "Future changes (3)"
        assert dialog.earlier_expander is not None
        assert not dialog.earlier_expander.get_expanded()
        assert dialog.earlier_expander.get_label() == "Earlier changes (4)"
        assert [version.label() for version in dialog.earlier_editor.versions] == [
            "from 2026-03-08",
            "on 2026-09-08 only",
        ]
        assert [parse_date_text(text) for text in dialog.earlier_skipped_editor.values()] == [
            date(2026, 4, 8)
        ]
        assert [leg.amount for leg in dialog.template_sheet.legs()] == [
            Money("100.00"),
            Money("-100.00"),
        ]

        # Saved untouched, the definition is the same and nothing is asked (a save
        # still stamps the time it was written).
        def definition():
            stored = app.db.get_scheduled(source.handle).serialize()
            stored.pop("change")
            return stored

        before = definition()
        dialog.ask_entered = lambda *_args: pytest.fail("nothing entered changed")
        dialog._on_save(None)
        assert definition() == before

    def test_editing_the_current_transaction_starts_at_the_next_occurrence(
        self, app, window, populated_book
    ):
        """The template was in force for entered occurrences, so a new amount is a
        version from January 8th 2027, and the entered months keep 100."""
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        source, _rent, _bank = self._entered_bill(app, populated_book)
        dialog = ScheduleDialog(window, app.db, source=source)
        assert dialog.earlier_expander.get_label() == "Earlier changes"
        dialog.splits_panel.type_line(0, increase="125")
        dialog.splits_panel.type_line(1, decrease="125")
        dialog.ask_entered = lambda *_args: pytest.fail("nothing entered changed")
        dialog._on_save(None)
        saved = app.db.get_scheduled(source.handle)
        assert [leg.amount for leg in saved.splits] == [Money("100.00"), Money("-100.00")]
        assert [version.label() for version in saved.versions] == ["from 2027-01-08"]
        assert saved.legs_at(date(2026, 12, 8))[0].value == Money("100.00")
        assert saved.legs_at(date(2027, 1, 8))[0].value == Money("125.00")

    def test_changing_an_earlier_change_asks_first(self, app, window, populated_book):
        """A one-off already entered can be moved into the future; the save asks
        first, since the plan's September changes back, and saves only when the
        person agrees."""
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog
        from breadsched.gui.widgets.date_entry import shown_date

        source, _rent, _bank = self._entered_bill(
            app, populated_book, versions=(self._dated("once", "300", start=date(2026, 9, 8)),)
        )
        before = app.db.get_scheduled(source.handle).serialize()
        dialog = ScheduleDialog(window, app.db, source=source)
        earlier = dialog.earlier_editor
        assert [version.label() for version in earlier.versions] == ["on 2026-09-08 only"]
        earlier.redate_entry.set_text(shown_date(date(2027, 4, 8)))
        assert earlier.change_date() is not None
        asked = []
        dialog.ask_entered = lambda detail, proceed: asked.append((detail, proceed))
        dialog._on_save(None)
        [(detail, proceed)] = asked
        assert "already entered" in detail and "2026-09-08" in detail
        assert app.db.get_scheduled(source.handle).serialize() == before
        proceed()
        saved = app.db.get_scheduled(source.handle)
        assert [version.label() for version in saved.versions] == ["on 2027-04-08 only"]

    def test_a_version_dated_on_an_entered_occurrence_is_added_and_asked_about(
        self, app, window, populated_book
    ):
        """Adding a change dated on an entered occurrence is allowed: it rewrites the
        plan's record of that date, which the save asks about first."""
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        source, _rent, _bank = self._entered_bill(app, populated_book)
        dialog = ScheduleDialog(window, app.db, source=source)
        editor = dialog.versions_editor
        editor.kind.set_selected(1)  # On one date only
        editor.when_entry.set_text("2026-12-08")
        assert editor.add_version() is not None
        asked = []
        dialog.ask_entered = lambda detail, proceed: asked.append(detail)
        dialog._on_save(None)
        assert len(asked) == 1
        assert app.db.get_scheduled(source.handle).versions == []

    def test_an_unbalanced_version_is_reported_and_named(self, app, window, populated_book):
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        dialog = ScheduleDialog(window, app.db)
        dialog.name_entry.set_text("Rent")
        dialog.splits_panel.type_line(0, account="Expenses:Rent", increase="100")
        dialog.splits_panel.type_line(1, account="Assets:Checking Account", decrease="100")
        editor = dialog.versions_editor
        editor.when_entry.set_text("2030-01-01")
        assert editor.add_version() is not None
        editor.panel.type_line(0, increase="120")
        assert editor.values() is None
        assert "out of balance" in editor.problem
        assert editor.problem.startswith("From ")
        # Formulas cannot be balanced by typing; the book server checks them.
        editor.panel.type_line(0, increase="base * 1.2")
        editor.panel.type_line(1, decrease="base * 1.2")
        [version] = editor.values()
        assert [(leg.formula, leg.direction) for leg in version.splits] == [
            ("base * 1.2", 1),
            ("base * 1.2", -1),
        ]
        dialog.destroy()

    def _three_leg_version(self, app, window, populated_book):
        """A schedule whose version from 2027 has a fee leg, open in the editor."""
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        fee = app.db.get_account_by_name("Expenses:Groceries")
        source = ScheduledTransaction(
            name="Rent with a fee",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(rent.handle, Money("1800.00")),
                ScheduledSplit(bank.handle, Money("-1800.00")),
            ],
        )
        source.versions = [
            ScheduledVersion(
                "from",
                [
                    ScheduledSplit(rent.handle, Money("1900.00")),
                    ScheduledSplit(fee.handle, Money("50.00")),
                    ScheduledSplit(bank.handle, Money("-1950.00")),
                ],
                start=date(2027, 1, 1),
            ),
            ScheduledVersion.moving("month", source.splits, Money("2000.00"), month=12),
        ]
        with app.db.transaction("add schedule") as txn:
            app.db.add_scheduled(source, txn)
        dialog = ScheduleDialog(window, app.db, source=source)
        return dialog, dialog.versions_editor, (rent, fee, bank)

    def test_clearing_a_legs_cells_never_moves_the_cursor(self, app, window, populated_book):
        """Clearing a leg's account pulled the cursor back to it on every keystroke
        (each change re-read the versions, and an unreadable leg moved the cursor),
        so another leg's amount could not be changed first. Now a leg is left out by
        clearing its cells in any order, and the cursor stays where it is put."""
        dialog, editor, (rent, _fee, bank) = self._three_leg_version(app, window, populated_book)
        sheet, grid = editor.sheet, editor.panel.grid
        try:
            # Clear the fee leg's account first: its amount is still there.
            sheet.move_to(1, "transfer")
            sheet.set_text("")
            assert sheet.settle()
            grid.sync(focus=False)  # every change re-reads the versions
            assert (sheet.cursor, sheet.column) == (1, "transfer")
            assert not dialog.save_button.get_sensitive()
            assert "choose an account" in dialog.status.get_text().lower()
            # Tab and the arrows go where they are asked, not back to the fee leg.
            assert sheet.tab()
            grid.sync(focus=False)
            assert (sheet.cursor, sheet.column) == (1, "increase")
            assert sheet.move(1)
            grid.sync(focus=False)
            assert sheet.cursor == 2
            # Change the balancing leg before finishing with the fee leg.
            sheet.move_to(2, "decrease")
            sheet.set_text("1900.00")
            assert sheet.settle()
            grid.sync(focus=False)
            assert (sheet.cursor, sheet.column) == (2, "decrease")
            # Clearing the fee's amount leaves its line blank, and it is left out.
            sheet.move_to(1, "increase")
            sheet.set_text("")
            assert sheet.settle()
            grid.sync(focus=False)
            assert (sheet.cursor, sheet.column) == (1, "increase")
            assert dialog.save_button.get_sensitive()
            dated = editor.values()[0]
            assert [(leg.account, leg.amount) for leg in dated.splits] == [
                (rent.handle, Money("1900.00")),
                (bank.handle, Money("-1900.00")),
            ]
            dialog._on_save(None)
            saved = app.db.get_scheduled(dialog.source.handle)
            assert [leg.value for leg in saved.legs_at(date(2027, 2, 1))] == [
                Money("1900.00"),
                Money("-1900.00"),
            ]
        finally:
            dialog.destroy()

    def test_an_account_must_exist_but_an_amount_is_shown_on_enter(
        self, app, window, populated_book
    ):
        dialog, editor, _accounts = self._three_leg_version(app, window, populated_book)
        sheet, grid = editor.sheet, editor.panel.grid
        try:
            # An account cell is left only with an account that exists, or none.
            sheet.move_to(1, "transfer")
            sheet.set_text("Nowhere at all")
            assert not sheet.settle()
            assert not sheet.move_to(2, "decrease")
            assert (sheet.cursor, sheet.column) == (1, "transfer")
            assert "No account matches" in sheet.message
            sheet.set_text("Expenses:Groceries")
            assert sheet.settle()
            # An amount that does not read yet is kept as typed; leaving it is
            # never refused.
            sheet.move_to(1, "increase")
            sheet.set_text("50+")
            assert sheet.settle()
            assert sheet.move_to(2, "decrease")
            grid.sync(focus=False)
            assert sheet.cursor == 2
            assert not dialog.save_button.get_sensitive()
            assert "from" in dialog.status.get_text().lower()
            # Another version may be chosen meanwhile; each keeps its lines as typed.
            editor.list.select_row(editor.list.get_row_at_index(1))
            assert editor.selected == 1
            editor.list.select_row(editor.list.get_row_at_index(0))
            assert sheet.lines[1].increase == "50+"
            # Enter shows the version that cannot be read and the line to correct.
            editor.list.select_row(editor.list.get_row_at_index(1))
            assert sheet.enter() is False
            assert editor.selected == 0
            assert (sheet.cursor, sheet.column) == (1, "increase")
            assert "amount" in editor.message.get_text().lower()
            sheet.set_text("50")
            assert sheet.settle()
            grid.sync(focus=False)
            assert dialog.save_button.get_sensitive()
            assert sheet.enter() is True
        finally:
            dialog.destroy()

    def test_historical_estimate_draft_adjusts_all_review_fields(self, app, window, populated_book):
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        assert bank is not None and rent is not None
        source = ScheduledTransaction(
            name="Estimated rent",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(rent.handle, Money("1800")),
                ScheduledSplit(bank.handle, Money("-1800")),
            ],
        )
        source.versions = [
            ScheduledVersion.moving("month", source.splits, Money("1900"), month=1),
        ]
        source.placeholder = True
        source.estimate_evidence = {"history_start": "2025-01-01", "selected_months": 12}

        dialog = ScheduleDialog(window, app.db, source=source, creating=True)
        dialog.detail_toggle.set_active(True)
        dialog.splits_panel.type_line(0, increase="1850", purpose="Debt principal")
        dialog.splits_panel.type_line(1, decrease="1850")
        dialog.frequency.set_value(PeriodType.WEEK, 2)
        dialog.start_entry.set_text("2026-02-06")
        # A month version added in the editor starts as every leg base * 1.0.
        dialog.versions_editor.kind.set_selected(2)
        dialog.versions_editor.month.set_selected(6)
        july = dialog.versions_editor.add_version()
        assert july is not None
        assert [(leg.formula, leg.direction) for leg in july.splits] == [
            ("base * 1.0", 1),
            ("base * 1.0", -1),
        ]
        built = dialog.build()

        assert built.amount() == Money("1850")
        assert built.recurrence.period is PeriodType.WEEK
        assert built.recurrence.interval == 2
        assert built.recurrence.start == date(2026, 2, 6)
        assert built.splits[0].planning_flow is PlanningFlowKind.DEBT_PRINCIPAL
        assert [(item.kind.value, item.month) for item in built.versions] == [
            ("month", 1),
            ("month", 7),
        ]
        # January's version still scales the transaction to 1900; July is the usual.
        assert built.legs_at(date(2027, 1, 1))[0].value == Money("1900")
        assert built.legs_at(date(2026, 7, 3))[0].value == Money("1850")
        assert built.estimate_evidence == source.estimate_evidence

    def test_duplicate_dialog_adds_an_independent_definition(self, app, window, populated_book):
        from breadsched.gen.engine import schedule
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        source = next(iter(app.db.iter_scheduled()))
        draft = schedule.duplicate_definition(source)
        dialog = ScheduleDialog(window, app.db, source=draft, creating=True)
        dialog.name_entry.set_text("Independent copy")
        dialog._on_save(None)

        assert app.db.get_scheduled(source.handle) is not None
        copied = app.db.get_scheduled(draft.handle)
        assert copied is not None
        assert copied.name == "Independent copy"

    def test_the_first_due_date_follows_the_frequency_of_a_transactions_draft(
        self, app, window, populated_book
    ):
        """#517: scheduling a recorded transaction, the first due date is one repeat
        after it, until a date is typed. Editing a schedule never moves its date."""
        from breadsched.gen.engine import schedule
        from breadsched.gen.lib import PeriodType, Transaction
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog
        from breadsched.gui.widgets.date_entry import shown_date

        app.open_book(populated_book)
        db = app.db
        bank = db.get_account_by_name("Assets:Checking Account")
        rent = db.get_account_by_name("Expenses:Rent")
        paid = Transaction.simple(date(2026, 1, 31), "Gym", rent.handle, bank.handle, "40")
        draft = schedule.from_transaction(paid)
        dialog = ScheduleDialog(
            window, db, source=draft, creating=True, repeats_after=paid.post_date
        )
        try:
            for period, interval, start in (
                (PeriodType.WEEK, 2, date(2026, 2, 14)),
                (PeriodType.YEAR, 1, date(2027, 1, 31)),
                (PeriodType.MONTH, 1, date(2026, 2, 28)),
            ):
                dialog.frequency.set_value(period, interval)
                assert dialog.start_entry.get_text() == shown_date(start)
            # The last day of the month stays the last.
            assert dialog._recurrence().occurrences(date(2026, 4, 30)) == [
                date(2026, 2, 28),
                date(2026, 3, 31),
                date(2026, 4, 30),
            ]
            # A date typed over it is kept, and is the day it repeats on.
            dialog.start_entry.set_text(shown_date(date(2026, 3, 10)))
            assert dialog._recurrence().occurrences(date(2026, 4, 30)) == [
                date(2026, 3, 10),
                date(2026, 4, 10),
            ]
            dialog.frequency.set_value(PeriodType.WEEK, 1)
            assert dialog.start_entry.get_text() == shown_date(date(2026, 3, 10))
            dialog._on_save(None)
            saved = db.get_scheduled(draft.handle)
            assert saved.recurrence.start == date(2026, 3, 10)
        finally:
            dialog.destroy()
        again = ScheduleDialog(window, db, source=saved)
        try:
            again.frequency.set_value(PeriodType.YEAR, 1)
            assert again.start_entry.get_text() == shown_date(date(2026, 3, 10))
        finally:
            again.destroy()

    def test_every_shape_of_split_round_trips_through_the_editor(self, app, window, populated_book):
        """The schedule editor is the register's split grid: any balanced set of
        legs comes back as it was, in order, with each leg's memo, planning purpose,
        and investment activity. (It once took only an income or expense against
        one account; these shapes were each a test of their own.)"""
        from breadsched.gen.lib import (
            Account,
            AccountType,
            InvestmentActivityKind,
            PlanningFlowKind,
        )
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        db = app.db
        bank = db.get_account_by_name("Assets:Checking Account")
        rent = db.get_account_by_name("Expenses:Rent")
        root = db.root_account().handle
        made = {}
        with db.transaction("accounts") as txn:
            for name, kind, parent in (
                ("Planning A", AccountType.ASSET, root),
                ("Planning B", AccountType.ASSET, root),
                ("Long-term fund", AccountType.INVESTMENT, root),
                ("Reserve", AccountType.BANK, bank.parent),
                ("Primary liability", AccountType.LIABILITY, root),
                ("Secondary liability", AccountType.LIABILITY, root),
            ):
                made[name] = Account(name=name, atype=kind, parent=parent)
                db.add_account(made[name], txn)

        def leg(account, amount, memo="", flow=None, activity=None):
            return (account.handle, Money(amount), memo, flow, activity)

        retirement, benefit = PlanningFlowKind.RETIREMENT_SAVING, PlanningFlowKind.BENEFIT_FUNDING
        shapes = {
            "one expense account twice": [
                leg(rent, "120.00", "component A"),
                leg(bank, "-200.00"),
                leg(rent, "80.00", "component B"),
            ],
            "a planning transfer": [
                leg(made["Planning A"], "150.00", flow=retirement),
                leg(bank, "-150.00"),
            ],
            "an investment contribution": [
                leg(
                    made["Long-term fund"],
                    "200.00",
                    activity=InvestmentActivityKind.CONTRIBUTION,
                ),
                leg(bank, "-200.00"),
            ],
            "two planning purposes": [
                leg(made["Planning A"], "100.00", "component A", retirement),
                leg(made["Planning B"], "50.00", "component B", benefit),
                leg(bank, "-150.00", "funding"),
            ],
            "an asset transfer": [
                leg(bank, "-125.00", "source"),
                leg(made["Reserve"], "125.00", "destination"),
            ],
            "an asset to a liability": [
                leg(bank, "-90.00", "funding"),
                leg(made["Primary liability"], "90.00", "principal"),
            ],
            "three balance-sheet legs": [
                leg(made["Primary liability"], "150.00", "primary"),
                leg(made["Secondary liability"], "-50.00", "secondary"),
                leg(bank, "-100.00", "funding"),
            ],
            "an extra leg the other way": [
                leg(made["Primary liability"], "200.00", "primary"),
                leg(made["Reserve"], "-75.00", "extra"),
                leg(bank, "-125.00", "funding"),
            ],
        }
        for shape, legs in shapes.items():
            source = ScheduledTransaction(
                name=shape,
                recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
                splits=[
                    ScheduledSplit(
                        account, amount, memo=memo, planning_flow=flow, investment_activity=activity
                    )
                    for account, amount, memo, flow, activity in legs
                ],
            )
            dialog = ScheduleDialog(window, db, source=source)
            try:
                rebuilt = dialog.build()
                assert [
                    (s.account, s.amount, s.memo, s.planning_flow, s.investment_activity)
                    for s in rebuilt.splits
                ] == legs, shape
                assert rebuilt.instantiate(date(2026, 1, 1)).is_balanced(), shape
            finally:
                dialog.destroy()

    def test_imported_fixed_custom_recurrence_round_trips(self, app, window, populated_book):
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        expense = app.db.get_account_by_name("Expenses:Rent")
        assert bank is not None and expense is not None
        source = ScheduledTransaction(
            name="Periodic service",
            recurrence=Recurrence(
                PeriodType.MONTH,
                interval=2,
                start=date(2025, 1, 31),
                day_of_month=-1,
            ),
            splits=[
                ScheduledSplit(expense.handle, Money("75.00")),
                ScheduledSplit(bank.handle, Money("-75.00")),
            ],
        )
        window.show_category("scheduled")
        view = window._views["scheduled"]
        assert view._editability_reason(source) == ""

        dialog = ScheduleDialog(window, app.db, source=source)
        rebuilt = dialog.build()
        assert rebuilt.recurrence.serialize() == source.recurrence.serialize()

    def test_formula_schedule_metadata_is_editable_without_rewriting_formulas(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        expense = app.db.get_account_by_name("Expenses:Rent")
        assert bank is not None and expense is not None
        source = ScheduledTransaction(
            name="Synthetic formula schedule",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(expense.handle, formula="base"),
                ScheduledSplit(bank.handle, formula="-base"),
            ],
        )
        source.variables = {"base": "250"}
        window.show_category("scheduled")
        view = window._views["scheduled"]
        assert view._editability_reason(source) == ""

        dialog = ScheduleDialog(window, app.db, source=source)
        assert dialog.save_button.get_visible() is True
        assert dialog.save_button.get_sensitive() is True
        # Its legs are on the split grid, each formula in its amount column.
        assert dialog.splits_panel.get_visible() is True
        assert [(line.increase, line.decrease) for line in dialog.sheet.typed_lines()] == [
            ("base", ""),
            ("-base", ""),
        ]
        assert dialog.formula_variables_entry.get_text() == "base=250"
        assert dialog.details.get_visible() is False

        dialog.name_entry.set_text("Updated formula schedule")
        dialog.start_entry.set_text("2026-02-01")
        dialog.auto_check.set_active(True)
        rebuilt = dialog.build()
        assert rebuilt.name == "Updated formula schedule"
        assert rebuilt.recurrence.start == date(2026, 2, 1)
        assert rebuilt.auto_create is True
        assert rebuilt.variables == source.variables
        assert [split.serialize() for split in rebuilt.splits] == [
            split.serialize() for split in source.splits
        ]

    def test_formula_schedule_allows_validated_formula_and_variable_edits(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        expense = app.db.get_account_by_name("Expenses:Rent")
        assert bank is not None and expense is not None
        source = ScheduledTransaction(
            name="Formula fixture",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(expense.handle, formula="base"),
                ScheduledSplit(bank.handle, formula="-base"),
            ],
        )
        source.variables = {"base": "100"}

        dialog = ScheduleDialog(window, app.db, source=source)
        dialog.formula_variables_entry.set_text("base=120; factor=2")
        dialog.splits_panel.type_line(0, increase="base * factor")
        dialog.splits_panel.type_line(1, increase="-(base * factor)")
        dialog._validate()
        assert dialog.save_button.get_sensitive() is True

        rebuilt = dialog.build()
        assert rebuilt.variables == {"base": "120", "factor": "2"}
        assert [split.formula for split in rebuilt.splits] == [
            "base * factor",
            "-(base * factor)",
        ]
        assert rebuilt.resolved_splits(when=date(2026, 1, 1)) == [
            (expense.handle, Money("240")),
            (bank.handle, Money("-240")),
        ]

        dialog.splits_panel.type_line(0, increase="unknown_name + 1")
        dialog._validate()
        assert dialog.save_button.get_sensitive() is False
        assert "formula" in dialog.status.get_text().lower()

    def test_a_formula_loan_payment_edits_its_escrow_leg_on_the_split_grid(
        self, app, window, populated_book
    ):
        """An imported loan payment's escrow is a fixed leg beside its ``ipmt`` and
        ``ppmt`` formulas. It is changed on the split grid with the payment leg's
        formula; legs out of balance are refused, saying by how much."""
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        interest = app.db.get_account_by_name("Expenses:Rent")
        escrow = app.db.get_account_by_name("Expenses:Groceries")
        assert bank is not None and interest is not None and escrow is not None
        loan = "rate / 12 : i : 360 : principal : 0 : 0"
        pays = "-(pmt(rate / 12 : 360 : principal : 0 : 0))"
        source = ScheduledTransaction(
            name="Mortgage",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 15)),
            splits=[
                ScheduledSplit(interest.handle, formula=f"ipmt({loan}) + ppmt({loan})"),
                ScheduledSplit(escrow.handle, Money("450"), memo="Escrow"),
                ScheduledSplit(bank.handle, formula=f"{pays} - 450"),
            ],
        )
        source.variables = {"rate": "0.06", "principal": "320000"}
        with app.db.transaction("Mortgage") as txn:
            app.db.add_scheduled(source, txn)

        dialog = ScheduleDialog(window, app.db, source=app.db.get_scheduled(source.handle))
        try:
            assert dialog.sheet.typed_lines()[1].increase == "450.00"
            dialog.splits_panel.type_line(1, increase="500.00")
            dialog._validate()
            assert dialog.save_button.get_sensitive() is False
            assert "out of balance by 50.00" in dialog.status.get_text()

            dialog.splits_panel.type_line(2, increase=f"{pays} - 500")
            dialog._validate()
            assert dialog.save_button.get_sensitive() is True, dialog.status.get_text()
            dialog._on_save(None)
        finally:
            dialog.destroy()
        stored = app.db.get_scheduled(source.handle)
        assert (stored.splits[1].amount, stored.splits[1].memo) == (Money("500"), "Escrow")
        assert stored.splits[2].formula == f"{pays} - 500"
        assert stored.splits[0].formula == f"ipmt({loan}) + ppmt({loan})"

    def test_imported_loan_formula_dialog_is_bounded_and_resolves_period(
        self, app, window, populated_book, caplog
    ):
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog
        from breadsched.gui.views.scheduled import ScheduleSplitRow

        app.open_book(populated_book)
        bank = app.db.get_account_by_name("Assets:Checking Account")
        expense = app.db.get_account_by_name("Expenses:Rent")
        assert bank is not None and expense is not None
        source = ScheduledTransaction(
            name="Imported formula loan",
            recurrence=Recurrence(
                PeriodType.MONTH,
                start=date(2026, 1, 1),
                count=180,
            ),
            splits=[
                ScheduledSplit(
                    expense.handle,
                    formula="ppmt( .05000 / 12.00 : i : 180.00 : 200,000.00 : 0 : 0 )",
                ),
                ScheduledSplit(
                    expense.handle,
                    formula="ipmt( .05000 / 12.00 : i : 180.00 : 200,000.00 : 0 : 0 )",
                ),
                ScheduledSplit(
                    bank.handle,
                    formula="-(pmt( .05000 / 12.00 : 180.00 : 200,000.00 : 0 : 0 ))",
                ),
            ],
        )

        dialog = ScheduleDialog(window, app.db, source=source)
        assert dialog.formula_variables_entry is not None
        assert dialog.content_scroller.get_vexpand() is True
        assert dialog.button_box.get_parent() == dialog.get_child()
        window.show_category("scheduled")
        view = window._views["scheduled"]
        assert Money(view._amount_of(source).replace(",", "")) > 0
        split_row = ScheduleSplitRow(source.legs_at(view._listed_date(source))[0], {})
        assert "=ppmt(" in split_row.amount_text()
        assert "unusable formula" not in caplog.text

    def test_initial_schedule_selection_enables_view_edit(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        selection = view.definitions_view.get_model()
        assert selection is not None
        assert selection.get_selected_item() is not None
        assert window.lookup_action("scheduled-edit").get_enabled() is True
        # Match opens the selected schedule's current occurrence.
        from breadsched.gui.dialogs.match_dialog import OccurrenceMatchWindow

        assert window.lookup_action("scheduled-match").get_enabled() is True
        matcher = view.match_selected()
        try:
            assert isinstance(matcher, OccurrenceMatchWindow)
            schedule = view._selected_schedule()
            assert matcher.key == schedule.occurrence_key(schedule.current_occurrence(date.today()))
        finally:
            matcher.destroy()

    def test_its_number_notes_tags_and_documents_carry_to_each_posting(
        self, app, window, populated_book, tmp_path
    ):
        """Schema 15, on the desktop: the schedule editor's Basics and Tags & documents
        are the transaction editor's fields, and a three-way split is typed as one."""
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog
        from breadsched.gui.widgets.transaction_editor import MORE

        app.open_book(populated_book)
        db = app.db
        dialog = ScheduleDialog(window, db)
        dialog.name_entry.set_text("Split rent")
        dialog.num_entry.set_text("ACH")
        dialog.notes_view.get_buffer().set_text("Lease to June")
        dialog.tags_entry.set_text("Home, Lease")
        assert dialog.pages.tab_label(MORE) == f"{MORE} (2)"
        # Documents wait until the schedule is saved, as a transaction's do.
        assert dialog.docs.link_entry is None
        panel = dialog.splits_panel
        panel.type_line(0, account="Expenses:Rent", increase="1500")
        panel.type_line(1, account="Expenses:Groceries", increase="300")
        panel.type_line(2, account="Assets:Checking Account")
        dialog._validate()
        assert dialog.save_button.get_sensitive() is True, dialog.status.get_text()
        dialog._on_save(None)
        saved = next(s for s in db.iter_scheduled() if s.name == "Split rent")
        assert (saved.num, saved.notes, saved.tags) == ("ACH", "Lease to June", ["Home", "Lease"])
        assert [s.amount for s in saved.splits] == [Money(1500), Money(300), Money(-1800)]

        # Reopened, its documents link at once, and each posting carries them.
        folder = tmp_path / "docs"
        from breadsched.api.local import book_server

        book_server(db).set_attachment_folder(str(folder))
        lease = tmp_path / "lease.pdf"
        lease.write_bytes(b"%PDF")
        again = ScheduleDialog(window, db, source=saved)
        assert again.num_entry.get_text() == "ACH"
        assert again.docs.attach_path(lease) is True
        assert db.get_scheduled(saved.handle).attachments == ["lease.pdf"]
        posted = db.get_scheduled(saved.handle).instantiate(date(2026, 6, 1))
        assert (posted.num, posted.tags, posted.attachments) == (
            "ACH",
            ["Home", "Lease"],
            ["lease.pdf"],
        )
        again.destroy()

    def test_the_scheduled_view_offers_the_dialog(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        assert hasattr(view, "_on_new_clicked")
        assert hasattr(view, "_on_edit_clicked")


class TestScheduledIsSplitInTwo:
    """Items 6, 7, 8: occurrences by date and the definitions are separate tables of
    one view (Upcoming is no longer a view of its own); splits expand inline."""

    def test_upcoming_is_a_table_of_scheduled_not_a_view(self, app, window, populated_book):
        from breadsched.gui.view_catalog import CATEGORIES

        assert "upcoming" not in window.view_buttons
        assert "upcoming" not in {key for key, _label, _icon in CATEGORIES}
        app.open_book(populated_book)
        window.show_category("upcoming")  # an old name shows nothing new
        assert "upcoming" not in window._views
        window.show_category("scheduled")
        view = window._views["scheduled"]
        tables = [
            child.get_first_child().get_first_child().get_label()
            for child in _children(view)
            if child.has_css_class("table-section")
        ]
        assert tables == ["Upcoming", "Commitments and account payments", "Estimates"]

    def test_the_upcoming_table_lists_occurrences_by_date_within_the_look_ahead(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        window.show_category("scheduled")
        view = window._views["scheduled"]

        def occurrences():
            model = view.upcoming_view.get_model()
            return [unwrap(model.get_item(i)) for i in range(model.get_n_items())]

        month = occurrences()
        assert month and all(o.when <= date.today() + timedelta(days=30) for o in month)
        assert [o.when for o in month] == sorted(o.when for o in month)
        assert view.upcoming_note.get_text()
        view.horizon_picker.set_selected(4)  # a year
        assert len(occurrences()) > len(month)

    def test_a_remembered_upcoming_tab_reopens_scheduled(self, app, window, populated_book):
        app.open_book(populated_book)
        settings, key = window._tab_settings()
        settings.set(
            "open-tabs", key, '{"tabs":[["dashboard"],["upcoming"],["accounts"]],"current":0}'
        )
        app.open_book(populated_book)
        assert window.tabs == [
            ("dashboard", "Dashboard"),
            ("scheduled", "Scheduled"),
            ("accounts", "Accounts"),
        ]

    def test_commitments_and_estimates_have_separate_definition_lists(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        window.show_category("scheduled")
        view = window._views["scheduled"]

        commitments = view.definitions_view.get_model().get_model()
        estimates = view.estimates_view.get_model().get_model()
        commitment_schedules = [
            item
            for index in range(commitments.get_n_items())
            if isinstance((item := unwrap(commitments.get_item(index))), ScheduledTransaction)
        ]
        estimate_schedules = [
            item
            for index in range(estimates.get_n_items())
            if isinstance((item := unwrap(estimates.get_item(index))), ScheduledTransaction)
        ]
        assert all(not schedule.placeholder for schedule in commitment_schedules)
        assert all(schedule.placeholder for schedule in estimate_schedules)

    def test_an_occurrence_selected_acts_for_its_schedule(self, app, window, populated_book):
        """One row is selected across the three tables; an occurrence's commands
        act on its schedule, and Match on that occurrence."""
        from breadsched.gui.dialogs.match_dialog import OccurrenceMatchWindow

        app.open_book(populated_book)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        upcoming = view.upcoming_view.get_model()
        # Each table starts with no row selected but the first commitment, and each
        # can be cleared (newer GTK keeps a row otherwise).
        assert upcoming.get_selected() == Gtk.INVALID_LIST_POSITION
        assert upcoming.get_can_unselect()
        index = next(
            i
            for i in range(upcoming.get_n_items())
            if isinstance(unwrap(upcoming.get_item(i)).schedule, ScheduledTransaction)
        )
        occurrence = unwrap(upcoming.get_item(index))
        upcoming.set_selected(index)
        definitions = view.definitions_view.get_model()
        assert definitions.get_selected() == Gtk.INVALID_LIST_POSITION
        assert view.estimates_view.get_model().get_selected() == Gtk.INVALID_LIST_POSITION
        assert view._selected_schedule() is occurrence.schedule
        for name in ("edit", "delete", "duplicate", "match", "enter-next", "skip-next"):
            assert window.lookup_action(f"scheduled-{name}").get_enabled(), name
        assert occurrence.schedule.name in view.next_note.get_text()
        matcher = view.match_selected()
        try:
            assert isinstance(matcher, OccurrenceMatchWindow)
            assert matcher.key == occurrence.schedule.occurrence_key(occurrence.when)
        finally:
            matcher.destroy()
        # Choosing a definition lets go of the occurrence.
        definitions.set_selected(0)
        assert upcoming.get_selected() == Gtk.INVALID_LIST_POSITION
        # A redraw keeps the occurrence chosen before it.
        upcoming.set_selected(index)
        view.refresh()
        chosen = view.upcoming_view.get_model().get_selected_item()
        assert unwrap(chosen).when == occurrence.when
        assert unwrap(chosen).schedule.handle == occurrence.schedule.handle

    def test_a_definition_expands_into_its_splits(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        model = view.definitions_view.get_model().get_model()
        parent = model.get_item(0)
        parent.set_expanded(True)
        sched = parent.get_item().payload
        children = parent.get_children()
        assert children.get_n_items() == len(sched.splits)

    def test_split_rows_name_their_accounts(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        model = view.definitions_view.get_model().get_model()
        parent = model.get_item(0)
        parent.set_expanded(True)
        names = {
            model.get_item(i + 1).get_item().payload.account_name
            for i in range(parent.get_children().get_n_items())
        }
        sched = parent.get_item().payload
        assert names == {app.db.full_name(s.account) for s in sched.splits}

    def test_the_kind_column_distinguishes_commitment_from_estimate(self):
        from breadsched.gen.lib import ScheduledTransaction
        from breadsched.gui.views.scheduled import _kind_of

        commitment = ScheduledTransaction(name="Rent")
        estimate = ScheduledTransaction(name="Groceries")
        estimate.placeholder = True
        assert _kind_of(commitment) == "Commitment"
        assert _kind_of(estimate) == "Estimate"


class TestColumnHiding:
    """Item 2: a menu at the end of the header row hides and shows columns."""

    def test_a_table_offers_a_column_menu(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        found = _find_menu_button(view)
        assert found is not None, "no column menu beside the accounts table"

    def test_hiding_a_column_is_remembered(self, app, window, populated_book, tmp_path):
        from breadsched.gen.utils.settings import Settings
        from breadsched.gui.views._base import column_menu

        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        settings = Settings("views", directory=tmp_path)

        column_menu("accounts", view.column_view, settings)
        columns = view.column_view.get_columns()
        target = columns.get_item(2)
        target.set_visible(False)
        settings.set("columns:accounts", "hidden", [target.get_title()])
        settings.save()

        reloaded = Settings("views", directory=tmp_path)
        assert target.get_title() in reloaded.get_list("columns:accounts", "hidden")

    def test_a_hidden_column_is_restored_on_the_next_build(
        self, app, window, populated_book, tmp_path
    ):
        from breadsched.gen.utils.settings import Settings
        from breadsched.gui.views._base import column_menu

        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        columns = view.column_view.get_columns()
        title = columns.get_item(2).get_title()

        settings = Settings("views", directory=tmp_path)
        settings.set("columns:accounts", "hidden", [title])
        settings.save()

        column_menu("accounts", view.column_view, settings)
        assert columns.get_item(2).get_visible() is False

    def test_the_first_column_cannot_be_hidden(self, app, window, populated_book):
        """It carries the expander; hiding it leaves nothing to read or expand."""
        app.open_book(populated_book)
        window.show_category("accounts")
        button = _find_menu_button(window._views["accounts"])
        box = button.get_popover().get_child()
        # Each column's line holds its check and the arrows that move it (#406).
        checks = [widget for widget in _descendants(box) if isinstance(widget, Gtk.CheckButton)]
        assert checks and checks[0].get_sensitive() is False
        assert checks[0].get_label() == "Account"


def _find_menu_button(view):
    stack = [view]
    while stack:
        widget = stack.pop()
        if isinstance(widget, Gtk.MenuButton):
            return widget
        child = widget.get_first_child() if hasattr(widget, "get_first_child") else None
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return None


class TestEditingFromTheRegister:
    """Editing an existing transaction, which the interface previously could not do."""

    @pytest.fixture
    def register(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("register")
        view = window._views["register"]
        view.show_account(app.db.get_account_by_name("Assets:Checking Account").handle)
        return view

    def _dialog_for(self, register, index=0):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        transaction = register.sheet.ledger_rows[index].transaction
        return TransactionDialog(
            register.get_root(), register.db, transaction=transaction
        ), transaction

    def test_the_dialog_opens_on_the_existing_values(self, register):
        dialog, transaction = self._dialog_for(register)
        editor = dialog.editor
        assert editor.editing is True
        assert editor.description_entry.get_text() == transaction.description
        assert editor.date_entry.get_text() == transaction.post_date.isoformat()
        # One line per split, and the empty line for another.
        assert len(editor.lines()) == len(transaction.splits)
        assert len(editor.sheet.lines) == len(transaction.splits) + 1

    def test_it_opens_balanced_and_saveable(self, register):
        dialog, _ = self._dialog_for(register)
        assert dialog.status.get_text() == "Balanced."
        assert dialog.save_button.get_sensitive() is True

    def test_a_description_edit_is_stored(self, register, app):
        dialog, transaction = self._dialog_for(register)
        dialog.editor.description_entry.set_text("Corrected description")
        assert dialog.editor.save() is True
        assert app.db.get_transaction(transaction.handle).description == ("Corrected description")

    def test_breadsched_notes_are_edited_separately(self, register, app):
        dialog, transaction = self._dialog_for(register)
        dialog.editor.notes_view.get_buffer().set_text("Local planning note")
        assert dialog.editor.save() is True
        saved = app.db.get_transaction(transaction.handle)
        assert saved.notes == "Local planning note"

    def test_an_amount_edit_keeps_the_book_balanced(self, register, app):
        from breadsched.gen.lib import Money

        dialog, transaction = self._dialog_for(register)
        editor = dialog.editor
        first = editor.sheet.account_names[editor.sheet.lines[0].account]
        editor.type_line(0, increase="77.00")
        editor.type_line(1, decrease="77.00")
        # A line emptied of everything is no longer a split.
        for _extra in range(2, len(editor.lines())):
            editor.type_line(2, memo="", account="", increase="", decrease="")
        assert editor.save() is True

        edited = app.db.get_transaction(transaction.handle)
        assert edited.is_balanced()
        assert edited.value_for(first) == Money("77.00")

    def test_an_unbalanced_edit_cannot_be_saved(self, register):
        dialog, _ = self._dialog_for(register)
        editor = dialog.editor
        rest = len(editor.sheet.lines) - 1
        editor.type_line(0, increase="1000000.00")
        assert dialog.save_button.get_sensitive() is False
        # #369: the rest waits on the empty last line, for its account.
        assert editor.sheet.balancing_line() == rest
        assert editor.sheet.text(rest, "increase") or editor.sheet.text(rest, "decrease")
        assert "holds the rest" in dialog.status.get_text()
        assert editor.save() is False

    def test_split_identities_survive_an_edit(self, register, app):
        """Split handles carry reconciliation state; losing them detaches it."""
        dialog, transaction = self._dialog_for(register)
        before = {s.handle for s in transaction.splits}
        dialog.editor.description_entry.set_text("Same splits")
        assert dialog.editor.save() is True
        after = {s.handle for s in app.db.get_transaction(transaction.handle).splits}
        assert after == before

    def test_a_split_can_be_added(self, register, app):
        """As in the register, the empty last line takes a new split, and another
        empty line follows it."""
        dialog, transaction = self._dialog_for(register)
        editor = dialog.editor
        before = len(editor.sheet.lines)
        editor.type_line(before - 1, memo="Extra")
        assert len(editor.sheet.lines) == before + 1
        assert not editor.sheet.lines[-1].has_input()

    def test_a_transaction_keeps_at_least_two_splits(self, register):
        dialog, _ = self._dialog_for(register)
        editor = dialog.editor
        while len(editor.lines()) > 1:
            editor.type_line(0, memo="", account="", increase="", decrease="")
        assert editor.save() is False
        assert "at least two splits" in dialog.status.get_text()

    def test_a_transaction_can_be_deleted_from_the_dialog(self, register, app):
        dialog, transaction = self._dialog_for(register)
        before = app.db.summary()["txn"]
        dialog._on_delete()
        assert app.db.summary()["txn"] == before - 1
        assert app.db.get_transaction(transaction.handle) is None

    def test_transaction_service_error_uses_the_selected_gettext_catalog(self, register, app):
        from breadsched.gen.services import DeleteTransaction, delete_transaction
        from breadsched.presentation import configure_language

        dialog, transaction = self._dialog_for(register)
        assert delete_transaction(app.db, DeleteTransaction(transaction.handle)).ok
        try:
            configure_language(["es"])
            dialog._on_delete()
            assert dialog.status.get_text() == "La transacción ya no existe"
        finally:
            configure_language(["C"])

    def test_the_pencil_opens_the_transaction_under_the_cursor(self, register, app):
        """A split line belongs to its transaction: the full editor opens the whole of it."""
        from breadsched.gui.widgets import confirm as unsaved_answers

        sheet = register.sheet
        first = sheet.ledger_rows[0].transaction
        assert sheet.move_to(0)
        if not sheet.draft.expanded:
            assert sheet.toggle_split()
        assert sheet.rows[sheet.cursor].kind == "split"
        # Opening the editor puts back the split view first (nothing was typed).
        register.ask_unsaved = lambda done: done(unsaved_answers.DISCARD)
        opened = []
        register._open_editor = lambda transaction: opened.append(transaction)
        register.open_full_editor()
        assert [item.handle for item in opened] == [first.handle]


class TestLastBookIsRemembered:
    """Item 1: opening a book records it for next time."""

    def test_opening_writes_the_setting(self, app, populated_book):
        from breadsched.gen.utils.settings import Settings

        app.open_book(populated_book)
        assert app.settings.get("general", "last_book_path") == str(Path(populated_book).resolve())
        assert Settings("settings", directory=app.settings.directory).get(
            "general", "last_book_path"
        ) == str(Path(populated_book).resolve())

    def test_it_is_written_immediately_not_at_shutdown(self, app, populated_book):
        """A crash should not cost the setting."""
        app.open_book(populated_book)
        assert app.settings.path.exists()

    def test_reopening_restores_it(self, app, populated_book):
        app.open_book(populated_book)
        app.db.close()
        app.db = None
        assert app.reopen_last_book() is True
        assert app.db is not None

    def test_a_book_that_has_gone_is_forgotten(self, app, tmp_path):
        app.settings.set("general", "last_book_path", str(tmp_path / "gone.breadsched"))
        app.settings.save()
        assert app.reopen_last_book() is False
        assert app.settings.get("general", "last_book_path") is None

    def test_activation_reopens_an_existing_remembered_book(self, app, tmp_path):
        from breadsched.cli.main import main as cli

        remembered = tmp_path / "remembered.breadsched"
        assert cli(["init", str(remembered)]) == 0
        app.settings.set("general", "last_book_path", str(remembered))
        app.settings.save()

        app.do_activate()

        # Opened behind the "Opening…" page once the window is up (#389).
        assert _spin(lambda: app.db is not None)
        assert app.book_path == str(remembered)

    def test_a_remembered_default_user_book_is_reopened(self, app, tmp_path, monkeypatch):
        from breadsched.cli.main import main as cli
        from breadsched.gui import paths

        default = tmp_path / "BreadSched.breadsched"
        assert cli(["init", str(default)]) == 0
        monkeypatch.setattr(paths, "default_book_path", lambda: default)
        app.settings.set("general", "last_book_path", str(default))
        app.settings.save()

        assert app.reopen_last_book() is True
        assert app.book_path == str(default)


class TestRegisterOrder:
    """Like a checkbook, the register is in date order and a back-dated entry re-sorts."""

    def test_a_back_dated_entry_takes_its_place_and_re_totals(self, app, window, populated_book):
        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        window.open_register(checking)
        sheet = window._views["register"].sheet
        dates = [row.post_date for row in sheet.ledger_rows]
        assert dates == sorted(dates)
        earliest = dates[0]
        sheet.column = "date"
        sheet.set_text(
            date(earliest.year, earliest.month, 1).replace(year=earliest.year - 1).isoformat()
        )
        for column, text in (
            ("description", "Back-dated deposit"),
            ("transfer", "Income"),
            ("increase", "10"),
        ):
            sheet.column = column
            sheet.set_text(text)
        assert sheet.enter(), sheet.message
        first = sheet.ledger_rows[0]
        assert first.description == "Back-dated deposit"
        assert first.running == Money(10)
        assert [row.post_date for row in sheet.ledger_rows] == sorted(
            row.post_date for row in sheet.ledger_rows
        )


class TestNavigationHighlight:
    """However a view is reached, its toolbar icon shows as active (#155)."""

    def _active(self, window):
        return [key for key, button in window.view_buttons.items() if button.get_active()]

    def test_jumping_to_a_register_moves_the_highlight(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("accounts")
        handle = app.db.get_account_by_name("Assets:Checking Account").handle
        window.open_register(handle)
        assert self._active(window) == ["register"]

    def test_every_category_highlights_itself(self, app, window, populated_book):
        app.open_book(populated_book)
        for key, _label, _icon in CATEGORIES:
            window.show_category(key)
            # A view without a toolbar icon is highlighted on the View menu only.
            assert self._active(window) == ([key] if key in window.view_buttons else [])
            assert window.current_category == key

    def test_clicking_an_icon_shows_its_view(self, app, window, populated_book):
        app.open_book(populated_book)
        window.view_buttons["plan"].emit("clicked")
        assert window.stack.get_visible_child_name() == "plan"
        assert self._active(window) == ["plan"]


def _show_fixture_year(view) -> None:
    """Show the Plan from January 2026, the fixture book's data, through the next
    December: a Plan opens on the current year, which has none once 2026 is past."""
    view.start_year.set_value(2026)
    view.start_month.set_selected(0)
    view.end_year.set_value(2027)
    view.end_month.set_selected(11)
    view._on_apply(None)
    view.refresh()


def _plan_texts(view) -> list[str]:
    """Every label of the Plan's table: its fixed headings, then its rows."""
    from breadsched.gui.gi_setup import Gtk

    return [
        widget.get_text()
        for grid in (view.header_name, view.header_grid, view.name_grid, view.grid)
        for widget in (grid, *_descendants(grid))
        if isinstance(widget, Gtk.Label)
    ]


class TestDerivedPlanView:
    def test_net_worth_history_dialog_charts_complete_points(
        self, app, window, populated_book, monkeypatch, tmp_path
    ):
        from breadsched.gui import printing
        from breadsched.gui.dialogs.net_worth_history_dialog import NetWorthHistoryDialog
        from breadsched.gui.viewmanager import VIEW_ACTIONS

        assert "net-worth-history" in {item.name for item in VIEW_ACTIONS["dashboard"]}
        app.open_book(populated_book)
        dialog = NetWorthHistoryDialog(window, app.db)
        try:
            history = dialog.history
            assert history is not None and history.points
            # Shared-model charts: assets, debts, and net worth by point, then groups
            # stacked so each column sums to that point's net worth.
            assert [view.model.key for view in dialog.charts] == [
                "net_worth",
                "net_worth_composition",
            ]
            assert [len(series.values) for series in dialog.chart.series] == [
                len(history.points)
            ] * 3
            composition = dialog.charts[1].model
            assert composition.totals == tuple(point.net_worth for point in history.points)
            assert dialog.table.get_child_at(0, 1).get_label() == history.points[0].label
            first = history.points[0].net_worth
            assert dialog.table.get_child_at(4, 1).get_label() == (
                "Missing quote" if first is None else first.format()
            )
            last = history.points[-1]
            explain = dialog.table.get_child_at(5, len(history.points))
            assert isinstance(explain, Gtk.Button)
            explain.emit("clicked")
            change = dialog.change
            assert change is not None and change.change == last.change
            rows = len(change.postings) + 5
            assert dialog.change_table.get_child_at(1, rows).get_label() == "Change"
            printed = []
            monkeypatch.setattr(
                printing, "print_report", lambda _parent, doc, **_kw: printed.append(doc)
            )
            dialog._print_change(None)
            assert "Market and exchange-rate changes" in printed[0].text()
            assert printing.export_pdf(printed[0], tmp_path / "change.pdf") >= 1
            exported = tmp_path / "change.csv"
            dialog.export_change(str(exported))
            total = exported.read_text(encoding="utf-8").splitlines()[-1].split(",")
            shown = dialog.change_table.get_child_at(4, rows).get_label()
            assert total[1] == "Change"
            assert shown == ("Missing quote" if change.change is None else Money(total[4]).format())
            dialog.grouping.set_selected(list(ReportingPeriod).index(ReportingPeriod.YEAR))
            assert dialog.history.period.value == "year"
            assert dialog.change is None
        finally:
            dialog.destroy()

    def test_expense_explorer_builds_from_applied_plan(
        self, app, window, populated_book, monkeypatch
    ):
        from breadsched.gen.services.plan import PlanQuery
        from breadsched.gui.dialogs.expense_explorer_dialog import ExpenseExplorerDialog

        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        _show_fixture_year(view)
        dialog = ExpenseExplorerDialog(
            window,
            app.db,
            PlanQuery(start=view._start_date, end=view._end_date, period=view._grouping()),
        )
        try:
            # The Plan is calculated in the background (#310): the window opens
            # at once showing that it is working, then fills in.
            assert dialog.busy_calculating and dialog.busy.get_parent() is dialog.content
            assert not dialog.controls.get_sensitive()
            assert dialog.wait_loaded()
            assert dialog.controls.get_sensitive()
            assert dialog._report.categories
            assert dialog.content.get_first_child() is not None
            assert dialog.period.get_selected() == 0
            # Spending over time: plan and actual lines, actual stacked by category,
            # and shares, on the shared chart model with the selected period shaded.
            periods = len(dialog._report.totals)
            lines, stacked, share = dialog.spending_charts
            assert [chart.model.kind for chart in dialog.spending_charts] == [
                "line",
                "stacked",
                "share",
            ]
            assert [len(series.values) for series in lines.series] == [periods] * 2
            assert stacked.model.totals == tuple(point.actual for point in dialog._report.spending)
            assert all(chart.selected == 0 for chart in dialog.spending_charts)
            # Income over time: the same periods, its own charts and table.
            assert dialog._report.income
            income = dialog.income_charts[0]
            assert [len(series.values) for series in income.series] == [periods] * 2
            assert income.selected == 0
            # The selected category's trend is a chart beside its table of values.
            assert dialog.trend_chart.model.key == "category_trend"
            assert dialog.trend_table.get_child_at(0, 1).get_label().startswith("▸ ")
            assert dialog.income_table.get_child_at(1, 1).get_label() == (
                dialog._report.income[0].planned.format()
            )
            # Income detail: the selected period's dated planned and received rows.
            received = [
                dialog.income_detail.get_child_at(0, row).get_label()
                for row in range(1, 40)
                if dialog.income_detail.get_child_at(0, row) is not None
            ]
            assert "Received" in received
            period = dialog._report.income[0]
            dated = [text for text in received if text[:4].isdigit()]
            assert all(period.start.isoformat() <= text <= period.end.isoformat() for text in dated)
            # Print adds the chosen income category's detail for the selected period.
            from breadsched.gui import printing

            printed = []
            monkeypatch.setattr(
                printing, "print_report", lambda _parent, doc, **_kw: printed.append(doc)
            )
            dialog._print(None)
            assert len(printed) == 1 and "Income detail — " in printed[0].text()
            if len(dialog._report.totals) > 1:
                dialog.period.set_selected(1)
                assert dialog.spending_charts[0].selected == 1
                assert dialog.income_charts[0].selected == 1
                assert dialog.trend_chart.selected == 1
                # Clicking a period's band in a chart selects that period everywhere.
                import cairo

                chart = dialog.spending_charts[1]
                surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 600, 220)
                chart._draw(None, cairo.Context(surface), 600, 220)
                segment = chart.layout.bars[0]
                assert chart.tooltip_at(segment.x + 1, segment.y + segment.height / 2)
                start, extent = chart.layout.bands[0]
                assert chart.choose_at(start + extent / 2) == 0
                assert dialog.period.get_selected() == 0
                assert dialog.spending_charts[0].selected == 0
            dialog.rollover.set_active(True)
            assert dialog.busy_calculating
            assert dialog.wait_loaded()
            assert dialog._report.rollover
            dialog.sort.set_selected(3)
            assert dialog.content.get_first_child() is not None
        finally:
            dialog.destroy()

    def test_expense_explorer_choices_are_readable_at_its_default_size(
        self, app, window, populated_book, monkeypatch
    ):
        # #311: every control shared one row, so the window's width squeezed each
        # choice to about four characters.
        from breadsched.gen.services import expense_explorer
        from breadsched.gen.services.plan import PlanQuery
        from breadsched.gui.dialogs.expense_explorer_dialog import (
            ACCOUNT_CHOICE_WIDTH,
            CHOICE_WIDTH,
            ExpenseExplorerDialog,
        )

        app.open_book(populated_book)
        window.present()
        dialog = ExpenseExplorerDialog(window, app.db, PlanQuery())
        try:
            assert dialog.wait_loaded()
            dialog.present()
            assert _spin(lambda: dialog.get_mapped() and dialog.period.get_width() > 0)
            _spin(lambda: False, 0.3)
            for choice, least in (
                (dialog.period, CHOICE_WIDTH),
                (dialog.sort, CHOICE_WIDTH),
                (dialog.category, ACCOUNT_CHOICE_WIDTH),
                (dialog.income_category, ACCOUNT_CHOICE_WIDTH),
            ):
                assert choice.get_width() >= least
            # Close and Print sit in their own row and are never cut short.
            text = dialog.print_button.get_child()
            assert text.get_width() >= text.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
            # Nothing in the window demands more width than it opens with.
            minimum = dialog.get_child().measure(Gtk.Orientation.HORIZONTAL, -1)[0]
            assert minimum <= dialog.get_width()
            # Choosing a category explains it from the loaded result, never a new Plan.
            calls = []
            real = expense_explorer.query_plan
            monkeypatch.setattr(
                expense_explorer, "query_plan", lambda *a, **k: calls.append(1) or real(*a, **k)
            )
            if len(dialog._report.categories) > 1:
                dialog.category.set_selected(1)
            dialog.sort.set_selected(3)
            assert calls == [] and not dialog.busy_calculating
        finally:
            dialog.destroy()

    def test_plan_discloses_foreign_currency_quote_or_exclusion(self, app, window, populated_book):
        from breadsched.gen.engine import valuation
        from breadsched.gen.engine.currency import reporting_currency_handle
        from breadsched.gen.lib import (
            Commodity,
            Money,
            PeriodType,
            Recurrence,
            ScheduledSplit,
            ScheduledTransaction,
        )
        from breadsched.gen.lib.account import AccountClass

        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        assert not view.currency_note.get_visible()
        accounts = [item for item in app.db.iter_accounts() if not item.placeholder]
        expense = next(item for item in accounts if item.account_class is AccountClass.EXPENSE)
        cash = next(item for item in accounts if item.is_spendable_cash)
        euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
        flat = ScheduledTransaction(
            name="Flat in Lyon",
            recurrence=Recurrence(PeriodType.ONCE, start=view._start_date),
            splits=[
                ScheduledSplit(expense.handle, Money(500)),
                ScheduledSplit(cash.handle, Money(-500)),
            ],
        )
        flat.currency = euro.handle
        with app.db.transaction("EUR schedule") as txn:
            app.db.add_commodity(euro, txn)
            app.db.add_scheduled(flat, txn)

        view.refresh()
        assert view.currency_note.get_visible()
        assert view.currency_note.get_text().startswith("Not included in totals")
        assert view.currency_note.has_css_class("negative")

        def grid_texts():
            return _plan_texts(view)

        # #236: the partial period, cell, and totals say so as text.
        assert view.summary.get_text().startswith("Partial: excludes 1 unconverted amount")
        assert any(text.endswith("(partial)") for text in grid_texts())
        assert any(text.endswith(" partial") for text in grid_texts())

        valuation.save_currency_quote(
            app.db,
            source_handle=euro.handle,
            target_handle=reporting_currency_handle(app.db),
            quote_date=view._start_date.replace(day=1) - timedelta(days=40),
            value=Money("1.25"),
        )
        view.refresh()
        assert "EUR amounts are converted to" in view.currency_note.get_text()
        assert not view.currency_note.has_css_class("negative")
        assert not view.summary.get_text().startswith("Partial")
        assert not any("partial" in text for text in grid_texts())

    def test_plan_shows_reimbursable_gross_and_net_cost(self, app, window, populated_book):
        from breadsched.gen.engine import plan_detail
        from breadsched.gen.lib import Money, Transaction
        from breadsched.gen.lib.account import AccountClass
        from breadsched.gen.services.receivables import (
            SaveReceivable,
            attach_expense_split,
            save_receivable,
        )
        from breadsched.gui.dialogs.plan_detail_dialog import PlanDetailDialog

        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        assert not view.reimbursable_note.get_visible()
        accounts = [item for item in app.db.iter_accounts() if not item.placeholder]
        expense = next(item for item in accounts if item.account_class is AccountClass.EXPENSE)
        cash = next(item for item in accounts if item.is_spendable_cash)
        when = view._start_date.replace(day=3)
        spent = Transaction.simple(when, "Clinic", expense.handle, cash.handle, "200.00")
        with app.db.transaction("Clinic") as txn:
            app.db.add_transaction(spent, txn)
        split = next(item for item in spent.splits if item.account == expense.handle)
        receivable = save_receivable(
            app.db,
            SaveReceivable(incurred_date=when, payer="Acme", expected_amount=Money("150.00")),
        ).value
        assert attach_expense_split(app.db, receivable.handle, spent.handle, split.handle).ok

        view.refresh()
        assert view.reimbursable_note.get_visible()
        text = view.reimbursable_note.get_text()
        assert text.startswith("Reimbursable expenses: gross and net cost:")
        assert f"{app.db.full_name(expense)}: gross cost" in text
        assert "150.00 reimbursed or expected back" in text

        detail = plan_detail.explain_category_period(
            app.db, expense.handle, when.replace(day=1), when.replace(day=28)
        )
        dialog = PlanDetailDialog(
            window, app.db, detail, period_label="Month", scenario_name="Base"
        )
        try:
            labels = []
            stack = [dialog.get_child()]
            while stack:
                widget = stack.pop()
                if isinstance(widget, Gtk.Label):
                    labels.append(widget.get_text())
                child = widget.get_first_child()
                while child is not None:
                    stack.append(child)
                    child = child.get_next_sibling()
            assert any(label.startswith("Gross cost ") for label in labels)
        finally:
            dialog.destroy()

    def test_detaching_does_not_try_to_read_book_metadata(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]

        view.set_db(None)

        assert view.db is None

    def test_it_derives_periods_from_scheduled_events_and_actuals(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        assert view._report is not None
        assert view._report.activity.period.value == "month"
        assert view._report.activity.periods
        assert view._report.categories

    def test_plan_routes_unresolved_actuals_to_review(self, app, window, populated_book):
        from breadsched.gen.lib import Money, Transaction

        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        assert checking is not None and rent is not None
        with app.db.transaction("Unresolved Plan fixture") as txn:
            app.db.add_transaction(
                Transaction.simple(
                    date.today(),
                    "Unmatched rent",
                    rent.handle,
                    checking.handle,
                    Money("10"),
                ),
                txn,
            )

        window.show_category("plan")
        view = window._views["plan"]
        assert window.lookup_action("plan-resolve-actuals").get_enabled() is True
        assert "actuals to review" in view.summary.get_text()
        # The line under the summary says how many actuals still need matching.
        assert view.actuals_note.get_visible()
        assert "not yet matched to the plan" in view.actuals_note.get_text()

        window.lookup_action("plan-resolve-actuals").activate(None)

        assert window.stack.get_visible_child_name() == "resolution"

    def test_grouping_changes_display_buckets_not_source_data(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        monthly = view._report
        monthly_planned = monthly.activity.planned_cash_change
        monthly_actual = monthly.activity.actual_cash_change

        view.period.set_selected(list(ReportingPeriod).index(ReportingPeriod.QUARTER))
        view.apply_button.emit("clicked")
        assert window.wait_for_background()
        quarterly = view._report
        assert quarterly.activity.period.value == "quarter"
        assert quarterly.activity.planned_cash_change == monthly_planned
        assert quarterly.activity.actual_cash_change == monthly_actual
        assert len(quarterly.activity.periods) < len(monthly.activity.periods)

    def test_applied_controls_are_kept_as_this_persons_own(self, app, window, populated_book):
        """The Plan view is the computer account's own, for this book;
        the book itself keeps none."""
        from breadsched.api.users import UserDirectory

        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]

        view.period.set_selected(list(ReportingPeriod).index(ReportingPeriod.QUARTER))
        view.measure.set_selected(2)
        view.apply_button.emit("clicked")

        assert app.db.get_metadata("plan.view") is None
        directory = UserDirectory()
        book_id = app.db.get_metadata("book.id")
        stored = directory.preference(directory.host_user(), book_id, "plan.view")
        assert stored["start"] == view._start_date.isoformat()
        assert stored["end"] == view._end_date.isoformat()
        assert stored["period"] == "quarter"
        assert stored["measure"] == "variance"

    def test_plan_grid_includes_row_column_and_net_cash_totals(self, app, window, populated_book):

        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        _show_fixture_year(view)
        labels = _plan_texts(view)

        assert "Total" in labels
        assert "Income total" in labels
        assert "Expenses total" in labels
        assert "Spendable cash bridge" in labels
        assert "Net change in spendable cash" in labels
        assert "Income less expenses" in labels

    def test_sections_stand_apart_and_the_headings_stay_put(self, app, window, populated_book):
        """Field report: a section's total ran into the next section's title, which
        read as one longer title, and the period headings scrolled away with the
        rows. Each title is a larger row of its own under a rule and space, each
        total has a rule over it, and the headings sit above the scrolled rows,
        each column as wide as its heading."""
        from breadsched.gui.gi_setup import Gtk

        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        _show_fixture_year(view)
        width = len(view._report.activity.periods) + 2
        sections = [
            widget
            for widget in _descendants(view.name_grid)
            if widget.has_css_class("plan-section")
        ]
        titles = [
            next(w for w in _descendants(box) if isinstance(w, Gtk.Label)) for box in sections
        ]
        assert [t.get_text() for t in titles][:3] == ["Spendable cash bridge", "Income", "Expenses"]
        for box, title in zip(sections, titles, strict=True):
            row = view.name_grid.query_child(box)[1]
            beside = view.grid.get_child_at(1, row)
            assert view.grid.query_child(beside)[2] == width - 1  # the rule spans the table
            assert title.has_css_class("plan-section-title")
        # Every title after the first has a rule above it, and space.
        for box in sections[1:]:
            assert isinstance(box.get_first_child(), Gtk.Separator) and box.get_margin_top() > 0
        totals = [
            w
            for w in _descendants(view.name_grid)
            if isinstance(w, Gtk.Label) and w.get_text() == "Income total"
        ]
        assert totals and totals[0].has_css_class("plan-total")
        # The headings are not in the scrolled rows, and share their columns' widths.
        headings = [
            w.get_text() for w in _descendants(view.header_grid) if isinstance(w, Gtk.Label)
        ]
        assert view.header_name.get_text() == "Category" and headings[-1] == "Total"
        assert "Category" not in [
            w.get_text() for w in _descendants(view.grid) if isinstance(w, Gtk.Label)
        ]
        header_scroll = view.header_grid.get_parent().get_parent()
        body_scroll = view.grid.get_parent().get_parent()
        assert header_scroll.get_hadjustment() is body_scroll.get_hadjustment()
        assert len(view._columns) == width
        assert all(len(group.get_widgets()) > 1 for group in view._columns[1:])

    def test_the_plan_opens_on_the_period_that_holds_today(self, app, window, populated_book):
        """The names stay beside the amounts, and the table starts at this month, under
        a chart of the cash through the range."""
        app.open_book(populated_book)
        window.present()
        window.show_category("plan")
        view = window._views["plan"]
        as_of, periods = view._report.as_of, view._report.activity.periods
        current = next(i for i, p in enumerate(periods, 1) if p.start <= as_of <= p.end)
        heading = view.header_grid.get_child_at(current, 0)
        assert heading.has_css_class("plan-current")
        name_scroll = view.name_grid.get_parent().get_parent()
        body_scroll = view.grid.get_parent().get_parent()
        assert name_scroll.get_vadjustment() is body_scroll.get_vadjustment()
        if current > 1:
            assert _spin(lambda: view._across.get_value() > 0, 3.0)
        assert view.chart_section.get_visible()
        assert view.chart.model.categories == tuple(p.label for p in periods)

    def test_plan_grid_shows_whole_mortgage_payment_as_informational(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        accounts = {app.db.full_name(account): account for account in app.db.iter_accounts()}
        mortgage = Account(
            name="Mortgage",
            atype=AccountType.LOAN,
            parent=accounts["Liabilities"].handle,
        )
        escrow = Account(
            name="Escrow",
            atype=AccountType.ESCROW,
            parent=accounts["Assets"].handle,
        )
        when = date.today().replace(day=15)
        with app.db.transaction("GTK mortgage") as txn:
            app.db.add_account(mortgage, txn)
            app.db.add_account(escrow, txn)
            app.db.add_scheduled(
                ScheduledTransaction(
                    name="Mortgage payment",
                    recurrence=Recurrence(PeriodType.ONCE, start=when),
                    splits=[
                        ScheduledSplit(mortgage.handle, Money("800")),
                        ScheduledSplit(accounts["Expenses:Rent"].handle, Money("1150")),
                        ScheduledSplit(escrow.handle, Money("450")),
                        ScheduledSplit(
                            accounts["Assets:Checking Account"].handle,
                            Money("-2400"),
                        ),
                    ],
                ),
                txn,
            )
        window.show_category("plan")
        view = window._views["plan"]
        labels = _plan_texts(view)

        assert "Cash requirements (informational)" in labels
        assert "Mortgage payment — Liabilities:Mortgage" in labels
        assert "Mortgage cash required" in labels

    def test_the_primary_plan_view_is_read_only(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        assert not hasattr(view, "_commit")

    def test_plan_values_are_actionable_buttons(self, app, window, populated_book):
        from breadsched.gui.gi_setup import Gtk

        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        buttons = []
        child = view.grid.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.Button):
                buttons.append(child)
            child = child.get_next_sibling()

        assert buttons
        assert all((button.get_tooltip_text() or "").startswith("Explain ") for button in buttons)

    def test_a_cash_bridge_cell_opens_what_it_sums(self, app, window, populated_book):
        """The spendable cash bridge's cells explain themselves as a category's do:
        Transfers lists the occurrences and transactions that moved its cash."""
        from breadsched.gui.dialogs.plan_detail_dialog import PlanDetailDialog
        from breadsched.gui.gi_setup import Gtk

        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        bridge_names = {row.name for row in view._report.cash_bridge}
        buttons = []
        child = view.grid.get_first_child()
        while child is not None:
            tip = (child.get_tooltip_text() or "") if isinstance(child, Gtk.Button) else ""
            if any(tip.startswith(f"Explain {name} — ") for name in bridge_names):
                buttons.append(child)
            child = child.get_next_sibling()
        periods = len(view._report.activity.periods)
        assert len(buttons) == len(bridge_names) * periods
        before = list(Gtk.Window.list_toplevels())
        buttons[0].emit("clicked")
        opened = [
            w
            for w in Gtk.Window.list_toplevels()
            if isinstance(w, PlanDetailDialog) and all(w is not old for old in before)
        ]
        try:
            assert len(opened) == 1
            first = view._report.cash_bridge[0]
            assert opened[0].get_title().startswith(f"{first.name} — ")
        finally:
            for dialog in opened:
                dialog.destroy()

    def test_scenario_event_actions_require_a_saved_scenario(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        assert view.scenario_events_box.get_sensitive() is False
        assert window.lookup_action("plan-add-estimate").get_enabled() is False
        assert window.lookup_action("plan-alter-baseline").get_enabled() is False
        assert window.lookup_action("plan-suppress-baseline").get_enabled() is False

    def test_scenario_choices_wait_for_a_scenario_but_making_one_never_hides(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import Scenario

        app.open_book(populated_book)
        for key in ("plan", "projection"):
            window.show_category(key)
            assert not window._views[key].scenario_choice.get_visible()
        assert not window._views["plan"].scenario_events_box.get_visible()
        window.show_category("plan")
        assert window.lookup_action("plan-new-scenario").get_enabled()
        window.show_category("projection")
        assert window.lookup_action("projection-save-scenario").get_enabled()

        with app.db.transaction("Add scenario") as txn:
            app.db.add_scenario(Scenario(name="Lean"), txn)
        for key in ("plan", "projection"):
            window.show_category(key)
            window._views[key].flush_refresh()
            assert window._views[key].scenario_choice.get_visible()
        assert window._views["plan"].scenario_events_box.get_visible()

    def test_scenario_manager_exposes_base_inheritance_and_local_override(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import Scenario
        from breadsched.gui.dialogs.scenario_manager_dialog import ScenarioManagerDialog
        from breadsched.gui.planning_context import baseline_scenario

        app.open_book(populated_book)
        base = baseline_scenario(window, app.db)
        scenario = Scenario.derived_from_base(base.assumptions, name="Inherited future")
        with app.db.transaction("Add inheriting scenario") as txn:
            app.db.add_scenario(scenario, txn)

        dialog = ScenarioManagerDialog(window, app.db, window)
        dialog.picker.set_selected(1)
        override = dialog.inherit_controls["income_growth"]
        rate = dialog.rate_controls["income_growth"]

        assert override.get_active() is False
        assert rate.get_sensitive() is False
        override.set_active(True)
        rate.set_value(1.25)
        dialog._on_save(None)

        reloaded = app.db.get_scenario(scenario.handle)
        assert reloaded is not None
        assert reloaded.assumption_sources()["income_growth"] == "Inherited future"
        assert reloaded.effective_assumptions().income_growth == Decimal("0.0125")

    def test_projection_actions_open_the_scenario_manager(self, app, window, populated_book):
        """Manage Scenarios… is in Projection's Actions menu as well as Plan's."""
        from breadsched.gui.dialogs.scenario_manager_dialog import ScenarioManagerDialog

        app.open_book(populated_book)
        window.show_category("projection")
        labels = _menu_labels(app.get_menubar())
        assert labels["win.projection-manage-scenarios"] == "_Manage Scenarios…"
        before = list(Gtk.Window.list_toplevels())
        window.lookup_action("projection-manage-scenarios").activate(None)
        opened = [
            w
            for w in Gtk.Window.list_toplevels()
            if isinstance(w, ScenarioManagerDialog) and all(w is not old for old in before)
        ]
        try:
            assert len(opened) == 1
        finally:
            for dialog in opened:
                dialog.destroy()

    def test_holdings_show_cost_basis_lots_and_gains(self, app, window, populated_book):
        from breadsched.gen.lib import Account, AccountType, Commodity, Split, Transaction
        from breadsched.gui.dialogs.holdings_dialog import HoldingsDialog

        app.open_book(populated_book)
        db = app.db
        assets = next(item for item in db.iter_accounts() if item.name == "Assets")
        checking = next(item for item in db.iter_accounts() if item.atype is AccountType.BANK)
        fund = Commodity(namespace="FUND", mnemonic="IDX", fullname="Index", fraction=1000)
        account = Account(
            name="Index",
            atype=AccountType.INVESTMENT,
            parent=assets.handle,
            commodity=fund.handle,
            commodity_scu=1000,
        )
        trades = []
        for when, quantity, value in (
            (date(2025, 1, 2), "3", "300"),
            (date(2025, 6, 2), "-1", "-150"),
            # Two for one: a change of shares with no value on either leg.
            (date(2025, 7, 1), "2", "0"),
        ):
            trade = Transaction(post_date=when, description="Trade")
            trade.currency = checking.commodity
            trade.splits = [
                Split(account.handle, Money(value), quantity=Money(quantity)),
                Split(checking.handle, -Money(value)),
            ]
            trades.append(trade)
        with db.transaction("Holding") as txn:
            db.add_commodity(fund, txn)
            db.add_account(account, txn)
            for trade in trades:
                db.add_transaction(trade, txn)

        window.show_category("accounts")
        dialog = HoldingsDialog(window, db)
        try:
            [holding] = dialog.holdings
            assert (holding.quantity, holding.cost) == (Money(4), Money(200))
            # Cost, market value, and unrealized gain, charted from the holding's values.
            [chart] = dialog.charts
            assert [series.name for series in chart.series] == [
                "Cost",
                "Market value",
                "Unrealized gain",
            ]
            assert chart.series[0].values == (holding.cost,)
            [detail] = dialog.details
            assert "realized 2025: 50.00" in detail.get_label()
            assert detail.get_label().startswith("Assets:Index: 4 shares cost 200.00")
            lines = []
            child = detail.get_child().get_first_child()
            while child is not None:
                # A sale's row is a box: its line, then Choose lots….
                label = child if isinstance(child, Gtk.Label) else child.get_first_child()
                lines.append(label.get_label())
                child = child.get_next_sibling()
            assert "Share split 2025-07-01: 2 shares became 4" in lines
            assert any(line.startswith("Sold 2025-06-02: 1 shares") for line in lines)
            assert len(dialog.choose_buttons) == 1
        finally:
            dialog.destroy()

    def _lots_book(self, app, populated_book):
        from breadsched.gen.lib import Account, AccountType, Commodity, Split, Transaction

        app.open_book(populated_book)
        db = app.db
        assets = next(item for item in db.iter_accounts() if item.name == "Assets")
        checking = next(item for item in db.iter_accounts() if item.atype is AccountType.BANK)
        fund = Commodity(namespace="FUND", mnemonic="IDX", fullname="Index", fraction=1000)
        account = Account(
            name="Index",
            atype=AccountType.INVESTMENT,
            parent=assets.handle,
            commodity=fund.handle,
            commodity_scu=1000,
        )
        trades = []
        for when, quantity, value in (
            (date(2024, 1, 10), "10", "1000"),
            (date(2025, 1, 10), "10", "1500"),
            (date(2026, 2, 1), "-5", "-1000"),
        ):
            trade = Transaction(post_date=when, description="Trade")
            trade.currency = checking.commodity
            trade.splits = [
                Split(account.handle, Money(value), quantity=Money(quantity)),
                Split(checking.handle, -Money(value)),
            ]
            trades.append(trade)
        with db.transaction("Holding") as txn:
            db.add_commodity(fund, txn)
            db.add_account(account, txn)
            for trade in trades:
                db.add_transaction(trade, txn)
        return db, account, trades

    def test_a_sale_names_its_lots_from_holdings(self, app, window, populated_book):
        from breadsched.gen.engine.cost_basis import cost_basis
        from breadsched.gui.dialogs.holdings_dialog import HoldingsDialog

        db, account, (first, second, sale) = self._lots_book(app, populated_book)
        holdings = HoldingsDialog(window, db)
        try:
            [button] = holdings.choose_buttons
            holdings.details[0].set_expanded(True)
            chooser = holdings.choose_lots(sale.handle, sale.splits[0].handle)
            assert list(chooser.entries) == [first.handle, second.handle]
            chooser.entries[first.handle].set_text("11")
            assert chooser.save() is False
            assert "more shares than it holds" in chooser.message.get_text()
            chooser.entries[first.handle].set_text("")
            chooser.entries[second.handle].set_text("5")
            assert chooser.save() is True
            [sold] = cost_basis(db, account).sales
            assert sold.specific and sold.cost == Money(750)
            # The holdings window redrew with the new gain.
            texts = [
                (row if isinstance(row, Gtk.Label) else row.get_first_child()).get_label()
                for row in _children(holdings.details[0].get_child())
            ]
            assert any(text.endswith("(named lots)") for text in texts)
            assert holdings.details[0].get_expanded()  # still open after the redraw
            again = holdings.choose_lots(sale.handle, sale.splits[0].handle)
            assert again.entries[second.handle].get_text() == "5"
            assert again.use_method() is True
            assert not cost_basis(db, account).sales[0].specific
        finally:
            holdings.destroy()

    def test_realized_gains_filter_choose_and_print(self, app, window, populated_book, monkeypatch):
        from breadsched.gui import printing
        from breadsched.gui.dialogs.realized_gains_dialog import RealizedGainsDialog

        db, account, (first, second, sale) = self._lots_book(app, populated_book)
        printed = []
        monkeypatch.setattr(printing, "print_document", lambda parent, doc: printed.append(doc))
        dialog = RealizedGainsDialog(window, db)
        try:
            assert dialog.years == [2026]
            [row] = dialog.sale_rows
            assert "gain 500.00 (the account's method)" in row.get_label()
            chooser = dialog.choose_lots(sale.handle, sale.splits[0].handle)
            chooser.entries[second.handle].set_text("5")
            assert chooser.save()
            [row] = dialog.sale_rows
            assert "gain 250.00 (named lots)" in row.get_label()
            dialog.year_choice.set_selected(1)
            assert dialog.year == 2026 and len(dialog.report.sales) == 1
            dialog.print_report()
            [document] = printed
            text = document.text()
            assert document.title == "Realized gains" and document.subtitle == "2026"
            assert "bought 2025-01-10: 5 shares, cost 750.00" in text and "named lots" in text
        finally:
            dialog.destroy()

    def test_tax_year_marks_and_prints(self, app, window, populated_book, monkeypatch):
        from breadsched.gen.lib import AccountType
        from breadsched.gui import printing
        from breadsched.gui.dialogs.tax_year_dialog import TaxYearDialog

        db, account, (first, second, sale) = self._lots_book(app, populated_book)
        expense = next(item for item in db.iter_accounts() if item.atype is AccountType.EXPENSE)
        printed = []
        monkeypatch.setattr(printing, "print_document", lambda parent, doc: printed.append(doc))
        window.activate_action("win.view-accounts", None)
        dialog = TaxYearDialog(window, db, year=2026)
        try:
            assert dialog.year == 2026 and 2026 in dialog.years
            assert self._grid_texts(dialog.gain_totals)[1][:2] == ["Long-term", "USD"]
            # The 2024 lot is sold after its anniversary: long-term.
            [line] = dialog.report.gains
            assert (line.term.value, line.acquired) == ("long", date(2024, 1, 10))
            assert dialog.accounts is None
            marks = dialog.open_marks()
            marks.account_checks[expense.handle].set_active(True)
            assert marks.save()
            assert db.get_account(expense.handle).planning.tax_relevant is True
            names = [row[0] for row in self._grid_texts(dialog.accounts)[1:]]
            assert db.full_name(expense) in names
            dialog.print_report()
            [document] = printed
            assert document.title == "Tax year 2026" and document.kind == "tax-year"
            assert db.full_name(expense) in document.text()
        finally:
            dialog.destroy()

    def test_budget_jars_group_and_print(self, app, window, populated_book, monkeypatch):
        import cairo

        from breadsched.gen.engine.activity import ReportingPeriod
        from breadsched.gen.lib import (
            AccountType,
            PeriodType,
            Recurrence,
            ScheduledSplit,
            ScheduledTransaction,
        )
        from breadsched.gui import printing
        from breadsched.gui.dialogs.budget_jars_dialog import BudgetJarsDialog

        app.open_book(populated_book)
        db = app.db
        checking = next(a for a in db.iter_accounts() if a.atype is AccountType.BANK)
        expense = next(
            a for a in db.iter_accounts() if a.atype is AccountType.EXPENSE and not a.placeholder
        )
        estimate = ScheduledTransaction(
            name="Market estimate",
            recurrence=Recurrence(PeriodType.MONTH, interval=1, start=date(2026, 1, 20)),
            splits=[
                ScheduledSplit(expense.handle, Money(600)),
                ScheduledSplit(checking.handle, Money(-600)),
            ],
        )
        estimate.placeholder = True
        with db.transaction("Estimate") as txn:
            db.add_scheduled(estimate, txn)
        printed = []
        monkeypatch.setattr(printing, "print_document", lambda parent, doc: printed.append(doc))
        window.activate_action("win.view-plan", None)
        dialog = BudgetJarsDialog(window, db, date(2026, 7, 1), date(2026, 9, 30))
        try:
            names = [row.get_label() for row in dialog.account_rows]
            assert any(
                db.full_name(expense) in name and "Market estimate" in name for name in names
            )
            # Each scheduled jar opens its current occurrence's window.
            assert dialog.match_buttons
            from breadsched.gui.dialogs.match_dialog import OccurrenceMatchWindow

            matcher = dialog.open_matching(estimate.occurrence_key(date(2026, 9, 20)))
            assert isinstance(matcher, OccurrenceMatchWindow)
            matcher.destroy()
            assert len(dialog.report.labels) == 3
            # Each account shows planned against actual and its jar levels as charts.
            assert [chart.model.title.split(": ")[1] for chart in dialog.charts[:2]] == [
                "planned and actual",
                "jar levels",
            ]
            draws = dialog.charts[0]
            draws.set_size_request(600, 240)
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 600, 240)
            draws._draw(None, cairo.Context(surface), 600, 240)
            bar = draws.layout.bars[0]
            tip = draws.tooltip_at(bar.x + bar.width / 2, bar.y + bar.height / 2)
            value = draws.model.series[bar.series].values[bar.category]
            assert tip.startswith(f"{draws.model.categories[bar.category]}, Planned: ")
            assert value.format(parens_negative=True) in tip
            assert draws.tooltip_at(1, 1) is None
            dialog.period_choice.set_selected(list(ReportingPeriod).index(ReportingPeriod.QUARTER))
            assert dialog.period is ReportingPeriod.QUARTER and len(dialog.report.labels) == 1
            dialog.print_report()
            [document] = printed
            assert document.kind == "budget-jars" and "by quarter" in document.subtitle
            assert "planned and actual" in document.text()
            assert db.full_name(expense) in document.text()
        finally:
            dialog.destroy()

    @staticmethod
    def _grid_texts(grid) -> list[list[str]]:
        rows: dict[int, dict[int, str]] = {}
        child = grid.get_first_child()
        while child is not None:
            column, row, _w, _h = grid.query_child(child)
            rows.setdefault(row, {})[column] = child.get_label()
            child = child.get_next_sibling()
        return [[cells[index] for index in sorted(cells)] for _row, cells in sorted(rows.items())]

    def test_retirement_drawdowns_are_added_edited_and_removed(self, app, window, populated_book):
        from breadsched.gen.lib import Account, AccountType, Money, Scenario
        from breadsched.gen.services import drawdown_accounts
        from breadsched.gui.dialogs.drawdown_dialog import DrawdownEditDialog, DrawdownsDialog
        from breadsched.gui.dialogs.scenario_manager_dialog import ScenarioManagerDialog

        app.open_book(populated_book)
        db = app.db
        assets = next(item for item in db.iter_accounts() if item.name == "Assets")
        scenario = Scenario(name="Retire", start=date(2030, 1, 1), years=10)
        with db.transaction("Retirement setup") as txn:
            ira = Account(name="IRA", atype=AccountType.RETIREMENT, parent=assets.handle)
            db.add_account(ira, txn)
            db.add_scenario(scenario, txn)
        _sources, targets = drawdown_accounts(db)

        manager = ScenarioManagerDialog(window, db, window)
        index = next(
            i for i, item in enumerate(manager._scenarios, 1) if item.handle == scenario.handle
        )
        manager.picker.set_selected(index)
        assert manager.drawdown_button.get_sensitive() is True
        assert manager.drawdown_summary.get_text() == "0 retirement drawdown(s)."

        saved: list[str] = []
        listing = DrawdownsDialog(manager, db, db.get_scenario(scenario.handle), saved.append)
        editor = DrawdownEditDialog(listing, db, listing.scenario, None, listing._after_commit)
        editor.account_picker.set_selected(editor._sources.index(ira.handle))
        editor.into_picker.set_selected(editor._targets.index(targets[0]))
        editor.start_entry.set_text("2031-07-01")
        editor.amount_entry.set_text("0")
        editor._on_save(None)
        assert editor.status.get_text() == "The yearly amount must be more than zero"
        assert db.get_scenario(scenario.handle).drawdowns == []

        editor.amount_entry.set_text("36000")
        editor._on_save(None)
        (stored,) = db.get_scenario(scenario.handle).drawdowns
        assert (stored.account, stored.into, stored.annual_amount) == (
            ira.handle,
            targets[0],
            Money(36000),
        )
        assert stored.escalate is True and saved == [scenario.handle]
        assert "36,000.00 a year, rising with inflation" in listing.picker.get_model().get_string(0)

        change = DrawdownEditDialog(listing, db, listing.scenario, stored, listing._after_commit)
        assert change.amount_choice.get_active() is True
        change.rate_choice.set_active(True)
        assert change.amount_entry.get_sensitive() is False
        change.rate_entry.set_text("4.1")
        change._on_save(None)
        (changed,) = db.get_scenario(scenario.handle).drawdowns
        assert changed.handle == stored.handle
        assert (changed.annual_rate, changed.annual_amount) == (Decimal("0.041"), None)
        assert "4.1% of the balance a year" in listing.picker.get_model().get_string(0)

        listing._on_remove(None)
        assert db.get_scenario(scenario.handle).drawdowns == []
        manager._reload(scenario.handle)
        assert manager.drawdown_summary.get_text() == "0 retirement drawdown(s)."

    def test_a_child_scenario_shows_and_leaves_out_inherited_items(
        self, app, window, populated_book
    ):
        """A child's drawdowns and dated assumptions list the parent's, marked as from
        it; Inherited items… leaves one out of the child only, and Inherit again
        brings it back."""
        from breadsched.gen.lib import (
            Account,
            AccountType,
            AssumptionPeriod,
            Drawdown,
            Money,
            Scenario,
        )
        from breadsched.gen.services import drawdown_accounts
        from breadsched.gui.dialogs.drawdown_dialog import DrawdownsDialog
        from breadsched.gui.dialogs.inherited_items_dialog import InheritedItemsDialog
        from breadsched.gui.dialogs.scenario_manager_dialog import (
            AssumptionTimelineDialog,
            ScenarioManagerDialog,
        )
        from breadsched.gui.planning_context import baseline_scenario

        app.open_book(populated_book)
        db = app.db
        base = baseline_scenario(window, db)
        assets = next(item for item in db.iter_accounts() if item.name == "Assets")
        with db.transaction("Retirement setup") as txn:
            ira = Account(name="IRA", atype=AccountType.RETIREMENT, parent=assets.handle)
            db.add_account(ira, txn)
        _sources, targets = drawdown_accounts(db)
        parent = Scenario.derived_from_base(base.assumptions, name="Retire")
        rule = Drawdown(ira.handle, targets[0], date(2031, 1, 1), annual_amount=Money("24000"))
        parent.drawdowns.append(rule)
        parent.assumption_periods.append(AssumptionPeriod(date(2032, 1, 1), description="Slow"))
        with db.transaction("Parent") as txn:
            db.add_scenario(parent, txn)
        child = Scenario.derived_from_base(
            base.assumptions, name="Retire lean", parent_handle=parent.handle
        )
        with db.transaction("Child") as txn:
            db.add_scenario(child, txn)

        manager = ScenarioManagerDialog(window, db, window)
        manager.picker.set_selected(
            next(i for i, item in enumerate(manager._scenarios, 1) if item.handle == child.handle)
        )
        assert manager.inherited_button.get_sensitive() is True
        assert manager.drawdown_summary.get_text() == "1 retirement drawdown(s)."

        found = db.get_scenario(child.handle)
        drawdowns = DrawdownsDialog(manager, db, found)
        assert drawdowns.picker.get_model().get_string(0).endswith("(from Retire)")
        timeline = AssumptionTimelineDialog(manager, db, found, lambda _handle: None)
        assert timeline.picker.get_model().get_string(0).endswith("(from Retire)")

        saved: list[str] = []
        items = InheritedItemsDialog(manager, db, found, saved.append)
        texts = [
            items.inherited_picker.get_model().get_string(i)
            for i in range(items.inherited_picker.get_model().get_n_items())
        ]
        index = next(i for i, text in enumerate(texts) if text.startswith("Retirement drawdown"))
        items.inherited_picker.set_selected(index)
        items._set(False)
        assert db.get_scenario(child.handle).effective_drawdowns == []
        assert [item.handle for item in db.get_scenario(parent.handle).drawdowns] == [rule.handle]
        assert saved == [child.handle]
        assert items.left_out_picker.get_model().get_string(0).startswith("Retirement drawdown")

        items.left_out_picker.set_selected(0)
        items._set(True)
        assert [item.handle for item in db.get_scenario(child.handle).effective_drawdowns] == [
            rule.handle
        ]
        assert items.left_out_picker.get_model().get_n_items() == 0

    def test_scenario_events_lists_and_removes_an_estimate(self, app, window, populated_book):
        """Scenario events… lists the scenario's estimates (a child's parent's marked as
        from it) and Remove takes one out of the scenario."""
        from breadsched.gen.lib import Scenario, ScenarioSchedule
        from breadsched.gui.dialogs.scenario_events_dialog import ScenarioEventsDialog
        from breadsched.gui.dialogs.scenario_manager_dialog import ScenarioManagerDialog
        from breadsched.gui.planning_context import baseline_scenario

        app.open_book(populated_book)
        db = app.db
        base = baseline_scenario(window, db)
        rent = db.get_account_by_name("Expenses:Rent")
        bank = db.get_account_by_name("Assets:Checking Account")
        estimate = ScenarioSchedule(
            name="Travel",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2027, 1, 10)),
            splits=[
                ScheduledSplit(rent.handle, Money("300")),
                ScheduledSplit(bank.handle, Money("-300")),
            ],
        )
        parent = Scenario.derived_from_base(base.assumptions, name="Travel more")
        parent.schedule_overrides.append(estimate)
        with db.transaction("Parent") as txn:
            db.add_scenario(parent, txn)
        child = Scenario.derived_from_base(
            base.assumptions, name="Travel later", parent_handle=parent.handle
        )
        with db.transaction("Child") as txn:
            db.add_scenario(child, txn)

        manager = ScenarioManagerDialog(window, db, window)
        manager.picker.set_selected(
            next(i for i, item in enumerate(manager._scenarios, 1) if item.handle == child.handle)
        )
        assert manager.events_button.get_sensitive() is True
        saved: list[str] = []
        events = ScenarioEventsDialog(manager, db, db.get_scenario(child.handle), saved.append)
        assert events.picker.get_model().get_string(0) == "Travel — Estimate (from Travel more)"
        events._on_remove(None)
        assert db.get_scenario(child.handle).effective_schedule_overrides == []
        assert [item.handle for item in db.get_scenario(parent.handle).schedule_overrides] == [
            estimate.handle
        ]
        assert saved == [child.handle] and events.picker.get_model().get_n_items() == 0

    def test_scenario_manager_reparents_without_offering_a_descendant(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import Scenario
        from breadsched.gui.dialogs.scenario_manager_dialog import (
            ScenarioDeleteDialog,
            ScenarioManagerDialog,
        )
        from breadsched.gui.planning_context import baseline_scenario

        app.open_book(populated_book)
        base = baseline_scenario(window, app.db)
        parent = Scenario.derived_from_base(base.assumptions, name="A parent")
        with app.db.transaction("Add parent") as txn:
            app.db.add_scenario(parent, txn)
        child = Scenario.derived_from_base(base.assumptions, name="B child")
        with app.db.transaction("Add child") as txn:
            app.db.add_scenario(child, txn)

        dialog = ScenarioManagerDialog(window, app.db, window)
        child_index = next(
            index for index, item in enumerate(dialog._scenarios, 1) if item.handle == child.handle
        )
        dialog.picker.set_selected(child_index)
        dialog.parent_picker.set_selected(dialog._parent_handles.index(parent.handle))
        dialog._on_save(None)

        reloaded = app.db.get_scenario(child.handle)
        assert reloaded is not None
        assert reloaded.parent_handle == parent.handle

        parent_index = next(
            index for index, item in enumerate(dialog._scenarios, 1) if item.handle == parent.handle
        )
        dialog.picker.set_selected(parent_index)
        assert child.handle not in dialog._parent_handles
        delete_dialog = ScenarioDeleteDialog(dialog, app.db, parent, lambda: None)
        assert delete_dialog.children == ["B child"]
        assert delete_dialog.delete_button.get_sensitive() is False

    def test_baseline_actions_stay_disabled_when_saved_scenarios_exist(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import Scenario

        app.open_book(populated_book)
        with app.db.transaction("Add scenario") as txn:
            app.db.add_scenario(Scenario(name="Alternate future"), txn)

        window.show_category("plan")
        view = window._views["plan"]
        assert view.scenario.get_selected() == 0
        assert view._scenario_handle is None
        assert window.lookup_action("plan-add-estimate").get_enabled() is False
        assert window.lookup_action("plan-alter-baseline").get_enabled() is False
        assert window.lookup_action("plan-suppress-baseline").get_enabled() is False

        selected = next(
            index
            for index, scenario in enumerate(view._scenarios, 1)
            if scenario.name == "Alternate future"
        )
        view.scenario.set_selected(selected)
        assert window.lookup_action("plan-add-estimate").get_enabled() is True

        view.scenario.set_selected(0)
        view.flush_refresh()
        assert view._scenario_handle is None
        assert window.lookup_action("plan-add-estimate").get_enabled() is False
        assert window.lookup_action("plan-alter-baseline").get_enabled() is False
        assert window.lookup_action("plan-suppress-baseline").get_enabled() is False

    def test_suppressing_a_baseline_schedule_is_scenario_only(self, app, window, populated_book):
        from breadsched.gen.lib import Scenario

        app.open_book(populated_book)
        schedule = next(iter(app.db.iter_scheduled()))
        with app.db.transaction("Add scenario") as txn:
            app.db.add_scenario(Scenario(name="No recurring payment"), txn)

        window.show_category("plan")
        view = window._views["plan"]
        selected = next(
            index
            for index, scenario in enumerate(view._scenarios, 1)
            if scenario.name == "No recurring payment"
        )
        view.scenario.set_selected(selected)
        assert view.scenario_events_box.get_sensitive() is True
        assert window.lookup_action("plan-add-estimate").get_enabled() is True
        assert window.lookup_action("plan-alter-baseline").get_enabled() is True
        assert window.lookup_action("plan-suppress-baseline").get_enabled() is True
        view._suppress_baseline_schedule(schedule)

        saved = app.db.get_scenario_by_name("No recurring payment")
        assert saved is not None
        assert saved.schedule_overrides[0].source_schedule == schedule.handle
        assert saved.schedule_overrides[0].enabled is False
        assert app.db.get_scheduled(schedule.handle).enabled == schedule.enabled

    def test_projection_has_the_plans_scenario_commands(self, app, window, populated_book):
        """Scenarios drive the projection, so it offers the Plan's scenario commands:
        greyed out for the Base scenario, acting on the scenario shown once one is."""
        from breadsched.gen.lib import Scenario
        from breadsched.gui.dialogs.scenario_schedule_dialog import ScenarioScheduleDialog
        from breadsched.gui.view_catalog import VIEW_ACTIONS

        # The same five commands, with the same labels and icons, as the Plan's.
        for item in VIEW_ACTIONS["plan"][:5]:
            assert item in VIEW_ACTIONS["projection"], item.name

        app.open_book(populated_book)
        schedule = next(iter(app.db.iter_scheduled()))
        with app.db.transaction("Add scenario") as txn:
            app.db.add_scenario(Scenario(name="Projected cut"), txn)

        window.show_category("projection")
        view = window._views["projection"]
        view.flush_refresh()
        assert window.lookup_action("projection-new-scenario").get_enabled()
        assert window.lookup_action("projection-manage-scenarios").get_enabled()
        for name in ("add-estimate", "alter-baseline", "suppress-baseline"):
            assert window.lookup_action(f"projection-{name}").get_enabled() is False, name

        chosen = next(
            index
            for index, scenario in enumerate(view._scenarios, 1)
            if scenario.name == "Projected cut"
        )
        view.scenario_picker.set_selected(chosen)
        for name in ("add-estimate", "alter-baseline", "suppress-baseline"):
            assert window.lookup_action(f"projection-{name}").get_enabled() is True, name

        before = list(Gtk.Window.list_toplevels())
        window.lookup_action("projection-add-estimate").activate(None)
        opened = [
            w
            for w in Gtk.Window.list_toplevels()
            if isinstance(w, ScenarioScheduleDialog) and all(w is not old for old in before)
        ]
        try:
            assert len(opened) == 1
            assert opened[0].scenario.name == "Projected cut"
        finally:
            for dialog in opened:
                dialog.destroy()

        view._suppress_baseline_schedule(schedule)
        saved = app.db.get_scenario_by_name("Projected cut")
        assert saved is not None
        assert saved.schedule_overrides[0].source_schedule == schedule.handle
        assert saved.schedule_overrides[0].enabled is False
        assert app.db.get_scheduled(schedule.handle).enabled == schedule.enabled

        # Back to the Base scenario, which scenario events never change.
        view.scenario_picker.set_selected(0)
        for name in ("add-estimate", "alter-baseline", "suppress-baseline"):
            assert window.lookup_action(f"projection-{name}").get_enabled() is False, name

    def test_scenario_estimate_dialog_saves_a_recurring_estimate(self, app, window, populated_book):
        from breadsched.gen.lib import PeriodType, Scenario
        from breadsched.gui.dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        app.open_book(populated_book)
        with app.db.transaction("Add scenario") as txn:
            scenario = Scenario(name="Higher food")
            app.db.add_scenario(scenario, txn)
        scenario = app.db.get_scenario_by_name("Higher food")
        assert scenario is not None

        dialog = ScenarioScheduleDialog(window, app.db, scenario)
        # The schedule editor, without what only a posting carries.
        pages = dialog.pages
        titles = [
            pages.get_tab_label(pages.get_nth_page(i)).get_label()
            for i in range(pages.get_n_pages())
        ]
        assert titles == ["Basics", "Future changes", "Advanced"]
        for posting_only in ("kind", "num_entry", "docs", "auto_check", "advance_spin"):
            assert not hasattr(dialog, posting_only), posting_only
        dialog.name_entry.set_text("Weekly groceries")
        dialog.frequency.set_value(PeriodType.WEEK, 1)
        dialog.start_entry.set_text("2026-01-02")
        _schedule_lines(dialog, "300.00", category="Expenses:Groceries")
        assert dialog.save_button.get_sensitive() is True
        dialog._on_save(None)

        saved = app.db.get_scenario_by_name("Higher food")
        assert saved is not None
        assert len(saved.schedule_overrides) == 1
        estimate = saved.schedule_overrides[0]
        assert estimate.source_schedule is None
        assert estimate.placeholder is True
        assert estimate.recurrence.period is PeriodType.WEEK
        assert estimate.recurrence.interval == 1
        groceries = app.db.get_account_by_name("Expenses:Groceries").handle
        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        assert [(split.account, split.amount) for split in estimate.splits] == [
            (groceries, Money("300.00")),
            (checking, Money("-300.00")),
        ]

    def test_a_formula_scenario_estimate_saves_its_edits(self, app, window, populated_book):
        """A scenario's own estimate with formulas (a share sale priced by ``price``,
        say) saved nothing: its Save assumed a baseline schedule it replaced."""
        from breadsched.gen.lib import PeriodType, Scenario
        from breadsched.gui.dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        app.open_book(populated_book)
        scenario = Scenario(name="Higher food")
        with app.db.transaction("Add scenario") as txn:
            app.db.add_scenario(scenario, txn)
        dialog = ScenarioScheduleDialog(window, app.db, app.db.get_scenario(scenario.handle))
        dialog.name_entry.set_text("Weekly groceries")
        dialog.frequency.set_value(PeriodType.WEEK, 1)
        dialog.start_entry.set_text("2026-01-02")
        _schedule_lines(dialog, "300.00", category="Expenses:Groceries")
        dialog._on_save(None)
        dialog.destroy()
        stored = app.db.get_scenario(scenario.handle)
        estimate = stored.schedule_overrides[0]
        for split in estimate.splits:
            split.formula = "2 * 150"
        with app.db.transaction("Formula estimate") as txn:
            app.db.commit_scenario(stored, txn)
        stored = app.db.get_scenario(scenario.handle)

        again = ScenarioScheduleDialog(window, app.db, stored, current=stored.schedule_overrides[0])
        try:
            assert again._formula_mode
            again.name_entry.set_text("Weekly groceries, more")
            again.splits_panel.type_line(0, increase="2 * 160")
            again.splits_panel.type_line(1, decrease="2 * 160")
            again._validate()
            assert again.save_button.get_sensitive() is True, again.status.get_text()
            again._on_save(None)
        finally:
            again.destroy()
        (saved,) = app.db.get_scenario(scenario.handle).schedule_overrides
        assert saved.handle == estimate.handle and saved.source_schedule is None
        assert saved.name == "Weekly groceries, more"
        # Arithmetic without a name is an amount, as on any split grid.
        assert [(split.formula, split.amount) for split in saved.splits] == [
            ("", Money("320")),
            ("", Money("-320")),
        ]

    def test_scenario_dialog_can_schedule_a_direct_investment_contribution(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import (
            Account,
            AccountType,
            InvestmentActivityKind,
            Scenario,
        )
        from breadsched.gui.dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        app.open_book(populated_book)
        root = app.db.root_account()
        bank = app.db.get_account_by_name("Assets:Checking Account")
        assert root is not None and bank is not None
        holding = Account(
            name="Scenario fund",
            atype=AccountType.INVESTMENT,
            parent=root.handle,
        )
        scenario = Scenario(name="Save more")
        with app.db.transaction("Add investment scenario") as txn:
            app.db.add_account(holding, txn)
            app.db.add_scenario(scenario, txn)

        dialog = ScenarioScheduleDialog(window, app.db, scenario)
        dialog.name_entry.set_text("Monthly investment")
        dialog.detail_toggle.set_active(True)
        dialog.splits_panel.type_line(
            0, account=app.db.full_name(holding), increase="250.00", activity="contribution"
        )
        dialog.splits_panel.type_line(1, account=app.db.full_name(bank))
        dialog._validate()
        dialog._on_save(None)

        saved = app.db.get_scenario(scenario.handle)
        assert saved is not None
        classified = saved.schedule_overrides[0].splits[0]
        assert classified.account == holding.handle
        assert classified.investment_activity is InvestmentActivityKind.CONTRIBUTION

    def test_alternate_schedule_changes_only_the_saved_scenario(self, app, window, populated_book):
        from breadsched.gen.lib import (
            Money,
            PeriodType,
            Recurrence,
            Scenario,
            ScheduledSplit,
            ScheduledTransaction,
        )
        from breadsched.gui.dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        app.open_book(populated_book)
        rent = app.db.get_account_by_name("Expenses:Rent")
        checking = app.db.get_account_by_name("Assets:Checking Account")
        schedule = ScheduledTransaction(
            name="Scenario rent",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(rent.handle, Money("1800.00")),
                ScheduledSplit(checking.handle, Money("-1800.00")),
            ],
            growth_policy="income",
        )
        schedule.placeholder = True
        scenario = Scenario(name="Higher rent")
        with app.db.transaction("Scenario fixture") as txn:
            app.db.add_scheduled(schedule, txn)
            app.db.add_scenario(scenario, txn)

        scenario = app.db.get_scenario_by_name("Higher rent")
        schedule = app.db.get_scheduled(schedule.handle)
        assert scenario is not None and schedule is not None
        dialog = ScenarioScheduleDialog(window, app.db, scenario, source=schedule)
        assert dialog.growth_policy.get_selected() == 2
        # The baseline's splits, on the grid.
        assert dialog.sheet.line_values()[:2] == [
            (rent.handle, Money("1800.00"), ""),
            (checking.handle, Money("-1800.00"), ""),
        ]
        dialog.splits_panel.type_line(0, increase="2100.00")
        dialog.splits_panel.type_line(1, decrease="2100.00")
        dialog.growth_policy.set_selected(3)
        dialog._validate()
        dialog._on_save(None)

        saved = app.db.get_scenario_by_name("Higher rent")
        baseline = app.db.get_scheduled(schedule.handle)
        assert saved is not None and baseline is not None
        assert saved.schedule_overrides[0].source_schedule == schedule.handle
        assert saved.schedule_overrides[0].splits[0].amount == Money("2100.00")
        assert saved.schedule_overrides[0].growth_policy.value == "inflation"
        assert baseline.splits[0].amount == Money("1800.00")
        assert baseline.growth_policy.value == "income"

    def test_an_alternate_keeps_and_saves_its_versions(self, app, window, populated_book):
        """A baseline's versions are loaded into its alternate, and the alternate
        saves them, as a baseline schedule's editor does."""
        from breadsched.gen.lib import (
            Money,
            PeriodType,
            Recurrence,
            Scenario,
            ScheduledSplit,
            ScheduledTransaction,
            ScheduledVersion,
        )
        from breadsched.gui.dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        app.open_book(populated_book)
        rent = app.db.get_account_by_name("Expenses:Rent")
        checking = app.db.get_account_by_name("Assets:Checking Account")
        change = date(2027, 1, 1)
        schedule = ScheduledTransaction(
            name="Rent with a rise",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(rent.handle, Money("1800.00")),
                ScheduledSplit(checking.handle, Money("-1800.00")),
            ],
        )
        schedule.versions = [
            ScheduledVersion(
                "from",
                [
                    ScheduledSplit(rent.handle, Money("1900.00")),
                    ScheduledSplit(checking.handle, Money("-1900.00")),
                ],
                start=change,
            ),
            ScheduledVersion.moving("month", schedule.splits, Money("2000.00"), month=12),
        ]
        scenario = Scenario(name="Rent rises")
        with app.db.transaction("Scenario fixture") as txn:
            app.db.add_scheduled(schedule, txn)
            app.db.add_scenario(scenario, txn)
        dialog = ScenarioScheduleDialog(window, app.db, scenario, source=schedule)
        assert len(dialog.versions_editor) == 2
        assert dialog.pages.tab_label("Future changes") == "Future changes (2)"
        dialog._on_save(None)
        [saved] = app.db.get_scenario(scenario.handle).schedule_overrides
        assert saved.versions == schedule.versions

    def test_scenario_formula_schedule_keeps_its_legs_when_metadata_changes(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import (
            Money,
            PeriodType,
            Recurrence,
            Scenario,
            ScenarioSchedule,
            ScheduledSplit,
            ScheduledTransaction,
            ScheduledVersion,
        )
        from breadsched.gui.dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        app.open_book(populated_book)
        expense = app.db.get_account_by_name("Expenses:Rent")
        checking = app.db.get_account_by_name("Assets:Checking Account")
        source = ScheduledTransaction(
            name="Formula fixture",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(expense.handle, formula="base"),
                ScheduledSplit(checking.handle, formula="-base"),
            ],
        )
        source.versions = [
            ScheduledVersion.moving("from", source.splits, Money("130"), start=date(2027, 1, 1)),
            ScheduledVersion.moving("once", source.splits, Money("140"), start=date(2026, 3, 1)),
        ]
        source.variables = {"base": "125"}
        current = ScenarioSchedule.from_scheduled(source)
        scenario = Scenario(name="Formula scenario", schedule_overrides=[current])

        dialog = ScenarioScheduleDialog(window, app.db, scenario, source=source, current=current)
        assert dialog.save_button.get_sensitive() is True
        # Its legs are on the split grid, formulas in their amount columns.
        assert dialog.splits_panel.get_visible() is True
        assert [line.increase for line in dialog.sheet.typed_lines()] == ["base", "-base"]

        dialog.name_entry.set_text("Updated formula fixture")
        dialog.start_entry.set_text("2026-02-01")
        rebuilt = dialog.build()

        assert rebuilt.name == "Updated formula fixture"
        assert rebuilt.recurrence.start == date(2026, 2, 1)
        assert [split.serialize() for split in rebuilt.splits] == [
            split.serialize() for split in current.splits
        ]
        assert rebuilt.variables == current.variables
        assert rebuilt.versions == current.versions
        assert rebuilt.source_schedule == source.handle

    def test_scenario_formula_schedule_allows_validated_formula_edits(
        self, app, window, populated_book
    ):
        from breadsched.gen.lib import (
            PeriodType,
            Recurrence,
            Scenario,
            ScenarioSchedule,
            ScheduledSplit,
            ScheduledTransaction,
            evaluate,
        )
        from breadsched.gui.dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        app.open_book(populated_book)
        expense = app.db.get_account_by_name("Expenses:Rent")
        checking = app.db.get_account_by_name("Assets:Checking Account")
        source = ScheduledTransaction(
            name="Scenario formula fixture",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(expense.handle, formula="base"),
                ScheduledSplit(checking.handle, formula="-base"),
            ],
        )
        source.variables = {"base": "100"}
        current = ScenarioSchedule.from_scheduled(source)
        scenario = Scenario(name="Formula variant", schedule_overrides=[current])

        dialog = ScenarioScheduleDialog(window, app.db, scenario, source=source, current=current)
        dialog.formula_variables_entry.set_text("base=120; factor=2")
        dialog.splits_panel.type_line(0, increase="base * factor")
        dialog.splits_panel.type_line(1, increase="-(base * factor)")
        dialog._validate()
        assert dialog.save_button.get_sensitive() is True

        rebuilt = dialog.build()
        assert rebuilt.variables == {"base": "120", "factor": "2"}
        assert [split.formula for split in rebuilt.splits] == [
            "base * factor",
            "-(base * factor)",
        ]
        context = dict(rebuilt.variables)
        context.update({"period": 1, "i": 1})
        assert evaluate(rebuilt.splits[0].formula, context) == 240
        assert rebuilt.source_schedule == source.handle

        dialog.splits_panel.type_line(0, increase="unknown_name + 1")
        dialog._validate()
        assert dialog.save_button.get_sensitive() is False
        assert "formula" in dialog.status.get_text().lower()


class TestImportReview:
    """Issue #117: GnuCash changes to reconciled transactions are reviewed in a batch."""

    @pytest.fixture
    def held_book(self, app, tmp_path, gnucash_sqlite_path):
        import sqlite3

        from breadsched.cli.main import main as cli
        from breadsched.gen.engine import ledger
        from breadsched.gen.engine import reconciliation as reconcile_engine

        source = gnucash_sqlite_path
        path = tmp_path / "held.breadsched"
        cli(["init", str(path)])
        cli(["import", str(path), source.path, "--no-infer"])
        db = DbSQLite()
        db.load(str(path))
        try:
            checking = [
                item
                for item in db.iter_transactions()
                if any(split.account == source.ids.checking for split in item.splits)
            ]
            statement = max(item.post_date for item in checking)
            reconciliation = reconcile_engine.start(
                db,
                source.ids.checking,
                statement,
                ledger.balance_amount(db, source.ids.checking, statement).value,
            )
            reconcile_engine.set_selection(
                db,
                reconciliation.handle,
                [
                    s.handle
                    for item in checking
                    for s in item.splits
                    if s.account == source.ids.checking
                ],
            )
            reconcile_engine.complete(db, reconciliation.handle)
            handles = {item.description: item.handle for item in checking}
        finally:
            db.close()
        with closing(sqlite3.connect(source.path)) as gnucash, gnucash:
            gnucash.execute(
                "UPDATE transactions SET description='Rent (edited)' WHERE guid=?",
                (handles["Rent"],),
            )
            gnucash.execute(
                "UPDATE splits SET value_num=value_num+100, quantity_num=quantity_num+100 "
                "WHERE tx_guid=? AND account_guid=?",
                (handles["Payroll deposit"], source.ids.checking),
            )
            gnucash.execute(
                "UPDATE splits SET value_num=value_num-100, quantity_num=quantity_num-100 "
                "WHERE tx_guid=? AND account_guid=?",
                (handles["Payroll deposit"], source.ids.salary),
            )
        cli(["import", str(path), source.path, "--no-infer", "--since", "all"])
        app.open_book(str(path))
        return app, handles

    def _dialog(self, app, window):
        from breadsched.gen.services import pending_import_changes
        from breadsched.gui.dialogs.import_review_dialog import ImportReviewDialog

        changes = pending_import_changes(app.db)
        return ImportReviewDialog(window, app.db, changes), changes

    def test_dialog_defaults_to_deciding_later(self, held_book, window):
        from breadsched.gen.services import HeldImportDecision

        app, _handles = held_book
        dialog, changes = self._dialog(app, window)
        assert len(changes) == 2
        assert dialog.get_transient_for() is window
        assert all(dialog.decision(i) is HeldImportDecision.LATER for i in range(2))
        assert dialog.apply() == (0, 0)
        assert len(self._dialog(app, window)[1]) == 2

    def test_a_held_deletion_asks_whether_to_delete_it_here_too(
        self, app, window, tmp_path, gnucash_sqlite_path
    ):
        import sqlite3

        from breadsched.cli.main import main as cli
        from breadsched.gen.services import HeldImportDecision

        source = gnucash_sqlite_path
        path = tmp_path / "deleted.breadsched"
        cli(["init", str(path)])
        cli(["import", str(path), source.path, "--no-infer"])
        with closing(sqlite3.connect(source.path)) as gnucash, gnucash:
            guid = gnucash.execute(
                "SELECT guid FROM transactions WHERE description='Rent'"
            ).fetchone()[0]
            gnucash.execute("UPDATE splits SET reconcile_state='y' WHERE tx_guid=?", (guid,))
        cli(["import", str(path), source.path, "--no-infer", "--since", "all"])
        with closing(sqlite3.connect(source.path)) as gnucash, gnucash:
            gnucash.execute("DELETE FROM splits WHERE tx_guid=?", (guid,))
            gnucash.execute("DELETE FROM transactions WHERE guid=?", (guid,))
        cli(["import", str(path), source.path, "--no-infer", "--since", "all"])
        app.open_book(str(path))

        dialog, [change] = self._dialog(app, window)
        assert change.deleted and change.transaction == guid
        chooser = dialog.choosers[0]
        labels = [
            chooser.get_model().get_string(i) for i in range(chooser.get_model().get_n_items())
        ]
        assert labels == ["Keep the transaction", "Delete it here too", "Decide later"]
        dialog.select(0, HeldImportDecision.USE_SOURCE)
        assert dialog.apply() == (0, 1)
        assert app.db.get_transaction(guid) is None

    def test_blocked_change_cannot_use_gnucash_version(self, held_book, window):
        from breadsched.gen.services import HeldImportDecision

        app, handles = held_book
        dialog, changes = self._dialog(app, window)
        dialog.set_all(HeldImportDecision.USE_SOURCE)
        chosen = {
            change.transaction: dialog.decision(index) for index, change in enumerate(changes)
        }
        assert chosen[handles["Rent"]] is HeldImportDecision.USE_SOURCE
        assert chosen[handles["Payroll deposit"]] is HeldImportDecision.LATER

        assert dialog.apply() == (0, 1)
        assert app.db.get_transaction(handles["Rent"]).description == "Rent (edited)"
        [remaining] = self._dialog(app, window)[1]
        assert remaining.transaction == handles["Payroll deposit"]
        assert remaining.blocked_by

    def test_keep_breadsched_version_is_not_asked_again(self, held_book, window):
        from breadsched.gen.services import HeldImportDecision

        app, handles = held_book
        dialog, _changes = self._dialog(app, window)
        dialog.set_all(HeldImportDecision.KEEP_LOCAL)
        assert dialog.apply() == (2, 0)
        assert app.db.get_transaction(handles["Rent"]).description == "Rent"
        assert self._dialog(app, window)[1] == []

    def test_import_dialog_offers_the_review_after_holding_changes(self, held_book, window):
        from breadsched.gui.dialogs.import_dialog import ImportDialog

        app, _handles = held_book
        review = ImportDialog(window, app.db).present_held_review()
        try:
            assert review is not None
            assert len(review.changes) == 2
        finally:
            review.destroy()

    def test_opening_the_book_presents_the_review_before_due_schedules(
        self, app, held_book, monkeypatch
    ):

        calls = []
        shown = []
        production_window = ViewManager(app)
        original = production_window.prompt_for_held_imports

        def held():
            calls.append("held")
            shown.append(original())
            return shown[-1]

        monkeypatch.setattr(production_window, "prompt_for_held_imports", held)
        monkeypatch.setattr(production_window, "prompt_for_due", lambda: calls.append("due"))
        try:
            production_window.book_opened(app.db, app.db.path)
            production_window.present()
            assert _spin(lambda: bool(calls))
            assert calls == ["held"]
            [review] = shown
            assert type(review).__name__ == "ImportReviewDialog"
            review.close()
            assert _spin(lambda: len(calls) == 2)  # the next dialog takes its turn
            assert calls == ["held", "due"]
        finally:
            production_window.destroy()


class TestDueReview:
    """Item 6: due occurrences are decided one at a time, not posted for you."""

    @pytest.fixture
    def due_book(self, app, window, tmp_path):
        from breadsched.cli.main import main as cli
        from breadsched.gen.db.sqlite import DbSQLite
        from breadsched.gen.lib import (
            Money,
            PeriodType,
            Recurrence,
            ScheduledSplit,
            ScheduledTransaction,
        )

        path = tmp_path / "due.breadsched"
        cli(["init", str(path)])
        db = DbSQLite()
        db.load(str(path))
        accounts = {db.full_name(a): a.handle for a in db.iter_accounts()}
        with db.transaction("Add schedule") as txn:
            db.add_scheduled(
                ScheduledTransaction(
                    name="Rent",
                    recurrence=Recurrence(PeriodType.MONTH, start=date(2020, 1, 1)),
                    splits=[
                        ScheduledSplit(accounts["Expenses"], Money("1800.00")),
                        ScheduledSplit(accounts["Assets"], Money("-1800.00")),
                    ],
                    auto_create=True,
                ),
                txn,
            )
        db.close()
        app.open_book(str(path))
        return app

    @pytest.fixture
    def upcoming_book(self, app, window, tmp_path):
        """A rent bill first due in ten days, entered 3 and reminded 12 days ahead."""
        from breadsched.cli.main import main as cli
        from breadsched.gen.db.sqlite import DbSQLite
        from breadsched.gen.lib import (
            Money,
            PeriodType,
            Recurrence,
            ScheduledSplit,
            ScheduledTransaction,
        )

        path = tmp_path / "upcoming.breadsched"
        cli(["init", str(path)])
        db = DbSQLite()
        db.load(str(path))
        accounts = {db.full_name(a): a.handle for a in db.iter_accounts()}
        with db.transaction("Add schedule") as txn:
            db.add_scheduled(
                ScheduledTransaction(
                    name="Rent",
                    recurrence=Recurrence(PeriodType.WEEK, start=date.today() + timedelta(days=10)),
                    splits=[
                        ScheduledSplit(accounts["Expenses"], Money("1800.00")),
                        ScheduledSplit(accounts["Assets"], Money("-1800.00")),
                    ],
                    advance_days=3,
                    remind_days=12,
                ),
                txn,
            )
        db.close()
        app.open_book(str(path))
        return app

    def test_enter_next_and_skip_next_resolve_an_occurrence_early(self, upcoming_book, window):
        # #351: the next occurrence could only be posted once it was due.
        from breadsched.gen.services import DueDecision
        from breadsched.gui.dialogs.posted_dialog import PostedTransactionsDialog

        db = upcoming_book.db
        [sched] = db.iter_scheduled()
        first = date.today() + timedelta(days=10)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        view.select_schedule(sched.handle)
        assert window.lookup_action("scheduled-enter-next").get_enabled() is True
        assert window.lookup_action("scheduled-skip-next").get_enabled() is True
        assert first.isoformat() in view.next_note.get_text()

        assert view.resolve_next(DueDecision.SKIP) is True
        assert db.summary()["txn"] == 0
        assert first in db.get_scheduled(sched.handle).skipped
        assert "Skipped Rent" in view.status.get_text()

        # Hold the windows themselves: ids of wrappers freed after the snapshot can
        # be reused by the new dialog's, which then looked as if it was open before.
        before = list(Gtk.Window.list_toplevels())
        assert view.resolve_next(DueDecision.POST) is True
        opened = [
            w
            for w in Gtk.Window.list_toplevels()
            if isinstance(w, PostedTransactionsDialog) and all(w is not old for old in before)
        ]
        try:
            assert len(opened) == 1
            [posted] = db.iter_transactions()
            assert posted.post_date == first + timedelta(days=7)
            assert "Entered Rent" in view.status.get_text()
        finally:
            for dialog in opened:
                dialog.destroy()

    def test_the_next_date_moves_past_an_occurrence_entered_early(self, upcoming_book, window):
        """A schedule's Next date was its next date on the calendar, so one entered
        ahead (posted in advance, or entered from Enter Next) still showed as next
        while Review Due Transactions, rightly, left it out. It is now the next
        occurrence still to enter or skip."""
        from breadsched.gen.engine import schedule as schedule_engine
        from breadsched.gen.services import DueDecision
        from breadsched.gui.widgets.date_entry import shown_date

        db = upcoming_book.db
        [sched] = db.iter_scheduled()
        first = date.today() + timedelta(days=10)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        assert view._next_date(sched) == first
        view.select_schedule(sched.handle)
        assert view.resolve_next(DueDecision.SKIP) is True
        view.refresh()
        stored = db.get_scheduled(sched.handle)
        assert view._next_date(stored) == first + timedelta(days=7)
        schedule_engine.post_occurrences(db, [schedule_engine.next_pending(db, stored)])
        view.refresh()
        stored = db.get_scheduled(sched.handle)
        assert view._next_date(stored) == first + timedelta(days=14)
        assert view._next_text(stored) == shown_date(first + timedelta(days=14))

    @staticmethod
    def _share_legs(count: int):
        from breadsched.gen.services import LegQuote

        return [
            LegQuote(
                schedule="s",
                when=date(2026, 11, 15),
                name=f"401(k) payroll {n}",
                account="a",
                account_name="Assets:Retirement:401k Fund",
                commodity="c",
                mnemonic=f"FUND{n}",
                currency="USD",
                value=Money("500"),
                price=None,
                price_date=None,
                price_source="",
                shares=None,
                quote_source="",
            )
            for n in range(count)
        ]

    @pytest.mark.parametrize("count", [3, 12])
    def test_the_share_price_table_is_tall_enough_to_type_in(self, window, count):
        """The dialog was 320 high whatever it held, so notes above the table (a
        fund with no online quote) left the table one line tall until resized."""
        from breadsched.gen.services.quotes import QuoteFailure
        from breadsched.gui.dialogs.share_prices import MIN_TABLE_HEIGHT, SharePricesDialog

        legs = self._share_legs(count)
        failures = [
            QuoteFailure(leg.mnemonic, "alphavantage", "no Alpha Vantage key is set in Preferences")
            for leg in legs
        ]
        dialog = SharePricesDialog(window, legs, failures, lambda _prices: None)
        try:
            dialog.present()
            _spin(lambda: dialog.table.get_height() > 0)
            grid = dialog.table.get_child()
            if not isinstance(grid, Gtk.Grid):
                grid = grid.get_child()
            whole = grid.measure(Gtk.Orientation.VERTICAL, -1)[1]
            assert dialog.table.get_min_content_height() == min(whole, MIN_TABLE_HEIGHT)
            # The table is shown whole where the screen allows, and never less than
            # its minimum, so a leg's entries can be read and typed in.
            assert dialog.table.get_height() >= min(whole, MIN_TABLE_HEIGHT)
            if count == 3:
                assert dialog.table.get_height() >= whole
        finally:
            dialog.destroy()

    def test_shares_a_schedule_buys_are_asked_for_then_entered(
        self, app, window, tmp_path, monkeypatch
    ):
        # #417: a 401(k) leg was entered as shares equal to its dollar value.
        from decimal import Decimal

        from breadsched.cli.main import main as cli
        from breadsched.gen.db.sqlite import DbSQLite
        from breadsched.gen.lib import (
            Account,
            AccountType,
            Commodity,
            Money,
            PeriodType,
            Recurrence,
            ScheduledSplit,
            ScheduledTransaction,
        )
        from breadsched.gen.services import DueDecision
        from breadsched.gen.services.quotes import FetchedQuote
        from breadsched.gui.dialogs import share_prices
        from breadsched.gui.dialogs.due_dialog import POST, DueDialog
        from breadsched.gui.dialogs.posted_dialog import PostedTransactionsDialog
        from breadsched.gui.dialogs.share_prices import SharePricesDialog

        path = tmp_path / "shares.breadsched"
        cli(["init", str(path)])
        db = DbSQLite()
        db.load(str(path))
        accounts = {db.full_name(a): a.handle for a in db.iter_accounts()}
        today = date.today()
        fund = Commodity(namespace="FUND", mnemonic="TDF2050", fullname="Target", fraction=1000)
        with db.transaction("401(k)") as txn:
            db.add_commodity(fund, txn)
            k401 = Account(
                name="401(k)",
                atype=AccountType.RETIREMENT,
                parent=accounts["Assets"],
                commodity=fund.handle,
            )
            db.add_account(k401, txn)
            db.add_scheduled(
                ScheduledTransaction(
                    name="Payroll",
                    recurrence=Recurrence(PeriodType.WEEK, start=today),
                    splits=[
                        ScheduledSplit(k401.handle, Money("500.00")),
                        ScheduledSplit(accounts["Assets"], Money("-500.00")),
                    ],
                ),
                txn,
            )
        db.close()
        app.open_book(str(path))
        db = app.db
        [sched] = db.iter_scheduled()

        def opened(kind):
            return [w for w in Gtk.Window.list_toplevels() if isinstance(w, kind)]

        from breadsched.api.local import book_server

        reviews = book_server(db).due_review()
        dialog = DueDialog(window, db, reviews)
        try:
            dialog.set_all(POST)
            dialog._on_apply(None)
            [asking] = opened(SharePricesDialog)
            # No price stored: Enter asks for one and enters nothing.
            assert asking.enter() is False
            assert "TDF2050" in asking.message.get_text()
            assert db.summary()["txn"] == 0
            price, shares = asking.entries[0]
            price.set_text("40")
            assert shares.get_text() == "12.5"
            shares.set_text("12.345")
            assert asking.enter() is True
            [posted] = db.iter_transactions()
            leg = next(s for s in posted.splits if s.account == k401.handle)
            assert (leg.value, leg.quantity) == (Money("500.00"), Money("12.345"))
        finally:
            for window_ in opened(SharePricesDialog) + opened(PostedTransactionsDialog):
                window_.destroy()
            dialog.destroy()

        # The typed shares saved today's price: the next payday's shares use it.
        [saved] = db.iter_prices()
        assert saved.quote_date == today and saved.value.quantize(10000) == Money("40.5022")
        # Without it, and with a quote source, Enter next fetches a quote first.
        with db.transaction("Quote source") as txn:
            db.remove_price(saved.handle, txn)
            fund.quote_source = "tsp"
            db.commit_commodity(fund, txn)

        class Fetcher:
            def fetch(self, requests, currency):
                return [
                    FetchedQuote(r.symbol, r.source, Decimal("50"), currency, today, "tsp.gov")
                    for r in requests
                ], []

        monkeypatch.setattr(share_prices, "default_fetcher", Fetcher)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        view.select_schedule(sched.handle)
        try:
            assert view.resolve_next(DueDecision.POST) is True
            assert _spin(lambda: bool(opened(SharePricesDialog)))
            [asking] = opened(SharePricesDialog)
            assert asking.entries[0][1].get_text() == "10"
            assert asking.enter() is True
            entered = sorted(db.iter_transactions(), key=lambda t: t.post_date)[-1]
            leg = next(s for s in entered.splits if s.account == k401.handle)
            assert leg.quantity == Money(10)
        finally:
            for window_ in opened(SharePricesDialog) + opened(PostedTransactionsDialog):
                window_.destroy()

    def test_rows_say_when_they_are_entered_or_reminded_in_advance(self, upcoming_book, window):
        # #352: the review lists occurrences within each schedule's days ahead.
        from breadsched.api.local import book_server
        from breadsched.gui.dialogs.due_dialog import LATER, DueDialog

        reviews = book_server(upcoming_book.db).due_review()
        assert [item.stage for review in reviews for item in review.items] == ["reminder"]
        dialog = DueDialog(window, upcoming_book.db, reviews)
        try:
            labels = [w.get_text() for w in _descendants(dialog) if isinstance(w, Gtk.Label)]
            assert any(text.endswith("(reminder)") for text in labels)
            assert all(c.get_selected() == LATER for c in dialog.choosers)
        finally:
            dialog.destroy()

    def _dialog(self, app, window, limit=4):
        """The review of the first ``limit`` due dates, from the book server (#359)."""
        from dataclasses import replace

        from breadsched.api.local import book_server
        from breadsched.gui.dialogs.due_dialog import DueDialog

        [review] = book_server(app.db).due_review()
        shown = replace(review, items=review.items[:limit])
        return DueDialog(window, app.db, [shown]), list(shown.items)

    def test_a_long_due_list_shows_a_permanent_scrollbar(self, due_book, window):
        # #318: overlay scrollbars only appeared while scrolling, so a long due
        # list did not show that more of it was out of view.
        from breadsched.gui.app import show_scrollbars

        assert show_scrollbars()
        settings = Gtk.Settings.get_default()
        assert settings.get_property("gtk-overlay-scrolling") is False
        dialog, due = self._dialog(due_book, window, limit=40)
        try:
            dialog.set_default_size(700, 300)
            dialog.present()
            assert _spin(dialog.get_mapped)
            scrollers = [w for w in _descendants(dialog) if isinstance(w, Gtk.ScrolledWindow)]
            assert scrollers
            for scroller in scrollers:
                bar = scroller.get_vscrollbar()
                assert "overlay-indicator" not in bar.get_css_classes()
        finally:
            dialog.destroy()

    def test_post_scheduled_opens_the_due_review(self, due_book, window, monkeypatch):
        # #326: the action only switched to the Scheduled view.
        from breadsched.gui.dialogs.due_dialog import DueDialog

        def dialogs():
            items = Gtk.Window.get_toplevels()
            return [items.get_item(i) for i in range(items.get_n_items())]

        before = dialogs()  # held, so no id can be reused by the new dialog
        due_book.activate_action("post-scheduled")
        opened = [
            w for w in dialogs() if isinstance(w, DueDialog) and all(w is not old for old in before)
        ]
        try:
            assert len(opened) == 1 and opened[0].choosers
        finally:
            for dialog in opened:
                dialog.destroy()
        assert due_book.db.summary()["txn"] == 0

    def test_post_scheduled_says_when_nothing_is_due(self, app, window, monkeypatch, tmp_path):
        from breadsched.cli.main import main as cli

        path = tmp_path / "empty.breadsched"
        cli(["init", str(path)])
        app.open_book(str(path))
        reported: list[str] = []
        monkeypatch.setattr(app, "_report", reported.append)
        app.activate_action("post-scheduled")
        assert reported == ["No scheduled transactions are due to post."]

    def test_choices_show_whole_when_the_dialog_opens(self, due_book, window):
        # #327: choosers opened four characters wide, and their lists wrapped
        # "Keep" as "Ke-ep".
        dialog, _due = self._dialog(due_book, window)
        try:
            dialog.present()
            assert _spin(dialog.get_mapped)
            _spin(lambda: False, 0.3)
            _assert_choices_whole(dialog)
        finally:
            dialog.destroy()

    def test_nothing_is_posted_without_a_decision(self, due_book, window):
        """Opening the book must not write to the ledger on its own."""
        assert due_book.db.summary()["txn"] == 0

    def test_the_dialog_lists_what_is_due(self, due_book, window):
        dialog, due = self._dialog(due_book, window)
        assert len(dialog.choosers) == len(due) > 0

    def test_due_dialog_stands_over_its_window(self, due_book, window):
        # Not modal, and closed with its window: TestDialogsDoNotBlock, for every dialog.
        dialog, _ = self._dialog(due_book, window)
        assert dialog.get_transient_for() is window

    def test_remind_me_later_is_the_default(self, due_book, window):
        from breadsched.gui.dialogs.due_dialog import LATER

        dialog, _ = self._dialog(due_book, window)
        assert all(c.get_selected() == LATER for c in dialog.choosers)

    def test_applying_with_defaults_changes_nothing(self, due_book, window):
        dialog, _ = self._dialog(due_book, window)
        assert dialog.apply() == (0, 0)
        assert due_book.db.summary()["txn"] == 0

    def test_post_now_writes_only_the_chosen_occurrence(self, due_book, window):
        from breadsched.gui.dialogs.due_dialog import POST

        dialog, due = self._dialog(due_book, window)
        dialog.choosers[0].set_selected(POST)
        posted, skipped = dialog.apply()

        assert (posted, skipped) == (1, 0)
        assert due_book.db.summary()["txn"] == 1
        recorded = next(iter(due_book.db.iter_transactions()))
        assert recorded.post_date == due[0].when

    def test_posted_transactions_open_in_the_transaction_editor(self, due_book, window):
        # #328: posting gave only a count; nothing showed what was written. What was
        # posted now opens in the same editor as every other transaction.
        from breadsched.gui.dialogs.due_dialog import POST
        from breadsched.gui.dialogs.posted_dialog import PostedTransactionsDialog
        from breadsched.gui.widgets.transaction_editor import MORE, TransactionEditor

        dialog, due = self._dialog(due_book, window, limit=2)
        dialog.set_all(POST)
        dialog._on_apply(None)
        review = dialog.review
        try:
            assert isinstance(review, PostedTransactionsDialog)
            assert not review.get_modal() and review.get_transient_for() is window
            listed = review.transactions()
            assert len(listed) == 2 == due_book.db.summary()["txn"]
            assert review.listed == [txn.handle for txn in listed]
            # The first is open in the editor, with its pages and its splits.
            editor = review.editor
            assert isinstance(editor, TransactionEditor)
            assert editor.transaction.handle == listed[0].handle
            assert editor.pages.tab_label(MORE) == MORE
            assert {line[0] for line in editor.lines()} == {"Expenses", "Assets"}
            assert editor.sheet.text(0, "increase") == "1,800.00"
            texts = {
                w.get_label() for w in _descendants(review.listing) if isinstance(w, Gtk.Label)
            }
            assert listed[0].description in texts

            # Choosing another opens it; a correction is saved through the service
            # and the list rereads the book.
            assert review.select(listed[1].handle).transaction.handle == listed[1].handle
            review.editor.description_entry.set_text("Rent, checked")
            assert review.editor.save() is True, review.editor.status.get_text()
            assert due_book.db.get_transaction(listed[1].handle).description == "Rent, checked"
            assert review.editor.transaction.handle == listed[1].handle
            texts = {
                w.get_label() for w in _descendants(review.listing) if isinstance(w, Gtk.Label)
            }
            assert "Rent, checked" in texts
            assert "Ctrl+Z" in review.status.get_text()

            # Delete goes through the shared service; the next one opens.
            first = listed[0].handle
            assert review.delete(first)
            assert due_book.db.get_transaction(first) is None
            assert review.listed == [listed[1].handle]
            assert review.editor.transaction.handle == listed[1].handle
            assert "Ctrl+Z" in review.status.get_text()

            # A refused delete changes nothing and says why.
            assert not review.delete("missing")
            assert review.status.has_css_class("negative") and review.status.get_text()
            assert due_book.db.get_transaction(listed[1].handle) is not None
        finally:
            review.destroy()

    def test_skipping_only_reports_without_a_review(self, due_book, window):
        from breadsched.gui.dialogs.due_dialog import NEVER

        dialog, _due = self._dialog(due_book, window, limit=1)
        dialog.set_all(NEVER)
        dialog._on_apply(None)
        assert getattr(dialog, "review", None) is None
        assert due_book.db.summary()["txn"] == 0

    def test_never_marks_it_done_without_posting(self, due_book, window):
        from breadsched.gui.dialogs.due_dialog import NEVER

        dialog, due = self._dialog(due_book, window)
        dialog.choosers[0].set_selected(NEVER)
        posted, skipped = dialog.apply()

        assert (posted, skipped) == (0, 1)
        assert due_book.db.summary()["txn"] == 0
        sched = next(iter(due_book.db.iter_scheduled()))
        assert due[0].when in sched.skipped

    def test_a_schedules_dates_are_grouped_with_a_set_all_chooser(self, due_book, window):
        from breadsched.gui.dialogs.due_dialog import NEVER

        dialog, due = self._dialog(due_book, window)
        [group] = dialog.group_choosers.values()
        group.set_selected(3)  # "Never, all"
        assert all(chooser.get_selected() == NEVER for chooser in dialog.choosers)
        assert dialog.apply() == (0, len(due))

    def test_a_schedules_dates_are_built_only_when_shown(self, due_book, window):
        """#389: many missed dates opened slowly, one drop-down each at once."""
        from breadsched.gui.dialogs.due_dialog import NEVER, POST

        dialog, due = self._dialog(due_book, window)
        [expander] = dialog.expanders.values()
        [group] = dialog.group_choosers.values()
        assert expander.get_label() == f"Show the {len(due)} dates"

        def dropdowns() -> int:
            return sum(1 for w in _descendants(expander) if isinstance(w, Gtk.DropDown))

        assert dropdowns() == 0
        # An answer given before the rows exist is the one they show.
        group.set_selected(3)  # "Never, all"
        dialog.choosers[1].set_selected(POST)
        expander.set_expanded(True)
        assert dropdowns() == len(due)
        shown = [w for w in _descendants(expander) if isinstance(w, Gtk.DropDown)]
        assert [w.get_selected() for w in shown] == [NEVER, POST, *[NEVER] * (len(due) - 2)]
        # A choice made in a row is the date's answer; reopening builds nothing new.
        shown[0].set_selected(POST)
        assert dialog.choosers[0].get_selected() == POST
        expander.set_expanded(False)
        expander.set_expanded(True)
        assert dropdowns() == len(due)
        assert dialog.apply() == (2, len(due) - 2)

    def test_a_date_posted_elsewhere_is_refused_not_duplicated(self, due_book, window):
        from breadsched.gen.engine import schedule as engine
        from breadsched.gui.dialogs.due_dialog import POST

        dialog, due = self._dialog(due_book, window)
        dialog.choosers[0].set_selected(POST)
        # The same date is posted from another window after this one opened.
        [occurrence] = [
            o for o in engine.due_occurrences(due_book.db, horizon_days=0) if o.when == due[0].when
        ]
        engine.post_occurrences(due_book.db, [occurrence])

        assert dialog.apply() is None
        assert "no longer due" in dialog.status.get_text()
        assert due_book.db.summary()["txn"] == 1

    def test_a_skipped_occurrence_is_not_raised_again(self, due_book, window):
        from breadsched.gen.engine import schedule as engine
        from breadsched.gui.dialogs.due_dialog import NEVER

        dialog, due = self._dialog(due_book, window)
        dialog.choosers[0].set_selected(NEVER)
        dialog.apply()

        again = engine.due_occurrences(due_book.db, horizon_days=0)
        assert due[0].when not in [o.when for o in again]

    def test_skipping_one_date_does_not_dismiss_the_others(self, due_book, window):
        from breadsched.gen.engine import schedule as engine
        from breadsched.gui.dialogs.due_dialog import NEVER

        before = len(engine.due_occurrences(due_book.db, horizon_days=0))
        dialog, due = self._dialog(due_book, window)
        dialog.choosers[0].set_selected(NEVER)
        dialog.apply()
        after = len(engine.due_occurrences(due_book.db, horizon_days=0))
        assert after == before - 1

    def test_postponing_leaves_it_due_next_time(self, due_book, window):
        from breadsched.gen.engine import schedule as engine

        before = len(engine.due_occurrences(due_book.db, horizon_days=0))
        dialog, _ = self._dialog(due_book, window)
        dialog.apply()
        assert len(engine.due_occurrences(due_book.db, horizon_days=0)) == before

    def test_mixed_decisions_are_honoured_together(self, due_book, window):
        from breadsched.gui.dialogs.due_dialog import LATER, NEVER, POST

        dialog, _ = self._dialog(due_book, window, limit=3)
        dialog.choosers[0].set_selected(POST)
        dialog.choosers[1].set_selected(NEVER)
        dialog.choosers[2].set_selected(LATER)
        assert dialog.apply() == (1, 1)

    def test_bulk_choices_set_every_row(self, due_book, window):
        from breadsched.gui.dialogs.due_dialog import POST

        dialog, _ = self._dialog(due_book, window)
        dialog.set_all(POST)
        assert all(c.get_selected() == POST for c in dialog.choosers)

    def test_a_skip_survives_reopening_the_book(self, due_book, window, tmp_path):
        from breadsched.gui.dialogs.due_dialog import NEVER

        dialog, due = self._dialog(due_book, window)
        dialog.choosers[0].set_selected(NEVER)
        dialog.apply()
        path = due_book.book_path
        due_book.open_book(path)

        sched = next(iter(due_book.db.iter_scheduled()))
        assert due[0].when in sched.skipped

    def test_posting_is_one_undo_step(self, due_book, window):
        from breadsched.gui.dialogs.due_dialog import POST

        dialog, _ = self._dialog(due_book, window, limit=3)
        dialog.set_all(POST)
        dialog.apply()
        assert due_book.db.summary()["txn"] == 3
        assert due_book.db.undo() is True
        assert due_book.db.summary()["txn"] == 0


class TestUnsavedChanges:
    """#504: a correction or entry not yet saved is never dropped silently. Moving
    to another posted transaction, closing a transaction window, or leaving an FSA
    claim asks Save, Discard, or Cancel."""

    @staticmethod
    def _answer(monkeypatch, choice):
        from breadsched.gui.widgets import bounded

        asked: list[str] = []

        def ask(_widget, answered, *, message, detail=""):
            asked.append(message)
            answered(choice)

        monkeypatch.setattr(bounded, "ask_unsaved", ask)
        return asked

    def _posted(self, app, window, populated_book):
        from breadsched.gui.dialogs.posted_dialog import PostedTransactionsDialog

        app.open_book(populated_book)
        db = app.db
        handles = [t.handle for t in db.iter_transactions()][:2]
        dialog = PostedTransactionsDialog(window, db, handles)
        return db, dialog

    @pytest.mark.parametrize("answer", ["cancel", "discard", "save"])
    def test_choosing_another_posted_transaction_asks_first(
        self, app, window, populated_book, monkeypatch, answer
    ):
        from breadsched.gui.widgets import confirm

        db, dialog = self._posted(app, window, populated_book)
        choice = {"cancel": confirm.CANCEL, "discard": confirm.DISCARD, "save": confirm.SAVE}
        asked = self._answer(monkeypatch, choice[answer])
        try:
            first, second = dialog.listed
            assert dialog.editor.transaction.handle == first
            assert not dialog.unsaved_changes()
            dialog.editor.description_entry.set_text("Corrected description")
            assert dialog.unsaved_changes()
            dialog.select(second)
            assert asked == ["Save your correction to this transaction?"]
            stored = db.get_transaction(first).description
            if answer == "cancel":
                # Still on the correction, as typed; nothing stored.
                assert dialog.editor.transaction.handle == first
                assert dialog.editor.description_entry.get_text() == "Corrected description"
                assert stored != "Corrected description"
            else:
                assert dialog.editor.transaction.handle == second
                assert not dialog.unsaved_changes()
                assert (stored == "Corrected description") is (answer == "save")
        finally:
            dialog.destroy()

    def test_closing_with_a_correction_not_saved_asks_first(
        self, app, window, populated_book, monkeypatch
    ):
        from breadsched.gui.widgets import confirm

        _db, dialog = self._posted(app, window, populated_book)
        asked = self._answer(monkeypatch, confirm.CANCEL)
        try:
            dialog.present()
            dialog.close()  # nothing changed: it closes without asking
            assert asked == [] and not dialog.get_visible()
        finally:
            dialog.destroy()
        _db, dialog = self._posted(app, window, populated_book)
        try:
            dialog.present()
            dialog.editor.num_entry.set_text("1001")
            dialog.close()
            assert asked == ["Save your correction to this transaction?"]
            assert dialog.get_visible()
            self._answer(monkeypatch, confirm.DISCARD)
            dialog.close()
            assert not dialog.get_visible()
        finally:
            dialog.destroy()

    def test_a_transaction_window_asks_before_its_typing_is_lost(
        self, app, window, populated_book, monkeypatch
    ):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog
        from breadsched.gui.widgets import confirm

        app.open_book(populated_book)
        db = app.db
        stored = next(iter(db.iter_transactions()))
        asked = self._answer(monkeypatch, confirm.CANCEL)
        # Filled in by its opener (a statement line, say): not a change yet.
        entering = TransactionDialog(window, db)
        entering.prefill(description="Coffee")
        entering.present()
        try:
            assert not entering.unsaved_changes()
            entering.editor.description_entry.set_text("Coffee beans")
            entering.close()
            assert asked == ["Save the transaction you were entering?"]
            assert entering.get_visible()
        finally:
            entering.destroy()
        editing = TransactionDialog(window, db, transaction=stored)
        editing.present()
        try:
            editing.editor.notes_view.get_buffer().set_text("A note")
            editing._on_escape()
            assert asked[-1] == "Save your changes to this transaction?"
            assert editing.get_visible()
            self._answer(monkeypatch, confirm.SAVE)
            editing.close()
            assert db.get_transaction(stored.handle).notes == "A note"
            assert not editing.get_visible()
        finally:
            editing.destroy()

    def test_leaving_a_changed_fsa_claim_asks_first(self, app, window, populated_book, monkeypatch):
        from breadsched.gui.dialogs.fsa_claims_dialog import FsaClaimsDialog
        from breadsched.gui.widgets import confirm

        app.open_book(populated_book)
        dialog = FsaClaimsDialog.present_for(window, app.db)
        asked = self._answer(monkeypatch, confirm.CANCEL)
        try:
            assert not dialog.unsaved_changes()
            dialog.provider.set_text("Clinic")
            dialog.close()
            assert asked == ["Save your changes to this claim?"]
            assert dialog.get_visible() and dialog.provider.get_text() == "Clinic"
            self._answer(monkeypatch, confirm.DISCARD)
            dialog.close()
            assert not dialog.get_visible()
        finally:
            dialog.destroy()


class TestResolutionView:
    def test_imported_history_does_not_enter_review_queue(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("resolution")
        view = window._views["resolution"]
        from breadsched.api.local import book_server

        assert book_server(app.db).review_queue() == ()
        assert view.actual_summary.get_text() == "No unresolved actual transactions."

    def _add_matching_actual(self, populated_book):
        from datetime import timedelta

        from breadsched.gen.db.sqlite import DbSQLite
        from breadsched.gen.lib import Split, Transaction

        db = DbSQLite()
        db.load(populated_book)
        schedule = next(iter(db.iter_scheduled()))
        when = next(
            iter(schedule.recurrence.occurrences(date(2026, 12, 31), since=date(2026, 1, 1)))
        )
        actual = Transaction(
            post_date=when + timedelta(days=1),
            description=schedule.description,
        )
        for account, amount in schedule.resolved_splits(when=when):
            actual.add_split(Split(account, amount))
        with db.transaction("Unresolved actual") as txn:
            db.add_transaction(actual, txn)
        db.close()
        return actual.handle, schedule.occurrence_key(when)

    def test_match_action_persists_resolution(self, app, window, populated_book):
        from breadsched.gen.lib import PlanningResolution

        actual_handle, occurrence_key = self._add_matching_actual(populated_book)
        app.open_book(populated_book)
        window.show_category("resolution")
        view = window._views["resolution"]
        view._transaction_handle = actual_handle
        view._refresh_candidates()

        candidate_row = view.candidate_list.get_row_at_index(0)
        assert candidate_row is not None
        assert candidate_row.candidate.event.key == occurrence_key
        view.candidate_list.select_row(candidate_row)
        assert "date variance +1 day(s)" in view.variance.get_text()

        view._on_match(None)
        resolved = app.db.get_transaction(actual_handle)
        assert resolved.planning_resolution is PlanningResolution.MATCHED
        assert resolved.planned_occurrence == occurrence_key
        from breadsched.api.local import book_server

        assert all(txn.handle != actual_handle for txn in book_server(app.db).review_queue())

    def test_the_queue_and_summary_show_accounts_and_notes(self, app, window, populated_book):
        """An actual shows what it was for, where the money came from,
        its legs with their memos, and its notes."""
        from breadsched.gen.db.sqlite import DbSQLite

        actual_handle, _key = self._add_matching_actual(populated_book)
        db = DbSQLite()
        db.load(populated_book)
        stored = db.get_transaction(actual_handle)
        stored.notes = "Paid by phone"
        with db.transaction("Note") as txn:
            db.commit_transaction(stored, txn)
        db.close()
        app.open_book(populated_book)
        window.show_category("resolution")
        view = window._views["resolution"]
        view._transaction_handle = actual_handle
        view._refresh_candidates()
        legs = view.actual_legs.get_text()
        assert legs.startswith("Notes: Paid by phone\n")
        for split in stored.splits:
            assert app.db.full_name(split.account) in legs
        row = next(
            row
            for index in range(50)
            if (row := view.actual_list.get_row_at_index(index)) is not None
            and getattr(row, "transaction_handle", None) == actual_handle
        )
        texts = []
        child = row.get_child().get_first_child()
        while child is not None:
            texts.append(child.get_label())
            child = child.get_next_sibling()
        from breadsched.api.local import book_server

        [queued] = [
            item for item in book_server(app.db).review_queue() if item.handle == actual_handle
        ]
        accounts = " · ".join(
            part for part in (", ".join(queued.categories), ", ".join(queued.funding)) if part
        )
        assert queued.categories and texts[2:] == [accounts, "Paid by phone"]
        # Grouped by category: a heading row, not selectable, leads its actuals.
        headings = [
            row
            for index in range(50)
            if (row := view.actual_list.get_row_at_index(index)) is not None
            and hasattr(row, "group")
        ]
        assert queued.categories[0] in [row.group for row in headings]
        assert not any(row.get_selectable() for row in headings)
        first = view.actual_list.get_row_at_index(0)
        assert hasattr(first, "group")
        # Match by Split… opens the window from this actual.
        from breadsched.gui.dialogs.match_dialog import TransactionMatchWindow

        assert window.lookup_action("resolution-match-split").get_enabled()
        matcher = view.open_split_matching()
        try:
            assert isinstance(matcher, TransactionMatchWindow)
            assert matcher.transaction == actual_handle
        finally:
            matcher.destroy()

    def test_candidates_and_actions_are_explained(self, app, window, populated_book):
        from breadsched.presentation import REVIEW_ACTION_HELP

        actual_handle, _occurrence_key = self._add_matching_actual(populated_book)
        app.open_book(populated_book)
        window.show_category("resolution")
        view = window._views["resolution"]
        view._transaction_handle = actual_handle
        view._refresh_candidates()
        candidate_row = view.candidate_list.get_row_at_index(0)
        text = candidate_row.get_child().get_label()
        assert "match · expected" in text
        assert "• 1 day after the planned date" in text
        view.candidate_list.select_row(candidate_row)
        # The commands are toolbar icons, usable once both are chosen, and the line
        # under the candidates explains them.
        for name in ("match", "reject", "skip", "unexpected", "match-split"):
            assert window.lookup_action(f"resolution-{name}").get_enabled(), name
        assert REVIEW_ACTION_HELP["match"] in view.action_help.get_text()
        assert REVIEW_ACTION_HELP["reject"] in view.action_help.get_text()
        assert not view.fsa_hint.get_visible()

        view._on_reject(None)
        # With nothing left to offer, Review says why and what remains to do.
        assert view.variance.get_text().startswith("You rejected 1 candidate")
        help_lines = view.action_help.get_text().splitlines()
        assert help_lines[0] == REVIEW_ACTION_HELP["unexpected"]
        assert REVIEW_ACTION_HELP["match"] not in help_lines
        assert not window.lookup_action("resolution-match").get_enabled()
        assert window.lookup_action("resolution-unexpected").get_enabled()

    def test_reject_then_unexpected_is_persistent(self, app, window, populated_book):
        from breadsched.gen.lib import PlanningResolution

        actual_handle, occurrence_key = self._add_matching_actual(populated_book)
        app.open_book(populated_book)
        window.show_category("resolution")
        view = window._views["resolution"]
        view._transaction_handle = actual_handle
        view._refresh_candidates()
        candidate_row = view.candidate_list.get_row_at_index(0)
        view.candidate_list.select_row(candidate_row)

        view._on_reject(None)
        rejected = app.db.get_transaction(actual_handle)
        assert occurrence_key in rejected.rejected_plan_occurrences
        assert view.candidate_list.get_row_at_index(0) is None

        view._on_unexpected(None)
        resolved = app.db.get_transaction(actual_handle)
        assert resolved.planning_resolution is PlanningResolution.UNEXPECTED
        assert resolved.rejected_plan_occurrences == []


class TestDashboardView:
    """The dashboard is the view a book opens on."""

    @pytest.fixture
    def view(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("dashboard")
        return window._views["dashboard"]

    def test_the_headline_cards_are_rendered(self, view):
        assert view.cards.get_first_child() is not None

    def test_the_group_table_is_rendered(self, view):
        groups = view.section("groups")
        assert groups is not None and "Balances" in groups.text()

    def test_fsa_information_is_not_embedded_in_the_general_dashboard(self, view):
        assert not hasattr(view, "fsa_grid")

    def test_fsa_years_say_how_the_election_was_used(self, app, window, populated_book):
        from breadsched.gen.lib import FsaFundingYear, Transaction

        app.open_book(populated_book)
        db = app.db
        accounts = {a.name: a for a in db.iter_accounts()}
        start = date.today().replace(month=1, day=1)
        account = Account(
            name="Health FSA", atype=AccountType.FSA, parent=accounts["Assets"].handle
        )
        account.fsa.years = [
            FsaFundingYear(start, start.replace(month=12, day=31), Money("500"), None)
        ]
        medical = Account(
            name="Medical", atype=AccountType.EXPENSE, parent=accounts["Expenses"].handle
        )
        with db.transaction("FSA") as txn:
            db.add_account(account, txn)
            db.add_account(medical, txn)
            db.add_transaction(
                Transaction.simple(start, "Clinic", medical.handle, account.handle, "40"), txn
            )
        window.show_category("fsa-dashboard")
        view = window._views["fsa-dashboard"]
        view.refresh()
        assert view.fsa_grid.get_child_at(6, 0).get_label() == "How used"
        rows = [
            view.fsa_grid.get_child_at(6, row).get_label()
            for row in range(1, 10)
            if view.fsa_grid.get_child_at(0, row) is not None
            and view.fsa_grid.get_child_at(0, row).get_label().endswith("Health FSA")
        ]
        assert rows == ["40.00 paid from the card"]
        # It is on no claim, so it is listed, and opens in the FSA's register.
        assert view.fsa_grid.get_child_at(7, 0).get_label() == "Not on a claim"
        assert view.fsa_grid.get_child_at(7, 1).get_label() == "40.00"
        assert view.unclaimed_section.get_visible()
        [flow] = [unwrap(row) for row in view.unclaimed_view.get_model()]
        assert (flow.description, flow.amount) == ("Clinic", Money("40.00"))
        view.unclaimed_view.emit("activate", 0)
        assert window._views["register"].account_handle == account.handle

    def test_fsa_dashboard_links_proposed_statement_lines(self, app, window, populated_book):
        from breadsched.gen.engine import fsa_claims
        from breadsched.gen.lib import FsaClaim, FsaClaimAllocation, FsaFundingYear, Transaction

        app.open_book(populated_book)
        db = app.db
        accounts = {a.name: a for a in db.iter_accounts()}
        start = date.today().replace(month=1, day=1)
        account = Account(
            name="Health FSA", atype=AccountType.FSA, parent=accounts["Assets"].handle
        )
        account.fsa.years = [
            FsaFundingYear(start, start.replace(month=12, day=31), Money("500"), None)
        ]
        medical = Account(
            name="Medical", atype=AccountType.EXPENSE, parent=accounts["Expenses"].handle
        )
        with db.transaction("FSA") as txn:
            db.add_account(account, txn)
            db.add_account(medical, txn)
        claim = fsa_claims.save_claim(
            db,
            FsaClaim(
                service_date=start,
                provider="Clinic",
                eob_responsibility=Money("40"),
                allocations=[FsaClaimAllocation(account.handle, start)],
            ),
        )
        with db.transaction("statement") as txn:
            db.add_transaction(
                Transaction.simple(start, "Clinic card", medical.handle, account.handle, "40"),
                txn,
            )
        window.show_category("fsa-dashboard")
        view = window._views["fsa-dashboard"]
        view.refresh()
        assert view.proposal_heading.get_visible()
        assert view.proposal_grid.get_child_at(5, 1).get_label() == "Paid from the FSA card"
        view._on_link_selected()
        assert view.proposal_status.get_label() == "Linked 1 claim link."
        assert not view.unclaimed_section.get_visible()
        assert not view.proposal_heading.get_visible()
        summary = fsa_claims.claim_summary(db, db.get_fsa_claim(claim.handle))
        assert summary.paid == Money("40.00")

    def test_fsa_dashboard_proposes_links_for_the_selected_claim(self, app, window, populated_book):
        """Field report: the proposed links stayed the same whichever claim was
        selected. They are the selected claim's, with the others counted."""
        from breadsched.gen.engine import fsa_claims
        from breadsched.gen.lib import FsaClaim, FsaClaimAllocation, FsaFundingYear, Transaction

        app.open_book(populated_book)
        db = app.db
        accounts = {a.name: a for a in db.iter_accounts()}
        start = date.today().replace(month=1, day=1)
        account = Account(
            name="Health FSA", atype=AccountType.FSA, parent=accounts["Assets"].handle
        )
        account.fsa.years = [
            FsaFundingYear(start, start.replace(month=12, day=31), Money("500"), None)
        ]
        medical = Account(
            name="Medical", atype=AccountType.EXPENSE, parent=accounts["Expenses"].handle
        )
        with db.transaction("FSA") as txn:
            db.add_account(account, txn)
            db.add_account(medical, txn)
        claims = {}
        for provider, amount, day in (("Clinic", "40", 2), ("Lab", "75", 20)):
            claims[provider] = fsa_claims.save_claim(
                db,
                FsaClaim(
                    service_date=start.replace(day=day),
                    provider=provider,
                    eob_responsibility=Money(amount),
                    allocations=[FsaClaimAllocation(account.handle, start)],
                ),
            )
            with db.transaction("statement") as txn:
                db.add_transaction(
                    Transaction.simple(
                        start.replace(day=day),
                        f"{provider} card",
                        medical.handle,
                        account.handle,
                        amount,
                    ),
                    txn,
                )
        window.show_category("fsa-dashboard")
        view = window._views["fsa-dashboard"]
        view.refresh()
        selection = view.claim_view.get_model()

        def choose(provider):
            handle = claims[provider].handle
            for index in range(selection.get_n_items()):
                if unwrap(selection.get_item(index)).summary.claim.handle == handle:
                    selection.set_selected(index)
                    return
            raise AssertionError(provider)

        def shown():
            return [key[0] for _check, key in view._proposal_checks]

        for provider in ("Lab", "Clinic", "Lab"):
            choose(provider)
            assert shown() == [claims[provider].handle]
            assert view.proposal_heading.get_label() == (
                "Proposed claim links for the selected claim (1 other claim has some)"
            )
        # Linking the Lab's leaves the Clinic's to be found from the heading.
        view._on_link_selected()
        choose("Lab")
        assert shown() == []
        assert view.proposal_heading.get_visible()
        assert view.proposal_heading.get_label() == (
            "No proposed claim links for the selected claim (1 other claim has some)"
        )
        assert not view.proposal_grid.get_visible()

    def test_fsa_claims_needing_attention_are_flagged_and_reported(
        self, app, window, populated_book
    ):
        from breadsched.gen.engine import fsa_claims
        from breadsched.gen.lib import FsaClaim, FsaClaimAllocation, FsaFundingYear

        app.open_book(populated_book)
        db = app.db
        today = date.today()
        start = today.replace(month=1, day=1)
        assets = next(a for a in db.iter_accounts() if a.name == "Assets")
        account = Account(name="Health FSA", atype=AccountType.FSA, parent=assets.handle)
        account.fsa.years = [
            FsaFundingYear(start, start.replace(month=12, day=31), Money("1000"), None)
        ]
        with db.transaction("FSA") as txn:
            db.add_account(account, txn)
        for provider in ("Clinic", "Dentist"):
            fsa_claims.save_claim(
                db,
                FsaClaim(
                    service_date=today - timedelta(days=45),
                    provider=provider,
                    allocations=[FsaClaimAllocation(account.handle, start)],
                ),
            )
        window.show_category("fsa-dashboard")
        view = window._views["fsa-dashboard"]
        view.refresh()
        assert view.attention_label.get_label() == "2 claims need attention."
        from breadsched.gui.views.fsa_dashboard import _attention_text

        model = view.claim_view.get_model()
        first = unwrap(model.get_item(0))
        assert _attention_text(first).startswith("No EOB entered 45 days")
        # The report groups by status first, then by the chosen grouping.
        assert view.report_grid.get_child_at(0, 1).get_label() == "Waiting for EOB"
        view.report_by.set_selected(3)
        labels = [view.report_grid.get_child_at(0, row).get_label() for row in (1, 2, 3)]
        assert labels == ["Clinic", "Dentist", "All claims"]
        window.show_category("dashboard")
        dashboard_view = window._views["dashboard"]
        dashboard_view.refresh()
        texts = []
        child = dashboard_view.cards.get_first_child()
        while child is not None:
            card = child.get_child()
            texts.append(card.get_first_child().get_label())
            child = child.get_next_sibling()
        assert "FSA claims needing attention" in texts
        document = dashboard_view.printable_report()
        assert "No EOB entered 45 days" in document.text()

    def test_the_claims_dialog_repays_an_over_reimbursement_and_closes_a_claim(
        self, app, window, populated_book
    ):
        from breadsched.gen.engine import fsa_claims
        from breadsched.gen.lib import (
            FsaClaim,
            FsaClaimAllocation,
            FsaFundingYear,
            SplitLink,
            Transaction,
        )
        from breadsched.gen.lib.account import AccountClass
        from breadsched.gui.dialogs.fsa_claims_dialog import FsaClaimsDialog

        app.open_book(populated_book)
        db = app.db
        today = date.today()
        start = today.replace(month=1, day=1)
        assets = next(a for a in db.iter_accounts() if a.name == "Assets")
        checking = next(a for a in db.iter_accounts() if a.atype is AccountType.BANK)
        expense = next(a for a in db.iter_accounts() if a.account_class is AccountClass.EXPENSE)
        account = Account(name="Health FSA", atype=AccountType.FSA, parent=assets.handle)
        account.fsa.years = [
            FsaFundingYear(start, start.replace(month=12, day=31), Money("1000"), None)
        ]
        paid = Transaction.simple(start, "Dentist", expense.handle, checking.handle, "200")
        credit = Transaction.simple(start, "FSA pays", checking.handle, account.handle, "200")
        repay = Transaction.simple(start, "Repay FSA", account.handle, checking.handle, "50")
        with db.transaction("FSA") as txn:
            db.add_account(account, txn)
            for transaction in (paid, credit, repay):
                db.add_transaction(transaction, txn)
        claim = FsaClaim(
            service_date=start,
            provider="Dentist",
            eob_responsibility=Money("200"),
            payments=[SplitLink(paid.handle, paid.splits[0].handle)],
            allocations=[
                FsaClaimAllocation(
                    account.handle,
                    start,
                    reimbursements=[SplitLink(credit.handle, credit.splits[1].handle)],
                )
            ],
        )
        fsa_claims.save_claim(db, claim)
        dialog = FsaClaimsDialog(window, db, claim.handle)
        try:
            assert dialog.standing.get_text().startswith("Fully reimbursed")
            assert dialog.reopen_button.get_sensitive() is False
            # A corrected EOB is lower: the FSA is owed 50.00 back.
            dialog.eob.set_text("150")
            dialog.eob_note.set_text("Corrected EOB")
            dialog._save(None)
            assert "to repay to the FSA 50.00" in dialog.standing.get_text()
            assert "EOB changed from 200.00 to 150.00: Corrected EOB" in (dialog.history.get_text())
            row = dialog._allocation_rows[0]
            row.repay.set_links([SplitLink(repay.handle, repay.splits[0].handle)])
            dialog._save(None)
            assert dialog.standing.get_text().startswith("Fully reimbursed")
            assert "repaid to the FSA 50.00" in dialog.standing.get_text()
            dialog.close_reason.set_text("Nothing left")
            dialog._close_claim(None)
            assert dialog.status.get_text() == "Claim closed."
            assert db.get_fsa_claim(claim.handle).closed_on == today
            assert dialog.close_button.get_sensitive() is False
            dialog._reopen_claim(None)
            assert dialog.status.get_text() == "Claim reopened."
            assert db.get_fsa_claim(claim.handle).closed_on is None
        finally:
            dialog.destroy()

    def test_bills_and_income_have_separate_lists(self, view):
        bills = view.table("dashboard").get_model()
        income = view.table("dashboard-income").get_model()
        # Rows are the presentation lists, with each schedule's missed dates grouped.
        assert bills.get_n_items() == len(view.board.display_bills)
        assert income.get_n_items() == len(view.board.display_incomes)

    def test_the_bills_columns_sort_and_resize(self, view):
        bills = view.table("dashboard")
        columns = bills.get_columns()
        assert columns.get_n_items() >= 8
        for index in range(columns.get_n_items()):
            assert columns.get_item(index).get_resizable() is True
            assert columns.get_item(index).get_sorter() is not None
        # Sorting by Amount orders the rows by the amount, not its text.
        if bills.get_model().get_n_items() > 1:
            amount = next(
                columns.get_item(i)
                for i in range(columns.get_n_items())
                if columns.get_item(i).get_title() == "Amount"
            )
            bills.sort_by_column(amount, Gtk.SortType.ASCENDING)
            model = bills.get_model()
            values = [model.get_item(i).row.cells[4].sort for i in range(model.get_n_items())]
            assert values == sorted(values)

    def _configure(self, view, app):
        from breadsched.gui.dialogs.dashboard_settings import DashboardSettings

        return DashboardSettings(app.db, tables=view.column_tables(), settings=view._settings())

    def test_changing_a_horizon_is_kept_as_ones_own_and_changes_the_verdict(self, view, app):
        from user_fixtures import own_preference

        from breadsched.gen.engine.dashboard import DashboardConfig

        before = view.board.emergency_fund
        dialog = self._configure(view, app)
        dialog.emergency_spin.set_value(12)
        dialog.liquidity_spin.set_value(45)
        assert dialog.save() is True
        # The computer account's own Dashboard; the book keeps its own.
        stored = DashboardConfig.load(app.db, own_preference(app.db, "dashboard"))
        assert (stored.emergency_months, stored.liquidity_days) == (12, 45)
        book = DashboardConfig.load(app.db)
        assert (book.emergency_months, book.liquidity_days) != (12, 45)
        view.refresh()
        assert view.board.emergency_fund > before

    def test_sections_are_shown_and_hidden_from_configure_dashboard(self, view, app):
        assert "bills" in view.shown_sections()
        # Pending reimbursables is off until chosen.
        assert "reimbursables" not in view.shown_sections()
        dialog = self._configure(view, app)
        dialog.section_checks["bills"].set_active(False)
        dialog.section_checks["reimbursables"].set_active(True)
        assert dialog.save() is True
        view.refresh()
        assert "bills" not in view.shown_sections()
        assert "reimbursables" in view.shown_sections()

    def test_columns_are_chosen_in_configure_dashboard_and_remembered_per_user(self, view, app):
        # Each table's heading no longer carries a column menu of its own.
        assert view.section("bills").table_sections["dashboard"].chooser.get_visible() is False
        dialog = self._configure(view, app)
        [frequency] = [
            check for check in dialog.column_checks["dashboard"] if check.get_label() == "Frequency"
        ]
        frequency.set_active(False)
        columns = view.table("dashboard").get_columns()
        shown = {
            columns.get_item(i).get_title(): columns.get_item(i).get_visible()
            for i in range(columns.get_n_items())
        }
        assert shown["Frequency"] is False
        assert "Frequency" in view._settings().get_list("columns:dashboard", "hidden")
        # The first column names each row and cannot be hidden.
        assert dialog.column_checks["dashboard"][0].get_sensitive() is False
        # Not part of the book.
        assert "Frequency" not in str(app.db.get_metadata("dashboard"))
        frequency.set_active(True)

    def test_pending_bills_columns_are_ordered_and_more_are_offered(self, view, app):
        """Pending bills offers every column the Scheduled lists do (Last paid, the
        accounts, Automatic...), hidden until chosen, and Preferences moves them as
        each table's column menu does, remembered by title."""
        settings = view._settings()
        table = view.table("dashboard")

        def titles(shown_only=True):
            columns = table.get_columns()
            return [
                columns.get_item(i).get_title()
                for i in range(columns.get_n_items())
                if columns.get_item(i).get_visible() or not shown_only
            ]

        assert titles() == [
            "Item",
            "Due",
            "Due in",
            "Frequency",
            "Amount",
            "Monthly",
            "In the jar",
            "Annual",
            "Kind",
        ]
        assert {"Last paid", "Last amount", "Paid from", "Paid to", "Notes"} <= set(
            titles(shown_only=False)
        )
        dialog = self._configure(view, app)
        choices = dialog.column_choices["dashboard"]
        [last_paid] = [
            check for check in dialog.column_checks["dashboard"] if check.get_label() == "Last paid"
        ]
        last_paid.set_active(True)
        assert "Last paid" in titles()
        # A column hidden at first is remembered as shown, not the others as hidden.
        assert settings.get_list("columns:dashboard", "shown") == ["Last paid"]
        assert settings.get_list("columns:dashboard", "hidden") == []

        def line(label):
            row = choices.get_first_child()
            while row.get_first_child().get_label() != label:
                row = row.get_next_sibling()
            return row

        earlier = [w for w in _descendants(line("Kind")) if isinstance(w, Gtk.Button)][0]
        earlier.emit("clicked")
        assert titles()[7:9] == ["Kind", "Annual"]
        assert settings.get_list("columns:dashboard", "order")[7:9] == ["Kind", "Annual"]
        # The list follows the table's order.
        assert [check.get_label() for check in dialog.column_checks["dashboard"]][7] == "Kind"
        last_paid.set_active(False)
        later = [w for w in _descendants(line("Kind")) if isinstance(w, Gtk.Button)][-1]
        later.emit("clicked")
        assert settings.get_list("columns:dashboard", "shown") == []

    def test_the_group_dialog_builds_and_saves(self, view, app):
        from user_fixtures import own_preference

        from breadsched.gen.engine.dashboard import DashboardConfig
        from breadsched.gui.dialogs.dashboard_settings import DashboardSettings

        dialog = DashboardSettings(app.db)
        row = dialog.add_group()
        row["name"].set_text("Property")
        row["kind"].set_selected(3)
        # Accounts are added through the group's searchable checklist (#381).
        dialog.choose(row, dialog.accounts[0].handle)
        dialog._add_picked(row)
        assert row["accounts"] == [dialog.accounts[0].handle]
        assert dialog.checked(row) == []  # the checks are cleared once added
        assert dialog.save()

        # Kept as the computer account's own arrangement, members and all (decision
        # 0004): the book's accounts and configuration are left as they were.
        saved = DashboardConfig.load(app.db, own_preference(app.db, "dashboard"))
        assert any(g.name == "Property" and g.kind == "property" for g in saved.groups)
        member = dialog.accounts[0]
        assert any(g.name == "Property" and member.handle in g.accounts for g in saved.groups)
        assert app.db.get_account(member.handle).group != "Property"
        assert "Property" not in str(app.db.get_metadata("dashboard"))

    def test_several_accounts_are_checked_added_and_removed_together(self, view, app):
        from breadsched.gui.dialogs.dashboard_settings import DashboardSettings

        dialog = DashboardSettings(app.db)
        row = dialog.add_group()
        row["name"].set_text("Spending")
        assert not row["adder"].get_expanded() and row["choices"] == {}  # built when opened
        row["adder"].set_expanded(True)
        # Search, check every account shown, then uncheck one.
        row["search"].set_text("Expenses")
        row["search"].emit("search-changed")
        shown = [h for h, check in row["choices"].items() if check.get_visible()]
        assert len(shown) == 3  # Expenses and its two children
        dialog.check_shown(row, True)
        rent = app.db.get_account_by_name("Expenses:Rent").handle
        row["choices"][rent].set_active(False)
        assert row["add"].get_sensitive()
        dialog._add_picked(row)
        assert set(row["accounts"]) == set(shown) - {rent}
        # Added accounts leave the list to add from.
        assert not any(row["choices"][h].get_visible() for h in row["accounts"])
        # Check two members and remove them at once.
        assert not row["drop_checked"].get_sensitive()
        removed = row["accounts"][:2]
        for handle in removed:
            row["member_checks"][handle].set_active(True)
        assert row["drop_checked"].get_sensitive()
        row["drop_checked"].emit("clicked")
        assert not set(removed) & set(row["accounts"])
        assert not row["drop_checked"].get_sensitive()

    def test_groups_are_reordered_and_saved_in_that_order(self, view, app):
        from breadsched.gui.dialogs.dashboard_settings import DashboardSettings

        dialog = DashboardSettings(app.db)
        for name, account in (
            ("First", "Assets:Checking Account"),
            ("Second", "Expenses:Rent"),
            ("Third", "Income:Salary"),
        ):
            row = dialog.add_group()
            row["name"].set_text(name)
            dialog.add_account(row, app.db.get_account_by_name(account).handle)
        first, second, third = dialog.rows
        assert not first["up"].get_sensitive() and not third["down"].get_sensitive()
        third["up"].emit("clicked")
        first["down"].emit("clicked")
        assert [r["name"].get_text() for r in dialog.rows] == ["Third", "First", "Second"]
        # The cards are in the same order on the page.
        shown = []
        child = dialog.group_box.get_first_child()
        while child is not None:
            shown.append(child)
            child = child.get_next_sibling()
        assert shown == [r["frame"] for r in dialog.rows]
        assert [r["up"].get_sensitive() for r in dialog.rows] == [False, True, True]
        assert dialog.save()
        view.refresh()
        assert [g.name for g in view.board.groups] == ["Third", "First", "Second"]

    def test_a_group_of_a_parents_child_shows_on_the_dashboard_once_saved(self, view, app):
        """A group holding a child of another group's parent account is shown and
        counts that child; the parent's group counts the rest (each once)."""
        from breadsched.gui.dialogs.dashboard_settings import DashboardSettings

        # Edit → Preferences → Dashboard, saved as Preferences saves it.
        dialog = DashboardSettings(app.db)
        parent = app.db.get_account_by_name("Assets")
        child = app.db.get_account_by_name("Assets:Checking Account")
        before = view.board.net_worth
        for name, account in (("Group A", parent), ("Group B", child)):
            row = dialog.add_group()
            row["name"].set_text(name)
            dialog.add_account(row, account.handle)
        assert dialog.save()
        view.refresh()

        from breadsched.gen.engine import ledger

        def balance(account):
            return ledger.balance_recursive_amount(app.db, account.handle).value

        shown = {group.name: group for group in view.board.groups}
        assert set(shown) == {"Group A", "Group B"}
        assert shown["Group B"].total == balance(child)
        assert shown["Group A"].total == balance(parent) - balance(child)
        text = view.section("groups").text()
        assert "Group A" in text and "Group B" in text
        assert "Assets:Checking Account" in text
        # Groups only arrange rows: the book's totals do not move.
        assert view.board.net_worth == before

    def test_the_group_dialog_refuses_an_account_in_two_groups(self, view, app):
        from breadsched.gui.dialogs.dashboard_settings import DashboardSettings

        before = [(a.handle, a.group) for a in app.db.iter_accounts()]
        dialog = DashboardSettings(app.db)
        for name in ("One", "Two"):
            row = dialog.add_group()
            row["name"].set_text(name)
            # The dialog itself moves an account between groups, so only a request
            # built by hand can name one twice; the service still refuses it.
            row["accounts"].append(dialog.accounts[0].handle)
        assert dialog.save() is False
        assert dialog.status.get_text() == "An account can be in only one Dashboard group"
        assert [(a.handle, a.group) for a in app.db.iter_accounts()] == before

    def test_adding_an_account_to_a_group_moves_it_from_another(self, view, app):
        from breadsched.gui.dialogs.dashboard_settings import DashboardSettings

        dialog = DashboardSettings(app.db)
        first, second = dialog.add_group(), dialog.add_group()
        first["name"].set_text("First")
        handle = dialog.accounts[0].handle
        dialog.add_account(first, handle)
        dialog.add_account(second, handle)
        assert first["accounts"] == [] and second["accounts"] == [handle]
        assert dialog.status.get_text().startswith("Moved ")
        assert dialog.status.get_text().endswith(" from First.")
        # Each member has its own remove button.
        line = second["members"].get_first_child()
        assert line.handle == handle
        dialog.remove_account(second, handle)
        assert second["accounts"] == [] and second["members"].get_first_child() is None

    def test_an_empty_book_still_renders(self, app, window, tmp_path):
        from breadsched.cli.main import main as cli

        path = tmp_path / "empty.breadsched"
        cli(["init", str(path)])
        app.open_book(str(path))
        window.show_category("dashboard")
        assert window.stack.get_visible_child_name() == "dashboard"

    def test_imported_security_and_unset_card_first_view(
        self, app, window, tmp_path, gnucash_household_path
    ):
        from breadsched.cli.main import main as cli

        path = tmp_path / "commitments.breadsched"
        assert cli(["init", str(path)]) == 0
        assert cli(["import", str(path), gnucash_household_path.path, "--no-infer"]) == 0
        app.open_book(str(path))
        window.show_category("dashboard")
        view = window._views["dashboard"]
        assert view.board.report_summary()["net_worth"] == Money("109950.00")
        [note] = view.board.coverage_notes
        assert note.startswith("Card payments not set up")
        # The note is part of the summary, under its figures.
        shown = [
            widget.get_text()
            for widget in _descendants(view.section("summary"))
            if isinstance(widget, Gtk.Label)
        ]
        assert note in shown

    def test_dashboard_card_shows_what_savings_goals_set_aside(self, app, window, tmp_path):
        from breadsched.gen.sample_book import create_sample_book
        from breadsched.gen.services import (
            AllocateToGoal,
            SaveSavingsGoal,
            allocate_to_goal,
            goal_accounts,
            save_savings_goal,
        )

        path = tmp_path / "goals.breadsched"
        today = date.today()
        create_sample_book(path, as_of=today)
        app.open_book(str(path))
        db = app.db
        cash = next(
            handle
            for handle, _name in goal_accounts(db)
            if db.get_account(handle).atype.is_cash_like
        )
        goal = save_savings_goal(
            db,
            SaveSavingsGoal(
                "Holiday", cash, Money(1200), today.replace(year=today.year + 1), today
            ),
        ).value
        assert allocate_to_goal(db, AllocateToGoal(goal.handle, Money(250), today)).ok
        window.show_category("dashboard")
        view = window._views["dashboard"]
        view.refresh()
        assert view.board.goals_set_aside >= Money(250)
        shown = []
        child = view.cards.get_first_child()
        while child is not None:
            label = child.get_child().get_first_child()
            texts = []
            while label is not None:
                texts.append(label.get_text())
                label = label.get_next_sibling()
            shown.append(texts)
            child = child.get_next_sibling()
        [card] = [texts for texts in shown if texts[0] == "In goal jars"]
        assert card[1] == view.board.goals_set_aside.format()

    def test_savings_goals_dialog_adds_funds_closes_and_rejects_bad_edits(
        self, app, window, tmp_path
    ):
        from breadsched.gen.sample_book import create_sample_book

        path = tmp_path / "goals-dialog.breadsched"
        today = date.today()
        create_sample_book(path, as_of=today)
        app.open_book(str(path))
        dialog = app.on_savings_goals()
        try:
            assert dialog._accounts
            dialog.name_entry.set_text("Holiday")
            dialog.target_entry.set_text("1,200.00")
            dialog.start_entry.set_text(today.isoformat())
            dialog.target_date_entry.set_text(today.replace(year=today.year + 1).isoformat())
            goal = dialog.save()
            assert goal is not None and dialog.editing == goal.handle
            assert goal.target_amount == Money(1200)

            stored = app.db.get_savings_goal(goal.handle).serialize()
            dialog.target_date_entry.set_text(today.isoformat())
            assert dialog.save() is None
            assert "after the start date" in dialog.status.get_text()
            assert app.db.get_savings_goal(goal.handle).serialize() == stored
            dialog.target_date_entry.set_text("not a date")
            assert dialog.save() is None and "2026-03-15" in dialog.status.get_text()

            dialog.allocate_amount.set_text("250")
            assert dialog.allocate() is not None
            [row] = dialog.report.goals
            assert row.allocated == Money(250) and row.set_aside >= Money(250)
            assert dialog.goal_rows.get_child_at(0, 1).get_label() == "Holiday"
            # The chart stacks what is set aside under what is still to save.
            model = dialog.chart.model
            assert model.kind == "stacked" and dialog.chart.get_visible()
            assert model.categories[0].startswith("Holiday (")
            assert model.series[0].values == (row.set_aside,)
            assert model.totals == (Money(1200),)

            assert dialog.toggle_closed(goal.handle, closed=False) is not None
            assert dialog.report.goals == ()
            dialog.show_closed.set_active(True)
            assert dialog.report.goals[0].status == "closed"
            assert dialog.toggle_closed(goal.handle, closed=True) is not None
            assert dialog.delete(goal.handle)
            assert app.db.get_savings_goal(goal.handle) is None
        finally:
            dialog.destroy()

    def test_savings_goals_dialog_changes_a_goal_in_one_scenario(self, app, window, tmp_path):
        from breadsched.gen.lib import Scenario
        from breadsched.gen.sample_book import create_sample_book
        from breadsched.gen.services import SaveSavingsGoal, goal_accounts, save_savings_goal

        path = tmp_path / "goals-override.breadsched"
        today = date.today()
        create_sample_book(path, as_of=today)
        app.open_book(str(path))
        handle, _name = goal_accounts(app.db)[0]
        goal = save_savings_goal(
            app.db,
            SaveSavingsGoal("Roof", handle, Money(900), today.replace(year=today.year + 1), today),
        ).value
        scenario = Scenario(name="Lean", start=today.replace(day=1))
        with app.db.transaction("Scenario") as txn:
            app.db.add_scenario(scenario, txn)
        dialog = app.on_savings_goals()
        try:
            dialog.edit(goal.handle)
            dialog.scenario_picker.set_selected(dialog._scenarios.index(scenario.handle))
            dialog.override_target.set_text("1500")
            assert dialog.apply_override()
            stored = app.db.get_scenario(scenario.handle).goal_overrides[goal.handle]
            assert stored.target_amount == Money(1500) and not stored.excluded
            assert dialog.goal_rows.get_child_at(9, 1).get_label() == "Lean: target 1,500.00"
            dialog.override_target.set_text("")
            dialog.override_excluded.set_active(True)
            assert dialog.apply_override()
            assert dialog.goal_rows.get_child_at(9, 1).get_label() == "Lean: left out"
            dialog.override_excluded.set_active(False)
            assert dialog.apply_override()
            assert app.db.get_scenario(scenario.handle).goal_overrides == {}
            dialog.override_target.set_text("-5")
            assert not dialog.apply_override()
            assert app.db.get_scenario(scenario.handle).goal_overrides == {}
        finally:
            dialog.destroy()

    def test_savings_goals_dialog_models_a_purchase_in_one_scenario(self, app, window, tmp_path):
        from breadsched.gen.lib import Scenario
        from breadsched.gen.sample_book import create_sample_book
        from breadsched.gen.services import (
            SaveSavingsGoal,
            goal_accounts,
            purchase_accounts,
            save_savings_goal,
        )

        path = tmp_path / "goals-purchase.breadsched"
        today = date.today()
        create_sample_book(path, as_of=today)
        app.open_book(str(path))
        handle, _name = goal_accounts(app.db)[0]
        target_date = today.replace(year=today.year + 1)
        goal = save_savings_goal(
            app.db, SaveSavingsGoal("Roof", handle, Money(900), target_date, today)
        ).value
        scenario = Scenario(name="Lean", start=today.replace(day=1))
        with app.db.transaction("Scenario") as txn:
            app.db.add_scenario(scenario, txn)
        into = next(h for h, name in purchase_accounts(app.db) if name.startswith("Expenses:"))
        dialog = app.on_savings_goals()
        try:
            dialog.edit(goal.handle)
            dialog.scenario_picker.set_selected(dialog._scenarios.index(scenario.handle))
            dialog.purchase_on.set_text(target_date.isoformat())
            dialog.purchase_picker.set_selected(dialog._purchase_accounts.index(into) + 1)
            assert dialog.apply_override()
            stored = app.db.get_scenario(scenario.handle).goal_overrides[goal.handle]
            assert (stored.purchase_on, stored.purchase_account) == (target_date, into)
            assert "bought on" in dialog.goal_rows.get_child_at(9, 1).get_label()
            # A purchase before the target date is refused and keeps the stored change.
            dialog.purchase_on.set_text(today.isoformat())
            assert not dialog.apply_override()
            assert app.db.get_scenario(scenario.handle).goal_overrides[goal.handle] == stored
            assert "on or after the goal's target date" in dialog.status.get_text()
        finally:
            dialog.destroy()

    def test_dashboard_lists_each_savings_goal(self, app, window, tmp_path):
        from breadsched.gen.sample_book import create_sample_book
        from breadsched.gen.services import SaveSavingsGoal, goal_accounts, save_savings_goal

        path = tmp_path / "goals-rows.breadsched"
        today = date.today()
        create_sample_book(path, as_of=today)
        app.open_book(str(path))
        window.show_category("dashboard")
        view = window._views["dashboard"]
        # With no goals the section has nothing to show and takes no room.
        assert view.section("goals") is None
        handle, _name = goal_accounts(app.db)[0]
        save_savings_goal(
            app.db,
            SaveSavingsGoal("Roof", handle, Money(900), today.replace(year=today.year + 1), today),
        )
        view.refresh()
        model = view.table("dashboard-goals").get_model()
        assert model.get_n_items() == 1
        row = model.get_item(0).row
        assert row.cells[0].text == "Roof" and row.link == "goals"

    def test_missed_occurrences_render_as_one_row_per_schedule(self, app, window, tmp_path):
        from datetime import timedelta

        from breadsched.gen.engine.dashboard import MissedGroup
        from breadsched.gen.sample_book import create_sample_book

        start = (date.today().replace(day=1) - timedelta(days=100)).replace(day=15)
        path = tmp_path / "missed.breadsched"
        create_sample_book(path, as_of=start)
        app.open_book(str(path))
        window.show_category("dashboard")
        view = window._views["dashboard"]
        groups = [item for item in view.board.display_bills if isinstance(item, MissedGroup)]
        assert groups
        rent = next(item for item in groups if item.name == "Sample rent")
        assert rent.frequency == "every month"
        model = view.table("dashboard").get_model()
        rows = [model.get_item(index).row for index in range(model.get_n_items())]
        rent_rows = [row for row in rows if row.cells[0].text == "Sample rent"]
        # One row for the missed dates (each listed below the range); an occurrence
        # due today is pending and keeps a row of its own.
        missed = [row for row in rent_rows if "missed" in row.cells[2].text]
        assert len(missed) == 1
        [row] = missed
        assert row.cells[1].text == f"{rent.next_due.isoformat()} to {rent.last_due.isoformat()}"
        assert row.cells[2].text.startswith(f"{rent.count} missed, ")
        assert row.cells[1].note.count(", ") == rent.count - 1
        assert row.link.startswith("schedule:")

    def test_imported_first_view_discloses_missing_cash_quote(
        self, app, window, tmp_path, gnucash_sqlite_path
    ):
        from breadsched.cli.main import main as cli
        from breadsched.gen.lib import Commodity, Split

        path = tmp_path / "imported.breadsched"
        assert cli(["init", str(path)]) == 0
        assert cli(["import", str(path), gnucash_sqlite_path.path]) == 0
        app.open_book(str(path))
        window.show_category("dashboard")
        view = window._views["dashboard"]
        assert view.board.groups == []
        assert view.board.report_summary()["net_worth"] == Money("2274.50")
        assert any(item.name == "Monthly rent" for item in view.board.bills)

        assets = app.db.get_account_by_name("Assets")
        income = app.db.get_account_by_name("Income")
        assert assets is not None and income is not None
        euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
        foreign_cash = Account(
            name="Foreign cash",
            atype=AccountType.BANK,
            parent=assets.handle,
            commodity=euro.handle,
        )
        entry = Transaction(post_date=date(2026, 1, 15), description="Foreign opening")
        entry.currency = euro.handle
        entry.splits = [Split(foreign_cash.handle, Money(10)), Split(income.handle, Money(-10))]
        with app.db.transaction("Foreign cash") as txn:
            app.db.add_commodity(euro, txn)
            app.db.add_account(foreign_cash, txn)
            app.db.add_transaction(entry, txn)
        view.schedule_refresh()
        view.flush_refresh()
        assert view.board.report_summary()["net_worth"] is None
        assert view.board.report_summary()["liquid"] is None
        assert view.board.missing_quotes == (foreign_cash.handle,)
        assert view.board.unavailable_reason("net_worth") == "Missing reporting-currency quote"
        assert any(item.name == "Monthly rent" for item in view.board.bills)


class TestAccountEditor:
    """Accounts are managed in the interface, not only on the command line."""

    @pytest.fixture
    def accounts_view(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("accounts")
        return window._views["accounts"]

    def _dialog(self, view, account=None):
        from breadsched.gui.dialogs.account_dialog import AccountDialog

        root = view.db.root_account()
        return AccountDialog(
            view.get_root(),
            view.db,
            account,
            default_parent=root.handle if root else None,
        )

    def test_the_view_offers_a_way_to_add_one(self, accounts_view):
        assert hasattr(accounts_view, "edit_account")

    def test_a_new_account_can_be_created(self, accounts_view, app):
        dialog = self._dialog(accounts_view)
        dialog.name_entry.set_text("Savings")
        dialog._on_save(None)
        assert app.db.get_account_by_name("Savings") is not None

    def test_an_opening_balance_can_be_posted_with_it(self, accounts_view, app):
        from breadsched.gen.engine import ledger
        from breadsched.gen.lib import Money

        dialog = self._dialog(accounts_view)
        dialog.name_entry.set_text("Savings")
        dialog.opening_entry.set_text("2500.00")
        dialog._on_save(None)

        handle = app.db.get_account_by_name("Savings").handle
        assert ledger.balance_amount(app.db, handle).value == Money("2500.00")

    def test_an_existing_account_opens_on_its_values(self, accounts_view, app):
        account = app.db.get_account_by_name("Assets:Checking Account")
        dialog = self._dialog(accounts_view, account)
        assert dialog.editing is True
        assert dialog.name_entry.get_text() == account.name

    def test_invalid_opening_amount_does_not_raise_a_secondary_exception(self, accounts_view, app):
        dialog = self._dialog(accounts_view)
        dialog.name_entry.set_text("Savings")
        dialog.opening_entry.set_text("not an amount")
        before = sorted(item.handle for item in app.db.iter_transactions())

        dialog._on_save(None)

        assert sorted(item.handle for item in app.db.iter_transactions()) == before
        assert app.db.get_account_by_name("Savings") is None
        assert dialog.status.get_text() == "Enter a valid opening balance."

    def test_dialog_close_refreshes_view_and_allows_default_close(self, accounts_view, monkeypatch):
        calls = []
        monkeypatch.setattr(accounts_view, "refresh", lambda: calls.append("refresh"))

        assert accounts_view.refresh_on_close(None) is False
        assert calls == ["refresh"]

    def test_an_edit_is_stored(self, accounts_view, app):
        account = app.db.get_account_by_name("Assets:Checking Account")
        dialog = self._dialog(accounts_view, account)
        book_group = account.group
        dialog.group_entry.set_text("Cash")
        dialog._on_save(None)
        # The Dashboard group is the computer account's own.
        from breadsched.api.local import book_server

        assert book_server(app.db).account(account.handle).account.group == "Cash"
        assert app.db.get_account(account.handle).group == book_group

    def test_imported_account_parent_hidden_and_commodity_round_trip(self, accounts_view, app):
        from breadsched.gen.lib import (
            Account,
            AccountType,
            Commodity,
            GnuCashAccountField,
        )

        root = app.db.root_account()
        with app.db.transaction("add imported-style account structure") as txn:
            commodity = Commodity(namespace="FUND", mnemonic="GENERIC", fullname="Generic security")
            app.db.add_commodity(commodity, txn)
            parent = Account(
                name="Ordinary parent",
                atype=AccountType.ASSET,
                parent=root.handle,
                placeholder=False,
            )
            app.db.add_account(parent, txn)
            child = Account(
                name="Imported child",
                atype=AccountType.INVESTMENT,
                parent=parent.handle,
                commodity=commodity.handle,
                hidden=True,
                commodity_scu=1000,
            )
            child.notes = "Local planning note"
            child.imported_notes_digest = "digest-of-the-imported-note"
            child.source_guid = "imported-account-guid"
            child.source_type = "STOCK"
            child.source_fields = [GnuCashAccountField("slot:color", "string", "#315a74")]
            app.db.add_account(child, txn)

        dialog = self._dialog(accounts_view, child)
        selected_parent = dialog.parents[dialog.parent_picker.get_selected()]
        assert selected_parent.handle == parent.handle
        assert dialog.hidden_check.get_active() is True
        assert dialog.commodity_scu_entry.get_text() == "1000"
        assert dialog.commodity_handles[dialog.commodity_picker.get_selected()] == commodity.handle
        assert dialog.source_summary.get_text() == "STOCK"
        assert dialog.source_button.get_visible() is True
        # GnuCash is not the system of record: every imported field can be changed.
        for control in (
            dialog.name_entry,
            dialog.commodity_picker,
            dialog.commodity_scu_entry,
            dialog.parent_picker,
            dialog.code_entry,
            dialog.description_entry,
            dialog.placeholder_check,
            dialog.hidden_check,
        ):
            assert control.get_sensitive() is True
        assert dialog.type_picker.get_sensitive() is True
        assert dialog.notes_view.get_sensitive() is True
        assert dialog.group_entry.get_sensitive() is True
        notes_buffer = dialog.notes_view.get_buffer()
        notes_start, notes_end = notes_buffer.get_bounds()
        assert notes_buffer.get_text(notes_start, notes_end, True) == "Local planning note"

        rebuilt = dialog.build()
        assert rebuilt.parent == parent.handle
        assert rebuilt.hidden is True
        assert rebuilt.commodity == commodity.handle
        assert rebuilt.commodity_scu == 1000
        assert rebuilt.notes == "Local planning note"
        assert rebuilt.imported_notes_digest == "digest-of-the-imported-note"
        assert rebuilt.source_guid == "imported-account-guid"
        assert rebuilt.source_type == "STOCK"
        assert rebuilt.source_fields == child.source_fields

        # Unhide it, and change a GnuCash field in Details; both are saved.
        dialog.hidden_check.set_active(False)
        dialog._show_source_details(None)
        window, entries, keep = dialog.details
        [(_field, color)] = entries
        color.set_text("#aa0000")
        keep.emit("clicked")
        dialog._on_save(None)
        saved = app.db.get_account(child.handle)
        assert saved.hidden is False
        assert saved.source_fields == [GnuCashAccountField("slot:color", "string", "#aa0000")]
        assert saved.imported_values["hidden"] is True
        assert saved.imported_values["field:slot:color"] == "#315a74"

    def test_loan_fields_only_show_for_a_loan(self, accounts_view, app):
        from breadsched.gen.lib import AccountType
        from breadsched.gui.dialogs.account_dialog import _TYPES

        dialog = self._dialog(accounts_view)
        dialog.type_picker.set_selected(_TYPES.index(AccountType.BANK))
        assert dialog.loan_box.get_visible() is False
        dialog.type_picker.set_selected(_TYPES.index(AccountType.LOAN))
        assert dialog.loan_box.get_visible() is True

    def test_card_fields_only_show_for_a_card(self, accounts_view, app):
        from breadsched.gen.lib import AccountType
        from breadsched.gui.dialogs.account_dialog import _TYPES

        dialog = self._dialog(accounts_view)
        dialog.type_picker.set_selected(_TYPES.index(AccountType.CREDIT))
        assert dialog.card_box.get_visible() is True
        dialog.type_picker.set_selected(_TYPES.index(AccountType.BANK))
        assert dialog.card_box.get_visible() is False

    def test_a_card_carrying_a_balance_records_its_payment(self, accounts_view, app):
        from breadsched.gen.lib import AccountType, Money
        from breadsched.gui.dialogs.account_dialog import _TYPES

        dialog = self._dialog(accounts_view)
        dialog.name_entry.set_text("Visa")
        dialog.type_picker.set_selected(_TYPES.index(AccountType.CREDIT))
        dialog.full_check.set_active(False)
        dialog.usual_entry.set_text("400.00")
        dialog.day_spin.set_value(22)
        checking = app.db.get_account_by_name("Assets:Checking Account")
        payment_index = next(
            index
            for index, account in enumerate(dialog.payment_accounts, start=1)
            if account.handle == checking.handle
        )
        dialog.card_payment_picker.set_selected(payment_index)
        dialog._on_save(None)

        card = app.db.get_account_by_name("Visa")
        assert card.carries_balance is True
        assert card.card.usual_payment == Money("400.00")
        assert card.card.payment_day == 22
        assert card.card.payment_account == checking.handle

    def test_a_card_paid_in_full_keeps_an_editable_payment_day(self, accounts_view, app):
        from breadsched.gen.lib import AccountType
        from breadsched.gui.dialogs.account_dialog import _TYPES

        dialog = self._dialog(accounts_view)
        dialog.name_entry.set_text("Monthly card")
        dialog.type_picker.set_selected(_TYPES.index(AccountType.CREDIT))
        assert dialog.full_check.get_active() is True
        assert dialog.day_spin.get_sensitive() is True
        dialog.day_spin.set_value(17)
        dialog.full_check.set_active(False)
        dialog.full_check.set_active(True)
        assert dialog.day_spin.get_sensitive() is True
        assert dialog.usual_entry.get_sensitive() is False
        dialog._on_save(None)

        card = app.db.get_account_by_name("Monthly card")
        assert card.card.pays_in_full is True
        assert card.card.payment_day == 17
        reopened = self._dialog(accounts_view, card)
        assert reopened.day_spin.get_sensitive() is True
        assert reopened.day_spin.get_value_as_int() == 17

    def test_emergency_fund_choice_only_appears_for_eligible_accounts(self, accounts_view, app):
        from breadsched.gen.lib import AccountType
        from breadsched.gui.dialogs.account_dialog import _TYPES

        dialog = self._dialog(accounts_view)
        dialog.type_picker.set_selected(_TYPES.index(AccountType.BANK))
        assert dialog.emergency_check.get_visible() is False
        dialog.type_picker.set_selected(_TYPES.index(AccountType.EXPENSE))
        assert dialog.emergency_check.get_visible() is True
        assert dialog.emergency_check.get_active() is True
        dialog.name_entry.set_text("Optional expense")
        dialog.emergency_check.set_active(False)
        dialog._on_save(None)

        account = app.db.get_account_by_name("Optional expense")
        assert account.emergency_fund_eligible is True
        assert account.emergency_fund_included is False

    def test_a_loan_can_name_its_asset(self, accounts_view, app):
        from breadsched.gen.lib import Account, AccountType
        from breadsched.gui.dialogs.account_dialog import _TYPES

        with app.db.transaction("house") as txn:
            house = Account(
                name="House",
                atype=AccountType.ASSET,
                parent=app.db.root_account().handle,
            )
            app.db.add_account(house, txn)

        dialog = self._dialog(accounts_view)
        dialog.name_entry.set_text("Mortgage")
        dialog.type_picker.set_selected(_TYPES.index(AccountType.LOAN))
        index = next(i for i, a in enumerate(dialog.assets, start=1) if a.handle == house.handle)
        dialog.asset_picker.set_selected(index)
        dialog._on_save(None)

        assert app.db.get_account_by_name("Mortgage").liability.linked_asset == house.handle

    def test_deleting_an_account_with_history_is_refused_with_a_reason(self, accounts_view, app):
        account = app.db.get_account_by_name("Assets:Checking Account")
        dialog = self._dialog(accounts_view, account)
        dialog._on_delete(None)
        assert app.db.get_account(account.handle) is not None
        assert dialog.status.get_text()

    def test_an_unused_account_can_be_deleted(self, accounts_view, app):
        dialog = self._dialog(accounts_view)
        dialog.name_entry.set_text("Spare")
        dialog._on_save(None)
        spare = app.db.get_account_by_name("Spare")

        editor = self._dialog(accounts_view, spare)
        editor._on_delete(None)
        assert app.db.get_account(spare.handle) is None

    def test_a_nameless_account_cannot_be_saved(self, accounts_view):
        dialog = self._dialog(accounts_view)
        dialog.name_entry.set_text("")
        assert dialog.save_button.get_sensitive() is False


class TestDashboardBillsLinkToSchedules:
    """A bill is a scheduled transaction seen from another angle."""

    def test_the_frequency_column_reads_as_the_schedule_says(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("dashboard")
        view = window._views["dashboard"]
        for bill in view.board.bills:
            assert bill.frequency.startswith("every")

    def test_activating_a_bill_opens_its_schedule(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("dashboard")
        view = window._views["dashboard"]
        if not view.board.bills:
            pytest.skip("this book has no bills to open")

        bills = view.table("dashboard")
        row = next(
            index
            for index in range(bills.get_model().get_n_items())
            if bills.get_model().get_item(index).row.link.startswith("schedule:")
        )
        bills.emit("activate", row)
        assert window.stack.get_visible_child_name() == "scheduled"

    def test_the_dashboard_uses_plan_schedules(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("dashboard")
        view = window._views["dashboard"]
        assert view.board is not None
        assert view.board.bills


class TestAccountDialogConstruction:
    """Building the dialog must not depend on the order its widgets are made.

    Setting a dropdown's initial value emits notify::selected, which reached a
    validator referring to widgets further down the constructor. The dialog raised
    before it could be shown — once per emission, so a single click produced five
    tracebacks and no window.
    """

    def test_it_builds_for_a_new_account(self, app, window, populated_book):
        from breadsched.gui.dialogs.account_dialog import AccountDialog

        app.open_book(populated_book)
        dialog = AccountDialog(window, app.db, None, default_parent=app.db.root_account().handle)
        assert dialog.save_button.get_sensitive() is False

    def test_it_builds_for_an_existing_account(self, app, window, populated_book):
        from breadsched.gui.dialogs.account_dialog import AccountDialog

        app.open_book(populated_book)
        account = app.db.get_account_by_name("Assets:Checking Account")
        dialog = AccountDialog(window, app.db, account)
        assert dialog.name_entry.get_text() == account.name

    def test_it_builds_for_every_account_type(self, app, window, populated_book):
        """Each type sets a different initial dropdown, and each one emits."""
        from breadsched.gui.dialogs.account_dialog import AccountDialog

        app.open_book(populated_book)
        for account in list(app.db.iter_accounts()):
            if account.is_root:
                continue
            dialog = AccountDialog(window, app.db, account)
            assert dialog.selected_type is account.atype

    def test_validation_runs_once_the_dialog_is_ready(self, app, window, populated_book):
        from breadsched.gui.dialogs.account_dialog import AccountDialog

        app.open_book(populated_book)
        dialog = AccountDialog(window, app.db, None, default_parent=app.db.root_account().handle)
        dialog.name_entry.set_text("Something")
        assert dialog.save_button.get_sensitive() is True

    def test_fsa_funding_years_take_a_carryover_and_a_grace_period(
        self, app, window, populated_book
    ):
        from datetime import date as day

        from breadsched.gen.lib import FsaFundingYear
        from breadsched.gui.dialogs.account_dialog import AccountDialog

        app.open_book(populated_book)
        account = app.db.get_account_by_name("Assets:Checking Account")
        account.fsa.years = [
            FsaFundingYear(
                day(2026, 1, 1),
                day(2026, 12, 31),
                Money("1000"),
                day(2027, 3, 31),
                carryover_limit=Money("640"),
            )
        ]
        dialog = AccountDialog(window, app.db, account)
        row = dialog.fsa_rows.get_first_child()
        _start, _through, _election, _runout, carryover, grace = row._fsa_fields
        assert carryover.get_text() == "640.00"
        assert dialog._fsa_year_values()[0].carryover_limit == Money("640")
        grace.set_text("2027-03-15")
        both = dialog._fsa_year_values()[0]
        assert (both.carryover_limit, both.grace_through) == (Money("640"), day(2027, 3, 15))
        grace.set_text("2027-04-15")
        with pytest.raises(ValueError, match="after the run-out"):
            dialog._fsa_year_values()

    def test_an_fsa_can_be_marked_dependent_care(self, app, window, populated_book):
        from breadsched.gen.lib import AccountType
        from breadsched.gui.dialogs.account_dialog import AccountDialog

        app.open_book(populated_book)
        account = app.db.get_account_by_name("Assets:Checking Account")
        account.atype = AccountType.FSA
        dialog = AccountDialog(window, app.db, account)
        try:
            assert not dialog.fsa_dependent_care.get_active()
            dialog.fsa_dependent_care.set_active(True)
            assert dialog.build().fsa.dependent_care
        finally:
            dialog.destroy()
        account.fsa.dependent_care = True
        reopened = AccountDialog(window, app.db, account)
        try:
            assert reopened.fsa_dependent_care.get_active()
        finally:
            reopened.destroy()

    def test_a_security_account_chooses_its_cost_basis_method(self, app, window, populated_book):
        from breadsched.gen.lib import AccountType
        from breadsched.gui.dialogs.account_dialog import AccountDialog

        app.open_book(populated_book)
        account = app.db.get_account_by_name("Assets:Checking Account")
        bank = AccountDialog(window, app.db, account)
        try:
            assert not bank.cost_basis_box.get_visible()
        finally:
            bank.destroy()
        account.atype = AccountType.INVESTMENT
        dialog = AccountDialog(window, app.db, account)
        try:
            assert dialog.cost_basis_box.get_visible()
            assert dialog.cost_basis_picker.get_selected() == 0
            dialog.cost_basis_picker.set_selected(1)
            assert dialog.build().investment.cost_basis_method == "average"
        finally:
            dialog.destroy()
        account.investment.cost_basis_method = "average"
        reopened = AccountDialog(window, app.db, account)
        try:
            assert reopened.cost_basis_picker.get_selected() == 1
        finally:
            reopened.destroy()

    def test_an_asset_account_can_lose_value_over_time(self, app, window, populated_book):
        from datetime import date
        from decimal import Decimal

        from breadsched.gen.lib import AccountType, Money
        from breadsched.gen.lib.account import Depreciation
        from breadsched.gui.dialogs.account_dialog import AccountDialog
        from breadsched.gui.widgets.date_entry import shown_date

        app.open_book(populated_book)
        account = app.db.get_account_by_name("Assets:Checking Account")
        bank = AccountDialog(window, app.db, account)
        try:
            assert not bank.depreciation_box.get_visible()
        finally:
            bank.destroy()
        account.atype = AccountType.ASSET
        dialog = AccountDialog(window, app.db, account)
        try:
            assert dialog.depreciation_box.get_visible()
            assert not dialog.depreciates_check.get_active()
            assert dialog.build().depreciation == Depreciation()
            dialog.depreciates_check.set_active(True)
            assert dialog.build().depreciation == Depreciation(Decimal("0.15"))
            dialog.depreciation_rate.set_text("100")
            assert "less than 100%" in dialog.status.get_text()
            dialog.depreciation_rate.set_text("12.5")
            dialog.stated_value.set_text("14,000")
            assert "or neither" in dialog.status.get_text()
            dialog.valued_on.set_text(shown_date(date(2026, 6, 1)))
            account = dialog.build()
        finally:
            dialog.destroy()
        known = Depreciation(Decimal("0.125"), Money(14000), date(2026, 6, 1))
        assert account.depreciation == known
        reopened = AccountDialog(window, app.db, account)
        try:
            assert reopened.build().depreciation == known
            reopened.depreciates_check.set_active(False)
            assert reopened.build().depreciation == Depreciation()
        finally:
            reopened.destroy()

    def test_security_price_dialog_creates_an_exact_dated_quote(self, app, window, populated_book):
        from breadsched.gui.dialogs.security_price_dialog import SecurityPriceDialog

        app.open_book(populated_book)
        dialog = SecurityPriceDialog(window, app.db)
        dialog.mnemonic_entry.set_text("INDEX")
        dialog.fullname_entry.set_text("Generic index fund")
        dialog.date_entry.set_text("2026-03-01")
        dialog.price_entry.set_text("125,25")
        dialog._on_save(None)

        security = app.db.get_commodity_by_mnemonic("INDEX")
        assert security is not None
        price = next(app.db.iter_prices(commodity=security.handle))
        assert price.quote_date == date(2026, 3, 1)
        assert price.value == Money("125.25")


class TestExchangeRateDialog:
    """GTK manual FX entry uses the same exact quote contract as web and CLI."""

    @pytest.fixture
    def fx_book(self, app, populated_book):
        from breadsched.gen.lib import Commodity, CommodityPrice

        app.open_book(populated_book)
        euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
        with app.db.transaction("Add euro") as txn:
            app.db.add_commodity(euro, txn)
        usd = app.db.get_commodity_by_mnemonic("USD")
        imported = CommodityPrice(
            commodity=euro.handle,
            currency=usd.handle,
            quote_date=date(2026, 3, 1),
            value=Money("1.05"),
            source="user:price-editor",
        )
        with app.db.transaction("Imported quote") as txn:
            app.db.add_price(imported, txn)
        return app, euro, usd

    def _dialog(self, window, app, euro, usd):
        from breadsched.gui.dialogs.exchange_rate_dialog import ExchangeRateDialog

        dialog = ExchangeRateDialog(window, app.db)
        handles = [item.handle for item in dialog.currencies]
        dialog.source_picker.set_selected(handles.index(euro.handle))
        dialog.target_picker.set_selected(handles.index(usd.handle))
        return dialog

    def test_saves_a_directional_manual_quote_and_keeps_imported_evidence(self, fx_book, window):
        app, euro, usd = fx_book
        dialog = self._dialog(window, app, euro, usd)
        assert "Latest EUR→USD: 1.05 on 2026-03-01" in dialog.current.get_text()
        dialog.date_entry.set_text("2026-03-01")
        dialog.rate_entry.set_text("1,10")

        saved = dialog.save()

        assert saved is not None
        prices = list(app.db.iter_prices(commodity=euro.handle, currency=usd.handle))
        assert sorted((p.source, p.value) for p in prices) == [
            ("breadsched", Money("1.10")),
            ("user:price-editor", Money("1.05")),
        ]

    def test_invalid_rates_are_refused_without_writing(self, fx_book, window):
        app, euro, usd = fx_book
        before = len(list(app.db.iter_prices()))
        dialog = self._dialog(window, app, euro, usd)
        dialog.rate_entry.set_text("0")
        assert dialog.save() is None
        assert "greater than zero" in dialog.status.get_text()

        dialog.target_picker.set_selected(dialog.source_picker.get_selected())
        dialog.rate_entry.set_text("1.2")
        assert dialog.save() is None
        assert "different currencies" in dialog.status.get_text()

        dialog.target_picker.set_selected(
            [item.handle for item in dialog.currencies].index(usd.handle)
        )
        dialog.date_entry.set_text("March 1")
        assert dialog.save() is None
        assert "2026-03-15" in dialog.status.get_text()
        assert len(list(app.db.iter_prices())) == before

    def test_accounts_view_offers_the_exchange_rate_editor(self, fx_book, window):
        """#156: a toolbar icon while Accounts is shown, and a menu item."""
        window.show_category("accounts")
        names = [
            button.get_action_name()
            for button in _descendants(window.view_tools)
            if isinstance(button, Gtk.Button)
        ]
        assert "win.accounts-exchange-rate" in names
        assert window.lookup_action("accounts-exchange-rate").get_enabled()


class TestRepaintsAreDeferred:
    def test_database_open_state_is_used_as_a_property(self):
        """Deferred-refresh guards must not call ``DbSQLite.is_open``."""
        from pathlib import Path

        source = Path("src/breadsched/gui/views/_base.py").read_text()
        assert ".is_open()" not in source

    @pytest.fixture
    def plan_view(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("plan")
        return window._views["plan"]

    def test_deferred_repaint_happens(self, plan_view):
        """A repaint waits, and several requested meanwhile are one repaint."""
        plan_view.schedule_refresh()
        plan_view.schedule_refresh()
        plan_view.schedule_refresh()
        assert plan_view._refresh_pending is True
        assert plan_view._refresh_source_id is not None
        plan_view.flush_refresh()
        assert plan_view._refresh_pending is False
        assert plan_view._refresh_source_id is None

    def test_the_dashboard_defers_its_rebuild_too(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("dashboard")
        view = window._views["dashboard"]
        view._refresh_pending = False

        view.schedule_refresh()
        assert view._refresh_pending is True
        view.flush_refresh()
        assert view._refresh_pending is False


#: Criticals seen since the writer was installed. Module level because GLib only
#: accepts one writer function per process.
_CRITICALS: list[str] = []
_WRITER_INSTALLED = False


def _install_log_writer() -> None:
    global _WRITER_INSTALLED
    if _WRITER_INSTALLED:
        return

    from breadsched.gui.gi_setup import GLib

    def writer(level, fields, _n, _data):
        text = ""
        for field in fields:
            if field.key == "MESSAGE":
                value = field.value
                text = value.get_string() if hasattr(value, "get_string") else str(value)
        if level & GLib.LogLevelFlags.LEVEL_CRITICAL:
            _CRITICALS.append(text)
        return GLib.LogWriterOutput.HANDLED

    GLib.log_set_writer_func(writer, None)
    _WRITER_INSTALLED = True


@pytest.mark.skipif(not _DISPLAY_OK, reason="no display")
class TestNoGtkCriticals:
    """GTK complains on stderr and carries on, so nothing fails without watching.

    A critical is a bug that has already happened; this harness turns the ones we
    can provoke into test failures.
    """

    @pytest.fixture
    def criticals(self):
        """Collect GTK criticals raised during one test.

        The writer is installed once for the whole process: GLib aborts if
        ``g_log_set_writer_func`` is called a second time, which took the test
        runner down with a trace trap the first time this fixture set it per test.
        """
        _install_log_writer()
        del _CRITICALS[:]
        yield _CRITICALS
        del _CRITICALS[:]

    def test_building_every_view_is_quiet(self, app, window, populated_book, criticals):
        app.open_book(populated_book)
        for key, _label, _icon in CATEGORIES:
            window.show_category(key)
        assert criticals == []

    def test_changing_plan_grouping_is_quiet(self, app, window, populated_book, criticals):
        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        view.period.set_selected(list(ReportingPeriod).index(ReportingPeriod.QUARTER))
        assert criticals == []

    def test_changing_the_dashboard_horizons_is_quiet(self, app, window, populated_book, criticals):
        app.open_book(populated_book)
        window.show_category("dashboard")
        view = window._views["dashboard"]
        from breadsched.gui.dialogs.dashboard_settings import DashboardSettings

        dialog = DashboardSettings(app.db, tables=view.column_tables())
        dialog.emergency_spin.set_value(9)
        dialog.liquidity_spin.set_value(45)
        assert dialog.save()
        view.refresh()
        view.flush_refresh()
        assert criticals == []


class TestStartScreen:
    """A book is opened deliberately, never created behind the user's back."""

    def test_no_book_is_open_at_first(self, window):
        assert window.stack.get_visible_child_name() == "empty"

    def test_activation_without_a_remembered_book_stays_on_start_screen(self, app):
        app.do_activate()
        window = app.props.active_window
        assert app.db is None
        assert isinstance(window, ViewManager)
        assert window.stack.get_visible_child_name() == "empty"

    def test_all_four_ways_in_are_offered(self, app, window):
        actions = _action_names(window.stack.get_child_by_name("empty"))
        assert set(actions) >= {
            "app.new",
            "app.new-guided",
            "app.open",
            "app.import-new",
            "app.open-default",
        }

    def test_every_offered_action_exists(self, app, window):
        for name in _action_names(window.stack.get_child_by_name("empty")):
            assert app.has_action(name.removeprefix("app.")), f"{name} is not wired"

    def test_file_menu_offers_import_into_a_new_book(self):
        from breadsched.gui.app import build_menu_model

        menu = build_menu_model()
        actions = _menu_actions(menu)
        assert "app.import-new" in actions
        assert "app.import" in actions
        assert {"app.backup", "app.restore", "app.verify"} <= set(actions)

    def test_the_default_book_is_named_but_not_created(self, tmp_path, monkeypatch):
        from breadsched.gui import paths

        monkeypatch.setenv("XDG_DOCUMENTS_DIR", str(tmp_path))
        target = paths.default_book_path()
        assert target.parent == tmp_path
        assert not target.exists(), "the start screen must not create it"

    def test_opening_the_default_creates_it_on_request(self, app, window, tmp_path, monkeypatch):
        from breadsched.gui import paths

        monkeypatch.setenv("XDG_DOCUMENTS_DIR", str(tmp_path))
        app.on_open_default()
        assert paths.default_book_path().exists()
        assert app.db is not None
        assert window.stack.get_visible_child_name() != "empty"

    def test_use_default_never_overwrites_an_existing_user_book(
        self, app, window, tmp_path, monkeypatch
    ):
        from breadsched.cli.main import main as cli
        from breadsched.gen.lib import Account, AccountType
        from breadsched.gui import paths

        target = tmp_path / "BreadSched.breadsched"
        assert cli(["init", str(target)]) == 0
        marker_db = DbSQLite()
        marker_db.load(str(target))
        with marker_db.transaction("recognizable user data") as txn:
            marker = Account(
                name="Existing user data",
                atype=AccountType.BANK,
                parent=marker_db.root_account().handle,
            )
            marker_db.add_account(marker, txn)
        marker_db.close()

        monkeypatch.setattr(paths, "default_book_path", lambda: target)
        app.settings.remove("general", "last_book_path")
        app.settings.save()

        app.on_open_default()

        assert app.db is not None
        assert app.db.get_account(marker.handle) is not None
        assert app.settings.get("general", "last_book_path") == str(target.resolve())

    def test_starter_materialization_refuses_to_replace_an_existing_book(self, tmp_path):
        from breadsched.gui.app import BreadSchedApplication

        target = tmp_path / "existing.breadsched"
        target.write_bytes(b"do not replace")

        with pytest.raises(FileExistsError):
            BreadSchedApplication._materialize_starter_book(target)

        assert target.read_bytes() == b"do not replace"

    def test_opening_the_default_twice_reuses_it(self, app, window, tmp_path, monkeypatch):
        from breadsched.gen.lib import Account, AccountType
        from breadsched.gui import paths

        monkeypatch.setenv("XDG_DOCUMENTS_DIR", str(tmp_path))
        app.on_open_default()
        with app.db.transaction("mark") as txn:
            app.db.add_account(
                Account(name="Marker", atype=AccountType.BANK, parent=app.db.root_account().handle),
                txn,
            )
        app.on_open_default()
        assert app.db.get_account_by_name("Marker") is not None
        assert paths.default_book_path().exists()

    def test_the_documents_folder_is_used_when_there_is_one(self, tmp_path, monkeypatch):
        from breadsched.gui import paths

        monkeypatch.delenv("XDG_DOCUMENTS_DIR", raising=False)
        documents = tmp_path / "Documents"
        documents.mkdir()
        monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: tmp_path))
        assert paths.documents_directory() == documents

    def test_home_is_the_fallback(self, tmp_path, monkeypatch):
        from breadsched.gui import paths

        monkeypatch.delenv("XDG_DOCUMENTS_DIR", raising=False)
        monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: tmp_path))
        assert paths.documents_directory() == tmp_path

    def test_only_breadsched_books_are_offered(self):
        from breadsched.gui.paths import READABLE_SUFFIXES

        assert READABLE_SUFFIXES == (".breadsched",)


def _action_names(widget, found=None):
    found = [] if found is None else found
    name = widget.get_action_name() if hasattr(widget, "get_action_name") else None
    if name:
        found.append(name)
    child = widget.get_first_child() if hasattr(widget, "get_first_child") else None
    while child is not None:
        _action_names(child, found)
        child = child.get_next_sibling()
    return found


def _menu_targets(menu, action_name):
    """The string targets of each item in ``menu`` (and its sections) for one action."""
    targets = []
    for index in range(menu.get_n_items()):
        action = menu.get_item_attribute_value(index, "action", None)
        if action is not None and action.get_string() == action_name:
            targets.append(menu.get_item_attribute_value(index, "target", None).get_string())
        for link_name in ("section", "submenu"):
            linked = menu.get_item_link(index, link_name)
            if linked is not None:
                targets.extend(_menu_targets(linked, action_name))
    return targets


def _menu_actions(menu):
    actions = []
    for index in range(menu.get_n_items()):
        action = menu.get_item_attribute_value(index, "action", None)
        if action is not None:
            actions.append(action.get_string())
        for link_name in ("section", "submenu"):
            linked = menu.get_item_link(index, link_name)
            if linked is not None:
                actions.extend(_menu_actions(linked))
    return actions


class TestImportDialogProgress:
    """A slow import must not look like a hung application."""

    @pytest.fixture
    def dialog(self, app, window, populated_book):
        from breadsched.gui.dialogs.import_dialog import ImportDialog

        app.open_book(populated_book)
        return ImportDialog(window, app.db)

    def test_the_dialog_is_big_enough_to_read_warnings_in(self, dialog):
        width, height = dialog.get_default_size()
        assert width >= 800 and height >= 600

    def test_the_meter_is_hidden_until_an_import_starts(self, dialog):
        assert dialog.progress.get_visible() is False

    def test_it_shows_progress_while_importing(self, dialog, gnucash_sqlite_path):
        seen = []
        original = dialog._on_progress

        def watching(stage, done, total):
            seen.append((stage, done, total))
            original(stage, done, total)

        dialog._on_progress = watching
        dialog.set_source(gnucash_sqlite_path.path)
        dialog._on_import(None)
        assert dialog.wait_for_background()

        assert seen, "the importer reported no progress at all"
        assert any(stage for stage, _d, _t in seen)

    def test_import_runs_outside_the_gtk_thread(self, dialog, gnucash_sqlite_path, monkeypatch):
        dialog.set_source(gnucash_sqlite_path.path)
        observed = []
        original = dialog._plugin.run

        def inspect_worker(*args, **kwargs):
            observed.append(threading.get_ident())
            return original(*args, **kwargs)

        monkeypatch.setattr(dialog._plugin, "run", inspect_worker)
        dialog._on_import(None)
        assert dialog.wait_for_background()

        assert observed and observed[0] != threading.get_ident()

    def test_reimport_notifies_views_once_on_the_gtk_thread(self, dialog, gnucash_sqlite_path):
        """A worker callback must never rebuild GTK list models directly."""
        gtk_thread = threading.get_ident()
        notifications = []
        dialog.db.connect(
            "database-changed", lambda *_: notifications.append(threading.get_ident())
        )
        dialog.set_source(gnucash_sqlite_path.path)

        dialog._on_import(None)
        assert dialog.wait_for_background()

        assert notifications == [gtk_thread]

    def test_it_finishes_at_full(self, dialog, gnucash_sqlite_path):
        dialog.set_source(gnucash_sqlite_path.path)
        dialog._on_import(None)
        assert dialog.wait_for_background()
        assert dialog.progress.get_fraction() == 1.0
        assert "Finished" in dialog.progress.get_text()

    def test_an_xml_book_pulses_rather_than_lying(self, dialog, gnucash_xml_path):
        """An XML book gives no count in advance, so a fraction would be invented."""
        dialog.set_source(gnucash_xml_path.path)
        dialog._on_import(None)
        assert dialog.wait_for_background()
        assert "transactions" in dialog.result_view.get_text()

    def test_fifty_warnings_are_shown(self, dialog):
        from breadsched.gui.dialogs.import_dialog import WARNING_LIMIT
        from breadsched.plugins.importer.gnucash_common import ImportResult

        assert WARNING_LIMIT == 50
        result = ImportResult()
        for index in range(120):
            result.warn(f"warning number {index}")
        detail = result.detail(limit=WARNING_LIMIT)
        assert "warning number 49" in detail
        assert "warning number 50" not in detail
        assert "70 more" in detail

    def test_the_meter_is_cleared_when_another_file_is_chosen(
        self, dialog, gnucash_sqlite_path, gnucash_xml_path
    ):
        dialog.set_source(gnucash_sqlite_path.path)
        dialog._on_import(None)
        assert dialog.wait_for_background()
        dialog.set_source(gnucash_xml_path.path)
        assert dialog.progress.get_visible() is False
        assert dialog.progress.get_fraction() == 0.0


class TestCsvImportDialog:
    """Map, preview, and import a CSV statement through the shared service."""

    STATEMENT = (
        "Date,Description,Amount,Memo\n"
        "2026-09-01,Corner Grocer,-42.10,card\n"
        "2026-09-02,Refund,5.00,\n"
    )

    @pytest.fixture
    def dialog(self, app, window, populated_book):
        from breadsched.gui.dialogs.csv_import_dialog import CsvImportDialog

        app.open_book(populated_book)
        dialog = CsvImportDialog(window, app.db)
        yield dialog
        dialog.destroy()

    def _load(self, dialog, tmp_path, text=None):
        path = tmp_path / "statement.csv"
        path.write_text(text or self.STATEMENT, encoding="utf-8")
        dialog.set_source(str(path))
        return path

    def test_reading_columns_suggests_a_mapping(self, dialog, tmp_path):
        self._load(dialog, tmp_path)

        assert dialog.columns == ("Date", "Description", "Amount", "Memo")
        assert dialog.mapping().date == "Date"
        assert dialog.mapping().amount == "Amount"
        assert dialog.mapping().description == "Description"
        assert dialog.mapping().memo == "Memo"
        assert dialog.mapping().debit is None
        assert "utf-8" in dialog.layout_label.get_text()

    def test_split_columns_map_pairs_and_post_balanced_splits(self, dialog, tmp_path, app):
        from breadsched.gen.lib.account import AccountClass

        first, second = sorted(
            app.db.full_name(account)
            for account in app.db.iter_accounts()
            if account.account_class is AccountClass.EXPENSE and not account.placeholder
        )[:2]
        self._load(
            dialog,
            tmp_path,
            "Date,Description,Amount,Cat 1,Amt 1,Cat 2,Amt 2\n"
            f"2026-09-01,Warehouse,-30.00,{first},-20.00,{second},-10.00\n",
        )
        options = ["(none)", *dialog.columns]
        for (category, amount), picker in zip(
            (("Cat 1", "Amt 1"), ("Cat 2", "Amt 2")),
            (dialog.add_split(), dialog.add_split()),
            strict=True,
        ):
            picker[0].set_selected(options.index(category))
            picker[1].set_selected(options.index(amount))
        dialog.add_split()  # left empty: ignored

        assert dialog.mapping().splits == (("Cat 1", "Amt 1"), ("Cat 2", "Amt 2"))
        preview = dialog.preview()
        assert preview is not None
        assert [row.status for row in preview.rows] == ["new"]
        assert len(preview.rows[0].splits) == 2
        assert dialog.import_rows() is not None
        posted = [item for item in app.db.iter_transactions() if item.description == "Warehouse"]
        assert len(posted) == 1 and len(posted[0].splits) == 3

    def test_reading_new_columns_resets_the_split_pickers(self, dialog, tmp_path):
        self._load(dialog, tmp_path)
        category, amount = dialog.add_split()
        category.set_selected(1)
        amount.set_selected(3)
        dialog.read_columns()
        assert (category.get_selected(), amount.get_selected()) == (0, 0)
        assert dialog.mapping().splits == ()

    def test_preview_lists_rows_without_writing(self, dialog, tmp_path, app):
        self._load(dialog, tmp_path)
        before = len(list(app.db.iter_transactions()))

        preview = dialog.preview()

        assert preview is not None
        assert [row.status for row in preview.rows] == ["new", "new"]
        assert dialog.rows_box.get_first_child() is not None
        assert "New: 2" in dialog.layout_label.get_text()
        assert dialog.import_button.get_sensitive() is True
        assert len(list(app.db.iter_transactions())) == before

    def test_import_is_one_undo_step_and_reimport_adds_nothing(self, dialog, tmp_path, app):
        self._load(dialog, tmp_path)
        before = len(list(app.db.iter_transactions()))

        result = dialog.import_rows()

        assert result is not None and result.transactions_new == 2
        assert len(list(app.db.iter_transactions())) == before + 2
        assert "Imported 2 new" in dialog.status.get_text()
        again = dialog.preview()
        assert again is not None and [row.status for row in again.rows] == [
            "imported",
            "imported",
        ]
        assert app.db.undo() is True
        assert len(list(app.db.iter_transactions())) == before

    def test_category_column_is_suggested_and_shown_in_the_preview(self, dialog, tmp_path, app):
        expense = next(
            item
            for item in app.db.iter_accounts()
            if item.atype.value == "EXPENSE" and not item.placeholder
        )
        full = app.db.full_name(expense)
        self._load(
            dialog,
            tmp_path,
            f"Date,Description,Amount,Category\n2026-09-01,Shop,-4.00,{full}\n"
            "2026-09-02,Other,-1.00,Nowhere\n",
        )

        assert dialog.mapping().category == "Category"
        preview = dialog.preview()

        assert preview is not None
        assert preview.rows[0].category == expense.handle
        assert preview.rows[1].status == "invalid"
        texts = []
        child = dialog.rows_box.get_first_child()
        while child is not None:
            texts.append(child.get_label() if hasattr(child, "get_label") else "")
            child = child.get_next_sibling()
        assert full in texts

    def test_refused_mapping_explains_and_writes_nothing(self, dialog, tmp_path, app):
        self._load(dialog, tmp_path, "Date,Amount\n01/02/2026,-1.00\n")
        before = len(list(app.db.iter_transactions()))

        assert dialog.preview() is None
        assert "day-first or month-first" in dialog.status.get_text()
        assert dialog.import_rows() is None
        assert len(list(app.db.iter_transactions())) == before

        dialog.date_format.set_selected(dialog.DATE_FORMATS.index("day-first"))
        preview = dialog.preview()
        assert preview is not None and preview.rows[0].when.isoformat() == "2026-02-01"

    def test_possible_transfer_is_linked_only_when_checked(self, dialog, tmp_path, app):
        # Money leaves the first account and arrives in the second a day later.
        assert len(dialog.accounts) >= 2
        self._load(dialog, tmp_path, "Date,Description,Amount\n2026-09-10,Transfer out,-75.00\n")
        dialog.account.set_selected(0)
        assert dialog.import_rows() is not None
        self._load(dialog, tmp_path, "Date,Description,Amount\n2026-09-11,Transfer in,75.00\n")
        dialog.account.set_selected(1)
        before = len(list(app.db.iter_transactions()))

        preview = dialog.preview()
        assert preview is not None and preview.rows[0].status == "possible_transfer"
        assert "Possible transfer: 1" in dialog.layout_label.get_text()
        dialog.link_transfers.set_active(True)
        result = dialog.import_rows()

        assert result is not None and result.transactions_linked == 1
        assert "1 transfer(s) linked" in dialog.status.get_text()
        assert len(list(app.db.iter_transactions())) == before

    def test_app_action_opens_the_dialog(self, app, window, populated_book):
        from breadsched.gui.dialogs.csv_import_dialog import CsvImportDialog

        app.open_book(populated_book)
        assert app.actions["import-csv"].get_enabled() is True
        opened = app.on_import_csv()
        try:
            assert isinstance(opened, CsvImportDialog)
        finally:
            opened.destroy()


class TestDashboardWidth:
    """Issue #140: a combined group's long note must not widen the window."""

    def test_long_group_and_coverage_notes_do_not_widen_the_dashboard(
        self, app, window, populated_book
    ):
        from breadsched.gen.engine.dashboard import GroupResult
        from breadsched.gen.lib import Money

        app.open_book(populated_book)
        window.show_category("dashboard")
        view = window._views["dashboard"]
        view.redraw()
        _minimum, baseline = view.measure(Gtk.Orientation.HORIZONTAL, -1)[:2]

        combined = "; ".join(
            f"Assets:Investments:Brokerage account {index}: 2026-09-01 · Manual quote"
            for index in range(30)
        )
        view.board.groups.append(
            GroupResult(name="Everything", kind="asset", total=Money(0), note=combined)
        )
        view.board.coverage_notes = (*view.board.coverage_notes, combined)
        view.redraw()
        _minimum, natural = view.measure(Gtk.Orientation.HORIZONTAL, -1)[:2]

        # Before the fix the 30-account note alone asked for ~29,000 pixels.
        assert natural - baseline < 1000
        name = next(
            child
            for child in _descendants(view.section("groups"))
            if isinstance(child, Gtk.Label) and child.get_text().startswith("Everything")
        )
        assert combined in (name.get_tooltip_text() or "")

    def test_inferred_members_are_in_the_tooltip_one_per_line(self, app, window, populated_book):
        """Issue #150: the row names the group; the tooltip lists its accounts."""
        from breadsched.gen.engine.dashboard import GroupResult
        from breadsched.gen.lib import Money

        app.open_book(populated_book)
        window.show_category("dashboard")
        view = window._views["dashboard"]
        members = ("Assets", "  Assets:Checking", "  Assets:Savings: 2026-09-01 · Manual")
        view.board.groups.append(
            GroupResult(
                name="Everything",
                path="Everything",
                kind="asset",
                total=Money(0),
                members=members,
            )
        )
        view.redraw()
        name = next(
            child
            for child in _descendants(view.section("groups"))
            if isinstance(child, Gtk.Label) and child.get_text().startswith("Everything")
        )
        assert name.get_text() == "Everything"
        assert name.get_tooltip_text().split("\n") == ["Everything", *members]


def _children(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        child = child.get_next_sibling()


class TestRulesDialog:
    """Add, reorder, and delete rules and accept their proposals in GTK."""

    @pytest.fixture
    def dialog(self, app, window, populated_book, tmp_path):
        from breadsched.gen.lib.account import AccountClass
        from breadsched.gen.services.csv_import import CsvImportRequest, CsvMapping, import_csv
        from breadsched.gui.dialogs.rules_dialog import RulesDialog

        app.open_book(populated_book)
        bank = next(
            account
            for account in app.db.iter_accounts()
            if not account.placeholder and account.account_class is AccountClass.ASSET
        )
        path = tmp_path / "statement.csv"
        path.write_text(
            "Date,Description,Amount\n2026-09-01,CORNER GROCER #1,-42.10\n"
            "2026-09-02,City Power,-60.00\n",
            encoding="utf-8",
        )
        mapping = CsvMapping(date="Date", description="Description", amount="Amount")
        assert import_csv(app.db, CsvImportRequest(str(path), bank.handle, mapping)).ok
        dialog = RulesDialog(window, app.db)
        yield dialog
        dialog.destroy()

    def _add(self, dialog, description, category=0):
        dialog.description_entry.set_text(description)
        dialog.category_picker.set_selected(category)
        return dialog.add_rule()

    def test_add_rule_then_accept_selected(self, dialog, app):
        rule = self._add(dialog, "city power")
        assert rule is not None and rule.category == dialog.categories[0].handle
        [handle] = list(dialog.proposal_checks)
        assert app.db.get_transaction(handle).description == "City Power"

        result = dialog.accept_selected()

        assert result is not None and result.assigned == 1
        stored = app.db.get_transaction(handle)
        assert rule.category in {split.account for split in stored.splits}
        assert dialog.proposal_checks == {}
        assert "Categorized 1 transaction(s)" in dialog.status.get_text()

    def test_reorder_changes_the_deciding_rule_and_delete_works(self, dialog, app):
        from breadsched.gen.services.categorization import list_rules

        assert len(dialog.categories) >= 2
        first = self._add(dialog, "city power", 0)
        second = self._add(dialog, "city power 2", 1)
        assert second is None  # same key as the first rule: a duplicate match
        assert "already matches" in dialog.status.get_text()
        second = self._add(dialog, "corner grocer", 1)
        assert [rule.handle for rule in list_rules(app.db)] == [first.handle, second.handle]

        assert dialog.move(second.handle, 1)
        assert [rule.handle for rule in list_rules(app.db)] == [second.handle, first.handle]
        assert dialog.delete(first.handle)
        assert [rule.handle for rule in list_rules(app.db)] == [second.handle]
        assert "Edit → Undo restores it" in dialog.status.get_text()

    def test_refused_rule_explains_and_writes_nothing(self, dialog, app):
        from breadsched.gen.services.categorization import list_rules

        assert self._add(dialog, "#1234") is None
        assert "at least one word without digits" in dialog.status.get_text()
        assert list_rules(app.db) == []

    def test_app_action_opens_the_dialog(self, app, window, populated_book):
        from breadsched.gui.dialogs.rules_dialog import RulesDialog

        assert app.actions["rules"].get_enabled() is False
        app.open_book(populated_book)
        assert app.actions["rules"].get_enabled() is True
        opened = app.on_rules()
        try:
            assert isinstance(opened, RulesDialog)
        finally:
            opened.destroy()


class TestPayrollDialog:
    """Paycheck breakdown, pay change, and templates through the shared service."""

    @pytest.fixture
    def dialog(self, app, window, tmp_path):
        from datetime import date
        from decimal import Decimal

        from breadsched.gen.engine.payroll import PayrollLine, PayrollTemplate
        from breadsched.gen.lib import Account, AccountType, Money
        from breadsched.gen.lib.recurrence import PeriodType, Recurrence
        from breadsched.gen.sample_book import create_sample_book
        from breadsched.gen.services.payroll import (
            CreatePaycheck,
            SavePayrollTemplate,
            create_paycheck_schedule,
            save_payroll_template,
        )
        from breadsched.gui.dialogs.payroll_dialog import PayrollDialog

        path = tmp_path / "payroll.breadsched"
        create_sample_book(path, as_of=date(2026, 9, 1))
        app.open_book(str(path))
        db = app.db
        expenses = db.get_account_by_name("Expenses")
        tax = Account(name="Federal Tax", atype=AccountType.EXPENSE, parent=expenses.handle)
        with db.transaction("Tax") as txn:
            db.add_account(tax, txn)
        template = PayrollTemplate(
            "Job",
            db.get_account_by_name("Income:Wages").handle,
            db.get_account_by_name("Assets:Checking").handle,
            Money("4000.00"),
            (PayrollLine(tax.handle, percent=Decimal("15")),),
        )
        assert save_payroll_template(db, SavePayrollTemplate(template)).ok
        start = date.today()
        saved = create_paycheck_schedule(
            db,
            CreatePaycheck("Job", "Job pay", Recurrence(PeriodType.WEEK, interval=2, start=start)),
        )
        assert saved.ok
        dialog = PayrollDialog(window, db, saved.value.handle)
        dialog.tax = tax.handle
        dialog.handle = saved.value.handle
        yield dialog
        dialog.destroy()

    def test_pay_change_choices_show_whole(self, dialog):
        # #327: "Scale with gross" showed as "Sc…oss" and its list wrapped "Keep".
        dialog.notebook.set_current_page(1)
        dialog.present()
        assert _spin(dialog.get_mapped)
        _spin(lambda: False, 0.2)
        _assert_choices_whole(dialog.notebook.get_nth_page(1))

    def test_breakdown_and_pay_change(self, dialog, app):
        from datetime import date, timedelta

        from breadsched.gen.engine.payroll import paycheck_breakdown

        assert dialog.selected_paycheck().schedule == dialog.handle
        assert "take-home 3,400.00 (85.0% of gross)" in dialog.summary.get_text()
        later = date.today() + timedelta(days=28)
        dialog.change_start_entry.set_text(later.isoformat())
        dialog.change_gross_entry.set_text("4400")

        plan = dialog.preview_change()
        assert plan is not None
        assert {line.account: line.after for line in plan.lines}[dialog.tax].format() == "660.00"
        assert "Nothing is saved" in dialog.status.get_text()
        assert app.db.get_scheduled(dialog.handle).versions == []

        dialog.set_line_change(dialog.tax, "set", "700")
        assert dialog.save_change() is not None
        stored = paycheck_breakdown(app.db, app.db.get_scheduled(dialog.handle), later)
        assert (stored.gross.format(), stored.net.format()) == ("4,400.00", "3,700.00")
        assert "Edit → Undo reverses it" in dialog.status.get_text()

    def test_refused_pay_change_explains_and_writes_nothing(self, dialog, app):
        before = app.db.get_scheduled(dialog.handle).serialize()
        dialog.change_start_entry.set_text("2000-01-01")
        assert dialog.save_change() is None
        assert "cannot start before" in dialog.status.get_text()
        assert app.db.get_scheduled(dialog.handle).serialize() == before

    def test_templates_fill_save_create_and_delete(self, dialog, app):
        from breadsched.gen.services.payroll import list_payroll_templates

        filled = dialog.fill_from_paycheck()
        assert filled is not None and filled.lines[0].percent is not None
        dialog.template_name_entry.set_text("Copy")
        dialog.add_template_line(dialog.tax, "15%")
        assert dialog.save_template() is None  # one account on two lines
        assert "only one payroll line" in dialog.status.get_text()
        dialog._remove_template_line(dialog.template_rows[-1])
        saved = dialog.save_template()
        assert saved is not None and saved.name == "Copy"
        assert [item.name for item in list_payroll_templates(app.db)] == ["Copy", "Job"]

        dialog.new_name_entry.set_text("Copy pay")
        dialog.new_period_picker.set_selected(2)
        dialog.new_gross_entry.set_text("5000")
        handle = dialog.create_paycheck()
        assert handle is not None
        created = app.db.get_scheduled(handle)
        assert created.recurrence.second_day_of_month == -1
        assert dialog.selected_paycheck().schedule == handle
        assert dialog.selected_paycheck().gross.format() == "5,000.00"

        dialog.select_template("Copy")
        assert dialog.delete_template() is not None
        assert [item.name for item in list_payroll_templates(app.db)] == ["Job"]

    def test_scheduled_view_action_opens_payroll(self, app, window, dialog):
        from breadsched.gui.dialogs.payroll_dialog import PayrollDialog

        window.show_category("scheduled")
        opened = window._views["scheduled"]._on_payroll_clicked()
        try:
            assert isinstance(opened, PayrollDialog)
        finally:
            opened.destroy()


class TestEditorAutocomplete:
    """A new transaction's untouched splits are proposed from the latest match."""

    def _grocer(self, app, amount="42.10"):
        from breadsched.gen.lib import Transaction

        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        other = next(
            account.handle
            for account in app.db.iter_accounts()
            if not account.is_root
            and not account.placeholder
            and not account.hidden
            and account.handle != checking
        )
        transaction = Transaction.simple(
            date(2026, 9, 1), "Corner Grocer #12", other, checking, amount
        )
        transaction.splits[0].memo = "weekly"
        with app.db.transaction("Grocer") as txn:
            app.db.add_transaction(transaction, txn)
        return checking, transaction

    def test_leaving_the_description_fills_every_split(self, app, window, populated_book):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        checking, source = self._grocer(app)
        before = len(list(app.db.iter_transactions()))
        dialog = TransactionDialog(window, app.db, default_account=checking)
        editor = dialog.editor
        editor.description_entry.set_text("CORNER GROCER #99")

        suggestion = editor.propose_from_entry()

        assert suggestion is not None and suggestion.source == source.handle
        assert editor.split_values() == [(s.account, s.value, s.memo) for s in source.splits]
        assert "Proposed from 2026-09-01" in editor.proposal_note.get_text()
        assert editor.proposal_note.get_visible() is True
        assert dialog.save_button.get_sensitive() is True
        assert len(list(app.db.iter_transactions())) == before

    def test_typed_splits_are_never_overwritten(self, app, window, populated_book):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        checking, _source = self._grocer(app)
        dialog = TransactionDialog(window, app.db, default_account=checking)
        editor = dialog.editor
        editor.type_line(0, increase="7.00")
        editor.description_entry.set_text("Corner Grocer")

        assert editor.propose_from_entry() is None
        assert editor.sheet.lines[0].increase == "7.00"
        assert editor.proposal_note.get_visible() is False

        memo_only = TransactionDialog(window, app.db, default_account=checking).editor
        memo_only.type_line(1, memo="typed")
        memo_only.description_entry.set_text("Corner Grocer")
        assert memo_only.propose_from_entry() is None

    def test_an_existing_transaction_is_never_rewritten(self, app, window, populated_book):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        checking, _source = self._grocer(app, "42.10")
        _checking, older = self._grocer(app, "5.00")
        editor = TransactionDialog(window, app.db, transaction=older).editor
        values = editor.split_values()

        assert editor.propose_from_entry() is None
        assert editor.split_values() == values

    def test_no_match_leaves_the_form_alone(self, app, window, populated_book):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        editor = TransactionDialog(window, app.db).editor
        values = editor.split_values()
        editor.description_entry.set_text("Something never entered before")

        assert editor.propose_from_entry() is None
        assert editor.split_values() == values == []


class TestChromeCleanup:
    """Issue: sidebar/toolbar overlap, cramped panel, no color, numbers at the edge.

    Category navigation lives in exactly one place (the sidebar); the toolbar
    keeps only actions that are not also categories. Reclaiming that duplication
    lets the sidebar start narrower, freeing width for the views. Numeric values
    keep clear of the pane edge, and ColumnView-based tables can be told apart at
    rest, not only on hover.
    """

    def test_every_view_has_one_icon_and_one_menu_item_with_distinct_icons(self, app, window):
        from breadsched.gui.viewmanager import CATEGORIES

        icons = [icon for _key, _label, icon in CATEGORIES]
        assert len(set(icons)) == len(icons)
        for key, button in window.view_buttons.items():
            assert button.get_action_name() == "win.show-category"
            assert button.get_action_target_value().get_string() == key
        menu = app.get_menubar()
        targets = []

        def walk(model):
            for index in range(model.get_n_items()):
                action = model.get_item_attribute_value(index, "action", None)
                target = model.get_item_attribute_value(index, "target", None)
                if action is not None and action.get_string() == "win.show-category":
                    targets.append(target.get_string())
                for link in ("submenu", "section"):
                    child = model.get_item_link(index, link)
                    if child is not None:
                        walk(child)

        walk(menu)
        assert targets == [key for key, _label, _icon in CATEGORIES]

    def test_data_tables_carry_the_shared_zebra_striping_class(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("register")
        window.show_category("dashboard")
        window.show_category("scheduled")
        window.show_category("fsa-dashboard")
        window.show_category("accounts")
        # The register draws its own banded ledger grid instead.
        assert window._views["register"].grid.area.has_css_class("register-grid")
        assert window._views["dashboard"].table("dashboard").has_css_class("data-table")
        assert window._views["dashboard"].table("dashboard-income").has_css_class("data-table")
        assert window._views["scheduled"].definitions_view.has_css_class("data-table")
        assert window._views["scheduled"].estimates_view.has_css_class("data-table")
        assert window._views["scheduled"].upcoming_view.has_css_class("data-table")
        assert window._views["fsa-dashboard"].claim_view.has_css_class("data-table")
        assert window._views["accounts"].column_view.has_css_class("data-table")

    def test_the_stylesheet_gives_numeric_values_and_tables_visual_distinction(self):
        from breadsched.gui.app import STYLE_RESOURCE

        stylesheet = STYLE_RESOURCE.read_text(encoding="utf-8")
        assert "padding-right" in stylesheet
        assert "data-table" in stylesheet and "nth-child" in stylesheet

    def test_the_row_under_the_pointer_differs_from_the_banding(self, window):
        """The theme's hover grey is as faint as the bands, so a hovered banded row
        looked like every other band: the row under the pointer has its own tint,
        after the banding so it wins, in a color the theme defines (an undefined
        one silently drops the rule and erases the band instead)."""
        import re

        from breadsched.gui.app import STYLE_RESOURCE

        stylesheet = STYLE_RESOURCE.read_text(encoding="utf-8")
        band = stylesheet.index(".data-table row:nth-child(even):not(:selected)")
        hover = re.search(
            r"\.data-table row:hover:not\(:selected\)\s*\{\s*background:\s*"
            r"alpha\(@(\w+),\s*([\d.]+)\)",
            stylesheet,
        )
        assert hover is not None and hover.start() > band
        name, strength = hover.group(1), float(hover.group(2))
        assert strength > 0.04  # stronger than the bands' 0.04
        # A color the theme lacks resolves as no color at all (GTK draws it white),
        # so the name must resolve differently from a name nothing defines.
        provider = Gtk.CssProvider()
        provider.load_from_string(
            f".hover-probe {{ color: @{name}; }} .undefined-probe {{ color: @no_such_color; }}"
        )
        Gtk.StyleContext.add_provider_for_display(
            window.get_display(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )
        try:
            probe, undefined = Gtk.Label(label="x"), Gtk.Label(label="x")
            probe.add_css_class("hover-probe")
            undefined.add_css_class("undefined-probe")
            box = Gtk.Box()
            box.append(probe)
            box.append(undefined)
            window.set_child(box)
            window.present()
            _spin(lambda: probe.get_mapped(), 2)
            assert probe.get_color().to_string() != undefined.get_color().to_string(), name
        finally:
            Gtk.StyleContext.remove_provider_for_display(window.get_display(), provider)

    def test_plan_grid_numbers_carry_the_numeric_class(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("plan")
        view = window._views["plan"]
        child = view.grid.get_first_child()
        found_numeric = False
        while child is not None:
            if child.has_css_class("numeric"):
                found_numeric = True
                break
            child = child.get_next_sibling()
        assert found_numeric

    def test_the_register_add_button_is_distinguished_from_the_blank_row(
        self, app, window, populated_book
    ):
        """The dialog is for extra splits, notes, or a claim; the blank transaction at
        the end of the grid takes an ordinary entry directly, with no dialog."""
        app.open_book(populated_book)
        window.show_category("register")
        view = window._views["register"]
        assert view.sheet.rows[-1].kind == "blank"
        tooltips = [
            widget.get_tooltip_text() for widget in _descendants(view) if widget.get_tooltip_text()
        ]
        assert any("full editor" in text for text in tooltips)


def _texts(widget) -> str:
    """Every label's text under ``widget``, one per line."""
    from breadsched.gui.gi_setup import Gtk

    return "\n".join(
        child.get_text() for child in _descendants(widget) if isinstance(child, Gtk.Label)
    )


def _descendants(widget):
    for child in _children(widget):
        yield child
        yield from _descendants(child)


class TestTableSections:
    """#152/#153: each table owns its column chooser; Dashboard sections are sized."""

    # The register draws its own grid, with no column chooser.
    VIEWS = ("dashboard", "accounts", "scheduled", "fsa-dashboard")

    def test_every_chooser_sits_with_its_own_table(self, app, window, populated_book):
        app.open_book(populated_book)
        for key in self.VIEWS:
            window.show_category(key)
            view = window._views[key]
            toolbar = view.get_first_child()
            choosers = [
                widget
                for widget in _descendants(view)
                if isinstance(widget, Gtk.MenuButton) and hasattr(widget, "column_view")
            ]
            assert choosers, key
            tooltips = [chooser.get_tooltip_text() for chooser in choosers]
            assert len(set(tooltips)) == len(tooltips), key
            for chooser in choosers:
                assert chooser not in set(_descendants(toolbar)), key
                assert chooser.get_tooltip_text().startswith("Choose "), key
                section = chooser.get_parent().get_parent()
                assert chooser.column_view in set(_descendants(section)), key

    def test_dashboard_sections_are_separate_and_not_stretched(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("dashboard")
        view = window._views["dashboard"]
        # Each item is its own tile on the Dashboard's grid: groups and bills side by
        # side at their own sizes, income below, none of them stretched over another.
        _column, row, *size = view.placement("groups")
        assert size == [2, 3]
        assert view.placement("bills") == (2, row, 2, 3)
        assert view.placement("income")[1] == row + 3
        bills = view.section("bills").table_sections["dashboard"]
        income = view.section("income").table_sections["dashboard-income"]
        assert bills.heading.get_text().startswith("Pending bills (")
        assert income.heading.get_text().startswith("Expected income (")
        assert view.table("dashboard") in set(_descendants(view.section("bills")))
        assert view.table("dashboard-income") in set(_descendants(view.section("income")))


class TestTablesShrink:
    """#154: tables keep every column on screen as the window narrows."""

    def test_tables_shrink_instead_of_scrolling_sideways(self, app, window, populated_book):
        app.open_book(populated_book)
        tables = []
        for key in ("dashboard", "accounts", "scheduled", "fsa-dashboard"):
            window.show_category(key)
            view = window._views[key]
            tables.extend(
                widget for widget in _descendants(view) if isinstance(widget, Gtk.ColumnView)
            )
        assert len(tables) >= 5
        for table in tables:
            scroller = table.get_parent()
            while not isinstance(scroller, Gtk.ScrolledWindow):
                scroller = scroller.get_parent()
            assert scroller.get_policy()[0] == Gtk.PolicyType.NEVER

    def test_text_cells_ellipsize_and_amount_cells_stay_whole(self):
        from breadsched.gui.gi_setup import Pango
        from breadsched.gui.views._base import column

        for numeric, expected in (
            (False, Pango.EllipsizeMode.END),
            (True, Pango.EllipsizeMode.NONE),
        ):
            factory = column("Heading", lambda row: row, numeric=numeric).get_factory()
            item = Gtk.ListItem()
            factory.emit("setup", item)
            assert item.get_child().get_ellipsize() == expected

    def test_register_minimum_width_is_below_its_natural_width(self, app, window, populated_book):
        app.open_book(populated_book)
        handle = app.db.get_account_by_name("Assets:Checking Account").handle
        window.open_register(handle)
        grid = window._views["register"].grid
        minimum = grid.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        # The grid narrows with the window: amounts keep their width, text ellipsizes.
        assert minimum < 400


class TestViewActions:
    """#156: view commands live in menus and toolbar icons, not stray buttons.

    One rule places every command (the GnuCash and Gramps arrangement): the menus
    list them all, the toolbar shows the current view's (those on the selected row
    first), a row's right-click menu lists the commands on it, and buttons in a view
    only change what it shows.
    """

    def _labels(self, view):
        return [
            widget.get_label()
            for widget in _descendants(view)
            if isinstance(widget, Gtk.Button) and widget.get_label() and widget.get_visible()
        ]

    def _tools(self, window):
        return [
            button.get_action_name()
            for button in _descendants(window.view_tools)
            if isinstance(button, Gtk.Button)
        ]

    def test_accounts_and_fsa_have_no_stray_action_buttons(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("accounts")
        assert self._labels(window._views["accounts"]) == []
        window.show_category("fsa-dashboard")
        # Link Lines and Edit Claims are toolbar icons, not a button per claim.
        assert self._labels(window._views["fsa-dashboard"]) == []

    def test_view_icons_follow_the_current_view(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("fsa-dashboard")
        assert self._tools(window) == [
            "win.fsa-dashboard-edit-claims",
            "win.fsa-dashboard-link-proposals",
        ]
        # The register's icons are test_view_commands_are_toolbar_icons_not_buttons'.
        window.show_category("dashboard")
        assert self._tools(window) == [
            "win.dashboard-arrange",
            "win.dashboard-net-worth-history",
        ]

    @pytest.mark.parametrize(
        ("key", "icons", "buttons"),
        (
            (
                "scheduled",
                [
                    "win.scheduled-new-scheduled",
                    "win.scheduled-edit",
                    "win.scheduled-delete",
                    "win.scheduled-duplicate",
                    "win.scheduled-enter-next",
                    "win.scheduled-skip-next",
                    "win.scheduled-match",
                    "app.post-scheduled",
                    "win.scheduled-suggest",
                    "win.scheduled-new-loan",
                    "win.scheduled-payroll",
                ],
                [],
            ),
            (
                "plan",
                [
                    "win.plan-new-scenario",
                    "win.plan-manage-scenarios",
                    "win.plan-add-estimate",
                    "win.plan-alter-baseline",
                    "win.plan-suppress-baseline",
                    "win.plan-resolve-actuals",
                    "win.plan-explore-expenses",
                ],
                ["Apply"],
            ),
            (
                "projection",
                [
                    "win.projection-explain-month",
                    "win.projection-compare",
                    "win.projection-save-scenario",
                    "win.projection-new-scenario",
                    "win.projection-manage-scenarios",
                    "win.projection-add-estimate",
                    "win.projection-alter-baseline",
                    "win.projection-suppress-baseline",
                    "win.projection-export",
                    "win.projection-open-tab",
                ],
                ["Apply"],
            ),
            (
                "resolution",
                [
                    "win.resolution-match",
                    "win.resolution-reject",
                    "win.resolution-skip",
                    "win.resolution-match-split",
                    "win.resolution-attach-fsa",
                    "win.resolution-unexpected",
                ],
                [],
            ),
            # The register's own buttons act on the transaction being typed, as the
            # Projection's Apply acts on the assumptions being changed.
            (
                "register",
                [
                    "win.register-edit-transaction",
                    "win.register-delete-transaction",
                    "win.register-make-scheduled",
                    "win.register-match-to-plan",
                    "win.register-jump",
                    "win.register-blank-transaction",
                    "win.register-reconcile",
                    "win.register-new-tab",
                ],
                ["Split", "Enter", "Cancel"],
            ),
        ),
    )
    def test_view_commands_are_toolbar_icons_not_buttons(
        self, app, window, populated_book, key, icons, buttons
    ):
        """The toolbar holds a view's commands; its buttons only change what it shows."""
        app.open_book(populated_book)
        window.show_category(key)
        assert self._tools(window) == icons
        assert self._labels(window._views[key]) == buttons

    def test_a_register_window_shows_its_commands_as_buttons(self, app, window, populated_book):
        """A register window has no toolbar: its commands are buttons, and its
        right-click menu acts on it through its own window actions."""
        app.open_book(populated_book)
        window.show_category("register")
        main = window._views["register"]
        assert not any(button.get_visible() for button in main.window_buttons)
        own = window.open_register_window(main.account_handle)
        try:
            register = own.get_child()
            assert all(button.get_visible() for button in register.window_buttons)
            assert "Reconcile…" in self._labels(register)
            group = register.own_actions
            assert group.lookup_action("register-edit-transaction") is not None
            # Delete is greyed out on the blank transaction, as in the main window.
            _spin(lambda: register.sheet is not None)
            assert register.cursor_transaction() is None
            assert not group.lookup_action("register-delete-transaction").get_enabled()
        finally:
            own.destroy()

    def test_every_view_action_is_in_a_menu_and_registered(self, app, window):
        from breadsched.gui.viewmanager import VIEW_ACTIONS, view_action_name

        # A report is listed on the Reports menu by its key (app.open-report), which
        # opens the same report its view's action does; every other command by name,
        # a command that works anywhere by its application action. A command on a
        # row is listed while its view is shown, so each view is shown in turn.
        expected = {
            item.app_action or f"win.{view_action_name(key, item)}"
            for key, actions in VIEW_ACTIONS.items()
            for item in actions
            if not item.report
        }
        found = set()

        def walk(model):
            for index in range(model.get_n_items()):
                action = model.get_item_attribute_value(index, "action", None)
                if action is not None:
                    found.add(action.get_string())
                for link in ("submenu", "section"):
                    child = model.get_item_link(index, link)
                    if child is not None:
                        walk(child)

        for key in VIEW_ACTIONS:
            app.show_view_actions(key)
            walk(app.get_menubar())
        assert expected <= found
        for name in expected:
            if name.startswith("win."):
                assert window.lookup_action(name[4:]) is not None
        for key, actions in VIEW_ACTIONS.items():
            for item in actions:
                if item.report:
                    assert window.lookup_action(view_action_name(key, item)) is not None

    def test_row_commands_are_listed_only_under_their_own_view(self, app):
        """Edit or Delete acts on a row you can see: never under Other Views."""
        from breadsched.gui.viewmanager import VIEW_ACTIONS, view_action_name

        def items(model, inside=False):
            for index in range(model.get_n_items()):
                label = model.get_item_attribute_value(index, "label", None)
                action = model.get_item_attribute_value(index, "action", None)
                if action is not None:
                    yield action.get_string(), inside
                for link in ("submenu", "section"):
                    child = model.get_item_link(index, link)
                    if child is not None:
                        others = inside or (label is not None and "Other" in label.get_string())
                        yield from items(child, others)

        app.show_view_actions("scheduled")
        listed = list(items(app.actions_menu.menu))
        rows = {
            f"win.{view_action_name(key, item)}"
            for key, actions in VIEW_ACTIONS.items()
            for item in actions
            if item.row
        }
        assert ("win.scheduled-edit", False) in listed
        assert not [name for name, other in listed if other and name in rows]
        # Review Due is Scheduled's own toolbar icon and is listed once.
        assert [name for name, _other in listed].count("app.post-scheduled") == 1
        app.show_view_actions("accounts")
        names = [name for name, _other in items(app.actions_menu.menu)]
        assert "win.scheduled-edit" not in names
        assert names.count("app.post-scheduled") == 1

    def test_view_actions_are_disabled_without_a_book(self, window):
        assert window.lookup_action("accounts-new-account").get_enabled() is False

    def test_hide_empty_toggle_filters_accounts(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        window.lookup_action("accounts-hide-empty").activate(None)
        assert window.lookup_action("accounts-hide-empty").get_state().get_boolean()
        assert view._show_zero is False
        window.lookup_action("accounts-hide-empty").activate(None)
        assert view._show_zero is True

    def test_edit_claims_opens_the_claims_window_with_no_claim_selected(
        self, app, window, populated_book, monkeypatch
    ):
        """Edit FSA Claim and Manage FSA Claims did the same thing: one command now
        opens the selected claim, or the claims window as it is when none is."""
        app.open_book(populated_book)
        window.show_category("fsa-dashboard")
        opened = []
        monkeypatch.setattr(
            window._views["fsa-dashboard"], "_open_claim", lambda *a: opened.append(a)
        )
        action = window.lookup_action("fsa-dashboard-edit-claims")
        assert action.get_enabled()  # nothing selected, and still available
        action.activate(None)
        assert opened == [(None,)]
        assert window.lookup_action("fsa-dashboard-manage-claims") is None
        assert window.lookup_action("fsa-dashboard-edit-claim") is None


class TestRowCommands:
    """A view's commands on its selected row: greyed out without one, in the row's
    right-click menu, and acting on that row."""

    def _select_account(self, view, name):
        selection = view.column_view.get_model()
        for index in range(selection.get_n_items()):
            if unwrap(selection.get_item(index)).name == name:
                selection.set_selected(index)
                return unwrap(selection.get_item(index))
        raise AssertionError(name)

    def test_account_commands_act_on_the_selected_account(
        self, app, window, populated_book, monkeypatch
    ):
        from breadsched.gui.views import accounts as accounts_view

        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        _spin(lambda: bool(view._lines))
        assert isinstance(view.column_view.row_menu, Gtk.PopoverMenu)
        rent = self._select_account(view, "Rent")
        for name in ("open-register", "edit-account", "delete-account"):
            assert window.lookup_action(f"accounts-{name}").get_enabled(), name
        # Edit Account edits the selected account.
        edited = []
        monkeypatch.setattr(view, "edit_account", edited.append)
        window.lookup_action("accounts-edit-account").activate(None)
        assert [account.handle for account in edited] == [rent.handle]
        # A redrawn chart keeps the account selected (an edit redraws it).
        view.refresh()
        _spin(lambda: view.selected_account() is not None)
        assert view.selected_account().handle == rent.handle
        # Open Register opens its register, as double-clicking does.
        window.lookup_action("accounts-open-register").activate(None)
        assert window.current_category == "register"
        assert window._views["register"].account_handle == rent.handle
        # Delete Account asks first, and the book refuses an account in use.
        window.show_category("accounts")
        asked, reported = [], []
        monkeypatch.setattr(
            accounts_view,
            "confirm_delete",
            lambda widget, what, on_confirm, detail="": asked.append((what, on_confirm)),
        )
        monkeypatch.setattr(window, "_report_error", reported.append)
        self._select_account(view, "Rent")
        window.lookup_action("accounts-delete-account").activate(None)
        [(what, delete)] = asked
        assert what == "the account Expenses:Rent"
        delete()
        assert reported and app.db.get_account(rent.handle) is not None
        # An account nothing uses is deleted.
        spare = Account(name="Spare", atype=AccountType.EXPENSE, parent=rent.parent)
        with app.db.transaction("Spare") as txn:
            app.db.add_account(spare, txn)
        # The test window is never on screen, so the chart is drawn again here.
        view.refresh()
        self._select_account(view, "Spare")
        asked.clear()
        window.lookup_action("accounts-delete-account").activate(None)
        asked[0][1]()
        assert app.db.get_account(spare.handle) is None

    def test_register_commands_act_on_the_cursor_transaction(
        self, app, window, populated_book, monkeypatch
    ):
        from breadsched.gui.views import register as register_view

        view = _grid_register(app, window, populated_book)
        sheet, grid = view.sheet, view.grid
        assert isinstance(grid.row_menu, Gtk.PopoverMenu)
        # On the blank transaction there is nothing to delete; the rest stay usable.
        sheet.to_blank()
        grid.sync(focus=False)
        assert not window.lookup_action("register-delete-transaction").get_enabled()
        for name in ("edit-transaction", "make-scheduled", "match-to-plan", "split"):
            assert window.lookup_action(f"register-{name}").get_enabled(), name
        # A right-click on a row moves the cursor there, changing nothing in it.
        grid.adjustment.set_value(0)
        y = grid.row_height * 1.5
        assert grid.point_at(5, y)
        transaction = view.cursor_transaction()
        assert transaction is not None
        assert window.lookup_action("register-delete-transaction").get_enabled()
        # Delete asks first, then deletes the transaction under the cursor.
        asked = []
        monkeypatch.setattr(
            register_view,
            "confirm_delete",
            lambda widget, what, on_confirm, detail="": asked.append((what, on_confirm)),
        )
        window.lookup_action("register-delete-transaction").activate(None)
        [(what, delete)] = asked
        assert what == f"the transaction {transaction.description}"
        assert app.db.get_transaction(transaction.handle) is not None
        delete()
        assert app.db.get_transaction(transaction.handle) is None
        assert "Ctrl+Z restores it" in view.entry_status.get_text()

    def test_scheduled_enter_next_and_skip_next_are_window_actions(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        window.show_category("scheduled")
        view = window._views["scheduled"]
        assert all(isinstance(table.row_menu, Gtk.PopoverMenu) for table in view._tables())
        schedule = view._selected_schedule()
        assert schedule is not None
        before = app.db.get_scheduled(schedule.handle).skipped
        window.lookup_action("scheduled-skip-next").activate(None)
        after = app.db.get_scheduled(schedule.handle).skipped
        assert len(after) == len(before) + 1
        # The schedule skipped stays selected.
        assert view._selected_schedule().handle == schedule.handle

    def test_a_right_click_finds_its_row_after_rows_open_above_it(self, app, window, tmp_path):
        """A row moved by others opening above it is not drawn again, so the row a
        cell shows is found by its item, never by a position noted when drawn."""
        from breadsched.gen.sample_book import create_sample_book
        from breadsched.gui.views._base import mark_row, row_position

        path = tmp_path / "sample.breadsched"
        create_sample_book(path, as_of=date.today())
        app.open_book(str(path))
        window.show_category("scheduled")
        view = window._views["scheduled"]
        selection = view.definitions_view.get_model()
        tops = [i for i in range(selection.get_n_items()) if selection.get_item(i).get_depth() == 0]
        assert len(tops) >= 2
        first, last = selection.get_item(tops[0]), selection.get_item(tops[-1])
        cell = Gtk.Label()

        class Cell:  # what a column's factory hands its bind handler
            def get_child(self):
                return cell

            def get_item(self):
                return last

        mark_row(Cell())
        before = row_position(cell, selection)
        assert unwrap(selection.get_item(before)) is unwrap(last)
        first.set_expanded(not first.get_expanded())  # its splits open or close
        after = row_position(cell, selection)
        assert after != before
        assert unwrap(selection.get_item(after)) is unwrap(last)
        assert row_position(Gtk.Label(), selection) is None

    def test_a_row_menu_belongs_to_its_view_not_its_table(self):
        """A list box going spins forever on a popover that is not one of its rows
        (other tables leave it behind), so the view holds the menu: a box lets go
        of every child as it goes."""
        from breadsched.gui.views._base import attach_row_menu

        owner = Gtk.Box()
        owner.KEY = "accounts"
        table = Gtk.ListBox()
        owner.append(table)
        menu = attach_row_menu(owner, table)
        assert menu.get_parent() is owner and table.row_menu is menu
        owner.remove(table)
        table.run_dispose()  # what the last reference going does; returns
        owner.run_dispose()
        assert menu.get_parent() is None

    def test_a_point_moves_between_widgets_on_any_gtk(self):
        """compute_point is GTK 4.12 and later; before it, translate_coordinates."""
        from breadsched.gui.widgets.points import point_in

        class OldWidget:
            def translate_coordinates(self, target, x, y):
                return True, x + 1, y + 2

        assert point_in(OldWidget(), None, 3, 4) == (4, 6)
        box, label = Gtk.Box(), Gtk.Label(label="row")
        box.append(label)
        assert point_in(label, box, 5, 6) == (5, 6)
        assert point_in(label, Gtk.Label(), 5, 6) is None

    def test_switching_register_tabs_applies_each_registers_own_states(
        self, app, window, populated_book
    ):
        """The toolbar's register icons are one set of window actions; each tab's
        cursor decides them while that tab is shown."""
        view = _grid_register(app, window, populated_book)
        view.grid.adjustment.set_value(0)
        assert view.grid.point_at(5, view.grid.row_height * 1.5)
        assert window.lookup_action("register-delete-transaction").get_enabled()
        other = window.open_register_tab()
        _spin(lambda: other.sheet is not None)
        other.sheet.to_blank()
        other.grid.sync(focus=False)
        assert not window.lookup_action("register-delete-transaction").get_enabled()
        window._on_tab_clicked(next(tab for tab in window._tabs if tab.view is view))
        assert window.lookup_action("register-delete-transaction").get_enabled()


class TestFsaClaimsWindow:
    """#366: claims are easy to start, find, link, and reach from any view."""

    def _book(self, app, populated_book):
        from breadsched.gen.lib import FsaFundingYear
        from breadsched.gen.lib.account import AccountClass

        app.open_book(populated_book)
        db = app.db
        today = date.today()
        start = today.replace(month=1, day=1)
        assets = next(a for a in db.iter_accounts() if a.name == "Assets")
        checking = next(a for a in db.iter_accounts() if a.atype is AccountType.BANK)
        expense = next(a for a in db.iter_accounts() if a.account_class is AccountClass.EXPENSE)
        fsa = Account(name="Health FSA", atype=AccountType.FSA, parent=assets.handle)
        fsa.fsa.years = [
            FsaFundingYear(start, start.replace(month=12, day=31), Money("1000"), None)
        ]
        made = {
            "card": Transaction.simple(
                start, "Clinic on FSA card", expense.handle, fsa.handle, "80"
            ),
            "bank": Transaction.simple(
                start + timedelta(days=2), "Pharmacy", expense.handle, checking.handle, "25"
            ),
            "far": Transaction.simple(
                start + timedelta(days=200), "Optician", expense.handle, checking.handle, "300"
            ),
        }
        with db.transaction("FSA") as txn:
            db.add_account(fsa, txn)
            for transaction in made.values():
                db.add_transaction(transaction, txn)
        return db, fsa, expense, checking, start, made

    def _link(self, transaction, account):
        from breadsched.gen.services import ClaimLinkInput

        split = next(item for item in transaction.splits if item.account == account)
        return ClaimLinkInput(transaction.handle, split.handle)

    def test_new_leaves_no_old_claim_chosen_and_saving_lists_the_claim(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.fsa_claims_dialog import NEW_CLAIM, FsaClaimsDialog

        db, _fsa, expense, _checking, start, made = self._book(app, populated_book)
        dialog = FsaClaimsDialog.present_for(window, db)
        try:
            assert dialog.claim_select.get_selected() == 0
            assert dialog.claim_select.get_model().get_string(0) == NEW_CLAIM
            dialog.service.set_text(start.isoformat())
            dialog.provider.set_text("Clinic")
            dialog.payments.add(self._link(made["bank"], expense.handle))
            dialog._save(None)
            assert dialog.status.get_text() == "Claim saved."
            saved = dialog.current
            # The chooser now shows the saved claim, with where it stands.
            assert dialog.claim_select.get_selected() == 1
            label = dialog.claim_select.get_model().get_string(1)
            assert label.startswith(f"{start} Clinic — ")
            dialog.new_claim()
            assert dialog.claim_select.get_selected() == 0
            assert dialog.current is None and dialog.provider.get_text() == ""
            assert dialog.payments.links() == []
            dialog.claim_select.set_selected(1)
            assert dialog.current.handle == saved.handle
            dialog._delete(None)
            assert dialog.claim_select.get_model().get_n_items() == 1
            assert dialog.claim_select.get_selected() == 0
        finally:
            dialog.destroy()

    def test_double_clicking_a_transaction_adds_or_removes_it(self, app, window, populated_book):
        """A shortcut for each row's Add and Remove: activating a row (a double-click
        or Enter) adds a transaction to add, or removes a linked one; one click does
        nothing."""
        from breadsched.gui.dialogs.fsa_claims_dialog import FsaClaimsDialog

        db, _fsa, expense, _checking, start, made = self._book(app, populated_book)
        dialog = FsaClaimsDialog.present_for(window, db)
        try:
            payments = dialog.payments
            dialog.payments_section.set_expanded(True)
            dialog.service.set_text(start.isoformat())
            payments.range.set_selected(2)  # every date
            assert not payments.candidate_box.get_activate_on_single_click()
            assert not payments.linked_box.get_activate_on_single_click()
            wanted = self._link(made["bank"], expense.handle)
            index = next(
                i
                for i in range(len(payments.visible_candidates()))
                if payments.candidate_box.get_row_at_index(i).get_child().link == wanted
            )
            payments.candidate_box.emit(
                "row-activated", payments.candidate_box.get_row_at_index(index)
            )
            assert payments.links() == [wanted]
            assert dialog.save_button.get_sensitive()
            payments.linked_box.emit("row-activated", payments.linked_box.get_row_at_index(0))
            assert payments.links() == []
        finally:
            dialog.destroy()

    def test_open_shows_a_listed_transaction_in_its_register(self, app, window, populated_book):
        """#506: every transaction the claims window lists, linked or to add, has
        Open, which shows it in its linked leg's register, the window left open
        with its unsaved choices."""
        from breadsched.gui.dialogs.fsa_claims_dialog import FsaClaimsDialog

        db, _fsa, expense, _checking, start, made = self._book(app, populated_book)
        dialog = FsaClaimsDialog.present_for(window, db)

        def opened(box, index):
            row = box.get_row_at_index(index).get_child()
            button = row.get_first_child()
            while button is not None and not (
                isinstance(button, Gtk.Button) and button.get_label() == "Open"
            ):
                button = button.get_next_sibling()
            assert button is not None
            button.emit("clicked")
            return window.shown_register()

        try:
            payments = dialog.payments
            dialog.payments_section.set_expanded(True)
            dialog.service.set_text(start.isoformat())
            payments.range.set_selected(2)  # every date
            wanted = self._link(made["bank"], expense.handle)
            payments.add(wanted)
            register = opened(payments.linked_box, 0)
            assert register is not None and register.account_handle == expense.handle
            assert _spin(
                lambda: (
                    getattr(register.cursor_transaction(), "handle", None) == made["bank"].handle
                )
            )
            far = self._link(made["far"], expense.handle)
            index = next(
                i
                for i in range(len(payments.visible_candidates()))
                if payments.candidate_box.get_row_at_index(i).get_child().link == far
            )
            register = opened(payments.candidate_box, index)
            assert _spin(
                lambda: getattr(register.cursor_transaction(), "handle", None) == made["far"].handle
            )
            # The window stays open, its unsaved link kept.
            assert dialog.get_visible() and payments.links() == [wanted]
        finally:
            dialog.destroy()

    def test_sections_show_only_what_is_linked_until_opened(self, app, window, populated_book):
        """The claims window was cluttered: every section showed its search and
        everything it could add. Each section's arrow is now closed when the window
        opens, showing only what the claim holds; opening it adds the means of
        adding to it."""
        from breadsched.gui.dialogs.fsa_claims_dialog import FsaClaimsDialog

        db, fsa, expense, _checking, start, made = self._book(app, populated_book)
        dialog = FsaClaimsDialog.present_for(window, db)
        try:
            payments, refunds = dialog.payments, dialog.refunds
            for section in (
                dialog.payments_section,
                dialog.refunds_section,
                dialog.allocations_section,
            ):
                assert not section.get_expanded()
            # Closed: no search, no transactions to add from, no Add allocation.
            for links in (payments, refunds):
                assert not links.filters.get_visible()
                assert not links.candidate_scroll.get_visible()
                assert links.empty.get_visible()
            assert not dialog.add_allocation_button.get_visible()
            assert dialog.allocations_empty.get_visible()

            # Opening a section adds its search and the transactions to add from.
            dialog.payments_section.set_expanded(True)
            assert payments.filters.get_visible() and payments.candidate_scroll.get_visible()
            assert not payments.empty.get_visible()
            assert not refunds.filters.get_visible()  # each section on its own
            payments.add(self._link(made["bank"], expense.handle))
            dialog.payments_section.set_expanded(False)
            # What is linked stays shown with the section closed.
            assert payments.linked_box.get_visible() and not payments.empty.get_visible()
            assert not payments.filters.get_visible()

            dialog.allocations_section.set_expanded(True)
            assert dialog.add_allocation_button.get_visible()
            dialog._add_allocation()
            [row] = dialog._allocation_rows
            assert not dialog.allocations_empty.get_visible()
            # An allocation's Reimbursements and Repaid lists have arrows of their own,
            # closed at first.
            assert not row.reimburse.filters.get_visible()
            assert not row.repay.filters.get_visible()
            row.reimburse_section.set_expanded(True)
            assert row.reimburse.filters.get_visible()
            assert not row.repay.filters.get_visible()
            row.repay_section.set_expanded(True)
            assert row.repay.candidate_scroll.get_visible()
            row.set_adding(False)
            assert not row.reimburse.filters.get_visible()
            assert not row.repay.candidate_scroll.get_visible()
            dialog.allocations_section.set_expanded(False)
            # The allocation itself stays; only Add allocation is hidden.
            assert row.get_parent() is not None and row.account.get_visible()
            assert not dialog.add_allocation_button.get_visible()

            # A saved claim opens the same way: closed, its links shown.
            dialog.service.set_text(start.isoformat())
            dialog.provider.set_text("Clinic")
            dialog._save(None)
            assert not dialog.payments_section.get_expanded()
            assert payments.linked_box.get_visible() and not payments.filters.get_visible()
            [row] = dialog._allocation_rows
            assert not row.reimburse.filters.get_visible()
        finally:
            dialog.destroy()

    def test_what_happens_rarely_is_on_the_advanced_tab(self, app, window, populated_book):
        """The claims window was a cluttered mess: the Claim tab now holds what most
        claims need, and EOB changes, a payer, provider refunds, repayments, rejected
        attempts, the history, and closing are on Advanced, its title counting them."""
        from breadsched.gui.dialogs.fsa_claims_dialog import (
            ADVANCED_PAGE,
            CLAIM_PAGE,
            FsaClaimsDialog,
        )

        db, _fsa, expense, _checking, start, made = self._book(app, populated_book)
        dialog = FsaClaimsDialog.present_for(window, db)
        try:
            pages = dialog.pages
            assert pages.get_current_page() == 0
            claim = pages.get_nth_page(0)
            advanced = pages.get_nth_page(1)
            assert pages.tab_label(CLAIM_PAGE) == CLAIM_PAGE
            assert pages.tab_label(ADVANCED_PAGE) == ADVANCED_PAGE  # holds nothing yet
            for widget in (dialog.service, dialog.provider, dialog.eob, dialog.payments):
                assert widget.is_ancestor(claim)
            assert dialog.allocations.is_ancestor(claim)
            for widget in (
                dialog.eob_note,
                dialog.payer,
                dialog.refunds,
                dialog.history,
                dialog.close_button,
                dialog.reopen_button,
            ):
                assert widget.is_ancestor(advanced)
            # With no expense tracked as reimbursable, the payer list says why it is
            # only None, and cannot be opened.
            assert not dialog.payer.get_sensitive()
            assert "Track as Reimbursable" in dialog.payer_note.get_label()
            # An allocation: its reimbursements on Claim, its repayments and rejected
            # attempts on Advanced under its name.
            dialog._add_allocation()
            [row] = dialog._allocation_rows
            assert row.reimburse.is_ancestor(claim)
            assert row.repay.is_ancestor(advanced) and row.rejections.is_ancestor(advanced)
            assert "Health FSA" in row.advanced.get_label()
            assert not dialog.advanced_empty.get_visible()
            # The Advanced tab counts what it holds.
            dialog.eob_note.set_text("Corrected EOB")
            row.rejections.set_text(f"{start.isoformat()} | 5 | receipt required")
            dialog.refunds.add(self._link(made["bank"], expense.handle))
            assert pages.tab_label(ADVANCED_PAGE) == f"{ADVANCED_PAGE} (3)"
            dialog._clear_allocations()
            assert row.advanced.get_parent() is None
            assert dialog.advanced_empty.get_visible()
        finally:
            dialog.destroy()

    def test_save_claim_is_greyed_until_something_changes(self, app, window, populated_book):
        """Save claim gave no sign that a save took: it is now available only while
        the form differs from the claim as loaded or last saved."""
        from breadsched.gui.dialogs.fsa_claims_dialog import SAVED, FsaClaimsDialog

        db, fsa, expense, _checking, start, made = self._book(app, populated_book)
        dialog = FsaClaimsDialog.present_for(window, db)
        try:
            save = dialog.save_button
            # A new, empty claim has nothing to save yet.
            assert not save.get_sensitive()
            dialog.provider.set_text("Clinic")
            assert save.get_sensitive()
            # Typing it back as it was leaves nothing to save again.
            dialog.provider.set_text("")
            assert not save.get_sensitive()
            dialog.service.set_text(start.isoformat())
            dialog.provider.set_text("Clinic")
            dialog.payments.add(self._link(made["bank"], expense.handle))
            dialog._save(None)
            assert dialog.status.get_text() == SAVED
            assert not save.get_sensitive()
            assert "Nothing to save" in save.get_tooltip_text()

            # Each kind of change makes it available, and saying "saved" stops.
            dialog.description.set_text("Check-up")
            assert save.get_sensitive() and dialog.status.get_text() == ""
            dialog.description.set_text("")
            assert not save.get_sensitive()
            dialog.payments.remove_link(self._link(made["bank"], expense.handle))
            assert save.get_sensitive()
            dialog.payments.add(self._link(made["bank"], expense.handle))
            assert not save.get_sensitive()
            dialog._add_allocation()
            assert save.get_sensitive()
            [row] = dialog._allocation_rows
            row.target.set_text("25")
            dialog._save(None)
            assert not save.get_sensitive()
            row = dialog._allocation_rows[0]
            row.rejections.set_text(f"{start.isoformat()} | 5 | receipt required")
            assert save.get_sensitive()
            row.rejections.set_text("")
            assert not save.get_sensitive()

            # Choosing another claim, or New, loads it with nothing to save.
            dialog.provider.set_text("Edited")
            dialog.new_claim()
            assert not save.get_sensitive()
            dialog.claim_select.set_selected(1)
            assert dialog.provider.get_text() == "Clinic"
            assert not save.get_sensitive()
        finally:
            dialog.destroy()

    def test_a_payment_from_the_fsa_card_reimburses_the_claim(self, app, window, populated_book):
        from breadsched.gui.dialogs.fsa_claims_dialog import FsaClaimsDialog

        db, fsa, expense, _checking, start, made = self._book(app, populated_book)
        dialog = FsaClaimsDialog.present_for(window, db)
        try:
            dialog.service.set_text(start.isoformat())
            dialog.provider.set_text("Clinic")
            dialog.eob.set_text("80")
            dialog.payments.add(self._link(made["card"], expense.handle))
            dialog._save(None)
            assert dialog.standing.get_text().startswith("Fully reimbursed")
            [row] = dialog._allocation_rows
            assert row.reimburse.links() == [self._link(made["card"], fsa.handle)]
        finally:
            dialog.destroy()

    def test_linked_transactions_stay_pinned_above_a_searchable_list(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.fsa_claims_dialog import RANGES, FsaClaimsDialog

        db, _fsa, expense, _checking, start, made = self._book(app, populated_book)
        dialog = FsaClaimsDialog.present_for(window, db)
        try:
            dialog.service.set_text(start.isoformat())
            payments = dialog.payments

            def offered():
                return {link.transaction for link, _when, _label in payments.visible_candidates()}

            # Near the service date by default: the optician months later is not offered.
            assert {made["card"].handle, made["bank"].handle} <= offered()
            assert made["far"].handle not in offered()
            payments.range.set_selected([key for key, _label in RANGES].index("all"))
            assert made["far"].handle in offered()
            payments.search.set_text("pharm")
            assert offered() == {made["bank"].handle}
            payments.search.set_text("")
            link = self._link(made["bank"], expense.handle)
            payments.add(link)
            # Linked: shown on top with Remove, and no longer offered below.
            assert payments.linked_box.get_visible()
            assert made["bank"].handle not in offered()
            assert payments.linked_box.get_row_at_index(0) is not None
            payments.remove_link(link)
            assert payments.links() == [] and not payments.linked_box.get_visible()
            assert made["bank"].handle in offered()
        finally:
            dialog.destroy()

    def test_the_window_offers_transactions_entered_while_it_is_open(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.fsa_claims_dialog import FsaClaimsDialog

        db, _fsa, expense, checking, start, _made = self._book(app, populated_book)
        dialog = FsaClaimsDialog.present_for(window, db)
        try:
            assert dialog.get_modal() is False
            dialog.service.set_text(start.isoformat())
            late = Transaction.simple(start, "Lab work", expense.handle, checking.handle, "15")
            with db.transaction("Lab") as txn:
                db.add_transaction(late, txn)

            def offered():
                return {
                    link.transaction for link, _when, _label in dialog.payments.visible_candidates()
                }

            assert _spin(lambda: late.handle in offered())
        finally:
            dialog.destroy()

    def test_manage_fsa_claims_is_an_action_in_every_view(self, app, window, populated_book):
        db, *_ = self._book(app, populated_book)
        window.show_category("register")
        sections = TestViewSpecificChrome()._sections(app)
        assert any("app.fsa-claims" in _menu_actions(section) for _label, section in sections)
        # The same name in every view as on the FSA Dashboard.
        labels = _menu_labels(app.get_menubar())
        assert labels["app.fsa-claims"] == "Edit _FSA Claims…"
        assert "Manage _FSA Claims…" not in labels.values()
        dialog = app.on_fsa_claims()
        try:
            # One claims window per book: asking again brings it forward.
            assert app.on_fsa_claims() is dialog
        finally:
            dialog.destroy()
        window.show_category("fsa-dashboard")
        everywhere = [
            action
            for _label, section in TestViewSpecificChrome()._sections(app)
            for action in _menu_actions(section)
        ]
        assert "app.fsa-claims" not in everywhere
        assert "win.fsa-dashboard-edit-claims" in everywhere

    def test_the_dashboard_lists_settled_claims_of_an_open_year(self, app, window, populated_book):
        from breadsched.gen.services import ClaimInput, SaveClaim, save_claim

        db, _fsa, expense, _checking, start, made = self._book(app, populated_book)
        saved = save_claim(
            db,
            SaveClaim(
                ClaimInput(
                    service_date=start,
                    provider="Clinic",
                    eob_responsibility=Money("80"),
                    payments=(self._link(made["card"], expense.handle),),
                )
            ),
        )
        assert saved.value is not None
        window.show_category("fsa-dashboard")
        view = window._views["fsa-dashboard"]
        view.refresh()
        assert view.claim_heading.get_label() == "FSA claims"
        model = view.claim_view.get_model()
        [line] = [unwrap(model.get_item(i)) for i in range(model.get_n_items())]
        assert line.summary.claim.provider == "Clinic"
        assert line.summary.status.label == "Fully reimbursed"

    def test_edit_claim_opens_the_claim_selected_in_the_dashboard(
        self, app, window, populated_book, monkeypatch
    ):
        """A claim is a row: Edit Claim (toolbar, menu, right-click, double-click)
        opens it, rather than a Review button on each row."""
        from breadsched.gen.services import ClaimInput, SaveClaim, save_claim

        db, _fsa, expense, _checking, start, made = self._book(app, populated_book)
        saved = save_claim(
            db,
            SaveClaim(
                ClaimInput(
                    service_date=start,
                    provider="Clinic",
                    eob_responsibility=Money("80"),
                    payments=(self._link(made["card"], expense.handle),),
                )
            ),
        ).value
        window.show_category("fsa-dashboard")
        view = window._views["fsa-dashboard"]
        view.refresh()
        opened = []
        monkeypatch.setattr(view, "_open_claim", lambda *args: opened.append(args))
        assert view.claim_view.get_model().get_selected() == 0
        assert window.lookup_action("fsa-dashboard-edit-claims").get_enabled()
        window.lookup_action("fsa-dashboard-edit-claims").activate(None)
        assert opened == [(saved.handle,)]
        assert isinstance(view.claim_view.row_menu, Gtk.PopoverMenu)
        # It stays selected when the dashboard is drawn again.
        view.refresh()
        assert view._selected_claim() == saved.handle


class TestOnlineQuotesDialog:
    def test_sources_are_saved_and_quotes_fetched_in_the_background(
        self, app, window, populated_book, tmp_path, monkeypatch
    ):
        from breadsched.gen.lib import Commodity
        from breadsched.gen.services.quotes import FetchedQuote, QuoteFailure
        from breadsched.gen.utils.settings import Settings
        from breadsched.gui.dialogs.online_quotes_dialog import OnlineQuotesDialog

        monkeypatch.delenv("ALPHAVANTAGE_API_KEY", raising=False)
        app.open_book(populated_book)
        fund = Commodity(namespace="TSP", mnemonic="G", fullname="G Fund", fraction=10000)
        with app.db.transaction("Fund") as txn:
            app.db.add_commodity(fund, txn)
        settings = Settings(directory=tmp_path / "config")
        keys = []

        class Fetcher:
            def fetch(self, requests, reporting):
                assert [item.symbol for item in requests] == ["G"]
                return (
                    [
                        FetchedQuote(
                            "G", "tsp", Decimal("18.4521"), "USD", date(2026, 10, 7), "tsp.gov"
                        )
                    ],
                    [QuoteFailure("G", "tsp", "unused")][:0],
                )

        dialog = OnlineQuotesDialog(
            window, app.db, settings, fetcher_factory=lambda key: keys.append(key) or Fetcher()
        )
        try:
            entry = dialog.source_entries[fund.handle]
            entry.set_text("two words")
            assert dialog.save_sources() is False
            assert "one word" in dialog.results.get_text()
            entry.set_text("tsp")
            dialog.key_entry.set_text("secret")
            dialog.get_quotes()
            assert dialog.job.wait(10)
            assert keys == ["secret"]
            assert app.db.get_commodity(fund.handle).quote_source == "tsp"
            assert settings.get("quotes", "alphavantage_api_key") == "secret"
            assert "G: 18.4521 USD on 2026-10-07 (Online: tsp.gov)" in dialog.results.get_text()
            [price] = app.db.iter_prices(fund.handle)
            assert price.source == "Online: tsp.gov"
        finally:
            dialog.destroy()

    @pytest.mark.network
    def test_get_quotes_fetches_live_tsp_prices(self, app, window, populated_book, tmp_path):
        """The real fetcher, from the dialog's worker to stored prices (network)."""
        from breadsched.gen.lib import Commodity
        from breadsched.gen.utils.settings import Settings
        from breadsched.gui.dialogs.online_quotes_dialog import OnlineQuotesDialog

        app.open_book(populated_book)
        fund = Commodity(namespace="TSP", mnemonic="G", fullname="G Fund", quote_source="tsp")
        with app.db.transaction("Fund") as txn:
            app.db.add_commodity(fund, txn)
        dialog = OnlineQuotesDialog(window, app.db, Settings(directory=tmp_path / "config"))
        try:
            dialog.get_quotes()
            assert dialog.job.wait(120)
            assert "G: " in dialog.results.get_text() and "(Online: tsp.gov)" in (
                dialog.results.get_text()
            )
            assert [p.source for p in app.db.iter_prices(fund.handle)] == ["Online: tsp.gov"]
        finally:
            dialog.destroy()

    def test_sources_are_chosen_from_a_list_and_unknown_ones_warned(
        self, app, window, populated_book, tmp_path, monkeypatch
    ):
        # #317: "vanguard" (from the guide) is not a Finance::Quote method, the
        # source was free text, and the status could scroll out of view.
        from breadsched.gen.lib import Commodity
        from breadsched.gen.utils.settings import Settings
        from breadsched.gui.dialogs import online_quotes_dialog
        from breadsched.plugins.quotes import FinanceQuoteInfo

        app.open_book(populated_book)
        fund = Commodity(namespace="FUND", mnemonic="VFIAX", fullname="Index", fraction=10000)
        with app.db.transaction("Fund") as txn:
            app.db.add_commodity(fund, txn)
        info = FinanceQuoteInfo(True, "Finance::Quote 1.71 is installed", ("nyse", "usa"))
        monkeypatch.setattr(online_quotes_dialog, "finance_quote_info", lambda: info)
        dialog = online_quotes_dialog.OnlineQuotesDialog(
            window, app.db, Settings(directory=tmp_path / "config")
        )
        try:
            # Finance::Quote is asked off the main thread; its methods join the list.
            assert dialog.probe.wait(10)
            assert dialog.finance_quote is info
            assert "offering 2 quote methods" in dialog.finance_quote_label.get_text()
            entry = dialog.source_entries[fund.handle]
            assert entry.shown_choices() == ["tsp", "alphavantage", "currency", "nyse", "usa"]
            entry.set_text("us")
            assert entry.shown_choices() == ["usa"]
            entry.show_choices()
            row = entry.listing.get_row_at_index(0)
            entry.listing.emit("row-activated", row)
            assert entry.get_text() == "usa"
            entry.set_text("vanguard")
            assert dialog.save_sources() is True
            assert app.db.get_commodity(fund.handle).quote_source == "vanguard"
            assert "VFIAX: “vanguard” is not a source" in dialog.results.get_text()
            # The status sits below the scrolling form, so it is never scrolled away.
            parent = dialog.results.get_parent()
            while parent is not None:
                assert not isinstance(parent, Gtk.ScrolledWindow)
                parent = parent.get_parent()
            entry.set_text("usa")
            assert dialog.save_sources() is True
            assert dialog.results.get_text() == "Sources saved."
        finally:
            dialog.destroy()

    def test_the_price_dialog_fetches_a_quote_to_review(
        self, app, window, populated_book, tmp_path
    ):
        # #317: a security with a quote source can fetch its price before saving.
        from breadsched.gen.lib import Commodity
        from breadsched.gen.services.quotes import FetchedQuote
        from breadsched.gen.utils.settings import Settings
        from breadsched.gui.dialogs.security_price_dialog import SecurityPriceDialog

        app.open_book(populated_book)
        quoted = Commodity(
            namespace="FUND",
            mnemonic="VFIAX",
            fullname="Index",
            fraction=10000,
            quote_source="usa",
        )
        plain = Commodity(namespace="FUND", mnemonic="PLAIN", fullname="Plain", fraction=10000)
        with app.db.transaction("Funds") as txn:
            app.db.add_commodity(quoted, txn)
            app.db.add_commodity(plain, txn)
        asked = []

        class Fetcher:
            def fetch(self, requests, reporting):
                asked.append([(r.symbol, r.source) for r in requests])
                return (
                    [
                        FetchedQuote(
                            "VFIAX",
                            "usa",
                            Decimal("612.34"),
                            "USD",
                            date(2026, 10, 15),
                            "Finance::Quote usa",
                        )
                    ],
                    [],
                )

        dialog = SecurityPriceDialog(
            window,
            app.db,
            Settings(directory=tmp_path / "config"),
            fetcher_factory=lambda key: Fetcher(),
        )
        try:
            names = [item.mnemonic for item in dialog.securities]
            dialog.security_picker.set_selected(names.index("PLAIN") + 1)
            assert not dialog.quote_button.get_sensitive()
            dialog.security_picker.set_selected(names.index("VFIAX") + 1)
            assert dialog.quote_button.get_sensitive()
            dialog.get_online_quote()
            assert dialog.job.wait(10)
            assert asked == [[("VFIAX", "usa")]]
            assert dialog.price_entry.get_text() == "612.34"
            assert dialog.date_entry.get_text() == "2026-10-15"
            assert "Choose Save price to keep it" in dialog.status.get_text()
            # Nothing is stored until Save price.
            assert list(app.db.iter_prices(commodity=quoted.handle)) == []
            dialog._on_save(None)
            [price] = list(app.db.iter_prices(commodity=quoted.handle))
            assert (price.quote_date, price.value) == (date(2026, 10, 15), Money("612.34"))
        finally:
            dialog.destroy()

    def test_accounts_offers_the_dialog(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("accounts")
        dialog = window._views["accounts"]._on_online_quotes()
        try:
            assert dialog.get_title() == "Online quotes"
        finally:
            dialog.destroy()


class TestEditorKeepsQuantity:
    """#166: changing an amount in the editor keeps quantity equal to value."""

    def test_an_edited_amount_updates_same_currency_quantities(self, app, window, populated_book):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        rent = next(t for t in app.db.iter_transactions() if t.description == "Rent")
        dialog = TransactionDialog(window, app.db, transaction=rent)
        editor = dialog.editor
        try:
            for index, (_account, value, _memo) in enumerate(editor.split_values()):
                column = "decrease" if value < 0 else "increase"
                editor.type_line(index, **{column: "1900.00"})
            assert editor.save() is True
        finally:
            dialog.destroy()
        stored = app.db.get_transaction(rent.handle)
        assert {split.value for split in stored.splits} == {Money("1900"), Money("-1900")}
        for split in stored.splits:
            assert split.quantity == split.value


class TestGnuCashWritebackDialog:
    """#174: preview, tick, and write simple changes back to the GnuCash book."""

    def test_the_dialog_writes_only_the_ticked_changes(self, app, tmp_path, gnucash_sqlite_path):
        import sqlite3

        from breadsched.gen.db.sqlite import DbSQLite
        from breadsched.gen.services.imports import ImportBook, import_book

        path = tmp_path / "linked.breadsched"
        setup = DbSQLite()
        setup.load(str(path))
        assert import_book(setup, ImportBook(source=gnucash_sqlite_path.path, notify=False)).ok
        setup.close()
        app.open_book(str(path))
        db = app.db
        edited = []
        for description in ("Rent", "Payroll deposit"):
            transaction = next(t for t in db.iter_transactions() if t.description == description)
            transaction.description = f"{description} (edited)"
            with db.transaction("Edit") as txn:
                db.commit_transaction(transaction, txn)
            edited.append(transaction.handle)

        dialog = app.on_gnucash_writeback()
        try:
            assert [handle for handle, _check in dialog.checks] == sorted(
                edited, key=lambda h: db.get_transaction(h).post_date
            )
            assert dialog.write() is None  # nothing ticked
            rent_check = next(check for handle, check in dialog.checks if handle == edited[0])
            rent_check.set_active(True)
            assert dialog.write() == 1
            assert "Wrote 1 transaction" in dialog.status.get_text()
            [handle] = [h for h, _c in dialog.checks]
            assert handle == edited[1]  # the unticked edit is still pending
            dialog.keep.set_value(3)
            assert db.get_metadata("gnucash.writeback.keep_backups") == 3
        finally:
            dialog.destroy()
        conn = sqlite3.connect(gnucash_sqlite_path.path)
        rows = dict(conn.execute("SELECT guid, description FROM transactions").fetchall())
        conn.close()
        assert rows[edited[0]] == "Rent (edited)"
        assert rows[edited[1]] == "Payroll deposit"

    def test_the_dialog_explains_a_book_that_was_not_imported(self, app, window, tmp_path):
        from breadsched.gen.db.sqlite import DbSQLite

        path = tmp_path / "native.breadsched"
        native = DbSQLite()
        native.load(str(path))
        native.close()
        app.open_book(str(path))
        dialog = app.on_gnucash_writeback()
        try:
            assert "Import the GnuCash book" in dialog.summary.get_text()
            assert dialog.write_button.get_sensitive() is False
        finally:
            dialog.destroy()


class TestDialogsFitTheScreen:
    """Dialog audit (#148, like #140): no dialog demands more than a laptop screen.

    A book with very long account names, descriptions, and memos, plus a
    many-split transaction, must not raise any dialog's minimum
    size past what a 1366x768 screen shows with its title bar and panel.
    """

    MAX_WIDTH = 800
    MAX_HEIGHT = 600

    @pytest.fixture
    def stressed(self, app, populated_book):
        from breadsched.gen.lib import Account, AccountType, Split, Transaction

        app.open_book(populated_book)
        db = app.db
        long_account = Account(name="Very long account name " * 12, atype=AccountType.EXPENSE)
        long_account.parent = db.root_account().handle
        checking = db.get_account_by_name("Assets:Checking Account")
        long_entry = Transaction.simple(
            date(2026, 2, 1),
            "Long description " * 20,
            long_account.handle,
            checking.handle,
            Money("5"),
        )
        long_entry.splits[0].memo = "long memo " * 30
        many = Transaction(post_date=date(2026, 3, 1), description="Many splits")
        for _ in range(40):
            many.add_split(Split(long_account.handle, Money("1")))
        many.add_split(Split(checking.handle, Money("-40")))
        with db.transaction("Stress fixture") as txn:
            db.add_account(long_account, txn)
            db.add_transaction(long_entry, txn)
            db.add_transaction(many, txn)
        return db, long_account, checking, many

    DIALOGS = (
        ("account_dialog", "AccountDialog", "account"),
        ("csv_import_dialog", "CsvImportDialog", None),
        ("drawdown_dialog", "DrawdownsDialog", "scenario"),
        ("inherited_items_dialog", "InheritedItemsDialog", "scenario"),
        ("scenario_events_dialog", "ScenarioEventsDialog", "scenario"),
        ("exchange_rate_dialog", "ExchangeRateDialog", None),
        ("find_dialog", "FindDialog", None),
        ("fsa_claims_dialog", "FsaClaimsDialog", None),
        ("gnucash_writeback_dialog", "GnuCashWritebackDialog", None),
        ("historical_estimates_dialog", "HistoricalEstimatesDialog", None),
        ("holdings_dialog", "HoldingsDialog", None),
        ("realized_gains_dialog", "RealizedGainsDialog", None),
        ("tax_year_dialog", "TaxYearDialog", None),
        ("budget_jars_dialog", "BudgetJarsDialog", None),
        ("tax_year_dialog", "TaxMarksDialog", None),
        ("import_dialog", "ImportDialog", None),
        ("loan_dialog", "LoanDialog", None),
        ("net_worth_history_dialog", "NetWorthHistoryDialog", None),
        ("receivables_dialog", "ReceivablesDialog", None),
        ("reconciliation_dialog", "ReconciliationDialog", "checking"),
        ("rules_dialog", "RulesDialog", None),
        ("savings_goals_dialog", "SavingsGoalsDialog", None),
        ("scenario_dialog", "SaveScenarioDialog", "scenario"),
        ("scenario_manager_dialog", "ScenarioManagerDialog", "manager"),
        ("scenario_schedule_dialog", "ScenarioScheduleDialog", "scenario"),
        ("schedule_dialog", "ScheduleDialog", None),
        ("security_price_dialog", "SecurityPriceDialog", None),
        ("transaction_dialog", "TransactionDialog", "transaction"),
    )

    @pytest.mark.parametrize(("module", "name", "extra"), DIALOGS)
    def test_the_minimum_size_stays_on_a_laptop_screen(self, window, stressed, module, name, extra):
        import importlib

        from breadsched.gen.lib.scenario import Scenario

        db, long_account, checking, many = stressed
        args = {
            None: (),
            "account": (long_account,),
            "checking": (checking,),
            "scenario": (Scenario(name="Stress"),),
            "manager": (window,),
        }.get(extra, ())
        cls = getattr(importlib.import_module(f"breadsched.gui.dialogs.{module}"), name)
        dialog = (
            cls(window, db, transaction=many) if extra == "transaction" else cls(window, db, *args)
        )
        try:
            child = dialog.get_child()
            width = child.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
            height = child.measure(Gtk.Orientation.VERTICAL, -1)[0]
            assert width <= self.MAX_WIDTH, f"{name} needs {width}px of width"
            assert height <= self.MAX_HEIGHT, f"{name} needs {height}px of height"
        finally:
            dialog.destroy()

    def test_a_scrolled_dialog_keeps_its_buttons_outside_the_scroller(self, window, stressed):
        from breadsched.gen.lib.scenario import Scenario
        from breadsched.gui.dialogs.scenario_schedule_dialog import ScenarioScheduleDialog

        db = stressed[0]
        dialog = ScenarioScheduleDialog(window, db, Scenario(name="Stress"))
        try:
            outer = dialog.get_child()
            # Its pages scroll; its split grid and buttons stay in sight.
            assert isinstance(dialog.content_scroller, Gtk.ScrolledWindow)
            assert dialog.content_scroller.get_parent() is outer
            assert dialog.splits_panel.get_parent() is outer
            footer = outer.get_last_child()
            assert not isinstance(footer, Gtk.ScrolledWindow)
            assert any(isinstance(w, Gtk.Button) for w in _descendants(footer))
        finally:
            dialog.destroy()


class TestDesktopConsistency:
    """The desktop consistency rules, on every dialog as it is built: the
    standard frame with Help first, one action row last in the one order, one
    main button at most, Cancel or Close to dismiss, and framed text fields.

    ``test_architecture.TestDesktopConsistency`` checks the same in the source.
    """

    stressed = TestDialogsFitTheScreen.stressed

    @pytest.mark.parametrize(("module", "name", "extra"), TestDialogsFitTheScreen.DIALOGS)
    def test_the_dialog_follows_the_rules(self, window, stressed, module, name, extra):
        import importlib

        from breadsched.gen.lib.scenario import Scenario
        from breadsched.gui.widgets.bounded import MARGIN, SPACING

        db, long_account, checking, many = stressed
        args = {
            None: (),
            "account": (long_account,),
            "checking": (checking,),
            "scenario": (Scenario(name="Stress"),),
            "manager": (window,),
        }.get(extra, ())
        cls = getattr(importlib.import_module(f"breadsched.gui.dialogs.{module}"), name)
        dialog = (
            cls(window, db, transaction=many) if extra == "transaction" else cls(window, db, *args)
        )
        try:
            outer = dialog.get_child()
            sides = ("top", "bottom", "start", "end")
            assert [getattr(outer, f"get_margin_{side}")() for side in sides] == [MARGIN] * 4
            assert outer.get_spacing() == SPACING
            assert outer.get_first_child().has_css_class("help-row"), "Help comes first"
            row = outer.get_last_child()
            assert row.has_css_class("action-row"), "the action row comes last"
            assert row.get_halign() is Gtk.Align.END
            buttons = [w for w in _children(row) if isinstance(w, Gtk.Button)]
            labels = [button.get_label() for button in buttons]
            dismiss = [label for label in labels if label in ("Cancel", "Close")]
            assert len(dismiss) == 1, labels
            main = [w for w in _descendants(dialog) if isinstance(w, Gtk.Button)]
            suggested = [w for w in main if w.has_css_class("suggested-action")]
            assert len(suggested) <= 1, [w.get_label() for w in suggested]
            if suggested:
                # Last in its action row: the window's, or an editor's own beside a list.
                holder = suggested[0].get_parent()
                assert holder.has_css_class("action-row"), "the main button is in an action row"
                assert holder.get_last_child() is suggested[0], "the main button is last"
            # Further actions, then the destructive one, then the dismissing one.
            at = labels.index(dismiss[0])
            for index, button in enumerate(buttons):
                if button.has_css_class("destructive-action") and index != len(buttons) - 1:
                    assert index == at - 1, labels
            for view in (w for w in _descendants(outer) if isinstance(w, Gtk.TextView)):
                scroller = view.get_parent()
                assert isinstance(scroller, Gtk.ScrolledWindow) and scroller.get_has_frame()
        finally:
            dialog.destroy()

    def test_a_scrolled_dialog_keeps_help_and_its_buttons_in_view(self, window, stressed):
        from breadsched.gui.dialogs.loan_dialog import LoanDialog

        dialog = LoanDialog(window, stressed[0])
        try:
            outer = dialog.get_child()
            children = list(_children(outer))
            assert children[0].has_css_class("help-row")
            assert isinstance(children[1], Gtk.ScrolledWindow)
            assert children[-1].has_css_class("action-row")
        finally:
            dialog.destroy()


def summary_owed(db):
    from breadsched.gen.services.receivables import list_receivables

    [summary] = list_receivables(db).value
    return summary.remaining


class TestReceivablesDialog:
    """Reimbursable expenses in GTK, entirely through the shared service."""

    def _book(self, app, populated_book):
        app.open_book(populated_book)
        db = app.db
        rent_txn = next(t for t in db.iter_transactions() if t.description == "Rent")
        rent = db.get_account_by_name("Expenses:Rent")
        cost = next(s for s in rent_txn.splits if s.account == rent.handle)
        return db, rent_txn, rent, cost

    def _refund(self, db, rent, amount="300"):
        from breadsched.gen.lib import Transaction

        checking = db.get_account_by_name("Assets:Checking Account")
        refund = Transaction.simple(
            date(2026, 2, 10), "Insurer refund", checking.handle, rent.handle, Money(amount)
        )
        with db.transaction("Refund fixture") as txn:
            db.add_transaction(refund, txn)
        return refund

    def test_tracking_a_register_transaction_links_its_expense(self, app, window, populated_book):
        db, rent_txn, _rent, cost = self._book(app, populated_book)
        window.open_register(db.get_account_by_name("Assets:Checking Account").handle)
        view = window._views["register"]
        rent = next(row for row in view.sheet.ledger_rows if row.description == "Rent")
        assert view.sheet.select_transaction(rent.transaction.handle)
        dialog = view.track_selected_reimbursable()
        try:
            assert dialog.description_entry.get_text() == "Rent"
            assert dialog.incurred_entry.get_text() == rent_txn.post_date.isoformat()
            dialog.payer_entry.set_text("Employer relocation")
            receivable = dialog.save()
            assert receivable is not None
            stored = db.get_receivable(receivable.handle)
            assert [(link.transaction, link.split) for link in stored.expenses] == [
                (rent_txn.handle, cost.handle)
            ]
            assert "expense is linked" in dialog.status.get_text()
        finally:
            dialog.destroy()

    def test_tracking_saves_typing_first_and_opens_over_the_register_window(
        self, app, window, populated_book
    ):
        # #371: Track as Reimbursable opened nothing when another window (such
        # as the guide) was the application's active one, or the cursor was on
        # typing not yet entered.
        db, _rent_txn, _rent, _cost = self._book(app, populated_book)
        window.open_register(db.get_account_by_name("Assets:Checking Account").handle)
        view = window._views["register"]
        view.sheet.to_blank()
        for column, text in (
            ("description", "Clinic visit"),
            ("transfer", "Expenses:Rent"),
            ("decrease", "85"),
        ):
            view.sheet.column = column
            view.sheet.set_text(text)
        other = Gtk.Window(application=app)
        other.present()
        dialog = view.track_selected_reimbursable()
        try:
            assert dialog is not None
            assert dialog.get_transient_for() is window
            saved = next(t for t in db.iter_transactions() if t.description == "Clinic visit")
            assert dialog.description_entry.get_text() == "Clinic visit"
            assert dialog.expected_entry.get_text() == "85.00"
            assert "nothing is recorded until then" in dialog.status.get_text()
            dialog.payer_entry.set_text("Insurer")
            receivable = dialog.save()
            stored = db.get_receivable(receivable.handle)
            assert [link.transaction for link in stored.expenses] == [saved.handle]
        finally:
            dialog.destroy()
            other.destroy()

    def test_a_transaction_without_an_expense_is_refused_aloud(self, app, window, populated_book):
        from breadsched.gen.lib.account import AccountClass

        db, _rent_txn, _rent, _cost = self._book(app, populated_book)
        window.open_register(db.get_account_by_name("Assets:Checking Account").handle)
        view = window._views["register"]
        income = next(
            row
            for row in view.sheet.ledger_rows
            if any(
                db.get_account(split.account).account_class is AccountClass.INCOME
                for split in row.transaction.splits
            )
        )
        assert view.sheet.select_transaction(income.transaction.handle)
        assert view.track_selected_reimbursable() is None
        assert "has nothing to track" in view.entry_status.get_text()
        assert view.entry_status.has_css_class("negative")

    def test_a_charge_to_a_receivable_account_is_tracked_where_it_is_held(
        self, app, window, populated_book
    ):
        # #378: an employer's cost charged straight to a receivable account has no
        # expense; it is tracked in that account and its write-off names an expense.
        from breadsched.gen.lib import Account, AccountType, Transaction

        db, _rent_txn, rent, _cost = self._book(app, populated_book)
        assets = db.get_account_by_name("Assets")
        checking = db.get_account_by_name("Assets:Checking Account")
        employer = Account(name="Employer", atype=AccountType.RECEIVABLE, parent=assets.handle)
        with db.transaction("Employer") as txn:
            db.add_account(employer, txn)
        charge = Transaction.simple(
            date(2026, 2, 3), "Conference hotel", employer.handle, checking.handle, "100"
        )
        with db.transaction("Charge") as txn:
            db.add_transaction(charge, txn)
        window.open_register(checking.handle)
        view = window._views["register"]
        assert view.sheet.select_transaction(charge.handle)
        dialog = view.track_selected_reimbursable()
        try:
            assert dialog is not None
            held = dialog._accounts[dialog.account_picker.get_selected()]
            assert held == employer.handle
            assert "charge to Assets:Employer" in dialog.status.get_text()
            dialog.payer_entry.set_text("Acme")
            receivable = dialog.save()
            stored = db.get_receivable(receivable.handle)
            assert stored.account == employer.handle and stored.postings == []
            assert [link.transaction for link in stored.expenses] == [charge.handle]

            model = dialog.write_off_account.get_model()
            assert model.get_string(0) == "Choose the expense it becomes"
            dialog.write_off_amount.set_text("20")
            dialog.write_off_date.set_text("2026-02-28")
            assert not dialog.write_off()
            assert "no expense of its own" in dialog.status.get_text()
            dialog.write_off_account.set_selected(dialog._write_off_accounts.index(rent.handle))
            assert dialog.write_off()
            stored = db.get_receivable(receivable.handle)
            assert [item.account for item in stored.write_offs] == [rent.handle]
        finally:
            dialog.destroy()

    def test_held_in_names_receivable_accounts_it_cannot_offer(self, app, window, populated_book):
        from breadsched.gen.lib import Account, AccountType
        from breadsched.gui.dialogs.receivables_dialog import ReceivablesDialog

        db, _rent_txn, _rent, _cost = self._book(app, populated_book)
        assets = db.get_account_by_name("Assets")
        with db.transaction("Receivable accounts") as txn:
            for name, atype in (
                ("Owed back", AccountType.RECEIVABLE),
                ("Receivables", AccountType.ASSET),
            ):
                db.add_account(Account(name=name, atype=atype, parent=assets.handle), txn)
        dialog = ReceivablesDialog(window, db)
        try:
            names = dialog.account_picker.get_model()
            offered = [names.get_string(index) for index in range(names.get_n_items())]
            assert "Assets:Owed back" in offered
            assert "Assets:Receivables" not in offered
            note = dialog.account_note.get_text()
            assert "accounts of type Receivable" in note
            assert "Not offered: Assets:Receivables." in note
        finally:
            dialog.destroy()

    def test_an_fsa_claim_is_linked_to_cover_the_rest_of_a_receivable(
        self, app, window, populated_book
    ):
        # Issue #192: linked only from the claim; the FSA share waits for the EOB.
        from breadsched.gen.lib.split_link import SplitLink
        from breadsched.gen.services.receivables import (
            SaveReceivable,
            attach_expense_split,
            save_receivable,
        )
        from breadsched.gui.dialogs.fsa_claims_dialog import FsaClaimsDialog
        from breadsched.gui.dialogs.receivables_dialog import ReceivablesDialog

        db, rent_txn, _rent, cost = self._book(app, populated_book)
        receivable = save_receivable(
            db,
            SaveReceivable(
                rent_txn.post_date, "Acme Insurance", "Visit", expected_amount=Money("500")
            ),
        ).value
        assert attach_expense_split(db, receivable.handle, rent_txn.handle, cost.handle).ok
        claims = FsaClaimsDialog(window, db)
        try:
            assert claims.shared.get_visible() is False
            claims.service.set_text(rent_txn.post_date.isoformat())
            claims.provider.set_text("Clinic")
            claims.payments.set_links([SplitLink(rent_txn.handle, cost.handle)])
            index = [item.handle for item in claims.receivables].index(receivable.handle)
            claims.payer.set_selected(index + 1)
            claims._save(None)
            assert claims.status.get_text() == "Claim saved."
            assert db.get_fsa_claim(claims.current.handle).receivable == receivable.handle
            assert claims.shared.get_visible()
            assert "Acme Insurance pays 500.00" in claims.shared.get_text()
            assert "until the EOB is entered" in claims.shared.get_text()
        finally:
            claims.destroy()
        dialog = ReceivablesDialog(window, db)
        try:
            dialog.edit(receivable.handle)
            assert dialog.warning.get_visible() is False
            assert dialog.shared.get_visible()
            assert "Acme Insurance pays 500.00" in dialog.shared.get_text()
        finally:
            dialog.destroy()

    def test_a_scenario_expects_less_of_a_reimbursement(self, app, window, populated_book):
        from breadsched.gen.lib import Scenario
        from breadsched.gen.services.receivables import (
            SaveReceivable,
            attach_expense_split,
            save_receivable,
        )
        from breadsched.gui.dialogs.receivables_dialog import ReceivablesDialog

        db, rent_txn, _rent, cost = self._book(app, populated_book)
        due = date.today() + timedelta(days=30)
        receivable = save_receivable(
            db,
            SaveReceivable(rent_txn.post_date, "Acme Insurance", "Visit", expected_cash_date=due),
        ).value
        assert attach_expense_split(db, receivable.handle, rent_txn.handle, cost.handle).ok
        scenario = Scenario(name="Careful", start=date.today().replace(day=1), years=1)
        with db.transaction("Scenario") as txn:
            db.add_scenario(scenario, txn)
        dialog = ReceivablesDialog(window, db)
        try:
            dialog.edit(receivable.handle)
            assert dialog.scenario_button.get_sensitive()
            assert dialog.scenario_changes.get_text() == (
                "Every scenario expects what this reimbursable expense says."
            )
            dialog.scenario_amount.set_text("-5")
            assert dialog.apply_scenario() is False
            assert db.get_scenario(scenario.handle).reimbursement_overrides == {}

            dialog.scenario_amount.set_text("100")
            dialog.scenario_date.set_text((due + timedelta(days=10)).isoformat())
            assert dialog.apply_scenario() is True
            stored = db.get_scenario(scenario.handle).reimbursement_overrides[receivable.handle]
            assert (stored.amount, stored.on) == (Money(100), due + timedelta(days=10))
            assert dialog.scenario_changes.get_text() == (
                f"Scenario changes: Careful: 100.00 expected back, on "
                f"{(due + timedelta(days=10)).isoformat()}"
            )

            dialog.scenario_amount.set_text("")
            dialog.scenario_date.set_text("")
            assert dialog.apply_scenario() is True
            assert db.get_scenario(scenario.handle).reimbursement_overrides == {}
            assert dialog.status.get_text() == "Careful expects what the reimbursable expense says."
        finally:
            dialog.destroy()

    def test_link_dispute_write_off_and_unlink_leave_linked_transactions_alone(
        self, app, window, populated_book
    ):
        from breadsched.gen.engine.ledger import balance_amount
        from breadsched.gen.engine.receivables import owned_postings
        from breadsched.gen.services.receivables import ReceivableStatus, list_receivables
        from breadsched.gui.dialogs.receivables_dialog import ReceivablesDialog

        db, rent_txn, rent, cost = self._book(app, populated_book)
        refund = self._refund(db, rent)
        ledger_before = [t.serialize() for t in db.iter_transactions()]
        dialog = ReceivablesDialog(window, db, expense=(rent_txn.handle, cost.handle))
        try:
            dialog.payer_entry.set_text("Acme Insurance")
            receivable = dialog.save()
            handle = receivable.handle
            assert dialog.editing == handle and dialog.detail.get_visible()
            # What is owed now sits in the default Receivable account (#170).
            held = db.get_receivable(handle).account
            assert dialog._accounts == [None, held]
            assert dialog.account_picker.get_selected() == 1
            assert balance_amount(db, held).value == summary_owed(db)
            assert dialog.warning.get_visible() is False
            credit = [c for c in dialog._credits].index((refund.handle, refund.splits[1].handle))
            dialog.credit_picker.set_selected(credit)
            assert dialog.link("reimbursement") is True
            [summary] = list_receivables(db).value
            assert summary.reimbursed == Money("300")
            assert summary.status is ReceivableStatus.PARTIAL

            dialog.dispute_date.set_text("2026-03-01")
            dialog.dispute_note.set_text("Payer says out of network")
            assert dialog.dispute() is True
            assert list_receivables(db).value[0].status is ReceivableStatus.DISPUTED
            assert dialog.clear_dispute() is True

            dialog.write_off_amount.set_text("100")
            dialog.write_off_reason.set_text("Deductible")
            assert dialog.write_off() is True
            assert list_receivables(db).value[0].written_off == Money("100")

            link = db.get_receivable(handle).reimbursements[0]
            assert dialog.unlink(link) is True
            assert db.get_receivable(handle).reimbursements == []
            owned = owned_postings(db)
            assert [
                t.serialize() for t in db.iter_transactions() if t.handle not in owned
            ] == ledger_before
        finally:
            dialog.destroy()

    def test_rejected_input_saves_nothing_and_says_why(self, app, window, populated_book):
        from breadsched.gui.dialogs.receivables_dialog import ReceivablesDialog

        db, *_ = self._book(app, populated_book)
        dialog = ReceivablesDialog(window, db)
        try:
            assert dialog.detail.get_visible() is False
            assert dialog.save() is None
            assert "who owes" in dialog.status.get_text()
            dialog.payer_entry.set_text("Acme")
            dialog.incurred_entry.set_text("yesterday")
            assert dialog.save() is None
            assert "2026-03-15" in dialog.status.get_text()
            dialog.incurred_entry.set_text("2026-01-02")
            dialog.expected_entry.set_text("-5")
            assert dialog.save() is None
            assert list(db.iter_receivables()) == []
        finally:
            dialog.destroy()

    def test_deleting_keeps_the_transactions(self, app, window, populated_book):
        from breadsched.gui.dialogs.receivables_dialog import ReceivablesDialog

        db, rent_txn, _rent, cost = self._book(app, populated_book)
        dialog = ReceivablesDialog(window, db, expense=(rent_txn.handle, cost.handle))
        try:
            dialog.payer_entry.set_text("Acme")
            dialog.save()
            assert dialog.delete() is True
            assert list(db.iter_receivables()) == []
            assert db.get_transaction(rent_txn.handle) is not None
        finally:
            dialog.destroy()

    def test_a_register_transaction_makes_a_repeating_schedule(self, app, window, populated_book):
        """#392: Actions → Make Scheduled… opens the new schedule from the cursor's row."""
        from breadsched.gen.lib.recurrence import PeriodType, add_months
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        db, rent_txn, _rent, _cost = self._book(app, populated_book)
        assert window.lookup_action("register-make-scheduled") is not None
        window.open_register(db.get_account_by_name("Assets:Checking Account").handle)
        view = window._views["register"]
        before = {item.handle for item in db.iter_scheduled()}
        # The blank row is no transaction to repeat.
        view.sheet.to_blank()
        assert view.make_selected_scheduled() is None
        assert "Put the cursor on a transaction" in view.entry_status.get_text()
        assert view.sheet.select_transaction(rent_txn.handle)
        dialog = view.make_selected_scheduled()
        try:
            assert isinstance(dialog, ScheduleDialog) and dialog.creating
            # Nothing is saved until the dialog saves it.
            assert {item.handle for item in db.iter_scheduled()} == before
            assert dialog.name_entry.get_text() == "Rent"
            start = add_months(rent_txn.post_date, 1)
            assert dialog.start_entry.get_text() == start.isoformat()
            built = dialog.build()
            assert built.recurrence.period is PeriodType.MONTH
            assert sorted((split.account, split.amount) for split in built.splits) == sorted(
                (split.account, split.value) for split in rent_txn.splits
            )
            dialog._on_save(None)
        finally:
            dialog.destroy()
        [made] = [item for item in db.iter_scheduled() if item.handle not in before]
        assert made.name == "Rent" and made.recurrence.start == start

    def test_the_match_windows_allocate_by_split_and_close_an_occurrence(
        self, app, window, populated_book
    ):
        """Actions → Match to Plan… from the register, and the
        window from an occurrence, write allocations through the book server."""
        from breadsched.gen.lib import (
            Money,
            PeriodType,
            Recurrence,
            ScheduledSplit,
            ScheduledTransaction,
        )
        from breadsched.gui.dialogs.match_dialog import (
            OccurrenceMatchWindow,
            TransactionMatchWindow,
        )

        db, rent_txn, rent_account, _cost = self._book(app, populated_book)
        rent = getattr(rent_account, "handle", rent_account)
        bank = next(split.account for split in rent_txn.splits if split.account != rent)
        allowance = ScheduledTransaction(
            name="Rent allowance",
            recurrence=Recurrence(PeriodType.MONTH, interval=1, start=rent_txn.post_date),
            splits=[
                ScheduledSplit(rent, Money("5000")),
                ScheduledSplit(bank, Money("-5000")),
            ],
        )
        allowance.placeholder = True
        with db.transaction("Allowance") as txn:
            db.add_scheduled(allowance, txn)
        key = allowance.occurrence_key(rent_txn.post_date)
        assert window.lookup_action("register-match-to-plan") is not None
        window.open_register(db.get_account_by_name("Assets:Checking Account").handle)
        view = window._views["register"]
        view.sheet.to_blank()
        assert view.match_selected_to_plan() is None
        assert view.sheet.select_transaction(rent_txn.handle)
        matcher = view.match_selected_to_plan()
        try:
            assert isinstance(matcher, TransactionMatchWindow)
            row = matcher.rows.get_row_at_index(0)
            assert matcher.view.legs[0].candidates[0].key == key
            row.entry.set_text("100")
            row.match.emit("clicked")
            [leg] = matcher.view.legs
            assert [item.amount for item in leg.allocations] == [Money("100")]
        finally:
            matcher.destroy()

        occurrence = OccurrenceMatchWindow(window, db, key)
        try:
            assert "Applied 100.00" in occurrence.totals.get_text()
            row = occurrence.rows.get_row_at_index(0)
            assert row.check.get_active()
            # Unchecking removes it; checking with an amount puts it back.
            row.check.set_active(False)
            assert "Applied 0.00" in occurrence.totals.get_text()
            row = occurrence.rows.get_row_at_index(0)
            row.entry.set_text("250")
            row.check.set_active(True)
            assert "Applied 250.00" in occurrence.totals.get_text()
            occurrence.close_button.emit("clicked")
            assert occurrence.view.closed_early
            assert occurrence.close_button.get_label() == "Reopen occurrence"
            occurrence.close_button.emit("clicked")
            assert not occurrence.view.closed_early
        finally:
            occurrence.destroy()

    def test_a_payment_is_matched_to_a_savings_goal_from_either_side(
        self, app, window, populated_book
    ):
        """The register's window offers the goal without choosing it; Payments… beside the
        goal opens the same match, and spending the target offers to close it."""
        from breadsched.gen.lib import Money, SavingsGoal, Transaction
        from breadsched.gen.lib.savings_goal import goal_key
        from breadsched.gui.dialogs.match_dialog import TransactionMatchWindow

        db, rent_txn, rent_account, _cost = self._book(app, populated_book)
        rent = getattr(rent_account, "handle", rent_account)
        bank = next(split.account for split in rent_txn.splits if split.account != rent)
        today = date.today()
        payment = Transaction.simple(today, "Roofer", rent, bank, "600")
        goal = SavingsGoal("Roof", bank, Money(600), today, today - timedelta(days=30))
        with db.transaction("Goal") as txn:
            db.add_transaction(payment, txn)
            db.add_savings_goal(goal, txn)
        matcher = TransactionMatchWindow(window, db, payment.handle)
        try:
            [leg] = matcher.view.legs
            [offer] = [item for item in leg.candidates if item.goal]
            assert offer.key == goal_key(goal.handle)
            row = matcher.rows.get_row_at_index(0)
            if leg.candidates[0].goal:
                # Nothing planned: the goal has to be chosen.
                row.match.emit("clicked")
                assert "Choose what to match it to" in matcher.status.get_text()
                assert matcher.view.legs[0].unallocated == Money(600)
        finally:
            matcher.destroy()

        dialog = app.on_savings_goals()
        try:
            dialog.edit(goal.handle)
            assert dialog.for_picker.get_selected() == 0
            dialog.for_picker.set_selected(dialog._purchase_accounts.index(rent) + 1)
            assert dialog.save().purchase_account == rent
            occurrence = dialog.match_payments(goal.handle)
            assert "Spent 0.00 · In the jar 600.00" in occurrence.totals.get_text()
            assert not occurrence.close_button.get_visible()
            index = next(
                position
                for position, item in enumerate(occurrence.view.candidates)
                if item.transaction == payment.handle
            )
            occurrence.rows.get_row_at_index(index).check.set_active(True)
            assert "Spent 600.00 · In the jar 0.00" in occurrence.totals.get_text()
            occurrence.close()
            assert dialog._status_of(goal.handle) == "spent"
            alert = dialog.after_matching(goal.handle, "reached")
            assert alert is not None and "Close Roof" in alert.get_message()
            assert dialog.after_matching(goal.handle, "spent") is None
            assert db.get_savings_goal(goal.handle).closed_on is None
        finally:
            dialog.destroy()

    def test_the_menu_and_register_actions_exist(self, app, window, populated_book):
        app.open_book(populated_book)
        assert app.lookup_action("receivables").get_enabled() is True
        assert window.lookup_action("register-track-reimbursable") is not None

    def test_proposed_reimbursements_link_only_when_accepted(self, app, window, populated_book):
        from breadsched.gen.services.receivables import ReceivableStatus, list_receivables
        from breadsched.gui.dialogs.receivables_dialog import ReceivablesDialog

        db, rent_txn, rent, cost = self._book(app, populated_book)
        dialog = ReceivablesDialog(window, db, expense=(rent_txn.handle, cost.handle))
        try:
            dialog.payer_entry.set_text("Acme Insurance")
            receivable = dialog.save()
            refund = self._refund(db, rent)
            dialog.refresh()
            credit = next(s for s in refund.splits if s.account == rent.handle)
            key = (receivable.handle, refund.handle, credit.handle)
            assert list(dialog.proposal_checks) == [key]
            assert db.get_receivable(receivable.handle).reimbursements == []

            dialog.proposal_checks[key].set_active(False)
            assert dialog.accept_selected().linked == 0
            assert db.get_receivable(receivable.handle).reimbursements == []

            dialog.proposal_checks[key].set_active(True)
            assert dialog.accept_selected().linked == 1
            [summary] = list_receivables(db).value
            assert summary.status is ReceivableStatus.PARTIAL
            assert dialog.proposal_checks == {}
        finally:
            dialog.destroy()

    def test_reconciling_the_deposit_account_points_at_proposals(self, app, window, populated_book):
        from breadsched.gui.dialogs.receivables_dialog import ReceivablesDialog
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        db, rent_txn, rent, cost = self._book(app, populated_book)
        dialog = ReceivablesDialog(window, db, expense=(rent_txn.handle, cost.handle))
        dialog.payer_entry.set_text("Acme Insurance")
        dialog.save()
        dialog.destroy()
        checking = db.get_account_by_name("Assets:Checking Account")
        quiet = ReconciliationDialog(window, db, checking)
        assert quiet.reimbursement_note is None
        quiet.destroy()

        self._refund(db, rent)
        reconcile = ReconciliationDialog(window, db, checking)
        try:
            assert reconcile.reimbursement_note.get_text().startswith(
                "1 credit looks like money back"
            )
        finally:
            reconcile.destroy()


class TestTrackFsaClaim:
    """Track as FSA Claim: a register transaction starts an unsaved claim."""

    def _book(self, app, populated_book):
        from breadsched.gen.lib import Account, AccountType, FsaFundingYear

        app.open_book(populated_book)
        db = app.db
        rent_txn = next(t for t in db.iter_transactions() if t.description == "Rent")
        rent = db.get_account_by_name("Expenses:Rent")
        cost = next(s for s in rent_txn.splits if s.account == rent.handle)
        start = date(rent_txn.post_date.year, 1, 1)
        fsa = Account(
            name="Health FSA",
            atype=AccountType.FSA,
            parent=db.get_account_by_name("Assets").handle,
        )
        fsa.fsa.years = [FsaFundingYear(start, date(start.year, 12, 31), Money("1500.00"))]
        with db.transaction("FSA fixture") as txn:
            db.add_account(fsa, txn)
        window_register = db.get_account_by_name("Assets:Checking Account").handle
        return db, rent_txn, cost, fsa, start, window_register

    def test_tracking_opens_a_new_claim_with_inferred_defaults(self, app, window, populated_book):
        db, rent_txn, cost, fsa, start, checking = self._book(app, populated_book)
        window.open_register(checking)
        view = window._views["register"]
        assert view.sheet.select_transaction(rent_txn.handle)
        dialog = view.track_selected_fsa_claim()
        try:
            assert dialog is not None
            assert dialog.get_transient_for() is window
            assert dialog.current is None  # a new claim, not yet saved
            assert list(db.iter_fsa_claims()) == []
            from breadsched.gui.widgets.date_entry import shown_date

            assert dialog.service.get_text() == shown_date(rent_txn.post_date)
            assert dialog.provider.get_text() == "Rent"
            assert [(link.transaction, link.split) for link in dialog.payments.links()] == [
                (rent_txn.handle, cost.handle)
            ]
            [row] = dialog._allocation_rows
            assert row.value().account == fsa.handle
            assert row.value().funding_year_start == start
            assert "nothing is saved until Save claim" in dialog.status.get_text()
            assert "only FSA account" in dialog.status.get_text()
            # A drafted claim is unsaved, so Save claim is available at once.
            assert dialog.save_button.get_sensitive()
            dialog._save(None)
            assert not dialog.save_button.get_sensitive()
            [claim] = list(db.iter_fsa_claims())
            assert [link.split for link in claim.payments] == [cost.handle]
            assert [item.account for item in claim.allocations] == [fsa.handle]
        finally:
            dialog.destroy()
        # Tracking it again shows the claim it is already on.
        again = view.track_selected_fsa_claim()
        try:
            assert again.current is not None and again.current.handle == claim.handle
            assert "Already on the claim" in again.status.get_text()
        finally:
            again.destroy()

    def test_a_transaction_without_an_expense_is_refused_aloud(self, app, window, populated_book):
        from breadsched.gen.lib.account import AccountClass

        db, _rent_txn, _cost, _fsa, _start, checking = self._book(app, populated_book)
        window.open_register(checking)
        view = window._views["register"]
        income = next(
            row
            for row in view.sheet.ledger_rows
            if any(
                db.get_account(split.account).account_class is AccountClass.INCOME
                for split in row.transaction.splits
            )
        )
        assert view.sheet.select_transaction(income.transaction.handle)
        assert view.track_selected_fsa_claim() is None
        assert "starts no claim" in view.entry_status.get_text()
        assert view.entry_status.has_css_class("negative")
        assert list(db.iter_fsa_claims()) == []

    def test_the_command_is_on_the_register_row_menu(self, app, window, populated_book):
        from breadsched.gui.view_catalog import VIEW_ACTIONS

        names = {action.name: action for action in VIEW_ACTIONS["register"]}
        assert names["track-fsa-claim"].row
        assert names["track-fsa-claim"].handler == "track_selected_fsa_claim"


class TestReconcileWindow:
    """#362: a GnuCash-like reconcile window that can stay open while you work."""

    def _card(self, app, populated_book):
        from breadsched.gen.lib import Transaction

        app.open_book(populated_book)
        db = app.db
        card = db.get_account_by_name("Credit Card")
        rent = db.get_account_by_name("Expenses:Rent")
        checking = db.get_account_by_name("Assets:Checking Account")
        made = {
            "Groceries": Transaction.simple(
                date(2030, 1, 5), "Groceries", rent.handle, card.handle, "40"
            ),
            "Fuel": Transaction.simple(date(2030, 1, 9), "Fuel", rent.handle, card.handle, "60"),
            "Payment": Transaction.simple(
                date(2030, 1, 20), "Payment", card.handle, checking.handle, "30"
            ),
            "Late": Transaction.simple(date(2030, 2, 3), "Late", rent.handle, card.handle, "5"),
        }
        with db.transaction("Card activity") as txn:
            for transaction in made.values():
                db.add_transaction(transaction, txn)
        return db, card, rent, made

    def _start(self, window, db, card, ending="70"):
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        dialog = ReconciliationDialog.present_for(window, db, card)
        dialog.statement_date.set_text("2030-01-31")
        dialog.ending_balance.set_text(ending)
        dialog.start_button.emit("clicked")
        return dialog

    def _rows(self, column):
        rows = []
        row = column.list.get_first_child()
        while row is not None:
            rows.append(row)
            row = row.get_next_sibling()
        return rows

    def _row_for(self, dialog, split):
        for column in (dialog.funds_in, dialog.funds_out):
            for row, handle in column.splits.items():
                if handle == split:
                    return column, row
        raise AssertionError(split)

    def test_a_share_account_reconciles_in_shares(self, app, window, populated_book):
        """A fund's statement gives shares: its reconcile window counts shares, with
        the fund's own decimal places and symbol, never what the shares cost."""
        from breadsched.gen.lib import Account, AccountType, Commodity, Split, Transaction

        app.open_book(populated_book)
        db = app.db
        checking = db.get_account_by_name("Assets:Checking Account")
        fund = Commodity(namespace="FUND", mnemonic="TDF2050", fullname="Target", fraction=1000)
        shares = Account(
            name="Target 2050",
            atype=AccountType.INVESTMENT,
            parent=checking.parent,
            commodity=fund.handle,
        )
        with db.transaction("Fund") as txn:
            db.add_commodity(fund, txn)
            db.add_account(shares, txn)
            for when, value, quantity in (
                (date(2030, 1, 5), "250.00", "10.125"),
                (date(2030, 1, 20), "150.00", "4.5"),
            ):
                buy = Transaction(post_date=when, description="Buy")
                buy.add_split(Split(shares.handle, Money(value), quantity=Money(quantity)))
                buy.add_split(Split(checking.handle, -Money(value)))
                db.add_transaction(buy, txn)
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        dialog = ReconciliationDialog.present_for(window, db, shares)
        try:
            # Quick charges and credits are amounts in the book's currency.
            assert dialog.line_rows == []
            assert dialog.ending_balance.get_placeholder_text() == "0.000"
            dialog.statement_date.set_text("2030-01-31")
            dialog.ending_balance.set_text("14.625")
            dialog.start_button.emit("clicked")
            for row in self._rows(dialog.funds_in):
                dialog._checks[dialog.funds_in.splits[row]].set_active(True)
            amounts = sorted(
                row.get_child().get_last_child().get_text() for row in self._rows(dialog.funds_in)
            )
            assert amounts == ["10.125 TDF2050", "4.500 TDF2050"]
            assert dialog.totals.get_text().endswith("Difference 0.000 TDF2050")
            assert "Reconciled 14.625 TDF2050" in dialog.totals.get_text()
            assert dialog.finish.get_sensitive()
            assert dialog.target_entry.get_text() == "14.625"
        finally:
            dialog.destroy()

    def test_the_window_stays_out_of_the_main_windows_way(self, app, window, populated_book):
        """It may go behind the main window (not transient for it), still belongs to the
        application, and closes when the main window does."""
        db, card, _rent, _made = self._card(app, populated_book)
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        dialog = ReconciliationDialog.present_for(window, db, card)
        try:
            assert dialog.get_transient_for() is None
            assert dialog.get_application() is app
            window.emit("close-request")
            assert _spin(lambda: not dialog.get_visible())
        finally:
            dialog.destroy()

    def test_the_statement_date_is_read_as_the_register_reads_dates(
        self, app, window, populated_book
    ):
        from breadsched.gen.engine import reconciliation

        db, card, _rent, _made = self._card(app, populated_book)
        dialog = self._start(window, db, card)
        try:
            dialog.abandon()
            expected = reconciliation.reconciled_balance(db, card.handle, date(2030, 1, 31))
            for typed in ("1/31/30", "1/31/2030", "2030-01-31"):
                dialog.statement_date.set_text(typed)
                assert dialog.starting_balance.get_text() == expected.format(
                    parens_negative=True
                ), typed
        finally:
            dialog.destroy()

    def test_rows_show_the_check_number_and_sort_by_it(self, app, window, populated_book):
        db, card, _rent, made = self._card(app, populated_book)
        numbers = {"Groceries": "1002", "Fuel": "998", "Late": ""}
        with db.transaction("Numbers") as txn:
            for name, num in numbers.items():
                stored = db.get_transaction(made[name].handle)
                stored.num = num
                db.commit_transaction(stored, txn)
        dialog = self._start(window, db, card)
        try:
            column = dialog.funds_out
            column.sort_by("num")
            shown = [_texts(row) for row in self._rows(column) if row in column.splits]
            assert "998" in shown[0] and "1002" in shown[1]
        finally:
            dialog.destroy()

    def test_the_start_page_shows_the_reconciled_starting_balance(
        self, app, window, populated_book
    ):
        from breadsched.gen.engine import reconciliation

        db, card, _rent, _made = self._card(app, populated_book)
        dialog = self._start(window, db, card)
        try:
            assert dialog.get_modal() is False
            dialog.abandon()
            dialog.statement_date.set_text("2030-01-31")
            expected = reconciliation.reconciled_balance(db, card.handle, date(2030, 1, 31))
            assert dialog.starting_balance.get_text() == expected.format(parens_negative=True)
            dialog.statement_date.set_text("not a date")
            assert dialog.starting_balance.get_text() == "—"
        finally:
            dialog.destroy()

    def test_interest_is_added_from_the_start_page_and_starts_checked(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        db, card, rent, _made = self._card(app, populated_book)
        dialog = ReconciliationDialog.present_for(window, db, card)
        try:
            dialog.statement_date.set_text("2030-01-31")
            dialog.entry_account.set_selected(dialog.entry_accounts.index(rent))
            dialog.entry_amount.set_text("2.50")
            # The line opens in the transaction editor, dated on the statement.
            opened = dialog.add_statement_entry()
            assert isinstance(opened, TransactionDialog)
            editor = opened.editor
            assert editor.date_entry.get_text() == "2030-01-31"
            assert editor.description_entry.get_text() == "Interest"
            assert editor.split_values() == [
                (card.handle, -Money("2.50"), ""),
                (rent.handle, Money("2.50"), ""),
            ]
            assert opened.save_button.get_sensitive() is True
            assert editor.save() is True
            assert "Added Interest" in dialog.status.get_text()
            [added] = [t for t in db.iter_transactions() if t.description == "Interest"]
            assert added.split_for(card.handle).value == Money("-2.50")
            dialog.ending_balance.set_text("72.50")
            dialog.start_button.emit("clicked")
            state = dialog._statement()
            interest = added.split_for(card.handle).handle
            assert interest in state.reconciliation.selected_splits
            assert dialog._checks[interest].get_active()
        finally:
            dialog.destroy()

    def test_lines_from_recent_statements_come_back_without_amounts(
        self, app, window, populated_book
    ):
        """#403: the start page offers the lines added before, and one more to type
        into; a remembered line added once is done for this statement."""
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        db, card, rent, _made = self._card(app, populated_book)
        dialog = ReconciliationDialog.present_for(window, db, card)
        try:
            dialog.statement_date.set_text("2030-01-31")
            dialog.entry_description.set_text("Late fee")
            dialog.entry_account.set_selected(dialog.entry_accounts.index(rent))
            dialog.entry_amount.set_text("-25")
            assert dialog.add_statement_entry().editor.save() is True
        finally:
            dialog.destroy()
        dialog = ReconciliationDialog(window, db, card)
        try:
            [row] = dialog.remembered_rows
            assert row.description.get_text() == "Late fee"
            assert dialog.entry_accounts[row.account.get_selected()] == rent
            assert row.amount.get_text() == ""
            # The line to type into is still there, and is not the same line again.
            assert dialog.entry_amount.get_text() == ""
            dialog.statement_date.set_text("2030-02-28")
            row.amount.set_text("-25")
            opened = dialog.add_statement_entry(row)
            assert opened.editor.save() is True
            assert row.add.get_label() == "Added" and not row.add.get_sensitive()
            assert dialog.entry_description.get_sensitive()
            assert len([t for t in db.iter_transactions() if t.description == "Late fee"]) == 2
        finally:
            dialog.destroy()

    def test_a_statement_line_takes_its_own_date_and_any_splits(self, app, window, populated_book):
        """A line need not be dated on the statement, nor have two splits: its editor
        is the transaction editor. One after the statement date is cleared, not checked."""
        from breadsched.gen.lib import ReconcileState
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        db, card, rent, _made = self._card(app, populated_book)
        groceries = db.get_account_by_name("Expenses:Groceries").handle
        dialog = ReconciliationDialog.present_for(window, db, card)
        try:
            dialog.statement_date.set_text("2030-01-31")
            dialog.ending_balance.set_text("70")
            dialog.start_button.emit("clicked")
            dialog.entry_description.set_text("Split fee")
            dialog.entry_account.set_selected(dialog.entry_accounts.index(rent))
            opened = dialog.add_statement_entry()
            editor = opened.editor
            editor.date_entry.set_text("2030-01-15")
            editor.type_line(0, decrease="30")
            editor.type_line(1, increase="20")
            editor.type_line(2, account="Expenses:Groceries")
            assert editor.save() is True, editor.status.get_text()
            [fee] = [t for t in db.iter_transactions() if t.description == "Split fee"]
            assert fee.post_date == date(2030, 1, 15)
            assert {s.account: s.value for s in fee.splits} == {
                card.handle: Money("-30"),
                rent.handle: Money("20"),
                groceries: Money("10"),
            }
            own = fee.split_for(card.handle)
            assert own.reconcile is ReconcileState.CLEARED
            assert own.handle in dialog._statement().reconciliation.selected_splits

            later = dialog.add_statement_entry()
            later.editor.date_entry.set_text("2030-02-03")
            later.editor.description_entry.set_text("After the statement")
            later.editor.type_line(0, decrease="5")
            later.editor.type_line(1, account="Expenses:Groceries", increase="5")
            assert later.editor.save() is True, later.editor.status.get_text()
            [after] = [t for t in db.iter_transactions() if t.description == "After the statement"]
            mine = after.split_for(card.handle)
            assert mine.reconcile is ReconcileState.CLEARED
            assert mine.handle not in dialog._statement().reconciliation.selected_splits
        finally:
            dialog.destroy()

    def test_an_earlier_statement_points_at_reopen(self, app, window, populated_book):
        """#403: starting a statement already reconciled says so and shows Reopen."""
        from breadsched.gen.lib.reconciliation import Reconciliation, ReconciliationStatus
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        db, card, _rent, _made = self._card(app, populated_book)
        last_month_end = date.today().replace(day=1) - timedelta(days=1)
        before_that = last_month_end.replace(day=1) - timedelta(days=1)
        done = Reconciliation(card.handle, before_that, "0", status=ReconciliationStatus.COMPLETED)
        with db.transaction("Statement") as txn:
            db.add_reconciliation(done, txn)
        dialog = ReconciliationDialog(window, db, card)
        try:
            # It proposes a month after that statement: the last month's end.
            assert dialog.statement_date.get_text() == last_month_end.isoformat()
            dialog.statement_date.set_text((before_that - timedelta(days=10)).isoformat())
            dialog.ending_balance.set_text("0")
            dialog.start_button.emit("clicked")
            assert "already reconciled" in dialog.status.get_text()
            assert dialog.reopen_button.has_css_class("attention")
        finally:
            dialog.destroy()

    def test_a_right_click_checks_unchecks_or_edits_in_the_register(
        self, app, window, populated_book
    ):
        """#492: the rows' menu acts on every selected row; editing in the register
        is offered for one row only, and keeps this window and its checks."""
        db, card, _rent, made = self._card(app, populated_book)
        window.present()
        dialog = self._start(window, db, card)
        try:
            groceries = made["Groceries"].split_for(card.handle).handle
            fuel = made["Fuel"].split_for(card.handle).handle
            payment = made["Payment"].split_for(card.handle).handle
            column, groceries_row = self._row_for(dialog, groceries)
            _column, fuel_row = self._row_for(dialog, fuel)
            assert isinstance(column.list.row_menu, Gtk.PopoverMenu)
            assert _menu_labels(column.list.row_menu.get_menu_model()) == {
                "reconcile.check": "Check",
                "reconcile.uncheck": "Uncheck",
                "reconcile.edit-in-register": "Edit in register",
            }
            dialog.click_row(groceries_row, ctrl=True)
            dialog.click_row(fuel_row, ctrl=True)
            # A right-click on a selected row keeps the selection it is part of.
            assert dialog.select_for_menu(fuel_row)
            assert sorted(dialog.selected_splits()) == sorted([groceries, fuel])
            dialog._enable_row_commands()
            enabled = {
                name: dialog.row_actions.lookup_action(name).get_enabled()
                for name in ("check", "uncheck", "edit-in-register")
            }
            assert enabled == {"check": True, "uncheck": True, "edit-in-register": False}
            dialog.row_actions.activate_action("check", None)
            state = dialog._statement()
            assert {groceries, fuel} <= set(state.reconciliation.selected_splits)
            dialog.row_actions.activate_action("uncheck", None)
            assert not {groceries, fuel} & set(dialog._statement().reconciliation.selected_splits)

            # A right-click elsewhere chooses only that row.
            _in, payment_row = self._row_for(dialog, payment)
            assert dialog.select_for_menu(payment_row)
            assert dialog.selected_splits() == [payment]
            dialog._enable_row_commands()
            assert dialog.row_actions.lookup_action("edit-in-register").get_enabled()
            dialog._checks[payment].set_active(True)
            dialog.row_actions.activate_action("edit-in-register", None)
            register = window.shown_register()
            assert register is not None and register.account_handle == card.handle
            assert _spin(
                lambda: (
                    getattr(register.cursor_transaction(), "handle", None) == made["Payment"].handle
                )
            )
            assert dialog.get_visible()
            assert payment in dialog._statement().reconciliation.selected_splits
        finally:
            dialog.destroy()

    def test_statement_lines_are_added_and_removed_with_plus_and_minus(
        self, app, window, populated_book
    ):
        """#492: + adds a line to type into; − removes the chosen line, and a line
        from a recent statement is forgotten so it is not offered again."""
        from breadsched.gen.engine import reconciliation
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        db, card, rent, _made = self._card(app, populated_book)
        dialog = ReconciliationDialog.present_for(window, db, card)
        try:
            dialog.statement_date.set_text("2030-01-31")
            dialog.entry_description.set_text("Late fee")
            dialog.entry_account.set_selected(dialog.entry_accounts.index(rent))
            dialog.entry_amount.set_text("-25")
            assert dialog.add_statement_entry().editor.save() is True
        finally:
            dialog.destroy()
        dialog = ReconciliationDialog(window, db, card)
        try:
            [remembered] = dialog.remembered_rows
            assert len(dialog.line_rows) == 2
            assert not dialog.remove_line_button.get_sensitive()
            added = dialog.add_line()
            assert len(dialog.line_rows) == 3 and added.description.get_text() == ""
            assert dialog.line_list.get_selected_row() is added.holder
            assert dialog.remove_line_button.get_sensitive()
            dialog.remove_line_button.emit("clicked")
            assert added not in dialog.line_rows
            # Choosing a line (as clicking into it does) and −: forgotten in the book.
            dialog.line_list.select_row(remembered.holder)
            dialog.remove_line_button.emit("clicked")
            assert dialog.remembered_rows == []
            assert reconciliation.remembered_lines(db, card.handle) == ()
            assert len([t for t in db.iter_transactions() if t.description == "Late fee"]) == 1
        finally:
            dialog.destroy()
        dialog = ReconciliationDialog(window, db, card)
        try:
            assert dialog.remembered_rows == []
        finally:
            dialog.destroy()

    def test_minus_on_a_line_just_added_forgets_its_account(self, app, window, populated_book):
        """#505: − on the line an entry was typed and added on (not one offered from
        a recent statement) stops the next statement offering a line for the
        entry's account."""
        from breadsched.gen.engine import reconciliation
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        db, card, rent, _made = self._card(app, populated_book)
        dialog = ReconciliationDialog.present_for(window, db, card)
        try:
            dialog.statement_date.set_text("2030-01-31")
            dialog.entry_description.set_text("One-time fee")
            dialog.entry_account.set_selected(dialog.entry_accounts.index(rent))
            dialog.entry_amount.set_text("-25")
            typed = dialog._typing_line()
            assert dialog.add_statement_entry().editor.save() is True
            assert [line[1] for line in reconciliation.remembered_lines(db, card.handle)] == [
                rent.handle
            ]
            dialog.line_list.select_row(typed.holder)
            dialog.remove_line_button.emit("clicked")
            assert typed not in dialog.line_rows
            assert reconciliation.remembered_lines(db, card.handle) == ()
            assert [t for t in db.iter_transactions() if t.description == "One-time fee"]
        finally:
            dialog.destroy()
        dialog = ReconciliationDialog(window, db, card)
        try:
            assert dialog.remembered_rows == []
        finally:
            dialog.destroy()

    def test_starting_with_an_amount_not_added_asks_first(self, app, window, populated_book):
        """#492: an amount typed on a statement line but not added is not lost
        silently: Start asks to go back and add it, or to start without it."""
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        db, card, rent, _made = self._card(app, populated_book)
        dialog = ReconciliationDialog.present_for(window, db, card)
        try:
            dialog.statement_date.set_text("2030-01-31")
            dialog.ending_balance.set_text("70")
            dialog.entry_account.set_selected(dialog.entry_accounts.index(rent))
            dialog.entry_amount.set_text("2.50")
            asked = dialog.start()
            assert isinstance(asked, Gtk.AlertDialog)
            assert "Interest" in asked.get_detail() and "2.50" in asked.get_detail()
            assert asked.get_buttons() == ["Go back", "Start without it"]
            assert dialog.session is None
            assert dialog.start(discard_unadded=True) is None
            assert dialog.session is not None
            assert not [t for t in db.iter_transactions() if t.description == "Interest"]
        finally:
            dialog.destroy()

    def test_funds_in_and_out_are_separate_columns_with_their_own_totals(
        self, app, window, populated_book
    ):
        db, card, _rent, made = self._card(app, populated_book)
        dialog = self._start(window, db, card)
        try:
            payment = made["Payment"].split_for(card.handle).handle
            charges = [made[name].split_for(card.handle).handle for name in ("Groceries", "Fuel")]
            assert self._row_for(dialog, payment)[0] is dialog.funds_in
            assert all(self._row_for(dialog, split)[0] is dialog.funds_out for split in charges)
            for split in (payment, *charges):
                dialog._checks[split].set_active(True)
            assert dialog.funds_in.total.get_text().endswith("30.00")
            assert dialog.funds_out.total.get_text().endswith("100.00")
            assert "Difference 0.00" in dialog.totals.get_text()
            assert dialog.finish.get_sensitive()
        finally:
            dialog.destroy()

    def _finish_card_statement(self, window, db, card, made):
        """Give the card a payment day and account, then reconcile its statement."""
        checking = db.get_account_by_name("Assets:Checking Account")
        with db.transaction("Card terms") as txn:
            card.card.payment_day = 15
            card.card.payment_account = checking.handle
            db.commit_account(card, txn)
        dialog = self._start(window, db, card)
        for name in ("Groceries", "Fuel", "Payment"):
            dialog._checks[made[name].split_for(card.handle).handle].set_active(True)
        dialog.finish.emit("clicked")
        return dialog, checking

    def test_a_finished_card_statement_offers_its_payment(self, app, window, populated_book):
        db, card, _rent, made = self._card(app, populated_book)
        dialog, checking = self._finish_card_statement(window, db, card, made)
        try:
            # The window stays open to offer the payment, due on the next payment day.
            assert dialog.get_visible()
            assert "70.00 is due on 2030-02-15" in dialog.payment_note.get_text()
            assert dialog.footer.get_last_child() is dialog.pay_button
            opened = dialog.pay_statement()
            editor = opened.editor
            assert opened.get_title() == "Pay the statement"
            assert editor.split_values() == [
                (card.handle, Money("70"), ""),
                (checking.handle, -Money("70"), ""),
            ]
            assert editor.save() is True
            assert "the payment due is settled" in dialog.status.get_text()
            assert dialog.pay_button.get_sensitive() is False
            [paid] = [t for t in db.iter_transactions() if t.description.endswith("payment")]
            assert paid.value_for(card.handle) == Money("70")
        finally:
            dialog.destroy()

    @staticmethod
    def _settle():
        """Run what the book's changes queued, as the main loop would."""
        context = GLib.MainContext.default()
        while context.pending():
            context.iteration(False)

    def test_the_payment_offer_stays_until_it_is_answered(self, app, window, populated_book):
        """#518: finishing changes the book, and following that change redrew the
        start page over the payment offer before it could be read."""
        db, card, _rent, made = self._card(app, populated_book)
        dialog, _checking = self._finish_card_statement(window, db, card, made)
        try:
            self._settle()
            assert dialog.payment_note.get_root() is dialog
            assert dialog.pay_button.get_root() is dialog
            # Saving the payment changes the book too: what it settled stays shown.
            assert dialog.pay_statement().editor.save() is True
            self._settle()
            assert dialog.status.get_root() is dialog
            assert "the payment due is settled" in dialog.status.get_text()
        finally:
            dialog.destroy()

    def test_a_reopened_statement_replaces_its_payment_offer(self, app, window, populated_book):
        """The offer is for a finished statement: one reopened elsewhere shows again."""
        db, card, _rent, made = self._card(app, populated_book)
        dialog, _checking = self._finish_card_statement(window, db, card, made)
        try:
            statement = next(iter(db.iter_reconciliations(card.handle)))
            dialog.book.reopen_reconciliation(statement.handle)
            self._settle()
            assert dialog.session == statement.handle
            assert dialog.payment_note.get_root() is None
        finally:
            dialog.destroy()

    def test_a_short_payment_asks_for_the_minimum(self, app, window, populated_book):
        db, card, _rent, made = self._card(app, populated_book)
        dialog, checking = self._finish_card_statement(window, db, card, made)
        try:
            opened = dialog.pay_statement()
            editor = opened.editor
            editor.prefill(
                description="Card payment",
                splits=[(card.handle, Money("20"), ""), (checking.handle, -Money("20"), "")],
            )
            # Short of the statement: nothing is saved until the minimum is given.
            assert editor.save() is False
            assert "minimum payment" in editor.status.get_text()
            minimum_window, entry, save = dialog.minimum_window
            assert minimum_window.get_title() == "Minimum payment"
            entry.set_text("25")
            save.emit("clicked")
            assert "below the minimum payment" in dialog.status.get_text()
            assert "50.00 of the statement is still due" in dialog.status.get_text()
            statement = next(iter(db.iter_reconciliations(card.handle)))
            assert db.get_reconciliation(statement.handle).minimum_payment == Money("25")
        finally:
            dialog.destroy()

    def test_several_selected_rows_are_checked_and_unchecked_together(
        self, app, window, populated_book
    ):
        db, card, _rent, made = self._card(app, populated_book)
        dialog = self._start(window, db, card)
        try:
            charges = [made[name].split_for(card.handle).handle for name in ("Groceries", "Fuel")]
            for split in charges:
                column, row = self._row_for(dialog, split)
                column.list.select_row(row)
            undo_depth = len(db.undo_stack)
            dialog.check_selected(True)
            assert len(db.undo_stack) == undo_depth + 1
            selected = set(dialog._statement().reconciliation.selected_splits)
            assert set(charges) <= selected
            assert all(dialog._checks[split].get_active() for split in charges)
            dialog.check_selected(False)
            assert not set(charges) & set(dialog._statement().reconciliation.selected_splits)
            dialog.funds_out.list.unselect_all()
            dialog.check_selected(True)
            assert "Select rows first" in dialog.status.get_text()
        finally:
            dialog.destroy()

    def test_later_entries_are_listed_below_a_heading_and_shaded(self, app, window, populated_book):
        db, card, _rent, made = self._card(app, populated_book)
        dialog = self._start(window, db, card)
        try:
            late = made["Late"].split_for(card.handle).handle
            column, row = self._row_for(dialog, late)
            assert row.has_css_class("after-statement")
            assert not dialog._checks[late].get_active()
            rows = self._rows(column)
            heading = rows[rows.index(row) - 1]
            assert heading.get_child().get_text() == "After 2030-01-31"
            assert not heading.get_selectable()
            # Every row above the heading is dated on or before the statement.
            assert all(
                not item.has_css_class("after-statement") for item in rows[: rows.index(heading)]
            )
        finally:
            dialog.destroy()

    def test_the_window_follows_changes_made_elsewhere(self, app, window, populated_book):
        from breadsched.gen.lib import Transaction
        from breadsched.gen.services import ReconciliationAction, cancel_reconciliation
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        db, card, rent, made = self._card(app, populated_book)
        dialog = self._start(window, db, card)
        try:
            # One window per account: Reconcile brings this one forward.
            assert ReconciliationDialog.present_for(window, db, card) is dialog
            missed = Transaction.simple(
                date(2030, 1, 15), "Missed bill", rent.handle, card.handle, "9"
            )
            with db.transaction("Missed bill") as txn:
                db.add_transaction(missed, txn)
            assert _spin(lambda: missed.split_for(card.handle).handle in dialog._checks)
            column, row = self._row_for(dialog, made["Fuel"].split_for(card.handle).handle)
            column.list.select_row(row)
            editor = dialog.edit_transaction()
            assert isinstance(editor, TransactionDialog)
            assert editor.get_transient_for() is dialog
            editor.destroy()
            creator = dialog.new_transaction()
            assert creator.editor.default_account == card.handle
            creator.destroy()
            cancel_reconciliation(db, ReconciliationAction(dialog.session))
            assert _spin(lambda: dialog.session is None)
            assert dialog.start_button.get_parent() is not None
        finally:
            dialog.destroy()

    def test_a_click_checks_one_row_and_selects_only_it_in_both_lists(
        self, app, window, populated_book
    ):
        # #375: a selected Funds In row stayed selected when a Funds Out row was
        # clicked, so Edit Transaction always opened the deposit. #374: one click
        # checks, Ctrl or Shift only selects.
        db, card, _rent, made = self._card(app, populated_book)
        dialog = self._start(window, db, card)
        try:
            payment = made["Payment"].split_for(card.handle).handle
            groceries, fuel = (
                made[name].split_for(card.handle).handle for name in ("Groceries", "Fuel")
            )
            _in, payment_row = self._row_for(dialog, payment)
            _out, groceries_row = self._row_for(dialog, groceries)
            _out, fuel_row = self._row_for(dialog, fuel)
            dialog.click_row(payment_row)
            assert dialog._checks[payment].get_active()
            assert dialog.selected_splits() == [payment]
            dialog.click_row(groceries_row)
            assert dialog._checks[groceries].get_active()
            assert dialog.selected_splits() == [groceries]
            assert payment in dialog._statement().reconciliation.selected_splits
            dialog.click_row(payment_row, ctrl=True)
            assert dialog._checks[payment].get_active()
            assert set(dialog.selected_splits()) == {payment, groceries}
            dialog.click_row(fuel_row, shift=True)
            assert not dialog._checks[fuel].get_active()
            assert set(dialog.funds_out.selected_splits()) == {groceries, fuel}
            dialog.click_row(groceries_row)
            assert not dialog._checks[groceries].get_active()
            assert dialog.selected_splits() == [groceries]
            # A keyboard move in the other list empties this one.
            dialog.funds_in.list.select_row(payment_row)
            assert dialog.selected_splits() == [payment]
        finally:
            dialog.destroy()

    def test_each_list_sorts_by_a_column_and_keeps_checks(self, app, window, populated_book):
        """#377: Date, Description, Amount, or checked order a list, either way."""
        db, card, _rent, made = self._card(app, populated_book)
        dialog = self._start(window, db, card)
        try:
            split = {name: made[name].split_for(card.handle).handle for name in made}

            ours = set(split.values())

            def order(column):
                # The book's own earlier card entries are left out of the comparison.
                shown = [column.splits.get(row) for row in self._rows(column)]
                return [item for item in shown if item is None or item in ours]

            out = dialog.funds_out
            # Date order, and the entry after the statement below its heading.
            assert order(out) == [split["Groceries"], split["Fuel"], None, split["Late"]]
            assert out.sort_buttons["date"].get_label() == "Date ▲"
            out.sort_buttons["amount"].emit("clicked")
            assert order(out) == [split["Groceries"], split["Fuel"], None, split["Late"]]
            out.sort_buttons["amount"].emit("clicked")
            assert out.sort_buttons["amount"].get_label() == "Amount ▼"
            assert out.sort_buttons["date"].get_label() == "Date"
            assert order(out) == [split["Fuel"], split["Groceries"], None, split["Late"]]
            # Checks and the selection survive a new order.
            _out, fuel_row = self._row_for(dialog, split["Fuel"])
            dialog.click_row(fuel_row)
            out.sort_buttons["description"].emit("clicked")
            assert order(out) == [split["Fuel"], split["Groceries"], None, split["Late"]]
            assert dialog._checks[split["Fuel"]].get_active()
            assert dialog.selected_splits() == [split["Fuel"]]
            out.sort_buttons["description"].emit("clicked")
            assert order(out) == [split["Groceries"], split["Fuel"], None, split["Late"]]
            out.sort_buttons["checked"].emit("clicked")
            assert order(out) == [split["Fuel"], split["Groceries"], None, split["Late"]]
            # The other list keeps its own order.
            assert dialog.funds_in.sort == "date"
            # A change to the book refills the list in the chosen order.
            dialog.refresh()
            assert order(out) == [split["Fuel"], split["Groceries"], None, split["Late"]]
        finally:
            dialog.destroy()

    def test_a_double_click_edits_the_row_and_leaves_its_check(self, app, window, populated_book):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        db, card, _rent, made = self._card(app, populated_book)
        dialog = self._start(window, db, card)
        try:
            payment = made["Payment"].split_for(card.handle).handle
            fuel = made["Fuel"].split_for(card.handle).handle
            _in, payment_row = self._row_for(dialog, payment)
            _out, fuel_row = self._row_for(dialog, fuel)
            dialog.click_row(payment_row)
            dialog.click_row(fuel_row)
            assert dialog._checks[fuel].get_active()
            editor = dialog.click_row(fuel_row, 2)
            assert isinstance(editor, TransactionDialog)
            assert editor.transaction.handle == made["Fuel"].handle
            assert not dialog._checks[fuel].get_active()
            editor.destroy()
            # Edit Transaction opens the row clicked last, not the first selected.
            dialog.click_row(payment_row)
            dialog.click_row(fuel_row, ctrl=True)
            assert set(dialog.selected_splits()) == {payment, fuel}
            editor = dialog.edit_transaction()
            assert editor.transaction.handle == made["Fuel"].handle
            editor.destroy()
        finally:
            dialog.destroy()

    def test_postpone_keeps_the_checks_and_abandon_changes_nothing(
        self, app, window, populated_book
    ):
        from breadsched.gen.engine import reconciliation
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog

        db, card, _rent, made = self._card(app, populated_book)
        dialog = self._start(window, db, card)
        fuel = made["Fuel"].split_for(card.handle).handle
        dialog._checks[fuel].set_active(True)
        session = dialog.session
        dialog.close()  # Postpone
        resumed = ReconciliationDialog.present_for(window, db, card)
        try:
            assert resumed is not dialog and resumed.session == session
            assert resumed._checks[fuel].get_active()
            before = {t.handle: t.serialize() for t in db.iter_transactions()}
            assert resumed.abandon()
            assert reconciliation.open_for_account(db, card.handle) is None
            assert {t.handle: t.serialize() for t in db.iter_transactions()} == before
            assert resumed.start_button.get_parent() is not None
        finally:
            resumed.destroy()


class TestViewSpecificChrome:
    """#182: the toolbar and Actions menu are arranged around the current view."""

    def _visible_icons(self, window):
        return [key for key, button in window.view_buttons.items() if button.get_visible()]

    def test_the_current_view_has_no_icon_and_is_named_beside_its_commands(
        self, app, window, populated_book
    ):
        from breadsched.gui.view_catalog import TOOLBAR_VIEWS
        from breadsched.gui.viewmanager import CATEGORIES

        app.open_book(populated_book)
        for key, label, _icon in CATEGORIES:
            window.show_category(key)
            assert self._visible_icons(window) == [k for k in TOOLBAR_VIEWS if k != key]
            assert window.view_title.get_label() == label
            assert window.view_heading.get_visible()

    def _assert_toolbar_for(self, window, key, label):
        from breadsched.gui.view_catalog import TOOLBAR_VIEWS, VIEW_ACTIONS

        assert window.view_title.get_label() == label
        assert window.current_category == key
        assert self._visible_icons(window) == [k for k in TOOLBAR_VIEWS if k != key]
        tools = []
        child = window.view_tools.get_first_child()
        while child is not None:
            tools.append(child.get_action_name())
            child = child.get_next_sibling()
        assert len(tools) == len([item for item in VIEW_ACTIONS.get(key, ()) if item.toolbar])

    def test_choosing_a_tab_arranges_the_toolbar_around_its_view(self, app, window, populated_book):
        """#491: going from a register tab to a Projection tab, or back, left the
        toolbar named and arranged for the view that was left."""
        from breadsched.api.local import book_server

        app.open_book(populated_book)
        accounts = [
            record.account.handle
            for record in book_server(window.db).accounts()
            if not record.account.is_root and not record.account.placeholder
        ]
        window.open_register(accounts[0])
        window.open_register_tab(accounts[1])
        window.show_category("projection")
        window.open_projection_tab(None)
        tabs = {(tab.key, tab.view is None): tab for tab in window._tabs}
        first_register, second_register = (t for t in window._tabs if t.key == "register")
        scenario = next(t for t in window._tabs if t.key == "projection" and t.view is not None)
        order = [
            (first_register, "register", "Register"),
            (scenario, "projection", "Projection"),
            (second_register, "register", "Register"),
            (tabs[("projection", True)], "projection", "Projection"),
            (first_register, "register", "Register"),
            (tabs[("dashboard", True)], "dashboard", "Dashboard"),
            (scenario, "projection", "Projection"),
        ]
        for tab, key, label in order:
            tab.button.emit("clicked")
            assert tab.current
            self._assert_toolbar_for(window, key, label)

    def test_the_toolbar_follows_the_page_on_screen_however_it_got_there(
        self, app, window, populated_book
    ):
        """The toolbar is arranged by what the window shows, not by each way of
        switching, so a switch that stops part way still leaves it right."""
        app.open_book(populated_book)
        window.show_category("register")
        projection = window.open_projection_tab(None)
        window.show_category("accounts")
        window.stack.set_visible_child(projection)
        self._assert_toolbar_for(window, "projection", "Projection")
        window.stack.set_visible_child(window.register_stack)
        self._assert_toolbar_for(window, "register", "Register")
        window.stack.set_visible_child_name("accounts")
        self._assert_toolbar_for(window, "accounts", "Accounts")

    def test_the_view_icons_come_before_the_view_name_and_commands(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        window.show_category("accounts")
        order = []
        child = window.toolbar.get_first_child()
        while child is not None:
            order.append(child)
            child = child.get_next_sibling()
        # #361: the view icons, then the bold view name, then the view's commands.
        assert order.index(window.view_buttons["dashboard"]) < order.index(window.view_heading)
        assert order.index(window.view_heading) < order.index(window.view_tools)

    def _sections(self, app):
        menubar = app.get_menubar()
        actions = next(
            menubar.get_item_link(index, "submenu")
            for index in range(menubar.get_n_items())
            if menubar.get_item_attribute_value(index, "label", None).get_string() == "_Actions"
        )
        sections = []
        for index in range(actions.get_n_items()):
            label = actions.get_item_attribute_value(index, "label", None)
            sections.append(
                (label.get_string() if label else None, actions.get_item_link(index, "section"))
            )
        return sections

    def test_the_actions_menu_lists_the_current_views_commands_first(
        self, app, window, populated_book
    ):
        from breadsched.gui.viewmanager import VIEW_ACTIONS, view_action_name

        app.open_book(populated_book)
        window.show_category("scheduled")
        sections = self._sections(app)
        label, first = sections[0]
        assert label == "Scheduled"
        assert _menu_actions(first) == [
            item.app_action or f"win.{view_action_name('scheduled', item)}"
            for item in VIEW_ACTIONS["scheduled"]
            if not (item.toggle or item.report)
        ]
        # Review Due is Scheduled's own: the commands that work anywhere leave it out.
        assert "app.post-scheduled" not in _menu_actions(sections[1][1])
        others = _menu_actions(sections[-1][1])
        assert not any(action.startswith("win.scheduled-") for action in others)
        assert "win.plan-new-scenario" in others
        # A command on a row is listed under its own view only.
        assert "win.register-edit-transaction" not in others

        window.show_category("plan")
        label, first = self._sections(app)[0]
        assert label == "Plan" and "win.plan-new-scenario" in _menu_actions(first)
        assert "win.scheduled-new-scheduled" in _menu_actions(self._sections(app)[-1][1])

    def test_the_actions_menu_is_not_rebuilt_under_an_open_submenu(
        self, app, window, populated_book
    ):
        """#229: opening Other Views moved focus to its popover, toggling the window's
        is-active; the menu was then rebuilt for the same view, destroying the open
        submenu, and GTK crashed. Only a change of view rebuilds the menu now."""
        app.open_book(populated_book)
        window.show_category("register")
        changes = []
        app.actions_menu.menu.connect("items-changed", lambda *args: changes.append(args))
        # What an is-active change does, for the view already shown.
        window._share_view_actions()
        app.show_view_actions("register")
        assert changes == []
        window.show_category("plan")
        assert changes
        assert self._sections(app)[0][0] == "Plan"


class TestBackgroundRedraw:
    """#389: slow views are calculated from a snapshot while the window stays usable."""

    def test_a_hidden_plan_tab_is_drawn_in_the_background(self, app, window, populated_book):
        from breadsched.gen.lib import Transaction

        app.open_book(populated_book)
        window.show_category("plan")
        window.show_category("accounts")
        assert window.snapshot_reader is not None
        plan = window._views["plan"]
        drawn: list[str] = []
        original_refresh = type(plan).refresh
        plan.refresh = lambda: (drawn.append("in place"), original_refresh(plan))[-1]
        # A change while Plan is hidden is read again in the background soon after.
        checking = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        with app.db.transaction("Rent") as txn:
            app.db.add_transaction(
                Transaction.simple(date.today(), "Rent", rent.handle, checking.handle, "9"), txn
            )
        assert _spin(lambda: window._prefill_source is None and not window.snapshot_reader.busy)
        assert window.wait_for_background()
        assert plan.is_current()
        # Switching to it shows it at once: nothing is calculated then.
        window.show_category("plan")
        assert drawn == []
        assert not plan.updating_label.get_visible()

    def test_apply_calculates_the_plan_in_the_background(self, app, window, populated_book):
        """Apply calculated the Plan in place, freezing the window until it was done. A
        second Apply while the first is read is shown too, not dropped."""
        app.open_book(populated_book)
        window.present()
        assert _spin(window.get_mapped)
        window.show_category("plan")
        plan = window._views["plan"]
        assert _spin(plan.get_mapped)
        assert _spin(lambda: window._prefill_source is None and not window.snapshot_reader.busy)
        assert window.wait_for_background()
        drawn: list[str] = []
        plan.refresh = lambda: drawn.append("in place")
        before = plan._report
        groupings = list(ReportingPeriod)
        plan.period.set_selected(groupings.index(ReportingPeriod.QUARTER))
        plan.apply_button.emit("clicked")
        assert plan.refreshing_in_background and plan._report is before
        plan.period.set_selected(groupings.index(ReportingPeriod.BIWEEK))
        plan.measure.set_selected(3)
        plan.apply_button.emit("clicked")
        assert _spin(lambda: plan._report.activity.period is ReportingPeriod.BIWEEK)
        assert window.wait_for_background()
        assert plan._report.activity.period is ReportingPeriod.BIWEEK
        assert plan._measure().value == "expected"
        assert drawn == [] and plan.is_current()

    def test_a_long_plan_by_weeks_is_refused_before_it_is_applied(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        window.show_category("plan")
        plan = window._views["plan"]
        plan.period.set_selected(list(ReportingPeriod).index(ReportingPeriod.WEEK))
        assert plan.apply_button.get_sensitive()
        plan.end_year.set_value(date.today().year + 6)
        assert not plan.apply_button.get_sensitive()
        assert "about three years" in plan.control_status.get_text()
        plan.period.set_selected(list(ReportingPeriod).index(ReportingPeriod.MONTH))
        assert plan.apply_button.get_sensitive()

    def test_the_shown_plan_keeps_its_report_while_it_updates(self, app, window, populated_book):
        from breadsched.gen.lib import Transaction

        app.open_book(populated_book)
        window.present()
        assert _spin(window.get_mapped)
        window.show_category("plan")
        plan = window._views["plan"]
        assert _spin(plan.get_mapped)
        before = plan._report
        assert before is not None
        checking = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        with app.db.transaction("Rent") as txn:
            app.db.add_transaction(
                Transaction.simple(date.today(), "Rent", rent.handle, checking.handle, "9"), txn
            )
        assert _spin(lambda: plan.refreshing_in_background)
        # The old report stays on screen, marked as updating, until the new one is in.
        assert plan._report is before and plan.updating_label.get_visible()
        assert window.wait_for_background()
        assert plan._report is not before and not plan.updating_label.get_visible()
        assert plan.is_current()

    def test_the_fsa_dashboard_loads_in_the_background_and_greys_stale_figures(
        self, app, window, populated_book, monkeypatch
    ):
        """Opening the FSA Dashboard read everything in place, long enough on a large
        book to bring up the not-responding prompt; switching back left old figures
        live with no sign they were being replaced. It now loads in the background,
        saying so, and greys the figures while they are read again."""
        from breadsched.gen.lib import Transaction
        from breadsched.gui.views.fsa_dashboard import FsaDashboardView

        app.open_book(populated_book)
        window.present()
        assert _spin(window.get_mapped)
        assert _spin(lambda: window._prefill_source is None and not window.snapshot_reader.busy)
        window.wait_for_background()
        assert "fsa-dashboard" not in window._views  # made when first shown
        drawn: list[str] = []
        original = FsaDashboardView.refresh
        monkeypatch.setattr(
            FsaDashboardView, "refresh", lambda self: (drawn.append("in place"), original(self))
        )
        window.show_category("fsa-dashboard")
        view = window._views["fsa-dashboard"]
        assert drawn == []  # nothing read on GTK's loop
        assert view.updating_label.get_visible()
        assert view.updating_label.get_label() == "Loading…"
        assert window.wait_for_background()
        assert _spin(lambda: not view.refreshing_in_background)
        assert not view.updating_label.get_visible() and view.content.get_sensitive()
        assert view.is_current() and drawn == []

        # A change while another view is shown: back on it, the old figures are
        # greyed under "Updating…" until the new ones are in.
        window.show_category("accounts")
        checking = app.db.get_account_by_name("Assets:Checking Account")
        rent = app.db.get_account_by_name("Expenses:Rent")
        with app.db.transaction("Rent") as txn:
            app.db.add_transaction(
                Transaction.simple(date.today(), "Rent", rent.handle, checking.handle, "9"), txn
            )
        window.wait_for_background()
        view._stale = True  # out of date again, whatever was prefilled meanwhile
        window.show_category("fsa-dashboard")
        assert _spin(lambda: view.refreshing_in_background)
        assert view.updating_label.get_label() == "Updating…"
        assert not view.content.get_sensitive()
        assert window.wait_for_background()
        assert _spin(lambda: not view.refreshing_in_background)
        assert view.content.get_sensitive() and drawn == []

    def test_restored_registers_are_read_in_the_background(
        self, app, window, populated_book, tmp_path, monkeypatch
    ):
        """Hidden register tabs are filled off GTK's loop; switching reads nothing."""
        from breadsched.gui import register_sheet

        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        card = app.db.get_account_by_name("Credit Card").handle
        window.open_register(checking)
        window.open_register(card)
        window.show_category("accounts")
        other = tmp_path / "other.breadsched"
        shutil.copyfile(populated_book, other)
        app.open_book(str(other))
        app.open_book(populated_book)
        registers = [tab for tab in window._tabs if tab.key == "register"]
        assert [tab.view.sheet for tab in registers] == [None, None]
        assert window.wait_for_background()
        assert all(tab.view.sheet is not None and tab.view.is_current() for tab in registers)
        # Drawn from the server's view, the same rows a direct read gives.
        sheet = registers[0].view.sheet
        direct = register_sheet.RegisterSheet(app.db, checking)
        assert [row.transaction.handle for row in sheet.ledger_rows] == [
            row.transaction.handle for row in direct.ledger_rows
        ]
        assert [row.running for row in sheet.ledger_rows] == [
            row.running for row in direct.ledger_rows
        ]
        assert sheet.account_names == direct.account_names
        built: list[str] = []
        original = register_sheet.RegisterSheet.__init__

        def counting(sheet, db, account, *args, **kwargs):
            built.append(account)
            original(sheet, db, account, *args, **kwargs)

        monkeypatch.setattr(register_sheet.RegisterSheet, "__init__", counting)
        window._on_tab_clicked(registers[1])
        assert built == []
        assert window._views["register"].sheet.account == card

    def test_the_accounts_view_is_valued_through_the_server_in_the_background(
        self, app, window, populated_book
    ):
        """#389, #358: Accounts reads one chart; hidden, it is read off GTK's loop."""
        from breadsched.api.local import book_server
        from breadsched.gen.lib import Transaction

        app.open_book(populated_book)
        window.show_category("accounts")
        view = window._views["accounts"]
        chart = book_server(app.db).chart(include_hidden=True)
        assert set(view._lines) == {line.record.account.handle for line in chart}
        checking = app.db.get_account_by_name("Assets:Checking Account")
        line = view._lines[checking.handle]
        assert view._format_balance(checking) == line.balance.format(parens_negative=True)
        cards = []
        child = view.summary.get_first_child()
        while child is not None:
            cards.append(child.get_first_child().get_label())
            child = child.get_next_sibling()
        assert cards == ["Cash on hand", "Assets", "Liabilities", "Net worth"]
        # Hidden, a change is read again in the background, not when shown.
        window.show_category("dashboard")
        rent = app.db.get_account_by_name("Expenses:Rent")
        with app.db.transaction("Rent") as txn:
            app.db.add_transaction(
                Transaction.simple(date.today(), "Rent", rent.handle, checking.handle, "9"), txn
            )
        assert _spin(lambda: window._prefill_source is None)
        assert window.wait_for_background()
        assert view.is_current()
        assert view._lines[checking.handle].balance == line.balance - 9

    def test_the_snapshot_reader_reads_each_revision_once_and_reports_failures(
        self, populated_book
    ):
        from breadsched.gen.db.sqlite import DbSQLite
        from breadsched.gui.background import SnapshotReader

        db = DbSQLite()
        db.load(populated_book)
        reader = SnapshotReader(db.path)
        answers: list[object] = []
        books: list[int] = []

        def read(book):
            books.append(id(book))
            return book.find_account("Assets:Checking Account").name

        def answer(result, error):
            answers.append(error if error is not None else result)

        try:
            reader.submit(db.revision(), read, answer)
            reader.submit(db.revision(), read, answer)
            assert reader.wait()
            assert answers == ["Checking Account", "Checking Account"]
            assert books[0] == books[1]  # one snapshot served both
            with db.transaction("Rename") as txn:
                account = db.get_account_by_name("Assets:Checking Account")
                account.name = "Everyday"
                db.commit_account(account, txn)
            reader.submit(
                db.revision(), lambda book: book.find_account("Assets:Everyday").name, answer
            )

            def broken(_book):
                raise RuntimeError("no such report")

            reader.submit(db.revision(), broken, answer)
            assert reader.wait()
            assert answers[2] == "Everyday"
            assert isinstance(answers[3], RuntimeError)
        finally:
            reader.close()
            db.close()


class TestTabs:
    """#183: opened views and each open register account are tabs below the toolbar."""

    def _accounts(self, app):
        checking = app.db.get_account_by_name("Assets:Checking Account")
        card = app.db.get_account_by_name("Credit Card")
        return checking.handle, card.handle

    def test_views_and_registers_open_as_tabs(self, app, window, populated_book):
        app.open_book(populated_book)
        checking, card = self._accounts(app)
        assert window.tabs == [("dashboard", "Dashboard")]
        window.show_category("accounts")
        window.open_register(checking)
        first = window._views["register"]
        window.open_register(card)
        second = window._views["register"]
        assert first is not second
        assert (first.account_handle, second.account_handle) == (checking, card)
        assert window.tabs == [
            ("dashboard", "Dashboard"),
            ("accounts", "Accounts"),
            ("register", "Checking Account"),
            ("register", "Credit Card"),
        ]
        # Reopening an account's register returns to its tab.
        window.open_register(checking)
        assert window._views["register"] is first
        assert len(window.tabs) == 4
        assert window.stack.get_visible_child_name() == "register"
        assert [tab.current for tab in window._tabs] == [False, False, True, False]

    def test_new_tab_opens_another_register_from_the_register(self, app, window, populated_book):
        """#228: a second register tab can be opened from the register itself."""
        app.open_book(populated_book)
        checking, card = self._accounts(app)
        window.open_register(checking)
        first = window._views["register"]
        window.lookup_action("register-new-tab").activate(None)
        second = window._views["register"]
        assert second is not first and len(window._registers) == 2
        # It shows an account with no tab yet; its picker moves it anywhere.
        assert second.account_handle not in (None, checking)
        assert [key for key, _title in window.tabs].count("register") == 2
        # A tab can show an account another tab already shows.
        again = window.open_register_tab(checking)
        assert again.account_handle == checking and len(window._registers) == 3
        assert first.account_handle == checking

    def test_choosing_a_register_tab_puts_the_keyboard_in_it(self, app, window, populated_book):
        # #331: the keyboard stayed with the tab until the register was clicked.
        app.open_book(populated_book)
        checking, card = self._accounts(app)
        window.present()
        assert _spin(window.get_mapped)
        window.open_register(checking)
        first = window._views["register"]
        window.open_register(card)
        for tab in window._tabs:
            assert tab.button.get_focus_on_click() is False
        window._tabs[-1].button.grab_focus()
        window._on_tab_clicked(window._tabs[-2])

        def in_editor() -> bool:
            focus = window.get_focus()
            return focus is not None and focus.is_ancestor(first.grid.editor)

        # focus_entry waits up to a second for the grid to be sized, which a busy
        # CI display can need; a fixed 0.3 s wait failed there.
        assert _spin(in_editor, 3.0)

    def test_keyboard_shortcuts_step_close_tabs_and_find(
        self, app, window, populated_book, monkeypatch
    ):
        app.open_book(populated_book)
        checking, card = self._accounts(app)
        window.present()
        assert _spin(window.get_mapped)
        window.open_register(checking)
        window.open_register(card)
        accels = app.get_accels_for_action
        assert accels("win.next-tab") == ["<Control>Page_Down"]
        assert accels("win.previous-tab") == ["<Control>Page_Up"]
        assert accels("win.close-tab") == ["<Control>w"]
        assert accels("win.find") == ["<Control>f"]
        window.activate_action("win.previous-tab", None)
        assert window._views["register"].account_handle == checking
        window.activate_action("win.next-tab", None)
        register = window._views["register"]
        assert register.account_handle == card

        def in_register() -> bool:
            focus = window.get_focus()
            return focus is not None and focus.is_ancestor(register.grid.editor)

        assert _spin(in_register)
        # Ctrl+F opens Find and replace on the shown register's account (#512).
        found = []
        monkeypatch.setattr(app, "on_find_transactions", lambda **given: found.append(given))
        window.activate_action("win.find", None)
        window.activate_action("win.replace", None)
        assert [(item["account"], item["replacing"]) for item in found] == [
            (card, False),
            (card, True),
        ]
        count = len(window.tabs)
        window.activate_action("win.close-tab", None)
        assert len(window.tabs) == count - 1

    def test_each_register_tab_keeps_its_own_place(self, app, window, populated_book):
        app.open_book(populated_book)
        checking, card = self._accounts(app)
        window.open_register(checking)
        first = window._views["register"]
        first.sheet.column = "description"
        first.sheet.set_text("Half typed")
        window.open_register(card)
        # Switching tabs never discards another register's typing.
        window._on_tab_clicked(window._tabs[-2])
        assert window._views["register"] is first
        assert first.sheet.draft.description == "Half typed"

    def test_closing_tabs_selects_a_neighbour_and_asks_about_typing(
        self, app, window, populated_book, monkeypatch
    ):
        app.open_book(populated_book)
        checking, card = self._accounts(app)
        window.open_register(checking)
        window.open_register(card)
        card_tab = window._tabs[-1]
        asked = []
        register = card_tab.register
        register.sheet.column = "description"
        register.sheet.set_text("Unsaved")
        monkeypatch.setattr(register, "confirm_leave", lambda proceed: asked.append(proceed))
        window.close_tab(card_tab)
        assert len(asked) == 1 and card_tab in window._tabs
        asked[0]()
        assert card_tab not in window._tabs and register not in window._registers
        assert window._views["register"].account_handle == checking
        assert window.stack.get_visible_child_name() == "register"

        for tab in list(window._tabs):
            window.close_tab(tab)
        # Closing the last tab returns to the Dashboard.
        assert window.tabs == [("dashboard", "Dashboard")]
        assert window.stack.get_visible_child_name() == "dashboard"

    def test_a_new_book_starts_with_fresh_tabs(self, app, window, populated_book, tmp_path):
        other = tmp_path / "other.breadsched"
        shutil.copyfile(populated_book, other)
        app.open_book(populated_book)
        checking, _card = self._accounts(app)
        window.open_register(checking)
        app.open_book(str(other))
        assert window.tabs == [("dashboard", "Dashboard")]
        assert window._registers == []

    def _scenario(self, app, name):
        from breadsched.gen.lib import Scenario

        scenario = Scenario(name=name, start=date(2026, 1, 1), years=3)
        with app.db.transaction("Add scenario") as txn:
            app.db.add_scenario(scenario, txn)
        return scenario.handle

    def test_each_scenario_can_have_a_projection_tab(self, app, window, populated_book):
        app.open_book(populated_book)
        handle = self._scenario(app, "Early retirement")
        window.show_category("projection")
        main = window._views["projection"]
        main.open_in_new_tab()
        base_tab = window._projections[0]
        assert base_tab.pinned and base_tab.scenario_handle is None
        window.open_projection_tab(handle)
        retire = window._projections[1]
        assert window.stack.get_visible_child() is retire
        assert window.tabs[-2:] == [
            ("projection", "Projection: Base scenario"),
            ("projection", "Projection: Early retirement"),
        ]
        # The toolbar's actions act on the scenario tab shown.
        assert window._view_for_action("projection") is retire
        # Choosing a scenario in Plan moves the main Projection, not the tabs.
        from breadsched.gui.planning_context import select_scenario

        select_scenario(window, handle)
        assert main.scenario_handle == handle
        assert base_tab.scenario_handle is None
        # A scenario tab's own choice retitles it and leaves Plan alone.
        select_scenario(window, None)
        base_tab.scenario_picker.set_selected(1)
        assert base_tab.scenario_handle == handle
        assert window._tab_for("projection", base_tab).title == "Projection: Early retirement"
        assert main.scenario_handle is None
        # Opening a scenario that already has a tab switches to it.
        assert window.open_projection_tab(handle) is base_tab
        window.close_tab(window._tab_for("projection", retire))
        assert retire not in window._projections
        assert retire.get_parent() is None

    def test_reopening_a_book_restores_its_tabs(self, app, window, populated_book, tmp_path):
        app.open_book(populated_book)
        checking, card = self._accounts(app)
        handle = self._scenario(app, "Sabbatical")
        window.show_category("plan")
        window.open_register(checking)
        window.open_register(card)
        window.open_projection_tab(handle)
        # The Dashboard is pinned first: it cannot be closed.
        window.close_tab(window._tabs[0])
        assert window._tabs[0].pinned and window._tabs[0].close.get_visible() is False
        window._on_tab_clicked(window._tabs[2])
        expected = list(window.tabs)
        assert expected == [
            ("dashboard", "Dashboard"),
            ("plan", "Plan"),
            ("register", "Checking Account"),
            ("register", "Credit Card"),
            ("projection", "Projection: Sabbatical"),
        ]
        other = tmp_path / "other.breadsched"
        shutil.copyfile(populated_book, other)
        app.open_book(str(other))
        assert window.tabs == [("dashboard", "Dashboard")]
        app.open_book(populated_book)
        assert window.tabs == expected
        # Every tab is back, and the book opens on the Dashboard.
        assert [tab.current for tab in window._tabs] == [True, False, False, False, False]
        assert window.stack.get_visible_child_name() == "dashboard"
        # Tabs for what was since deleted are skipped, not reopened empty.
        app.open_book(str(other))
        app.open_book(populated_book)
        with app.db.transaction("Delete scenario") as txn:
            app.db.remove_scenario(handle, txn)
        app.open_book(str(other))
        app.open_book(populated_book)
        assert window.tabs == expected[:4]

    def test_tabs_reorder_by_drag_or_keyboard_and_stay_reordered(
        self, app, window, populated_book, tmp_path
    ):
        """Issue #390: tabs can be put in another order, and reopening keeps it."""
        from breadsched.gui.gi_setup import Gtk

        app.open_book(populated_book)
        checking, card = self._accounts(app)
        window.show_category("plan")
        window.open_register(checking)
        window.open_register(card)
        assert [key for key, _title in window.tabs] == ["dashboard", "plan", "register", "register"]
        accels = app.get_accels_for_action
        assert accels("win.move-tab-left") == ["<Shift><Control>Page_Up"]
        assert accels("win.move-tab-right") == ["<Shift><Control>Page_Down"]
        # The current tab (Credit Card) moves left, and stops beside the Dashboard,
        # which stays first.
        for _ in range(5):
            window.activate_action("win.move-tab-left", None)
        assert [title for _key, title in window.tabs] == [
            "Dashboard",
            "Credit Card",
            "Plan",
            "Checking Account",
        ]
        window.activate_action("win.move-tab-right", None)
        assert window.tabs[2] == ("register", "Credit Card")
        # A drop onto another tab puts the dragged one in its place.
        dashboard, plan, card_tab, checking_tab = window._tabs
        assert window._on_tab_drop(plan, str(id(checking_tab))) is True
        assert window._tabs == [dashboard, checking_tab, plan, card_tab]
        assert window._on_tab_drop(plan, str(id(plan))) is False
        assert window._on_tab_drop(plan, "not a tab") is False
        # Nothing is dropped before the Dashboard, and it does not move.
        assert window._on_tab_drop(dashboard, str(id(plan))) is False
        window.move_tab(dashboard, 3)
        assert window._tabs[0] is dashboard
        # The bar shows the same order the list holds.
        shown = []
        child = window.tab_bar.get_first_child()
        while child is not None:
            shown.append(child)
            child = child.get_next_sibling()
        assert shown == [tab.widget for tab in window._tabs]
        for tab in window._tabs[1:]:
            controllers = tab.widget.observe_controllers()
            kinds = {type(controllers.get_item(i)) for i in range(controllers.get_n_items())}
            assert {Gtk.DragSource, Gtk.DropTarget} <= kinds
        expected = list(window.tabs)
        other = tmp_path / "other.breadsched"
        shutil.copyfile(populated_book, other)
        app.open_book(str(other))
        app.open_book(populated_book)
        assert window.tabs == expected

    def test_reopened_tabs_are_drawn_when_chosen_not_all_at_once(
        self, app, window, populated_book, tmp_path, monkeypatch
    ):
        """#389: opening a book drew every remembered tab; now only the chosen one.

        Each register also reads its account once, not first the picker's first
        account and then its own.
        """
        from breadsched.gui import register_sheet

        app.open_book(populated_book)
        checking, card = self._accounts(app)
        window.show_category("accounts")
        window.open_register(checking)
        window.open_register(card)
        window.show_category("scheduled")
        expected = list(window.tabs)
        other = tmp_path / "other.breadsched"
        shutil.copyfile(populated_book, other)
        app.open_book(str(other))

        loads: list[str] = []
        original = register_sheet.RegisterSheet.__init__

        def counting(sheet, db, account, *args, **kwargs):
            loads.append(account)
            original(sheet, db, account, *args, **kwargs)

        monkeypatch.setattr(register_sheet.RegisterSheet, "__init__", counting)
        app.open_book(populated_book)
        assert window.tabs == expected
        # The book opens on the Dashboard; the registers wait, unread, until chosen.
        assert window._current_tab().key == "dashboard"
        assert loads == []
        registers = [tab.view for tab in window._tabs if tab.key == "register"]
        assert [view.sheet for view in registers] == [None, None]
        assert [view.account_handle for view in registers] == [checking, card]
        assert not window._views["accounts"].is_current()
        window._on_tab_clicked(window._tabs[[t.view for t in window._tabs].index(registers[1])])
        assert loads == [card]
        assert registers[1].sheet is not None and registers[1].sheet.account == card
        # Opening a register from the chart reads it once too.
        loads.clear()
        savings = next(
            account.handle
            for account in app.db.iter_accounts()
            if not account.placeholder
            and not account.is_root
            and account.handle not in (checking, card)
        )
        window.open_register(savings)
        assert loads == [savings]

    def test_remembered_tabs_survive_a_damaged_entry(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("plan")
        settings, key = window._tab_settings()
        settings.set("open-tabs", key, "{not json")
        app.open_book(populated_book)
        assert window.tabs == [("dashboard", "Dashboard")]
        settings.set(
            "open-tabs",
            key,
            '{"tabs":[["nonsense"],["register","gone"],["accounts"]],"current":7}',
        )
        app.open_book(populated_book)
        assert window.tabs == [("dashboard", "Dashboard"), ("accounts", "Accounts")]


class TestNativePrinting:
    """Reports print through GTK: paginated, headed, and fitted to the page."""

    def _document(self, rows=120, *, optional=True, periods=12):
        from breadsched.plugins.export.report_layout import (
            Card,
            Cards,
            Cell,
            Column,
            Heading,
            ReportDocument,
            Section,
            Table,
            TableRow,
        )

        columns = (
            Column("Category"),
            *(Column(f"Month {n} 2026", True) for n in range(1, periods + 1)),
            Column("Total", True),
        )

        def table(prefix):
            return Table(
                columns,
                tuple(
                    TableRow(
                        (
                            Cell(f"{prefix} row {n}", indent=n % 3),
                            *(
                                Cell(f"(1,234,567.{n % 100:02d})", numeric=True, negative=True)
                                for _ in range(periods)
                            ),
                            Cell("12,345,678.00", numeric=True),
                        ),
                        "total" if n == rows - 1 else "",
                    )
                    for n in range(rows)
                ),
            )

        sections = [
            Section(
                (
                    Cards(tuple(Card(f"Card {n}", f"{n},000.00", n == 2) for n in range(9))),
                    Heading("Cash outlook"),
                    table("Summary"),
                )
            )
        ]
        if optional:
            sections.append(
                Section((Heading("Detail"), table("Detail")), name="detail", optional=True)
            )
        return ReportDocument("Plan", "A long report", tuple(sections), "Include detail")

    def _printer(self, document, include_optional=False):
        import cairo

        from breadsched.gui.report_printer import ReportPrinter

        surface = cairo.RecordingSurface(cairo.Content.COLOR_ALPHA, None)
        cr = cairo.Context(surface)
        printer = ReportPrinter(document, include_optional=include_optional)
        return printer, printer.paginate(cr, 774.0, 527.0)

    def test_long_tables_repeat_their_headings_on_every_page(self):
        printer, pages = self._printer(self._document())
        assert pages > 2
        heading = "Category | Month 1 2026"
        for number in range(pages):
            text = printer.page_text(number)
            assert text.count(heading) == 1, number
        first = printer.page_text(0)
        assert first.startswith("Plan\nA long report") and "Card 2 2,000.00" in first
        every_row = "\n".join(printer.page_text(n) for n in range(pages))
        assert all(f"Summary row {n} " in every_row for n in range(120))
        assert "Detail row" not in every_row

    def test_an_optional_section_starts_its_own_page_when_included(self):
        document = self._document()
        without, fewer = self._printer(document)
        printer, pages = self._printer(document, include_optional=True)
        assert pages > fewer
        starts = [n for n in range(pages) if printer.page_text(n).startswith("Detail")]
        assert len(starts) == 1
        assert "Summary row" not in printer.page_text(starts[0])

    def test_wide_tables_shrink_to_the_page_width(self):
        from breadsched.plugins.export.report_layout import Table

        printer, _pages = self._printer(self._document(rows=3, periods=24, optional=False))
        table = next(
            block
            for section in printer.document.sections
            for block in section.blocks
            if isinstance(block, Table)
        )
        size, widths = printer._fit_columns(table)
        assert size < 9 and sum(widths) <= printer.width + 0.01

    def test_a_heading_is_never_left_at_the_foot_of_a_page(self):
        printer, pages = self._printer(self._document(rows=40, optional=False))
        for number in range(pages):
            placed = printer.pages[number].placed
            assert not placed[-1][1].keep_with_next or number == pages - 1

    def test_gtk_print_operation_exports_the_pages(self, tmp_path):
        from breadsched.gui import printing

        document = self._document(rows=60)
        target = tmp_path / "plan.pdf"
        operation = printing.print_operation(document)
        operation.set_export_filename(str(target))
        result = operation.run(Gtk.PrintOperationAction.EXPORT, None)
        assert result == Gtk.PrintOperationResult.APPLY
        content = target.read_bytes()
        assert content.startswith(b"%PDF")
        assert operation.get_property("n-pages") >= 2

    def test_export_pdf_draws_every_page(self, tmp_path):
        from breadsched.gui import printing

        target = tmp_path / "report.pdf"
        pages = printing.export_pdf(self._document(), target, include_optional=True)
        assert pages >= 4
        content = target.read_bytes()
        assert content.startswith(b"%PDF")
        assert len(re.findall(rb"/Type\s*/Page\b", content)) == pages

    def test_real_views_print_natively_to_pdf(self, app, window, populated_book, tmp_path):
        from breadsched.gui import printing

        app.open_book(populated_book)
        for key in ("dashboard", "plan", "projection"):
            window.show_category(key)
            view = window._printable_view()
            document = view.printable_report()
            pages = printing.export_pdf(document, tmp_path / f"{key}.pdf", include_optional=True)
            assert pages >= 1 and (tmp_path / f"{key}.pdf").stat().st_size > 1000

    def test_engine_charts_print_natively_with_their_table(self, tmp_path):
        from breadsched.gen.engine.chart_model import BARS, ChartModel, ChartSeries
        from breadsched.gui import printing
        from breadsched.plugins.export.report_layout import ReportDocument, Section, chart_blocks

        model = ChartModel(
            "k",
            "Groceries: planned and actual",
            BARS,
            ("Jun 2026", "Jul 2026"),
            (
                ChartSeries("planned", "Planned", (Money(600), Money(600)), 1),
                ChartSeries("actual", "Actual", (Money(550), Money(-25)), 2),
            ),
            "USD",
        )
        document = ReportDocument("Charts", "", (Section(chart_blocks(model)),))
        printer, pages = self._printer(document)
        text = printer.page_text(0)
        assert pages == 1
        assert "Groceries: planned and actual (USD)" in text
        assert "Jun 2026 | 600.00 | 550.00" in text and "(25.00)" in text
        target = tmp_path / "charts.pdf"
        assert printing.export_pdf(document, target) == 1
        assert target.stat().st_size > 1000

    def test_stacked_and_share_charts_draw_hover_and_print(self, tmp_path):
        import cairo

        from breadsched.gen.engine.chart_model import SHARE, STACKED, ChartModel, ChartSeries
        from breadsched.gui import printing
        from breadsched.gui.widgets.model_chart import ModelChartView
        from breadsched.plugins.export.report_layout import ReportDocument, Section, chart_blocks

        stacked = ChartModel(
            "k",
            "Spending by category",
            STACKED,
            ("Jan 2026", "Feb 2026"),
            (
                ChartSeries("food", "Food", (Money(60), Money(30)), 1),
                ChartSeries("rent", "Rent", (Money(40), Money(-10)), 2),
            ),
            "USD",
            totals=(Money(100), Money(20)),
        )
        share = ChartModel(**{**{f: getattr(stacked, f) for f in stacked.__slots__}, "kind": SHARE})
        chosen = []
        for model, tip in ((stacked, "Jan 2026, Food: 60.00 USD"), (share, "Jan 2026, Food: 60%")):
            view = ModelChartView(model, on_select=chosen.append)
            view.set_selected(1)
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 600, 240)
            view._draw(None, cairo.Context(surface), 600, 240)
            segment = next(bar for bar in view.layout.bars if bar.category == 0)
            assert segment.rounded is False  # Food continues into Rent
            hover = view.tooltip_at(segment.x + 1, segment.y + segment.height / 2)
            assert hover.startswith(tip)
            start, extent = view.layout.bands[0]
            assert view.choose_at(start + extent / 2) == 0 and view.selected == 0
        assert chosen == [0, 0]
        document = ReportDocument(
            "Charts", "", (Section((*chart_blocks(stacked), *chart_blocks(share))),)
        )
        printer, pages = self._printer(document)
        text = "\n".join(printer.page_text(page) for page in range(pages))
        assert "Jan 2026 | 60.00 | 40.00 | 100.00" in text
        assert "Jan 2026 | 60.0% | 40.0% | 100.00" in text
        target = tmp_path / "stacked.pdf"
        assert printing.export_pdf(document, target) >= 1

    def test_spanning_cells_and_line_breaks_print(self):
        from breadsched.plugins.export.report_layout import (
            Cell,
            Column,
            ReportDocument,
            Section,
            Table,
            TableRow,
        )

        table = Table(
            (Column("Date"), Column("Description"), Column("Effect", True), Column("Note")),
            (
                TableRow(
                    (Cell("2026-01-02"), Cell("Pay\nsecond line"), Cell("5.00", True), Cell(""))
                ),
                TableRow(
                    (Cell("Opening net worth", span=2), Cell("10.00", True), Cell("")), "total"
                ),
            ),
        )
        printer, pages = self._printer(ReportDocument("Net worth change", "", (Section((table,)),)))
        text = printer.page_text(0)
        assert pages == 1
        assert "Pay\nsecond line" in text and "Opening net worth | 10.00" in text

    def test_the_print_portal_asks_about_the_optional_section_first(self, app, window, monkeypatch):
        """The portal's print dialog cannot show the Report tab (Flatpak)."""
        import time

        from breadsched.gui import printing

        runs = []

        def run(_parent, _document, include_optional, custom_tab, _on_error):
            runs.append((include_optional, custom_tab))
            return Gtk.PrintOperationResult.APPLY

        monkeypatch.setattr(printing, "_run_print", run)
        monkeypatch.setattr(printing, "uses_print_portal", lambda: True)
        window.present()
        document = self._document(rows=2)
        assert printing.optional_choice_label(document) == "Include detail"

        def answer(label):
            context = GLib.MainContext.default()
            for _ in range(200):
                while context.pending():
                    context.iteration(False)
                for toplevel in Gtk.Window.list_toplevels():
                    if toplevel is window or not toplevel.get_visible():
                        continue
                    for widget in _descendants(toplevel):
                        if isinstance(widget, Gtk.Button) and widget.get_label() == label:
                            widget.emit("clicked")
                            while context.pending():
                                context.iteration(False)
                            return
                time.sleep(0.01)
            raise AssertionError(f"no {label!r} button")

        pending = Gtk.PrintOperationResult.IN_PROGRESS
        assert printing.print_report(window, document) == pending
        answer("Include detail")
        assert printing.print_report(window, document) == pending
        answer("Summary only")
        assert printing.print_report(window, document) == pending
        answer("Cancel")
        # The portal dialog gets no Report tab; the answer decides instead.
        assert runs == [(True, False), (False, False)]

        printing.print_report(window, self._document(rows=2, optional=False))
        monkeypatch.setattr(printing, "uses_print_portal", lambda: False)
        printing.print_report(window, document)
        assert runs[2:] == [(False, True), (False, True)]

    def test_opening_an_upgraded_or_portal_book_says_where_backups_go(
        self, app, window, tmp_path, monkeypatch
    ):
        import sqlite3

        from breadsched.presentation import book_open_notice

        fixture = Path(__file__).parent / "fixtures" / "native" / "schema-13.sql"
        from breadsched.gen.utils.user_paths import data_directory

        runtime = tmp_path / "runtime"
        home = tmp_path / "home"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
        monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
        document = runtime / "doc" / "9c1e"
        document.mkdir(parents=True)
        book = document / "old.breadsched"
        with closing(sqlite3.connect(book)) as raw, raw:
            raw.executescript(fixture.read_text(encoding="utf-8"))
        reported = []
        monkeypatch.setattr(app, "_report", reported.append)

        app.open_book(str(book))

        backup = data_directory() / "beside-documents" / "9c1e"
        [notice] = reported
        assert f"saved at {backup / 'old.breadsched.pre-migration-v13.bak'}" in notice
        assert "Keep books in Documents" in notice
        reported.clear()
        app.open_book(str(book))
        assert reported == [book_open_notice(str(book))]

    def test_the_print_portal_is_detected_in_flatpak_or_when_forced(self, monkeypatch):
        from breadsched.gui import printing

        monkeypatch.setattr(printing.os.path, "exists", lambda path: False)
        monkeypatch.setenv("GDK_DEBUG", "")
        assert not printing.uses_print_portal()
        monkeypatch.setenv("GDK_DEBUG", "events,portals")
        assert printing.uses_print_portal()
        monkeypatch.setenv("GDK_DEBUG", "")
        monkeypatch.setattr(printing.os.path, "exists", lambda path: path == "/.flatpak-info")
        assert printing.uses_print_portal()

    def test_a_portal_print_operation_has_no_report_tab(self):
        from breadsched.gui import printing

        document = self._document(rows=2)
        tab = printing.print_operation(document).get_property("custom-tab-label")
        assert tab == "Report"
        portal = printing.print_operation(document, custom_tab=False)
        assert portal.get_property("custom-tab-label") is None

    def test_dialog_reports_fall_back_to_the_browser_when_printing_fails(self, monkeypatch):
        from breadsched.gui import printing

        document = self._document(rows=2, optional=False)
        opened = []
        monkeypatch.setattr(printing, "open_print_preview", opened.append)

        def failing(_parent, _document, *, on_error=None):
            on_error("no printer backend")
            return Gtk.PrintOperationResult.ERROR

        monkeypatch.setattr(printing, "print_report", failing)
        printing.print_document(None, document)
        assert len(opened) == 1 and "<h1>Plan</h1>" in opened[0]
        monkeypatch.setattr(
            printing, "print_report", lambda *_a, **_k: Gtk.PrintOperationResult.CANCEL
        )
        printing.print_document(None, document)
        assert len(opened) == 1


class TestBoundedSizes:
    """Long names, notes, and big split editors must not push a window off screen.

    A small laptop work area is taken as 1024 × 700: no view or dialog may need more
    than that as its minimum, whatever the book holds; larger content wraps,
    shortens, or scrolls inside.
    """

    SMALL = (1024, 700)
    LONG = "Very long household account name for stress testing layout bounds " * 3
    NOTE = "A long note line that goes on and on without any natural break. " * 30

    @pytest.fixture
    def stress(self, app, window, tmp_path):
        from breadsched.gen.sample_book import create_sample_book

        path = tmp_path / "stress.breadsched"
        create_sample_book(path, as_of=date(2026, 9, 15))
        app.open_book(str(path))
        db = app.db
        with db.transaction("Stress") as txn:
            parent = next(a for a in db.iter_accounts() if a.name == "Expenses").handle
            chain = []
            for depth in range(6):
                account = Account(
                    name=f"{self.LONG} {depth}",
                    atype=AccountType.EXPENSE,
                    parent=parent,
                    description=self.NOTE,
                )
                db.add_account(account, txn)
                chain.append(account.handle)
                parent = account.handle
            bank = next(a for a in db.iter_accounts() if a.atype == AccountType.BANK)
            for number in range(12):
                splits = [
                    Split(chain[k % 6], Money("1.25"), memo=self.NOTE[:300]) for k in range(30)
                ]
                splits.append(Split(bank.handle, Money("-37.50")))
                transaction = Transaction(
                    post_date=date(2026, 8, 1 + number),
                    description=f"{self.LONG} {number}",
                    splits=splits,
                )
                transaction.notes = self.NOTE
                db.add_transaction(transaction, txn)
            db.add_scheduled(
                ScheduledTransaction(
                    name=f"{self.LONG} schedule",
                    description=self.NOTE,
                    recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 10, 1)),
                    splits=[
                        ScheduledSplit(chain[-1], Money("10")),
                        ScheduledSplit(bank.handle, Money("-10")),
                    ],
                ),
                txn,
            )
        return db, chain, bank

    @staticmethod
    def _minimum(widget):
        width = Gtk.Widget.measure(widget, Gtk.Orientation.HORIZONTAL, -1)[0]
        height = Gtk.Widget.measure(widget, Gtk.Orientation.VERTICAL, -1)[0]
        return width, height

    def _fits(self, size):
        return size[0] <= self.SMALL[0] and size[1] <= self.SMALL[1]

    def test_every_view_fits_a_small_screen(self, app, window, stress):
        _db, chain, _bank = stress
        for key in CATEGORY_KEYS:
            window.show_category(key)
            view = window._views[key]
            view.flush_refresh()
            if hasattr(view, "wait_for_background"):
                view.wait_for_background()
            if key == "resolution":
                from breadsched.api.local import book_server

                # Measure with a stress actual chosen: long notes and thirty legs.
                [first, *_rest] = book_server(app.db).review_queue()
                view._transaction_handle = first.handle
                view._refresh_candidates()
            assert self._fits(self._minimum(window)), (key, self._minimum(window))
        window.open_register(chain[-1])
        assert self._fits(self._minimum(window)), self._minimum(window)

    def test_leaving_a_large_view_lets_the_window_shrink(self, app, window, stress):
        window.show_category("dashboard")
        large = self._minimum(window)[0]
        # The FSA Dashboard of a book without FSA accounts is small; the window may
        # shrink to it rather than keep the Dashboard's width.
        window.show_category("fsa-dashboard")
        small = self._minimum(window)[0]
        assert small < large
        window.show_category("dashboard")
        assert self._minimum(window)[0] == large

    def test_dialogs_open_within_the_screen(self, app, window, stress):
        from breadsched.gui.dialogs.account_dialog import AccountDialog
        from breadsched.gui.dialogs.csv_import_dialog import CsvImportDialog
        from breadsched.gui.dialogs.preferences_dialog import PreferencesDialog
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog
        from breadsched.gui.dialogs.rules_dialog import RulesDialog
        from breadsched.gui.dialogs.savings_goals_dialog import SavingsGoalsDialog
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog
        from breadsched.gui.widgets.bounded import fit_to_screen

        db, chain, bank = stress
        busy = next(t for t in db.iter_transactions() if len(t.splits) > 20)
        schedule = next(s for s in db.iter_scheduled() if s.name.startswith("Very long"))
        makers = {
            "account": lambda: AccountDialog(window, db, db.get_account(chain[-1])),
            "csv-import": lambda: CsvImportDialog(window, db),
            # Preferences, with the open book's Dashboard tab.
            "preferences": lambda: PreferencesDialog(window, app),
            "reconcile": lambda: ReconciliationDialog(window, db, bank),
            "rules": lambda: RulesDialog(window, db),
            "goals": lambda: SavingsGoalsDialog(window, db),
            "schedule": lambda: ScheduleDialog(window, db, schedule),
            "transaction": lambda: TransactionDialog(window, db, transaction=busy),
        }
        for name, make in makers.items():
            dialog = make()
            try:
                # Minimum sizes are checked by TestDialogsFitTheScreen; here the
                # natural size, which a long wrapped note makes huge, is capped.
                width, height = fit_to_screen(dialog, self.SMALL)
                assert width <= self.SMALL[0] and height <= self.SMALL[1], name
            finally:
                dialog.destroy()

    def test_a_long_choice_is_shortened_but_listed_in_full(self):
        from breadsched.gui.widgets.choice import bounded_dropdown

        long = "Expenses:" + ":".join(f"Level {n} of a deep account tree" for n in range(20))
        plain = Gtk.DropDown.new_from_strings([long, "Short"])
        bounded = bounded_dropdown([long, "Short"])
        holder = Gtk.Window()
        row = Gtk.Box()
        row.append(plain)
        row.append(bounded)
        holder.set_child(row)
        holder.present()
        try:
            context = GLib.MainContext.default()
            for _ in range(100):
                if not context.iteration(False):
                    break
            assert self._minimum(bounded)[0] < 400 < self._minimum(plain)[0]
            # The list shows the whole name; only the chosen one is shortened.
            assert bounded.get_list_factory() is not None
            assert bounded.get_factory() is not bounded.get_list_factory()
            bounded.set_selected(1)
            assert bounded.get_selected_item().get_string() == "Short"
        finally:
            holder.destroy()

    def test_fit_to_screen_caps_the_opening_size_but_not_below_the_minimum(self):
        from breadsched.gui.widgets.bounded import BoundedWindow, fit_to_screen

        window = BoundedWindow()
        label = Gtk.Label(label=self.NOTE, wrap=True)
        window.set_child(label)
        try:
            natural = Gtk.Widget.measure(window, Gtk.Orientation.HORIZONTAL, -1)[1]
            assert natural > 800
            assert fit_to_screen(window, (800, 600))[0] == 800
            window.set_default_size(300, 200)
            width, height = fit_to_screen(window, (100, 100))
            minimum = self._minimum(window)
            assert width >= minimum[0] and height >= minimum[1]
        finally:
            window.destroy()


def _submenu(app, label: str):
    menubar = app.get_menubar()
    return next(
        menubar.get_item_link(index, "submenu")
        for index in range(menubar.get_n_items())
        if menubar.get_item_attribute_value(index, "label", None).get_string() == label
    )


def _menu_labels(menu) -> dict[str, str]:
    """Each menu item's action (with any target) and label."""
    found = {}
    for index in range(menu.get_n_items()):
        action = menu.get_item_attribute_value(index, "action", None)
        label = menu.get_item_attribute_value(index, "label", None)
        if action is not None and label is not None:
            found[action.get_string()] = label.get_string()
        for link in ("section", "submenu"):
            child = menu.get_item_link(index, link)
            if child is not None:
                found.update(_menu_labels(child))
    return found


class TestPreferences:
    """#333: one window for the settings that are not day-to-day work."""

    def test_edit_preferences_opens_with_ctrl_comma(self, app, window):
        assert "app.preferences" in _menu_actions(_submenu(app, "_Edit"))
        assert app.get_accels_for_action("app.preferences") == ["<Control>comma"]
        # Preferences works without a book; only the Dashboard groups need one.
        assert app.lookup_action("preferences").get_enabled()

    def test_preferences_show_and_save_every_setting(self, app, window, populated_book, tmp_path):
        from breadsched.gui.dialogs.preferences_dialog import PreferencesDialog
        from breadsched.gui.views.register import BANDING_CHOICES

        app.open_book(populated_book)
        dialog = app.on_preferences()
        assert isinstance(dialog, PreferencesDialog)
        assert _spin(dialog.get_mapped)
        assert dialog.book_path.endswith(Path(populated_book).name)
        assert dialog.double_line.get_active() is False
        assert BANDING_CHOICES[dialog.banding.get_selected()][0] == "transactions"
        other = str(tmp_path / "other.breadsched")
        dialog.set_book_path(other)
        dialog.double_line.set_active(True)
        dialog.banding.set_selected([key for key, _ in BANDING_CHOICES].index("lines"))
        dialog.api_key.set_text("KEY123")
        assert dialog.primary().get_label() == "Save"
        dialog.primary().emit("clicked")
        assert _spin(lambda: not dialog.get_visible())
        assert app.settings.get("general", "last_book_path") == other
        assert app.settings.get("quotes", "alphavantage_api_key") == "KEY123"
        assert app.view_settings.get_bool("register", "double_line") is True
        assert app.view_settings.get("register", "banding") == "lines"
        # The View menu's Double Line check follows the saved preference.
        assert window.lookup_action("double-line").get_state().get_boolean() is True

    def test_the_dashboard_has_its_own_tab_and_no_configure_command(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.dashboard_settings import DashboardSettings

        dialog = app.on_preferences()
        tabs = [
            dialog.notebook.get_tab_label_text(dialog.notebook.get_nth_page(index))
            for index in range(dialog.notebook.get_n_pages())
        ]
        assert tabs == ["General", "Dashboard", "Breadlets"]
        # Without a book the tab says why it is empty.
        assert dialog.dashboard is None
        assert "Open a book" in dialog.notebook.get_nth_page(1).get_label()
        dialog.close()

        app.open_book(populated_book)
        window.show_category("dashboard")
        dialog = app.on_preferences()
        assert isinstance(dialog.dashboard, DashboardSettings)
        assert dialog.dashboard.column_checks  # the Dashboard's tables are listed
        dialog.close()
        # Configuration is in Preferences only: no toolbar icon or menu item.
        assert "win.dashboard-configure" not in _menu_labels(app.get_menubar())
        assert window.lookup_action("dashboard-configure") is None

    def test_saving_preferences_saves_the_dashboard_and_redraws_it(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        window.show_category("dashboard")
        view = window._views["dashboard"]
        dialog = app.on_preferences()
        settings = dialog.dashboard
        row = settings.add_group()
        row["name"].set_text("Group P")
        settings.add_account(row, settings.accounts[0].handle)
        settings.emergency_spin.set_value(7)
        dialog.primary().emit("clicked")
        assert _spin(lambda: not dialog.get_visible())
        # Redrawn at once when on screen; otherwise marked out of date and redrawn
        # when next shown.
        assert view.get_mapped() or not view.is_current()
        view.ensure_current()
        assert "Group P" in view.section("groups").text()
        assert view.board.config.emergency_months == 7

    def test_a_refused_dashboard_keeps_preferences_open_on_its_tab(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        dialog = app.on_preferences()
        settings = dialog.dashboard
        for name in ("One", "Two"):
            row = settings.add_group()
            row["name"].set_text(name)
            row["accounts"].append(settings.accounts[0].handle)
        dialog.primary().emit("clicked")
        assert dialog.get_visible()
        assert dialog.notebook.get_current_page() == 1
        assert "only one Dashboard group" in settings.status.get_text()
        dialog._closing = True
        dialog.close()

    def _with_unadded(self, app, populated_book):
        from user_fixtures import own_preference

        app.open_book(populated_book)
        dialog = app.on_preferences()
        assert _spin(dialog.get_mapped)
        settings = dialog.dashboard
        row = settings.add_group()
        row["name"].set_text("Chosen")
        chosen = settings.accounts[0]
        settings.choose(row, chosen.handle)  # checked, but Add checked never pressed
        [item] = settings.unadded()
        assert (item.group, item.account) == ("Chosen", settings.names[chosen.handle])

        def saved_groups():
            stored = own_preference(app.db, "dashboard") or {}
            return {
                group["name"]: list(group.get("accounts", [])) for group in stored.get("groups", [])
            }

        return dialog, row, chosen, saved_groups

    def test_save_asks_about_an_account_chosen_but_not_added(self, app, window, populated_book):
        dialog, row, chosen, saved_groups = self._with_unadded(app, populated_book)
        dialog.primary().emit("clicked")
        message, buttons = dialog.unadded_question
        assert message == "Add the chosen account before saving?"
        assert buttons == ["Go back", "Save without it", "Add and save"]
        # Go back: nothing saved, the Dashboard tab shown, the choice kept.
        dialog.settle_unadded(0, saving=True)
        assert dialog.get_visible() and dialog.notebook.get_current_page() == 1
        assert "Chosen" not in saved_groups()
        assert settings_checked(dialog, row) == [chosen.handle]
        # Add and save: the account joins the group, then everything is saved.
        dialog.primary().emit("clicked")
        dialog.settle_unadded(2, saving=True)
        assert _spin(lambda: not dialog.get_visible())
        assert saved_groups()["Chosen"] == [chosen.handle]

    def test_save_without_the_unadded_account_saves_the_rest(self, app, window, populated_book):
        dialog, _row, chosen, saved_groups = self._with_unadded(app, populated_book)
        dialog.dashboard.emergency_spin.set_value(8)
        dialog.primary().emit("clicked")
        dialog.settle_unadded(1, saving=True)
        assert _spin(lambda: not dialog.get_visible())
        assert chosen.handle not in saved_groups().get("Chosen", [])

    def test_cancel_asks_before_dropping_an_unadded_account(self, app, window, populated_book):
        dialog, _row, _chosen, saved_groups = self._with_unadded(app, populated_book)
        dialog.dismiss_button.emit("clicked")
        assert dialog.get_visible()
        message, buttons = dialog.unadded_question
        assert message == "Close without adding the chosen account?"
        assert buttons == ["Go back", "Close without saving"]
        dialog.settle_unadded(0, saving=False)
        assert dialog.get_visible()
        dialog.dismiss_button.emit("clicked")
        dialog.settle_unadded(1, saving=False)
        assert _spin(lambda: not dialog.get_visible())
        assert "Chosen" not in saved_groups()

    def test_users_are_out_of_the_way_until_wanted(self, app, window):
        """Alone, Preferences says "Only you"; Users and devices manages
        your password, other people, and your devices."""
        from breadsched.api.users import UserDirectory
        from breadsched.gui.dialogs.users_dialog import UsersDialog

        dialog = app.on_preferences()
        assert dialog.users_summary.get_text() == "Only you"
        users = dialog._on_users(None)
        assert isinstance(users, UsersDialog) and _spin(users.get_mapped)
        assert "Only you use this computer's books" in _texts(users.content)
        directory = UserDirectory()

        # Add a person with a temporary password.
        users._ask_add()
        users.form.fill(name="alice", display_name="Alice", password="short")
        users.form.submit_button.emit("clicked")
        assert "at least 10" in users.status.get_text()
        users.form.fill(password="temporary-pass")
        users.form.submit_button.emit("clicked")
        alice = directory.user("alice")
        assert alice.must_change and alice.display_name == "Alice"
        assert "Alice (alice, chooses a password at next sign-in)" in _texts(users.content)

        # Your own password: the two entries must agree.
        users._ask_own_password()
        users.form.fill(new="host-password", again="different")
        users.form.submit_button.emit("clicked")
        assert users.status.get_text() == "The two new passwords differ"
        users.form.fill(again="host-password")
        users.form.submit_button.emit("clicked")
        assert directory.host_user().can_sign_in

        # A token for a script is shown once, then listed and revocable.
        users._ask_token()
        users.form.fill(name="Backup script")
        users.form.submit_button.emit("clicked")
        shown = next(w for w in _descendants(users.content) if w.get_name() == "new-token")
        assert directory.authenticate(shown.get_text()) is not None
        [token] = [t for t in directory.tokens(directory.host_user()) if t.name == "Backup script"]
        users._revoke(token.id)
        assert directory.authenticate(shown.get_text()) is None

        # Reset and remove the other person; the summary follows on close.
        users._ask_reset(alice)
        users.form.fill(password="another-temporary")
        users.form.submit_button.emit("clicked")
        users.close()
        assert _spin(lambda: dialog.users_summary.get_text() == "You and 1 other person")
        users = dialog._on_users(None)
        users._remove(directory.user("alice"))
        assert [u.name for u in directory.users() if not u.host_account] == []
        users.close()
        dialog.close()

    def test_the_open_book_is_shared_from_users_and_devices(self, app, window, populated_book):
        """With a book open, Users and devices says who may use it and in
        which role, and gives, changes, and takes away access."""
        from breadsched.api.local import book_server
        from breadsched.api.users import UserDirectory

        directory = UserDirectory()
        directory.add_user("alice", "temporary-pass", display_name="Alice")
        app.open_book(populated_book)
        book_id = book_server(app.db).book_id()
        dialog = app.on_preferences()
        users = dialog._on_users(None)
        texts = _texts(users.content)
        assert "Who may use gui.breadsched" in texts
        assert "owner (this computer's account)" in texts
        users._ask_grant([directory.user("alice")])
        people, roles, give = users.grant_form
        roles.set_selected(3)  # entry
        give.emit("clicked")
        assert directory.role(book_id, directory.user("alice")) == "entry"
        assert "Alice now has the entry role" in users.status.get_text()
        users._set_role(directory.user("alice"), "viewer")
        assert directory.role(book_id, directory.user("alice")) == "viewer"
        users._take_away(directory.user("alice"))
        assert directory.grants(book_id) == ()
        users.close()
        dialog.close()

    def test_two_step_sign_in_is_turned_on_and_off_from_users_and_devices(self, app, window):
        """The secret for an authenticator app, its first code,
        the recovery codes shown once; and an administrator's reset for a lost phone."""
        import time

        from breadsched.api import users as users_module
        from breadsched.api.users import UserDirectory

        directory = UserDirectory()
        dialog = app.on_preferences()
        users = dialog._on_users(None)
        assert "Two-step sign-in is off" in _texts(users.content)
        users._start_two_step()
        secret = next(
            w for w in _descendants(users.content) if w.get_name() == "two-step-secret"
        ).get_text()
        users.form.fill(code="000000")
        users.form.submit_button.emit("clicked")
        step = int(time.time()) // users_module.TOTP_STEP
        if users_module.totp_code(secret, step) != "000000":
            assert "does not match" in users.status.get_text()
        users.form.fill(code=users_module.totp_code(secret, step))
        users.form.submit_button.emit("clicked")
        shown = next(w for w in _descendants(users.content) if w.get_name() == "recovery-codes")
        assert len(shown.get_text().splitlines()) == 10
        assert directory.two_step_on(directory.host_user())
        assert "Two-step sign-in is on" in _texts(users.content)
        # The computer account has no password here, so it turns off at once.
        users._ask_two_step_off()
        assert not directory.two_step_on(directory.host_user())

        # Another person's, reset for a lost phone.
        directory.add_user("alice", "temporary-pass", display_name="Alice")
        directory.start_two_step(directory.user("alice"))
        alice_secret = directory.start_two_step(directory.user("alice")).secret
        directory.confirm_two_step(
            directory.user("alice"), users_module.totp_code(alice_secret, step)
        )
        users.refresh()
        assert "Alice (alice, chooses a password at next sign-in, two-step sign-in)" in (
            _texts(users.content)
        )
        users._reset_two_step(directory.user("alice"))
        assert not directory.two_step_on(directory.user("alice"))
        users.close()
        dialog.close()

    def test_forget_and_cancel(self, app, window, populated_book):
        app.open_book(populated_book)
        stored = app.settings.get("general", "last_book_path")
        dialog = app.on_preferences()
        dialog.set_book_path("")
        dialog.double_line.set_active(True)
        dialog.close()  # Cancel: nothing is written
        assert app.settings.get("general", "last_book_path") == stored
        assert app.view_settings.get_bool("register", "double_line") is False
        dialog = app.on_preferences()
        dialog.set_book_path("")
        assert dialog.save()
        assert app.settings.get("general", "last_book_path") is None

    def test_a_key_from_the_environment_is_not_written(self, app, window, monkeypatch):
        monkeypatch.setenv("ALPHAVANTAGE_API_KEY", "FROMENV")
        dialog = app.on_preferences()
        assert dialog.api_key.get_text() == "FROMENV"
        assert dialog.save()
        assert app.settings.get("quotes", "alphavantage_api_key") is None

    def test_view_double_line_redraws_every_open_register(self, app, window, populated_book):
        from breadsched.gui.register_sheet import NOTES

        app.open_book(populated_book)
        window.show_category("register")
        first = window._views["register"]
        first.open_in_new_tab()
        second = window._views["register"]
        assert second is not first
        assert "_Double Line" in _menu_labels(_submenu(app, "_View")).values()
        _double_line(window, True)
        for register in (first, second):
            assert register.double_line is True
            assert NOTES in {row.kind for row in register.sheet.rows}
        _double_line(window, False)
        assert NOTES not in {row.kind for row in second.sheet.rows}

    def test_a_register_whose_book_closed_is_left_alone(
        self, app, window, populated_book, monkeypatch
    ):
        """A closed book's register can outlive it in the live set until collected.
        Saving preferences redrew it, and a security register then read prices
        from no book and crashed (CI, PR #343)."""
        from breadsched.gui.views.register import _LIVE_REGISTERS, apply_register_display

        stale = _grid_register(app, window, populated_book)
        window.book_closing()
        assert stale in _LIVE_REGISTERS and stale.db is None and stale.sheet is not None
        redrawn = []
        monkeypatch.setattr(stale.grid, "sync", lambda **_: redrawn.append(True))
        app.view_settings.set("register", "double_line", True)
        apply_register_display()
        assert stale.double_line is True and redrawn == []

    def test_registers_have_no_display_controls_in_their_toolbar(self, app, window, populated_book):
        app.open_book(populated_book)
        window.show_category("register")
        view = window._views["register"]
        assert not hasattr(view, "double_line_button")
        assert not hasattr(view, "banding_choice")


class TestMenusAndIcons:
    """#336: one item per command, a Reports menu, and one meaning per icon."""

    def test_the_reports_menu_lists_every_report_once(self, app, window, populated_book):
        from breadsched.gui.view_catalog import VIEW_ACTIONS, view_action_name

        reports = {
            f"win.{view_action_name(key, item)}"
            for key, actions in VIEW_ACTIONS.items()
            for item in actions
            if item.report
        }
        assert {
            "win.dashboard-net-worth-history",
            "win.accounts-holdings",
            "win.accounts-realized-gains",
            "win.accounts-tax-year",
            "win.plan-explore-expenses",
            "win.plan-budget-jars",
        } == reports
        menu = _submenu(app, "_Reports")
        # Each report opens by its key in the Reports window, each once; a report
        # breadlet that is one of the interactive reports is not listed twice.
        keys = _menu_targets(menu, "app.open-report")
        assert keys == [
            "expense-explorer",
            "budget-jars",
            "net-worth",
            "holdings",
            "realized-gains",
            "tax-year",
            "income-and-spending",
            "spending-by-category",
        ]
        # #408: Transaction Detail is the Find window as a report, an app action.
        assert set(_menu_actions(menu)) == {
            "app.open-report",
            "app.transaction-detail",
            "app.reports",
        }
        assert not reports & set(_menu_actions(_submenu(app, "_Actions")))
        app.open_book(populated_book)
        window.show_category("dashboard")
        window.lookup_action("accounts-realized-gains").activate(None)
        reports_window = window.reports_window
        assert [tab.label for tab in reports_window.tabs] == ["Realized Gains"]

    def test_one_new_transaction_command_starts_in_the_shown_register(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog
        from breadsched.gui.view_catalog import VIEW_ACTIONS

        assert "full-editor" not in {item.name for item in VIEW_ACTIONS["register"]}
        app.open_book(populated_book)
        window.present()
        window.show_category("register")
        register = window._views["register"]

        dialog = app.on_new_transaction()
        assert isinstance(dialog, TransactionDialog)
        assert dialog.editor.default_account == register.account_handle
        dialog.destroy()
        window.show_category("dashboard")
        dialog = app.on_new_transaction()
        assert isinstance(dialog, TransactionDialog) and dialog.editor.default_account is None
        dialog.destroy()

    def test_review_due_has_one_name_and_dialog_items_end_in_an_ellipsis(self, app, window):
        from breadsched.gui.view_catalog import VIEW_ACTIONS

        labels = _menu_labels(app.get_menubar())
        assert labels["app.post-scheduled"] == "Review _Due Transactions…"
        assert "upcoming" not in VIEW_ACTIONS
        # Saves in place, or asks a new scenario's name, as a document's Save does.
        assert labels["win.projection-save-scenario"] == "_Save Scenario"
        assert labels["app.preferences"] == "_Preferences…"
        assert not any("Post Scheduled" in label for label in labels.values())

    def test_each_views_commands_have_their_own_mnemonics(self):
        """The current view's commands share one section of the Actions menu."""
        from breadsched.gui.view_catalog import VIEW_ACTIONS

        for key, actions in VIEW_ACTIONS.items():
            letters = [
                item.label[item.label.index("_") + 1].lower()
                for item in actions
                if not (item.toggle or item.report)
            ]
            assert len(letters) == len(set(letters)), key

    def test_each_toolbar_icon_means_one_command(self):
        from breadsched.gui.view_catalog import SHARED_ICONS, toolbar_icons

        by_icon: dict[str, set[str]] = {}
        for icon, label in toolbar_icons():
            by_icon.setdefault(icon, set()).add(label)
        for icon, labels in by_icon.items():
            if icon in SHARED_ICONS:
                assert all(SHARED_ICONS[icon] in label for label in labels), (icon, labels)
            else:
                assert len(labels) == 1, (icon, labels)

    def test_every_toolbar_icon_is_in_the_icon_theme(self, window):
        from breadsched.gui.view_catalog import toolbar_icons

        theme = Gtk.IconTheme.get_for_display(window.get_display())
        if not theme.has_icon("document-open-symbolic"):
            pytest.skip("needs the Adwaita icon theme")
        missing = [icon for icon, _label in toolbar_icons() if not theme.has_icon(icon)]
        assert not missing


class TestWindowSizes:
    """#349: windows open at the size they were last given, from user settings."""

    def test_the_main_window_reopens_at_its_last_size(self, app, window):
        from breadsched.gui.widgets.window_sizes import SECTION

        window.present()
        assert _spin(window.get_mapped)
        window.set_default_size(900, 640)
        window.close()
        assert app.view_settings.get(SECTION, "main") == "900,640"
        again = ViewManager(app)
        try:
            assert again.get_default_size() == (900, 640)
        finally:
            again.destroy()

    def test_quit_remembers_the_main_window(self, app, window, monkeypatch):
        from breadsched.gui.widgets.window_sizes import SECTION

        quits = []
        monkeypatch.setattr(app, "quit", lambda: quits.append(True))
        window.set_default_size(1000, 700)
        app.activate_action("quit")
        assert quits and app.view_settings.get(SECTION, "main") == "1000,700"

    def test_a_maximized_window_keeps_its_size_and_state(self, app, window):
        from breadsched.gui.widgets.window_sizes import SECTION, stored_size

        app.view_settings.set(SECTION, "main", "950,650,maximized")
        assert stored_size(window, "main") == (950, 650, True)
        for broken in ("", "wide,tall", "0,600", "800"):
            app.view_settings.set(SECTION, "main", broken)
            assert stored_size(window, "main") is None

    def test_a_dialog_remembers_only_a_size_you_chose(self, app, window, populated_book):
        from breadsched.gui.dialogs.exchange_rate_dialog import ExchangeRateDialog
        from breadsched.gui.widgets.window_sizes import SECTION

        app.open_book(populated_book)
        dialog = ExchangeRateDialog(window, app.db)
        dialog.present()
        opened = dialog.get_default_size()
        dialog.close()
        # Not resized: it keeps opening at the size its content asks for.
        assert app.view_settings.get(SECTION, "ExchangeRateDialog") is None

        dialog = ExchangeRateDialog(window, app.db)
        dialog.present()
        chosen = (opened[0] + 40, opened[1] + 30)
        dialog.set_default_size(*chosen)
        dialog.close()
        assert app.view_settings.get(SECTION, "ExchangeRateDialog") == "{},{}".format(*chosen)

        again = ExchangeRateDialog(window, app.db)
        again.present()
        try:
            width, height = again.get_default_size()
            # Kept within the screen, so at most the chosen size.
            assert (width, height) == chosen or (width <= chosen[0] and height <= chosen[1])
            assert (width, height) != opened
        finally:
            again.destroy()

    def test_preferences_can_forget_every_size(self, app, window):
        from breadsched.gui.widgets.window_sizes import SECTION

        app.view_settings.set(SECTION, "main", "900,640")
        app.view_settings.set(SECTION, "ExchangeRateDialog", "500,400")
        dialog = app.on_preferences()
        dialog.close()  # Cancel keeps them
        assert app.view_settings.get(SECTION, "main") == "900,640"
        dialog = app.on_preferences()
        dialog.forget_sizes.set_active(True)
        assert dialog.save()
        assert SECTION not in app.view_settings

    def test_a_register_window_remembers_its_size(self, app, window, populated_book):
        from breadsched.gui.widgets.window_sizes import SECTION

        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        register_window = window.open_register_window(checking)
        register_window.set_default_size(980, 600)
        register_window.close()
        assert app.view_settings.get(SECTION, "register-window") == "980,600"
        again = window.open_register_window(checking)
        try:
            assert again.get_default_size()[0] <= 980
        finally:
            again.destroy()


class TestDialogConventions:
    """#335: every dialog answers Escape and Enter, has Help, and confirms deletes."""

    def test_escape_closes_and_enter_activates_the_main_button(self, app, window, populated_book):
        from breadsched.gui.dialogs.exchange_rate_dialog import ExchangeRateDialog

        app.open_book(populated_book)
        dialog = ExchangeRateDialog(window, app.db)
        dialog.present()
        assert _spin(dialog.get_mapped)
        primary = dialog.primary()
        assert primary is not None and primary.has_css_class("suggested-action")
        assert dialog.get_default_widget() is primary
        entries = [w for w in _descendants(dialog) if isinstance(w, Gtk.Entry)]
        assert entries and all(entry.get_activates_default() for entry in entries)
        closed = []
        dialog.connect("close-request", lambda *_: closed.append(True) or False)
        assert dialog._on_escape()
        assert closed

    def test_a_field_with_its_own_enter_keeps_it(self, app, window, populated_book):
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        dialog = TransactionDialog(window, app.db)
        try:
            dialog.present()
            assert _spin(dialog.get_mapped)
            assert dialog.editor.description_entry.get_activates_default() is False
        finally:
            dialog.destroy()

    def test_every_dialog_has_help_and_every_delete_confirms(self):
        import ast
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent / "src" / "breadsched" / "gui"
        for path in sorted((root / "dialogs").glob("*.py")):
            tree = ast.parse(path.read_text("utf-8"))
            text = path.read_text("utf-8")
            windows = [
                node.name
                for node in tree.body
                if isinstance(node, ast.ClassDef)
                and any(getattr(base, "id", "") == "BoundedWindow" for base in node.bases)
            ]
            if windows:
                # Help comes with the frame every dialog starts from.
                assert text.count(".frame(") >= len(windows), (path.name, windows)
        for path in sorted(root.rglob("*.py")):
            text = path.read_text("utf-8")
            assert 'Gtk.Button(label="Delete' not in text or path.name in {
                "scheduled.py",
                "scenario_manager_dialog.py",
            }, path.name

    def test_a_delete_button_asks_before_deleting(self, monkeypatch):
        from breadsched.gui.widgets import confirm

        asked = []
        monkeypatch.setattr(
            confirm,
            "confirm_delete",
            lambda widget, what, on_confirm, detail="": asked.append((what, on_confirm)),
        )
        deleted = []
        button = confirm.delete_button("the rule for “Rent”", lambda: deleted.append(True))
        assert button.has_css_class("destructive-action")
        button.emit("clicked")
        assert [what for what, _ in asked] == ["the rule for “Rent”"] and not deleted
        asked[0][1]()
        assert deleted == [True]


class TestSearchableChoices:
    """#334: every long choice list, accounts included, filters as you type."""

    def test_a_long_list_can_be_searched_anywhere_in_a_choice(self):
        from breadsched.gui.widgets.choice import SEARCH_FROM, bounded_dropdown

        short = bounded_dropdown(["Keep", "Scale with gross", "Set to"])
        assert short.get_enable_search() is False
        names = [f"Expenses:Category {n}" for n in range(SEARCH_FROM)]
        long = bounded_dropdown(names)
        assert long.get_enable_search() is True
        assert long.get_expression() is not None
        if hasattr(long, "get_search_match_mode"):
            assert long.get_search_match_mode() == Gtk.StringFilterMatchMode.SUBSTRING
        # A list filled later becomes searchable when it grows long enough.
        later = bounded_dropdown()
        assert later.get_enable_search() is False
        later.set_model(Gtk.StringList.new(names))
        assert later.get_enable_search() is True

    def test_a_long_choice_list_opens_tall_enough_to_scroll(self):
        # #381: account lists opened two or three rows high.
        from breadsched.gui.widgets.choice import (
            LIST_MIN_HEIGHT,
            SEARCH_FROM,
            _list_scroller,
            bounded_dropdown,
        )

        long = bounded_dropdown([f"Expenses:Item {index}" for index in range(SEARCH_FROM + 5)])
        assert _list_scroller(long).get_min_content_height() == LIST_MIN_HEIGHT
        short = bounded_dropdown(["Keep", "Set to"])
        assert _list_scroller(short).get_min_content_height() == -1
        later = bounded_dropdown()
        later.set_model(Gtk.StringList.new([f"Account {index}" for index in range(20)]))
        assert _list_scroller(later).get_min_content_height() == LIST_MIN_HEIGHT

    def test_the_register_account_choice_is_searchable(self, app, window, populated_book):
        from breadsched.gen.lib import Account, AccountType

        app.open_book(populated_book)
        expenses = app.db.get_account_by_name("Expenses")
        with app.db.transaction("Many") as txn:
            for number in range(10):
                app.db.add_account(
                    Account(
                        name=f"Hobby {number}", atype=AccountType.EXPENSE, parent=expenses.handle
                    ),
                    txn,
                )
        window.open_register(app.db.get_account_by_name("Assets:Checking Account").handle)
        picker = window._views["register"].account_picker
        assert picker.get_enable_search() is True


def _qif(folder) -> Path:
    """A one-transaction QIF statement, for a command that writes to a book."""
    path = folder / "statement.qif"
    path.write_text(
        "!Account\nNChecking\nTBank\n^\n!Type:Bank\nD01/15/2026\nT-12.50\n"
        "PExample shop\nLGroceries\n^\n",
        encoding="utf-8",
    )
    return path


class TestBookSharing:
    """#359: commands use the book open in GTK through this window."""

    @pytest.fixture
    def shared(self, app, window, tmp_path, monkeypatch):
        from breadsched.gen.sample_book import create_sample_book

        monkeypatch.setattr(
            "breadsched.api.discovery.runtime_directory", lambda: tmp_path / "runtime"
        )
        path = tmp_path / "shared.breadsched"
        create_sample_book(path, as_of=date(2026, 3, 15))
        app.settings.set("general", "share_book", True)
        app.open_book(str(path))
        yield path
        app.stop_sharing()

    def _run(self, command: list[str]) -> int:
        """Run a command on another thread while GTK's main loop serves the book."""
        from breadsched.cli.main import main

        result: list[int] = []
        thread = threading.Thread(target=lambda: result.append(main(command)), daemon=True)
        thread.start()
        assert _spin(lambda: not thread.is_alive(), 20)
        return result[0]

    def test_a_command_writes_through_the_window_holding_the_book(
        self, app, shared, tmp_path, capsys
    ):
        from breadsched.api.discovery import find_server

        record = find_server(str(shared))
        assert record is not None and record.url == app.shared_book.url
        changed: list[object] = []
        app.db.connect("database-changed", changed.append)
        start = app.db.revision()
        count = len(list(app.db.iter_transactions()))

        assert self._run(["import", str(shared), str(_qif(tmp_path)), "--no-infer", "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["transactions_new"] == 1

        assert len(list(app.db.iter_transactions())) == count + 1
        assert app.db.revision() == start + 1
        # The change reached GTK's own book on its main loop, as an edit here does.
        assert changed
        assert app.db.undo() is True
        assert len(list(app.db.iter_transactions())) == count

    def test_reads_and_refusals_come_back_through_the_window(self, app, shared, capsys):
        command = ["report", str(shared), "summary", "--kind", "dashboard", "--json"]
        assert self._run(command) == 0
        assert json.loads(capsys.readouterr().out)["title"] == "Summary figures"
        before = app.db.revision()
        assert self._run(["gnucash-writeback", str(shared), "--apply", "deadbeef"]) == 2
        assert "Import the GnuCash book" in capsys.readouterr().err
        assert app.db.revision() == before

    def test_turning_sharing_off_withdraws_the_book(self, app, shared, tmp_path, capsys):
        from breadsched.api.discovery import find_server

        app.settings.set("general", "share_book", False)
        app.preferences_changed()
        assert app.shared_book is None and find_server(str(shared)) is None
        assert self._run(["import", str(shared), str(_qif(tmp_path)), "--no-infer"]) == 2
        assert "already open for writing" in capsys.readouterr().err

    def test_opening_another_book_stops_sharing_the_first(self, app, shared, tmp_path):
        from breadsched.api.discovery import find_server
        from breadsched.cli.main import main as cli

        other = tmp_path / "other.breadsched"
        cli(["init", str(other)])
        app.open_book(str(other))
        assert find_server(str(shared)) is None
        assert find_server(str(other)) is not None

    def test_sharing_is_off_by_default_and_saved_from_preferences(
        self, app, window, populated_book
    ):
        from breadsched.gui.book_sharing import SETTING

        app.open_book(populated_book)
        assert app.shared_book is None
        dialog = app.on_preferences()
        assert dialog.share_book.get_active() is False
        dialog.share_book.set_active(True)
        try:
            assert dialog.save() is True
            assert app.settings.get_bool(*SETTING) is True
            assert app.shared_book is not None
        finally:
            dialog.destroy()
            app.stop_sharing()


def _add_brokerage(db) -> None:
    """An investment account entries can use (the fixture's are placeholders)."""
    from breadsched.gen.lib import Account, AccountType

    with db.transaction("Brokerage") as txn:
        root = db.root_account()
        db.add_account(
            Account(name="Test Brokerage", atype=AccountType.INVESTMENT, parent=root.handle), txn
        )


class TestFindTransactions:
    """#382: Edit → Find Transactions searches every register with subtotals."""

    def test_an_amount_finds_its_legs_and_groups_subtotal(self, app, window, populated_book):
        from breadsched.gen.engine.transaction_query import TransactionQuery, run_query
        from breadsched.gui.dialogs.find_dialog import FindDialog

        app.open_book(populated_book)
        assert app.actions["find-transactions"].get_enabled() is True
        opened: list[tuple[str, str]] = []
        dialog = FindDialog(window, app.db, open_transaction=lambda *where: opened.append(where))
        first = next(iter(app.db.iter_transactions()))
        size = abs(first.splits[0].value)
        dialog.amount_entry.set_text(str(size.to_decimal()))
        dialog.group_by.set_selected(1)  # account
        result = dialog.find()
        assert result is not None and result.rows
        assert all(abs(row.amount) == size for row in result.rows)
        expected = run_query(app.db, TransactionQuery(amount=size, group_by="account"))
        assert [row.split for row in result.rows] == [row.split.handle for row in expected.rows]
        kinds = [line.kind for line in dialog.lines]
        assert kinds.count("subtotal") == len(result.groups) and kinds[-1] == "total"
        assert dialog.results.get_model().get_n_items() == len(dialog.lines)
        # Each transaction shows every leg; only the matched ones are in Amount.
        for group in result.groups:
            for entry in result.entries(group):
                transaction = app.db.get_transaction(entry.head.transaction)
                assert [leg.split for leg in entry.legs] == [
                    split.handle for split in transaction.splits
                ]
        legs = [line for line in dialog.lines if line.kind == "leg"]
        assert all(bool(line.amount) == line.matched != bool(line.other) for line in legs)
        assert sum(line.matched for line in legs) == len(result.rows)
        index = next(i for i, line in enumerate(dialog.lines) if line.kind == "leg")
        dialog._on_activate(None, index)
        assert opened == [(dialog.lines[index].handle, dialog.lines[index].transaction)]
        dialog._on_activate(None, len(dialog.lines) - 1)  # the total opens nothing
        assert len(opened) == 1
        dialog.destroy()

    def test_activating_a_leg_lands_on_its_transaction(self, app, window, populated_book):
        app.open_book(populated_book)
        dialog = app.on_find_transactions()
        try:
            assert dialog.find() is not None
            index = next(i for i, line in enumerate(dialog.lines) if line.kind == "leg")
            line = dialog.lines[index]
            dialog.open_transaction = window.open_register_at
            dialog._on_activate(None, index)
            register = window._views["register"]
            assert register.account_handle == line.handle
            assert register.sheet.draft.source.handle == line.transaction
        finally:
            dialog.destroy()

    def test_several_accounts_nested_subtotals_and_print(self, app, window, populated_book):
        """#408: any accounts, subtotals nested in the order chosen, and a report."""
        from breadsched.gen.engine.transaction_query import GROUPINGS
        from breadsched.gui.dialogs.find_dialog import FindDialog

        app.open_book(populated_book)
        rent = app.db.get_account_by_name("Expenses:Rent")
        checking = app.db.get_account_by_name("Assets:Checking Account")
        dialog = app.on_transaction_detail()
        try:
            assert isinstance(dialog, FindDialog) and dialog.get_title() == "Transaction Detail"
            dialog.choose_accounts((rent.handle, checking.handle))
            assert dialog.accounts_button.get_label() == "2 accounts"
            dialog.subaccounts_check.set_active(False)
            dialog.group_by.set_selected(GROUPINGS.index("account"))
            dialog.then_by[0].set_selected(GROUPINGS.index("month"))
            assert dialog.subtotals() == ("account", "month")
            assert not dialog.print_button.get_sensitive()
            result = dialog.find()
            assert result is not None
            assert {row.account for row in result.rows} <= {rent.handle, checking.handle}
            assert all(group.children for group in result.groups)
            kinds = [line.kind for line in dialog.lines]
            assert kinds[0] == "heading" and kinds[-1] == "total"
            assert dialog.print_button.get_sensitive()
            document = dialog.layout()
            assert document.title == "Transaction Detail"
            assert "then month" in document.subtitle
            # The same subtotal twice is refused, naming it.
            dialog.then_by[0].set_selected(GROUPINGS.index("account"))
            assert dialog.find() is None
            assert "only once" in dialog.status.get_text()
        finally:
            dialog.destroy()

    def test_reconciled_yes_or_no_chooses_the_splits(self, app, window, populated_book):
        """#523: the search could already do this; the window had no choice for it."""
        from breadsched.gen.lib import ReconcileState
        from breadsched.gui.dialogs.find_dialog import FindDialog

        app.open_book(populated_book)
        first = next(iter(app.db.iter_transactions()))
        first.splits[0].reconcile = ReconcileState.RECONCILED
        first.splits[1].reconcile = ReconcileState.CLEARED
        with app.db.transaction("Reconcile") as txn:
            app.db.commit_transaction(first, txn)
        dialog = FindDialog(window, app.db)
        every = dialog.find().splits
        dialog.reconciled.set_selected(1)
        assert [row.split for row in dialog.find().rows] == [first.splits[0].handle]
        dialog.reconciled.set_selected(2)
        rest = dialog.find()
        assert rest.splits == every - 1
        assert first.splits[1].handle in {row.split for row in rest.rows}
        dialog.destroy()

    def test_criteria_that_cannot_be_read_say_so(self, app, window, populated_book):
        from breadsched.gui.dialogs.find_dialog import FindDialog

        app.open_book(populated_book)
        dialog = FindDialog(window, app.db)
        dialog.start_entry.set_text("not a date")
        assert dialog.find() is None
        assert "first date" in dialog.status.get_text()
        dialog.start_entry.set_text("2026-05-01")
        dialog.end_entry.set_text("2026-01-01")
        assert dialog.find() is None
        assert "The first date is after the last" in dialog.status.get_text()
        dialog.destroy()

    def test_the_edit_menu_offers_it(self, app):
        from breadsched.gui.app import build_menu_model

        menu = build_menu_model()
        labels = []
        for index in range(menu.get_n_items()):
            section = menu.get_item_link(index, "submenu")
            stack = [section]
            while stack:
                current = stack.pop()
                for item in range(current.get_n_items()):
                    label = current.get_item_attribute_value(item, "label", None)
                    if label is not None:
                        labels.append(label.get_string())
                    for link in ("section", "submenu"):
                        child = current.get_item_link(item, link)
                        if child is not None:
                            stack.append(child)
        assert {"_Find…", "Find and Rep_lace…", "Find in _All Accounts…"} <= set(labels)


class TestFindAndReplace:
    """#512: one Find and replace window, starting with the register it is opened from."""

    def _shop(self, app, *names):
        from breadsched.gen.lib import Transaction

        db = app.db
        checking = db.get_account_by_name("Assets:Checking Account")
        rent = db.get_account_by_name("Expenses:Rent")
        entries = [
            Transaction.simple(date(2026, 3, day), name, rent.handle, checking.handle, Money("12"))
            for day, name in enumerate(names, start=1)
        ]
        with db.transaction("Shops") as txn:
            for entry in entries:
                db.add_transaction(entry, txn)
        return checking, rent, entries

    def test_from_a_register_it_starts_with_that_account(self, app, window, populated_book):
        app.open_book(populated_book)
        checking, _rent, _entries = self._shop(app, "Corner shop")
        window.open_register(checking.handle)
        window._views["register"].filter_entry.set_text("corner")
        assert app.get_accels_for_action("win.replace") == ["<Control>h"]
        dialog = window.open_find(replacing=True)
        try:
            assert dialog.chosen_accounts() == (checking.handle,)
            assert not dialog.subaccounts_check.get_active()
            assert dialog.replace_section.get_expanded()
            # Its fields are in sight, and the window still fits a laptop screen.
            assert not dialog.replace_section.get_ancestor(Gtk.ScrolledWindow)
            height = dialog.get_child().measure(Gtk.Orientation.VERTICAL, -1)[0]
            assert height <= TestDialogsFitTheScreen.MAX_HEIGHT
            result = dialog.find()
            assert [row.account for row in result.rows] == [checking.handle]
            dialog.choose_accounts(())  # widened to every account
            assert len(dialog.find().rows) == 2
        finally:
            dialog.destroy()
        window.show_category("dashboard")
        dialog = window.open_find()
        try:
            assert dialog.chosen_accounts() == ()
            assert not dialog.replace_section.get_expanded()
        finally:
            dialog.destroy()

    def test_changes_are_listed_then_the_checked_ones_made(self, app, window, populated_book):
        from breadsched.gui.dialogs.find_dialog import FindDialog

        app.open_book(populated_book)
        _checking, _rent, entries = self._shop(app, "Shop one", "Shop two")
        dialog = FindDialog(window, app.db, text="shop")
        dialog.replace_find.set_text("shop")
        dialog.replace_with.set_text("Market")
        changes = dialog.list_changes()
        try:
            assert [(c.before, c.after) for c in changes.changes] == [
                ("Shop one", "Market one"),
                ("Shop two", "Market two"),
            ]
            assert app.db.get_transaction(entries[0].handle).description == "Shop one"
            changes.check_all(False)
            assert not changes.replace_button.get_sensitive()
            changes.choose(1, True)
            assert "1 of 2" in changes.status.get_text()
            done = changes.apply()
            assert (done.changes, done.transactions) == (1, 1)
            assert app.db.get_transaction(entries[0].handle).description == "Shop one"
            assert app.db.get_transaction(entries[1].handle).description == "Market two"
            assert "Made 1 change(s)" in dialog.status.get_text()
        finally:
            changes.destroy()
            dialog.destroy()

    def test_an_account_moves_and_a_reconciled_split_says_why(self, app, window, populated_book):
        from breadsched.gen.lib.transaction import ReconcileState
        from breadsched.gui.dialogs.find_dialog import FindDialog

        app.open_book(populated_book)
        _checking, rent, entries = self._shop(app, "Shop one", "Shop two")
        entries[0].split_for(rent.handle).reconcile = ReconcileState.RECONCILED
        with app.db.transaction("Reconciled") as txn:
            app.db.commit_transaction(entries[0], txn)
        target = next(
            account
            for account in app.db.iter_accounts()
            if account.account_class.value == "expense"
            and not account.placeholder
            and account.handle != rent.handle
        )
        dialog = FindDialog(window, app.db, account=rent.handle, text="shop")
        dialog.replace_field.set_selected(4)
        assert dialog.replace_from.get_visible() and not dialog.replace_find.get_visible()
        handles = [record.account.handle for record in dialog.movable]
        assert handles[dialog.replace_from.get_selected()] == rent.handle
        dialog.replace_to.set_selected(handles.index(target.handle))
        changes = dialog.list_changes()
        try:
            assert changes.chosen == {1}
            assert "Reconciled" in changes._problem(changes.changes[0])
            assert not changes._check(0).get_sensitive()
            changes.check_all(True)
            assert changes.chosen == {1}
            assert changes.apply() is not None
            assert app.db.get_transaction(entries[0].handle).split_for(rent.handle) is not None
            assert app.db.get_transaction(entries[1].handle).split_for(target.handle) is not None
        finally:
            changes.destroy()
            dialog.destroy()

    def test_a_refusal_changes_nothing_and_says_why(self, app, window, populated_book):
        from breadsched.gui.dialogs.find_dialog import FindDialog

        app.open_book(populated_book)
        _checking, _rent, entries = self._shop(app, "Shop one")
        dialog = FindDialog(window, app.db, text="shop")
        assert dialog.list_changes() is None
        assert "Enter what to find" in dialog.status.get_text()
        dialog.replace_find.set_text("absent")
        assert dialog.list_changes() is None
        assert "Nothing to replace" in dialog.status.get_text()
        dialog.replace_find.set_text("shop")
        dialog.replace_with.set_text("Market")
        changes = dialog.list_changes()
        try:
            entries[0].description = "Shop edited"
            with app.db.transaction("Edit") as txn:
                app.db.commit_transaction(entries[0], txn)
            assert changes.apply() is None
            assert "Nothing was changed" in changes.status.get_text()
            assert app.db.get_transaction(entries[0].handle).description == "Shop edited"
        finally:
            changes.destroy()
            dialog.destroy()


class TestABookTheHostHolds:
    """A book the computer account's host already holds opens in GTK
    through that host, as the account's own user, and works as if opened here."""

    @pytest.fixture
    def held(self, populated_book):
        import threading

        from breadsched.api.discovery import publish_server, withdraw_server
        from breadsched.gen.db.sqlite import DbSQLite
        from breadsched.web.server import serve

        db = DbSQLite()
        db.load(str(populated_book))
        httpd = serve(db, host="127.0.0.1", port=0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{httpd.server_port}"
        record = publish_server(
            str(populated_book), url, db.writer_lock_token, book_id=httpd.books[db.path]
        )
        yield db
        withdraw_server(record)
        httpd.shutdown()
        httpd.server_close()
        db.close()

    def test_gtk_uses_the_hosts_book_and_follows_its_changes(
        self, app, window, populated_book, held
    ):
        from breadsched.api.local import book_server
        from breadsched.gen.lib import Transaction
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog
        from breadsched.gui.remote_book import RemoteBook

        app.open_book(str(populated_book))
        assert isinstance(app.db, RemoteBook)
        before = len(list(held.iter_transactions()))

        # An entry made in GTK is saved by the host.
        dialog = TransactionDialog(window, app.db)
        editor = dialog.editor
        editor.description_entry.set_text("Entered in GTK")
        names = list(editor.sheet.account_names)
        editor.type_line(0, account=names[0], increase="12.00")
        editor.type_line(1, account=names[1])
        assert editor.save() is True
        assert any(t.description == "Entered in GTK" for t in held.iter_transactions())
        assert len(list(held.iter_transactions())) == before + 1

        # A change made elsewhere reaches GTK by the host's change stream, and the open
        # register shows it.
        checking = held.get_account_by_name("Assets:Checking Account")
        rent = held.get_account_by_name("Expenses:Rent")
        window.open_register(checking.handle)
        view = window._views["register"]
        heard = []
        app.db.book_api.subscribe(heard.append)
        with held.transaction("Elsewhere") as txn:
            held.add_transaction(
                Transaction.simple(
                    date.today(), "Entered elsewhere", rent.handle, checking.handle, "3"
                ),
                txn,
            )
        assert _spin(lambda: any(change.revision == held.revision() for change in heard), 20)
        view.refresh()
        assert _spin(
            lambda: any(
                row.transaction.description == "Entered elsewhere" for row in view.sheet.ledger_rows
            ),
            20,
        )
        # Undo is the host's, and names who made the step.
        assert app.actions["undo"].get_enabled() is True
        app.on_undo()
        assert _spin(
            lambda: not any(t.description == "Entered elsewhere" for t in held.iter_transactions()),
            20,
        )
        assert book_server(app.db).revision == held.revision()

    def test_the_views_open_on_the_hosts_book(self, app, window, populated_book, held):
        from breadsched.gui.remote_book import RemoteBook

        app.open_book(str(populated_book))
        assert isinstance(app.db, RemoteBook)
        for category in ("dashboard", "accounts", "scheduled", "plan", "projection"):
            window.show_category(category)
            view = window._views[category]
            assert _spin(lambda v=view: not getattr(v, "_background_running", False), 30)
        window.snapshot_reader.wait(30)


class TestIssue397:
    """#397: hidden accounts in use, the View toggle, Help's report links, the
    reconcile window's editor, the Dashboard's sections, and the FSA Dashboard."""

    def _hide(self, db, name):
        account = db.get_account_by_name(name)
        account.hidden = True
        with db.transaction("Hide") as txn:
            db.commit_account(account, txn)
        return account

    def test_a_shown_hidden_account_takes_new_transactions(self, app, window, populated_book):
        from breadsched.gui import hidden_accounts

        app.open_book(populated_book)
        card = self._hide(app.db, "Credit Card")
        rent = self._hide(app.db, "Expenses:Rent")
        window.lookup_action("show-hidden").change_state(GLib.Variant.new_boolean(True))
        assert hidden_accounts.shown()
        window.open_register(card.handle)
        view = window._views["register"]
        view.refresh()
        sheet = view.sheet
        assert sheet.enabled is True
        sheet.to_blank()
        for column, text in (
            ("description", "Charge to an old card"),
            ("transfer", "Expenses:Rent"),
            ("increase", "25"),
        ):
            sheet.column = column
            sheet.set_text(text)
            assert sheet.settle()
        # Both the register's own account and the transfer are hidden; the save
        # refuses neither (it used to refuse both).
        assert sheet.save(), sheet.message
        [saved] = [t for t in app.db.iter_transactions() if t.description.startswith("Charge to")]
        assert {split.account for split in saved.splits} == {card.handle, rent.handle}

    def test_show_hidden_accounts_leaves_the_shown_view(self, app, window, populated_book):
        from breadsched.gui import hidden_accounts

        app.open_book(populated_book)
        self._hide(app.db, "Expenses:Rent")
        window.show_category("register")
        action = window.lookup_action("show-hidden")
        action.change_state(GLib.Variant.new_boolean(True))
        assert window.current_category == "register"
        assert hidden_accounts.shown() and action.get_state().get_boolean()
        # The Accounts tree lists it, saying it is hidden, as the choices do.
        window.show_category("accounts")
        window.present()
        accounts = window._views["accounts"]
        assert _spin(lambda: "Rent (hidden)" in _texts(accounts)), "a shown hidden account says so"
        # The register's account picker offers it too, marked the same way.
        window.show_category("register")
        register = window._views["register"]
        register.refresh()
        names = [
            register.account_picker.get_model().get_string(i)
            for i in range(register.account_picker.get_model().get_n_items())
        ]
        assert "Expenses:Rent (hidden)" in names
        action.change_state(GLib.Variant.new_boolean(False))
        register.refresh()
        names = [
            register.account_picker.get_model().get_string(i)
            for i in range(register.account_picker.get_model().get_n_items())
        ]
        assert not any("Rent" in name for name in names)

    def test_help_opens_the_online_guide_and_the_window_opens_its_part(self, app, monkeypatch):
        """The website's guide, which has search, from the menu and the guide window;
        the packaged guide stays the one shown, and needs no network."""
        from breadsched.gui import user_guide
        from breadsched.gui.widgets import web_links

        opened: list[str] = []
        monkeypatch.setattr(web_links, "open_uri", lambda _parent, url: opened.append(url) or url)
        monkeypatch.setattr(user_guide, "open_uri", lambda _parent, url: opened.append(url) or url)
        assert _menu_labels(app.get_menubar())["app.user-guide-online"] == "User Guide _Online"
        app.activate_action("user-guide-online", None)
        assert opened == ["https://hdholm.github.io/BreadSched/guide/desktop.html"]
        guide = user_guide.UserGuideWindow(app, None)
        try:
            guide.show_part("web")
            guide.online_button.emit("clicked")
            assert opened[-1] == "https://hdholm.github.io/BreadSched/guide/web.html"
            assert guide.part == "web"  # the packaged part is still the one shown
        finally:
            guide.destroy()

    def test_help_opens_the_issue_forms(self, app, monkeypatch):
        opened = []
        monkeypatch.setattr(app, "_open_issue_form", lambda url: opened.append(url) or url)
        app.activate_action("report-problem", None)
        app.activate_action("request-feature", None)
        problem, feature = opened
        assert problem.startswith("https://github.com/hdholm/BreadSched/issues/new?")
        assert "template=bug_report.yml" in problem and "details=BreadSched+" in problem
        assert "template=feature_request.yml" in feature

    def _watchdog(self, directory, ask, exits):
        from breadsched.gui.watchdog import Watchdog

        # The test never runs GTK's main loop while it waits, so the heartbeat
        # stops at once: a freeze, quickly.
        return Watchdog(
            directory, stall_seconds=0.3, check_every=0.05, ask=ask, exit=exits.append
        ).start()

    def test_a_freeze_logs_every_threads_stack_and_waiting_keeps_running(self, tmp_path):
        """GTK's thread stuck: the watchdog thread writes where, then asks."""
        import time

        from breadsched.gui.watchdog import pending_report

        asked, exits = [], []
        watchdog = self._watchdog(tmp_path, lambda *args: asked.append(args) or False, exits)
        try:
            deadline = time.monotonic() + 10
            while not asked and time.monotonic() < deadline:
                time.sleep(0.05)  # the main thread is "stuck" here
        finally:
            watchdog.stop()
        [(seconds, log, resumed, doing)] = asked
        assert doing == ""  # nothing was announced
        assert seconds >= 0.3 and log.exists()
        text = log.read_text(encoding="utf-8")
        assert "stopped responding" in text and "most recent call first" in text
        assert "test_a_freeze_logs_every_threads_stack" in text  # where it was stuck
        assert exits == [] and pending_report(tmp_path) is None
        assert resumed() is False
        watchdog.beat()  # the main loop ticks again
        assert resumed() is True

    def test_quitting_a_freeze_offers_a_report_with_its_stacks_next_time(
        self, app, tmp_path, monkeypatch
    ):
        import time

        from breadsched.gui.watchdog import EXIT_HUNG, pending_report

        exits = []
        watchdog = self._watchdog(tmp_path, lambda *args: True, exits)
        try:
            deadline = time.monotonic() + 10
            while not exits and time.monotonic() < deadline:
                time.sleep(0.05)
        finally:
            watchdog.stop()
        assert exits == [EXIT_HUNG]
        report = pending_report(tmp_path)
        assert report is not None and report.log.exists()
        # The next start asks once; reporting fills in what happened and the log.
        app.hang_reports = tmp_path
        opened = []
        monkeypatch.setattr(app, "_open_issue_form", lambda url: opened.append(url) or url)
        app.offer_hang_report()
        assert pending_report(tmp_path) is None
        assert "stopped responding" in app.hang_alert.get_message()
        app.report_hang(report)
        [url] = opened
        assert "template=bug_report.yml" in url and "what=BreadSched+stopped+responding" in url
        assert "log=BreadSched+" in url and "most+recent+call+first" in url
        from urllib.parse import unquote_plus

        assert str(Path.home()) not in unquote_plus(url)

    def test_a_crash_last_time_is_offered_for_reporting_once(self, app, tmp_path, monkeypatch):
        """A crash ended the process with nothing said, then or later: the next start
        now offers to report it, the start of its log filled in."""
        from urllib.parse import unquote_plus

        from breadsched.gui.crash_reports import CrashReport

        log = tmp_path / "crash-20261128-101500-42.log"
        log.write_text(
            f"Fatal Python error: Segmentation fault\n\nCurrent thread 0x1 (most recent "
            f'call first):\n  File "{Path.home()}/breadsched/gui/app.py", line 10\n',
            encoding="utf-8",
        )
        app.crash_report = CrashReport("2026-11-28T10:15:00", log)
        opened = []
        monkeypatch.setattr(app, "_open_issue_form", lambda url: opened.append(url) or url)
        app.offer_crash_report()
        assert "closed unexpectedly" in app.crash_alert.get_message()
        assert str(log) in app.crash_alert.get_detail()
        assert app.crash_report is None  # offered once
        assert app.offer_crash_report() is False
        app.report_crash(CrashReport("2026-11-28T10:15:00", log))
        [url] = opened
        assert "template=bug_report.yml" in url and "crashed" in unquote_plus(url)
        assert "Segmentation fault" in unquote_plus(url)
        assert str(Path.home()) not in unquote_plus(url)

    def test_slow_work_announced_is_given_longer_and_named(self, tmp_path):
        """Upgrading a book blocks the loop on purpose: the watchdog waits for the
        allowance it names before asking, and the log and question say what it is."""
        import time

        from breadsched.gui import watchdog as watching

        with watching.busy("doing nothing"):  # no watchdog running: does nothing
            pass
        asked, exits = [], []
        watchdog = self._watchdog(tmp_path, lambda *args: asked.append(args) or False, exits)
        try:
            with watching.busy("upgrading your book", allow=1.5):
                started = time.monotonic()
                while time.monotonic() - started < 0.8:
                    time.sleep(0.05)  # past the usual 0.3 s, within the allowance
                assert asked == []
                deadline = time.monotonic() + 10
                while not asked and time.monotonic() < deadline:
                    time.sleep(0.05)
            assert watchdog.doing is None
        finally:
            watchdog.stop()
        [(seconds, log, _resumed, doing)] = asked
        assert seconds >= 1.5 and doing == "upgrading your book"
        assert "while upgrading your book." in log.read_text(encoding="utf-8")
        assert watching._current is None

    def test_the_not_responding_prompt_names_slow_work(self):
        from breadsched.gui.stall_prompt import StallPrompt

        prompt = StallPrompt("190", "/tmp/hang.log", lambda _quit: None, "upgrading your book")
        try:
            text = prompt.message.get_label()
            assert text.startswith("BreadSched has been upgrading your book for 190 seconds")
        finally:
            prompt.destroy()

    def test_the_not_responding_prompt_waits_unless_told_to_quit(self):
        from breadsched.gui.stall_prompt import StallPrompt

        answers = []
        prompt = StallPrompt("25", "/tmp/hang.log", answers.append)
        try:
            assert "25 seconds" in prompt.message.get_label()
            assert prompt.get_default_widget() is prompt.wait_button
            prompt.quit_button.emit("clicked")
            prompt.wait_button.emit("clicked")  # answered once only
            assert answers == [True]
        finally:
            prompt.destroy()
        answers.clear()
        closed = StallPrompt("25", "/tmp/hang.log", answers.append)
        closed.present()
        closed.close()  # closing it means Wait
        assert answers == [False]

    def test_dialogs_are_never_left_hidden_behind_the_window(self, app, window, monkeypatch):
        """A modal dialog behind the main window looks like a freeze: it comes
        forward with the window, and View lists Bring All Windows Forward."""
        assert "app.show-all-windows" in _menu_actions(_submenu(app, "_View"))
        window.present()
        dialog = Gtk.Window(title="Waiting", transient_for=window, modal=True)
        other = Gtk.Window(title="Guide", transient_for=window)
        stranger = Gtk.Window(title="Someone else's", modal=True)
        presented = []
        try:
            dialog.present()
            other.present()
            stranger.present()
            monkeypatch.setattr(dialog, "present", lambda: presented.append("dialog"))
            monkeypatch.setattr(other, "present", lambda: presented.append("other"))
            monkeypatch.setattr(stranger, "present", lambda: presented.append("stranger"))
            assert window._raise_waiting_dialogs() in ([], [dialog])
            monkeypatch.setattr(window, "is_active", lambda: True)
            assert window._raise_waiting_dialogs() == [dialog]
            presented.clear()
            app.activate_action("show-all-windows", None)
            assert presented[-1] == "dialog" and "other" in presented
            assert "stranger" not in presented  # not one of this application's
        finally:
            dialog.destroy()
            other.destroy()
            stranger.destroy()

    def test_a_row_too_wide_scrolls_by_arrows_not_a_scrollbar(self):
        """As GnuCash's tabs do: arrows only while the row overflows, greyed out
        at its ends, a wheel scrolling it too, and a child brought into view."""
        from breadsched.gui.widgets.scrolling_bar import ScrollingBar

        row = Gtk.Box(spacing=4)
        buttons = [Gtk.Button(label=f"Command {n}") for n in range(30)]
        for button in buttons:
            row.append(button)
        bar = ScrollingBar(row)
        holder = Gtk.Window()
        holder.set_default_size(300, -1)
        holder.set_child(bar)
        holder.present()
        try:
            _spin(lambda: bar.left.get_visible(), 5)
            assert bar.scroller.get_policy()[0] == Gtk.PolicyType.EXTERNAL  # no scrollbar
            assert bar.overflowing and bar.left.get_visible() and bar.right.get_visible()
            assert not bar.left.get_sensitive() and bar.right.get_sensitive()
            adjustment = bar.scroller.get_hadjustment()
            bar.right.emit("clicked")
            _spin(lambda: bar.left.get_sensitive(), 5)
            assert adjustment.get_value() > 0
            while bar.right.get_sensitive():
                bar.right.emit("clicked")
                _spin(lambda: False, 0.05)
            end = adjustment.get_upper() - adjustment.get_page_size()
            assert adjustment.get_value() == pytest.approx(end)
            bar.reveal(buttons[0])
            assert adjustment.get_value() == 0
            bar.reveal(buttons[-1])
            assert adjustment.get_value() == pytest.approx(end)
        finally:
            holder.destroy()
        # A row that fits shows no arrows.
        short = Gtk.Box()
        short.append(Gtk.Button(label="One"))
        fits = ScrollingBar(short)
        roomy = Gtk.Window()
        roomy.set_default_size(600, -1)
        roomy.set_child(fits)
        roomy.present()
        try:
            _spin(lambda: fits.scroller.get_hadjustment().get_page_size() > 0, 5)
            _spin(lambda: False, 0.2)
            assert not fits.overflowing
            assert not fits.left.get_visible() and not fits.right.get_visible()
        finally:
            roomy.destroy()

    def test_the_toolbar_and_tab_row_scroll_by_arrows(self, window):
        from breadsched.gui.widgets.scrolling_bar import ScrollingBar

        assert isinstance(window.toolbar_bar, ScrollingBar)
        assert window.toolbar_bar.child is window.toolbar
        assert isinstance(window.tab_scroll, ScrollingBar)
        assert window.tab_scroll.child is window.tab_bar

    def test_the_reconcile_windows_editor_blocks_only_that_window(
        self, app, window, populated_book
    ):
        from breadsched.gui.dialogs.reconciliation_dialog import ReconciliationDialog
        from breadsched.gui.dialogs.transaction_dialog import TransactionDialog

        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account")
        reconcile = ReconciliationDialog.present_for(window, app.db, checking)
        editor = TransactionDialog(reconcile, app.db)
        try:
            # A modal editor holds the input of its own window group only: the
            # reconcile window's, never the main window's.
            assert reconcile.get_group() is reconcile.window_group
            assert editor.get_group() is reconcile.window_group
            assert window.get_group() is not reconcile.window_group
        finally:
            editor.destroy()
            reconcile.destroy()


class TestLargeUndo:
    """#405: a large step is confirmed, undone off GTK's loop, and shows progress."""

    def _import_like(self, db, count):
        checking = db.get_account_by_name("Assets:Checking Account")
        rent = db.get_account_by_name("Expenses:Rent")
        with db.transaction("Import GnuCash book") as txn:
            for day in range(count):
                db.add_transaction(
                    Transaction.simple(
                        date(2026, 1, 1 + day % 28),
                        f"Imported {day}",
                        rent.handle,
                        checking.handle,
                        "10",
                    ),
                    txn,
                )

    def test_a_large_undo_shows_progress_and_then_tells_the_views(
        self, app, window, populated_book
    ):
        from breadsched.gui.undo import LARGE_UNDO, describe_undo, run_undo

        app.open_book(populated_book)
        db = app.db
        self._import_like(db, LARGE_UNDO + 50)
        preview = db.undo_preview()
        assert describe_undo(preview) == f"removes {LARGE_UNDO + 50:,} transactions"
        heard: list[str] = []
        db.connect("database-changed", lambda *_args: heard.append("changed"))
        progress = run_undo(window, db, preview)
        assert progress is not None and progress.get_title() == "Undoing"
        assert _spin(lambda: not progress.job.active and heard)
        assert not [t for t in db.iter_transactions() if t.description.startswith("Imported")]
        assert heard

    def test_a_small_step_is_undone_at_once(self, app, window, populated_book):
        from breadsched.gui.undo import undo_with_care

        app.open_book(populated_book)
        db = app.db
        self._import_like(db, 2)
        undo_with_care(window, db)
        assert not [t for t in db.iter_transactions() if t.description.startswith("Imported")]


class TestDateStyle:
    """Edit → Preferences chooses how every desktop date is shown and read."""

    def test_preferences_offer_the_styles_and_save_the_choice(self, app, window):
        from breadsched.gen.utils import date_format

        dialog = app.on_preferences()
        assert dialog.date_styles == list(date_format.STYLES)
        # The default follows the computer's locale.
        assert dialog.date_styles[dialog.date_format.get_selected()] == "locale"
        dialog.date_format.set_selected(dialog.date_styles.index("dmy"))
        dialog.primary().emit("clicked")
        assert _spin(lambda: not dialog.get_visible())
        assert app.settings.get("general", "date_format") == "dmy"
        assert date_format.current() == "dmy"
        # Opened again, Preferences shows the choice.
        again = app.on_preferences()
        assert again.date_styles[again.date_format.get_selected()] == "dmy"
        again.close()

    def test_the_register_shows_and_reads_dates_in_the_chosen_style(
        self, app, window, populated_book
    ):
        app.open_book(populated_book)
        checking = app.db.get_account_by_name("Assets:Checking Account").handle
        window.open_register(checking)
        view = window._views["register"]
        sheet = view.sheet
        index = next(i for i, row in enumerate(sheet.rows) if row.kind == "transaction")
        stored = sheet.rows[index].register_row.post_date
        assert sheet.text(index, "date") == stored.isoformat()

        dialog = app.on_preferences()
        dialog.date_format.set_selected(dialog.date_styles.index("dmy-dot"))
        dialog.primary().emit("clicked")
        assert _spin(lambda: not dialog.get_visible())
        view.ensure_current()
        sheet = view.sheet
        assert sheet.text(index, "date") == stored.strftime("%d.%m.%Y")

        # Typed as shown: 5/4 is the 5th of April.
        sheet.to_blank()
        for column, text in (
            ("date", "5/4/2026"),
            ("description", "Day first"),
            ("transfer", "Expenses:Rent"),
            ("decrease", "5"),
        ):
            sheet.column = column
            sheet.set_text(text)
        assert sheet.leave()
        saved = next(t for t in app.db.iter_transactions() if t.description == "Day first")
        assert saved.post_date == date(2026, 4, 5)

    def test_date_fields_show_hint_and_read_in_the_style(self):
        from breadsched.gen.utils import date_format
        from breadsched.gui.widgets.date_entry import (
            date_examples,
            date_hint,
            parse_date_text,
            set_date_style,
            shown_date,
        )

        set_date_style("mdy")
        assert date_hint("Start") == "Start MM/DD/YYYY"
        assert shown_date(date(2026, 3, 5)) == "03/05/2026"
        assert parse_date_text("3/5/2026") == date(2026, 3, 5)
        assert "03/15/2026" in date_examples()
        set_date_style("dmy")
        assert parse_date_text("3/5/2026") == date(2026, 5, 3)
        assert parse_date_text("2026-03-05") == date(2026, 3, 5)
        assert shown_date(None, "—") == "—"
        assert date_format.current() == "dmy"

    def test_report_documents_are_drawn_and_printed_in_the_style(self):
        from breadsched.gui.printing import print_operation
        from breadsched.gui.widgets.date_entry import set_date_style, shown_document
        from breadsched.gui.widgets.document_view import DocumentView
        from breadsched.plugins.export.report_layout import (
            Cell,
            Column,
            Paragraph,
            ReportDocument,
            Section,
            Table,
            TableRow,
        )

        document = ReportDocument(
            "Report",
            "As at 2026-03-05",
            (
                Section(
                    (
                        Paragraph("Quote of 2026-02-01."),
                        Table(
                            (Column("Date"), Column("Amount", numeric=True)),
                            (
                                TableRow(
                                    (Cell("2026-03-05"), Cell("10.00", numeric=True)),
                                    link="schedule:2026-03-05",
                                ),
                            ),
                        ),
                    ),
                    name="2026-03-05",
                ),
            ),
        )
        assert shown_document(document) is document  # ISO: nothing to change
        set_date_style("dmy")
        shown = shown_document(document)
        assert shown.subtitle == "As at 05/03/2026"
        [paragraph, table] = shown.sections[0].blocks
        assert paragraph.text == "Quote of 01/02/2026."
        cell = table.rows[0].cells[0]
        # Shown day first, still sorted by the date.
        assert (cell.text, cell.sort) == ("05/03/2026", "2026-03-05")
        # Links and names identify; they are left alone.
        assert table.rows[0].link == "schedule:2026-03-05"
        assert shown.sections[0].name == "2026-03-05"

        view = DocumentView(titled=True)
        view.show_document(document)
        assert view.document is document  # kept as made, for export
        assert "05/03/2026" in _texts(view)
        assert print_operation(document) is not None


def test_each_leg_of_a_split_payment_is_offered_with_its_account_and_memo(
    app, window, populated_book
):
    """A payment split into one leg per claim lists each leg on its own, told
    apart by its account and memo, so each claim links only its part."""
    from breadsched.gen.lib import FsaFundingYear
    from breadsched.gen.lib.account import AccountClass
    from breadsched.gui.dialogs.fsa_claims_dialog import FsaClaimsDialog

    app.open_book(populated_book)
    db = app.db
    start = date.today().replace(month=1, day=1)
    assets = next(a for a in db.iter_accounts() if a.name == "Assets")
    checking = next(a for a in db.iter_accounts() if a.atype is AccountType.BANK)
    expense = next(a for a in db.iter_accounts() if a.account_class is AccountClass.EXPENSE)
    account = Account(name="Health FSA", atype=AccountType.FSA, parent=assets.handle)
    account.fsa.years = [
        FsaFundingYear(start, start.replace(month=12, day=31), Money("1000"), None)
    ]
    paid = Transaction(
        post_date=start,
        description="Clinic",
        splits=[
            Split(account=expense.handle, value=Money("120"), memo="First visit"),
            Split(account=expense.handle, value=Money("180"), memo="Second visit"),
            Split(account=checking.handle, value=Money("-300")),
        ],
    )
    with db.transaction("FSA") as txn:
        db.add_account(account, txn)
        db.add_transaction(paid, txn)
    dialog = FsaClaimsDialog(window, db)
    try:
        labels = [
            label
            for link, _when, label in dialog.payments._candidates
            if link.transaction == paid.handle
        ]
        name = db.full_name(expense) or expense.name
        assert len(labels) == 2
        assert labels[0].endswith(f"Clinic — {name} · First visit — 120.00")
        assert labels[1].endswith(f"Clinic — {name} · Second visit — 180.00")
    finally:
        dialog.destroy()


def _fsa_book_with_card_payment(app, populated_book, paid_on, amounts):
    from breadsched.gen.lib import FsaFundingYear
    from breadsched.gen.lib.account import AccountClass

    app.open_book(populated_book)
    db = app.db
    start = date(paid_on.year, 1, 1)
    assets = next(a for a in db.iter_accounts() if a.name == "Assets")
    expense = next(a for a in db.iter_accounts() if a.account_class is AccountClass.EXPENSE)
    card = next(a for a in db.iter_accounts() if a.atype is AccountType.CREDIT)
    fsa = Account(name="Health FSA", atype=AccountType.FSA, parent=assets.handle)
    fsa.fsa.years = [FsaFundingYear(start, start.replace(month=12, day=31), Money("1000"), None)]
    splits = [
        Split(account=expense.handle, value=Money(amount), memo=f"Visit {index + 1}")
        for index, amount in enumerate(amounts)
    ]
    total = sum((Money(amount) for amount in amounts), Money(0))
    splits.append(Split(account=card.handle, value=-total))
    paid = Transaction(post_date=paid_on, description="Clinic", splits=splits)
    with db.transaction("FSA") as txn:
        db.add_account(fsa, txn)
        db.add_transaction(paid, txn)
    return db, expense, card, paid


def test_a_card_payment_for_several_visits_is_offered_to_each_visits_claim(
    app, window, populated_book
):
    """Field report: a credit-card payment for three visits, a leg per visit, was
    not offered to the third claim: its visit was long before the payment, outside
    Near the service date. Legs of a payment other claims link are always offered."""
    from datetime import timedelta

    from breadsched.gui.dialogs.fsa_claims_dialog import FsaClaimsDialog

    paid_on = date(date.today().year, 6, 1)
    _db, _expense, _card, paid = _fsa_book_with_card_payment(
        app, populated_book, paid_on, ("50", "60", "70")
    )
    dialog = FsaClaimsDialog(window, app.db)
    try:
        for index, days_before in enumerate((20, 50, 120)):
            dialog.new_claim()
            dialog.service.set_text((paid_on - timedelta(days=days_before)).isoformat())
            dialog.provider.set_text(f"Visit {index + 1}")
            offered = [
                link
                for link, _when, _label in dialog.payments.visible_candidates()
                if link.transaction == paid.handle
            ]
            leg = paid.splits[index].handle
            assert leg in {link.split for link in offered}, index
            dialog.payments.add(next(link for link in offered if link.split == leg))
            dialog._save(None)
            assert dialog.status.get_text() == "Claim saved."
    finally:
        dialog.destroy()


def test_any_date_lists_the_nearest_transactions_first(app, window, populated_book):
    """Only the first 200 candidates are listed: they are the nearest to the
    service date, so a long history no longer hides a recent payment."""
    from datetime import timedelta

    from breadsched.gui.dialogs import fsa_claims_dialog
    from breadsched.gui.dialogs.fsa_claims_dialog import RANGES, FsaClaimsDialog

    paid_on = date(date.today().year, 12, 1)
    db, expense, card, paid = _fsa_book_with_card_payment(app, populated_book, paid_on, ("80",))
    with db.transaction("history") as txn:
        for day in range(fsa_claims_dialog.SHOWN_LIMIT + 20):
            db.add_transaction(
                Transaction.simple(
                    date(paid_on.year, 1, 1) + timedelta(days=day % 300),
                    f"Pharmacy {day}",
                    expense.handle,
                    card.handle,
                    "5",
                ),
                txn,
            )
    dialog = FsaClaimsDialog(window, db)
    try:
        dialog.new_claim()
        dialog.service.set_text((paid_on - timedelta(days=100)).isoformat())
        dialog.payments.range.set_selected([key for key, _l in RANGES].index("all"))
        shown = dialog.payments.visible_candidates()[: fsa_claims_dialog.SHOWN_LIMIT]
        assert paid.handle in {link.transaction for link, _when, _label in shown}
    finally:
        dialog.destroy()


class TestMovingToGnuCash:
    """File → Export to a New GnuCash Book: the exporter breadlet, through the book server."""

    def test_the_book_is_written_as_a_gnucash_book_and_what_is_left_out_said(
        self, app, window, populated_book, tmp_path, monkeypatch
    ):
        from breadsched.gen.services.imports import ImportBook, import_book

        assert _menu_labels(app.get_menubar())["app.export-gnucash"] == (
            "_Export to a New GnuCash Book…"
        )
        app.open_book(populated_book)
        assert app.actions["export-gnucash"].get_enabled() is True
        reported = []
        monkeypatch.setattr(app, "_report", reported.append)
        target = tmp_path / "moved.gnucash"
        message = app.export_gnucash_to(str(target))
        assert reported == [message]
        assert message.startswith(f"Wrote a new GnuCash book to {target}")
        assert "In every book:" in message
        moved = DbSQLite.create_memory()
        assert import_book(moved, ImportBook(source=str(target), notify=False)).value is not None
        assert len(list(moved.iter_transactions())) == len(list(app.db.iter_transactions()))


class TestBreadletPackages:
    """Edit → Preferences → Breadlets: every breadlet, and adding and removing packages."""

    def test_a_package_is_added_listed_and_removed_at_once(self, app, window, tmp_path):
        from breadlet_fixtures import make_wheel

        from breadsched.gen.plug import REPORT, PluginManager, added_packages

        dialog = app.on_preferences()
        tab = dialog.breadlets
        titles = [dialog.notebook.get_tab_label_text(dialog.notebook.get_nth_page(index))
                  for index in range(dialog.notebook.get_n_pages())]  # fmt: skip
        assert "Breadlets" in titles
        listed = tab.listed()
        assert ("New GnuCash book", "Exporter", "built in") in listed
        try:
            message = tab.add(make_wheel(tmp_path))
            assert message == "Added hello-breadlet 1.0."
            assert ("Hello", "Report", "added: hello-breadlet 1.0") in tab.listed()
            assert PluginManager.instance().get(REPORT, "hello") is not None
            # A newer version replaces it; a file that is not a package is refused.
            assert tab.add(make_wheel(tmp_path, version="1.1")) == "Added hello-breadlet 1.1."
            notes = tmp_path / "notes.txt"
            notes.write_text("not a wheel")
            assert "not a Python wheel" in tab.add(notes)
            assert tab.status.has_css_class("negative")
        finally:
            for package in added_packages():
                assert tab.remove(package.name).startswith("Removed hello-breadlet")
        assert PluginManager.instance().get(REPORT, "hello") is None
        assert not any(source.startswith("added:") for _name, _kind, source in tab.listed())
        dialog.close()


class TestScheduleKind:
    """Field report: changing a schedule's Kind in its editor did not take effect, so
    an estimate could not become a commitment. One suggested from history kept the
    evidence for its draft, which only an estimate may carry, so saving it as a
    commitment was refused; and choosing the kind did not check the form again."""

    def test_an_estimate_from_history_becomes_a_commitment_and_back(self, app, window, tmp_path):
        from breadsched.gen.sample_book import create_sample_book
        from breadsched.gui.dialogs.schedule_dialog import ScheduleDialog

        path = tmp_path / "kinds.breadsched"
        create_sample_book(path, as_of=date.today())
        app.open_book(str(path))
        estimate = next(item for item in app.db.iter_scheduled() if item.placeholder)
        estimate.estimate_evidence = {"months": 12, "source": "history"}
        with app.db.transaction("evidence") as txn:
            app.db.commit_scheduled(estimate, txn)

        dialog = ScheduleDialog(window, app.db, source=app.db.get_scheduled(estimate.handle))
        dialog.status.set_text("stale")
        dialog.kind.set_selected(0)
        # Choosing the kind checked the form again.
        assert dialog.status.get_text() == "" and dialog.save_button.get_sensitive()
        dialog._on_save(None)
        assert dialog.status.get_text() == ""
        stored = app.db.get_scheduled(estimate.handle)
        assert stored.placeholder is False and stored.estimate_evidence is None

        dialog = ScheduleDialog(window, app.db, source=stored)
        dialog.kind.set_selected(1)
        dialog._on_save(None)
        assert app.db.get_scheduled(estimate.handle).placeholder is True
