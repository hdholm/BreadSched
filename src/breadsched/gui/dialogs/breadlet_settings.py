"""Edit → Preferences → Breadlets: every breadlet, and adding and removing packages.

Each breadlet is listed with its kind and where it came from: built into BreadSched,
installed into BreadSched's Python, or added here. **Add Breadlet Package…** chooses
a wheel file (``*.whl``) and adds it for this computer account through
``gen.plug.add_package``, which checks and loads it once before keeping anything;
each added package has a **Remove** button. A change applies at once, as the
registry is read again (``PluginManager.reload``) and the Dashboard redrawn; it is
not part of Preferences' **Save**. Built-in breadlets cannot be removed.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ...gen.plug import (
    BREADLET_KINDS,
    BreadletPackageError,
    PluginManager,
    add_package,
    added_packages,
    remove_package,
    store_location,
)
from ..gi_setup import Gio, GLib, Gtk, Pango

__all__ = ["BreadletSettings"]

#: Each kind as the list names it.
_KINDS = {
    "importer": "Importer",
    "exporter": "Exporter",
    "report": "Report",
    "dashboard": "Dashboard item",
}


class BreadletSettings(Gtk.Box):
    """The Breadlets tab; ``changed`` runs after a package is added or removed."""

    def __init__(self, changed: Callable[[], object] | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.changed = changed
        intro = Gtk.Label(
            label=(
                "Breadlets add importers, exporters, reports, and Dashboard items. Add one "
                "you trust from its wheel file (.whl): adding it runs its code, as "
                f"installing a program does. Added packages are kept in {store_location()} "
                "for this computer account."
            ),
            xalign=0,
            wrap=True,
        )
        self.append(intro)
        controls = Gtk.Box(spacing=8)
        self.add_button = Gtk.Button(label="Add Breadlet Package…")
        self.add_button.connect("clicked", self._choose)
        controls.append(self.add_button)
        self.status = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        self.status.add_css_class("dim")
        controls.append(self.status)
        self.append(controls)
        self.packages = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.append(self.packages)
        self.listing = Gtk.Grid(column_spacing=16, row_spacing=4)
        scroller = Gtk.ScrolledWindow(child=self.listing, vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(220)
        self.append(scroller)
        self.fill()

    # ------------------------------------------------------------------- list

    def fill(self) -> None:
        """Draw the added packages and every breadlet from the registry."""
        manager = PluginManager.instance()
        while (child := self.packages.get_first_child()) is not None:
            self.packages.remove(child)
        packages = added_packages()
        heading = Gtk.Label(label="Added packages", xalign=0)
        heading.add_css_class("total-row")
        self.packages.append(heading)
        if not packages:
            self.packages.append(Gtk.Label(label="None added.", xalign=0, css_classes=["dim"]))
        for package in packages:
            line = Gtk.Box(spacing=8)
            label = Gtk.Label(
                label=f"{package.name} {package.version}: {', '.join(package.breadlets)}",
                xalign=0,
                hexpand=True,
                ellipsize=Pango.EllipsizeMode.END,
            )
            line.append(label)
            remove = Gtk.Button(label="Remove")
            remove.update_property([Gtk.AccessibleProperty.LABEL], [f"Remove {package.name}"])
            remove.connect("clicked", lambda _button, name=package.name: self.remove(name))
            line.append(remove)
            line.package = package.name
            self.packages.append(line)
        for problem in manager.problems:
            self.packages.append(
                Gtk.Label(
                    label=f"{problem.name} did not load: {problem.reason}",
                    xalign=0,
                    wrap=True,
                    css_classes=["negative"],
                )
            )

        while (child := self.listing.get_first_child()) is not None:
            self.listing.remove(child)
        for column, title in enumerate(("Breadlet", "Kind", "From")):
            label = Gtk.Label(label=title, xalign=0)
            label.add_css_class("summary-label")
            self.listing.attach(label, column, 0, 1, 1)
        row = 1
        for kind in BREADLET_KINDS:
            for plugin in manager.by_category(kind):
                for column, text in enumerate((plugin.name, _KINDS.get(kind, kind), plugin.source)):
                    cell = Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END)
                    cell.set_tooltip_text(plugin.description or None)
                    self.listing.attach(cell, column, row, 1, 1)
                row += 1

    def listed(self) -> list[tuple[str, str, str]]:
        """Each breadlet's name, kind, and source as listed, for tests."""
        found = []
        for row in range(1, 10_000):
            cells = [self.listing.get_child_at(column, row) for column in range(3)]
            if cells[0] is None:
                break
            found.append(tuple(cell.get_label() for cell in cells))
        return found

    # --------------------------------------------------------------- changing

    def _choose(self, _button) -> None:
        dialog = Gtk.FileDialog(title="Add a breadlet package")
        wheels = Gtk.FileFilter(name="Breadlet packages (*.whl)")
        wheels.add_pattern("*.whl")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(wheels)
        dialog.set_filters(filters)
        dialog.set_default_filter(wheels)

        def chosen(file_dialog, result) -> None:
            try:
                path = file_dialog.open_finish(result).get_path()
            except GLib.Error:
                return
            self.add(path)

        dialog.open(self.get_root(), None, chosen)

    def add(self, path: str | Path, *, replace: bool | None = None) -> str:
        """Add the package in ``path``; a newer version of one already added replaces
        it. Returns what the person is told."""
        try:
            package = add_package(path, replace=bool(replace))
        except BreadletPackageError as error:
            if error.code == "breadlets.package.exists" and replace is None:
                return self.add(path, replace=True)
            return self._say(str(error), problem=True)
        return self._done(f"Added {package.name} {package.version}.")

    def remove(self, name: str) -> str:
        try:
            package = remove_package(name)
        except BreadletPackageError as error:
            return self._say(str(error), problem=True)
        return self._done(f"Removed {package.name} {package.version}.")

    def _done(self, message: str) -> str:
        PluginManager.reload()
        self.fill()
        if self.changed is not None:
            self.changed()
        return self._say(message)

    def _say(self, message: str, *, problem: bool = False) -> str:
        self.status.set_text(message)
        if problem:
            self.status.add_css_class("negative")
        else:
            self.status.remove_css_class("negative")
        return message
