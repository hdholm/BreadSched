"""Stable service-error wording, translated through gettext.

Every interface shows a ``ServiceError`` through ``service_error_message``; the codes
and their English templates live here, and ``configure_language`` selects the
catalog from ``breadsched/locale``.
"""

from __future__ import annotations

import gettext
from pathlib import Path

from ..gen.services import ServiceError

_LOCALE_DIR = Path(__file__).parent.parent / "locale"


_translation: gettext.NullTranslations = gettext.translation(
    "breadsched", localedir=_LOCALE_DIR, fallback=True
)


_SERVICE_MESSAGES = {
    "schedules.days.invalid": "The number of days ahead cannot be negative",
    "plan.requirement_kind.invalid": "Only a mortgage cash requirement can be explained",
    "plan.bridge_kind.combined": (
        "A cash bridge value is the book's spendable cash, so it names no account"
    ),
    "find.direction.invalid": "Choose money in, money out, or either",
    "find.sort.invalid": "Choose date, amount, account, or description to sort by",
    "find.group_by.invalid": ("Choose account, month, year, tag, description, notes, or no groups"),
    "find.subtotals.invalid": (
        "Choose subtotals among account, month, year, tag, description, and notes, each once"
    ),
    "find.dates.order": "The first date is after the last",
    "find.amounts.order": "The smallest amount is larger than the largest",
    "find.account.missing": "An account to search no longer exists",
    "replace.field.invalid": "Choose descriptions, notes, memos, tags, or accounts to replace",
    "replace.find.required": "Enter what to find, or choose to replace the whole field",
    "replace.account.find": "Choose the account to move from",
    "replace.account.replacement": "Choose an account that can hold transactions to move to",
    "replace.account.same": "Choose two different accounts",
    "replace.choices.required": "Check at least one change to make",
    "replace.changed": "The book changed since these changes were listed; list them again",
    "replace.split.reconciled": "Reconciled: change its account in its register",
    "replace.split.commodity": "The accounts hold different commodities",
    "dashboard.group.name.empty": "Give each Dashboard group a name",
    "dashboard.liquidity_days.invalid": "The liquidity horizon cannot be negative",
    "dashboard.emergency_months.invalid": "The emergency fund horizon cannot be negative",
    "dashboard.group.name.duplicate": "Two Dashboard groups have the same name",
    "dashboard.group.kind.invalid": "Choose a valid Dashboard group kind",
    "dashboard.group.account.not_found": "A Dashboard group names an account that no longer exists",
    "dashboard.group.account.duplicate": "An account can be in only one Dashboard group",
    "dashboard.section.invalid": "Choose a Dashboard section that exists",
    "dashboard.layout.key.invalid": "Arrange only Dashboard items that exist",
    "dashboard.layout.key.duplicate": "Place each Dashboard item once",
    "dashboard.layout.size.invalid": (
        "Make each Dashboard item 1 to 4 columns wide and 1 to 8 rows tall"
    ),
    "account.not_found": "The account no longer exists",
    "account.depreciation.rate.invalid": (
        "The yearly loss of value must be more than 0% and less than 100%"
    ),
    "account.depreciation.value.incomplete": (
        "Give both the value and the date it was worth that, or neither"
    ),
    "account.depreciation.value.invalid": "The known value cannot be negative",
    "account.depreciation.value.future": "The date of the known value cannot be in the future",
    "account.cost_basis_method.invalid": "Choose first in, first out or average cost",
    "account.name.required": "Give the account a name",
    "account.name.duplicate": "An account with that name already exists under this parent",
    "account.identity.changed": "The account identity changed while it was edited",
    "account.source.mismatch": "The account changed while it was being edited",
    "account.type.user_required": "Choose a user account type",
    "account.parent.required": "Choose a parent account",
    "account.parent.not_found": "The parent account no longer exists",
    "account.parent.cycle": "An account cannot be its own ancestor",
    "account.commodity.not_found": "The account commodity no longer exists",
    "account.commodity_scu.invalid": "Commodity SCU must be a positive integer",
    "account.linked_asset.not_found": "The linked asset no longer exists",
    "account.linked_asset.invalid": "A loan can only link to an asset account",
    "account.card.type_required": "Card payment settings require a credit-card account",
    "account.card.payment_day.invalid": "Payment day must be between 1 and 28",
    "account.card.usual_payment.required": "A card carrying a balance needs a usual payment",
    "account.card.usual_payment.non_positive": "The usual payment must be positive",
    "account.card.payment_account.not_found": "The card payment account no longer exists",
    "account.card.payment_account.invalid": "Choose a Bank or Cash payment account",
    "account.fsa_dependent_care.carryover": (
        "A dependent care FSA cannot carry unused money into the next plan year"
    ),
    "account.fsa_years.overlap": "FSA funding years cannot overlap",
    "account.opening.equity.not_found": "No equity account can receive the opening balance",
    "account.root.protected": "The root account cannot be deleted",
    "account.in_use": "Accounts with history or children cannot be deleted",
    "claim.not_found": "The FSA claim no longer exists",
    "currency.not_found": "No currency matches; use its code or exact handle",
    "currency.not_currency": "That commodity is not a currency",
    "currency.reference.ambiguous": "More than one currency matches; use its exact handle",
    "rate.source.invalid": "The source must be a known currency",
    "security.not_found": "The security no longer exists",
    "security.is_currency": "Choose a security, not a currency",
    "security.price.invalid": "The price must be greater than zero",
    "security.currency.invalid": "Choose a quote currency",
    "security.symbol.required": "Give the new security a symbol",
    "security.symbol.duplicate": "That security symbol already exists",
    "security.namespace.invalid": "A security's namespace cannot be a currency namespace",
    "security.fraction.invalid": "The security's share fraction must be positive",
    "rate.target.invalid": "The target must be a known currency",
    "rate.currency.same": "Choose two different currencies",
    "rate.value.invalid": "The rate must be greater than zero",
    "claim.reference.ambiguous": "That matches more than one FSA claim; use more of its handle",
    "claim.report.grouping": "Group claims by status, account, year, or provider",
    "claim.link.transaction.not_found": "A linked transaction no longer exists",
    "claim.link.split.not_found": "A linked transaction entry no longer exists",
    "claim.split.owned_posting": (
        "That is BreadSched's own receivable reclassification; link the original "
        "transaction instead"
    ),
    "claim.draft.no_cost": (
        "That transaction spends nothing on an expense account, so it starts no claim; "
        "attach an FSA reimbursement or refund to its claim in Review instead"
    ),
    "claim.draft.no_fsa_account": (
        "This book has no FSA account; create one with a funding year first"
    ),
    "claim.receivable.not_found": "The linked reimbursable expense no longer exists",
    "claim.receivable.taken": (
        "Another FSA claim already covers the rest of this reimbursable expense"
    ),
    "claim.allocation.account.invalid": "A claim allocation must use an FSA account",
    "claim.allocation.year.not_found": "The selected FSA funding year no longer exists",
    "claim.allocation.target.negative": "An FSA allocation target cannot be negative",
    "claim.rejection.amount.negative": "A rejected reimbursement cannot be negative",
    "claim.rejection.after_runout": "A rejected reimbursement is after the run-out window",
    "claim.reimbursement.duplicate": "A reimbursement can only be allocated once",
    "claim.reimbursement.account.mismatch": (
        "A reimbursement does not belong to the selected FSA account"
    ),
    "claim.reimbursement.after_runout": "A reimbursement is after the run-out window",
    "claim.repayment.duplicate": "A repayment can only be allocated once",
    "claim.repayment.account.mismatch": ("A repayment does not belong to the selected FSA account"),
    "claim.repayment.direction": "A repayment must pay money into the FSA",
    "claim.close.already_closed": "The claim is already closed",
    "claim.close.before_service": "A claim cannot close before its service date",
    "claim.reopen.not_closed": "The claim is not closed",
    "claim.reopen.before_close": "A claim cannot reopen before it was closed",
    "reconciliation.not_found": "The reconciliation no longer exists",
    "reconciliation.account.not_found": "The account no longer exists",
    "reconciliation.account.ineligible": (
        "Reconciliation requires an asset or liability posting account"
    ),
    "reconciliation.open.multiple": "The account has more than one open reconciliation",
    "reconciliation.open.exists": "Finish or cancel the open reconciliation first",
    "reconciliation.statement_date.not_after_completed": (
        "The statement date must follow the latest completed statement"
    ),
    "reconciliation.split.ineligible": "A selected entry is not eligible for this statement",
    "reconciliation.unbalanced": "The reconciliation is out of balance",
    "reconciliation.entry.amount": "Enter the amount on the statement, other than zero",
    "reconciliation.entry.unit": (
        "This account is not in the book's currency: enter the transaction in full"
    ),
    "reconciliation.entry.account": "One split must be in the account being reconciled",
    "card.payment.statement.not_found": "That statement is no longer in the book",
    "card.payment.not_card": "Only a finished credit card statement is paid this way",
    "card.payment.no_payment": "The payment must pay money into the card",
    "card.payment.minimum_needed": (
        "This pays less than the statement: enter the statement's minimum payment"
    ),
    "card.payment.minimum_invalid": (
        "The minimum payment must be more than zero and no more than the statement"
    ),
    "schedule.splits.unbalanced": "The splits must balance: choose an account for the rest",
    "schedule.amount.zero": "Give each split an amount other than zero",
    "reconciliation.status.not_completed": "Only a completed reconciliation can be reopened",
    "reconciliation.status.not_open": "The reconciliation is no longer open",
    "reconciliation.later_completed.exists": "Reopen later statements first",
    "reconciliation.split.changed": "A reconciled entry changed after completion",
    "reconciliation.split.missing": "A reconciled entry is missing",
    "reconciliation.split.locked": ("A reconciled entry changes only by reopening its statement"),
    "lots.transaction.not_found": "The transaction no longer exists",
    "lots.split.not_found": "The sale's split no longer exists",
    "lots.split.not_sale": "Only a sale of shares from a security account can name its lots",
    "lots.lot.unknown": "A named lot is not held just before this sale",
    "lots.lot.duplicate": "Name each lot once",
    "lots.quantity.invalid": "Enter a positive number of shares for each lot",
    "lots.quantity.exceeds_lot": "A lot cannot give more shares than it holds at the sale",
    "lots.quantity.exceeds_sale": "The named lots add up to more shares than the sale sold",
    "tax.account.not_found": "The account no longer exists",
    "tax.mark.invalid": "A tax mark is on, off, or follows GnuCash",
    "quotes.currency.not_found": "The book's reporting currency is missing",
    "quotes.commodity.not_found": "The commodity no longer exists",
    "quotes.source.invalid": "A quote source is one word, such as tsp or alphavantage",
    "quotes.source.currency": "Only currencies use the currency quote source, and only it",
    "entry.account.not_found": "The account no longer exists",
    "autocomplete.account.not_found": "The account no longer exists",
    "autocomplete.field.invalid": "Earlier entries are listed for a description, note, or memo",
    "entry.currency.not_found": "The entry's currency no longer exists",
    "entry.amount.invalid": "Enter an amount, or arithmetic such as 12.50+3",
    "entry.shares.invalid": "Enter shares such as 12.345, or arithmetic such as 10+2.5",
    "entry.price.invalid": "Enter a price such as 25.43, or arithmetic such as 100/4",
    "entry.account.not_security": "This account holds no security, so it has no shares",
    "entry.date.invalid": "Enter a date such as 2026-03-15, 3/15, 15, t, +, or ]",
    "transaction.not_found": "The transaction no longer exists",
    "transaction.source.mismatch": "The transaction changed while it was being edited",
    "transaction.description.required": "Give the transaction a description",
    "transaction.splits.too_few": "A transaction needs at least two splits",
    "transaction.accounts.same": "Use at least two different accounts",
    "transaction.account.not_found": "Choose an existing account for every split",
    "transaction.split.duplicate": "A transaction split was submitted more than once",
    "transaction.split.not_found": "A transaction split no longer exists",
    "transaction.currency.not_found": "Choose an existing transaction currency",
    "transaction.currency.invalid": "The transaction commodity must be a currency",
    "transaction.value.commodity": "Every split value must use the transaction currency",
    "transaction.quantity.commodity": "A split quantity must use its account commodity",
    "transaction.quantity.required": (
        "Enter the shares (the account-commodity quantity) for this split"
    ),
    "transaction.quantity.conversion": (
        "This split converts at its own rate; its amount cannot change without its quantity"
    ),
    "transaction.unbalanced": "The transaction is out of balance",
    "transaction.investment.invalid": "Check the investment activity classification",
    "transaction.claim.not_found": "The selected FSA claim no longer exists",
    "transaction.claim.invalid": "The transaction cannot be attached to that FSA claim",
    "transaction.receivable_posting": (
        "BreadSched keeps this transaction for a reimbursable expense; change the "
        "receivable instead"
    ),
    "loan.name.required": "Give the loan a name",
    "loan.principal.non_positive": "The amount borrowed must be positive",
    "loan.rate.negative": "The annual rate cannot be negative",
    "loan.years.out_of_range": "The term must be between 1 and 100 years",
    "loan.account.not_found": "A selected loan account no longer exists",
    "loan.account.unavailable": "Choose a posting account",
    "loan.account.liability_required": "Choose a loan or liability account",
    "loan.account.expense_required": "Choose an interest expense account",
    "loan.account.cash_required": "Choose a Bank or Cash payment account",
    "loan.escrow.incomplete": "Give both an escrow amount and an escrow account",
    "loan.escrow.non_positive": "The escrow amount must be positive",
    "loan.account.escrow_required": "Choose an escrow account",
    "import.source.required": "Choose a file to import",
    "import.source.not_found": "no file at the selected path",
    "import.source.not_file": "Choose a file, not a directory",
    "import.format.not_found": "The requested importer is not available",
    "import.format.unrecognized": "The file format is not recognised",
    "import.filename.invalid": "Choose a file with an ordinary file name",
    "import.file.empty": "That file is empty",
    "import.upload.book_required": "Save the book to a file before sending files to it",
    "users.name.invalid": "A user name is 1 to 64 letters, digits, dots, dashes, or "
    "underscores, starting with a letter or digit",
    "users.name.taken": "That user name is taken",
    "users.user.not_found": "There is no such user",
    "users.user.host_account": "This computer's own account cannot be removed",
    "users.user.last_administrator": "The last administrator cannot be removed",
    "users.password.too_short": "A password needs at least 10 characters",
    "users.password.wrong": "The current password is wrong",
    "users.password.mismatch": "The two new passwords differ",
    "users.role.invalid": "A role is owner, editor, viewer, or entry",
    "users.grant.host_account": "This computer's own account always owns its books",
    "book.permission.denied": "Your role in this book does not allow that",
    "book.not_found": "This host does not hold that book",
    "book.required": "This host holds several books; say which one",
    "preferences.unavailable": "Your own settings could not be saved on this computer",
    "host.book.missing": "There is no book at that path",
    "host.book.held": "That book is already open, here or in another program",
    "host.book.not_joined": "This host was not asked to serve that book",
    "host.local_only": "Only your own commands on this computer may change what the host serves",
    "signin.failed": "That name and password do not match",
    "signin.throttled": "Too many attempts; wait a little and try again",
    "signin.code_required": "Enter the code from your authenticator app",
    "signin.code.invalid": "That code is not right; try the newest one, or a recovery code",
    "two_step.already_on": "Two-step sign-in is already on",
    "two_step.not_started": "Start turning on two-step sign-in first",
    "two_step.code.invalid": "That code does not match; check the app's newest code",
    "file.local_only": "Send the file itself: only programs on the book's own computer "
    "may name files there",
    "attachment.folder.local_only": "Only programs on the book's own computer may change "
    "where documents are kept",
    "attachment.local_only": "That document is kept outside the book's document folders; "
    "open it on the book's own computer",
    "import.number_format.invalid": "Choose a valid number format",
    "import.date_format.invalid": "Choose a valid QIF date order",
    "writeback.source.unknown": (
        "Import the GnuCash book into BreadSched before writing changes back to it"
    ),
    "writeback.source.missing": "The GnuCash book is no longer at the path it was imported from",
    "writeback.source.other_book": "The file at that path is a different GnuCash book",
    "writeback.source.changed": (
        "The GnuCash book changed since it was last imported; import it again first"
    ),
    "writeback.source.locked": "GnuCash has the book open; close it in GnuCash first",
    "gnucash_export.unavailable": "The New GnuCash book exporter breadlet is not installed",
    "gnucash_export.no_currency": "The book has no currency to give GnuCash",
    "gnucash_export.no_root": "The book has no root account",
    "gnucash_export.exists": "A file already has that name",
    "gnucash_export.failed": "The GnuCash book could not be written",
    "writeback.source.conflict": (
        "The GnuCash book no longer matches the preview; nothing was written"
    ),
    "writeback.verify.failed": (
        "Reading the written rows back did not match; the GnuCash book was restored"
    ),
    "writeback.selection.invalid": "Choose one or more changes from the preview",
    "writeback.roundtrip.mismatch": (
        "GnuCash would not read the change back exactly as written; the book was restored"
    ),
    "writeback.keep_backups.invalid": "Keep between 1 and 1000 backups",
    "payroll.name.required": "Enter a template name",
    "payroll.name.duplicate": "Another payroll template already has that name",
    "payroll.template.not_found": "That payroll template no longer exists",
    "payroll.income.invalid": "Choose an income account that is not a placeholder for gross pay",
    "payroll.deposit.invalid": "Choose a bank or cash account for the net deposit",
    "payroll.line.account_invalid": (
        "Each line out of gross pay must go to an expense, a non-cash asset such as a "
        "retirement or FSA account, or a liability, other than the income and deposit accounts"
    ),
    "payroll.line.duplicate": "Each account may appear on only one payroll line",
    "payroll.line.amount_or_percent": "Give each payroll line either an amount or a percentage",
    "payroll.line.non_positive": "Each payroll line must take out more than zero",
    "payroll.line.not_found": "That account is not on this paycheck",
    "payroll.percent.invalid": "Enter a percentage greater than 0 and less than 100",
    "payroll.gross.non_positive": "Gross pay must be greater than zero",
    "payroll.net.non_positive": "The taxes and deductions take all of the gross pay",
    "payroll.schedule.not_paycheck": (
        "That schedule is not a paycheck: it needs an income account for gross pay, a bank "
        "or cash deposit, and only taxes, deductions, savings, or repayments besides"
    ),
    "payroll.schedule.formula": "A paycheck with formula amounts cannot take a pay change",
    "payroll.schedule.whole_amounts": (
        "Remove the schedule's month versions, and its one-time versions from that date, "
        "before adding a pay change"
    ),
    "payroll.schedule.repeated_account": (
        "A paycheck that uses one account on two lines cannot take a pay change"
    ),
    "payroll.change.before_start": "A pay change cannot start before the schedule's first date",
    "payroll.change.later_exists": (
        "This paycheck already changes after that date; change the latest pay change instead"
    ),
    "rule.match.empty": (
        "A description match must contain at least one word without digits, such as the "
        "merchant name"
    ),
    "rule.match.duplicate": "Another rule already matches that description",
    "rule.category.invalid": "Choose an income or expense category that is not a placeholder",
    "rule.not_found": "That rule no longer exists",
    "rule.position.invalid": "Choose a position within the rule list",
    "rule.transaction.not_found": "That transaction no longer exists",
    "tag.invalid": "A tag cannot contain a comma or be longer than 64 characters",
    "attachment.location.required": "Enter a file path or web address to link",
    "attachment.duplicate": "That document is already linked to this transaction",
    "attachment.file.not_found": "That file does not exist",
    "attachment.not_found": "That document is not linked to this transaction",
    "attachment.folder.unavailable": (
        "Save the book to a file, or choose an absolute attachment folder, first"
    ),
    "attachment.folder.relative": "Choose an absolute folder",
    "attachment.filename.invalid": "Choose a file with an ordinary file name",
    "attachment.file.empty": "That file is empty",
    "attachment.web_address": "A web address opens in the browser, not through BreadSched",
    "attachment.outside_folder": (
        "Link a web address or a file inside the attachment folder; attach other files "
        "to copy them there"
    ),
    "attachment.missing": "That document cannot be found; restore the file or relink it",
    "savings_goal.name.required": "Give the savings goal a name",
    "savings_goal.account.invalid": (
        "Choose an asset account in the reporting currency to hold the goal's money"
    ),
    "savings_goal.target.invalid": "The target amount must be more than zero",
    "savings_goal.target.below_allocated": (
        "The target cannot be less than the extra money already allocated"
    ),
    "savings_goal.dates.invalid": "The target date must be after the start date",
    "savings_goal.not_found": "That savings goal no longer exists",
    "savings_goal.reference.ambiguous": (
        "That matches more than one savings goal; use its name or more of its handle"
    ),
    "scenario.drawdown.account": "Choose a non-cash asset account to withdraw from",
    "scenario.drawdown.into": "Choose a spendable cash account to pay the withdrawals into",
    "scenario.drawdown.method": "Give either a yearly amount or a yearly percentage, not both",
    "scenario.reimbursement.not_expected": (
        "Only a reimbursement still expected on a future date can be changed in a scenario"
    ),
    "scenario.reimbursement.amount": (
        "The amount expected back must be between zero and what is still owed"
    ),
    "scenario.reimbursement.date": "The expected date cannot be in the past",
    "scenario.drawdown.amount": "The yearly amount must be more than zero",
    "scenario.drawdown.rate": "The yearly percentage must be more than 0% and at most 100%",
    "scenario.drawdown.dates": "The end date cannot be before the start date",
    "scenario.drawdown.not_found": "That drawdown no longer exists",
    "scenario.event.not_found": "That scenario event no longer exists",
    "scenario.inherited.kind": "That is not a kind of item a scenario inherits",
    "scenario.inherited.not_found": (
        "The scenario does not inherit that item, or is not leaving it out"
    ),
    "savings_goal.purchase.incomplete": "Give both the purchase date and the account it buys into",
    "savings_goal.purchase.before_target": (
        "The purchase date must be on or after the goal's target date"
    ),
    "savings_goal.purchase.account": (
        "Buy into an expense or asset account other than the one holding the goal"
    ),
    "savings_goal.closed": "That savings goal is closed",
    "savings_goal.open": "That savings goal is not closed",
    "savings_goal.allocation.invalid": "The amount to allocate must be more than zero",
    "savings_goal.allocation.exceeds_target": (
        "Allocations cannot add up to more than the goal's target"
    ),
    "savings_goal.close.before_start": "A goal cannot close before it starts",
    "savings_goal.close.before_payment": "A payment matched to the goal is dated after that",
    "receivable.payer.required": "Enter who owes this reimbursement",
    "receivable.not_found": "That reimbursable expense no longer exists",
    "inference.confidence.invalid": "The confidence must be between 0 and 1",
    "receivable.costs.range.invalid": "The costs range must not end before it starts",
    "receivable.reference.ambiguous": (
        "That matches more than one reimbursable expense; use more of its handle"
    ),
    "receivable.expected_amount.negative": "The expected amount must not be negative",
    "receivable.transaction.not_found": "That transaction no longer exists",
    "receivable.split.not_found": "That split no longer exists",
    "receivable.split.not_expense": (
        "Choose a split posted to an expense account or to a Receivable account"
    ),
    "receivable.split.not_a_cost": "Choose a split that records money spent, not received",
    "receivable.split.not_a_credit": "Choose a split that records money credited back",
    "receivable.split.duplicate": "That split is already linked to this reimbursable expense",
    "receivable.split.other_account": (
        "That split is in another receivable account; a receivable is held in one account"
    ),
    "receivable.split.mixed_kinds": (
        "A reimbursable expense's costs are either expenses or charges recorded to its receivable "
        "account, not both; track the other kind as a receivable of its own"
    ),
    "receivable.expected_amount.below_direct_charge": (
        "A charge recorded to a receivable account is owed in full; write off the part "
        "the payer will not pay instead"
    ),
    "receivable.link.not_found": "That split is not linked to this reimbursable expense",
    "receivable.write_off.amount_not_positive": "The write-off amount must be positive",
    "receivable.write_off.account_required": (
        "Choose the expense account the written-off amount becomes: this reimbursable expense has "
        "no expense of its own"
    ),
    "receivable.write_off.account_not_expense": "Choose an expense account for the write-off",
    "receivable.split.owned_posting": (
        "That is BreadSched's own receivable reclassification; link the original "
        "transaction instead"
    ),
    "receivable.link.transaction.not_found": "A linked transaction no longer exists",
    "receivable.link.split.not_found": "A linked split no longer exists",
    "receivable.account.not_found": "That receivable account no longer exists",
    "receivable.account.not_receivable": "Choose a Receivable account to hold what is owed",
    "receivable.account.currency_mismatch": (
        "Choose a receivable account in the same currency as the linked expense"
    ),
    "receivable.currency.mixed": (
        "Linked expense and reimbursement splits must all be in one currency"
    ),
    "import.csv.account.invalid": "Choose a bank, cash, card, or other posting asset or liability",
    "import.csv.column.not_found": "A mapped column is not in the CSV file",
    "import.csv.amount.mapping": "Map either one amount column or debit and credit columns",
    "import.csv.split.mapping": (
        "Map either one category column or split columns, each with a category and an amount"
    ),
    "import.csv.date_format.ambiguous": (
        "Every date could be day-first or month-first; choose the date order"
    ),
    "import.csv.date_format.conflict": "The file mixes day-first and month-first dates",
    "import.csv.number_format.conflict": "The file mixes decimal-point and decimal-comma amounts",
    "import.csv.encoding.invalid": "The file cannot be read with the chosen encoding",
    "import.csv.delimiter.invalid": "Use a single-character delimiter",
    "import.csv.file.unreadable": "The file is not CSV text",
    "schedule.due.duplicate": "Decide each due occurrence only once",
    "schedule.next.none": (
        "This schedule has no occurrence to enter or skip (it is disabled, an "
        "estimate, or finished)"
    ),
    "schedule.next.decision": "Enter or skip the next occurrence",
    "schedule.advance_days.invalid": "Days to enter in advance must be from 0 to 999",
    "schedule.remind_days.invalid": "Days to remind in advance must be from 0 to 999",
    "schedule.due.not_found": "The schedule no longer exists",
    "schedule.due.not_pending": (
        "That occurrence is no longer due; it may already have been posted or skipped"
    ),
    "schedule.due.unbalanced": "A scheduled transaction does not balance",
    "schedule.due.price.invalid": "Give a share price or a number of shares above zero",
    "schedule.due.price.not_entered": "A share price was given for an occurrence not being entered",
    "schedule.due.price.leg": "A share price was given for a leg that does not buy or sell shares",
    "schedule.due.no_quote": (
        "A scheduled leg buys or sells shares that have no price on or before its date; "
        "enter a price or get online quotes, then enter it again"
    ),
    "import.dates.reversed": "The last date to import is before the first",
    "import.account.not_found": "An account chosen for the import no longer exists",
    "import.review.duplicate": "Decide each held GnuCash change only once",
    "import.review.not_pending": "That GnuCash change is no longer awaiting review",
    "import.review.missing": "The reconciled transaction no longer exists",
    "import.review.reconciliation_blocks": (
        "Reopen the completed statement before using the GnuCash version"
    ),
    "import.review.unbalanced": "The GnuCash version does not balance",
    "import.review.deletion_referenced": (
        "A reconciliation, FSA claim, or reimbursable expense still uses this transaction; "
        "remove that link before applying the GnuCash deletion"
    ),
    "review.transaction.not_found": "The transaction no longer exists",
    "review.transaction.not_unresolved": "The transaction is no longer awaiting review",
    "review.occurrence.not_found": "The planned occurrence no longer exists",
    "review.occurrence.resolved": "The planned occurrence is already resolved",
    "review.occurrence.not_skippable": "This planned occurrence cannot be skipped",
    "review.range.invalid": "The end date must be on or after the start date",
    "review.window.invalid": "The match window must not be negative",
    "review.claim.not_found": "The FSA claim no longer exists",
    "matching.transaction.not_found": "The transaction no longer exists",
    "matching.split.not_found": "That split is not in the transaction, or has no amount",
    "matching.occurrence.not_found": "The planned occurrence no longer exists",
    "matching.occurrence.closed": "The planned occurrence is closed; reopen it first",
    "matching.currency.mismatch": "The transaction and the planned item use different currencies",
    "matching.goal.not_spending": (
        "A savings goal is spent on an expense, an asset, or a loan, not by moving money "
        "between cash accounts or paying a card"
    ),
    "matching.amount.sign": "Match an amount of the split's own sign",
    "matching.amount.too_large": "A split cannot count for more than its amount",
    "claim.attachment.split.ineligible": "Choose one eligible transaction split",
    "claim.attachment.funding_year.required": ("Choose an FSA funding year for this reimbursement"),
    "claim.attachment.role.invalid": "Choose a valid FSA claim role",
    "scenario.not_found": "The scenario no longer exists",
    "scenario.name.required": "Give the scenario a name",
    "scenario.name.duplicate": "A scenario with that name already exists",
    "scenario.identity.changed": "The scenario identity changed while it was edited",
    "scenario.parent.requires_inheritance": "A parent requires inherited assumptions",
    "scenario.parent.not_found": "The parent scenario no longer exists",
    "scenario.parent.cycle": "A scenario cannot inherit from itself or its descendants",
    "scenario.children.exist": "Reparent child scenarios before deleting this scenario",
    "scenario.schedule.not_found": "The baseline schedule no longer exists",
    "plan.start.before_book_data": "The plan starts before the book's available history",
    "plan.end.before_start": "The plan end must not precede its start",
    "plan.period.too_many": "Grouping by weeks shows at most about three years, and by "
    "two weeks about six: choose a shorter range or a longer Group by",
    "plan.end.after_maximum": "The plan extends beyond the supported horizon",
    "plan.scenario.not_found": "The selected scenario no longer exists",
    "plan.comparison.not_found": "The comparison scenario no longer exists",
    "plan.comparison.same": "Choose two different scenarios to compare",
    "net_worth.range.invalid": "The net worth history must not end before it starts",
    "net_worth.range.future": "A net worth change cannot start after today",
    "net_worth.period.invalid": "Group net worth by week, two weeks, month, quarter, or year",
    "jars.range.invalid": "The jars must not end before they start",
    "activity.range.invalid": "The activity report must not end before it starts",
    "activity.period.invalid": "Group activity by week, two weeks, month, quarter, or year",
    "jars.period.invalid": "Group the jars by week, two weeks, month, quarter, or year",
    "schedule.name.required": "Give the scheduled transaction a name",
    "schedule.not_found": "The scheduled transaction no longer exists",
    "schedule.horizon.invalid": "The number of days ahead cannot be negative",
    "estimate.months.invalid": "Look back between 1 and 1,200 months",
    "estimate.active_months.invalid": "A category must be active in 1 to 1,200 months",
    "estimate.scenario.not_found": "The scenario no longer exists",
    "estimate.proposal.unavailable": "That historical estimate proposal is no longer available",
    "estimate.draft.invalid": "That historical estimate can no longer be saved as proposed",
    "transaction.reference.ambiguous": (
        "More than one transaction matches; use more characters of its id"
    ),
    "register.limit.invalid": "The number of register lines must not be negative",
    "register.rows.invalid": "Show at least one register line",
    "schedule.reference.ambiguous": ("More than one scheduled transaction matches; use its id"),
    "schedule.identity.changed": "The schedule identity changed while it was edited",
    "schedule.source.not_found": "The baseline schedule no longer exists",
    "schedule.account.not_found": "A scheduled account no longer exists",
    "schedule.accounts.same": "Choose two different accounts",
    "schedule.accounts.duplicate": "Each additional split needs a different account",
    "schedule.amount.non_positive": "The scheduled amount must be greater than zero",
    "schedule.category.classification_conflict": (
        "Choose a planning purpose or investment activity, not both"
    ),
    "schedule.category.role_required": (
        "Choose an income/expense account or an explicit planning role"
    ),
    "schedule.splits.too_few": "A schedule needs at least two splits",
    "schedule.recurrence.end_before_start": "The recurrence end precedes its start",
    "schedule.recurrence.count_invalid": "The recurrence count must be positive",
    "schedule.skipped.duplicate": "Skipped dates must be unique",
    "schedule.skipped.not_occurrence": "A skipped date is not a scheduled occurrence",
    "schedule.occurrence_conflict": (
        "An occurrence cannot be both skipped and given a one-time version"
    ),
    "schedule.versions.duplicate": "Two versions are for the same date or month",
    "schedule.versions.too_few": "A version needs at least two legs",
    "schedule.versions.before_start": "A version cannot start before the schedule does",
    "schedule.versions.not_occurrence": "A one-time version's date is not a scheduled occurrence",
    "schedule.price.account": (
        "A formula using price or shares needs exactly one leg in a retirement or "
        "investment account that holds a security"
    ),
    "schedule.versions.already_entered": (
        "A change dated on or before the last occurrence already entered would never "
        "take effect; date it on the next occurrence or later"
    ),
    "schedule.current.moved": (
        "The transaction this editor showed has changed since it opened; open the schedule again"
    ),
    "schedule.entered.unconfirmed": (
        "This changes the plan's figures for {count} occurrence(s) already entered "
        "({first} through {last}). The transactions entered for them stay as they are"
    ),
    "schedule.versions.unbalanced": "A version's legs do not balance",
    "schedule.versions.formula": "Check the formula in a version's leg",
    "schedule.read_only": "This imported schedule is read-only",
    "schedule.formula.ownership": "Only a schedule with formula legs is edited this way",
    "schedule.formula.variables.invalid": "Check the formula variables",
    "schedule.formula.invalid": "Check the schedule formulas",
    "schedule.formula.unbalanced": "The legs are out of balance by {amount} on {date}",
    "schedule.estimate.invalid": "The historical-estimate adjustment is invalid",
    "schedule.investment.invalid": "Check the scheduled investment classification",
    "schedule.scenario_reference.exists": (
        "Remove this schedule's scenario overrides before deleting it"
    ),
    "assumptions.rate.out_of_range": "Projection rates must be between -100% and 100%",
    "assumptions.shortfall.out_of_range": (
        "The minimum cash cannot be negative; tax on sales must be from 0% to under 100%, and "
        "the borrowing rate from 0% to 100%"
    ),
    "assumptions.account.not_found": "A projection-rate account no longer exists",
    "assumptions.account.unsupported": (
        "Account-specific projection rates require an investment or liability account"
    ),
    "assumptions.years.out_of_range": "Projection years must be between 1 and 100",
    "assumptions.scenario.not_found": "The scenario no longer exists",
    "assumptions.period.not_found": "The dated assumption period no longer exists",
    "setup.empty": "The setup proposes nothing to add",
    "setup.account.name": "Every proposed account needs a name at each level",
    "setup.account.duplicate": "The setup proposes the same account twice",
    "setup.account.kind_conflict": "The book already has {account}, with the type {kind}",
    "setup.account.opening_existing": (
        "An opening balance can be recorded only for an account the setup adds"
    ),
    "setup.account.opening_negative": "An opening balance is what it holds or owes, not less",
    "setup.account.opening_kind": (
        "Only an asset or a liability account can have an opening balance"
    ),
    "setup.account.parent_missing": "Add the account {account} belongs under first",
    "setup.account.unknown": "The setup names {account}, which neither it nor the book has",
    "setup.account.fsa_year": "An FSA election needs an FSA account and its plan year",
    "setup.currency.unknown": "The setup names a currency it cannot set up",
    "setup.setting.key": "The setup records a setting outside the household's own",
}


def service_error_message(error: ServiceError) -> str:
    """Translate a machine-readable service failure at the presentation boundary."""
    message = _translation.gettext(_SERVICE_MESSAGES.get(error.code, error.code))
    if error.details:
        message = message.format_map(dict(error.details))
    return message


def service_error_codes() -> frozenset[str]:
    """Return the stable codes with presentation-owned English messages."""
    return frozenset(_SERVICE_MESSAGES)


def service_error_templates() -> frozenset[str]:
    """Return the English gettext message identifiers for catalog validation."""
    return frozenset(_SERVICE_MESSAGES.values())


def configure_language(languages: list[str] | None = None) -> None:
    """Load the gettext catalog for presentation-owned service wording."""
    global _translation
    _translation = gettext.translation(
        "breadsched",
        localedir=_LOCALE_DIR,
        languages=languages,
        fallback=True,
    )
