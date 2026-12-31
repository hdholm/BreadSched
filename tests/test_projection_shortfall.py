"""A projection covers a month short of cash as a household would.

Contributions paid from cash pause, investments are sold, and only what is left is
unfunded: a debt at the borrowing rate. The Plan still shows the shortfall itself.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from test_drawdown import flat

from breadsched.gen.engine import projection
from breadsched.gen.engine.activity import ReportingPeriod, build_activity_report
from breadsched.gen.engine.projection_bridge import month_bridges, projection_bridges
from breadsched.gen.engine.projection_result import (
    UNFUNDED,
    projection_balances_chart,
    projection_chart,
)
from breadsched.gen.lib import (
    Account,
    AccountType,
    Drawdown,
    Money,
    PeriodType,
    Rate,
    Recurrence,
    Scenario,
    ScheduledSplit,
    ScheduledTransaction,
    ShortfallRule,
    Transaction,
)
from breadsched.gen.services.assumptions import (
    SaveBaseAssumptions,
    base_assumptions,
    save_base_assumptions,
)
from breadsched.presentation import runway_lines

START = date(2026, 1, 1)
TODAY = date(2025, 12, 31)


def _monthly(db, name, *legs, start=date(2026, 1, 15)):
    schedule = ScheduledTransaction(
        name=name,
        recurrence=Recurrence(PeriodType.MONTH, interval=1, start=start),
        splits=[ScheduledSplit(account, Money(amount)) for account, amount in legs],
    )
    with db.transaction(name) as txn:
        db.add_scheduled(schedule, txn)
    return schedule


def _opening(db, book, account, amount):
    with db.transaction("Opening") as txn:
        db.add_transaction(
            Transaction.simple(date(2025, 12, 1), "Opening", account, book.opening, amount), txn
        )


@pytest.fixture
def household(db, book):
    """3,000 in cash, 5,000 invested and 20,000 in an IRA; bills of 1,000 a month and a
    500 monthly contribution from checking."""
    with db.transaction("Accounts") as txn:
        ira = Account(name="IRA", atype=AccountType.RETIREMENT, parent=book.assets)
        ira.investment.annual_return = Decimal(0)
        db.add_account(ira, txn)
        brokerage = db.get_account(book.brokerage)
        brokerage.investment.annual_return = Decimal(0)
        db.commit_account(brokerage, txn)
    book.ira = ira.handle
    _opening(db, book, book.checking, "3000")
    _opening(db, book, book.brokerage, "5000")
    _opening(db, book, book.ira, "20000")
    _monthly(db, "Rent", (book.rent, "1000"), (book.checking, "-1000"))
    _monthly(db, "Invest", (book.brokerage, "500"), (book.checking, "-500"))
    return book


def _project(db, rule=None, *, years=1, drawdowns=(), **rates):
    assumptions = flat(**rates)
    assumptions.shortfall = rule or ShortfallRule()
    scenario = Scenario(name="Base", start=START, years=years, assumptions=assumptions)
    scenario.drawdowns = list(drawdowns)
    result = projection.project(db, scenario, today=TODAY)
    assert all(row.ledger.reconciles() for row in result.rows)
    assert all(
        bridge.reconciles
        for index in range(len(result.rows))
        for bridge in month_bridges(result, index)
    )
    assert all(bridge.reconciles for bridge in projection_bridges(result) or ())
    return result


def test_contributions_pause_then_investments_pay_then_the_rest_is_unfunded(db, household):
    result = _project(db)
    # January and February pay the bills and invest; from March there is no cash for both.
    assert [row.contributions for row in result.rows[:4]] == [Money(n) for n in (500, 500, 0, 0)]
    assert [row.cash_close for row in result.rows] == [Money(1500), *([Money(0)] * 11)]
    # The 6,000 in the brokerage pays March to August; nothing is left for September.
    assert [row.withdrawals for row in result.rows[2:9]] == [Money(1000)] * 6 + [Money(0)]
    cover = result.cover
    assert cover.paused_from == date(2026, 3, 1)
    assert cover.sales_from == date(2026, 3, 1)
    assert cover.unfunded_from == result.first_shortfall().month == date(2026, 9, 1)
    assert cover.largest_payments == (("Rent", Money(1000)), ("Invest", Money(500)))
    assert cover.sold == Money(6000)
    assert result.rows[8].unfunded == Money(1000)
    # The IRA is untouched without a date, and the words say so.
    assert result.rows[-1].ledger.closing_holdings[household.ira] == Money(20000)
    assert cover.retirement_held == Money(20000)
    lines = " ".join(runway_lines(result.runway()))
    assert "Money runs out in Sep 2026, after 8 months." in lines
    assert "Contributions from cash pause from Mar 2026" in lines
    assert "Investments start covering bills in Mar 2026: 6,000.00 sold in all." in lines
    assert "Retirement accounts held 20,000.00 then" in lines
    assert "Rent 1,000.00, Invest 500.00" in lines


def test_unfunded_bills_cost_the_borrowing_rate_not_the_interest_cash_earns(db, household):
    result = _project(db, ShortfallRule(borrowing_rate=Rate("0.12")), cash_interest="0.05")
    september, october = result.rows[8:10]
    assert september.ledger.liability_interest.get(UNFUNDED, Money(0)) == Money(0)
    charged = october.ledger.liability_interest[UNFUNDED]
    assert Money("9") < charged < Money("10")  # a month of 12% a year, compounding
    assert october.unfunded == september.unfunded + Money(1000) + charged
    assert october.net_worth == september.net_worth - Money(1000) - charged
    assert october.interest_earned == Money(0)


def test_retirement_accounts_are_sold_last_and_only_from_their_date(db, household):
    result = _project(
        db, ShortfallRule(retirement_from=date(2026, 11, 1), borrowing_rate=Rate("0"))
    )
    ira = [row.ledger.closing_holdings[household.ira] for row in result.rows]
    assert result.rows[9].unfunded == Money(2000) and ira[9] == Money(20000)
    # November pays its own bills and what September and October left unfunded.
    assert ira[10] == Money(17000) and result.rows[10].unfunded == Money(0)
    assert result.rows[10].retirement_distributions == Money(3000)
    assert ira[11] == Money(16000)


def test_tax_makes_each_sale_larger_and_counts_as_an_expense(db, household):
    result = _project(db, ShortfallRule(investment_tax=Rate("0.20")))
    march = result.rows[2]
    # 1,000 short: 1,250 sold, a fifth of it tax.
    assert march.withdrawals == Money(1250)
    assert march.expense == Money(1250)
    assert march.cash_close == Money(0)
    descriptions = [event.description for event in march.ledger.events]
    assert "Sale from Brokerage to cover bills" in descriptions
    assert "Tax on selling from Brokerage" in descriptions
    assert "Invest (paused: cash is short)" in descriptions
    lines = " ".join(runway_lines(result.runway()))
    assert "of it for tax" in lines and "is not included" not in lines


def test_a_minimum_is_kept_while_there_is_something_to_sell(db, household):
    result = _project(db, ShortfallRule(minimum_cash=Money(2000)))
    # Skipping January's contribution is enough to keep 2,000.
    assert result.rows[0].cash_close == Money(2000)
    assert result.rows[0].contributions == Money(0) and result.rows[0].withdrawals == Money(0)
    assert result.rows[1].withdrawals == Money(1000)
    # With nothing left to sell, the kept cash pays bills before anything is unfunded.
    assert [row.cash_close for row in result.rows[6:9]] == [Money(1000), Money(0), Money(0)]
    assert result.first_shortfall().month == date(2026, 9, 1)


def test_a_contribution_from_a_paycheck_goes_on(db, household):
    _monthly(
        db,
        "Pay",
        (household.salary, "-700"),
        (household.brokerage, "200"),
        (household.checking, "500"),
    )
    result = _project(db)
    assert result.cover.paused_from is not None
    assert all(row.contributions >= Money(200) for row in result.rows)
    assert result.rows[-1].contributions == Money(200)


def test_a_drawdown_runs_first_and_the_rule_covers_only_what_it_leaves(db, household):
    drawdown = Drawdown(household.ira, household.checking, START, annual_amount=Money(7200))
    result = _project(db, drawdowns=[drawdown])
    # 600 a month comes from the IRA; the taxable account pays the 400 still missing.
    later = result.rows[7]
    assert later.retirement_distributions == Money(600)
    assert later.withdrawals == Money(400)


def test_playing_a_month_again_counts_drawdowns_and_events_once(db, household):
    drawdown = Drawdown(household.ira, household.checking, START, annual_amount=Money(60000))
    result = _project(db, drawdowns=[drawdown])
    assert len(result.withdrawals) == 1
    assert len(result.depletions) == len(set(result.depletions))
    assert result.rows[0].retirement_distributions == Money(5000)
    keys = [event.key for event in result.planned_events]
    assert len(keys) == len(set(keys))


def test_turned_off_cash_goes_negative_as_before(db, household):
    result = _project(db, ShortfallRule(enabled=False))
    assert result.cover is None
    assert result.rows[-1].cash_close == Money(-15000)
    assert result.rows[-1].unfunded == Money(0)
    assert all(row.contributions == Money(500) for row in result.rows)


def test_a_household_that_is_never_short_is_unchanged(db, household):
    _monthly(db, "Pay", (household.salary, "-2000"), (household.checking, "2000"))
    on, off = _project(db), _project(db, ShortfallRule(enabled=False))
    assert [row.as_dict() for row in on.rows] == [row.as_dict() for row in off.rows]
    assert runway_lines(on.runway())[0] == "Cash lasts the whole projection (12 months)."
    assert not on.cover.needed


def test_the_plan_still_shows_the_shortfall_itself(db, household):
    report = build_activity_report(
        db, START, date(2026, 12, 31), period=ReportingPeriod.MONTH, as_of=TODAY
    )
    assert [p.planned_cash_change for p in report.periods] == [Money(-1500)] * 12


def test_charts_show_unfunded_as_a_debt_that_adds_up(db, household):
    result = _project(db)
    chart = projection_chart(result)
    [unfunded] = [series for series in chart.series if series.key == "unfunded"]
    assert unfunded.values[-1] == -result.rows[-1].unfunded < 0
    assert "Money runs out: Sep 2026" in [marker.label for marker in chart.markers]
    names = projection.projected_account_names(db, result)
    balances = projection_balances_chart(result, names, "USD")
    assert UNFUNDED in [series.name for series in balances.series]
    detail = projection.explain_month(db, result, len(result.rows) - 1)
    [account] = [item for item in detail.liabilities if item.handle == UNFUNDED]
    assert account.annual_rate == Decimal("0.10")


def test_a_scenario_inherits_the_rule_until_it_has_its_own(db, book):
    base = base_assumptions(db)
    base.shortfall = ShortfallRule(minimum_cash=Money(1000), investment_tax=Rate("0.15"))
    assert save_base_assumptions(db, SaveBaseAssumptions(base)).ok
    parent = Scenario.derived_from_base(base_assumptions(db), name="Parent", start=START)
    child = Scenario(
        name="Child", start=START, inherits_base_assumptions=True, parent_handle=parent.handle
    )
    with db.transaction("Scenarios") as txn:
        db.add_scenario(parent, txn)
        db.add_scenario(child, txn)

    loaded = db.get_scenario(child.handle)
    assert loaded.effective_assumptions().shortfall == base.shortfall
    assert not loaded.overrides_shortfall

    parent = db.get_scenario(parent.handle)
    parent.set_shortfall(ShortfallRule(retirement_from=date(2040, 1, 1)))
    with db.transaction("Own rule") as txn:
        db.commit_scenario(parent, txn)
    loaded = db.get_scenario(child.handle)
    assert loaded.effective_assumptions().shortfall.retirement_from == date(2040, 1, 1)
    assert loaded.shortfall_source() == "Parent"
    assert Scenario.from_wire(loaded.wire_serialize()).effective_assumptions().shortfall == (
        loaded.effective_assumptions().shortfall
    )


@pytest.mark.parametrize(
    "rule",
    [
        ShortfallRule(minimum_cash=Money(-1)),
        ShortfallRule(investment_tax=Rate("1")),
        ShortfallRule(retirement_tax=Rate("-0.1")),
        ShortfallRule(borrowing_rate=Rate("1.5")),
    ],
)
def test_a_rule_that_cannot_be_used_is_refused_and_the_stored_one_kept(db, book, rule):
    before = base_assumptions(db).serialize()
    changed = base_assumptions(db)
    changed.shortfall = rule
    result = save_base_assumptions(db, SaveBaseAssumptions(changed))
    assert [error.code for error in result.errors] == ["assumptions.shortfall.out_of_range"]
    assert base_assumptions(db).serialize() == before


def test_a_rule_that_differs_from_its_parent_survives_a_clone(db, book):
    scenario = Scenario.derived_from_base(base_assumptions(db), name="Own", start=START)
    scenario.set_shortfall(ShortfallRule(enabled=False))
    assert scenario.clone().effective_assumptions().shortfall.enabled is False
    # Setting the parent's rule again goes back to following it.
    scenario.set_shortfall(ShortfallRule())
    assert not scenario.clone().overrides_shortfall


def test_the_browser_sends_shows_and_refuses_the_rule(db, household):
    from breadsched.api.local import book_server
    from breadsched.web.projection_resource import (
        apply_projection_payload,
        projection_draft,
        projection_report,
    )

    book = book_server(db)
    draft = projection_draft(book, years=1)
    shown = projection_report(book, draft, base=True)["scenario"]
    assert shown["assumptions"]["shortfall"]["minimum_cash"] == "0.00"
    assert shown["shortfall_source"] == "Base scenario"

    sent = {
        **shown["assumptions"],
        "shortfall": {
            "enabled": True,
            "minimum_cash": "1500.50",
            "investment_tax": "0.15",
            "retirement_tax": "0.22",
            "retirement_from": "2040-06-01",
            "borrowing_rate": "0.18",
        },
    }
    apply_projection_payload(book, draft, {"years": 1, "assumptions": sent})
    assert draft.effective_assumptions().shortfall == ShortfallRule(
        minimum_cash=Money("1500.50"),
        investment_tax=Rate("0.15"),
        retirement_tax=Rate("0.22"),
        retirement_from=date(2040, 6, 1),
        borrowing_rate=Rate("0.18"),
    )
    # A page that does not send the rule (the scenario manager) leaves it alone.
    del sent["shortfall"]
    before = draft.effective_assumptions().shortfall
    apply_projection_payload(book, draft, {"years": 1, "assumptions": sent})
    assert draft.effective_assumptions().shortfall == before

    for bad in (
        {"investment_tax": "1"},
        {"minimum_cash": "-5"},
        {"borrowing_rate": "lots"},
        {"retirement_from": "someday"},
        {"enabled": "yes"},
        {"surprise": 1},
        [],
    ):
        with pytest.raises(ValueError):
            apply_projection_payload(book, draft, {"assumptions": {**sent, "shortfall": bad}})
        assert draft.effective_assumptions().shortfall == before


def test_print_and_csv_name_what_is_unfunded(db, household, tmp_path):
    from breadsched.plugins.export.csv_export import export_projection
    from breadsched.plugins.export.report_layout import projection_layout

    result = _project(db)
    text = projection_layout(result, currency="USD").text()
    assert "Unfunded at the end" in text and "Money runs out" in text
    assert "When cash runs short: pause contributions from cash" in text
    export_projection(result, tmp_path / "projection.csv")
    header, *rows = (tmp_path / "projection.csv").read_text().splitlines()
    column = header.split(",").index("unfunded")
    assert Decimal(rows[-1].split(",")[column]) == result.rows[-1].unfunded.to_decimal()


def test_a_contribution_from_cash_left_out_of_the_projection_is_not_paused(db, household):
    """Skipping it would not leave any more of the cash that is short."""
    with db.transaction("Other cash") as txn:
        other = Account(name="Other cash", atype=AccountType.BANK, parent=household.assets)
        other.planning.exclude_from_projection = True
        db.add_account(other, txn)
    _monthly(db, "Other saving", (household.brokerage, "50"), (other.handle, "-50"))
    result = _project(db)
    assert result.cover.paused_from == date(2026, 3, 1)
    assert not any(
        event.description.startswith("Other saving (paused")
        for row in result.rows
        for event in row.ledger.events
    )


def test_a_shared_book_carries_how_months_were_covered(db, household):
    from breadsched.api.typed_codec import from_data, to_data

    result = _project(db, ShortfallRule(investment_tax=Rate("0.2")))
    received = from_data(projection.Projection, to_data(result))
    assert received.cover == result.cover
    assert received.rows[-1].unfunded == result.rows[-1].unfunded
    assert received.scenario.effective_assumptions().shortfall == (
        result.scenario.effective_assumptions().shortfall
    )


def test_the_scenario_manager_leaves_the_rule_alone(db, household):
    from types import SimpleNamespace

    from breadsched.api.local import book_server
    from breadsched.web.scenario_resource import scenario_save

    scenario = Scenario.derived_from_base(base_assumptions(db), name="Own", start=START)
    scenario.set_shortfall(ShortfallRule(minimum_cash=Money(700)))
    with db.transaction("Own") as txn:
        db.add_scenario(scenario, txn)
    rates = {
        "income_growth": "0.01",
        "expense_inflation": "0.02",
        "investment_return": "0.03",
        "cash_interest": "0",
        "liability_interest": "0",
    }
    api = SimpleNamespace(book=book_server(db))
    scenario_save(api, {"handle": scenario.handle, "name": "Own", "assumptions": rates})
    stored = db.get_scenario(scenario.handle).effective_assumptions()
    assert stored.investment_return == Rate("0.03")
    assert stored.shortfall.minimum_cash == Money(700)
