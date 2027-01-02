# Browser guide

This part covers the loopback web interface. What each feature does, and the rules
behind it, is in the [overview](../USER_GUIDE.md). The same work can be done in the
[Desktop guide](desktop.md). The `breadsched` command, which starts this interface,
is described in the overview's [Command line](../USER_GUIDE.md#command-line) section.

## Start the web interface

```bash
breadsched web household.breadsched
```

Then open the address it prints in your browser. The server listens only on this
computer and serves only its packaged page, script, and stylesheet. Do not expose
the development web server on an untrusted network. The web interface does not need
GTK. To create a book first, use the [command line](../USER_GUIDE.md#create-check-and-recover-a-book).

## Find your way around

The navigation bar has **Dashboard** and **Reports**, and five menus that group the
other pages; choose one to open it, and choose a page in it:

- **Ledger**: **Accounts**, **Register**, **Find**, **Enter**, **Import**, and **Rules**.
- **Schedule**: **Scheduled**, **Payroll**, and **Review**.
- **Planning**: **Plan**, **Projection**, and **Savings Goals**.
- **Benefits**: **FSA Dashboard** and **Reimbursable Expenses**.
- **Book**: **Setup Guide** (start a book's accounts and plan from a few questions),
  **Account** (your sign-in and password), **Verify**, and **Guide**.

A menu's name shows the page you are on while it is one of its pages (for example
**Ledger: Register**); **Escape** or a click elsewhere closes it. **Guide** shows this guide: choose the overview or the desktop or browser
part, and a link to another part opens it there. **Read online** opens the part
shown on the BreadSched website, in a new tab, where the guide can be searched. **Help** on
**Scheduled**, **Payroll**, **Plan**, **Projection**, **Import**, **Rules**, **Reimbursable Expenses**, **Savings Goals**, and **Setup Guide**, and in the CSV statement, write-back,
reconciliation, due review, held GnuCash changes, Expense Explorer, and net worth
history sections, opens this guide at that section in a new browser tab, so the
form you were filling in stays as it was.

**Open in new tab** in Register and Projection opens that account's register, or
the scenario's projection, in another browser tab. Each browser tab keeps its own
account, scenario, and place, so you can look at two scenarios side by side while
the first tab carries on; this is the browser's counterpart of the desktop's
scenario tabs. Reloading a tab needs the address the server printed at start-up,
because the page removes its access token from the address bar.

On the Dashboard, the cash-flow chart sits under the summary figures; hover a point
for the day's amount, and open **Chart values** below it for the exact figures. See
[Dashboard and near-term cash](../USER_GUIDE.md#dashboard-and-near-term-cash).
**Configure Dashboard…** sets the horizons, sections, groups, and
columns (see [Configure the Dashboard](#configure-the-dashboard)), and **Arrange**
places and sizes the Dashboard's items (see
[Arrange the Dashboard](#arrange-the-dashboard)). Everything on the
Dashboard is a dashboard breadlet (see [Reports and breadlets](#reports-and-breadlets)),
each in its own tile on a grid four columns wide that has fewer columns in a
narrower window and one on a phone:
a bill's or income's name opens its schedule (or a card payment's register); a
missed-schedule row lists each missed date and amount under its range; the **Net
worth**, **Reimbursements due**, **FSA claims needing attention**, and **In goal jars**
figures open what they count; and a column heading sorts its table. When something
is due, **Review due transactions…** is above the bills (see
[Savings goals](../USER_GUIDE.md#savings-goals) for goal jars).

### Net worth history

**Net worth history** is a report: choose the Dashboard's **Net worth** figure, or
**Net Worth History** on **Reports**. **Group by**
switches between months, quarters, and years. Two charts show assets, debts, and
net worth, and net worth's composition by group, each with its exact values under
**Chart values**; expanding a period lists its group values. Choose a period's **Change** (or **Explain**) to list the
postings behind it; **Download CSV** saves them with their totals, and printing the
page includes them. See [Net worth history](../USER_GUIDE.md#net-worth-history).

## Set up a new book

Choose **Book → Setup Guide** to start a new book's accounts and plan from a few
questions. **Next** and **Back** move between its pages, and **Review** shows what
it would set up; if an answer cannot be used, the guide returns to its page and
says why.

The guide asks, a page at a time: where you live (and in the United States, your
state); your home (rent with its amount and due day, or a mortgage with its balance,
rate, years left, and escrow, or a home owned outright); how you get around (a
car, an electric car, public transport, a bicycle; a car loan; a transit pass);
who is in the household (adults, children, pets, and roughly what groceries cost a
month); work (up to two jobs, each with its gross and take-home pay per paycheck,
how often you are paid, the next payday, and what goes to retirement savings; a
health care FSA election; a business); and your bank accounts and credit cards,
separated by semicolons, each with today's balance after a colon if you know it
(`Checking: 2,400; Savings: 10,000`). A question that depends on an earlier answer
appears only once that answer asks for it.

The review shows every account it would add, with today's balances, and the
beginning plan: rent, paychecks with their withholding, loans, and the bills you
gave amounts for (groceries and a transit pass as estimates). A paycheck's
withholding is worked out from the difference between gross and take-home pay:
retirement savings and the FSA election, Social Security and Medicare in the United
States, and the rest as income tax. Nothing is guessed: a bill you gave no amount
for, a loan without its balance, rate, and years, or a paycheck without its pay
gets an account and a note under **Next steps**, not an amount. The book's currency
follows the country while the book has no transactions.

Nothing is written until you choose **Set up the book**, and then all of it is
written as one step, which **Undo** takes back. An account the book already has is
used as it is, so you can run the guide again on a book you have started; a bill,
loan, or paycheck for an account that was already there is not added twice. If the
book cannot take part of it (an account of another type with the same name, say),
nothing is written and the guide says why.

## Accounts

In **Accounts**, choose an account to change its settings: its type, a card's
payment terms, an FSA's funding years, emergency-fund inclusion, or an investment's
cost method. For a car or household goods, **Loss of value…** on an Asset account sets
the percent it loses a year and, if you know one, a value and the date it was worth
that; see
[Cars and household goods that lose value](../USER_GUIDE.md#cars-and-household-goods-that-lose-value). See [Accounts](../USER_GUIDE.md#accounts).

## Configure the Dashboard

On the **Dashboard**, **Configure Dashboard…** opens one dialog for everything the
Dashboard can be told. It is your own arrangement of the book; anyone else it is
shared with keeps theirs:

- **Horizons**: **Liquid for** so many days of bills, and how many months of
  outgoings the **Emergency fund covers**.
- **Sections**: The summary figures, the cash-flow chart, account groups, pending bills, expected income, pending reimbursables (off until you turn it on), FSA claims needing attention, and savings goals, then any other dashboard
  breadlets (see [Reports and breadlets](#reports-and-breadlets)).
- **Groups**: each group's name, kind, and accounts. A group lists only its own
  accounts, each with a **×** to remove it; type part of a name in **Add an
  account…**, choose it from the list, and choose **Add**. An account is in at most
  one group, so adding it to one takes it out of another, and the dialog says so.
- **Columns**: the columns each Dashboard table shows, and their order: tick a
  column to show it, and use **↑** and **↓** beside it to move it earlier or later,
  as each Scheduled list's **Columns** menu does. **Pending bills** and **Expected
  income** offer every column Scheduled's lists do, such as **Last paid** and
  **Paid from**, hidden until you tick them. These are kept in this browser, not in
  the book, and apply as soon as you tick a box or move a column.

**Save** stores the horizons, sections, and groups in the book and redraws the
Dashboard. Groups only arrange what the Dashboard shows; its totals cover the whole
book. See [Dashboard and near-term cash](../USER_GUIDE.md#dashboard-and-near-term-cash).

## Arrange the Dashboard

On the **Dashboard**, **Arrange** gives each item a title bar and outlines its tile:

- **Move** an item by dragging its title onto another item (before it on that item's
  left half, after it on its right half), or one place at a time with **◀** and
  **▶**.
- **Resize** it by dragging its bottom-right corner, a column or a row at a time, or
  by typing its width (1 to 4 columns) and height (1 to 8 rows).
- **Hide** it with **×**; **Add an item…** lists the hidden ones and puts the one
  you choose back, after the others.
- **Reset layout** puts every item back in its own place and size (hidden items stay
  hidden).

Items are packed from the top left, each in the first place it fits, and an item
with more than its tile holds scrolls inside it; a chart is drawn at its tile's
size. While arranging, rows and figures do not open what they name. **Done** saves
the arrangement with the rest of your Dashboard settings; **Cancel** puts it back as
it was. The desktop arranges the same Dashboard the same way, and printing the page
prints the items in the order arranged.

## Exchange rates and security prices

In **Accounts**, choose **Exchange rate…**, select the source and target currencies,
enter an as-of date and the target units per source unit, then save. The account
display refreshes its quote date and source or missing-quote warning. The control
accepts currencies already in the book; it does not create a new currency or alter
ledger transactions. The account data also include the signed number of days since
each quote (`quote_age_days`), with negative days identifying a future-dated quote.

**Security price…** in **Accounts** records a dated price for a security, the
price its holdings are valued at from that date.

**Holdings and cost basis…** in **Accounts** lists each holding's shares, cost,
market value, and unrealized gain; open a holding for its lots, sales, transfers,
share splits, and notes
(`/api/holdings`, share counts as exact decimal text). An Investment or Retirement
account's settings choose **Cost of shares sold** (first in, first out, or average
cost; `/api/account/cost-basis`). See
[Holdings and cost basis](../USER_GUIDE.md#holdings-and-cost-basis).

## Choose the lots a sale sells

In **Holdings and cost basis…**, open a holding and choose **Choose lots…** beside a
sale. Enter the shares to sell from each lot held before the sale and choose
**Save**; unassigned shares sell by the account's method, and **Use the account's
method** clears the choice (`/api/holdings/sale-lots`). **Realized gains…** lists
every sale with the lots it took and totals by year, filtered by year, and **Print**
prints just the report (`/api/realized-gains`). See
[Specific lots and realized gains](../USER_GUIDE.md#specific-lots-and-realized-gains).

## Tax year

In **Accounts**, choose **Tax year…** and pick a **Year**: realized gains short- and
long-term, the tax-relevant accounts and tags, and income by source
(`/api/tax-year`). **Tax-relevant accounts and tags…** checks the accounts and tags
the year totals (`/api/tax-marks`), and **Print** prints just the report. See
[Tax year](../USER_GUIDE.md#tax-year).

## Budget jars

In **Plan**, choose **Budget jars…** below the controls: all jars by period, then
each account with its charts (planned against actual, and jar levels against their
targets, each with its table; hover over a column for its amount), with **Each jar**
to open them one by one (`/api/budget-jars`).
Change **Group by** in the dialog; **Print** prints just the report. See
[Budget jars](../USER_GUIDE.md#budget-jars).

## Reports and breadlets

Reports, Dashboard items, importers and exporters are all *breadlets*: small
plug-ins that read the book through the same book server the desktop and command
line use. **Reports** lists every report breadlet: choose one, set its options (a
range of dates or months, how to group it, a year), and choose **Run**. Each chart has the table
of its exact values below it; hover over a slice or column for its amount. The
shipped reports are **Spending by category** (each top-level expense category as a
share of a ring), **Income and spending** (income beside spending for each period,
and what was left over), **Net worth over time**, **Budget jars**, **Tax year**,
and **Realized gains**. **Print** prints the report shown.

The **Dashboard** is made of dashboard breadlets: its own sections, then **Spending
this month** and **Income and spending** for the last six months, until you turn them
off under **Sections** in **Configure Dashboard…** or hide them in **Arrange**. An add-on that fails to load is named
above the report.

### Breadlets

**Breadlets**, at the foot of **Reports**, lists every breadlet with its kind and
where it came from, and the breadlet packages added on the computer that runs
BreadSched. The browser never adds or removes a package, because that would run its
code on that computer: add or remove one there, in the desktop's **Edit →
Preferences → Breadlets** or with `breadsched breadlets add`. See
[Add and remove breadlets](../USER_GUIDE.md#add-and-remove-breadlets).

## Online quotes

In **Accounts**, choose **Online quotes…**. Type each security's or currency's
**Quote source** (`tsp`, `alphavantage`, `currency`, or a Finance::Quote method
such as `usa`; the field suggests every source known here, and saving one that is
not known keeps it with a warning),
enter your Alpha Vantage API key if you use it, and choose **Get quotes**. The
dialog lists what was stored and what failed and why. The key is saved in your
settings and never shown again (`/api/quotes`, `/api/quotes/source`,
`/api/quotes/key`, `/api/quotes/update`). See
[Online quotes](../USER_GUIDE.md#online-quotes).

## Quick entry from a phone

**Quick entry** in the page's header (or the address ending in `/quick`) opens a small
page for entering one transaction, sized for a phone. Choose **Spent** or
**Received**, type the amount and description, and choose the account the money came
from (or went into) and its category; the date starts as today. Typing a description
or memo lists the earlier ones like it to tap. A description you have used before
fills in its category, and its amount if you have not typed one.
**Save** enters it and clears the form for the next one; the account is remembered on
that device, and **Saved here** lists what you entered. **Full view** opens the
complete interface. To use it from a phone or tablet away from this computer, reach
the book through the TLS reverse proxy described in
[Share a book with a running server](../USER_GUIDE.md#share-a-book-with-a-running-server);
add the page to the home screen to open it like an app, with BreadSched's icon.

A phone or tablet opening the page without the address BreadSched printed asks you to
**Sign in** with a user name and password (see
[Users and devices](../USER_GUIDE.md#users-and-devices)). The first time, or after
your password was reset, you choose your own password. The device then stays signed
in: its session lasts 30 days from when you last used it. What you may do depends on
the role the book's owner gave you; someone given only the entry role uses quick
entry and nothing else. **Account** (the last view) changes your password, signs out,
and turns on **two-step sign-in**: open the link on the phone with your authenticator
app (or type the secret into it), enter the code it shows, and keep the ten recovery
codes it then shows once. Signing in then asks for the app's newest code (or a
recovery code) after your password. When the server holds several books shared with you, the page
asks which to open, keeps that choice when it reloads, and **Other books** goes back
to the choice.

## Enter transactions in a register

The register has a blank row at the bottom for a new entry, **Split** for split
lines (while they do not balance, the empty last line shows the amount left, and
choosing its account takes it), and in-place editing of any row: click it (or choose
**Edit**), then **Enter** saves and **Escape** cancels. A new entry needs one split
in the register's account; to move an existing transaction to another account, such
as a purchase entered on the wrong card, change that split's account and save, and
the register says it moved out. From a transfer to an expense, **Tab** goes to the
money-out column (Withdrawal or Charge). **Up** and **Down** in a
field save the row you are leaving if you changed it and edit the one above or
below; below the last transaction is the blank row, and a row that cannot be saved
keeps you there with the reason. Typing not yet saved stays while you visit other
pages; closing or reloading the page with it asks first. **Blank** above the register, **Ctrl+End**, or
**Shift+Page Down** goes straight to the blank row, saving the row you leave if you
changed it. While you type an account path into an account
choice, the matching accounts are listed under it; click one to choose it. The
**R** column shows **n**, **c**, or **y**; click **n** or **c** to mark an entry
cleared or not cleared (see
[Reconcile a statement](../USER_GUIDE.md#reconcile-a-statement)). Typing a
description, or a split line's memo, lists the earlier entries like it under the
field, narrowing as you type; none is chosen until you pick, so what you typed stays:
**Down** and **Up** choose one, **Enter** or a click takes it, and **Escape** closes
the list. Leaving the description, or picking one, fills in the proposal from an
earlier matching transaction (see
[Transactions and registers](../USER_GUIDE.md#transactions-and-registers)). The
**Add transaction** form lists earlier descriptions and notes the same way. Choosing
another account, or editing another row, while something is typed asks before
discarding it. The date, amounts, account choices, and **Num** take the same
[typing shortcuts](../USER_GUIDE.md#typing-shortcuts-in-the-register) as the
desktop register; the date is a text field, so type it rather than picking it
from a calendar.

The register of an account that holds a security, such as a fund imported from
GnuCash, has **Shares** and **Price** columns before **Buy** and **Sell**, and
**Shares Held** instead of a balance; above the table, a line gives the shares you
hold and their value at the latest price, with its date and source, or says there
is no price yet. Type any two of shares, price, and amount and the third is filled
in when you leave the field, as in the
[desktop register](desktop.md#shares-in-an-investment-register); when all three are
already filled, changing one asks which of the other two to change, or **Cancel**
puts it back. A purchase or sale is not saved without its shares; an exchange for
another fund opens its splits at that fund's shares when you save, as on the desktop.
A cash register a
security has moved through shows **Shares** and **Price** for its security legs, and
a split line in a security takes them there; choosing a security for a split line
adds the columns.

**Jump** on a row opens the register of its other account, scrolled to and marking
the same transaction; a transaction with several other accounts offers **Jump to…**
to choose one.

**Filter this register**, above the table, keeps the rows whose date, number,
description, notes, tags, memos, accounts, or amounts contain what you type, as the
desktop register's filter does.

### Tags and linked documents

A register row shows its tags and how many documents it links, in red when one is
missing. Choose **Tags & documents…** on a row to change them. Type tags separated
by commas and choose **Save tags**. **Attach file** copies the chosen file into the
book's attachment folder and links it; **Link** links a web address or a file that
is already in the attachment folder. For safety, the browser cannot link a file
anywhere else; use **Attach file**, or the desktop, for those.
**Open** shows a PDF, image, or text file in a new tab and saves any other kind
(a web page or script attached here is never run, even at its own address),
**Relink…** asks where in the attachment folder a moved or missing file is now, and
**Remove**
unlinks a document without deleting the file. A document linked in GnuCash can only
be opened. A document kept outside the book's document folders opens only in a
browser on the book's own computer. See [Tags and linked documents](../USER_GUIDE.md#tags-and-linked-documents).

## Find and replace

**Find** searches every register with the same choices as the desktop; **Find…** in a
register's toolbar opens it on that account alone, with what its filter holds, and you
can choose more accounts, or none for all. The choices are text,
accounts (choose several with Ctrl or Shift; none searches all, with their
subaccounts), dates, an exact amount or a range (either direction), money in or
out, whether a split is reconciled, a tag, the sort, and **Subtotal by** account, month, year, tag, description, or
notes, with two **Then by** choices to nest groups inside it. Each group ends with
its subtotal and the last line is the total, per currency. Each transaction shows
all its legs, the ones found in **Amount** and the rest in **Other legs**. Choose a
leg's account, or double-click its row, to open that register on the transaction. **Print…** prints the result alone, as the Transaction detail
report.

Open **Replace** to change the description, notes, memo, tag, or account of what the
choices find. **List changes** shows each change before and after, and changes nothing;
uncheck any you do not want, then **Replace checked** makes the rest together. One that
cannot be made says why. See
[Find and replace](../USER_GUIDE.md#find-and-replace).

## Reconcile a statement

A fund held in shares reconciles its shares (and an account in another currency
that currency): **Ending balance** names the fund's symbol, entries and totals are
in its own places, and there are no charge or credit lines to add.

Choose **Reconcile…** in the register, enter the statement date (a month after the
last statement is proposed) and ending balance, check entries until the difference
is zero, and finish. Before starting, **Add a charge or credit from the statement**
lists the lines added to recent statements, ready for an amount, and one more to
type into. **+** adds a line and **−** removes the one you last clicked or typed in
(outlined). Removing a line, whether offered or one you added an entry on, stops
its account being offered on the next statement.
Each line is dated on the statement until you give it a date of its own;
one dated within the statement starts checked. **Start reconciliation** with an
amount typed on a line but not added asks first: **OK** starts without it, **Cancel**
goes back to add it. Starting a statement already reconciled points at its **Reopen** button.
Saving a change to a reconciled split in the register asks first. The totals show the checked
Funds In and Funds Out separately, and entries dated after the statement are listed,
shaded and marked *after statement*, in case a date is wrong; they are never checked
for you. Each entry shows its **Num** (a check number, say), sometimes all a
statement lists. Choose the **✓**, **Date**, **Num**, **Description**, or **Amount** heading to order
the entries by it (checked first, or by size for Amount), and the same heading again
to reverse it; the checks are saved first, and later entries stay at the end.
**Edit** on a row saves the checks and opens that transaction for editing
in the register; **Back to reconciliation** above the register returns to the
statement. If a deposit in that account
looks like money back on a [reimbursable expense](#reimbursable-expenses), the page
says how many such credits are waiting.

**Finish** on a credit card statement that still owes something asks **Pay the
statement?**: the payment's date (today), amount (what the statement still owes),
**Paid from** account, and description, all to change, then **Pay**. A payment for
less than the statement first asks for the statement's **Minimum payment**. The page
then says whether the payment due is settled and how much of the statement remains;
**Close** leaves it unpaid. **Finish** could not be pressed before this release, even
on a balanced statement; it can now. See
[Credit-card payments](../USER_GUIDE.md#credit-card-payments).

## Scheduled activity

**Scheduled** lists each definition with how often it recurs and the amount of its
next occurrence, with any change in force by then. Its three lists (**Upcoming**,
**Commitments and account payments**, **Estimates**) show the columns the desktop's
do at first; each list's **Columns** menu shows, hides, and orders the rest, the
same as Pending bills offers (**Due in**, **Monthly**, **In the jar**, **Annual**,
**Last paid**, **Paid from**, and more; see
[Columns of a list of schedules](../USER_GUIDE.md#columns-of-a-list-of-schedules)),
kept in this browser. In **Scheduled**, enter a name, category, funding account, amount, and recurrence to
create a fixed schedule. **Repeats** is **Every** a number and a unit (days, weeks,
months, months on the same weekday or last weekday, or years), or twice a month or
once; the first due date sets the day, and an amount may be a calculation such as
`76.84*1.06`. The editor shows those fields first; **Splits and memos**, **Future
changes** (versions and skipped occurrences, counted in its heading),
and **Advanced** (projection growth, planning purposes, weekend rule, posting, and
enter and remind days) open when you choose them, and Future changes opens by itself
when a schedule has some. **Investment activity** appears under Advanced only for an
investment or retirement account. The scenario event editor folds the same way.
In Future changes each version of the schedule is a box of legs, each an account,
a memo, and an amount in **Increase** or **Decrease**, as a register's splits are;
an amount may be a formula such as `base * 1.2` (see
[Versions of a scheduled transaction](../USER_GUIDE.md#versions-of-a-scheduled-transaction)).
**Add leg** and **Remove leg** change its legs and **Remove version** removes it. To
add a version, choose **From a date on**, **On one date only**, or **Every year in a
month**, its date or month, and **Add version**: it starts as the schedule then is, a
month's as every leg `base * 1.0`. Each version has its own date (or month) control,
which moves it. A saved schedule's form shows its current transaction (a note says
from when), Future changes holds only the changes to come, and a closed **Earlier
changes** section holds those already entered, with the schedule's original legs
("Original, in force until ...") once a version replaced them (see
[Versions of a scheduled transaction](../USER_GUIDE.md#versions-of-a-scheduled-transaction)).
A new amount in the form starts at the next occurrence when the transaction was
already in force for one entered. A save that changes an occurrence already entered
(a version dated then, or an earlier change edited, moved, or removed) asks first,
since it changes the plan's figures for those dates and not the transactions entered.
A schedule with
formula legs (a loan payment) opens with **Edit…** too: its **Splits** are the same
grid of legs, each formula in an amount column and the rest fixed amounts, such as
escrow, with **Add leg** and **Remove leg**, beside its variables and the same versions
editor. **Save** refuses legs that do not balance on the next occurrence and says by
how much (see
[A schedule with formula legs](../USER_GUIDE.md#a-schedule-with-formula-legs)).
**Enter**'s two-split form offers investment activity only when one of its accounts
is an investment or retirement account. Review the
result before relying on a projection. Scenario-only estimates and scenario changes
to baseline schedules are made in the same view. A register row's **Make
scheduled…** starts a new schedule from that transaction, with its splits, monthly
from a month later. Choosing another frequency moves **First due** to one repeat after
the transaction, until you type a date of your own.

### Paychecks and pay changes

**Payroll** lists each schedule that reads as a paycheck as of a date, with gross,
withheld, net, and take-home share; choose one to see its lines. Below it, **Pay
change** takes a date and new gross, and for each line **Keep**, **Scale with gross**,
or **Set to** an amount: **Preview** shows the result without saving and **Save pay
change** saves it. **Payroll templates** lists, edits, and deletes templates, fills
one from the selected paycheck, and creates a new paycheck from one. See
[Paychecks and pay changes](../USER_GUIDE.md#paychecks-and-pay-changes).

### Loans

**Scheduled** sets up a loan from its amount borrowed, rate, term, and first
payment, with the loan, interest, and paying accounts, previewing the payments
before saving them. See [Create a loan](../USER_GUIDE.md#create-a-loan).

### Review due transactions

**Review due transactions…** is in Scheduled and, when something is due, on
Dashboard. Choose each date's action, or one for all of a schedule's dates, then
**Apply**. See
[Review due and missed transactions](../USER_GUIDE.md#review-due-and-missed-transactions).

When a date to post, or **Enter next**, buys or sells shares, the server first
fetches any online quotes it needs. A **Share prices** dialog then shows each
fund's share price and shares; type either one where it is missing or different,
then choose **Enter**. The browser asks `/api/due-review/quotes` and sends what you
typed as `prices`. See
[Schedules that buy or sell shares](../USER_GUIDE.md#schedules-that-buy-or-sell-shares).

### Enter or skip the next occurrence

In Scheduled, a schedule that can still post shows **Enter next (date)** and **Skip
next**; Skip next asks first. The editor's **Enter in advance (days)** and **Remind
in advance (days)** set how long before its date an occurrence joins the review,
where it is marked *in advance* or *reminder*. Its **Tags & notes** fold sets the
number, tags, and notes every transaction it posts carries, and lists the documents
linked to it; link a schedule's documents in the desktop's
[schedule editor](desktop.md#scheduled-activity). See
[Review due and missed transactions](../USER_GUIDE.md#review-due-and-missed-transactions).

## Review

**Review** lists actual transactions waiting for a decision, grouped under a heading
for each category, each with what it was
for, where the money came from, and its notes; the one chosen shows its legs with
their memos. Each planned item it offers, ranked by category first, shows **Close
match** or **Possible match**, the reasons beneath it, and how much of an estimate
remains. **Match by split…** there, **Match to plan…** on a register row, and
**Match…** on a schedule or beside a scheduled item in a Plan value's detail open the
[Match to Plan](../USER_GUIDE.md#actuals-and-planned-occurrences) windows; the Plan's
**Resolve actuals (N)…** counts what still needs matching. The buttons explain
themselves on hover, and **What each action does** lists them all.
When nothing is offered, the page says why.

## Plan and projection

A chart of the cash through the plan sits above the tables, which open at the period
that holds today.

Set the Plan controls and apply them; they are yours, shared with the desktop
application on the computer that serves the book, while anyone else the book is shared
with keeps their own.
The Plan response carries a `currency` object with the conversion evidence shown in
the foreign-currency note. The summary cards give planned change, actual, and
variance through the as-of date; **Show** chooses Plan, Period actual, Period
variance, or Expected for the table (see
[How the Plan spreads estimates](../USER_GUIDE.md#how-the-plan-spreads-estimates)).
Value details follow the chosen scenario; a cash bridge value opens one too
(`GET /api/plan/detail?bridge_kind=transfers&start=…&end=…`, with no `account`; `period`
names the grouping, so that the detail shows the same share of an estimate as its cell),
and each transfer in it names the account its cash moved to. A card, period, or cell that leaves out an
amount without a quote carries a **Partial** label; expand the label under the
cards to see each excluded amount and the rate or price to add. Projection, the
Dashboard, net worth history, and Expense Explorer use the same labels, and the
Projection chart shades partial months (see [Complete, partial, and unavailable values](../USER_GUIDE.md#complete-partial-and-unavailable-values)). Each resource carries a
`completeness` object for the value it describes.

At the top of **Projection** are the annual assumptions and, below them,
[When cash runs short](../USER_GUIDE.md#when-cash-runs-short). Change as many as you
like, then choose **Apply** to calculate them together; nothing changes until then, and
nothing is kept until **Save Base assumptions** or **Save scenario changes**.

**New scenario…** in Plan or Projection makes the first scenario; the **Scenario** and
**Compare with** choices appear once one is saved. The button is then **Manage
scenarios…**, and opens the scenario list, which shows each effective assumption and its source, along with
the saved dated periods and eligible account-specific rate choices. In
**Projection**, open a month to inspect its cash movement, holdings and liabilities
(a security holding's **Shares (modeled price)** gives its shares at the modeled
price and the shares bought or sold), dated events, and assumption sources; **How this month reconciles** shows its Cash,
Investments, Debts, and Net worth bridges, and **How the projection reconciles**
under the chart shows them across the whole projection (see
[How a projection reconciles](../USER_GUIDE.md#how-a-projection-reconciles)). **Open in new tab** keeps the chosen
scenario's projection in another browser tab. **Cash runway** under the chart gives
the [cash runway](../USER_GUIDE.md#cash-runway), and a comparison says which
scenario's cash lasts longer.

Under **Retirement drawdowns** on the same page, **Add drawdown…** sets up a saved
scenario's [retirement drawdown](../USER_GUIDE.md#retirement-drawdown): the account to
withdraw from, the cash account to pay into, the start date, an optional end date, and
either a fixed yearly amount (optionally rising with expense inflation) or a yearly
share of the balance in percent. **Edit** and **Remove** change or delete a drawdown;
a refused entry explains why and changes nothing.

A child scenario's dated assumptions, drawdowns, and scenario events include its
parent's, with **Source** naming the scenario each comes from. Editing an inherited
item makes the child's own copy; deleting or removing one, or **Leave out** on an
inherited scenario event, leaves it out of the child only. **Edit** on a scenario
estimate opens it in the event form, and **Remove** takes an estimate or a change to
a baseline schedule out of the scenario. **Left out of this
scenario** lists those items (and left-out goal and reimbursement changes), each
with **Inherit again**.

### Expense Explorer

Choose **Expense Explorer** in **Reports**, set the first and last month (**From** and
**Through**) and **Group by**, and choose **Run**. **Expense Explorer…** on the Plan page
opens it with the applied Plan's range and scenario instead. Choose a period in any **Spending over time** or **Income
over time** chart (click it, or Tab to it and press Enter) or in its table to make
it the comparison period (the **Income detail** list below the income charts shows
that period's dated income), use **Sort by** to order the category rows, and choose
a **Category trend**. Each chart's exact values are under its **Chart values**
toggle. The page also shows the selected category's Plan, Period actual, and Period variance beneath the
merchant table. **Carry prior periods** turns rollover on. See
[Expense Explorer](../USER_GUIDE.md#expense-explorer).

## Savings goals

**Savings Goals** lists each goal's account, target date, target, what is in the jar, what
has been spent, what is still to save, and its status. Fill in the form below the list,
with what the money is **For** if you know, and choose **Add goal**;
**Edit** loads a goal into the form for **Save changes**. Enter an amount beside a
goal and choose **Add to jar** to set extra money aside today. **Payments…** opens **Match
to Plan** on the payments that spent the goal's money, or could have: check each one
that did. You can also match a payment from its own register row, or in Review, where
goals are listed after the planned items
([Spending a goal](../USER_GUIDE.md#spending-a-goal)). **Close** releases what is left in
the jar; when a payment uses up the target, the page offers to close it. **Reopen**
undoes that, and **Delete** removes the goal and leaves its payments to match again. **Show closed
goals** includes closed goals. The Dashboard lists each open goal under **Savings
goals**; choose a goal's name to open **Savings Goals**. After **Edit**, the form below the
goal form changes that goal in one scenario: choose the scenario, enter a different
target amount or target date or check **Leave out**, and choose **Apply to
scenario** (with nothing entered, the scenario follows the goal unchanged). **Buy
on** and **Buy into** model the purchase in that scenario.
**Scenario changes** lists every change. **Projection** shows a **Savings goals**
section, and **Plan** lists goals reaching their target in its range. See
[Savings goals](../USER_GUIDE.md#savings-goals).

## Reimbursable expenses

Choose **Reimbursable…** on a register row to track that expense as reimbursable,
or from a charge recorded straight to a Receivable account (then **Held in** starts
at that account), or open **Reimbursable Expenses** to list, open, link, dispute, and
write off reimbursable expenses. A write-off's **Write off into** chooses the expense it
becomes; a charge recorded to a Receivable account must name one. See [Two ways to
record a reimbursable cost](../USER_GUIDE.md#two-ways-to-record-a-reimbursable-cost).
**Held in** chooses the receivable account (the default is one per currency). It
lists only accounts whose type is **Receivable**; the note under it names any account
that looks like a receivable account but is not offered (an **Asset** account named for
receivables, or a placeholder). To use such an account, change its type to
**Receivable** when editing the account.
**Proposed reimbursements** lists credits that clearly belong to one open
reimbursable expense, checked, including a credit to the receivable account itself such as a
paycheck line; choose **Accept selected** to link them. A warning appears when
a linked expense is also on an FSA claim, and the open reimbursable expense shows what is
owed and the account holding it.

**Plan** lists each expense category a reimbursable expense changed under **Reimbursable
expenses: gross and net cost**, and a Plan cell's detail shows its gross cost and
what was reimbursed or expected back below the Plan, Actual, and Variance cards.

**FSA Dashboard** first lists **Proposed claim links**, FSA statement lines near one
of their FSA account's funding years that clearly belong on one claim, each checked; **Link selected** links them. Import and
reconciliation say when proposals are waiting.

**FSA Dashboard** lists **FSA claims**: every claim of a benefit year that can still
be claimed, settled or not, and any older claim still open, with a **Needs
attention** column, under a line counting the claims that need it; the Dashboard
shows the count as a tile. A payment made with the FSA card and linked as a claim's
healthcare payment links its FSA side too, so the claim counts as reimbursed by it.
**Claims report** totals every claim, grouped by the **Group by** choice: status,
FSA account, funding year, or provider.

Below the benefit years, **Used but not on a claim** lists the FSA money a year counts
as used that is on no claim, and the year's **Not on a claim** column totals it. **Open**
shows the transaction in the FSA's register.

The FSA funding-year editor in Accounts takes each year's carryover limit and
grace-period end, either or both, and **Dependent care FSA** marks a dependent care
plan, and the FSA Dashboard shows what each year carried in and carried
over, and under **How used** what was paid from the FSA card, reimbursed to your
bank, and refunded to the card.

When entering a transaction or resolving it in Review, the **FSA claim** role list
includes **Paid from the FSA card** and **Refunded to the FSA card**, which record
both sides of a card payment or refund on the claim at once.

In the FSA claim editor, a changed EOB is kept in the claim's history with the
**EOB change note**, and each allocation links money paid back into the FSA under
**Repaid to the FSA**. Each claim in the list has **Close claim** or **Reopen**,
with the reason typed beside it, and lists its history.

When the FSA pays what the insurer does not, open the FSA claim editor, choose the
reimbursable expense under **Payer covers part**, and save the claim. The claim list and the
reimbursable expense then show what the payer, the FSA, and you each pay, and **Needs
review** when that comes to more than was paid. See
[Reimbursable expenses](../USER_GUIDE.md#reimbursable-expenses).

To plan for the payer paying less, nothing, or later in one saved scenario, open the
reimbursable expense and use the **In scenario** row: choose the scenario, enter the amount
expected back (0 for nothing) and the date, and choose **Apply to scenario**. Leave
both empty to expect what the reimbursable expense says again. The line below lists every
scenario's change, and that scenario's Projection shows the gross and net cost (see
[Reimbursable expenses](../USER_GUIDE.md#reimbursable-expenses)).

## FSA claims

On the **FSA Dashboard**, the claims editor keeps each claim's service date,
provider, EOB amount, linked payments and refunds, and funding-year allocations,
and closes, reopens, or deletes a claim (deleting asks first). Below each list of
transactions, the ones the claim links are listed with **Open**, which closes the
editor and shows that transaction in its account's register; with changes to the
claim not yet saved, it asks first.

Choose **FSA claim…** on a register row to start a claim for that transaction: the
claims editor opens on a new claim with the service date, provider, healthcare
payment, and an allocation to the FSA account and funding year worked out from the
transaction's accounts, and the message line says how each was chosen or what is
left to choose. Nothing is saved until **Save claim**. A transaction already on a
claim opens that claim; one that cannot start a claim says why. See
[FSA and benefit accounts](../USER_GUIDE.md#fsa-and-benefit-accounts).

## Import files

In **Import**, select a QIF, OFX/QFX, or GnuCash file from the browser (up to
32 MiB), or enter a path visible to the BreadSched server. Only the page that
`breadsched web` opens on the server's own computer may enter a path; a page reached
from another device, or through a proxy, selects the file instead. Uploaded files are
retained beside the native book in a `<book>.uploads` directory; keep that directory
with the book if you want to repeat an import from its remembered path. Uploading
the same filename again refreshes the same source identity; different filenames are
separate sources. Import options and warning details are shared with the path-based
workflow. **Include possible duplicates** also imports QIF and OFX rows otherwise held back
as possible duplicates.

**Start at the last import** is ticked to begin at the day the file was last
imported; untick it to compare every date, or give **From** and **Through** dates.
**Only these accounts** takes transactions in the accounts you select (hold Ctrl or
Cmd for several). The browser sends these as `since` (`last`, `all`, or a date),
`until`, and `accounts`. See
[Import a date range or chosen accounts](../USER_GUIDE.md#import-a-date-range-or-chosen-accounts).

### Import a CSV statement

In **Import**, use the **CSV statement** section. Choose the file from the browser
(it is kept beside the book in `<book>.uploads`) or enter a path, then choose **Read
columns**. BreadSched shows the detected encoding and delimiter with the first rows
and suggests columns from their headers; check each suggestion. Choose the account
and any date order, decimal, or sign options, then **Preview** to see every row's
status. **Link possible transfers** joins each possible-transfer pair. **Add split
columns** adds a category and an amount column for one split of each row; add one
pair per split and leave **Category column** at (none). The preview's Category
column lists each row's splits. **Import**
writes the previewed rows as one undo step, and the preview refreshes to show them
as already imported. See
[Import a CSV statement](../USER_GUIDE.md#import-a-csv-statement).

### Review held GnuCash changes

The review is offered after an import, when the page loads, and from **Review held
GnuCash changes…** on the Import page. Choose each row's decision, then **Apply**.
A GnuCash deletion of a reconciled transaction is listed too, with **Keep the
transaction** or **Delete it here too**.

### Write changes back to GnuCash

Close the book in GnuCash, then open **Import** and use **Write changes to
GnuCash**. Tick the transactions to write and choose **Write selected**. **Backups
to keep** sets how many backups are kept. See
[Write changes back to a GnuCash book](../USER_GUIDE.md#write-changes-back-to-a-gnucash-book).

### Move to GnuCash

Open **Import**, and in **Move to GnuCash** choose **Save as a new GnuCash book…**.
Your browser saves the new GnuCash book, and the panel says what it holds and lists
what GnuCash had no place for. Only the book's owner may do this, and the book is
not changed. See [Move to GnuCash](../USER_GUIDE.md#move-to-gnucash).

## Categorization rules

Open **Rules**. Enter an example description under **Matching description**,
choose the category, and choose **Add rule**. **Up** and **Down** change a rule's
priority and **Delete** removes it. The **Proposals** list shows each
transaction's proposed category, the deciding rule, and any later rule that would
have chosen differently; every proposal starts checked. Clear any you do not want
and choose **Accept selected**.

## Print

**Print** prints the current view with navigation and actions removed. On Reports
it prints the report shown, such as the Expense Explorer with its selected comparison and
detail.

## Preferences

The browser interface has no preferences window: each setting the desktop's **Edit
→ Preferences…** keeps has its own place here. The book is the one named when the
server starts (`breadsched web household.breadsched`). The Alpha Vantage API key is
entered in [Online quotes](#online-quotes) and stored in the same settings file the
desktop uses. Dashboard groups are arranged in [Configure the Dashboard](#configure-the-dashboard). The
desktop's Double Line and row shading settings apply to desktop registers only.

## Protect and recover a book

**Verify** checks the open book, like `breadsched verify`, and lists any problems
found. Back up and restore from the desktop window or the command line. See
[Protect and recover a book](../USER_GUIDE.md#protect-and-recover-a-book).

## Troubleshooting

- If the web interface reports an internal error, include its correlation ID in
  the report; the server returns that ID even when diagnostic output is unavailable.
- **Verify** checks the open book, like `breadsched verify`, and lists any problems
  found; **Verify again** reruns the check.
