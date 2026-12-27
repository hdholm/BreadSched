"""Ledger reading, reporting, and scheduled-transaction execution."""

from datetime import date, timedelta

import pytest

from breadsched.gen.engine import ledger, schedule
from breadsched.gen.lib import (
    DEFAULT_CURRENCY_HANDLE,
    AccountClass,
    AccountType,
    Amount,
    Commodity,
    Money,
    PeriodType,
    Recurrence,
    ScheduledSplit,
    ScheduledTransaction,
    Split,
    Transaction,
)


class TestBalances:
    def test_bank_balance_after_a_month(self, db, funded_book):
        # 5000 opening + 4200 salary - 1800 rent - 310.55 groceries
        assert ledger.balance_amount(
            db, funded_book.checking, as_of=date(2026, 1, 31)
        ).value == Money("7089.45")

    def test_credit_card_reports_what_is_owed_as_positive(self, db, funded_book):
        """A liability's natural sign is the amount owed, not the ledger's minus."""
        assert ledger.balance_amount(db, funded_book.card).value == Money("86.40")

    def test_raw_sign_is_available_for_arithmetic_that_must_balance(self, db, funded_book):
        assert ledger.balance_amount(db, funded_book.card, natural_sign=False).value == Money(
            "-86.40"
        )

    def test_expense_balance_over_a_window(self, db, funded_book):
        assert ledger.balance_amount(
            db, funded_book.rent, since=date(2026, 2, 1), as_of=date(2026, 2, 28)
        ).value == Money("1800.00")

    def test_parent_totals_include_children(self, db, funded_book):
        assert ledger.balance_recursive_amount(
            db, funded_book.expenses, as_of=date(2026, 2, 28)
        ).value == Money("3996.95")

    def test_a_placeholder_holds_nothing_of_its_own(self, db, funded_book):
        assert ledger.balance_amount(db, funded_book.expenses).value == Money(0)

    def test_every_transaction_nets_to_zero_across_the_book(self, db, funded_book):
        total = Money(0)
        for account in db.iter_accounts():
            total = total + ledger.balance_amount(db, account.handle, natural_sign=False).value
        assert total == Money(0)

    def test_net_worth_is_assets_less_liabilities(self, db, funded_book):
        # Checking 5289.45 at the end of February, less 86.40 on the card.
        assert ledger.net_worth_amount(db, as_of=date(2026, 2, 28)).value == Money("5203.05")

    def test_cash_on_hand_ignores_investments(self, db, funded_book):
        assert ledger.cash_on_hand_amount(db, as_of=date(2026, 1, 31)).value == Money("7089.45")

    def test_balance_retains_transaction_currency_identity(self, db, book):
        transaction = Transaction.simple(
            date(2026, 1, 1), "Tagged", book.checking, book.opening, Money("10")
        )
        transaction.currency = DEFAULT_CURRENCY_HANDLE
        with db.transaction("Tagged transaction") as txn:
            db.add_transaction(transaction, txn)

        assert ledger.balance_amount(db, book.checking) == Amount(
            Money("10"), DEFAULT_CURRENCY_HANDLE
        )

    def test_balance_and_register_reject_unlike_transaction_currencies(self, db, book):
        eur = Commodity(mnemonic="EUR", fullname="Euro")
        usd_transaction = Transaction.simple(
            date(2026, 1, 1), "USD", book.checking, book.opening, Money("10")
        )
        usd_transaction.currency = DEFAULT_CURRENCY_HANDLE
        eur_transaction = Transaction.simple(
            date(2026, 1, 2), "EUR", book.checking, book.opening, Money("5")
        )
        eur_transaction.currency = eur.handle
        with db.transaction("Mixed currencies") as txn:
            db.add_commodity(eur, txn)
            db.add_transaction(usd_transaction, txn)
            db.add_transaction(eur_transaction, txn)

        with pytest.raises(TypeError, match="unlike commodities"):
            ledger.balance_amount(db, book.checking)
        with pytest.raises(TypeError, match="unlike commodities"):
            ledger.register(db, book.checking)


class TestRegister:
    @pytest.mark.parametrize(
        ("account_type", "headings"),
        [
            (AccountType.BANK, ("Deposit", "Withdrawal")),
            (AccountType.CREDIT, ("Payment", "Charge")),
            (AccountType.RETIREMENT, ("Contribution", "Distribution")),
            (AccountType.TECHNICAL, ("Increase", "Decrease")),
        ],
    )
    def test_account_types_have_shared_household_register_headings(self, account_type, headings):
        assert ledger.register_headings(account_type) == headings

    def test_running_balance_accumulates_in_date_order(self, db, funded_book):
        rows = ledger.register(db, funded_book.checking)
        assert [row.description for row in rows] == [
            "Opening balance",
            "January rent",
            "Weekly shop",
            "January salary",
            "February rent",
        ]
        assert rows[-1].running == Money("5289.45")

    def test_debit_and_credit_columns_are_exclusive(self, db, funded_book):
        rows = ledger.register(db, funded_book.checking)
        rent = next(r for r in rows if r.description == "January rent")
        assert rent.credit == Money("1800.00")
        assert rent.debit is None

    def test_transfer_column_names_the_other_side(self, db, funded_book):
        rows = ledger.register(db, funded_book.checking)
        rent = next(r for r in rows if r.description == "January rent")
        assert rent.transfer_label(db) == "Expenses:Rent"

    def test_a_windowed_register_opens_from_the_prior_balance(self, db, funded_book):
        rows = ledger.register(db, funded_book.checking, start=date(2026, 2, 1))
        assert len(rows) == 1
        assert rows[0].running == Money("5289.45")

    def test_multi_split_transactions_show_as_split(self, db, book):
        from breadsched.gen.lib import Transaction

        with db.transaction("Split purchase") as txn:
            purchase = Transaction(post_date=date(2026, 3, 1), description="Big shop")
            purchase.add_split(Split(book.groceries, Money("60.00")))
            purchase.add_split(Split(book.utilities, Money("40.00")))
            purchase.add_split(Split(book.checking, Money("-100.00")))
            db.add_transaction(purchase, txn)

        rows = ledger.register(db, book.checking)
        assert rows[0].transfer_label(db) == "-- Split --"


class TestTotalsByClass:
    def test_groups_by_account_class(self, db, funded_book):
        totals = {
            cls: amount.value
            for cls, amount in ledger.totals_by_class_amount(db, as_of=date(2026, 2, 28)).items()
        }
        assert totals[AccountClass.LIABILITY] == Money("86.40")
        assert totals[AccountClass.INCOME] == Money("4200.00")


class TestScheduleEngine:
    def test_posting_quantizes_to_the_schedule_currency_fraction(self, db, book):
        currency = Commodity(mnemonic="TST", fullname="Thousandths", fraction=1000)
        scheduled = ScheduledTransaction(
            name="Precise transfer",
            recurrence=Recurrence(period=PeriodType.MONTH, start=date(2026, 1, 1)),
            auto_create=True,
            currency=currency.handle,
        )
        scheduled.splits = [
            ScheduledSplit(book.checking, formula="1.2344"),
            ScheduledSplit(book.opening, formula="-1.2344"),
        ]
        with db.transaction("Precise schedule") as txn:
            db.add_commodity(currency, txn)
            db.add_scheduled(scheduled, txn)

        posted = schedule.post_due(db, as_of=date(2026, 1, 1))

        assert [split.value for split in posted[0].splits] == [Money("1.234"), Money("-1.234")]

    def test_due_list_covers_missed_occurrences(self, db, payday_schedule):
        due = schedule.due_occurrences(db, as_of=date(2026, 2, 1), horizon_days=0)
        assert [occ.when for occ in due] == [
            date(2026, 1, 2),
            date(2026, 1, 16),
            date(2026, 1, 30),
        ]

    def test_posting_writes_real_transactions(self, db, book, payday_schedule):
        posted = schedule.post_due(db, as_of=date(2026, 1, 20))
        assert len(posted) == 2
        assert ledger.balance_amount(db, book.checking).value == Money("3876.92")

    def test_posting_twice_does_not_duplicate(self, db, payday_schedule):
        schedule.post_due(db, as_of=date(2026, 1, 20))
        again = schedule.post_due(db, as_of=date(2026, 1, 20))
        assert again == []

    def test_manual_schedules_are_left_alone_by_default(self, db, book, payday_schedule):
        payday_schedule.auto_create = False
        with db.transaction("Make manual") as txn:
            db.commit_scheduled(payday_schedule, txn)
        assert schedule.post_due(db, as_of=date(2026, 1, 20)) == []
        assert len(schedule.post_due(db, as_of=date(2026, 1, 20), only_auto=False)) == 2

    def test_posting_advances_the_last_posted_marker(self, db, payday_schedule):
        schedule.post_due(db, as_of=date(2026, 1, 20))
        assert db.get_scheduled(payday_schedule.handle).last_posted == date(2026, 1, 16)

    def test_forecast_ignores_whether_anything_was_posted(self, db, payday_schedule):
        schedule.post_due(db, as_of=date(2026, 1, 20))
        forecast = schedule.forecast_occurrences(db, date(2026, 1, 1), date(2026, 1, 31))
        assert len(forecast) == 3

    def test_disabled_schedules_do_not_fire(self, db, payday_schedule):
        payday_schedule.enabled = False
        with db.transaction("Disable") as txn:
            db.commit_scheduled(payday_schedule, txn)
        assert schedule.due_occurrences(db, as_of=date(2026, 6, 1)) == []

    def test_upcoming_excludes_planning_estimates(self, db, payday_schedule):
        payday_schedule.placeholder = True
        with db.transaction("Make estimate") as txn:
            db.commit_scheduled(payday_schedule, txn)

        assert schedule.forecast_occurrences(db, date(2026, 1, 1), date(2026, 1, 31))
        assert schedule.upcoming_occurrences(db, as_of=date(2026, 1, 20)) == []

    def test_a_card_payment_is_an_account_linked_definition(self, db, funded_book):
        card = db.get_account(funded_book.card)
        card.card.payment_day = 22
        card.card.payment_account = funded_book.checking
        with db.transaction("Configure card payment") as txn:
            db.commit_account(card, txn)

        definitions = schedule.account_payment_definitions(db, as_of=date(2026, 2, 20))

        assert len(definitions) == 1
        payment = definitions[0]
        assert payment.handle == f"account-payment:{card.handle}"
        assert payment.next_due == date(2026, 2, 22)
        assert payment.amount_due == Money("86.40")
        assert [(split.account, split.amount) for split in payment.splits] == [
            (funded_book.card, Money("86.40")),
            (funded_book.checking, Money("-86.40")),
        ]

        assert schedule.post_due(db, as_of=date(2026, 2, 22), only_auto=False) == []
        assert schedule.forecast_occurrences(db, date(2026, 2, 20), date(2026, 3, 31)) == []

    def test_an_overdue_card_stays_due_until_an_actual_payment(self, db, funded_book):
        card = db.get_account(funded_book.card)
        card.card.payment_day = 22
        card.card.payment_account = funded_book.checking
        with db.transaction("Configure card payment") as txn:
            db.commit_account(card, txn)

        overdue = schedule.account_payment_definitions(db, as_of=date(2026, 2, 25))[0]
        assert overdue.next_due == date(2026, 2, 22)
        assert schedule.upcoming_occurrences(db, as_of=date(2026, 2, 25), horizon_days=0)[
            0
        ].when == date(2026, 2, 22)

        with db.transaction("Pay card") as txn:
            db.add_transaction(
                Transaction.simple(
                    date(2026, 2, 20),
                    "Card payment",
                    funded_book.card,
                    funded_book.checking,
                    "86.40",
                ),
                txn,
            )
        following = schedule.account_payment_definitions(db, as_of=date(2026, 2, 25))[0]
        assert following.next_due == date(2026, 3, 22)
        assert following.amount_due == Money(0)

    def test_unpaid_card_snapshots_overdue_balance_and_holds_only_new_activity_next(
        self, db, funded_book
    ):
        card = db.get_account(funded_book.card)
        card.card.payment_day = 22
        card.card.payment_account = funded_book.checking
        with db.transaction("Statement and later purchase") as txn:
            db.commit_account(card, txn)
            db.add_transaction(
                Transaction.simple(
                    date(2026, 2, 24),
                    "Later purchase",
                    funded_book.groceries,
                    funded_book.card,
                    "20.00",
                ),
                txn,
            )

        definitions = schedule.account_payment_definitions(db, as_of=date(2026, 2, 25))

        assert [(item.next_due, item.amount_due) for item in definitions] == [
            (date(2026, 2, 22), Money("86.40")),
            (date(2026, 3, 22), Money("20.00")),
        ]

    def test_any_partial_cash_payment_resolves_overdue_and_next_holds_current_balance(
        self, db, funded_book
    ):
        card = db.get_account(funded_book.card)
        card.card.payment_day = 22
        card.card.payment_account = funded_book.checking
        with db.transaction("Partial payment") as txn:
            db.commit_account(card, txn)
            db.add_transaction(
                Transaction.simple(
                    date(2026, 2, 24),
                    "Partial payment",
                    funded_book.card,
                    funded_book.checking,
                    "10.00",
                ),
                txn,
            )

        definitions = schedule.account_payment_definitions(db, as_of=date(2026, 2, 25))

        assert [(item.next_due, item.amount_due) for item in definitions] == [
            (date(2026, 3, 22), Money("76.40"))
        ]

    def test_a_card_refund_does_not_resolve_the_overdue_statement(self, db, funded_book):
        card = db.get_account(funded_book.card)
        card.card.payment_day = 22
        card.card.payment_account = funded_book.checking
        with db.transaction("Refund") as txn:
            db.commit_account(card, txn)
            db.add_transaction(
                Transaction.simple(
                    date(2026, 2, 24),
                    "Merchant refund",
                    funded_book.card,
                    funded_book.groceries,
                    "10.00",
                ),
                txn,
            )

        definitions = schedule.account_payment_definitions(db, as_of=date(2026, 2, 25))

        assert [(item.next_due, item.amount_due) for item in definitions] == [
            (date(2026, 2, 22), Money("86.40"))
        ]

    def test_a_reversed_payment_does_not_resolve_the_overdue_statement(self, db, funded_book):
        card = db.get_account(funded_book.card)
        card.card.payment_day = 22
        card.card.payment_account = funded_book.checking
        with db.transaction("Reversed payment") as txn:
            db.commit_account(card, txn)
            db.add_transaction(
                Transaction.simple(
                    date(2026, 2, 24),
                    "Reversed payment",
                    funded_book.checking,
                    funded_book.card,
                    "10.00",
                ),
                txn,
            )

        definitions = schedule.account_payment_definitions(db, as_of=date(2026, 2, 25))

        assert definitions[0].next_due == date(2026, 2, 22)
        assert definitions[0].amount_due == Money("86.40")

    def test_a_payment_on_the_due_date_advances_the_card_cycle(self, db, funded_book):
        card = db.get_account(funded_book.card)
        card.card.payment_day = 22
        card.card.payment_account = funded_book.checking
        with db.transaction("Configure and pay card") as txn:
            db.commit_account(card, txn)
            db.add_transaction(
                Transaction.simple(
                    date(2026, 2, 22),
                    "Card payment",
                    funded_book.card,
                    funded_book.checking,
                    "86.40",
                ),
                txn,
            )

        following = schedule.account_payment_definitions(db, as_of=date(2026, 2, 22))[0]

        assert following.next_due == date(2026, 3, 22)

    def test_a_carried_card_payment_is_capped_at_the_balance(self, db, funded_book):
        card = db.get_account(funded_book.card)
        card.card.pays_in_full = False
        card.card.usual_payment = Money("400.00")
        card.card.payment_day = 22
        with db.transaction("Configure carried card") as txn:
            db.commit_account(card, txn)

        payment = schedule.account_payment_definitions(db, as_of=date(2026, 2, 20))[0]
        assert payment.amount_due == Money("86.40")

    def test_an_explicit_card_schedule_suppresses_the_account_definition(self, db, funded_book):
        card = db.get_account(funded_book.card)
        card.card.payment_day = 22
        explicit = ScheduledTransaction(
            name="Explicit card payment",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 2, 22)),
            splits=[
                ScheduledSplit(funded_book.card, Money("50.00")),
                ScheduledSplit(funded_book.checking, Money("-50.00")),
            ],
        )
        with db.transaction("Configure explicit card payment") as txn:
            db.commit_account(card, txn)
            db.add_scheduled(explicit, txn)

        assert schedule.account_payment_definitions(db, as_of=date(2026, 2, 20)) == []

    def test_a_completed_bounded_card_schedule_no_longer_suppresses_the_account_definition(
        self, db, funded_book
    ):
        card = db.get_account(funded_book.card)
        card.card.payment_day = 22
        explicit = ScheduledTransaction(
            name="Finished card payment",
            recurrence=Recurrence(PeriodType.ONCE, start=date(2026, 1, 22)),
            splits=[
                ScheduledSplit(funded_book.card, Money("50.00")),
                ScheduledSplit(funded_book.checking, Money("-50.00")),
            ],
        )
        explicit.last_posted = date(2026, 1, 22)
        with db.transaction("Store completed card schedule") as txn:
            db.commit_account(card, txn)
            db.add_scheduled(explicit, txn)

        definitions = schedule.account_payment_definitions(db, as_of=date(2026, 2, 20))

        assert [definition.account for definition in definitions] == [funded_book.card]

    def test_duplicate_has_independent_identity_and_pending_state(self, payday_schedule):
        payday_schedule.last_posted = date(2026, 1, 16)
        payday_schedule.skipped = [date(2026, 1, 30)]

        copied = schedule.duplicate_definition(payday_schedule)

        assert copied.handle != payday_schedule.handle
        assert copied.name == "Salary copy"
        assert copied.last_posted is None
        assert copied.skipped == []
        assert [split.serialize() for split in copied.splits] == [
            split.serialize() for split in payday_schedule.splits
        ]

    def test_protected_definition_can_be_saved_as_an_exact_copy(self, db, payday_schedule):
        payday_schedule.unsupported_reason = "custom recurrence"
        payday_schedule.source_recurrence = {"source": "custom-cycle"}
        with db.transaction("Protect custom schedule") as txn:
            db.commit_scheduled(payday_schedule, txn)

        copied = schedule.duplicate_saved_definition(
            db, payday_schedule.handle, name="Reviewed custom copy"
        )

        assert copied.handle != payday_schedule.handle
        assert copied.name == "Reviewed custom copy"
        assert copied.unsupported_reason == "custom recurrence"
        assert copied.source_recurrence == {"source": "custom-cycle"}
        assert db.get_scheduled(copied.handle) is not None

    def test_actual_becomes_an_unsaved_repeating_template(self, db, book):
        from breadsched.gen.lib import PlanningFlowKind, Transaction
        from breadsched.gen.lib.recurrence import add_months

        actual = Transaction(post_date=date(2026, 4, 9), description="Annual service")
        actual.add_split(
            Split(
                book.utilities,
                Money("90.00"),
                memo="service leg",
                planning_flow=PlanningFlowKind.BENEFIT_FUNDING,
            )
        )
        actual.add_split(Split(book.checking, Money("-90.00"), memo="cash leg"))

        draft = schedule.from_transaction(actual)

        # It repeats monthly from a month later (#392): the actual is already
        # recorded, so the draft must not come up due on its date.
        assert draft.recurrence.period.value == "month"
        assert draft.recurrence.start == add_months(actual.post_date, 1)
        assert draft.recurrence.day_of_month is None
        assert [split.account for split in draft.splits] == [book.utilities, book.checking]
        assert [split.memo for split in draft.splits] == ["service leg", "cash leg"]
        assert draft.splits[0].planning_flow is PlanningFlowKind.BENEFIT_FUNDING

    @pytest.mark.parametrize(
        ("posted", "start", "day"),
        [
            (date(2026, 1, 31), date(2026, 2, 28), -1),
            (date(2026, 2, 28), date(2026, 3, 31), -1),
            (date(2026, 1, 30), date(2026, 2, 28), 30),
            (date(2026, 1, 15), date(2026, 2, 15), None),
        ],
    )
    def test_a_late_day_in_the_month_is_kept_by_the_draft(self, book, posted, start, day):
        from breadsched.gen.lib import Transaction

        actual = Transaction.simple(posted, "Rent", book.utilities, book.checking, "900")
        draft = schedule.from_transaction(actual)
        assert (draft.recurrence.start, draft.recurrence.day_of_month) == (start, day)
        # Later months fall on the same day, or the last day for a month-end one.
        later = draft.recurrence.occurrences(until=date(2026, 6, 30))
        if day == -1:
            assert all((when + timedelta(days=1)).day == 1 for when in later)
        else:
            assert later[-1].day == posted.day

    @pytest.mark.parametrize(
        ("posted", "period", "interval", "firings"),
        [
            # 2026-01-08 is the second Thursday of its month.
            (date(2026, 1, 8), "day", 10, [date(2026, 1, 18), date(2026, 1, 28)]),
            (date(2026, 1, 8), "week", 2, [date(2026, 1, 22), date(2026, 2, 5)]),
            (date(2026, 1, 8), "month", 3, [date(2026, 4, 8), date(2026, 7, 8)]),
            (date(2026, 1, 8), "nth_weekday", 1, [date(2026, 2, 12), date(2026, 3, 12)]),
            (date(2026, 1, 8), "last_weekday", 1, [date(2026, 2, 26), date(2026, 3, 26)]),
            # A fifth Thursday repeats on the last one.
            (date(2026, 1, 29), "nth_weekday", 1, [date(2026, 2, 26), date(2026, 3, 26)]),
            (date(2026, 1, 8), "year", 1, [date(2027, 1, 8), date(2028, 1, 8)]),
            (date(2027, 2, 28), "year", 1, [date(2028, 2, 28), date(2029, 2, 28)]),
            (date(2028, 2, 29), "year", 2, [date(2030, 2, 28), date(2032, 2, 29)]),
            # Twice a month: its own day and the 15th, or the 15th and the last.
            (date(2026, 1, 1), "semi_month", 1, [date(2026, 1, 15), date(2026, 2, 1)]),
            (date(2026, 1, 31), "semi_month", 1, [date(2026, 2, 15), date(2026, 2, 28)]),
            (date(2026, 1, 15), "semi_month", 1, [date(2026, 1, 31), date(2026, 2, 15)]),
            (date(2026, 1, 8), "once", 1, [date(2026, 2, 8)]),
        ],
    )
    def test_a_repeat_starts_one_step_after_what_it_repeats(
        self, posted, period, interval, firings
    ):
        """#517: whatever the frequency, the first firing is the next one after the
        recorded transaction, never the transaction itself."""
        from breadsched.gen.lib import Recurrence

        rule = Recurrence.repeating_after(posted, period, interval)
        assert rule.start == firings[0]
        assert rule.occurrences(until=firings[-1]) == firings

    def test_deletion_is_atomic_and_undoable(self, db, payday_schedule):
        deleted = schedule.delete_definition(db, payday_schedule.handle)

        assert deleted.handle == payday_schedule.handle
        assert db.get_scheduled(payday_schedule.handle) is None
        assert db.undo() is True
        assert db.get_scheduled(payday_schedule.handle) is not None

    def test_deletion_refuses_live_scenario_overrides(self, db, payday_schedule):
        from breadsched.gen.lib import Scenario, ScenarioSchedule

        scenario = Scenario(name="Alternative")
        scenario.schedule_overrides.append(ScenarioSchedule.from_scheduled(payday_schedule))
        with db.transaction("Add scenario") as txn:
            db.add_scenario(scenario, txn)

        with pytest.raises(ValueError, match="Alternative"):
            schedule.delete_definition(db, payday_schedule.handle)
        assert db.get_scheduled(payday_schedule.handle) is not None


class TestScheduledTemplates:
    def test_a_formula_split_resolves_at_instantiation(self, db, book):
        from breadsched.gen.lib import (
            PeriodType,
            Recurrence,
            ScheduledSplit,
            ScheduledTransaction,
        )

        sched = ScheduledTransaction(
            name="Interest",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(book.utilities, formula="principal * rate / 12"),
                ScheduledSplit(book.checking, formula="-(principal * rate / 12)"),
            ],
        )
        sched.variables = {"principal": "240000", "rate": "0.05"}
        txn = sched.instantiate(date(2026, 1, 1))
        assert txn.is_balanced()
        assert txn.value_for(book.utilities).quantize(100) == Money("1000.00")

    def test_instantiated_transactions_remember_their_schedule(self, db, payday_schedule):
        txn = payday_schedule.instantiate(date(2026, 1, 2))
        assert txn.scheduled_from == payday_schedule.handle


class TestScheduleEditability:
    def test_fixed_and_formula_definitions_choose_their_safe_editor(self, db, book):
        fixed = ScheduledTransaction(
            name="Rent",
            splits=[
                ScheduledSplit(book.rent, "1800"),
                ScheduledSplit(book.checking, "-1800"),
            ],
        )
        formula = ScheduledTransaction(
            name="Mortgage",
            splits=[
                ScheduledSplit(book.rent, formula="payment"),
                ScheduledSplit(book.checking, formula="-(payment)"),
            ],
        )
        formula.variables = {"payment": "1800"}

        fixed_result = schedule.schedule_editability(db, fixed)
        formula_result = schedule.schedule_editability(db, formula)

        assert fixed_result.mode is schedule.ScheduleEditorMode.FIXED
        assert fixed_result.editable is True
        assert formula_result.mode is schedule.ScheduleEditorMode.FORMULA
        assert formula_result.editable is True

    def test_protected_source_structure_returns_its_import_reason(self, db, book):
        protected = ScheduledTransaction(
            name="Source union",
            splits=[
                ScheduledSplit(book.rent, "1800"),
                ScheduledSplit(book.checking, "-1800"),
            ],
        )
        protected.unsupported_reason = "multiple source recurrence rules"

        result = schedule.schedule_editability(db, protected)

        assert result.mode is schedule.ScheduleEditorMode.READ_ONLY
        assert result.editable is False
        assert result.reason == "multiple source recurrence rules"

    def test_ambiguous_balance_sheet_structure_explains_why_it_is_read_only(self, db, book):
        ambiguous = ScheduledTransaction(
            name="Ambiguous allocation",
            splits=[
                ScheduledSplit(book.checking, "-100"),
                ScheduledSplit(book.savings, "60"),
                ScheduledSplit(book.brokerage, "40"),
            ],
        )

        result = schedule.schedule_editability(db, ambiguous)

        assert result.mode is schedule.ScheduleEditorMode.READ_ONLY
        assert "unambiguous fixed balance-sheet transfer" in result.reason


class TestUnbalancedSchedules:
    """A schedule whose calculated legs disagree must not stop a forecast."""

    @pytest.fixture
    def lopsided(self, db, book):
        from breadsched.gen.lib import (
            PeriodType,
            Recurrence,
            ScheduledSplit,
            ScheduledTransaction,
        )

        sched = ScheduledTransaction(
            name="Mortgage",
            recurrence=Recurrence(PeriodType.MONTH, start=date(2026, 1, 1)),
            splits=[
                ScheduledSplit(book.rent, formula="1000 + 200"),
                # References something only GnuCash can supply.
                ScheduledSplit(book.checking, formula="-(principal * rate)"),
            ],
        )
        with db.transaction("Add") as txn:
            db.add_scheduled(sched, txn)
        return sched

    def test_the_imbalance_is_measurable(self, lopsided):
        assert lopsided.imbalance() == Money("1200.00")

    def test_strict_instantiation_still_refuses(self, lopsided):
        from breadsched.gen.lib import UnbalancedError

        with pytest.raises(UnbalancedError):
            lopsided.instantiate(date(2026, 1, 1))

    def test_lenient_instantiation_is_allowed_for_forecasting(self, lopsided):
        txn = lopsided.instantiate(date(2026, 1, 1), strict=False)
        assert len(txn.splits) == 2

    def test_a_projection_completes_and_says_which_schedule_is_wrong(self, db, book, lopsided):
        from breadsched.gen.engine import projection
        from breadsched.gen.lib import Scenario

        scenario = Scenario(
            name="With a broken schedule",
            start=date(2026, 1, 1),
            years=2,
        )
        result = projection.project(db, scenario)

        assert len(result.rows) == 24, "the projection must still run"
        assert any("Mortgage" in warning for warning in result.warnings)
        assert any("excluded from projection" in warning for warning in result.warnings)

    def test_the_warning_is_not_repeated_for_every_month(self, db, book, lopsided):
        from breadsched.gen.engine import projection
        from breadsched.gen.lib import Scenario

        scenario = Scenario(
            name="Long",
            start=date(2026, 1, 1),
            years=10,
        )
        result = projection.project(db, scenario)
        assert len([w for w in result.warnings if "Mortgage" in w]) == 1
