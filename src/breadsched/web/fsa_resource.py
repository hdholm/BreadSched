"""Web FSA Dashboard: benefit years, open claims, and the claim report.

Availability comes from ``gen/engine/fsa`` and the claims, their totals, and the
reasons one needs attention from ``gen/engine/fsa_claim_report``; this adapter
parses the grouping and serializes. The report, the benefit years, and the
claim-link proposals come from the book server, ``api.book`` (#354).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ..gen.engine.fsa_claim_report import GROUPINGS, ClaimGroup
from ..gen.services.claims import ClaimReportQuery
from ..presentation import FSA_UNCLAIMED_NOTE, claim_role_label, fsa_flow_text, fsa_usage_text

if TYPE_CHECKING:
    from .context import Api
    from .resources import QueryParams


def _amount(value) -> str:
    return str(value.to_decimal())


def _group(group: ClaimGroup) -> dict[str, object]:
    return {
        "key": group.key,
        "label": group.label,
        "claims": group.claims,
        "net_paid": _amount(group.net_paid),
        "reimbursable": _amount(group.reimbursable),
        "reimbursed": _amount(group.reimbursed),
        "rejected": _amount(group.rejected),
        "remaining": _amount(group.remaining),
        "attention": group.attention,
    }


def fsa_dashboard(api: Api, query: QueryParams) -> dict[str, object]:
    """Benefit years, the claims to show (``ClaimReport.dashboard_lines``), and claims
    grouped ``by``."""
    by = query.text("by") or "status"
    query.finish()
    if by not in GROUPINGS:
        from .resources import QueryError  # resources imports this module

        raise QueryError("query.invalid", ("by",))
    report = api.book.fsa_claim_report(ClaimReportQuery(by=by))
    years = api.book.benefit_years()
    return {
        "claims": [
            {
                "handle": line.handle,
                "service_date": line.summary.claim.service_date.isoformat(),
                "provider": line.summary.claim.provider,
                "account": line.account,
                "funding_year": line.funding_year,
                "deadline": line.deadline.isoformat() if line.deadline else None,
                "status": line.summary.status.label,
                "paid": _amount(line.summary.net_paid),
                "reimbursed": _amount(line.summary.reimbursed),
                "rejected": _amount(line.summary.rejected),
                "remaining": _amount(line.summary.remaining_reimbursable),
                "attention": [item.text for item in line.attention],
                "open_year": line.open_year,
            }
            # Every claim of an open benefit year, and older ones still open (#366).
            for line in report.dashboard_lines
        ],
        "report": {
            "by": report.by,
            "groups": [_group(group) for group in report.groups],
            "totals": _group(report.totals),
        },
        "attention": len(report.needing_attention),
        # Statement lines that clearly belong on one claim (writes nothing).
        "proposals": [
            {
                "claim": item.claim,
                "claim_label": item.claim_label,
                "transaction": item.transaction,
                "split": item.split,
                "role": item.role,
                "role_label": claim_role_label(item.role),
                "date": item.when.isoformat(),
                "description": item.description,
                "amount": _amount(item.amount),
                "reason": item.reason,
            }
            for item in api.book.claim_link_proposals()
        ],
        "years": [
            {
                "account": years.name(status.account.handle),
                "account_handle": status.account.handle,
                "start": status.year.start.isoformat(),
                "through": status.year.through.isoformat(),
                "runout_through": (
                    status.year.runout_through.isoformat() if status.year.runout_through else None
                ),
                "election": _amount(status.year.election),
                "funded": _amount(status.funded),
                "used": _amount(status.used),
                # The flows behind "used" (see engine/fsa_flows).
                "direct_payments": _amount(status.direct_payments),
                "reimbursements": _amount(status.reimbursements),
                "provider_refunds": _amount(status.provider_refunds),
                "repaid": _amount(status.repaid),
                "usage_text": fsa_usage_text(status),
                # The part of "used" no claim counts as reimbursed.
                "unclaimed": _amount(years.not_claimed(status)),
                "remaining": _amount(status.remaining),
                "dependent_care": status.dependent_care,
                "overage": _amount(status.overage),
                "carryover_limit": (
                    _amount(status.year.carryover_limit)
                    if status.year.carryover_limit is not None
                    else None
                ),
                "grace_through": (
                    status.year.grace_through.isoformat() if status.year.grace_through else None
                ),
                "carried_in": _amount(status.carried_in),
                "carried_over": _amount(status.carried_over),
                "forfeited": _amount(status.forfeited),
                "phase": status.phase,
            }
            for status in years.years
        ],
        "unclaimed_note": FSA_UNCLAIMED_NOTE,
        "unclaimed": [
            {
                "account": years.name(item.account),
                "account_handle": item.account,
                "year": item.year.isoformat(),
                "transaction": item.transaction,
                "split": item.split,
                "date": item.when.isoformat(),
                "description": item.description,
                "kind": item.kind.value,
                "kind_label": fsa_flow_text(item.kind),
                "amount": _amount(item.amount),
            }
            for item in years.unclaimed
        ],
    }


def fsa_claim_links_accept(api: Api, payload: Mapping[str, Any]) -> dict[str, object]:
    """Link the chosen claim-link proposals that are still on offer."""
    raw = payload.get("links")
    if not isinstance(raw, list) or not all(
        isinstance(item, list) and len(item) == 3 and all(isinstance(part, str) for part in item)
        for item in raw
    ):
        raise ValueError("links must be a list of [claim, transaction, split]")
    accepted = api.book.accept_claim_links(tuple((item[0], item[1], item[2]) for item in raw))
    return {"linked": accepted.linked, "unchanged": accepted.unchanged}
