"""Statement reconciliation is shared, exact, atomic, and auditable."""

from __future__ import annotations

from datetime import date

import pytest

from breadsched.gen.engine import reconciliation
from breadsched.gen.lib import (
    Account,
    AccountType,
    Money,
    ReconcileState,
    ReconciliationStatus,
    Transaction,
)
from breadsched.gen.services import (
    AddStatementEntry,
    ReconciliationAction,
    StartReconciliation,
    UpdateReconciliation,
    add_statement_entry,
    cancel_reconciliation,
    complete_reconciliation,
    start_reconciliation,
    update_reconciliation,
)
from breadsched.gen.services.contracts import ServiceError


@pytest.fixture
def statement_book(db):
    root = Account(name="Root", atype=AccountType.ROOT)
    bank = Account(name="Household account", atype=AccountType.BANK, parent=root.handle)
    expense = Account(name="Household expense", atype=AccountType.EXPENSE, parent=root.handle)
    income = Account(name="Household income", atype=AccountType.INCOME, parent=root.handle)
    opening = Transaction.simple(date(2026, 1, 1), "Opening", bank.handle, income.handle, "1000")
    opening.split_for(bank.handle).reconcile = ReconcileState.RECONCILED
    opening.split_for(bank.handle).reconcile_date = date(2025, 12, 31)
    cleared = Transaction.simple(
        date(2026, 1, 10), "Cleared expense", expense.handle, bank.handle, "200"
    )
    cleared.split_for(bank.handle).reconcile = ReconcileState.CLEARED
    pending = Transaction.simple(
        date(2026, 1, 20), "Pending expense", expense.handle, bank.handle, "50"
    )
    future = Transaction.simple(
        date(2026, 2, 1), "Future expense", expense.handle, bank.handle, "25"
    )
    with db.transaction("Statement fixture") as txn:
        for account in (root, bank, expense, income):
            db.add_account(account, txn)
        for transaction in (opening, cleared, pending, future):
            db.add_transaction(transaction, txn)
    return bank, cleared, pending, future


def test_start_selects_cleared_activity_and_calculates_exact_difference(db, statement_book):
    bank, cleared, pending, _future = statement_book

    session = reconciliation.start(db, bank.handle, date(2026, 1, 31), "750")
    state = reconciliation.summary(db, session)

    assert session.status is ReconciliationStatus.OPEN
    assert state.opening_balance == Money("1000")
    assert state.selected_balance == Money("800")
    assert state.difference == Money("-50")
    # #362: a later entry is listed, marked, in case its date is wrong.
    assert [(item.description, item.after_statement) for item in state.candidates] == [
        ("Cleared expense", False),
        ("Pending expense", False),
        ("Future expense", True),
    ]
    assert session.selected_splits == [cleared.split_for(bank.handle).handle]

    balanced = reconciliation.set_selection(
        db,
        session.handle,
        [item.split for item in state.candidates if not item.after_statement],
    )
    assert balanced.balanced
    assert balanced.selected_balance == Money("750")
    assert pending.split_for(bank.handle).reconcile is ReconcileState.NOT_RECONCILED


def test_typed_reconciliation_service_preserves_start_update_complete_workflow(db, statement_book):
    bank, _cleared, _pending, _future = statement_book

    started = start_reconciliation(
        db,
        StartReconciliation(bank.handle, date(2026, 1, 31), Money("750")),
    )
    assert started.value is not None
    updated = update_reconciliation(
        db,
        UpdateReconciliation(
            started.value.reconciliation.handle,
            selected_splits=tuple(
                item.split for item in started.value.candidates if not item.after_statement
            ),
        ),
    )
    assert updated.value is not None and updated.value.balanced

    completed = complete_reconciliation(
        db,
        ReconciliationAction(started.value.reconciliation.handle),
    )

    assert completed.value is not None
    assert completed.value.status is ReconciliationStatus.COMPLETED


def test_typed_reconciliation_service_returns_stable_errors_without_writing(db, statement_book):
    bank, _cleared, _pending, _future = statement_book
    before = len(db.undo_stack)

    missing = start_reconciliation(
        db,
        StartReconciliation("missing", date(2026, 1, 31), Money("750")),
    )
    assert missing.errors == (ServiceError("reconciliation.account.not_found", ("account",)),)
    assert len(db.undo_stack) == before

    started = start_reconciliation(
        db,
        StartReconciliation(bank.handle, date(2026, 1, 31), Money("750")),
    )
    assert started.value is not None
    unbalanced = complete_reconciliation(
        db,
        ReconciliationAction(started.value.reconciliation.handle),
    )
    assert unbalanced.errors == (
        ServiceError("reconciliation.unbalanced", ("selected_splits", "ending_balance")),
    )


def test_completion_reconciles_selected_splits_atomically_and_can_be_reopened(db, statement_book):
    bank, _cleared, _pending, _future = statement_book
    session = reconciliation.start(db, bank.handle, date(2026, 1, 31), "750")
    state = reconciliation.summary(db, session)
    reconciliation.set_selection(
        db, session.handle, [item.split for item in state.candidates if not item.after_statement]
    )

    completed = reconciliation.complete(db, session.handle)

    assert completed.status is ReconciliationStatus.COMPLETED
    assert completed.completed_at is not None
    assert [event.action for event in completed.audit_events] == ["opened", "completed"]
    for candidate in state.candidates:
        if candidate.after_statement:
            continue
        transaction = db.get_transaction(candidate.transaction)
        split = next(item for item in transaction.splits if item.handle == candidate.split)
        assert split.reconcile is ReconcileState.RECONCILED
        assert split.reconcile_date == date(2026, 1, 31)
    assert db.verify_book() == []

    reopened = reconciliation.reopen(db, session.handle)
    assert reopened.status is ReconciliationStatus.OPEN
    assert [event.action for event in reopened.audit_events] == [
        "opened",
        "completed",
        "reopened",
    ]
    reopened_state = reconciliation.summary(db, reopened)
    assert reopened_state.balanced
    assert all(
        item.state is ReconcileState.CLEARED
        for item in reopened_state.candidates
        if not item.after_statement
    )


def test_unbalanced_completion_is_refused(db, statement_book):
    bank, _cleared, _pending, _future = statement_book
    session = reconciliation.start(db, bank.handle, date(2026, 1, 31), "750")

    with pytest.raises(ValueError, match="out of balance"):
        reconciliation.complete(db, session.handle)

    assert db.get_reconciliation(session.handle).status is ReconciliationStatus.OPEN


def test_cancel_retains_auditable_session_without_changing_splits(db, statement_book):
    bank, cleared, _pending, _future = statement_book
    bank_split = cleared.split_for(bank.handle)
    session = reconciliation.start(db, bank.handle, date(2026, 1, 31), "800")

    cancelled = reconciliation.cancel(db, session.handle)

    assert cancelled.status is ReconciliationStatus.CANCELLED
    assert cancelled.cancelled_at is not None
    assert [event.action for event in cancelled.audit_events] == ["opened", "cancelled"]
    stored = db.get_transaction(cleared.handle).split_for(bank.handle)
    assert stored.reconcile is bank_split.reconcile


def test_only_one_open_session_and_monotonic_completed_statements(db, statement_book):
    bank, _cleared, _pending, _future = statement_book
    session = reconciliation.start(db, bank.handle, date(2026, 1, 31), "800")
    with pytest.raises(ValueError, match="open reconciliation"):
        reconciliation.start(db, bank.handle, date(2026, 2, 28), "800")

    reconciliation.complete(db, session.handle)
    with pytest.raises(ValueError, match="must follow"):
        reconciliation.start(db, bank.handle, date(2026, 1, 31), "800")


def test_the_register_toggles_cleared_and_keeps_an_open_statement_in_step(db, statement_book):
    from breadsched.gen.services import ToggleCleared, toggle_cleared

    bank, cleared, pending, future = statement_book
    split = pending.split_for(bank.handle).handle
    result = toggle_cleared(db, ToggleCleared(pending.handle, split))
    assert result.value is ReconcileState.CLEARED
    assert db.get_transaction(pending.handle).split_for(bank.handle).reconcile is (
        ReconcileState.CLEARED
    )
    assert toggle_cleared(db, ToggleCleared(pending.handle, split)).value is (
        ReconcileState.NOT_RECONCILED
    )

    # With a statement open, clearing a candidate selects it and unclearing drops it;
    # an entry after the statement date is cleared but not selected.
    session = reconciliation.start(db, bank.handle, date(2026, 1, 31), "750")
    assert toggle_cleared(db, ToggleCleared(pending.handle, split)).ok
    assert split in db.get_reconciliation(session.handle).selected_splits
    assert reconciliation.summary(db, session.handle).balanced
    assert toggle_cleared(db, ToggleCleared(pending.handle, split)).ok
    assert split not in db.get_reconciliation(session.handle).selected_splits
    later = future.split_for(bank.handle).handle
    assert toggle_cleared(db, ToggleCleared(future.handle, later)).ok
    assert later not in db.get_reconciliation(session.handle).selected_splits


def test_reconciled_entries_change_only_through_their_statement(db, statement_book):
    from breadsched.gen.services import ToggleCleared, toggle_cleared

    bank, *_rest = statement_book
    opening = next(t for t in db.iter_transactions() if t.description == "Opening")
    before = opening.serialize()
    refused = toggle_cleared(
        db, ToggleCleared(opening.handle, opening.split_for(bank.handle).handle)
    )
    assert refused.errors == (ServiceError("reconciliation.split.locked", ("split",)),)
    assert db.get_transaction(opening.handle).serialize() == before
    missing = toggle_cleared(db, ToggleCleared(opening.handle, "no-such-split"))
    assert missing.errors[0].code == "reconciliation.split.missing"
    gone = toggle_cleared(db, ToggleCleared("no-such-transaction", "x"))
    assert gone.errors[0].code == "transaction.not_found"


def test_funds_in_and_out_total_the_checked_entries_separately(db, statement_book):
    """#362: GnuCash-style columns, each with its own checked total."""
    bank, _cleared, pending, _future = statement_book
    session = reconciliation.start(db, bank.handle, date(2026, 1, 31), "750")
    deposit = Transaction.simple(
        date(2026, 1, 25), "Refund", bank.handle, pending.splits[0].account, "30"
    )
    with db.transaction("Refund") as txn:
        db.add_transaction(deposit, txn)
    state = reconciliation.summary(db, session.handle)
    assert {item.description: item.funds_in for item in state.candidates} == {
        "Cleared expense": False,
        "Pending expense": False,
        "Refund": True,
        "Future expense": False,
    }
    state = reconciliation.set_selection(
        db, session.handle, [item.split for item in state.candidates if not item.after_statement]
    )
    assert state.selected_in == Money("30")
    assert state.selected_out == Money("250")
    assert state.selected_balance == Money("780")


def test_a_checked_later_entry_is_reconciled_with_the_statement(db, statement_book):
    """#362: an entry dated after the statement can still belong on it."""
    bank, _cleared, pending, future = statement_book
    session = reconciliation.start(db, bank.handle, date(2026, 1, 31), "725")
    state = reconciliation.set_selection(
        db, session.handle, [item.split for item in reconciliation.summary(db, session).candidates]
    )
    assert state.balanced
    reconciliation.complete(db, session.handle)
    stored = db.get_transaction(future.handle).split_for(bank.handle)
    assert stored.reconcile is ReconcileState.RECONCILED
    assert stored.reconcile_date == date(2026, 1, 31)
    # It counts toward the reconciled balance as of that statement, not after it.
    assert reconciliation.reconciled_balance(db, bank.handle, date(2026, 1, 31)) == Money("725")
    assert reconciliation.reconciled_balance(db, bank.handle, date(2026, 1, 15)) == Money("800")
    nxt = reconciliation.start(db, bank.handle, date(2026, 2, 28), "725")
    assert reconciliation.summary(db, nxt).opening_balance == Money("725")
    assert reconciliation.summary(db, nxt).candidates == ()


def test_the_starting_balance_is_the_reconciled_balance_on_the_statement_date(db, statement_book):
    """#362: shown before starting, to compare with the statement's previous balance."""
    bank, *_ = statement_book
    assert reconciliation.reconciled_balance(db, bank.handle, date(2026, 1, 31)) == Money("1000")
    assert reconciliation.reconciled_balance(db, bank.handle, date(2025, 12, 1)) == Money("0")


def test_a_statement_entry_is_added_cleared_and_checked_in_one_change(db, statement_book):
    """#362: a quick add for interest or a fee found on the statement."""
    bank, cleared, pending, _future = statement_book
    expense = pending.splits[0].account
    session = reconciliation.start(db, bank.handle, date(2026, 1, 31), "740")
    undo_depth = len(db.undo_stack)
    result = add_statement_entry(
        db, AddStatementEntry(bank.handle, expense, date(2026, 1, 31), "Fee", Money("-10"))
    )
    assert result.value is not None
    added = db.get_transaction(result.value.handle)
    own = added.split_for(bank.handle)
    assert own.value == Money("-10") and own.reconcile is ReconcileState.CLEARED
    assert added.split_for(expense).value == Money("10")
    state = reconciliation.summary(db, session.handle)
    assert own.handle in state.reconciliation.selected_splits
    assert state.selected_balance == Money("790")
    assert len(db.undo_stack) == undo_depth + 1
    db.undo()
    assert db.get_transaction(result.value.handle) is None
    assert own.handle not in db.get_reconciliation(session.handle).selected_splits


def test_a_statement_entry_on_a_card_raises_what_it_owes(db):
    """Interest charged is a positive amount in the card's own terms."""
    root = Account(name="Root", atype=AccountType.ROOT)
    card = Account(name="Card", atype=AccountType.CREDIT, parent=root.handle)
    interest = Account(name="Interest", atype=AccountType.EXPENSE, parent=root.handle)
    with db.transaction("Card") as txn:
        for account in (root, card, interest):
            db.add_account(account, txn)
    result = add_statement_entry(
        db,
        AddStatementEntry(
            card.handle, interest.handle, date(2026, 1, 31), "Interest", Money("12.34")
        ),
    )
    assert result.value is not None
    added = db.get_transaction(result.value.handle)
    assert added.split_for(card.handle).value == Money("-12.34")
    assert added.split_for(interest.handle).value == Money("12.34")
    assert reconciliation.reconciled_balance(db, card.handle, date(2026, 1, 31)) == Money("0")
    session = reconciliation.start(db, card.handle, date(2026, 1, 31), "12.34")
    assert reconciliation.summary(db, session).balanced


def test_a_rejected_statement_entry_writes_nothing(db, statement_book):
    bank, *_ = statement_book
    before = len(list(db.iter_transactions()))
    for request in (
        AddStatementEntry(bank.handle, bank.handle, date(2026, 1, 31), "Fee", Money("5")),
        AddStatementEntry(bank.handle, "missing", date(2026, 1, 31), "Fee", Money("5")),
        AddStatementEntry(bank.handle, bank.handle, date(2026, 1, 31), "Fee", Money("0")),
        AddStatementEntry("missing", bank.handle, date(2026, 1, 31), "Fee", Money("5")),
    ):
        assert add_statement_entry(db, request).value is None
    assert len(list(db.iter_transactions())) == before


def test_cancelling_abandons_the_statement_without_touching_the_ledger(db, statement_book):
    """#362: abandon leaves every split as it was."""
    bank, cleared, pending, _future = statement_book
    session = reconciliation.start(db, bank.handle, date(2026, 1, 31), "750")
    reconciliation.set_selection(db, session.handle, [pending.split_for(bank.handle).handle])
    before = {t.handle: t.serialize() for t in db.iter_transactions()}
    assert cancel_reconciliation(db, ReconciliationAction(session.handle)).value is not None
    assert {t.handle: t.serialize() for t in db.iter_transactions()} == before
    assert reconciliation.open_for_account(db, bank.handle) is None


def _candidate(name: str, when: date, amount: str, *, selected=False, after=False):
    return reconciliation.ReconciliationCandidate(
        transaction=f"t-{name}",
        split=f"s-{name}",
        post_date=when,
        description=name,
        amount=Money(amount),
        state=ReconcileState.NOT_RECONCILED,
        selected=selected,
        after_statement=after,
    )


def test_candidates_sort_by_a_column_with_later_entries_kept_last():
    """#377: a statement's entries order by date, description, size, or check."""
    rent = _candidate("Rent", date(2026, 1, 3), "-900")
    coffee = _candidate("coffee", date(2026, 1, 9), "-4", selected=True)
    bonus = _candidate("Bonus", date(2026, 1, 20), "250")
    late = _candidate("Arrears", date(2026, 2, 2), "-1000", after=True)
    items = [late, bonus, coffee, rent]

    def names(sort, descending=False):
        ordered = reconciliation.sort_candidates(items, sort, descending)
        return [item.description for item in ordered]

    assert names("date") == ["Rent", "coffee", "Bonus", "Arrears"]
    assert names("date", True) == ["Bonus", "coffee", "Rent", "Arrears"]
    assert names("description") == ["Bonus", "coffee", "Rent", "Arrears"]
    # Size, not sign: the lists show amounts without one.
    assert names("amount") == ["coffee", "Bonus", "Rent", "Arrears"]
    assert names("amount", True) == ["Rent", "Bonus", "coffee", "Arrears"]
    # Checked first; ties stay in date order either way.
    assert names("checked") == ["coffee", "Rent", "Bonus", "Arrears"]
    assert names("checked", True) == ["Rent", "Bonus", "coffee", "Arrears"]
    with pytest.raises(ValueError, match="sort must be one of"):
        reconciliation.sort_candidates(items, "colour")


# ---------------------------------------------------------------- memory (#403)


def test_statement_lines_are_remembered_without_amounts(db, statement_book):
    """#403: the charges and credits added to recent statements are offered again."""
    from breadsched.gen.services.reconciliations import reconciliation_view

    bank, _cleared, pending, _future = statement_book
    expense = pending.splits[0].account
    income = next(a for a in db.iter_accounts() if a.name == "Household income")

    def add(description, other, amount="-5"):
        result = add_statement_entry(
            db, AddStatementEntry(bank.handle, other, date(2026, 1, 31), description, Money(amount))
        )
        assert result.value is not None

    add("Fee", expense)
    add("Interest", income.handle, "2")
    add("Fee", expense)  # the same line again is remembered once
    view = reconciliation_view(db, bank.handle, today=date(2026, 2, 3)).value
    assert [(d, o) for d, o, _name in view.remembered_lines] == [
        ("Fee", expense),
        ("Interest", income.handle),
    ]
    assert view.remembered_lines[1][2] == "Household income"
    # Undoing the entry forgets it with it.
    db.undo()
    view = reconciliation_view(db, bank.handle, today=date(2026, 2, 3)).value
    assert [(d, o) for d, o, _name in view.remembered_lines] == [
        ("Interest", income.handle),
        ("Fee", expense),
    ]
    # Each account is remembered once (#505), so the cap needs more accounts.
    root = bank.parent
    extra = [
        Account(name=f"Charge {index}", atype=AccountType.EXPENSE, parent=root)
        for index in range(reconciliation.REMEMBERED_LINES)
    ]
    with db.transaction("More accounts") as txn:
        for account in extra:
            db.add_account(account, txn)
    others = [account.handle for account in extra]
    for index, other in enumerate(others):
        add(f"Line {index}", other)
    remembered = reconciliation.remembered_lines(db, bank.handle)
    assert len(remembered) == reconciliation.REMEMBERED_LINES
    assert remembered[0] == (f"Line {len(others) - 1}", others[-1])


def test_a_forgotten_statement_line_is_not_offered_and_undo_brings_it_back(db, statement_book):
    """#492: the start page's minus button forgets a remembered line, as one change;
    #505: it forgets the line's account, whatever the description."""
    from breadsched.gen.services.reconciliations import (
        ForgetStatementLine,
        forget_statement_line,
    )

    bank, _cleared, pending, _future = statement_book
    expense = pending.splits[0].account
    income = next(a for a in db.iter_accounts() if a.name == "Household income").handle
    for description, other in (("Fee", expense), ("Interest", income)):
        add_statement_entry(
            db, AddStatementEntry(bank.handle, other, date(2026, 1, 31), description, Money("-5"))
        )
    result = forget_statement_line(db, ForgetStatementLine(bank.handle, "Bank charge", expense))
    assert [line[:2] for line in result.value] == [("Interest", income)]
    assert reconciliation.remembered_lines(db, bank.handle) == (("Interest", income),)
    db.undo()
    assert reconciliation.remembered_lines(db, bank.handle) == (
        ("Interest", income),
        ("Fee", expense),
    )
    # Forgetting an account with no line remembered writes nothing: there is
    # nothing to undo.
    forget_statement_line(db, ForgetStatementLine(bank.handle, "Fee", income))
    assert reconciliation.remembered_lines(db, bank.handle) == (("Fee", expense),)
    revision = db.revision
    assert forget_statement_line(db, ForgetStatementLine(bank.handle, "Rent", income)).value
    assert db.revision == revision


def test_one_line_is_remembered_for_each_account(db, statement_book):
    """#505: an account comes back as one blank line, under the description it was
    last added with, so forgetting it leaves no other line for that account."""
    from breadsched.gen.services.reconciliations import (
        ForgetStatementLine,
        forget_statement_line,
    )

    bank, _cleared, pending, _future = statement_book
    expense = pending.splits[0].account
    for description in ("Fee", "Bank charge"):
        add_statement_entry(
            db, AddStatementEntry(bank.handle, expense, date(2026, 1, 31), description, Money("-5"))
        )
    assert reconciliation.remembered_lines(db, bank.handle) == (("Bank charge", expense),)
    # A book that remembered an account twice, before #505, offers it once.
    with db.transaction("Two lines for one account") as txn:
        db.set_metadata(
            f"reconcile.lines:{bank.handle}", [["Fee", expense], ["Bank charge", expense]], txn
        )
    assert reconciliation.remembered_lines(db, bank.handle) == (("Fee", expense),)
    forget_statement_line(db, ForgetStatementLine(bank.handle, "Fee", expense))
    assert reconciliation.remembered_lines(db, bank.handle) == ()


@pytest.mark.parametrize(
    ("last", "today", "proposed"),
    [
        # No statement yet: the latest end of a month.
        (None, date(2026, 3, 14), date(2026, 2, 28)),
        (None, date(2026, 3, 31), date(2026, 3, 31)),
        # A month after the last statement, a month end going to a month end.
        (date(2026, 1, 31), date(2026, 3, 14), date(2026, 2, 28)),
        (date(2026, 1, 15), date(2026, 3, 14), date(2026, 2, 15)),
        # A month after would be in the future: the latest month end, or today
        # once that month is reconciled.
        (date(2026, 2, 20), date(2026, 3, 14), date(2026, 2, 28)),
        (date(2026, 2, 28), date(2026, 3, 14), date(2026, 3, 14)),
    ],
)
def test_the_proposed_statement_date(db, statement_book, last, today, proposed):
    from breadsched.gen.lib.reconciliation import Reconciliation

    bank, _cleared, _pending, _future = statement_book
    if last is not None:
        done = Reconciliation(bank.handle, last, "1000", status=ReconciliationStatus.COMPLETED)
        with db.transaction("Statement") as txn:
            db.add_reconciliation(done, txn)
    assert reconciliation.default_statement_date(db, bank.handle, today) == proposed


@pytest.fixture
def fund_book(db):
    """A brokerage fund held in shares (its own commodity), bought twice."""
    from breadsched.gen.lib import Commodity, Split

    usd = Commodity(namespace="CURRENCY", mnemonic="USD", fullname="US Dollar")
    fund = Commodity(namespace="FUND", mnemonic="TDF2050", fullname="Target 2050", fraction=1000)
    root = Account(name="Root", atype=AccountType.ROOT)
    cash = Account(name="Brokerage cash", atype=AccountType.BANK, parent=root.handle)
    shares = Account(
        name="Target 2050",
        atype=AccountType.INVESTMENT,
        parent=root.handle,
        commodity=fund.handle,
    )
    buys = []
    for when, value, quantity in (
        (date(2026, 1, 5), "250.00", "10.125"),
        (date(2026, 1, 20), "150.00", "4.5"),
    ):
        buy = Transaction(post_date=when, description="Buy", currency=usd.handle)
        buy.add_split(Split(shares.handle, Money(value), quantity=Money(quantity)))
        buy.add_split(Split(cash.handle, -Money(value)))
        buys.append(buy)
    with db.transaction("Fund fixture") as txn:
        db.add_commodity(usd, txn)
        db.add_commodity(fund, txn)
        for account in (root, cash, shares):
            db.add_account(account, txn)
        for buy in buys:
            db.add_transaction(buy, txn)
    return shares, buys


def test_a_share_account_reconciles_its_shares_not_their_cost(db, fund_book):
    """A brokerage statement gives shares held; a share account reconciles in
    shares (its own commodity), never in what the shares cost."""
    from breadsched.gen.services.reconciliations import reconciliation_view

    shares, buys = fund_book
    session = reconciliation.start(db, shares.handle, date(2026, 1, 31), "14.625")
    state = reconciliation.set_selection(
        db, session.handle, [c.split for c in reconciliation.summary(db, session).candidates]
    )
    assert [abs(item.amount) for item in state.candidates] == [Money("10.125"), Money("4.5")]
    assert state.selected_balance == Money("14.625")
    assert state.balanced
    assert state.selected_in == Money("14.625") and state.selected_out == Money(0)
    reconciliation.complete(db, session.handle)
    assert reconciliation.reconciled_balance(db, shares.handle, date(2026, 2, 1)) == Money("14.625")

    view = reconciliation_view(db, shares.handle).value
    assert (view.unit, view.places) == ("TDF2050", 3)

    # A quick statement line is an amount in the book's currency: for shares it is
    # refused, and nothing is written.
    before = db.summary()["txn"]
    refused = add_statement_entry(
        db,
        AddStatementEntry(
            shares.handle, buys[0].splits[1].account, date(2026, 2, 3), "Buy", Money(5)
        ),
    )
    assert [error.code for error in refused.errors] == ["reconciliation.entry.unit"]
    assert db.summary()["txn"] == before


def test_an_account_in_the_book_currency_shows_no_unit(db, statement_book):
    from breadsched.gen.services.reconciliations import reconciliation_view

    bank, *_rest = statement_book
    view = reconciliation_view(db, bank.handle).value
    assert (view.unit, view.places) == ("", 2)
