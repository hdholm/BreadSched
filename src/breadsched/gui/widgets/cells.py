"""Small pieces every desktop dialog builds the same way: a status line, a cleared
grid, a table cell.

Each dialog had its own copy (one marking its errors with the theme's ``error``
class rather than the app's ``negative``); they now share these.
"""

from __future__ import annotations

from ..gi_setup import Gtk

__all__ = ["clear_children", "show_status", "text_cell"]


def show_status(label: Gtk.Label, text: str, error: bool = False) -> None:
    """Show ``text`` on a dialog's status line, in the error colour when ``error``."""
    label.set_text(text)
    if error:
        label.add_css_class("negative")
    else:
        label.remove_css_class("negative")


def clear_children(container: Gtk.Widget) -> None:
    """Remove every child of a grid or box, to fill it again."""
    child = container.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        container.remove(child)
        child = following


def text_cell(text: str, *, numeric: bool = False) -> Gtk.Label:
    """A table cell: text at the start, or a number at the end in the numeric font."""
    label = Gtk.Label(label=text, xalign=1 if numeric else 0)
    if numeric:
        label.add_css_class("numeric")
    return label
