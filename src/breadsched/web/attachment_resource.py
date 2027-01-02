"""HTTP input and output for transaction tags and linked documents.

This adapter parses the browser's requests into ``services.attachments`` and
translates the results; validation and every write stay in the service, so a
rejected request leaves the stored transaction unchanged. A document is served
only when the transaction lists it, and the browser can link or relink only a web
address or a file inside the attachment folder (``contained_location``). A location
can still reach the book another way (a link made on the book's own computer, or the
link an imported GnuCash book carries), so a caller that is not a program on that
computer is sent a document only from inside the attachment folder or a chosen
GnuCash linked-files folder (``remotely_readable``): the routes cannot be used to
read an arbitrary file. The book server applies the linking confinement for every
request served over HTTP, the ``/api/v1`` routes included.
"""

from __future__ import annotations

import mimetypes
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from ..api.fields import text_field
from ..api.permissions import Permission, require_permission
from ..gen.db.sqlite import DbSQLite
from ..gen.engine import attachments as attachment_engine
from ..gen.engine.attachments import AttachmentStatus
from ..gen.lib.transaction import Transaction
from ..gen.services.attachments import remotely_readable
from ..gen.services.contracts import ServiceError
from ..presentation import service_error_message
from .controls import ResourceError

if TYPE_CHECKING:
    from .context import Api

#: The document types a browser may open in place (``accounts.js`` opens these, and
#: saves anything else): none of them runs script.
SAFE_DOCUMENT_TYPES = frozenset(
    {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "text/plain"}
)

__all__ = [
    "SAFE_DOCUMENT_TYPES",
    "attachment_content",
    "attachment_upload",
    "document_json",
    "transaction_attachment_link",
    "transaction_attachment_relink",
    "transaction_attachment_remove",
    "transaction_tags",
]

#: Largest document the browser may upload.
MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024


def _refuse(status: int, code: str, field: str) -> Exception:

    error = ServiceError(code, (field,))
    return ResourceError(status, code, error.fields, service_error_message(error))


def document_json(statuses: Iterable[AttachmentStatus]) -> list[dict[str, object]]:
    """Linked documents, with whether each can be found."""
    return [
        {
            "location": item.location,
            "kind": item.kind,
            "present": item.present,
            "missing": item.missing,
            "owner": item.owner,
            "path": str(item.path) if item.path is not None else None,
        }
        for item in statuses
    ]


def _documents(api: Api, transaction: Transaction) -> list[dict[str, object]]:
    return document_json(api.book.attachment_report(transaction=transaction.handle).attachments)


def _changed(api: Api, transaction: Transaction) -> dict[str, object]:
    return {
        "handle": transaction.handle,
        "tags": list(transaction.tags),
        "documents": _documents(api, transaction),
    }


def transaction_tags(api: Api, payload: Mapping[str, Any]) -> dict[str, object]:
    """Replace a transaction's tags: ``{"transaction": handle, "tags": [text, ...]}``."""
    tags = payload.get("tags")
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise ValueError("tags must be a list of text")
    return _changed(api, api.book.set_tags(text_field(payload, "transaction"), tags))


def transaction_attachment_link(api: Api, payload: Mapping[str, Any]) -> dict[str, object]:
    """Link a web address or a file already in the attachment folder."""
    transaction = text_field(payload, "transaction")
    # The book server confines the location to the attachment folder (or a web address).
    return _changed(api, api.book.link_attachment(transaction, text_field(payload, "location")))


def transaction_attachment_remove(api: Api, payload: Mapping[str, Any]) -> dict[str, object]:
    """Unlink a document; the file itself is kept."""
    transaction = text_field(payload, "transaction")
    return _changed(api, api.book.unlink_attachment(transaction, text_field(payload, "location")))


def transaction_attachment_relink(api: Api, payload: Mapping[str, Any]) -> dict[str, object]:
    """Point a moved or missing document at its place in the attachment folder."""
    transaction = text_field(payload, "transaction")
    location = text_field(payload, "location")
    target = text_field(payload, "to")
    return _changed(api, api.book.relink_attachment(transaction, location, target))


def attachment_upload(
    api: Api, db: DbSQLite, *, transaction: str, filename: str, content: bytes
) -> dict[str, object]:
    """Copy a browser-selected file into the attachment folder and link it."""
    return _changed(api, api.book.attach_content(transaction, filename, content))


def attachment_content(
    db: DbSQLite, transaction: str, location: str, *, local: bool = False
) -> tuple[bytes, str]:
    """The bytes and media type of one document the transaction lists.

    ``local`` says the request comes from a program on the book's own computer,
    which may read any file the transaction names; anyone else is sent only a file
    inside the book's document folders.
    """
    # Read from the book itself, so the role is checked here.
    require_permission(Permission.READ)
    stored = db.get_transaction(transaction)
    if stored is None:
        raise _refuse(404, "transaction.not_found", "transaction")
    item = next(
        (entry for entry in attachment_engine.statuses(db, stored) if entry.location == location),
        None,
    )
    if item is None:
        raise _refuse(404, "attachment.not_found", "location")
    if item.kind == "web" or item.path is None:
        raise _refuse(400, "attachment.web_address", "location")
    if not local and not remotely_readable(db, item):
        raise _refuse(403, "attachment.local_only", "location")
    if not item.path.is_file():
        raise _refuse(404, "attachment.missing", "location")
    kind = mimetypes.guess_type(item.path.name)[0] or "application/octet-stream"
    # Anything else (a web page, a script, an SVG image) would run as this site if
    # opened, with the reader's session: it is only ever saved, as bytes.
    if kind not in SAFE_DOCUMENT_TYPES:
        kind = "application/octet-stream"
    return item.path.read_bytes(), kind
