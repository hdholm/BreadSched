"""Commands over FSA claims, receivables and shared costs, and savings goals."""

from __future__ import annotations

import argparse
from datetime import date

from ..api.protocol import BookApi
from ..gen.lib import (
    FsaClaimEvent,
    Money,
    Split,
    Transaction,
)
from ..gen.services import (
    CloseClaim,
    ReopenClaim,
    SetReimbursementOverride,
)
from ..gen.services.receivables import (
    RecordWriteOff,
    SaveReceivable,
)
from ..presentation import (
    goal_status_text,
    plan_reimbursable_text,
    shared_cost_text,
)
from .common import (
    AddCommand,
    CommandError,
    add_server_options,
    book_api,
    emit,
    parse_date,
    table,
)


def _receivable_split(transaction: Transaction, index: int) -> Split:
    if not 1 <= index <= len(transaction.splits):
        raise CommandError(f"transaction has {len(transaction.splits)} split(s); no split {index}")
    return transaction.splits[index - 1]


def cmd_goals(args: argparse.Namespace) -> int:
    """List savings goals and what each has set aside, or add, fund, or close one."""
    from ..gen.services.savings_goals import AllocateToGoal, SaveSavingsGoal, SetGoalOverride

    writes = (args.add, args.allocate, args.close, args.reopen, args.delete, args.override)
    on = parse_date(args.on) or date.today()
    with book_api(args, "w" if any(writes) else "r") as book:
        if args.add:
            if not (args.account and args.target and args.by):
                raise CommandError("--account, --target, and --by are required with --add")
            by = parse_date(args.by)
            assert by is not None
            goal = book.save_savings_goal(
                SaveSavingsGoal(
                    name=args.add,
                    account=book.find_account(args.account).handle,
                    target_amount=Money(args.target),
                    target_date=by,
                    start_date=parse_date(args.start) or date.today(),
                    description=args.description or "",
                )
            )
            emit({"handle": goal.handle}, args, f"Added savings goal {goal.name} ({goal.handle})")
            return 0
        if args.override:
            if not args.scenario:
                raise CommandError("--scenario is required with --override")
            view = book.savings_goals(on)
            scenario = next((item for item in view.scenarios if item.name == args.scenario), None)
            if scenario is None:
                raise CommandError(f"no scenario named {args.scenario!r}")
            handle = book.find_savings_goal(args.override).handle
            buy_into = book.find_account(args.buy_into) if args.buy_into else None
            changed = book.set_goal_override(
                SetGoalOverride(
                    scenario.handle,
                    handle,
                    target_amount=Money(args.target) if args.target else None,
                    target_date=parse_date(args.by),
                    excluded=args.leave_out,
                    purchase_on=parse_date(args.buy_on),
                    purchase_account=buy_into.handle if buy_into else None,
                )
            )
            override = changed.effective_goal_overrides.get(handle)
            if override is None:
                text = f"{scenario.name} now follows the goal unchanged"
            elif override.excluded:
                text = f"{scenario.name} leaves the goal out"
            else:
                parts = [
                    f"target {override.target_amount.format()}" if override.target_amount else "",
                    f"by {override.target_date.isoformat()}" if override.target_date else "",
                    (
                        f"bought on {override.purchase_on.isoformat()} into "
                        f"{buy_into.full_name if buy_into else override.purchase_account}"
                        if override.purchase_on and override.purchase_account
                        else ""
                    ),
                ]
                text = f"{scenario.name} changes the goal: " + ", ".join(p for p in parts if p)
            emit(
                {
                    "scenario": scenario.handle,
                    "goal": handle,
                    "override": override.serialize() if override is not None else None,
                },
                args,
                text,
            )
            return 0
        if args.allocate:
            if not args.amount:
                raise CommandError("--amount is required with --allocate")
            target = book.find_savings_goal(args.allocate).handle
            goal = book.allocate_to_goal(
                AllocateToGoal(target, Money(args.amount), on, args.memo or "")
            )
            emit({"handle": goal.handle}, args, f"Added {args.amount} to the {goal.name} jar")
            return 0
        if args.close:
            goal = book.close_savings_goal(book.find_savings_goal(args.close).handle, on)
            emit({"handle": goal.handle}, args, f"Closed savings goal {goal.name}")
            return 0
        if args.reopen:
            goal = book.reopen_savings_goal(book.find_savings_goal(args.reopen).handle)
            emit({"handle": goal.handle}, args, f"Reopened savings goal {goal.name}")
            return 0
        if args.delete:
            book.delete_savings_goal(book.find_savings_goal(args.delete).handle)
            emit({"deleted": True}, args, "Deleted savings goal")
            return 0
        report = book.savings_goals(
            parse_date(args.as_of) or date.today(), include_closed=args.all
        ).report
    rows = [
        [
            item.goal.name,
            item.account_name,
            item.goal.target_date.isoformat(),
            item.target.format(),
            item.set_aside.format(),
            item.remaining.format(),
            goal_status_text(item),
        ]
        for item in report.goals
    ]
    text = (
        table(
            rows,
            ["goal", "account", "by", "target", "in the jar", "remaining", "status"],
            right={3, 4, 5},
        )
        + f"\nIn goal jars: {report.set_aside.format()}; "
        f"kept out of Available: {report.held.format()}"
        if rows
        else "No savings goals."
    )
    emit(
        {
            "as_of": report.as_of,
            "set_aside": report.set_aside,
            "held": report.held,
            "goals": [
                {
                    "handle": item.goal.handle,
                    "name": item.goal.name,
                    "account": item.goal.account,
                    "account_name": item.account_name,
                    "start_date": item.goal.start_date,
                    "target_date": item.goal.target_date,
                    "target": item.target,
                    "allocated": item.allocated,
                    "from_income": item.from_income,
                    "set_aside": item.set_aside,
                    "remaining": item.remaining,
                    "status": item.status,
                    "basis": item.basis,
                }
                for item in report.goals
            ],
        },
        args,
        text,
    )
    return 0


def _claim_event_text(event: FsaClaimEvent) -> str:
    def amount(value: Money | None) -> str:
        return value.format() if value is not None else "none"

    if event.kind == FsaClaimEvent.EOB_CHANGED:
        text = f"EOB changed from {amount(event.previous)} to {amount(event.current)}"
    else:
        text = "Closed" if event.kind == FsaClaimEvent.CLOSED else "Reopened"
    return f"{event.on.isoformat()} {text}" + (f": {event.note}" if event.note else "")


def _claim_from_transaction(book: BookApi, args: argparse.Namespace) -> int:
    """Show, or save with ``--track``, a new claim started from one transaction."""
    from ..api.typed_codec import to_data
    from ..gen.services import SaveClaim

    transaction = book.find_transaction(args.track or args.draft)
    draft = book.fsa_claim_draft(transaction.handle)
    if draft.claim is None:
        message = " ".join(draft.notes) or "That transaction is already on an FSA claim."
        if args.track:
            raise CommandError(message)
        emit(to_data(draft), args, message)
        return 0
    claim = draft.claim
    names = {record.account.handle: record.full_name for record in book.accounts()}
    values = {split.handle: split.value for split in transaction.splits}
    accounts = {split.handle: split.account for split in transaction.splits}
    lines = [
        f"Service date: {claim.service_date.isoformat()}",
        f"Provider: {claim.provider or '(none)'}",
    ]
    if claim.description:
        lines.append(f"Description: {claim.description}")
    for link in claim.payments:
        account = names.get(accounts.get(link.split, ""), "")
        lines.append(f"Healthcare payment: {values[link.split].format()} {account}".rstrip())
    for allocation in claim.allocations:
        paid = " (paid from the FSA card)" if allocation.reimbursements else ""
        lines.append(
            f"FSA allocation: {names.get(allocation.account, allocation.account)}, "
            f"funding year from {allocation.funding_year_start.isoformat()}{paid}"
        )
    if claim.receivable:
        lines.append("Payer covers part: linked reimbursable expense")
    lines.extend(draft.notes)
    if not args.track:
        heading = "New FSA claim (not saved; --track saves it):"
        emit(to_data(draft), args, "\n".join([heading, *lines]))
        return 0
    if not claim.allocations:
        raise CommandError(
            " ".join(draft.notes) or "The claim needs an FSA account and funding year."
        )
    saved = book.save_fsa_claim(SaveClaim(claim))
    emit(
        {"handle": saved.handle, "draft": to_data(draft)},
        args,
        "\n".join(
            [
                f"Tracked {transaction.description or 'the transaction'} as an FSA claim "
                f"({saved.handle[:8]}):",
                *lines,
            ]
        ),
    )
    return 0


def _claim_link_proposals(book: BookApi, args: argparse.Namespace) -> int:
    """FSA statement lines that clearly belong on one claim; link them all if asked."""
    from ..presentation import claim_role_label

    account = book.find_account(args.account).handle if args.account else None
    proposals = book.claim_link_proposals(account)
    payload: dict[str, object] = {
        "proposals": [
            {
                "claim": item.claim,
                "claim_label": item.claim_label,
                "transaction": item.transaction,
                "split": item.split,
                "role": item.role,
                "date": item.when,
                "description": item.description,
                "amount": item.amount,
                "reason": item.reason,
            }
            for item in proposals
        ]
    }
    if args.link_proposals:
        chosen = tuple((item.claim, item.transaction, item.split) for item in proposals)
        accepted = book.accept_claim_links(chosen)
        payload["linked"] = accepted.linked
        payload["unchanged"] = accepted.unchanged
        noun = "link" if accepted.linked == 1 else "links"
        emit(payload, args, f"Linked {accepted.linked} claim {noun}.")
        return 0
    if not proposals:
        emit(payload, args, "No proposed claim links.")
        return 0
    emit(
        payload,
        args,
        table(
            [
                [
                    item.when.isoformat(),
                    item.description,
                    item.amount.format(),
                    item.claim_label,
                    claim_role_label(item.role),
                    item.reason,
                ]
                for item in proposals
            ],
            ["Date", "Transaction", "Amount", "Claim", "As", "Why"],
            right={2},
        ),
    )
    return 0


def _fsa_years(book: BookApi, args: argparse.Namespace) -> int:
    """Open and recently closed FSA benefit years, with how each was used."""
    from ..presentation import fsa_account_text, fsa_usage_text

    view = book.benefit_years(parse_date(args.as_of) or date.today())
    statuses = list(view.years)
    if args.account:
        handle = book.find_account(args.account).handle
        statuses = [status for status in statuses if status.account.handle == handle]
    payload = [
        {
            "account": view.name(status.account.handle),
            "dependent_care": status.dependent_care,
            "start": status.year.start,
            "through": status.year.through,
            "runout_through": status.year.runout_through,
            "phase": status.phase,
            "election": status.year.election,
            "funded": status.funded,
            "direct_payments": status.direct_payments,
            "reimbursements": status.reimbursements,
            "provider_refunds": status.provider_refunds,
            "repaid": status.repaid,
            "used": status.used,
            "remaining": status.remaining,
            "overage": status.overage,
            "forfeited": status.forfeited,
        }
        for status in statuses
    ]
    if not statuses:
        emit({"years": payload}, args, "No open FSA benefit years.")
        return 0
    rows = [
        [
            fsa_account_text(view.name(status.account.handle), status.dependent_care),
            status.label,
            status.phase,
            status.year.election.format(),
            status.funded.format(),
            status.used.format(),
            status.remaining.format(),
            fsa_usage_text(status),
        ]
        for status in statuses
    ]
    emit(
        {"years": payload},
        args,
        table(
            rows,
            [
                "FSA account",
                "Plan year",
                "Phase",
                "Election",
                "Funded",
                "Used",
                "Remaining",
                "How used",
            ],
            right={3, 4, 5, 6},
        ),
    )
    return 0


def cmd_claims(args: argparse.Namespace) -> int:
    """FSA claims grouped by status, account, funding year, or provider."""
    from ..gen.engine.fsa_claims import FsaClaimStatus
    from ..gen.services.claims import ClaimReportQuery

    changing = bool(args.close or args.reopen)
    if args.close and args.reopen:
        raise CommandError("use --close or --reopen, not both")
    if args.track and args.draft:
        raise CommandError("use --track or --draft, not both")
    writing = changing or args.link_proposals or args.track
    with book_api(args, "w" if writing else "r") as book:
        if args.track or args.draft:
            return _claim_from_transaction(book, args)
        if changing:
            claim = book.find_fsa_claim(args.close or args.reopen)
            on = parse_date(args.on) or date.today()
            if args.close:
                book.close_fsa_claim(CloseClaim(claim.handle, on, args.reason or ""))
            else:
                book.reopen_fsa_claim(ReopenClaim(claim.handle, on, args.note or ""))
            name = claim.provider or claim.description or "FSA claim"
            emit(
                {"handle": claim.handle},
                args,
                f"{'Closed' if args.close else 'Reopened'} the {name} claim "
                f"of {claim.service_date.isoformat()}",
            )
            return 0
        if args.years:
            return _fsa_years(book, args)
        if args.proposals or args.link_proposals:
            return _claim_link_proposals(book, args)
        if args.history:
            claim = book.find_fsa_claim(args.history)
            emit(
                {"handle": claim.handle, "events": [event.serialize() for event in claim.events]},
                args,
                "\n".join(_claim_event_text(event) for event in claim.events)
                or "No EOB changes, closings, or reopenings.",
            )
            return 0
        status = None
        if args.status:
            try:
                status = FsaClaimStatus(args.status)
            except ValueError as exc:
                choices = ", ".join(item.value for item in FsaClaimStatus)
                raise CommandError(f"--status must be one of {choices}") from exc
        report = book.fsa_claim_report(
            ClaimReportQuery(
                as_of=parse_date(args.as_of) or date.today(),
                by=args.by,
                account=book.find_account(args.account).handle if args.account else None,
                funding_year=parse_date(args.year),
                provider=args.provider,
                status=status,
                attention_only=args.attention,
            )
        )

        def money(value: Money) -> str:
            return value.format(parens_negative=True)

        payload = {
            "as_of": report.as_of,
            "by": report.by,
            "groups": [
                {
                    "label": group.label,
                    "claims": group.claims,
                    "net_paid": group.net_paid,
                    "reimbursable": group.reimbursable,
                    "reimbursed": group.reimbursed,
                    "rejected": group.rejected,
                    "remaining": group.remaining,
                    "attention": group.attention,
                }
                for group in report.groups
            ],
            "claims": [
                {
                    "handle": line.handle,
                    "service_date": line.summary.claim.service_date,
                    "provider": line.summary.claim.provider,
                    "account": line.account,
                    "funding_year": line.funding_year,
                    "status": line.summary.status.value,
                    "net_paid": line.summary.net_paid,
                    "reimbursed": line.summary.reimbursed,
                    "repaid": line.summary.repaid,
                    "over_reimbursed": line.summary.over_reimbursed,
                    "remaining": line.summary.remaining_reimbursable,
                    "forgone": line.summary.forgone,
                    "closed_on": line.summary.claim.closed_on,
                    "deadline": line.deadline,
                    "attention": [
                        {"code": item.code, "text": item.text} for item in line.attention
                    ],
                }
                for line in report.lines
            ],
        }
        if not report.lines:
            emit(payload, args, "No FSA claims match.")
            return 0
        heading = {
            "status": "Status",
            "account": "FSA account",
            "year": "Funding year",
            "provider": "Provider",
        }[report.by]
        groups = table(
            [
                [
                    group.label,
                    group.claims,
                    money(group.net_paid),
                    money(group.reimbursed),
                    money(group.rejected),
                    money(group.remaining),
                    group.attention or "",
                ]
                for group in (*report.groups, report.totals)
            ],
            [heading, "Claims", "Net paid", "Reimbursed", "Rejected", "Remaining", "Attention"],
            right={1, 2, 3, 4, 5, 6},
        )
        attention = [
            f"{line.summary.claim.service_date.isoformat()} "
            f"{line.summary.claim.provider or '(no provider)'}: {item.text}"
            for line in report.needing_attention
            for item in line.attention
        ]
        text = groups
        if attention:
            text += "\n\nNeeds attention:\n" + "\n".join(f"  {entry}" for entry in attention)
        emit(payload, args, text)
        return 0


def _receivable_costs(book: BookApi, args: argparse.Namespace) -> int:
    """Each expense category's gross and net cost in a date range, as Plan shows it."""
    start, end = (parse_date(value) for value in args.costs)
    if start is None or end is None or end < start:
        raise CommandError("--costs needs a start date and an end date on or after it")
    rows = book.reimbursable_costs(start, end)
    payload = [
        {
            "account": row.account,
            "category": row.full_name,
            "gross": sum(row.gross, start=Money(0)).format(),
            "reimbursable": row.reimbursable_total.format(),
            "net": sum(row.actual, start=Money(0)).format(),
        }
        for row in rows
    ]
    text = (
        "\n".join(plan_reimbursable_text(row) for row in rows)
        if rows
        else "No expense category had reimbursements in that range."
    )
    emit(payload, args, text)
    return 0


def _scenario_expectation(book: BookApi, args: argparse.Namespace) -> int:
    """Change, in one scenario, what a payer is expected to reimburse and when."""
    if not args.scenario:
        raise CommandError("--scenario NAME is required with --expect")
    scenario = next(
        (handle for handle, name in book.receivables_view().scenarios if name == args.scenario),
        None,
    )
    if scenario is None:
        raise CommandError(f"no scenario named {args.scenario!r}")
    receivable = book.find_receivable(args.expect)
    changed = book.set_reimbursement_override(
        SetReimbursementOverride(
            scenario,
            receivable.handle,
            amount=Money(args.amount) if args.amount else None,
            on=date.fromisoformat(args.on) if args.on else None,
        ),
    )
    overrides = changed.effective_reimbursement_overrides
    change = overrides.get(receivable.handle)
    emit(
        {
            "scenario": changed.name,
            "reimbursement_overrides": {
                handle: {"amount": item.amount, "on": item.on} for handle, item in overrides.items()
            },
        },
        args,
        f"{changed.name}: {receivable.payer} "
        + (
            "reimbursement expected as the reimbursable expense says"
            if change is None
            else ", ".join(
                part
                for part in (
                    f"pays {change.amount.format()}" if change.amount is not None else "",
                    f"on {change.on.isoformat()}" if change.on is not None else "",
                )
                if part
            )
        ),
    )
    return 0


def cmd_receivables(args: argparse.Namespace) -> int:
    """List reimbursable expenses, add or resolve one, or link ledger splits."""
    read_only = not (
        args.add
        or args.attach_expense
        or args.attach_reimbursement
        or args.detach
        or args.dispute
        or args.clear_dispute
        or args.write_off
        or args.delete
        or args.accept_proposals
        or args.expect
    )
    with book_api(args, "r" if read_only else "w") as book:
        if args.costs:
            return _receivable_costs(book, args)
        if args.expect:
            return _scenario_expectation(book, args)
        if args.proposals or args.accept_proposals:
            proposals = book.reimbursement_proposals()
            if args.accept_proposals:
                accepted = book.accept_reimbursements(
                    tuple((p.receivable, p.transaction, p.split) for p in proposals)
                )
                emit(
                    {"linked": accepted.linked, "unchanged": accepted.unchanged},
                    args,
                    f"Linked {accepted.linked} reimbursement(s); "
                    f"{accepted.unchanged} left unchanged",
                )
                return 0
            emit(
                [
                    {
                        "receivable": item.receivable,
                        "payer": item.payer,
                        "transaction": item.transaction,
                        "split": item.split,
                        "date": item.when,
                        "description": item.description,
                        "amount": item.amount.format(),
                        "remaining_after": item.remaining_after.format(),
                        "reason": item.reason,
                    }
                    for item in proposals
                ],
                args,
                table(
                    [
                        [
                            item.when.isoformat(),
                            item.description,
                            item.payer,
                            item.amount.format(),
                            item.remaining_after.format(parens_negative=True),
                            item.reason,
                        ]
                        for item in proposals
                    ],
                    ["date", "description", "payer", "amount", "remaining after", "why"],
                    right={3, 4},
                )
                if proposals
                else "No unlinked credits clearly reimburse an open receivable.",
            )
            return 0
        if args.add:
            if not args.incurred:
                raise CommandError("--incurred DATE is required with --add")
            receivable = book.save_receivable(
                SaveReceivable(
                    incurred_date=date.fromisoformat(args.incurred),
                    payer=args.add,
                    description=args.description or "",
                    expected_amount=Money(args.expected) if args.expected else None,
                    expected_cash_date=(
                        date.fromisoformat(args.expected_cash_date)
                        if args.expected_cash_date
                        else None
                    ),
                    account=book.find_account(args.account).handle if args.account else None,
                ),
            )
            emit(
                {"handle": receivable.handle, "payer": receivable.payer},
                args,
                f"Saved receivable for {receivable.payer}",
            )
            return 0
        if args.attach_expense or args.attach_reimbursement:
            receivable = book.find_receivable(args.attach_expense or args.attach_reimbursement)
            if not args.transaction or not args.split_index:
                raise CommandError("--transaction and --split-index are required")
            transaction = book.find_transaction(args.transaction)
            split = _receivable_split(transaction, args.split_index)
            role = "expense" if args.attach_expense else "reimbursement"
            book.link_receivable_split(receivable.handle, transaction.handle, split.handle, role)
            emit(
                {"handle": receivable.handle},
                args,
                f"Linked {'expense' if args.attach_expense else 'reimbursement'} split "
                f"to receivable for {receivable.payer}",
            )
            return 0
        if args.detach:
            receivable = book.find_receivable(args.detach)
            if not args.transaction or not args.split_index:
                raise CommandError("--transaction and --split-index are required")
            transaction = book.find_transaction(args.transaction)
            split = _receivable_split(transaction, args.split_index)
            book.detach_receivable_split(receivable.handle, transaction.handle, split.handle)
            emit({"handle": receivable.handle}, args, "Unlinked split from receivable")
            return 0
        if args.dispute:
            receivable = book.find_receivable(args.dispute)
            if not args.on:
                raise CommandError("--on DATE is required with --dispute")
            book.mark_disputed(receivable.handle, date.fromisoformat(args.on), args.note or "")
            emit({"handle": receivable.handle}, args, f"Disputed receivable for {receivable.payer}")
            return 0
        if args.clear_dispute:
            receivable = book.find_receivable(args.clear_dispute)
            book.clear_dispute(receivable.handle)
            emit({"handle": receivable.handle}, args, "Cleared the dispute")
            return 0
        if args.write_off:
            receivable = book.find_receivable(args.write_off)
            if not args.amount or not args.on:
                raise CommandError("--amount and --on DATE are required with --write-off")
            book.record_write_off(
                RecordWriteOff(
                    receivable=receivable.handle,
                    amount=Money(args.amount),
                    written_off_on=date.fromisoformat(args.on),
                    reason=args.reason or "",
                    account=book.find_account(args.into).handle if args.into else None,
                ),
            )
            emit(
                {"handle": receivable.handle},
                args,
                f"Wrote off {Money(args.amount).format()} for {receivable.payer}",
            )
            return 0
        if args.delete:
            receivable = book.find_receivable(args.delete)
            deleted = book.delete_receivable(receivable.handle)
            emit({"deleted": deleted}, args, f"Deleted receivable for {receivable.payer}")
            return 0
        view = book.receivables_view()
        summaries = [line.summary for line in view.receivables]
        shared = {line.summary.receivable.handle: line.shared_costs for line in view.receivables}
        names = {line.summary.receivable.handle: line.account_name for line in view.receivables}
        emit(
            [
                {
                    "handle": item.receivable.handle,
                    "payer": item.receivable.payer,
                    "description": item.receivable.description,
                    "incurred_date": item.receivable.incurred_date,
                    "expense_total": item.expense_total.format(),
                    "reimbursed": item.reimbursed.format(),
                    "written_off": item.written_off.format(),
                    "owed": item.owed.format(),
                    "remaining": item.remaining.format(),
                    "age_days": item.age_days,
                    "status": item.status.value,
                    "account": names[item.receivable.handle],
                    "fsa_claims": list(item.fsa_claims),
                    "shared_costs": [
                        {
                            "claim": cost.claim,
                            "expense": cost.expense.format(),
                            "payer_share": cost.payer_share.format(),
                            "fsa_share": cost.fsa_share.format(),
                            "your_share": cost.your_share.format(),
                            "waiting_eob": cost.waiting_eob,
                            "needs_review": cost.needs_review,
                            "over_allocated": cost.over_allocated.format(),
                        }
                        for cost in shared[item.receivable.handle]
                    ],
                }
                for item in summaries
            ],
            args,
            table(
                [
                    [
                        item.receivable.incurred_date.isoformat(),
                        item.receivable.payer,
                        item.receivable.description,
                        item.remaining.format(parens_negative=True),
                        item.status.label,
                        item.age_days,
                    ]
                    for item in summaries
                ],
                ["incurred", "payer", "description", "remaining", "status", "age (days)"],
                right={5},
            )
            + "".join(
                f"\nWarning: {item.receivable.payer} {item.receivable.description}".rstrip()
                + " is also claimed from the FSA; check that it is not expected back twice."
                for item in summaries
                if item.fsa_claims
            )
            + "".join(
                f"\n{item.receivable.payer} {item.receivable.description}".rstrip()
                + f" and its FSA claim: {shared_cost_text(cost)}."
                for item in summaries
                for cost in shared[item.receivable.handle]
            )
            if summaries
            else "No reimbursable expenses yet. Add one with --add PAYER --incurred DATE.",
        )
        return 0


def register(add: AddCommand) -> None:
    """Add the benefit subcommands."""
    claims_cmd = add(
        "claims",
        "FSA claims grouped by status, account, funding year, or provider, "
        "with those needing attention",
    )
    claims_cmd.add_argument(
        "--by",
        choices=("status", "account", "year", "provider"),
        default="status",
        help="how to group claims (default status)",
    )
    claims_cmd.add_argument("--account", metavar="ACCOUNT", help="only this FSA account")
    claims_cmd.add_argument(
        "--year", metavar="DATE", help="only this funding year (its start date)"
    )
    claims_cmd.add_argument("--provider", help="only this provider (ignoring case)")
    claims_cmd.add_argument(
        "--status",
        help="only this status (waiting_eob, open, partial, fully_reimbursed, "
        "closed_no_funds, needs_review, over_reimbursed, closed)",
    )
    claims_cmd.add_argument(
        "--attention", action="store_true", help="only claims needing attention"
    )
    claims_cmd.add_argument("--as-of", help="report on this date (default today)")
    claims_cmd.add_argument(
        "--close",
        metavar="CLAIM",
        help="stop pursuing what is left to reimburse on a claim (with --on and --reason)",
    )
    claims_cmd.add_argument(
        "--reopen", metavar="CLAIM", help="pursue a closed claim again (with --on and --note)"
    )
    claims_cmd.add_argument("--on", metavar="DATE", help="date to close or reopen (default today)")
    claims_cmd.add_argument("--reason", help="why the claim is closed")
    claims_cmd.add_argument("--note", help="why the claim is reopened")
    claims_cmd.add_argument(
        "--proposals",
        action="store_true",
        help="list FSA transactions (such as imported statement lines) that clearly "
        "belong on one claim",
    )
    claims_cmd.add_argument(
        "--link-proposals", action="store_true", help="link every proposed claim link"
    )
    claims_cmd.add_argument(
        "--years",
        action="store_true",
        help="list open FSA benefit years: funded, used (paid from the card, reimbursed, "
        "refunded to the card), and remaining",
    )
    claims_cmd.add_argument(
        "--track",
        metavar="TRANSACTION",
        help="save a new claim for this transaction's healthcare cost, with the FSA "
        "account and funding year inferred from its accounts",
    )
    claims_cmd.add_argument(
        "--draft",
        metavar="TRANSACTION",
        help="show the claim --track would save, without saving it",
    )
    claims_cmd.add_argument(
        "--history", metavar="CLAIM", help="list a claim's EOB changes, closings, and reopenings"
    )
    add_server_options(claims_cmd)
    claims_cmd.set_defaults(func=cmd_claims)

    receivables_cmd = add(
        "receivables",
        "List reimbursable expenses, add or resolve one, or link ledger splits",
    )
    receivables_cmd.add_argument(
        "--add", metavar="PAYER", help="create a receivable for this payer"
    )
    receivables_cmd.add_argument("--incurred", metavar="DATE", help="date the expense was incurred")
    receivables_cmd.add_argument(
        "--costs",
        nargs=2,
        metavar=("START", "END"),
        help="each expense category's gross cost, amount reimbursed or expected back, and "
        "net household cost between two dates, as the Plan shows them",
    )
    receivables_cmd.add_argument("--description", help="what the expense was for")
    receivables_cmd.add_argument("--expected", metavar="AMOUNT", help="amount expected back")
    receivables_cmd.add_argument(
        "--expected-cash-date", metavar="DATE", help="date the reimbursement is expected"
    )
    receivables_cmd.add_argument(
        "--account",
        metavar="ACCOUNT",
        help="Receivable account holding what is owed (default: one per currency)",
    )
    receivables_cmd.add_argument(
        "--attach-expense", metavar="RECEIVABLE", help="link the split recording the cost"
    )
    receivables_cmd.add_argument(
        "--attach-reimbursement",
        metavar="RECEIVABLE",
        help="link the split crediting money back",
    )
    receivables_cmd.add_argument(
        "--detach", metavar="RECEIVABLE", help="unlink a split (with --transaction --split-index)"
    )
    receivables_cmd.add_argument(
        "--transaction", metavar="TRANSACTION", help="transaction handle or unique prefix"
    )
    receivables_cmd.add_argument(
        "--split-index", type=int, metavar="N", help="1-based split position within --transaction"
    )
    receivables_cmd.add_argument(
        "--dispute", metavar="RECEIVABLE", help="mark a receivable as disputed (with --on)"
    )
    receivables_cmd.add_argument("--note", help="dispute note")
    receivables_cmd.add_argument(
        "--clear-dispute", metavar="RECEIVABLE", help="withdraw a reimbursable expense's dispute"
    )
    receivables_cmd.add_argument(
        "--write-off",
        metavar="RECEIVABLE",
        help="give up on collecting part or all of the balance (with --amount --on)",
    )
    receivables_cmd.add_argument("--amount", help="write-off or scenario amount")
    receivables_cmd.add_argument(
        "--on", metavar="DATE", help="date of the dispute or write-off, or the scenario's date"
    )
    receivables_cmd.add_argument("--reason", help="write-off reason")
    receivables_cmd.add_argument(
        "--into",
        metavar="ACCOUNT",
        help="expense account a write-off becomes (required for a charge recorded "
        "straight to a Receivable account; default: the expense's own)",
    )
    receivables_cmd.add_argument(
        "--proposals",
        action="store_true",
        help="list unlinked credits that clearly reimburse one open receivable",
    )
    receivables_cmd.add_argument(
        "--accept-proposals",
        action="store_true",
        help="link every current reimbursement proposal",
    )
    receivables_cmd.add_argument("--delete", metavar="RECEIVABLE", help="delete a receivable")
    receivables_cmd.add_argument(
        "--expect",
        metavar="RECEIVABLE",
        help="in --scenario, expect --amount back (0 for nothing) on --on DATE; with "
        "neither, the scenario expects what the reimbursable expense says",
    )
    receivables_cmd.add_argument("--scenario", metavar="NAME", help="saved scenario for --expect")
    add_server_options(receivables_cmd)
    receivables_cmd.set_defaults(func=cmd_receivables)

    goals_cmd = add(
        "goals",
        "List savings goals and what each jar holds, or add, fund, or close one",
    )
    goals_cmd.add_argument("--add", metavar="NAME", help="create a savings goal")
    goals_cmd.add_argument("--account", metavar="ACCOUNT", help="asset account holding the money")
    goals_cmd.add_argument("--target", metavar="AMOUNT", help="amount to have set aside")
    goals_cmd.add_argument("--by", metavar="DATE", help="target date")
    goals_cmd.add_argument(
        "--start", metavar="DATE", help="income from this date sets money aside (default today)"
    )
    goals_cmd.add_argument("--description", help="what the goal is for")
    goals_cmd.add_argument("--allocate", metavar="GOAL", help="set extra money aside (--amount)")
    goals_cmd.add_argument("--amount", help="amount to allocate")
    goals_cmd.add_argument("--memo", help="note for the allocation")
    goals_cmd.add_argument(
        "--close", metavar="GOAL", help="close a goal and release its jar (--on)"
    )
    goals_cmd.add_argument("--reopen", metavar="GOAL", help="reopen a closed goal")
    goals_cmd.add_argument("--delete", metavar="GOAL", help="delete a savings goal")
    goals_cmd.add_argument("--on", metavar="DATE", help="date of an allocation or closing")
    goals_cmd.add_argument("--as-of", help="report progress on this date (default today)")
    goals_cmd.add_argument("--all", action="store_true", help="include closed goals")
    goals_cmd.add_argument(
        "--override",
        metavar="GOAL",
        help="change a goal in one scenario (--scenario, with --target/--by, --buy-on with "
        "--buy-into, or --leave-out; none of those clears the change)",
    )
    goals_cmd.add_argument("--scenario", metavar="NAME", help="scenario for --override")
    goals_cmd.add_argument(
        "--leave-out", action="store_true", help="with --override: leave the goal out"
    )
    goals_cmd.add_argument(
        "--buy-on",
        metavar="DATE",
        help="with --override: the scenario spends the target on this date (on or after the "
        "target date)",
    )
    goals_cmd.add_argument(
        "--buy-into",
        metavar="ACCOUNT",
        help="with --buy-on: the expense or asset account the purchase goes to",
    )
    add_server_options(goals_cmd)
    goals_cmd.set_defaults(func=cmd_goals)
