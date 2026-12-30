"""What was spent from each savings goal: the payments matched to it.

A split matched to a goal carries an ordinary plan allocation whose key names the
goal (``lib.savings_goal.goal_key``). This module reads those back by goal, and as
the planned events the Plan counts for them: spending a goal's money is what the goal
was planned for, so up to its target it is planned where it was paid, and only what
passes the target is over plan.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from ..db.sqlite import DbSQLite
from ..lib.account import Account, AccountClass, AccountType
from ..lib.money import Money, money_sum
from ..lib.savings_goal import SavingsGoal, goal_handle
from ..lib.transaction import Split, Transaction

__all__ = ["GoalPayment", "can_spend_goal", "goal_payments"]


@dataclass(frozen=True, slots=True)
class GoalPayment:
    """One transaction's part in a goal: a refund's is negative."""

    transaction: Transaction
    amount: Money
    #: The part within the goal's target.
    covered: Money
    #: What it allocates, account by account.
    allocated: tuple[tuple[str, Money], ...]

    @property
    def when(self) -> date:
        return self.transaction.post_date

    def splits(self, amount: Money) -> tuple[tuple[str, Money], ...]:
        """The transaction's legs for ``amount`` of this payment: what it bought, and
        its share of what paid for it."""
        if not self.amount:
            return ()
        bought = [(account, value * (amount / self.amount)) for account, value in self.allocated]
        paid = [
            split
            for split in self.transaction.splits
            if split.value and (split.value > 0) != (self.amount > 0)
        ]
        total = money_sum(split.value for split in paid)
        if not total:
            return tuple(bought)
        return (*bought, *((split.account, split.value * (-amount / total)) for split in paid))


def can_spend_goal(goal: SavingsGoal, account: Account | None, split: Split) -> bool:
    """Whether ``split`` can be spending of ``goal``: something bought (an expense, an
    asset that is not cash) or a loan paid down. Money moved between cash accounts, a
    card payment, or the goal's own account spends nothing."""
    if account is None or not split.value or account.handle == goal.account:
        return False
    if account.account_class is AccountClass.EXPENSE or account.atype is AccountType.LOAN:
        return True
    return account.account_class is AccountClass.ASSET and not account.atype.is_cash_like


def goal_payments(db: DbSQLite) -> dict[str, list[GoalPayment]]:
    """Every goal's matched payments, in date order, by goal handle."""
    targets = {goal.handle: goal.target_amount for goal in db.iter_savings_goals()}
    if not targets:
        return {}
    found: dict[str, list[GoalPayment]] = {}
    spent: dict[str, Money] = {}
    for transaction in db.iter_goal_matched_transactions():
        allocated: dict[str, dict[str, Money]] = {}
        for split in transaction.splits:
            for item in split.plan_allocations:
                handle = goal_handle(item.occurrence)
                if handle in targets:
                    accounts = allocated.setdefault(handle, {})
                    accounts[split.account] = accounts.get(split.account, Money(0)) + item.amount
        for handle, accounts in allocated.items():
            amount = money_sum(accounts.values())
            before = spent.get(handle, Money(0))
            after = spent[handle] = before + amount
            target = targets[handle]
            covered = _within(after, target) - _within(before, target)
            found.setdefault(handle, []).append(
                GoalPayment(transaction, amount, covered, tuple(accounts.items()))
            )
    return found


def _within(amount: Money, target: Money) -> Money:
    """How much of ``amount`` spent a target covers."""
    return max(Money(0), min(amount, target))
