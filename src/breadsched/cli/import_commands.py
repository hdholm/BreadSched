"""Commands that bring outside data into a book, or write it back to GnuCash."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from ..gen.services import (
    ImportBook,
)
from ..gen.services.account_inference import AccountSuggestion, ApplyAccountSuggestions
from ..gen.services.gnucash_writeback import (
    ApplyWriteback,
)
from ..presentation import (
    reimbursement_notice,
)
from .common import (
    AddCommand,
    add_server_options,
    book_api,
    emit,
    parse_date,
)


def cmd_import(args: argparse.Namespace) -> int:
    """Through the book server (#358), so it works while another process holds the book."""
    since = None if args.since in ("last", "all") else parse_date(args.since)
    with book_api(args, "w") as book:
        result = book.import_book(
            ImportBook(
                source=args.source,
                format=args.format,
                include_scheduled=not args.no_scheduled,
                include_duplicates=args.include_duplicates,
                since=since,
                until=parse_date(args.until),
                since_last_import=args.since == "last",
                accounts=tuple(book.find_account(name).handle for name in args.account or ()),
            )
        ).result
        result.log_path = str(args.log_file) if args.log_file else None
        proposal_count = len(book.reimbursement_proposals())
        suggestions: tuple[AccountSuggestion, ...] = ()
        if not args.no_infer:
            suggestions = book.account_suggestions()
            if args.infer_apply:
                book.apply_account_suggestions(
                    ApplyAccountSuggestions(message="Apply relationships inferred on import")
                )

    emit(
        {
            "accounts": result.accounts,
            "transactions": result.transactions,
            "transactions_new": result.transactions_new,
            "transactions_refreshed": result.transactions_refreshed,
            "transactions_unchanged": result.transactions_unchanged,
            "transactions_removed": result.transactions_removed,
            "transactions_outside": result.transactions_outside,
            "limited_to": result.limited_to,
            "transactions_retained": result.transactions_retained,
            "transactions_held": result.transactions_held,
            "transactions_kept": result.transactions_kept,
            "possible_duplicates": result.possible_duplicates,
            "share_splits": result.share_splits,
            "splits": result.splits,
            "splits_new": result.splits_new,
            "splits_refreshed": result.splits_refreshed,
            "splits_unchanged": result.splits_unchanged,
            "splits_removed": result.splits_removed,
            "commodities": result.commodities,
            "prices": result.prices,
            "scheduled": result.scheduled,
            "skipped": result.skipped,
            "skipped_new": result.skipped_new,
            "skipped_repeated": result.skipped_repeated,
            "skipped_resolved": result.skipped_resolved,
            "skipped_by_reason": result.reasons(),
            "problems": [problem.as_dict() for problem in result.problems()],
            "warnings": result.warnings,
            "notices": result.notices,
            "source": result.source,
            "source_format": result.source_format,
            "source_identity": result.source_identity,
            "log_file": result.log_path,
            "reimbursement_proposals": proposal_count,
            "suggestions": [_suggestion_json(s) for s in suggestions],
        },
        args,
        f"Imported into {args.book}\n"
        + result.detail(limit=args.max_warnings)
        + _inference_note(suggestions, args.infer_apply)
        + _reimbursement_note(proposal_count),
    )
    return 0


def _reimbursement_note(count: int) -> str:
    notice = reimbursement_notice(count)
    return f"\n{notice} (breadsched receivables BOOK --proposals)" if notice else ""


def cmd_gnucash_writeback(args: argparse.Namespace) -> int:
    """Preview, or write chosen BreadSched changes back to the imported GnuCash book."""
    writing = bool(args.apply or args.all or args.keep_backups is not None)
    with book_api(args, "w" if writing else "r") as book:
        if args.keep_backups is not None:
            kept = book.set_writeback_keep_backups(args.keep_backups)
            if not (args.apply or args.all):
                emit({"keep_backups": kept}, args, f"Keeping {kept} backup(s)")
                return 0
        plan = book.writeback_preview()
        if args.apply or args.all:
            chosen = (
                [change.transaction for change in plan.changes]
                if args.all
                else [book.find_transaction(reference).handle for reference in args.apply]
            )
            outcome = book.apply_writeback(ApplyWriteback(tuple(chosen)))
            emit(
                {
                    "written": [change.transaction for change in outcome.written],
                    "backup": outcome.backup,
                },
                args,
                f"Wrote {len(outcome.written)} transaction(s) to {plan.source}; "
                f"backup {outcome.backup}",
            )
            return 0
        emit(
            {
                "source": plan.source,
                "keep_backups": book.writeback_keep_backups(),
                "changes": [
                    {
                        "transaction": change.transaction,
                        "date": change.post_date,
                        "description": change.description,
                        "kinds": list(change.kinds),
                        "details": list(change.details),
                    }
                    for change in plan.changes
                ],
                "unsupported": [
                    {
                        "transaction": item.transaction,
                        "date": item.post_date,
                        "description": item.description,
                        "reason": item.reason,
                    }
                    for item in plan.unsupported
                ],
            },
            args,
            "\n".join(
                [f"GnuCash book: {plan.source}"]
                + (
                    [
                        f"{change.post_date} {change.transaction[:8]} {change.description} "
                        f"[{', '.join(change.kinds)}]\n    " + "\n    ".join(change.details)
                        for change in plan.changes
                    ]
                    or ["Nothing to write."]
                )
                + [
                    f"not written: {item.post_date} {item.transaction[:8]} "
                    f"{item.description}: {item.reason}"
                    for item in plan.unsupported
                ]
            ),
        )
        return 0


def _inference_note(suggestions: Sequence[AccountSuggestion], applied: bool) -> str:
    """Tell the user what the importer noticed, without acting on it uninvited."""
    if not suggestions:
        return ""
    if applied:
        return (
            f"\n\nApplied {len(suggestions)} inferred relationship(s); "
            "'breadsched account list' shows them."
        )
    lines = [
        "",
        "",
        f"{len(suggestions)} relationship(s) could be inferred from this book:",
    ]
    lines += [
        f"  - {s.account_name}: {s.field} = {s.value} ({s.confidence:.0%})" for s in suggestions[:8]
    ]
    if len(suggestions) > 8:
        lines.append(f"  ... and {len(suggestions) - 8} more")
    lines.append("Run 'breadsched infer BOOK --apply' to accept them.")
    return "\n".join(lines)


def _suggestion_json(suggestion: AccountSuggestion) -> dict:
    return {
        "account": suggestion.account_name,
        "field": suggestion.field,
        "value": suggestion.value,
        "confidence": float(suggestion.confidence),
        "reason": suggestion.reason,
    }


def register(add: AddCommand) -> None:
    """Add the import subcommands."""
    imp = add("import", "Import a GnuCash book")
    imp.add_argument("source", help="path to the GnuCash file")
    imp.add_argument("--format", help="force an importer instead of detecting one")
    imp.add_argument("--no-scheduled", action="store_true", help="skip scheduled transactions")
    imp.add_argument("--max-warnings", type=int, default=10)
    imp.add_argument(
        "--since",
        default="last",
        metavar="DATE|last|all",
        help="import transactions dated from this day (YYYY-MM-DD); 'last' (the default) "
        "starts at the day this source was last imported, and 'all' takes every date",
    )
    imp.add_argument("--until", metavar="DATE", help="import transactions dated through this day")
    imp.add_argument(
        "--account",
        action="append",
        metavar="NAME",
        help="import only transactions in this account or one below it (repeatable); "
        "the account must already be in the book",
    )
    imp.add_argument(
        "--include-duplicates",
        action="store_true",
        help="QIF, OFX: also import rows matching a transaction already in the account on the "
        "same date for the same amount (held back by default)",
    )
    imp.add_argument(
        "--no-infer",
        action="store_true",
        help="skip looking for loan/asset links and card settings",
    )
    imp.add_argument(
        "--infer-apply",
        action="store_true",
        help="apply confident suggestions rather than only listing them",
    )
    add_server_options(imp)
    imp.set_defaults(func=cmd_import)

    writeback = add(
        "gnucash-writeback",
        "Preview, or write chosen changes back to the imported GnuCash book",
    )
    writeback.add_argument(
        "--apply",
        action="append",
        metavar="TRANSACTION",
        help="write this previewed transaction's changes (repeatable; handle or prefix)",
    )
    writeback.add_argument("--all", action="store_true", help="write every previewed change")
    writeback.add_argument(
        "--keep-backups", type=int, metavar="N", help="how many write-back backups to keep"
    )
    add_server_options(writeback)
    writeback.set_defaults(func=cmd_gnucash_writeback)
