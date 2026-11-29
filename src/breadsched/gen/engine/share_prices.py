"""``price`` and ``shares`` for a schedule that buys or sells a security.

A schedule's leg in a retirement or investment account holding a security may use
two formula names: ``price``, the security's price per share in the reporting
currency, and ``shares``, the shares the account holds. ``25 * price`` sells 25
shares; ``0.1 * shares * price`` sells a tenth of the holding. What they stand for
depends on where the schedule is evaluated:

- entering an occurrence, and the Plan: the latest quote on or before the
  occurrence (never later than today), and the shares held then. The Plan does not
  grow the price;
- the Projection: the scenario's modeled price, which starts at that latest quote
  and grows at the account's projected return, and the shares the projection holds
  then (``projection``).

A schedule using either name must have exactly one leg in a security account
(``security_leg``); the schedule service refuses any other.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from ..db.sqlite import DbSQLite
from ..lib.account import AccountType
from ..lib.money import Money
from ..lib.scenario import ScenarioSchedule
from ..lib.schedule_versions import ScheduledVersion
from ..lib.scheduled import ScheduledSplit, ScheduledTransaction, uses_share_names
from . import valuation
from .currency import reporting_currency_handle

__all__ = ["attach", "security_accounts", "security_leg", "share_values", "uses_share_names"]


def _is_security(db: DbSQLite, handle: str) -> bool:
    account = db.get_account(handle)
    if account is None or account.atype not in {AccountType.INVESTMENT, AccountType.RETIREMENT}:
        return False
    commodity = db.get_commodity(account.commodity) if account.commodity else None
    return commodity is not None and not commodity.is_currency


def security_accounts(
    db: DbSQLite, splits: list[ScheduledSplit], versions: list[ScheduledVersion]
) -> list[str]:
    """The security accounts a schedule's legs (template and versions) name."""
    handles = [split.account for split in splits] + [
        split.account for version in versions for split in version.splits
    ]
    return sorted({handle for handle in handles if _is_security(db, handle)})


def security_leg(db: DbSQLite, schedule: ScheduledTransaction | ScenarioSchedule) -> str | None:
    """The one security account ``price`` and ``shares`` refer to, if exactly one."""
    found = security_accounts(db, schedule.splits, schedule.versions)
    return found[0] if len(found) == 1 else None


def share_values(db: DbSQLite, account: str, when: date | None) -> dict[str, Any]:
    """The latest ``price`` (reporting currency, per share) and ``shares`` held, on
    ``when`` but never later than today; nothing when the security has no usable
    quote, so a formula using ``price`` then cannot be evaluated."""
    today = date.today()
    as_of = min(when, today) if when is not None else today
    valued = valuation.account_value(db, account, as_of=as_of)
    if valued.source != "market" or valued.missing_quote or valued.price is None:
        return {}
    shares = valued.quantity if valued.quantity is not None else Money(0)
    if shares:
        total = valued.total
        price = Money(total.numerator * shares.denominator, total.denominator * shares.numerator)
    elif valued.currency is not None and valued.currency.handle == reporting_currency_handle(db):
        price = valued.price
    else:
        return {}
    return {"price": price, "shares": shares}


def attach(db: DbSQLite, schedule: ScheduledTransaction | ScenarioSchedule) -> None:
    """Give a schedule that uses ``price`` or ``shares`` what they stand for in ``db``."""
    if not uses_share_names(schedule.splits, schedule.versions):
        return
    account = security_leg(db, schedule)
    if account is None:
        schedule.share_values = lambda _when: {}
        return
    schedule.share_values = lambda when: share_values(db, account, when)
