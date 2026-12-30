"""Cars and household goods lose value; the ledger keeps what they cost."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from breadsched.gen.engine import dashboard, ledger, valuation
from breadsched.gen.engine.projection import project
from breadsched.gen.engine.projection_bridge import projection_bridges
from breadsched.gen.lib import (
    Account,
    AccountType,
    Commodity,
    CommodityPrice,
    Money,
    OneOff,
    Scenario,
    Split,
    Transaction,
)
from breadsched.gen.lib.account import Depreciation
from breadsched.gen.services import SaveAccount, save_account
from breadsched.gen.services.ledger_reads import chart_of_accounts
from breadsched.gen.services.net_worth import query_net_worth_change, query_net_worth_history

BOUGHT = date(2024, 1, 1)


def years(count, start=BOUGHT):
    return start + timedelta(days=365 * count)


def post(db, when, *legs):
    item = Transaction(post_date=when, description="Car")
    for account, amount in legs:
        item.add_split(Split(account, Money(amount)))
    with db.transaction("post") as txn:
        db.add_transaction(item, txn)
    return item


@pytest.fixture
def car(db, book):
    """A 30,000 car that loses 15% of its value a year."""
    account = Account(name="Car", atype=AccountType.ASSET, parent=book.assets)
    account.depreciation = Depreciation(Decimal("0.15"))
    with db.transaction("car") as txn:
        db.add_account(account, txn)
    post(db, BOUGHT, (account.handle, 30000), (book.checking, -30000))
    return account.handle


def worth(db, car, when):
    return valuation.account_value(db, car, as_of=when).total


class TestValue:
    def test_each_year_takes_its_share_of_what_is_left(self, db, car):
        """The guide's table."""
        assert worth(db, car, BOUGHT) == Money(30000)
        assert worth(db, car, years(1)) == Money("25500")
        assert worth(db, car, years(2)) == Money("21675")
        assert worth(db, car, years(5)) == Money("13311.16")
        # Nothing was posted, and the cost and rate are shown beside the value.
        assert ledger.balance_amount(db, car).value == Money(30000)
        valued = valuation.account_value(db, car, as_of=years(1))
        assert valued.source == "depreciated" and valued.cost == Money(30000)
        assert valuation.quote_evidence(db, valued) == (
            "Cost 30,000.00, losing 15% of its value a year"
        )

    def test_a_later_purchase_declines_from_its_own_date(self, db, book, car):
        post(db, years(1), (car, 1000), (book.checking, -1000))
        assert worth(db, car, years(1)) == Money(26500)
        assert worth(db, car, years(2)) == Money(21675 + 850)

    def test_selling_takes_out_the_cost_and_leaves_nothing(self, db, book, car):
        """The guide's sale: 12,000 received, and the other 18,000 of cost written off."""
        post(db, years(5), (book.checking, 12000), (book.groceries, 18000), (car, -30000))
        assert worth(db, car, years(5)) == worth(db, car, years(9)) == Money(0)

    def test_taking_out_part_of_the_cost_takes_that_part_of_the_value(self, db, book, car):
        post(db, years(1), (book.checking, 10000), (car, -10000))
        assert worth(db, car, years(1)) == Money(17000)

    def test_a_trade_in_on_the_same_day_leaves_the_new_car(self, db, book, car):
        post(db, years(2), (car, 40000), (car, -30000), (book.checking, -10000))
        assert worth(db, car, years(2)) == Money(40000)
        assert worth(db, car, years(3)) == Money(34000)

    def test_a_known_value_restarts_the_decline(self, db, car):
        account = db.get_account(car)
        account.depreciation = Depreciation(Decimal("0.15"), Money(20000), years(2))
        with db.transaction("known") as txn:
            db.commit_account(account, txn)
        assert worth(db, car, years(1)) == Money(25500)
        assert worth(db, car, years(2)) == Money(20000)
        assert worth(db, car, years(3)) == Money(17000)

    def test_money_taken_out_before_any_went_in_is_the_ledger_balance(self, db, book, car):
        post(db, BOUGHT - timedelta(days=400), (car, -500), (book.checking, 500))
        assert worth(db, car, BOUGHT - timedelta(days=1)) == Money(-500)
        assert worth(db, car, years(1)) == Money(25075)  # 29,500 from the purchase on

    def test_only_an_ordinary_asset_loses_value(self, db, car):
        account = db.get_account(car)
        account.atype = AccountType.BANK
        with db.transaction("type") as txn:
            db.commit_account(account, txn)
        assert worth(db, car, years(5)) == Money(30000)


class TestReports:
    def test_net_worth_and_the_dashboard_use_the_value(self, db, book, car):
        post(db, BOUGHT, (book.checking, 50000), (book.opening, -50000))
        board = dashboard.build(db, as_of=years(1))
        assert valuation.net_worth(db, as_of=years(1)) == Money(20000 + 25500)
        assert board.liquid == Money(20000)
        history = query_net_worth_history(db, years(1), years(1), today=years(1)).value
        assert history.points[-1].net_worth == Money(45500)

    def test_net_worth_change_names_depreciation_apart_from_markets(self, db, book, car):
        change = query_net_worth_change(
            db, BOUGHT + timedelta(days=1), years(1), today=years(1)
        ).value
        assert change.change == change.depreciation == Money(-4500)
        assert change.revaluation == Money(0)

    def test_the_account_list_shows_cost_and_value(self, db, car):
        line = next(
            item
            for item in chart_of_accounts(db, as_of=years(1))
            if item.record.account.handle == car
        )
        assert (line.book_balance, line.balance) == (Money(30000), Money(25500))
        assert "Cost 30,000.00" in line.quote_evidence


class TestProjection:
    def scenario(self, *one_offs):
        scenario = Scenario(name="Later", start=date(2025, 1, 1), years=1)
        scenario.assumptions = type(scenario.assumptions)(
            income_growth="0",
            expense_inflation="0",
            investment_return="0.07",
            cash_interest="0",
            liability_interest="0",
        )
        scenario.one_offs = list(one_offs)
        return scenario

    def test_the_decline_continues_on_its_own_line(self, db, book, car):
        result = project(db, self.scenario(), today=date(2025, 1, 1))
        opening = worth(db, car, date(2024, 12, 31))
        closing = result.rows[-1].ledger.closing_holdings[car]
        # The projection's year continues the curve the Dashboard is on.
        assert abs(closing - worth(db, car, date(2025, 12, 31))) < Money("0.02")
        assert result.total("depreciation") == closing - opening < Money(0)
        assert result.total("investment_growth") == Money(0)
        bridges = {item.key: item for item in projection_bridges(result)}
        assert all(item.reconciles for item in bridges.values())
        for key in ("investments", "net_worth"):
            terms = {term.key: term.amount for term in bridges[key].terms}
            assert terms["depreciation"] == closing - opening

    def test_a_planned_purchase_declines_too(self, db, book, car):
        bought = OneOff(date(2025, 2, 1), car, 10000, "Trailer")
        with_it = project(db, self.scenario(bought), today=date(2025, 1, 1))
        without = project(db, self.scenario(), today=date(2025, 1, 1))
        extra = (
            with_it.rows[-1].ledger.closing_holdings[car]
            - without.rows[-1].ledger.closing_holdings[car]
        )
        assert Money(8500) < extra < Money(8800)

    def test_a_planned_sale_of_the_whole_cost_leaves_nothing(self, db, book, car):
        sold = OneOff(date(2025, 2, 1), car, -30000, "Sold")
        result = project(db, self.scenario(sold), today=date(2025, 1, 1))
        assert result.rows[-1].ledger.closing_holdings[car] == Money(0)
        assert all(item.reconciles for item in projection_bridges(result))


class TestSaving:
    def test_the_terms_are_stored_only_when_set(self, db, book, car):
        account = db.get_account(car)
        account.depreciation = Depreciation(Decimal("0.2"), Money("14000.50"), years(1))
        again = Account.from_dict(account.serialize())
        assert again.depreciation == account.depreciation
        assert "depreciation" not in db.get_account(book.checking).serialize()

    @pytest.mark.parametrize(
        ("terms", "code"),
        [
            (Depreciation(Decimal(1)), "rate.invalid"),
            (Depreciation(Decimal("-0.1")), "rate.invalid"),
            (Depreciation(Decimal("0.1"), Money(5)), "value.incomplete"),
            (Depreciation(Decimal("0.1"), None, BOUGHT), "value.incomplete"),
            (Depreciation(Decimal("0.1"), Money(-5), BOUGHT), "value.invalid"),
            (Depreciation(Decimal("0.1"), Money(5), date(9999, 1, 1)), "value.future"),
        ],
    )
    def test_a_refused_setting_leaves_the_account(self, db, car, terms, code):
        before = db.get_account(car).serialize()
        changed = Account.from_dict(before)
        changed.depreciation = terms
        result = save_account(db, SaveAccount(changed, existing_handle=car))
        assert [error.code for error in result.errors] == [f"account.depreciation.{code}"]
        assert db.get_account(car).serialize() == before

    def test_the_browser_sets_it_and_a_refusal_changes_nothing(self, db, book, car):
        from breadsched.web.account_resource import account_depreciation_save, accounts
        from breadsched.web.context import Api

        api = Api(db)
        saved = account_depreciation_save(
            api,
            {"handle": car, "percent": "20", "stated_value": "14000", "valued_on": "2025-06-01"},
        )
        assert saved["depreciation"]["percent"] == "20"
        stored = db.get_account(car)
        assert stored.depreciation == Depreciation(Decimal("0.2"), Money(14000), date(2025, 6, 1))
        row = next(item for item in accounts(api) if item["handle"] == car)
        assert row["depreciation"]["stated_value"] == Money(14000)
        assert row["depreciation"]["proposed"] == "15"
        for refused in (
            {"percent": "0"},
            {"percent": "100"},
            {"percent": "lots"},
            {"percent": "20", "stated_value": "5"},
        ):
            with pytest.raises(Exception, match=r"%|percentage|neither"):
                account_depreciation_save(api, {"handle": car, **refused})
        with pytest.raises(ValueError, match="only an Asset account"):
            account_depreciation_save(api, {"handle": book.checking, "percent": "20"})
        with pytest.raises(KeyError):
            account_depreciation_save(api, {"handle": "gone", "percent": "20"})
        assert db.get_account(car).serialize() == stored.serialize()
        account_depreciation_save(api, {"handle": car, "percent": ""})
        assert db.get_account(car).depreciation == Depreciation()


def test_a_car_kept_in_another_currency_is_converted_after_the_decline(db, book):
    usd = db.get_commodity_by_mnemonic("USD")
    euro = Commodity(namespace="CURRENCY", mnemonic="EUR", fullname="Euro")
    account = Account(name="Auto", atype=AccountType.ASSET, parent=book.assets)
    account.commodity = euro.handle
    account.depreciation = Depreciation(Decimal("0.15"))
    quote = CommodityPrice(
        commodity=euro.handle, currency=usd.handle, quote_date=BOUGHT, value=Money("1.10")
    )
    with db.transaction("euro car") as txn:
        db.add_commodity(euro, txn)
        db.add_price(quote, txn)
        db.add_account(account, txn)
    item = Transaction(post_date=BOUGHT, description="Auto", currency=euro.handle)
    item.add_split(Split(account.handle, Money(30000)))
    item.add_split(Split(book.opening, Money(-30000)))
    with db.transaction("buy") as txn:
        db.add_transaction(item, txn)
    valued = valuation.account_value(db, account, as_of=years(1))
    assert (valued.total, valued.cost) == (Money(28050), Money(33000))
    assert valued.source == "currency"


def test_exports_print_the_line_only_when_there_is_one(db, book, car):
    from breadsched.plugins.export.csv_export import net_worth_change_csv

    first, last = BOUGHT + timedelta(days=1), years(1)
    aged = query_net_worth_change(db, first, last, today=last).value
    assert "Depreciation" in net_worth_change_csv(aged)
    account = db.get_account(car)
    account.depreciation = Depreciation()
    with db.transaction("keeps") as txn:
        db.commit_account(account, txn)
    kept = query_net_worth_change(db, first, last, today=last).value
    assert "Depreciation" not in net_worth_change_csv(kept)


def test_a_dashboard_group_shows_a_cars_equity(db, book, car):
    """A car grouped with its loan is worth its value less what is owed."""
    from breadsched.gen.services import (
        DashboardGroupInput,
        SaveDashboardConfig,
        save_dashboard_config,
    )

    loan = Account(name="Car loan", atype=AccountType.LOAN, parent=book.liabilities)
    with db.transaction("loan") as txn:
        db.add_account(loan, txn)
    post(db, BOUGHT, (loan.handle, -27000), (book.checking, 27000))
    groups = (DashboardGroupInput("Car", "asset", (car, loan.handle)),)
    assert save_dashboard_config(db, SaveDashboardConfig(groups=groups)).ok
    group = dashboard.build(db, as_of=years(1)).group("Car")
    assert group.total == Money(-1500)
    assert "Cost 30,000.00" in str(group.accounts)
