"""Write a book as a new GnuCash book, to move from BreadSched to GnuCash.

The file is a compressed GnuCash XML book, GnuCash's own default format, written
the way GnuCash 5 writes one (its element order, ``count-data``, and slots), so
GnuCash opens it as one of its own. It carries everything GnuCash has a place for:

- every **commodity**: the currencies and securities used, with each security's
  exchange, full name, fraction, and quote source;
- the **price database**;
- every **account** with its type, commodity and smallest fraction, code,
  description, notes, placeholder and hidden flags, and the other GnuCash
  settings an imported account kept (``source_fields``);
- every **transaction** with its currency, number, dates, description, notes, a
  linked document, and each split's memo, action, reconcile state and date, value,
  and quantity; and
- every **scheduled transaction** with its recurrence, start, end or count, last
  date entered, enabled, automatic, and advance and remind days, and each leg's
  account, memo, and amount or formula, in GnuCash's template accounts.

What only BreadSched has is left out and listed (:attr:`GnuCashBookExport.left_out`):
the plan and its matches, scenarios, savings goals, jars, FSA claims, reimbursables,
the Dashboard, tags, a card's or loan's terms, and a schedule's future changes,
skipped dates, and BreadSched-only formulas, among others. An estimate becomes a
disabled scheduled transaction, which GnuCash keeps but never enters. The book's
own file is never touched; the new book is written beside a temporary name and
moved into place whole.
"""

from __future__ import annotations

import gzip
import os
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from ...gen.db.sqlite import DbSQLite
from ...gen.engine.currency import book_currency
from ...gen.lib.account import Account, AccountClass, AccountType
from ...gen.lib.commodity import Commodity, CommodityPrice
from ...gen.lib.formula import FormulaError
from ...gen.lib.money import Money
from ...gen.lib.recurrence import PeriodType, Recurrence, WeekendAdjust, add_months
from ...gen.lib.scheduled import ScheduledTransaction
from ...gen.lib.transaction import ReconcileState, Split, Transaction

__all__ = ["GnuCashBookExport", "GnuCashExportError", "export_gnucash_book"]

#: The namespaces GnuCash 5 declares on a book, in its order.
_NAMESPACES = (
    "gnc",
    "act",
    "book",
    "cd",
    "cmdty",
    "price",
    "slot",
    "split",
    "sx",
    "trn",
    "ts",
    "fs",
    "bgt",
    "recurrence",
    "lot",
    "addr",
    "billterm",
    "bt-days",
    "bt-prox",
    "cust",
    "employee",
    "entry",
    "invoice",
    "job",
    "order",
    "owner",
    "taxtable",
    "tte",
    "vendor",
)

#: GnuCash's names for a recurrence's period.
_PERIODS = {
    PeriodType.ONCE: "once",
    PeriodType.DAY: "day",
    PeriodType.WEEK: "week",
    PeriodType.MONTH: "month",
    PeriodType.NTH_WEEKDAY: "nth weekday",
    PeriodType.LAST_WEEKDAY: "last weekday",
    PeriodType.YEAR: "year",
}

_WEEKEND = {WeekendAdjust.PREVIOUS: "back", WeekendAdjust.NEXT: "forward"}

#: A BreadSched account type's GnuCash type, when the account did not come from
#: GnuCash with one of its own; an investment holding a security is a stock account.
_TYPES = {
    AccountType.ROOT: "ROOT",
    AccountType.BANK: "BANK",
    AccountType.CASH: "CASH",
    AccountType.ASSET: "ASSET",
    AccountType.INVESTMENT: "ASSET",
    AccountType.RETIREMENT: "ASSET",
    AccountType.FSA: "ASSET",
    AccountType.ESCROW: "ASSET",
    AccountType.RECEIVABLE: "ASSET",
    AccountType.CREDIT: "CREDIT",
    AccountType.LOAN: "LIABILITY",
    AccountType.LIABILITY: "LIABILITY",
    AccountType.INCOME: "INCOME",
    AccountType.EXPENSE: "EXPENSE",
    AccountType.EQUITY: "EQUITY",
    AccountType.TECHNICAL: "ASSET",
}

#: GnuCash types whose account must hold a security, not a currency.
_SECURITY_TYPES = {"STOCK", "MUTUAL"}

#: The reconcile states GnuCash has.
_STATES = {state.value for state in ReconcileState}

#: The price sources and types GnuCash knows; any other is the user's own price.
_PRICE_SOURCES = {
    "user:price-editor",
    "Finance::Quote",
    "user:price",
    "user:xfer-dialog",
    "user:split-register",
    "user:split-import",
    "user:stock-split",
    "user:invoice-post",
}
_PRICE_TYPES = {"bid", "ask", "last", "nav", "transaction", "unknown"}

#: Names a BreadSched formula may use that GnuCash has no value for.
_BREADSCHED_NAMES = {"base", "price", "shares"}

#: Element names GnuCash writes for a time: noon-free, as GnuCash 5 writes a date.
_TIME = "%Y-%m-%d %H:%M:%S +0000"

#: Names of the template accounts and transactions, made the same on every export.
_TEMPLATE_NAMESPACE = uuid.UUID("5d1c34a8-5fb7-4b35-9b3a-62d7f0bd6c1e")


class GnuCashExportError(Exception):
    """The new book could not be written, and why; nothing was left at the path.
    ``code`` is the stable reason (``presentation.messages`` words it)."""

    def __init__(self, message: str, code: str = "gnucash_export.failed") -> None:
        super().__init__(message)
        self.code = code


@dataclass
class GnuCashBookExport:
    """What a new GnuCash book holds, and what of the book it could not hold."""

    path: str
    commodities: int = 0
    accounts: int = 0
    transactions: int = 0
    prices: int = 0
    schedules: int = 0
    #: What only BreadSched has, in words, each saying how much of it was left out.
    left_out: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"{self.accounts} accounts, {self.transactions} transactions, "
            f"{self.schedules} scheduled transactions, {self.prices} prices, and "
            f"{self.commodities} commodities"
        )


def _guid(value: str) -> str:
    """A GUID GnuCash accepts: the handle itself when it has GnuCash's shape."""
    text = (value or "").lower()
    if len(text) == 32 and all(char in "0123456789abcdef" for char in text):
        return text
    return uuid.uuid5(_TEMPLATE_NAMESPACE, value).hex


def _derived(kind: str, handle: str) -> str:
    return uuid.uuid5(_TEMPLATE_NAMESPACE, f"{kind}:{handle}").hex


def _text(value: object) -> str:
    return escape(str(value))


def _time(when: date | datetime) -> str:
    """A time as GnuCash writes one; a date is 10:59 UTC, GnuCash's neutral time."""
    if isinstance(when, datetime):
        return when.strftime(_TIME)
    return datetime(when.year, when.month, when.day, 10, 59).strftime(_TIME)


def _gdate(tag: str, when: date, indent: str) -> list[str]:
    return [f"{indent}<{tag}>", f"{indent}  <gdate>{when.isoformat()}</gdate>", f"{indent}</{tag}>"]


def _slot(key: str, kind: str, value: str, indent: str) -> list[str]:
    return [
        f"{indent}<slot>",
        f"{indent}  <slot:key>{_text(key)}</slot:key>",
        f'{indent}  <slot:value type="{kind}">{_text(value)}</slot:value>',
        f"{indent}</slot>",
    ]


def _frame(key: str, inner: list[str], indent: str) -> list[str]:
    return [
        f"{indent}<slot>",
        f"{indent}  <slot:key>{_text(key)}</slot:key>",
        f'{indent}  <slot:value type="frame">',
        *inner,
        f"{indent}  </slot:value>",
        f"{indent}</slot>",
    ]


def _numeric(value: Money, fraction: int) -> tuple[str, bool]:
    """``num/den`` at ``fraction``, and whether that is exact (else the exact value)."""
    fraction = max(1, int(fraction or 1))
    if value.quantize(fraction) == value:
        numerator, denominator = value.as_gnc(fraction)
        return f"{numerator}/{denominator}", True
    return f"{value.numerator}/{value.denominator}", False


def _commodity_ref(commodity: Commodity, tag: str, indent: str) -> list[str]:
    return [
        f"{indent}<{tag}>",
        f"{indent}  <cmdty:space>{_text(_space(commodity))}</cmdty:space>",
        f"{indent}  <cmdty:id>{_text(commodity.mnemonic)}</cmdty:id>",
        f"{indent}</{tag}>",
    ]


def _space(commodity: Commodity) -> str:
    return "CURRENCY" if commodity.is_currency else (commodity.namespace or "NONE")


class _Writer:
    def __init__(self, db: DbSQLite, path: str) -> None:
        self.db = db
        self.result = GnuCashBookExport(path=path)
        self.lines: list[str] = []
        currency = book_currency(db)
        if currency is None:
            raise GnuCashExportError(
                "The book has no currency to give GnuCash.", "gnucash_export.no_currency"
            )
        self.currency = currency
        self.commodities = {item.handle: item for item in db.iter_commodities()}
        self.accounts = [account for account in db.iter_accounts()]
        self.by_handle = {account.handle: account for account in self.accounts}
        self.root = next((account for account in self.accounts if account.is_root), None)
        self.inexact = 0
        #: Counts of what this book could not hold, by (label, note).
        self.notes: dict[tuple[str, str], int] = {}

    # ------------------------------------------------------------- helpers

    def count(self, label: str, note: str = "", by: int = 1) -> None:
        self.notes[(label, note)] = self.notes.get((label, note), 0) + by

    def commodity_of(self, account: Account) -> Commodity:
        found = self.commodities.get(account.commodity or "")
        return found if found is not None else self.currency

    def transaction_currency(self, transaction: Transaction) -> Commodity:
        found = self.commodities.get(transaction.currency or "")
        return found if found is not None and found.is_currency else self.currency

    def amount(self, value: Money, fraction: int) -> str:
        text, exact = _numeric(value, fraction)
        if not exact:
            self.inexact += 1
        return text

    def gnucash_type(self, account: Account) -> str:
        if account.is_root:
            return "ROOT"
        source = account.source_atype
        commodity = self.commodity_of(account)
        if source is not None and source.to_account_type() is account.atype:
            chosen = source.value
        elif (
            source is not None
            and source.account_class is account.account_class
            and (
                account.atype in (AccountType.INVESTMENT, AccountType.RETIREMENT, AccountType.BANK)
            )
        ):
            chosen = source.value
        elif account.atype in (AccountType.INVESTMENT, AccountType.RETIREMENT) and not (
            commodity.is_currency
        ):
            chosen = "STOCK"
        else:
            chosen = _TYPES[account.atype]
        if chosen in _SECURITY_TYPES and commodity.is_currency:
            chosen = "ASSET" if account.account_class is AccountClass.ASSET else chosen
        return chosen

    # ----------------------------------------------------------------- parts

    def used_commodities(self) -> list[Commodity]:
        used: dict[str, Commodity] = {self.currency.handle: self.currency}
        for account in self.accounts:
            commodity = self.commodity_of(account)
            used[commodity.handle] = commodity
        for price in self.prices:
            for handle in (price.commodity, price.currency):
                if handle in self.commodities:
                    used[handle] = self.commodities[handle]
        for currency in self.transaction_currencies:
            used[currency.handle] = currency
        return sorted(used.values(), key=lambda item: (not item.is_currency, item.mnemonic))

    def write_commodity(self, commodity: Commodity) -> None:
        lines = [
            '<gnc:commodity version="2.0.0">',
            f"  <cmdty:space>{_text(_space(commodity))}</cmdty:space>",
            f"  <cmdty:id>{_text(commodity.mnemonic)}</cmdty:id>",
        ]
        if not commodity.is_currency:
            lines.append(f"  <cmdty:name>{_text(commodity.fullname)}</cmdty:name>")
            lines.append(
                f"  <cmdty:fraction>{max(1, int(commodity.fraction or 1))}</cmdty:fraction>"
            )
        if commodity.quote_source:
            lines.append("  <cmdty:get_quotes/>")
            lines.append(
                f"  <cmdty:quote_source>{_text(commodity.quote_source)}</cmdty:quote_source>"
            )
            lines.append("  <cmdty:quote_tz/>")
        lines.append("</gnc:commodity>")
        self.lines.extend(lines)

    def write_template_commodity(self) -> None:
        self.lines.extend(
            [
                '<gnc:commodity version="2.0.0">',
                "  <cmdty:space>template</cmdty:space>",
                "  <cmdty:id>template</cmdty:id>",
                "  <cmdty:name>template</cmdty:name>",
                "  <cmdty:xcode>template</cmdty:xcode>",
                "  <cmdty:fraction>1</cmdty:fraction>",
                "</gnc:commodity>",
            ]
        )

    def write_prices(self) -> None:
        written = []
        for price in self.prices:
            commodity = self.commodities.get(price.commodity)
            currency = self.commodities.get(price.currency)
            if commodity is None or currency is None:
                self.count("Prices whose commodity is missing")
                continue
            source = price.source if price.source in _PRICE_SOURCES else "user:price"
            kind = price.quote_type if price.quote_type in _PRICE_TYPES else "unknown"
            value, _exact = _numeric(price.value, 10**9)
            written.extend(
                [
                    "  <price>",
                    f'    <price:id type="guid">{_guid(price.handle)}</price:id>',
                    *_commodity_ref(commodity, "price:commodity", "    "),
                    *_commodity_ref(currency, "price:currency", "    "),
                    "    <price:time>",
                    f"      <ts:date>{_time(price.quote_date)}</ts:date>",
                    "    </price:time>",
                    f"    <price:source>{_text(source)}</price:source>",
                    f"    <price:type>{_text(kind)}</price:type>",
                    f"    <price:value>{value}</price:value>",
                    "  </price>",
                ]
            )
            self.result.prices += 1
        if written:
            self.lines.extend(['<gnc:pricedb version="1">', *written, "</gnc:pricedb>"])

    def account_slots(self, account: Account) -> list[str]:
        slots: list[str] = []
        if account.hidden:
            slots += _slot("hidden", "string", "true", "    ")
        if account.notes:
            slots += _slot("notes", "string", account.notes, "    ")
        if account.placeholder:
            slots += _slot("placeholder", "string", "true", "    ")
        slots += self.kept_slots(account)
        return slots

    def kept_slots(self, account: Account) -> list[str]:
        """The other GnuCash settings an imported account kept (``source_fields``)."""
        own = {"slot:notes", "slot:placeholder", "slot:hidden"}
        tree: dict[str, object] = {}
        for item in account.source_fields:
            if not item.name.startswith("slot:") or item.name in own:
                continue
            if item.value_type in ("frame", "missing"):
                continue
            parts = item.name[len("slot:") :].split("/")
            node = tree
            for part in parts[:-1]:
                child = node.setdefault(part, {})
                if not isinstance(child, dict):
                    break
                node = child
            else:
                node[parts[-1]] = (item.value_type, item.value)

        def render(node: dict[str, object], indent: str) -> list[str]:
            lines: list[str] = []
            for key, value in node.items():
                if isinstance(value, dict):
                    lines += _frame(key, render(value, indent + "    "), indent)
                elif isinstance(value, tuple):
                    kind, text = str(value[0]), str(value[1])
                    if kind == "gdate":
                        lines += [
                            f"{indent}<slot>",
                            f"{indent}  <slot:key>{_text(key)}</slot:key>",
                            f'{indent}  <slot:value type="gdate">',
                            f"{indent}    <gdate>{_text(text)}</gdate>",
                            f"{indent}  </slot:value>",
                            f"{indent}</slot>",
                        ]
                    else:
                        lines += _slot(key, kind, text, indent)
            return lines

        return render(tree, "    ")

    def write_account(self, account: Account) -> None:
        lines = [
            '<gnc:account version="2.0.0">',
            f"  <act:name>{_text('Root Account' if account.is_root else account.name)}</act:name>",
            f'  <act:id type="guid">{_guid(account.handle)}</act:id>',
            f"  <act:type>{self.gnucash_type(account)}</act:type>",
        ]
        if not account.is_root:
            commodity = self.commodity_of(account)
            scu = account.commodity_scu or commodity.fraction or 100
            lines += _commodity_ref(commodity, "act:commodity", "  ")
            lines.append(f"  <act:commodity-scu>{int(scu)}</act:commodity-scu>")
            if account.code:
                lines.append(f"  <act:code>{_text(account.code)}</act:code>")
            if account.description:
                lines.append(f"  <act:description>{_text(account.description)}</act:description>")
            slots = self.account_slots(account)
            if slots:
                lines += ["  <act:slots>", *(f"  {line}" for line in slots), "  </act:slots>"]
            parent = account.parent if account.parent in self.by_handle else None
            parent = parent or (self.root.handle if self.root is not None else None)
            if parent is not None:
                lines.append(f'  <act:parent type="guid">{_guid(parent)}</act:parent>')
        lines.append("</gnc:account>")
        self.lines.extend(lines)
        self.result.accounts += 1

    def write_transaction(self, transaction: Transaction) -> None:
        currency = self.transaction_currency(transaction)
        splits = [split for split in transaction.splits if not split.importer_added]
        if not splits:
            self.count("Transactions with no splits")
            return
        lines = [
            '<gnc:transaction version="2.0.0">',
            f'  <trn:id type="guid">{_guid(transaction.handle)}</trn:id>',
            *_commodity_ref(currency, "trn:currency", "  "),
        ]
        if transaction.num:
            lines.append(f"  <trn:num>{_text(transaction.num)}</trn:num>")
        entered = transaction.enter_date or datetime.combine(
            transaction.post_date, datetime.min.time()
        )
        lines += [
            "  <trn:date-posted>",
            f"    <ts:date>{_time(transaction.post_date)}</ts:date>",
            "  </trn:date-posted>",
            "  <trn:date-entered>",
            f"    <ts:date>{_time(entered)}</ts:date>",
            "  </trn:date-entered>",
            f"  <trn:description>{_text(transaction.description)}</trn:description>",
            "  <trn:slots>",
            "    <slot>",
            "      <slot:key>date-posted</slot:key>",
            '      <slot:value type="gdate">',
            f"        <gdate>{transaction.post_date.isoformat()}</gdate>",
            "      </slot:value>",
            "    </slot>",
        ]
        link = self.document_link(transaction)
        if link:
            lines += _slot("assoc_uri", "string", link, "    ")
        if transaction.notes:
            lines += _slot("notes", "string", transaction.notes, "    ")
        lines.append("  </trn:slots>")
        lines.append("  <trn:splits>")
        for split in splits:
            lines += self.split_lines(split, currency)
        lines += ["  </trn:splits>", "</gnc:transaction>"]
        self.lines.extend(lines)
        self.result.transactions += 1

    def document_link(self, transaction: Transaction) -> str:
        """GnuCash links one document to a transaction: its own link, else the first."""
        documents = [item for item in transaction.attachments if item]
        link = transaction.source_link or (documents[0] if documents else "")
        extra = len(documents) - (0 if transaction.source_link else 1)
        if extra > 0:
            self.count("Documents beyond the one GnuCash links to a transaction", by=extra)
        return link

    def split_lines(self, split: Split, currency: Commodity) -> list[str]:
        account = self.by_handle.get(split.account)
        account_fraction = (
            (account.commodity_scu or self.commodity_of(account).fraction)
            if account is not None
            else currency.fraction
        )
        state = split.reconcile.value if isinstance(split.reconcile, ReconcileState) else "n"
        lines = [
            "    <trn:split>",
            f'      <split:id type="guid">{_guid(split.handle)}</split:id>',
        ]
        if split.memo:
            lines.append(f"      <split:memo>{_text(split.memo)}</split:memo>")
        if split.action:
            lines.append(f"      <split:action>{_text(split.action)}</split:action>")
        lines.append(
            f"      <split:reconciled-state>{state if state in _STATES else 'n'}"
            "</split:reconciled-state>"
        )
        if state == "y" and split.reconcile_date is not None:
            lines += [
                "      <split:reconcile-date>",
                f"        <ts:date>{_time(split.reconcile_date)}</ts:date>",
                "      </split:reconcile-date>",
            ]
        lines += [
            f"      <split:value>{self.amount(split.value, currency.fraction)}</split:value>",
            f"      <split:quantity>{self.amount(split.quantity, account_fraction)}"
            "</split:quantity>",
            f'      <split:account type="guid">{_guid(split.account)}</split:account>',
            "    </trn:split>",
        ]
        return lines

    # -------------------------------------------------------- schedules

    def write_templates(self, schedules: list[ScheduledTransaction]) -> None:
        template_root = _derived("template-root", self.root.handle if self.root else "book")
        lines = [
            "<gnc:template-transactions>",
            '<gnc:account version="2.0.0">',
            "  <act:name>Template Root</act:name>",
            f'  <act:id type="guid">{template_root}</act:id>',
            "  <act:type>ROOT</act:type>",
            "</gnc:account>",
        ]
        for schedule in schedules:
            lines += [
                '<gnc:account version="2.0.0">',
                f"  <act:name>{_guid(schedule.handle)}</act:name>",
                f'  <act:id type="guid">{_derived("template-account", schedule.handle)}</act:id>',
                "  <act:type>BANK</act:type>",
                "  <act:commodity>",
                "    <cmdty:space>template</cmdty:space>",
                "    <cmdty:id>template</cmdty:id>",
                "  </act:commodity>",
                "  <act:commodity-scu>1</act:commodity-scu>",
                f'  <act:parent type="guid">{template_root}</act:parent>',
                "</gnc:account>",
            ]
        for schedule in schedules:
            lines += self.template_transaction(schedule)
        lines.append("</gnc:template-transactions>")
        self.lines.extend(lines)

    def template_legs(self, schedule: ScheduledTransaction) -> list[tuple[str, str, str, Money]]:
        """Each leg as ``(account, memo, formula, amount)``: the legs in force at the
        schedule's next date (versions applied), each GnuCash formula kept, and any
        formula only BreadSched can work out given as its amount then."""
        recurrence = schedule.recurrence
        listed = (
            recurrence.next_after(date.today() - timedelta(days=1))
            or recurrence.last_occurrence()
            or recurrence.start
        )
        try:
            legs = schedule.legs_at(listed)
        except (FormulaError, ValueError, ArithmeticError):
            legs = []
        if not legs:
            # Unpriceable now: the template's own legs, each at its own amount.
            legs_found = [
                (
                    split.account,
                    split.memo,
                    split.formula,
                    split.direction,
                    split.amount or Money(0),
                )
                for split in schedule.splits
            ]
        else:
            legs_found = [
                (leg.account, leg.split.memo, leg.split.formula, leg.split.direction, leg.value)
                for leg in legs
            ]
        found = []
        for account, memo, formula, direction, value in legs_found:
            if account not in self.by_handle:
                continue
            formula = (formula or "").strip()
            if formula and {name.lower() for name in _names(formula)} & _BREADSCHED_NAMES:
                self.count(
                    "Schedule formulas only BreadSched can work out",
                    "each is given as its amount at the schedule's next date",
                )
                formula = ""
            if formula and direction == -1:
                formula = f"-({formula})"
            found.append((account, memo, formula, value))
        return found

    def template_transaction(self, schedule: ScheduledTransaction) -> list[str]:
        currency = self.commodities.get(schedule.currency or "") or self.currency
        if not currency.is_currency:
            currency = self.currency
        lines = [
            '<gnc:transaction version="2.0.0">',
            f'  <trn:id type="guid">{_derived("template-transaction", schedule.handle)}</trn:id>',
            *_commodity_ref(currency, "trn:currency", "  "),
        ]
        if schedule.num:
            lines.append(f"  <trn:num>{_text(schedule.num)}</trn:num>")
        start = _recurrence_start(schedule.recurrence)
        lines += [
            "  <trn:date-posted>",
            f"    <ts:date>{_time(start)}</ts:date>",
            "  </trn:date-posted>",
            "  <trn:date-entered>",
            f"    <ts:date>{_time(start)}</ts:date>",
            "  </trn:date-entered>",
            f"  <trn:description>{_text(schedule.name)}</trn:description>",
        ]
        if schedule.notes:
            lines += [
                "  <trn:slots>",
                *_slot("notes", "string", schedule.notes, "    "),
                "  </trn:slots>",
            ]
        lines.append("  <trn:splits>")
        template_account = _derived("template-account", schedule.handle)
        for index, (account, memo, formula, value) in enumerate(self.template_legs(schedule)):
            debit, credit = _formulas(formula, value)
            debit_numeric = "0/1" if debit == "" else self.amount(abs(value), currency.fraction)
            credit_numeric = "0/1" if credit == "" else self.amount(abs(value), currency.fraction)
            frame = [
                *_slot("account", "guid", _guid(account), "        "),
                *_slot("credit-formula", "string", credit, "        "),
                *_slot("credit-numeric", "numeric", credit_numeric, "        "),
                *_slot("debit-formula", "string", debit, "        "),
                *_slot("debit-numeric", "numeric", debit_numeric, "        "),
            ]
            lines += [
                "    <trn:split>",
                f'      <split:id type="guid">'
                f"{_derived(f'template-split-{index}', schedule.handle)}</split:id>",
            ]
            if memo:
                lines.append(f"      <split:memo>{_text(memo)}</split:memo>")
            lines += [
                "      <split:reconciled-state>n</split:reconciled-state>",
                "      <split:value>0/1</split:value>",
                "      <split:quantity>0/1</split:quantity>",
                f'      <split:account type="guid">{template_account}</split:account>',
                "      <split:slots>",
                *_frame("sched-xaction", frame, "        "),
                "      </split:slots>",
                "    </trn:split>",
            ]
        lines += ["  </trn:splits>", "</gnc:transaction>"]
        return lines

    def write_schedule(self, schedule: ScheduledTransaction) -> None:
        recurrence = schedule.recurrence
        start = _recurrence_start(recurrence)
        enabled = schedule.enabled and not schedule.placeholder and not schedule.unsupported_reason
        name = f"{schedule.name} (estimate)" if schedule.placeholder else schedule.name
        lines = [
            '<gnc:schedxaction version="2.0.0">',
            f'  <sx:id type="guid">{_guid(schedule.handle)}</sx:id>',
            f"  <sx:name>{_text(name)}</sx:name>",
            f"  <sx:enabled>{'y' if enabled else 'n'}</sx:enabled>",
            f"  <sx:autoCreate>{'y' if schedule.auto_create else 'n'}</sx:autoCreate>",
            "  <sx:autoCreateNotify>n</sx:autoCreateNotify>",
            f"  <sx:advanceCreateDays>{int(schedule.advance_days or 0)}</sx:advanceCreateDays>",
            f"  <sx:advanceRemindDays>{int(schedule.remind_days or 0)}</sx:advanceRemindDays>",
            f"  <sx:instanceCount>{_entered_count(schedule)}</sx:instanceCount>",
            *_gdate("sx:start", start, "  "),
        ]
        if schedule.last_posted is not None:
            lines += _gdate("sx:last", schedule.last_posted, "  ")
        if recurrence.count:
            remaining = max(0, recurrence.count - _entered_count(schedule))
            lines += [
                f"  <sx:num-occur>{int(recurrence.count)}</sx:num-occur>",
                f"  <sx:rem-occur>{remaining}</sx:rem-occur>",
            ]
        elif recurrence.end is not None:
            lines += _gdate("sx:end", recurrence.end, "  ")
        lines += [
            f'  <sx:templ-acct type="guid">{_derived("template-account", schedule.handle)}'
            "</sx:templ-acct>",
            "  <sx:schedule>",
            *self.recurrence_lines(schedule),
            "  </sx:schedule>",
            "</gnc:schedxaction>",
        ]
        self.lines.extend(lines)
        self.result.schedules += 1

    def recurrence_lines(self, schedule: ScheduledTransaction) -> list[str]:
        kept = schedule.source_recurrence
        if (
            schedule.unsupported_reason
            and isinstance(kept, list)
            and all(isinstance(item, str) and "recurrence" in item for item in kept)
        ):
            # GnuCash's own rules, kept as they were imported.
            return [_plain_recurrence(str(item)) for item in kept]
        recurrence = schedule.recurrence
        rules: list[tuple[str, int, date]] = []
        if recurrence.period is PeriodType.SEMI_MONTH:
            for day in (
                recurrence.day_of_month or recurrence.start.day,
                recurrence.second_day_of_month or 15,
            ):
                period = "end of month" if day == -1 else "month"
                rules.append((period, recurrence.interval, _first_on_day(recurrence.start, day)))
        elif recurrence.period is PeriodType.MONTH and recurrence.day_of_month == -1:
            rules.append(("end of month", recurrence.interval, _recurrence_start(recurrence)))
        else:
            mult = 0 if recurrence.period is PeriodType.ONCE else recurrence.interval
            rules.append((_PERIODS[recurrence.period], mult, _recurrence_start(recurrence)))
        weekend = _WEEKEND.get(recurrence.weekend_adjust)
        lines = []
        for period, mult, start in rules:
            lines += [
                '    <gnc:recurrence version="1.0.0">',
                f"      <recurrence:mult>{mult}</recurrence:mult>",
                f"      <recurrence:period_type>{period}</recurrence:period_type>",
                *_gdate("recurrence:start", start, "      "),
            ]
            if weekend:
                lines.append(f"      <recurrence:weekend_adj>{weekend}</recurrence:weekend_adj>")
            lines.append("    </gnc:recurrence>")
        return lines

    # ------------------------------------------------------------- book

    def build(self) -> str:
        db = self.db
        self.prices: list[CommodityPrice] = list(db.iter_prices())
        transactions = list(db.iter_transactions())
        self.transaction_currencies = [self.transaction_currency(item) for item in transactions]
        schedules = list(db.iter_scheduled())
        commodities = self.used_commodities()
        ordered = _parents_first(self.accounts)
        if self.root is None:
            raise GnuCashExportError("The book has no root account.", "gnucash_export.no_root")
        header = [
            '<?xml version="1.0" encoding="utf-8" ?>',
            "<gnc-v2",
            *(
                f'     xmlns:{name}="http://www.gnucash.org/XML/{name}"'
                for name in _NAMESPACES[:-1]
            ),
            f'     xmlns:{_NAMESPACES[-1]}="http://www.gnucash.org/XML/{_NAMESPACES[-1]}">',
            '<gnc:count-data cd:type="book">1</gnc:count-data>',
            '<gnc:book version="2.0.0">',
            f'<book:id type="guid">{_derived("book", self.root.handle)}</book:id>',
        ]
        body_start = len(self.lines)
        for commodity in commodities:
            self.write_commodity(commodity)
        self.result.commodities = len(commodities)
        self.write_template_commodity()
        self.write_prices()
        for account in ordered:
            self.write_account(account)
        for transaction in transactions:
            self.write_transaction(transaction)
        if schedules:
            self.write_templates(schedules)
            for schedule in schedules:
                self.write_schedule(schedule)
        body = self.lines[body_start:]
        counts = [
            ("commodity", self.result.commodities),
            ("account", self.result.accounts),
            ("transaction", self.result.transactions),
            ("schedxaction", self.result.schedules),
            ("price", self.result.prices),
        ]
        header += [
            f'<gnc:count-data cd:type="{kind}">{number}</gnc:count-data>'
            for kind, number in counts
            if number
        ]
        return "\n".join([*header, *body, "</gnc:book>", "</gnc-v2>", ""])


def _names(formula: str) -> list[str]:
    """The names a formula uses (its variables and functions)."""
    names, word = [], ""
    for char in formula + " ":
        if char.isalnum() or char == "_":
            word += char
            continue
        if word and not word[0].isdigit():
            names.append(word)
        word = ""
    return names


def _formulas(formula: str, value: Money) -> tuple[str, str]:
    """``(debit formula, credit formula)``: GnuCash puts what leaves an account, a
    negative amount, in its credit formula, as a positive one."""
    if formula:
        text = formula.strip()
        if text.startswith("-(") and text.endswith(")"):
            return "", text[2:-1].strip()
        return text, ""
    if value < 0:
        return "", _plain_amount(-value)
    return _plain_amount(value), ""


def _plain_amount(value: Money) -> str:
    return format(value.to_decimal().normalize(), "f")


def _first_on_day(start: date, day: int) -> date:
    """The first date on or after ``start`` on day ``day`` of a month (-1 the last)."""
    found = add_months(start, 0, day=day)
    return found if found >= start else add_months(start, 1, day=day)


def _recurrence_start(recurrence: Recurrence) -> date:
    """The first date the rule fires on, as GnuCash takes a rule's day from its start."""
    if recurrence.period in (PeriodType.MONTH, PeriodType.YEAR) and recurrence.day_of_month:
        found = add_months(recurrence.start, 0, day=recurrence.day_of_month)
        if found < recurrence.start:
            step = (
                12 * recurrence.interval
                if recurrence.period is PeriodType.YEAR
                else recurrence.interval
            )
            found = add_months(recurrence.start, step, day=recurrence.day_of_month)
        return found
    if recurrence.period is PeriodType.SEMI_MONTH:
        day = recurrence.day_of_month or recurrence.start.day
        return _first_on_day(recurrence.start, day)
    return recurrence.start


def _entered_count(schedule: ScheduledTransaction) -> int:
    if schedule.last_posted is None:
        return 0
    try:
        return max(0, schedule.recurrence.index_of(schedule.last_posted))
    except (ValueError, ArithmeticError):
        return 0


def _plain_recurrence(text: str) -> str:
    """An imported ``<gnc:recurrence>`` as it was, under the prefixes this book declares."""
    import re

    cleaned = re.sub(r'\s+xmlns(:\w+)?="[^"]*"', "", text)
    cleaned = re.sub(r"ns\d+:", "", cleaned)
    return f"    {cleaned.strip()}"


def _parents_first(accounts: Iterable[Account]) -> list[Account]:
    """Every account after its parent, the root first, siblings by name."""
    listed = list(accounts)
    children: dict[str | None, list[Account]] = {}
    handles = {account.handle for account in listed}
    for account in listed:
        parent = account.parent if account.parent in handles else None
        children.setdefault(None if account.is_root else parent, []).append(account)
    ordered: list[Account] = []

    def visit(parent: str | None) -> None:
        for child in sorted(
            children.get(parent, []), key=lambda item: (not item.is_root, item.name)
        ):
            ordered.append(child)
            visit(child.handle)

    visit(None)
    seen = {account.handle for account in ordered}
    ordered += [account for account in listed if account.handle not in seen]
    return ordered


def _left_out(db: DbSQLite, writer: _Writer) -> list[str]:
    """What only BreadSched holds, each with how much of it the new book leaves out,
    as "Scenarios: 2"; the last line names what every book leaves out."""
    found: list[str] = []

    def add(number: int, label: str, note: str = "") -> None:
        if number:
            found.append(f"{label}: {number}" + (f" ({note})" if note else ""))

    schedules = list(db.iter_scheduled())
    transactions = list(db.iter_transactions())
    splits = [split for item in transactions for split in item.splits]
    accounts = writer.accounts
    add(
        sum(1 for item in schedules if item.placeholder),
        "Estimates",
        "written as disabled scheduled transactions, which GnuCash never enters",
    )
    add(
        sum(1 for item in schedules if item.versions),
        "Schedules with future changes",
        "GnuCash gets the amounts in force at their next date",
    )
    add(
        sum(1 for item in schedules if item.skipped or item.closed_occurrences),
        "Schedules with skipped or closed dates",
    )
    add(len(list(db.iter_scenarios())), "Scenarios")
    add(len(list(db.iter_savings_goals())), "Savings goals")
    add(len(list(db.iter_fsa_claims())), "FSA claims")
    add(len(list(db.iter_receivables())), "Reimbursable expenses")
    add(sum(1 for item in transactions if item.tags), "Transactions with tags")
    add(
        sum(1 for split in splits if split.plan_allocations or split.not_planned)
        + sum(1 for item in transactions if item.planned_occurrence),
        "Matches to the plan",
    )
    add(
        sum(
            1
            for split in splits
            if split.planning_flow is not None or split.investment_activity is not None
        ),
        "Splits with a planning purpose or investment activity",
    )
    add(sum(1 for split in splits if split.lot_picks), "Sales choosing their lots")
    add(
        sum(1 for split in splits if split.importer_added),
        "Balancing splits BreadSched added for its own bookkeeping",
    )
    add(
        sum(1 for item in accounts if item.atype is AccountType.CREDIT and item.card.payment_day),
        "Credit cards' payment settings",
    )
    add(sum(1 for item in accounts if item.atype is AccountType.LOAN), "Loans' terms")
    for (label, note), number in sorted(writer.notes.items()):
        add(number, label, note)
    add(
        writer.inexact,
        "Amounts finer than their currency or security allows",
        "written exactly, as GnuCash may show them",
    )
    found.append(
        "In every book: the plan, jars, the Dashboard and its settings, reconciliation "
        "statements, and each account's BreadSched settings (its kind, projection "
        "rates, and planning choices)"
    )
    return found


def export_gnucash_book(
    db: DbSQLite, path: str | Path, *, replace: bool = False
) -> GnuCashBookExport:
    """Write ``db`` as a new compressed GnuCash XML book at ``path``.

    Refuses an existing file unless ``replace`` (a save dialog has asked), and
    never leaves a half-written book: the book is written to a temporary file
    beside ``path`` and moved into place whole.
    """
    target = Path(path)
    if target.exists() and not replace:
        raise GnuCashExportError(f"{target} already exists.", "gnucash_export.exists")
    if target.exists() and db.path and Path(db.path).resolve() == target.resolve():
        raise GnuCashExportError("The GnuCash book cannot replace the book being exported.")
    writer = _Writer(db, str(target))
    text = writer.build()
    writer.result.left_out = _left_out(db, writer)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.part")
    try:
        with gzip.open(temporary, "wb") as handle:
            handle.write(text.encode("utf-8"))
        os.replace(temporary, target)
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise GnuCashExportError(f"The GnuCash book could not be written: {error}") from error
    return writer.result
