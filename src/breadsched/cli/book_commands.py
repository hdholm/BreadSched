"""Commands that create, protect, inspect, open, or export a whole book.

The ``gnucash`` subcommand reads a GnuCash book directly without importing it,
which is the behaviour gnucash-cli provides through the GnuCash Python bindings.
Here it is done by reading the file, so no GnuCash installation is required.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from ..gen.db.sqlite import DbSQLite
from ..gen.lib import (
    Account,
    AccountType,
)
from ..gen.sample_book import create_sample_book
from ..user_guide import GUIDE_PARTS, guide_part, read_guide
from .common import (
    AddCommand,
    CommandError,
    add_server_options,
    book_api,
    emit,
    open_book,
    parse_date,
    resolve_account,
    table,
)

if TYPE_CHECKING:
    from ..api.discovery import HostRecord


def cmd_init(args: argparse.Namespace) -> int:
    if Path(args.book).exists():
        raise CommandError(f"{args.book} already exists")
    db = open_book(args.book)
    with db.transaction("Create book") as txn:
        root = Account(name="Root", atype=AccountType.ROOT)
        db.add_account(root, txn)
        for name, atype in (
            ("Assets", AccountType.ASSET),
            ("Liabilities", AccountType.LIABILITY),
            ("Income", AccountType.INCOME),
            ("Expenses", AccountType.EXPENSE),
            ("Equity", AccountType.EQUITY),
        ):
            db.add_account(
                Account(name=name, atype=atype, parent=root.handle, placeholder=True), txn
            )
    db.set_metadata("book_name", Path(args.book).stem)
    db.close()
    emit({"book": args.book}, args, f"Created {args.book} with a top-level chart of accounts")
    return 0


def cmd_sample(args: argparse.Namespace) -> int:
    """Create a clearly labeled, self-contained synthetic household book."""
    target = Path(args.book)
    if target.exists():
        raise CommandError(f"{target} already exists")
    reference = parse_date(args.as_of) or date.today()
    create_sample_book(target, as_of=reference)
    emit(
        {"book": str(target), "synthetic": True, "reference_date": reference},
        args,
        f"Created synthetic sample book {target}; no real financial data",
    )
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    """Create a consistent SQLite backup, including committed WAL contents."""
    db = open_book(args.book, "r")
    try:
        destination = db.backup_to(args.destination, overwrite=args.overwrite)
    finally:
        db.close()
    emit(
        {"book": args.book, "backup": destination},
        args,
        f"Backed up {args.book} to {destination}",
    )
    return 0


def cmd_guide(args: argparse.Namespace) -> int:
    """Print one part of the packaged user guide, or list the parts."""
    if args.list:
        emit(
            [{"part": part.id, "title": part.title} for part in GUIDE_PARTS],
            args,
            "\n".join(f"{part.id:<9} {part.title}" for part in GUIDE_PARTS),
        )
        return 0
    part = guide_part(args.part)
    text = read_guide(part.id)
    emit({"part": part.id, "title": part.title, "markdown": text}, args, text.rstrip("\n"))
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    """Restore a verified backup, preserving an overwritten book first."""
    destination = DbSQLite.restore_backup(args.source, args.destination, overwrite=args.overwrite)
    payload = {"backup": args.source, "book": destination}
    pre_restore = Path(str(destination) + ".pre-restore.bak")
    if pre_restore.exists():
        payload["pre_restore_backup"] = str(pre_restore)
    emit(payload, args, f"Restored {args.source} to {destination}")
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    """Bring a book from an earlier version to the current schema, keeping a backup."""
    from ..gen.db.sqlite import SCHEMA_VERSION, stored_schema_version

    path = Path(args.book)
    if not path.exists():
        raise CommandError(f"no book at {path}")
    before = stored_schema_version(path)
    db = open_book(str(path), "w")
    backup = db.migration_backup
    db.close()
    migrated = before is not None and before < SCHEMA_VERSION
    emit(
        {
            "schema_before": before,
            "schema": SCHEMA_VERSION,
            "migrated": migrated,
            "backup": backup if migrated else None,
        },
        args,
        f"Migrated {path} from schema {before} to {SCHEMA_VERSION}; backup at {backup}"
        if migrated
        else f"{path} already uses schema {SCHEMA_VERSION}; nothing to migrate",
    )
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    """Check SQLite integrity and logical book invariants without modifying the book."""
    report = DbSQLite.verify_path(args.book)
    payload = report.as_dict()
    from ..versioning import version_details, version_summary

    payload.update(version_details(native_schema_version=report.native_schema_version))
    version_line = version_summary()
    if report.ok:
        emit(
            payload,
            args,
            f"{version_line}\nBook verification passed: SQLite and logical checks are clean",
        )
        return 0
    lines = [version_line, "Book verification failed:"]
    lines.extend(f"  sqlite: {problem}" for problem in report.sqlite)
    lines.extend(f"  {issue.code}: {issue.message}" for issue in report.issues)
    emit(payload, args, "\n".join(lines))
    return 1


def cmd_export(args: argparse.Namespace) -> int:
    from ..plugins.export.csv_export import export_transactions

    if getattr(args, "format", "csv") == "gnucash":
        return _export_gnucash(args)

    db = open_book(args.book, "r")
    try:
        account = resolve_account(db, args.account).handle if args.account else None
        count = export_transactions(
            db,
            args.output,
            account=account,
            start=parse_date(args.start),
            end=parse_date(args.end),
        )
        emit({"rows": count, "output": args.output}, args, f"Wrote {count} rows to {args.output}")
        return 0
    finally:
        db.close()


def _export_gnucash(args: argparse.Namespace) -> int:
    """The whole book as a new GnuCash book, through the book server (its owner's)."""
    if args.account or args.start or args.end:
        raise CommandError("--account, --start and --end are for a CSV export")
    target = Path(args.output)
    if target.exists() and not args.replace:
        raise CommandError(f"{target} already exists; give --replace to replace it")
    with book_api(args, "r") as book:
        found = book.gnucash_book()
    found.save(target, replace=args.replace)
    lines = [f"Wrote a new GnuCash book to {target}: {found.summary()}"]
    if found.left_out:
        lines.append("Left out, as GnuCash has no place for them:")
        lines.extend(f"  {line}" for line in found.left_out)
    emit(
        {
            "output": str(target),
            "accounts": found.accounts,
            "transactions": found.transactions,
            "schedules": found.schedules,
            "prices": found.prices,
            "commodities": found.commodities,
            "left_out": list(found.left_out),
        },
        args,
        "\n".join(lines),
    )
    return 0


def cmd_attachment_folders(args: argparse.Namespace) -> int:
    """Set where a book's documents, and GnuCash's relative links, are looked up.

    Only the book's owner on this computer may change them, and no window does.
    """
    if (args.folder is None) == (args.gnucash_folder is None):
        raise CommandError("give --folder or --gnucash-folder")
    with book_api(args, "w") as book:
        if args.folder is not None:
            chosen = book.set_attachment_folder(args.folder)
            emit({"folder": chosen}, args, f"Attachment folder: {chosen}")
        else:
            chosen = book.set_source_link_folder(args.gnucash_folder)
            emit(
                {"gnucash_folder": chosen},
                args,
                f"GnuCash linked files resolve from: {chosen}",
            )
    return 0


def cmd_gnucash(args: argparse.Namespace) -> int:
    """Read a GnuCash book directly, without importing it."""
    from ..plugins.importer import gnucash_common, gnucash_sqlite

    fmt = gnucash_common.detect_format(args.source)
    if args.action == "info":
        emit({"path": args.source, "format": fmt}, args, f"{args.source}: {fmt}")
        return 0
    if fmt != "sqlite":
        raise CommandError(
            f"{args.source} is a {fmt} book; direct reading needs the SQLite format. "
            "Use 'breadsched import' to bring an XML book in."
        )
    if args.action == "accounts":
        rows = gnucash_sqlite.read_accounts(args.source)
        rows.sort(key=lambda r: r["full_name"])
        emit(
            rows,
            args,
            table(
                [[r["full_name"] or r["name"], r["type"], r["guid"][:8]] for r in rows],
                ["account", "type", "guid"],
            ),
        )
    elif args.action == "transactions":
        rows = gnucash_sqlite.read_transactions(
            args.source,
            account_guid=args.account,
            start=parse_date(args.start),
            end=parse_date(args.end),
        )
        emit(
            rows,
            args,
            table(
                [
                    [r["date"], r["description"][:40], str(len(r["splits"])), r["guid"][:8]]
                    for r in rows
                ],
                ["date", "description", "splits", "guid"],
                right={2},
            ),
        )
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    """Serve the browser interface on this machine."""
    return _serve_book(args, open_browser=args.open, read_only=args.read_only)


def cmd_serve(args: argparse.Namespace) -> int:
    """Serve a book to other interfaces (#358)."""
    return _serve_book(args, open_browser=False, read_only=False)


def _add_more_books(parser: argparse.ArgumentParser) -> None:
    """Further books for the same host."""
    parser.add_argument(
        "more_books",
        nargs="*",
        metavar="BOOK",
        help="more books to serve on the same address; a request names the one it is for",
    )


def _add_listener_options(parser: argparse.ArgumentParser) -> None:
    """Options for serving through a TLS reverse proxy (#358)."""
    parser.add_argument(
        "--trusted-origin",
        action="append",
        default=[],
        metavar="ORIGIN",
        help="also accept pages from this https:// origin (a TLS proxy in front); repeatable",
    )
    parser.add_argument(
        "--token-file",
        metavar="PATH",
        help="keep the token in this private file (created if absent) instead of printing it",
    )


def _serve_book(args: argparse.Namespace, *, open_browser: bool, read_only: bool) -> int:
    """Hold the books and serve them on one address until Ctrl+C.

    One host serves every book named; a request names the book it is
    for. A writable server publishes each book's address (``api.discovery``) so other
    commands for the same book connect to it instead of failing on the writer lock,
    and itself as the account's host, which a later ``serve`` joins rather than
    starting another server.
    """
    from ..api.discovery import (
        find_host,
        publish_host,
        publish_server,
        withdraw_host,
        withdraw_server,
    )
    from ..api.host import JoinedBooks
    from ..web.transport import serve, token_from_file, trusted_origin

    try:
        origins = tuple(trusted_origin(origin) for origin in args.trusted_origin)
        token = token_from_file(args.token_file) if args.token_file else None
    except (OSError, ValueError) as exc:
        raise CommandError(str(exc)) from exc
    paths = [args.book, *getattr(args, "more_books", [])]
    host = None if read_only else find_host()
    if host is not None and _join_host(host, paths, args, open_browser=open_browser):
        return 0
    with ExitStack() as books:
        dbs = [
            books.enter_context(closing(open_book(path, "r" if read_only else "w")))
            for path in paths
        ]
        try:
            httpd = serve(
                dbs,
                host=args.host,
                port=args.port,
                open_browser=open_browser,
                token=token,
                trusted_origins=origins,
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        except OSError as exc:
            raise CommandError(f"could not listen on {args.host}:{args.port}: {exc}") from exc
        base = f"http://{args.host}:{httpd.server_port}"
        host_record = None
        if not read_only:
            httpd.joined = JoinedBooks(httpd, base)
            host_record = publish_host(base)
        records = []
        for path, db in zip(paths, dbs, strict=True):
            lock = db.writer_lock_token
            if not read_only and lock is not None:
                book_id = httpd.books.get(db.path or "", "")
                records.append(publish_server(path, base, lock, book_id=book_id))
        where = paths[0] if len(paths) == 1 else f"{len(paths)} books"
        if token is None:
            print(f"BreadSched is serving {where} at {base}/#token={httpd.token}")
        else:
            print(f"BreadSched is serving {where} at {base}; the token is in {args.token_file}")
        if len(paths) > 1:
            for path, db in zip(paths, dbs, strict=True):
                print(f"  {path}: book {httpd.books.get(db.path or '', '')}")
        if origins:
            print("Pages from the trusted origins given may also use it.")
        if records:
            which = "this book" if len(records) == 1 else "these books"
            print(f"Other BreadSched commands for {which} use this server while it runs.")
            print("Serving another book now adds it to this server.")
        print("Press Ctrl+C to stop.")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            if host_record is not None:
                withdraw_host(host_record)
            for record in records:
                withdraw_server(record)
            httpd.shutdown()
            httpd.server_close()
            if httpd.joined is not None:
                httpd.joined.close_all()
        return 0


#: Seconds between checks that the host a book joined still runs.
HOST_CHECK_SECONDS = 1.0


def _join_host(
    host: HostRecord, paths: list[str], args: argparse.Namespace, *, open_browser: bool
) -> bool:
    """Have the account's running host serve ``paths`` until Ctrl+C or it stops.

    False if it does not answer, so this command serves them itself."""
    import time

    from ..api import ApiError
    from ..api.discovery import find_host
    from ..api.http_client import HttpBookClient
    from ..api.users import device_token

    client = HttpBookClient(host.url, device_token(), host_files=True)
    joined: list[str] = []
    try:
        for path in paths:
            try:
                book_id = client.host_open(str(Path(path).expanduser().resolve()))
            except ApiError as exc:
                if exc.code == "server.unreachable" and not joined:
                    return False
                raise CommandError(f"could not serve {path}: {exc}") from exc
            joined.append(book_id)
            print(f"BreadSched's running server at {host.url} now serves {path} (book {book_id}).")
        ignored = [
            name
            for name, given in (
                ("--port", args.port != 8765),
                ("--trusted-origin", bool(args.trusted_origin)),
                ("--token-file", bool(args.token_file)),
                ("--open", open_browser),
            )
            if given
        ]
        if ignored:
            print(f"It keeps its own settings; {', '.join(ignored)} did not apply.")
        print("Press Ctrl+C to stop serving it.")
        try:
            while find_host() == host:
                time.sleep(HOST_CHECK_SECONDS)
            print("The server stopped.")
        except KeyboardInterrupt:
            print("\nStopped.")
    finally:
        for book_id in joined:
            try:
                client.host_close(book_id)
            except ApiError:
                pass  # the host stopped, and the book with it
    return True


def cmd_gui(args: argparse.Namespace) -> int:
    """Hand off to the GUI launcher.

    Imported here rather than at module scope so the CLI keeps working on a
    machine with no GTK installed, which the architecture tests enforce.
    """
    from ..gui.launcher import main as launch

    return launch([args.book] if args.book else [])


def register(add: AddCommand) -> None:
    """Add the book subcommands."""
    init = add("init", "Create a new book with a starter chart of accounts")
    init.set_defaults(func=cmd_init)

    sample = add("sample", "Create a synthetic household book for learning")
    sample.add_argument("--as-of", help="reference date for sample events (YYYY-MM-DD)")
    sample.set_defaults(func=cmd_sample)

    backup = add("backup", "Create a consistent backup of a book")
    backup.add_argument("destination", help="path to write the backup")
    backup.add_argument("--overwrite", action="store_true", help="replace an existing backup")
    backup.set_defaults(func=cmd_backup)

    restore = add("restore", "Restore a verified backup", needs_book=False)
    restore.add_argument("source", help="path to the backup")
    restore.add_argument("destination", help="path to restore the book")
    restore.add_argument(
        "--overwrite",
        action="store_true",
        help="replace an existing book after preserving a pre-restore backup",
    )
    restore.set_defaults(func=cmd_restore)

    migrate = add(
        "migrate",
        "Bring a book from an earlier version to the current schema, keeping a verified backup",
    )
    migrate.set_defaults(func=cmd_migrate)

    verify = add("verify", "Verify SQLite integrity and financial object relationships")
    verify.set_defaults(func=cmd_verify)

    guide = add("guide", "Print the user guide packaged with this release", needs_book=False)
    guide.add_argument(
        "part",
        nargs="?",
        default="overview",
        choices=[part.id for part in GUIDE_PARTS],
        help="which part to print (default: the overview)",
    )
    guide.add_argument("--list", action="store_true", help="list the parts")
    guide.set_defaults(func=cmd_guide)

    export = add(
        "export",
        "Export transactions as CSV, or the whole book as a new GnuCash book (--format gnucash)",
    )
    export.add_argument("output")
    export.add_argument(
        "--format",
        choices=("csv", "gnucash"),
        default="csv",
        help="csv: one row per split; gnucash: a new GnuCash book, to move to GnuCash",
    )
    export.add_argument("--account", help="CSV only: one account's transactions")
    export.add_argument("--start", help="CSV only: from this date")
    export.add_argument("--end", help="CSV only: through this date")
    export.add_argument(
        "--replace", action="store_true", help="GnuCash only: replace an existing file"
    )
    export.set_defaults(func=cmd_export)

    folders = add(
        "attachment-folders",
        "Set where the book's documents and GnuCash's relative linked files are found",
    )
    folders.add_argument(
        "--folder",
        metavar="DIR",
        help="the attachment folder (relative to the book; '' restores the default)",
    )
    folders.add_argument(
        "--gnucash-folder",
        metavar="DIR",
        help="where relative GnuCash linked documents live (GnuCash's 'Path head for linked "
        "files'; '' restores the home folder)",
    )
    add_server_options(folders)
    folders.set_defaults(func=cmd_attachment_folders)

    gnucash = add("gnucash", "Read a GnuCash book directly, without importing", needs_book=False)
    gnucash.add_argument("action", choices=["info", "accounts", "transactions"])
    gnucash.add_argument("source", help="path to the GnuCash file")
    gnucash.add_argument("--account", help="filter by GnuCash account GUID")
    gnucash.add_argument("--start")
    gnucash.add_argument("--end")
    gnucash.set_defaults(func=cmd_gnucash)

    web = add("web", "Serve the browser interface on this machine")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=8765)
    web.add_argument("--open", action="store_true", help="open a browser window")
    web.add_argument("--read-only", action="store_true")
    _add_more_books(web)
    _add_listener_options(web)
    web.set_defaults(func=cmd_web)

    serve_cmd = add(
        "serve",
        "Hold a book and serve it to other BreadSched commands and browsers",
    )
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8765)
    _add_more_books(serve_cmd)
    _add_listener_options(serve_cmd)
    serve_cmd.set_defaults(func=cmd_serve)

    gui = add("gui", "Open the graphical interface", needs_book=False)
    gui.add_argument("book", nargs="?", help="book to open on start-up")
    gui.set_defaults(func=cmd_gui)
