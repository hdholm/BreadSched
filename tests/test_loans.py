"""Loan mathematics and loan setup.

Checked against figures a spreadsheet or a lender would produce, because that is
the comparison a user will make. A 200,000 loan at 6% over 30 years pays 1,199.10 a
month, and its first payment is 1,000.00 of interest and 199.10 of principal — the
interest being exactly one month of 6% on the full balance is what makes this a
good anchor test.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal, localcontext

import pytest

from breadsched.gen.engine.loans import LoanTerms, build_schedule, create_loan, schedule_preview
from breadsched.gen.lib import (
    Assumptions,
    Money,
    PlanningFlowKind,
    ScenarioSchedule,
    ScheduledSplit,
    ScheduledTransaction,
    ShortfallRule,
)
from breadsched.gen.lib.finance import amortisation_schedule, fv, ipmt, nper, pmt, ppmt, pv
from breadsched.gen.lib.formula import FormulaError, evaluate, normalise
from breadsched.gen.lib.schedule_versions import ScheduledVersion
from breadsched.gen.services import SaveLoan, save_loan


def q(value) -> Decimal:
    return round(Decimal(value), 2)


class TestPayment:
    def test_a_textbook_mortgage(self):
        assert q(pmt(Decimal("0.06") / 12, 360, 200000)) == Decimal("-1199.10")

    def test_a_zero_rate_loan_is_just_division(self):
        assert q(pmt(0, 10, 1000)) == Decimal("-100.00")

    def test_payment_at_the_start_of_the_period_is_smaller(self):
        ordinary = pmt(Decimal("0.005"), 360, 200000)
        due = pmt(Decimal("0.005"), 360, 200000, 0, 1)
        assert due > ordinary  # less negative: less is owed

    def test_a_loan_with_no_periods_is_refused(self):
        with pytest.raises(ValueError):
            pmt(Decimal("0.005"), 0, 200000)


class TestInterestAndPrincipal:
    def test_the_first_month_is_a_month_of_interest(self):
        assert q(ipmt(Decimal("0.06") / 12, 1, 360, 200000)) == Decimal("-1000.00")

    def test_the_parts_sum_to_the_payment(self):
        rate = Decimal("0.06") / 12
        for period in (1, 12, 180, 360):
            total = ipmt(rate, period, 360, 200000) + ppmt(rate, period, 360, 200000)
            assert q(total) == q(pmt(rate, 360, 200000))

    def test_interest_falls_and_principal_rises(self):
        rate = Decimal("0.06") / 12
        early = ipmt(rate, 1, 360, 200000)
        late = ipmt(rate, 300, 360, 200000)
        assert late > early
        assert ppmt(rate, 300, 360, 200000) < ppmt(rate, 1, 360, 200000)

    def test_the_schedule_repays_the_loan_exactly(self):
        rows = amortisation_schedule(Decimal("0.06") / 12, 360, 200000)
        assert len(rows) == 360
        assert abs(rows[-1]["balance"]) < Decimal("0.01")

    def test_start_of_period_interest_matches_annuity_due_timing(self):
        rate = Decimal("0.005")
        assert q(ipmt(rate, 1, 360, 200000, due=1)) == Decimal("0.00")
        assert q(ipmt(rate, 2, 360, 200000, due=1)) == Decimal("-994.03")
        assert q(ipmt(rate, 120, 360, 200000, due=1)) == Decimal("-834.49")
        assert q(ipmt(rate, 360, 360, 200000, due=1)) == Decimal("-5.94")

    def test_start_of_period_parts_sum_to_payment_and_repay(self):
        rate = Decimal("0.005")
        payment = pmt(rate, 360, 200000, due=1)
        for period in (1, 2, 120, 360):
            total = ipmt(rate, period, 360, 200000, due=1) + ppmt(rate, period, 360, 200000, due=1)
            assert q(total) == q(payment)
        rows = amortisation_schedule(rate, 360, 200000, due=1)
        assert abs(rows[-1]["balance"]) < Decimal("0.01")

    def test_a_period_outside_the_term_is_refused(self):
        with pytest.raises(ValueError):
            ipmt(Decimal("0.005"), 400, 360, 200000)


class TestOtherFunctions:
    def test_future_value_of_regular_saving(self):
        assert q(fv(Decimal("0.005"), 120, -500)) == Decimal("81939.67")

    def test_present_value_matches_payment(self):
        payment = pmt(Decimal("0.005"), 360, 200000)
        assert q(pv(Decimal("0.005"), 360, payment)) == Decimal("200000.00")

    def test_number_of_periods(self):
        assert round(nper(Decimal("0.005"), -1199.10, 200000)) == 360


class TestFormulaIntegration:
    """The reason these exist: GnuCash loans are stored as formulas."""

    VARIABLES = {"principal": 200000, "rate": Decimal("0.005"), "periods": 360}

    def test_pmt_is_callable_from_a_formula(self):
        """In a formula a payment is a positive amount, as GnuCash writes them.

        The finance module keeps the spreadsheet's signed convention; the formula
        language follows the one its own templates use.
        """
        result = evaluate("pmt(rate, periods, principal)", self.VARIABLES)
        assert q(result) == Decimal("1199.10")
        assert q(pmt(Decimal("0.005"), 360, 200000)) == Decimal("-1199.10")

    def test_gnucash_colon_syntax_is_accepted(self):
        """GnuCash separates arguments with colons, which Python cannot parse."""
        assert normalise("pmt(rate : periods : principal)") == ("pmt(rate , periods , principal)")
        result = evaluate("pmt(rate : periods : principal)", self.VARIABLES)
        assert q(result) == Decimal("1199.10")

    def test_a_colon_outside_brackets_is_still_an_error(self):
        with pytest.raises(FormulaError):
            evaluate("rate : periods", self.VARIABLES)

    def test_ipmt_and_ppmt_are_callable(self):
        interest = evaluate("ipmt(rate, 1, periods, principal)", self.VARIABLES)
        principal = evaluate("ppmt(rate, 1, periods, principal)", self.VARIABLES)
        assert q(interest) == Decimal("1000.00")
        assert q(principal) == Decimal("199.10")

    def test_an_unknown_function_is_refused_by_name(self):
        with pytest.raises(FormulaError, match="unknown function"):
            evaluate("system('rm -rf /')", {})

    def test_the_whitelist_still_blocks_attribute_access(self):
        with pytest.raises(FormulaError):
            evaluate("pmt.__class__", self.VARIABLES)

    def test_fractional_powers_are_not_truncated(self):
        result = evaluate("1.06 ** (1 / 12)")
        assert abs(result - Decimal("1.004867550565343")) < Decimal("1e-15")

    def test_python_argument_commas_are_not_stripped_as_grouping(self):
        result = evaluate("pmt(0.005,360,200000,0)")
        assert q(result) == Decimal("1199.10")

    @pytest.mark.parametrize(
        "formula",
        [
            "9**9**9",
            "10 % 0",
            "'abc'",
            "-" * 80 + "1",
        ],
    )
    def test_evaluator_failures_are_reported_as_formula_errors(self, formula):
        with pytest.raises(FormulaError):
            evaluate(formula)


class TestFormulaResourceBounds:
    def test_raw_input_is_bounded_before_parsing(self):
        with pytest.raises(FormulaError, match="too long"):
            evaluate(" " * 4097)

    def test_decimal_context_is_local_and_deterministic(self):
        with localcontext() as context:
            context.prec = 6
            context.Emax = 9
            result = evaluate("1 / 7")
        assert result == Decimal(
            "0.1428571428571428571428571428571428571428571428571428571428571429"
        )

    @pytest.mark.parametrize(
        ("formula", "variables"),
        [
            ("10 ** 1000", {}),
            ("base * 10", {"base": Decimal("1e999")}),
            ("(-1) ** 0.5", {}),
            ("value", {"value": "9" * 5000}),
            ("abs(" * 40 + "1" + ")" * 40, {}),
        ],
    )
    def test_resource_failures_are_formula_errors(self, formula, variables):
        with pytest.raises(FormulaError):
            evaluate(formula, variables)


class TestLoanSetup:
    @pytest.fixture
    def terms(self, book):
        return LoanTerms(
            name="Mortgage",
            principal=Money("200000.00"),
            annual_rate=Decimal("0.06"),
            years=30,
            start=date(2026, 1, 1),
            liability=book.card,
            interest_account=book.utilities,
            payment_account=book.checking,
        )

    def test_the_payment_is_the_expected_figure(self, terms):
        assert terms.payment() == Money("1199.10")

    def test_payment_and_preview_use_the_currency_fraction(self, terms):
        terms.fraction = 1

        assert terms.payment() == Money("1199")
        assert schedule_preview(terms, rows=1)[0]["interest"] == Money("1000")

    def test_the_schedule_uses_formulas_not_fixed_amounts(self, terms):
        schedule = build_schedule(terms)
        assert any(split.formula for split in schedule.splits)
        assert "ppmt" in " ".join(s.formula for s in schedule.splits)

    def test_principal_formula_is_classified_as_debt_service(self, terms):
        schedule = build_schedule(terms)
        principal = next(split for split in schedule.splits if "ppmt" in split.formula)
        interest = next(split for split in schedule.splits if "ipmt" in split.formula)
        assert principal.planning_flow is PlanningFlowKind.DEBT_PRINCIPAL
        assert interest.planning_flow is None

    def test_legacy_ppmt_split_infers_debt_principal_classification(self):
        split = ScheduledSplit.from_dict(
            {
                "account": "loan",
                "amount": None,
                "formula": "ppmt(rate : i : periods : principal)",
                "memo": "Principal",
            }
        )
        assert split.planning_flow is PlanningFlowKind.DEBT_PRINCIPAL

    def test_every_occurrence_balances(self, terms):
        schedule = build_schedule(terms)
        for when in (date(2026, 1, 1), date(2030, 6, 1), date(2050, 12, 1)):
            residual = schedule.imbalance(schedule.context(when))
            assert residual.quantize(100) == Money(0)
            assert schedule.instantiate(when).is_balanced()

    def test_interest_falls_over_the_life_of_the_loan(self, terms):
        schedule = build_schedule(terms)
        first = dict(schedule.resolved_splits(when=date(2026, 1, 1)))
        later = dict(schedule.resolved_splits(when=date(2046, 1, 1)))
        assert later[terms.interest_account] < first[terms.interest_account]
        assert later[terms.liability] > first[terms.liability]

    def test_the_first_payment_matches_the_arithmetic(self, terms):
        schedule = build_schedule(terms)
        legs = dict(schedule.resolved_splits(when=date(2026, 1, 1)))
        assert legs[terms.interest_account].quantize(100) == Money("1000.00")
        assert legs[terms.liability].quantize(100) == Money("199.10")

    def test_creating_a_loan_stores_it_with_an_opening_balance(self, db, terms):
        create_loan(db, terms)
        assert [s.name for s in db.iter_scheduled()] == ["Mortgage"]
        from breadsched.gen.engine import ledger

        assert ledger.balance_amount(db, terms.liability).value == Money("200000.00")

    def test_the_opening_balance_can_be_skipped(self, db, terms):
        from breadsched.gen.engine import ledger

        create_loan(db, terms, opening_balance=False)
        assert ledger.balance_amount(db, terms.liability).value == Money(0)

    def test_service_returns_the_saved_identity_and_payment(self, db, terms):
        result = save_loan(db, SaveLoan(terms))

        assert result.ok
        assert result.value is not None
        assert result.value.name == "Mortgage"
        assert result.value.payment == Money("1199.10")
        assert db.get_scheduled(result.value.handle) is not None

    @pytest.mark.parametrize(
        ("change", "code", "field"),
        (
            ({"name": " "}, "loan.name.required", "name"),
            ({"principal": Money(0)}, "loan.principal.non_positive", "principal"),
            ({"annual_rate": Decimal("-0.01")}, "loan.rate.negative", "annual_rate"),
            ({"years": 0}, "loan.years.out_of_range", "years"),
            ({"liability": "missing"}, "loan.account.not_found", "liability"),
        ),
    )
    def test_service_rejects_invalid_terms_without_writing(self, db, terms, change, code, field):
        invalid = replace(terms, **change)

        result = save_loan(db, SaveLoan(invalid))

        assert not result.ok
        assert any(error.code == code and error.fields == (field,) for error in result.errors)
        assert list(db.iter_scheduled()) == []

    def test_a_projection_shows_the_debt_falling(self, db, terms):
        from breadsched.gen.engine import projection
        from breadsched.gen.lib import Scenario

        create_loan(db, terms)
        scenario = Scenario(
            name="With a mortgage",
            start=date(2026, 1, 1),
            years=5,
            assumptions=Assumptions(shortfall=ShortfallRule(enabled=False)),
        )
        result = projection.project(db, scenario)
        assert result.rows[-1].liabilities < result.rows[0].liabilities
        assert not any("does not balance" in w for w in result.warnings)

    def test_formula_loan_projection_follows_its_amortisation_table(self, db, terms):
        from breadsched.gen.engine import projection
        from breadsched.gen.lib import Scenario

        create_loan(db, terms)
        scenario = Scenario(
            name="Economic consistency",
            start=date(2026, 1, 1),
            years=5,
            assumptions=Assumptions(
                income_growth="0.04",
                expense_inflation="0.03",
                investment_return="0",
                cash_interest="0",
                liability_interest="0.07",
                shortfall=ShortfallRule(enabled=False),
            ),
        )

        result = projection.project(db, scenario)
        expected = amortisation_schedule(terms.period_rate, terms.periods, terms.principal.rate())[
            59
        ]["balance"]

        assert abs(result.rows[-1].liabilities.to_decimal() - expected) < Decimal("0.05")
        first_payment = result.rows[0].expense + result.rows[0].debt_payments
        later_payment = result.rows[12].expense + result.rows[12].debt_payments
        assert first_payment == terms.payment()
        assert later_payment == terms.payment()
        assert result.rows[-1].liabilities > Money(0)

    def test_plan_separates_interest_expense_from_debt_principal(self, db, terms):
        from breadsched.gen.engine import category_report

        create_loan(db, terms, opening_balance=False)
        report = category_report.build_category_report(
            db, date(2026, 1, 1), date(2026, 1, 31), as_of=date(2026, 1, 31)
        )

        interest = next(row for row in report.categories if row.account == terms.interest_account)
        principal = next(
            row for row in report.planning_flows if row.kind is PlanningFlowKind.DEBT_PRINCIPAL
        )
        assert interest.planned == [Money("1000.00")]
        assert principal.planned[0].quantize(100) == Money("199.10")


class TestLoanEnd:
    """A loan's payments stop when its term does."""

    @pytest.fixture
    def terms(self, book):
        return LoanTerms(
            name="Car loan",
            principal=Money("8000.00"),
            annual_rate=Decimal("0.06"),
            years=2,
            start=date(2026, 1, 8),
            liability=book.card,
            interest_account=book.utilities,
            payment_account=book.checking,
        )

    @staticmethod
    def _without_an_end(schedule):
        """The schedule as BreadSched stored it before a loan had a last payment."""
        data = schedule.serialize()
        data["recurrence"]["count"] = None
        return data

    def _project(self, db, years=5):
        from breadsched.gen.engine import projection
        from breadsched.gen.lib import Scenario

        flat = Assumptions(
            income_growth="0",
            expense_inflation="0",
            investment_return="0",
            cash_interest="0",
            liability_interest="0",
            shortfall=ShortfallRule(enabled=False),
        )
        scenario = Scenario(name="Flat", start=date(2026, 1, 1), years=years, assumptions=flat)
        return projection.project(db, scenario)

    def test_a_new_loan_has_one_payment_for_each_period(self, terms):
        dates = build_schedule(terms).recurrence.occurrences(date(2040, 1, 1))
        assert len(dates) == 24
        assert dates[-1] == date(2027, 12, 8)

    def test_a_projection_stops_paying_when_the_loan_is_repaid(self, db, terms):
        create_loan(db, terms)
        result = self._project(db)
        cash = [row.cash_close for row in result.rows]
        assert cash[22] - cash[23] == terms.payment()
        assert set(cash[23:]) == {cash[23]}
        assert abs(result.rows[-1].liabilities) <= Money("0.05")
        assert not any("does not balance" in warning for warning in result.warnings)

    def test_a_loan_stored_without_an_end_stops_too(self, db, terms):
        schedule = create_loan(db, terms)
        expected = [row.cash_close for row in self._project(db).rows]
        db._conn.execute(
            "UPDATE scheduled SET blob = ? WHERE handle = ?",
            (json.dumps(self._without_an_end(schedule)), schedule.handle),
        )
        assert db.get_scheduled(schedule.handle).recurrence.count == 24
        assert [row.cash_close for row in self._project(db).rows] == expected

    def test_a_scenario_copy_stored_without_an_end_stops_too(self, terms):
        copy = ScenarioSchedule.from_scheduled(build_schedule(terms))
        assert ScenarioSchedule.from_dict(self._without_an_end(copy)).recurrence.count == 24

    def test_an_end_already_chosen_is_kept(self, terms):
        data = build_schedule(terms).serialize()
        data["recurrence"]["count"] = 12
        assert ScheduledTransaction.from_dict(data).recurrence.count == 12

    def test_an_escrow_change_leaves_the_loan_ending_with_its_term(self, terms):
        schedule = build_schedule(terms)
        changed = [ScheduledSplit.from_dict(split.serialize()) for split in schedule.splits]
        schedule.versions = [ScheduledVersion("from", changed, start=date(2026, 7, 8))]
        loaded = ScheduledTransaction.from_dict(self._without_an_end(schedule))
        assert loaded.recurrence.count == 24

    def test_a_version_with_amounts_of_its_own_may_outlast_the_term(self, terms):
        """A payment re-agreed as a fixed amount no longer follows the loan's term."""
        schedule = build_schedule(terms)
        schedule.versions = [
            ScheduledVersion(
                "from",
                [
                    ScheduledSplit(terms.liability, Money("100")),
                    ScheduledSplit(terms.payment_account, Money("-100")),
                ],
                start=date(2027, 1, 8),
            )
        ]
        loaded = ScheduledTransaction.from_dict(self._without_an_end(schedule))
        assert loaded.recurrence.count is None

    @pytest.mark.parametrize("term", ["24", "2 * 12", "years * 12"])
    def test_a_term_written_in_the_formula_ends_the_schedule(self, terms, term):
        """As the schedule editor suggests: ipmt(rate/12, period, 360, principal)."""
        schedule = build_schedule(terms)
        schedule.variables["years"] = "2"
        schedule.splits[0].formula = f"ppmt(rate, period, {term}, principal)"
        loaded = ScheduledTransaction.from_dict(self._without_an_end(schedule))
        assert loaded.recurrence.count == 24

    @pytest.mark.parametrize(
        ("formula", "variables"),
        [
            # A loan taken over part way: its first occurrence is not payment one.
            ("ppmt(rate, period + 12, periods, principal)", {"periods": "24"}),
            ("ppmt(rate, period, periods, principal)", {"periods": "23.5"}),
            ("ppmt(rate, period, unknown, principal)", {}),
            ("periods * 2", {"periods": "24"}),
        ],
    )
    def test_only_a_plain_loan_term_ends_a_schedule(self, terms, formula, variables):
        schedule = build_schedule(terms)
        schedule.splits = [ScheduledSplit(terms.liability, formula=formula)]
        schedule.variables = {"rate": "0.005", "principal": "8000", **variables}
        loaded = ScheduledTransaction.from_dict(self._without_an_end(schedule))
        assert loaded.recurrence.count is None


class TestGnuCashMortgageFormulas:
    """The formulas GnuCash's loan assistant actually writes.

    Taken verbatim from an imported book. Three things in one expression defeat a
    naive parser: colons separating the arguments, a thousands separator inside
    the principal, and ``i`` as the period. Any one of them left unhandled makes
    every mortgage payment in the book evaluate to nothing — which reads as a
    household whose loans cost it zero a month.
    """

    PRINCIPAL = "ppmt( .05375 / 12.00 : i : 180.00 : 399,200.00 : 0 : 0 )"
    INTEREST = "ipmt( .05375 / 12.00 : i : 180.00 : 399,200.00 : 0 : 0 )"

    def test_the_thousands_separator_is_not_an_argument(self):
        assert normalise("ppmt( 1 : 2 : 3 : 399,200.00 : 0 : 0 )").count(",") == 5

    def test_a_leading_dot_rate_is_read(self):
        assert q(evaluate(self.INTEREST, {"i": 1})) == Decimal("1788.08")

    def test_the_first_payment_is_a_month_of_interest(self):
        # 399,200 x 5.375% / 12
        assert q(evaluate(self.INTEREST, {"i": 1})) == Decimal("1788.08")

    PAYMENT = "pmt( .05375 / 12.00 : 180.00 : 399,200.00 )"

    def test_interest_and_principal_sum_to_the_payment(self):
        expected = q(evaluate(self.PAYMENT, {}))
        assert expected == Decimal("3235.38")
        for period in (1, 60, 180):
            total = evaluate(self.INTEREST, {"i": period}) + evaluate(self.PRINCIPAL, {"i": period})
            assert q(total) == expected

    def test_the_split_moves_over_the_life_of_the_loan(self):
        early = evaluate(self.INTEREST, {"i": 1})
        late = evaluate(self.INTEREST, {"i": 170})
        assert late < early
        assert evaluate(self.PRINCIPAL, {"i": 170}) > evaluate(self.PRINCIPAL, {"i": 1})

    def test_the_amounts_are_positive_as_gnucash_expects(self):
        """They go straight into a debit slot; a negative would reverse the entry."""
        assert evaluate(self.PRINCIPAL, {"i": 1}) > 0
        assert evaluate(self.INTEREST, {"i": 1}) > 0

    @pytest.mark.parametrize(
        "formula,period,expected",
        [
            ("ipmt( 0.03500 / 12.00 : i : 305.00 : 285215.05 : 0 : 0 )", 1, "831.88"),
            ("ppmt( .06990 / 12.00 : i : 180.00 : 90,636.00 : 0 : 0 )", 1, "286.20"),
            ("ipmt( .06990 / 12.00 : i : 180.00 : 90,636.00 : 0 : 0 )", 1, "527.95"),
        ],
    )
    def test_other_mortgages_from_the_same_book(self, formula, period, expected):
        assert q(evaluate(formula, {"i": period})) == Decimal(expected)

    def test_a_schedule_supplies_i_for_each_occurrence(self, db, book):
        """`i` is the period number, and must change from one payment to the next."""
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
                ScheduledSplit(book.card, formula=self.PRINCIPAL, memo="Principal"),
                ScheduledSplit(book.utilities, formula=self.INTEREST, memo="Interest"),
                ScheduledSplit(book.checking, formula=f"-({self.PAYMENT})", memo="Payment"),
            ],
        )
        first = dict(sched.resolved_splits(when=date(2026, 1, 1)))
        later = dict(sched.resolved_splits(when=date(2030, 1, 1)))

        assert first[book.utilities].quantize(100) == Money("1788.08")
        assert later[book.utilities] < first[book.utilities]
        assert later[book.card] > first[book.card]

    def test_such_a_schedule_balances(self, db, book):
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
                ScheduledSplit(book.card, formula=self.PRINCIPAL),
                ScheduledSplit(book.utilities, formula=self.INTEREST),
                # The funding leg comes from the same arithmetic as the other two,
                # so the three agree to full precision and only rounding remains.
                ScheduledSplit(book.checking, formula=f"-({self.PAYMENT})"),
            ],
        )
        assert sched.instantiate(date(2026, 5, 1)).is_balanced()

    def test_no_warning_is_logged_for_a_usable_formula(self, db, book, breadsched_logs):
        from breadsched.gen.lib import ScheduledSplit

        split = ScheduledSplit(book.card, formula=self.PRINCIPAL)
        split.resolve({"i": 1})
        assert breadsched_logs.containing("unusable formula") == []
