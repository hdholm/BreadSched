"""Delete buttons that look alike and always ask first (#335), and the one
question asked before unsaved changes are lost (#504).

Every Delete in the desktop window is styled as destructive and asks "Delete …?"
before it removes anything, even where Ctrl+Z could restore it, so a slip of the
mouse never costs a record. The confirmation is one ``Gtk.AlertDialog`` with
**Cancel** (the default, also Escape) and **Delete**.

Leaving a register's half-typed transaction, closing a window with changes not
saved, or choosing another record in one, asks :func:`ask_unsaved`: **Cancel**
(also Escape) stays, **Discard** goes on without the changes, and **Save** (the
default) saves them first.
"""

from __future__ import annotations

from collections.abc import Callable

from ..gi_setup import GLib, Gtk

__all__ = [
    "CANCEL",
    "DELETE",
    "DISCARD",
    "SAVE",
    "ask_unsaved",
    "confirm_delete",
    "delete_button",
    "unsaved_message",
]

#: Button positions in the confirmation.
CANCEL, DELETE = 0, 1
#: Button positions in the unsaved-changes question (Cancel first, as above).
DISCARD, SAVE = 1, 2


def unsaved_message(*, editing: bool) -> str:
    """The question for a transaction being changed, or one being entered."""
    return (
        "Save your changes to this transaction?"
        if editing
        else "Save the transaction you were entering?"
    )


def ask_unsaved(
    widget: Gtk.Widget,
    answered: Callable[[int], None],
    *,
    message: str = "Save your changes?",
    detail: str = "They have not been saved.",
) -> Gtk.AlertDialog:
    """Ask whether to save changes before they would be lost; ``answered`` gets
    :data:`CANCEL` (also when dismissed), :data:`DISCARD`, or :data:`SAVE`."""
    alert = Gtk.AlertDialog(
        message=message,
        detail=detail,
        modal=True,
        buttons=["Cancel", "Discard", "Save"],
        cancel_button=CANCEL,
        default_button=SAVE,
    )

    def finished(dialog, result) -> None:
        try:
            choice = dialog.choose_finish(result)
        except GLib.Error:
            choice = CANCEL
        answered(choice)

    root = widget.get_root()
    alert.choose(root if isinstance(root, Gtk.Window) else None, None, finished)
    return alert


def confirm_delete(
    widget: Gtk.Widget,
    what: str,
    on_confirm: Callable[[], object],
    *,
    detail: str = "",
) -> Gtk.AlertDialog:
    """Ask whether to delete ``what``; ``on_confirm`` runs only after **Delete**."""
    alert = Gtk.AlertDialog(
        message=f"Delete {what}?",
        detail=detail,
        modal=True,
        buttons=["Cancel", "Delete"],
        cancel_button=CANCEL,
        default_button=CANCEL,
    )

    def answered(dialog, result) -> None:
        try:
            choice = dialog.choose_finish(result)
        except GLib.Error:
            return  # dismissed: nothing is deleted
        if choice == DELETE:
            on_confirm()

    root = widget.get_root()
    alert.choose(root if isinstance(root, Gtk.Window) else None, None, answered)
    return alert


def delete_button(
    what: str | Callable[[], str],
    on_confirm: Callable[[], object],
    *,
    label: str = "Delete",
    detail: str = "",
) -> Gtk.Button:
    """A destructive button that confirms deleting ``what`` before ``on_confirm``.

    ``what`` names the thing ("the rule for “Rent”"), or is a callable that names
    it when clicked, for a dialog whose loaded record changes.
    """
    button = Gtk.Button(label=label)
    button.add_css_class("destructive-action")

    def clicked(widget: Gtk.Button) -> None:
        name = what() if callable(what) else what
        confirm_delete(widget, name, on_confirm, detail=detail)

    button.connect("clicked", clicked)
    return button
