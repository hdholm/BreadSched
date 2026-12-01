"""Open a web address in the person's browser, from any desktop window."""

from __future__ import annotations

from ..gi_setup import Gtk

__all__ = ["open_uri"]


def open_uri(parent: Gtk.Window | None, url: str) -> str:
    """Show ``url`` in the default browser, above ``parent``; returns ``url``."""
    launcher = getattr(Gtk, "UriLauncher", None)  # GTK 4.10 and later
    if launcher is not None:
        launcher.new(url).launch(parent, None, None, None)
    else:
        Gtk.show_uri(parent, url, 0)
    return url
