# BreadSched User Guide

BreadSched is a household-finance application for keeping an exact double-entry
ledger, planning cash flow from dated financial events, and comparing alternate
multi-year projections. The installed copy of this guide is release-specific;
consult the guide packaged with the BreadSched version you are running.

BreadSched is under active development. Keep independent backups of any financial
book and review imported or inferred data before relying on it.

## How this guide is organized

This overview explains what BreadSched does and the rules it follows, whichever
interface you use. Three companion parts give the steps for each interface:

- [Desktop guide](guide/desktop.md): the GTK desktop application, its menus,
  toolbar, dialogs, and keyboard entry.
- [Browser guide](guide/web.md): the loopback web interface and its pages.

The `breadsched` command, which starts both and does the work that has no window,
is covered in this overview under [Command line](#command-line).

Every interface can show all three parts: **Help → User Guide** (`F1`) in the
desktop application, the **Guide** page in the browser, and `breadsched guide`
(`overview`, `desktop`, or `web`) on the command line. Windows and pages for
longer workflows, such as imports, reconciliation, schedules, paychecks, rules,
reimbursables, and goals, also have a **Help** button that opens their
section of the desktop or browser part. The interfaces share one book and one set
of rules, so you can move between them freely.

The guide shown inside BreadSched is the one packaged with your installed version and
needs no internet connection. The same guide is also on the website, at
<https://hdholm.github.io/BreadSched/guide/overview.html>, where it can be searched;
it follows the newest version, so it may describe features yours does not have yet.
Open it with **Help → User Guide Online** in the desktop application, or with
**Read online** in the desktop guide or on the browser's **Guide** page.

To report a problem or ask for a change, open a
[bug report](https://github.com/hdholm/BreadSched/issues/new?template=bug_report.yml)
or a [feature request](https://github.com/hdholm/BreadSched/issues/new?template=feature_request.yml)
on GitHub (in the desktop application, **Help → Report a Problem…** fills in the
version for you). These reports are the only thing that reaches BreadSched's developers;
the [privacy policy](https://hdholm.github.io/BreadSched/privacy.html) says what is in them, and what else uses the
internet when you ask for it. Describe the problem with neutral names and amounts; never attach
a real book, statement, or screenshot of real accounts.

## Getting started

### Install and download

The website, <https://hdholm.github.io/BreadSched/>, links each release's downloads
and has a plain-language introduction to household money for anyone new to it.

From a BreadSched source checkout, install the application and its development
dependencies with:

```bash
pip install -e ".[gui,dev]"
```

The desktop application also requires a GTK 4 runtime and PyGObject supplied by
your operating system; see [Start the desktop application](guide/desktop.md#start-the-desktop-application).
The command line and the browser interface work without GTK.

When downloading a packaged release, choose the newest GitHub release marked
**Latest**, read its notes, and [check the file](#check-a-download) before
installing it.
Release artifacts are built from the tested main commit with read-only repository
access, then published after their names and checksums are verified. The loopback
web interface serves only its packaged page, script, and stylesheet.
On Linux, each release also attaches a Flatpak bundle,
`BreadSched-<version>.flatpak`, and packages for Debian and Ubuntu (`.deb`) and Fedora
(`.rpm`). The packages use your system's Python and GTK and can use an installed
Finance::Quote for [online quotes](#online-quotes); the Flatpak cannot. See
[Install on Linux](guide/desktop.md#install-on-linux).

For Windows, each release attaches an installer that carries its own Python and GTK
runtime. See [Install on Windows](guide/desktop.md#install-on-windows).

### Check a download

BreadSched's downloads are not code-signed, so check a file yourself before you install
it. Each release lists every file's SHA-256 checksum, a fingerprint of its contents, in
`SHA256SUMS`:

1. Download the file and `SHA256SUMS` from the same release on
   [BreadSched's releases page](https://github.com/hdholm/BreadSched/releases), not from
   another site.
2. In the folder that holds both, run the command for your system, below.
3. On Windows and macOS, compare the result with your file's line in `SHA256SUMS`
   (capital and small letters are the same). On Linux the command compares them, and
   prints `OK` beside each good file.
4. If they differ, do not install the file: delete it and download it again.

Windows, in PowerShell:

```powershell
Get-FileHash BreadSched-<version>-setup.exe
```

Linux:

```sh
sha256sum --check --ignore-missing SHA256SUMS
```

macOS:

```sh
shasum -a 256 breadsched-<version>-py3-none-any.whl
```

A matching checksum shows that the file is the one the release published, whole and
unchanged. Windows may still warn that the installer's publisher is unknown, because
only a signature removes that: once the checksum matches, choose **More info**, then
**Run anyway**.

### Create or import your first book

The quickest start is the **setup guide**: it asks about your home, your work, how
you get around, your household, and your banks and cards, then shows the accounts
and beginning plan it would add before anything is written
([desktop](guide/desktop.md#set-up-a-new-book),
[browser](guide/web.md#set-up-a-new-book)). It starts the steps below for you, and
you can run it again on a book you have started without adding anything twice.

To set a new household book up by hand:

1. Create the book ([desktop](guide/desktop.md#start-the-desktop-application),
   [command line](#create-check-and-recover-a-book)).
2. Create the accounts that hold money, obligations, income, and expenses.
3. Record opening balances as balanced transactions. Equity is normally the other
   side of an opening-balance transaction.
4. Add known recurring commitments in Scheduled.
5. Add planning estimates for recurring activity that is not a commitment.
6. Review the Plan and Dashboard before building longer Projection scenarios.

To begin from GnuCash, import the GnuCash book into a new BreadSched book. Keep the
GnuCash source file in place while the import runs. BreadSched reads it without
modifying it and stores imported source identifiers so later imports can update the
same records. See [Import and GnuCash interoperability](#import-and-gnucash-interoperability).

### Synthetic sample book

BreadSched can create a separate learning book
([command line](#create-check-and-recover-a-book)). Every account, transaction,
amount, and name in it is invented, and it is never added to an open household
book. The prior month has opening balances and dated wages, rent, groceries, and
utilities. Each then recurs monthly from its next date on or after the day the
sample is made, the groceries as a Plan estimate, so the Dashboard always shows the
coming pay and bills. Dashboard Cash and Card debt groups and a two-year Base
scenario starting the following month are included. Open it in the desktop
application or the browser, inspect Dashboard, then select the following month in
Plan. The sample is for exploration,
not financial advice or a template whose amounts should be copied into a real book.

### Walkthrough: set up a household

This walkthrough builds a working household book from nothing. In the desktop
application or the browser, use the screens linked from each step. Use your own names and amounts; the walkthrough's are
invented.

1. **Create the book.** A new book starts with Assets, Liabilities, Equity,
   Income, and Expenses. The setup guide
   ([desktop](guide/desktop.md#set-up-a-new-book),
   [browser](guide/web.md#set-up-a-new-book)) can do steps 2 to 4 from your answers;
   the steps say what it sets up.
2. **Add accounts with opening balances**
   ([Organize and edit accounts](#organize-and-edit-accounts)): a checking and a
   savings account, a retirement account, and a credit card, each with its balance
   on one opening date. Equity takes the other side, so net worth is right from the
   first day. Give the card its usual payment, payment day, and paying account so
   the Dashboard counts the payment as a bill
   ([Credit-card payments](#credit-card-payments)).
3. **Add income and expense categories**, such as Salary, Housing, Groceries, and
   Utilities.
4. **Describe the money that comes and goes**
   ([Scheduled activity](#scheduled-activity),
   [Commitments and estimates](#commitments-and-estimates)). Pay and rent are
   usually scheduled transactions; spending that varies, such as groceries, is a
   Plan estimate. Add a loan with [Create a loan](#create-a-loan) so each payment
   splits principal and interest, and schedule regular transfers into savings or
   retirement.
5. **Add a savings goal** ([Savings goals](#savings-goals)) for something you are
   saving toward.
6. **Check the near term.** The Dashboard
   ([Dashboard and near-term cash](#dashboard-and-near-term-cash)) shows what is
   liquid, what is needed in the next 30 days, and what goals set aside; the
   [Plan](#plan) shows each month's planned income and spending.
7. **Save a Base scenario and project it** ([Projection and scenarios](#projection-and-scenarios))
   to see cash and net worth year by year, and whether each goal is covered.

From then on, record what actually happens (enter, import, or review transactions)
and the Plan compares it with what was expected.

### Walkthrough: compare scenarios

Scenarios answer "what if" without changing the book:

1. Save a new scenario under Base, changing only what differs: here lower
   investment returns and higher inflation
   ([desktop](guide/desktop.md#plan-and-projection),
   [browser](guide/web.md#plan-and-projection)).
2. Change a savings goal in that scenario only, such as a later target date
   ([Savings goals](#savings-goals)); Base keeps the original.
3. Project the new scenario, then compare it with Base year by year. The
   comparison lists each year's net worth in both and the difference.

A child scenario inherits everything from its parent, so later changes to Base
carry into it unless it overrides them.

### Share a book with your household

One book can be used from several places at once. While `breadsched serve` holds it
(or the desktop shares the book it has open, **Preferences → Sharing**), the desktop
application, commands, and browsers on this computer all use it through that server,
and each sees the others' changes as they are saved. To reach it from a phone or
tablet, put a TLS reverse proxy in front of the server; the phone-sized **Quick
entry** page enters one transaction at a time
([command line](#share-a-book-with-a-running-server),
[browser](guide/web.md#quick-entry-from-a-phone)).

Used alone, nothing changes: there is no sign-in and no password. To let someone
else in, give them a user and a role in the book: an *owner*, an *editor* who reads
and changes it, a *viewer* who only reads, or an *entry* user who only adds
transactions. They sign in with their own password, and optionally a code from an
authenticator app. The Plan's controls and the Dashboard's arrangement are each
person's own; the book holds everything else
([command line](#users-and-devices),
[desktop](guide/desktop.md#preferences)).

## Command line

A book is used in the desktop application or the browser. The `breadsched` command
starts them, and does the work that has no window or that a script runs: creating,
checking, migrating, backing up, and restoring a book; the server's users, devices,
and sharing; GnuCash and file imports, export, and write-back; fetching online
quotes; and printing a report.

### Run a command

Every command but `guide`, `gnucash`, `restore`, `gui`, `users`, `password`,
`two-step`, and `token` takes the book path first. Every command takes `--json` for
structured output, and `-v` (or `-vv`) logs progress and warnings to stderr;
`--log-file PATH` also writes a complete debug log. `breadsched --help` lists the
commands in your installed release, and `breadsched COMMAND --help` gives one
command's options. The command line works without GTK; if the desktop application
will not start, see
[Start the desktop application](guide/desktop.md#start-the-desktop-application).

On Windows, the installer puts `breadsched.cmd` in its installation folder. Run it
from there, or choose **Add the breadsched command to PATH** when installing (see
[Install on Windows](guide/desktop.md#install-on-windows)) to type `breadsched`
anywhere.

```bash
breadsched guide              # this overview
breadsched guide desktop      # or web
breadsched guide --list       # the parts and their titles
```

`guide` prints the guide packaged with this release, so it matches the installed
BreadSched version. It needs no book.

### Create, check, and recover a book

```bash
breadsched init household.breadsched
breadsched sample sample.breadsched --as-of 2026-09-15
breadsched verify household.breadsched
breadsched migrate household.breadsched
breadsched backup household.breadsched household.backup
breadsched restore household.backup restored-household.breadsched
breadsched --version
```

`init` creates a book with the five top-level accounts. `sample` creates the
[synthetic sample book](#synthetic-sample-book); it refuses an existing path, and
`--as-of YYYY-MM-DD` chooses a repeatable reference month. `backup` and `restore`
refuse to replace an existing file unless given `--overwrite`; `restore` keeps a
backup of the book it replaces.

`breadsched --version` shows the application version and the native schema version.
After upgrading to a version with a newer schema, read-only commands such as
`verify` refuse an older book instead of changing it; run `breadsched migrate` once
(or open the book in the desktop application or the browser) to bring it to the
current schema. It first writes a verified backup next to the book, named
`<book>.pre-migration-v<old schema>.bak` (in the Flatpak, for a book reached only
through the file chooser, under
`~/.var/app/org.breadsched.BreadSched/data/breadsched/beside-documents/`), and
prints where; `--json` reports it as `backup`. See
[Protect and recover a book](#protect-and-recover-a-book).

### Open the desktop or the browser

```bash
breadsched gui household.breadsched           # the desktop application
breadsched web household.breadsched --open    # the browser, on this computer
breadsched serve household.breadsched         # hold the book for everyone
```

`web` serves the browser interface on this computer (`--port`, 8765 by default;
`--read-only` opens the book only for reading) and prints its address; `--open`
opens a browser window there. See the [Desktop guide](guide/desktop.md) and the
[Browser guide](guide/web.md).

### Share a book with a running server

While `breadsched serve` (or `breadsched web` without `--read-only`) holds a book,
every command for that book works through that server instead of stopping because
the book is already open for writing. Only `migrate` and `restore` need the file to
themselves; `backup`, `verify`, and `export` read it beside the server. The server
records its address in a file only you can read, in your runtime folder, and
removes it when it stops; your commands prove they are yours with a private token
BreadSched keeps in your settings folder. `--server URL` names a server explicitly;
its token comes from `--token-file PATH` or the `BREADSCHED_SERVER_TOKEN`
environment variable.

One server can hold several books on one address: `breadsched serve home.breadsched
rental.breadsched` prints each book's id. While it runs, `breadsched serve
cabin.breadsched` adds that book to the same server rather than starting another,
until you press Ctrl+C there. Commands on this computer still find each book by its
file. A `--server` command for a server holding several books names one with
`--book-id ID`; a browser asks which of the books shared with you to open. The
desktop application can share the book it has open the same way
(**Edit → Preferences… → Sharing**). The other way round, opening a book in the
desktop application while `breadsched serve` holds it uses it through that server,
as you.

To reach the book from another device, put a TLS reverse proxy such as nginx in
front of the server on the same machine; the server itself only listens on this
machine. `--trusted-origin https://books.example.lan` lets pages from the proxy's
address use the book, and `--token-file PATH` keeps the token in a private file
instead of printing it. Another machine's commands then use
`--server https://books.example.lan` with `--token-file` (a plain `http://` address
is refused for anything but this machine, since the token would cross the network
unencrypted), and `--ca-file`, `--client-cert`, and `--client-key` when the proxy
uses its own certificate authority or asks for a client certificate. See the design
notes for a complete nginx configuration and the checks the proxy must keep.

An `import` on another machine uploads the file it names, and the server imports
its own copy (kept beside the book in `<book>.uploads`). Only commands on the
server's own computer, which read its record, may name files there or change the
book's [document folders](#document-folders).

### Users and devices

Used alone on one computer, BreadSched needs no user name or password. The people who
may use this computer's books, and the devices they use, are managed with:

```bash
breadsched users list
breadsched users add alice --display-name "Alice"   # asks for a temporary password
breadsched users reset-password alice
breadsched users remove alice
breadsched password                                 # your own, to sign in elsewhere
breadsched two-step on --setup-file ~/two-step.txt  # also ask for an authenticator code
breadsched two-step off
breadsched users reset-two-step alice               # for a lost phone
breadsched token create "Backup script"             # shown once; keep it in a private file
breadsched token list
breadsched token revoke TOKEN-ID
breadsched share household.breadsched                     # who may use this book
breadsched share household.breadsched alice --role viewer # owner, editor, viewer, entry
breadsched share household.breadsched alice --remove
```

`two-step on` writes a secret (and an `otpauth://` link) for an authenticator app
to the new file `--setup-file` names, readable only by you, asks for the code the app
shows, and adds ten recovery codes to that file, each good for one sign-in without
the app. Neither is printed; keep the codes somewhere safe and delete the file. From
then on signing in from another device asks for a code after the password. Anyone
can turn theirs on from the browser's **Account** view too.

Your computer account owns every book it serves. Anyone else may use a book only in
the role it gives them: an *editor* reads and changes it (and may undo anyone's
change), a *viewer* only reads, an *entry* user only adds transactions (quick entry
from a phone, say) and sees nothing but the accounts to choose from, and another
*owner* may also change where documents are kept and write back to GnuCash.

A new user, or one whose password was reset, chooses their own password the first
time they sign in. Passwords are typed (or read with `--password-stdin`), never given
as arguments. Your computer account is the administrator and can always reset a
password, its own included, from this computer.

### Import, export, and GnuCash

```bash
breadsched import household.breadsched accounts.gnucash
breadsched import household.breadsched statement.qfx
breadsched import household.breadsched accounts.gnucash --since all
breadsched import household.breadsched accounts.gnucash --since 2026-10-01 --until 2026-10-31
breadsched import household.breadsched accounts.gnucash --account "Assets:Checking"
```

`import` reads GnuCash, QIF, and OFX/QFX files, detected from their contents;
`--format` chooses the importer when detection cannot. A file imported before starts
at the day it was last imported; `--since all` compares every date, and
`--since DATE` and `--until DATE` give a range. `--account` (repeatable) takes only
transactions in that account or one below it (see
[Import a date range or chosen accounts](#import-a-date-range-or-chosen-accounts)).
QIF and OFX/QFX decimal and date conventions are inferred from the whole file; when
a file is too ambiguous for that, import it from the
[desktop](guide/desktop.md#import-files) or [browser](guide/web.md#import-files),
which offer explicit choices; a [CSV statement](#import-a-csv-statement) is imported
there too. QIF and OFX rows held
back as possible duplicates are imported with `--include-duplicates`. After the
import, the command lists the loan, asset, and card settings it could infer;
`--infer-apply` applies the confident ones, and `--no-infer` skips looking. GnuCash
changes to reconciled transactions are held for review in the desktop or browser
([Review GnuCash changes to reconciled transactions](#review-gnucash-changes-to-reconciled-transactions)).
JSON output includes `limited_to`, `transactions_outside`, how many reimbursement proposals are
waiting, `problems` (each skip reason with its `count` and up to three `examples`),
`notices` (warnings not about one skipped record), and `possible_duplicates`.

```bash
breadsched gnucash info accounts.gnucash
breadsched gnucash transactions accounts.gnucash --start 2026-01-01 --end 2026-03-31
breadsched export household.breadsched october.csv --account "Assets:Checking" \
    --start 2026-10-01 --end 2026-10-31
```

`gnucash` reads a GnuCash book (`info`, `accounts`, or `transactions`, with
`--account GUID`) without importing it or needing GnuCash installed. `export` writes
a book's transactions as CSV, optionally for one account and a date range. With
`--format gnucash` it writes the whole book as a new GnuCash book instead, and lists
what it left out (see [Move to GnuCash](#move-to-gnucash)); it does not replace an
existing file unless you add `--replace`:

```bash
breadsched export household.breadsched household.gnucash --format gnucash
```

To write your changes back to the imported GnuCash book, close it in GnuCash first,
then preview and write chosen transactions or all:

```bash
breadsched gnucash-writeback household.breadsched
breadsched gnucash-writeback household.breadsched --apply 1a2b3c4d
breadsched gnucash-writeback household.breadsched --all
```

Choose how many backups to keep with `--keep-backups N` (10 by default). See
[Write changes back to a GnuCash book](#write-changes-back-to-a-gnucash-book).

### Document folders

```bash
breadsched attachment-folders household.breadsched --folder Documents
breadsched attachment-folders household.breadsched --gnucash-folder ~/GnuCash
```

`--folder DIR` moves the book's attachment folder, where copied documents are kept
and relative ones are looked up (a relative folder is taken from the book's folder;
`--folder ""` restores the default beside the book). `--gnucash-folder DIR` sets
where relative GnuCash linked documents live, matching GnuCash's *Path head for
linked files* (`""` restores your home folder). Only the book's owner may change
them, and only from the server's own computer (see
[Tags and linked documents](#tags-and-linked-documents)).

### Fetch online quotes

Choose each commodity's quote source in the
[desktop](guide/desktop.md#online-quotes) or the
[browser](guide/web.md#online-quotes); `quotes` then fetches them, so a scheduled
job can keep prices current:

```bash
breadsched quotes household.breadsched --list      # what would be fetched
breadsched quotes household.breadsched --dry-run   # fetch, show, store nothing
breadsched quotes household.breadsched             # fetch and store
```

`--list` also says whether Finance::Quote is installed (outside the Flatpak) and
lists every source you can use. Set the Alpha Vantage key as `alphavantage_api_key`
in the `[quotes]` section of `settings.ini`, or in `ALPHAVANTAGE_API_KEY`. `quotes`
exits with status 1 when every source failed. See [Online quotes](#online-quotes)
for the rules.

### Run a report

Reports, Dashboard items, importers, and exporters are all *breadlets*. `breadlets`
lists them with the options each report takes and where each came from, then the
added breadlet packages; `breadlets add FILE` and `breadlets remove NAME` add and
remove a package (see [Add and remove breadlets](#add-and-remove-breadlets));
`report` runs one on a book:

```bash
breadsched breadlets --kind report
breadsched report household.breadsched spending-by-category \
    --option start=2026-01-01 --option end=2026-03-31 --html spending.html
```

Each `--option KEY=VALUE` sets one option; the rest take their defaults, counted
from today or `--as-of`. The report prints as text, as `--json` (the same document
the browser draws: headings, notes, charts with their exact values, and tables), and
with `--html FILE` also as a printable page with its charts. `--kind dashboard` runs
a Dashboard breadlet. An add-on breadlet package that failed to load is named at the
end of `breadlets`. See [Reports and breadlets](#reports-and-breadlets).

## Understand the model

### Ledger and exact amounts

Every transaction is balanced and owns two or more splits. BreadSched stores exact
rational values instead of binary floating-point approximations, preserving source
numerators and denominators where possible. Account balances are derived from
transactions; editing a displayed total never bypasses the ledger.

### Dated planning instead of monthly cells

The Plan is built from events with dates:

- actual ledger transactions;
- scheduled commitments;
- scheduled estimates;
- scenario-specific additions, replacements, and suppressions.

Changing how Plan is grouped, from Week to Year, never moves a scheduled
transaction: a semi-monthly paycheck produces two dated occurrences, and an annual
insurance bill remains on its due date even in a monthly report. An estimate has no
real date of its own, since it stands for spending over a stretch of time, so the
Plan's table spreads one over the periods it covers (see
[How the Plan spreads estimates](#how-the-plan-spreads-estimates)). The Projection and
the Dashboard keep every estimate on its date.

### Commitments and estimates

A commitment is an event you expect to occur and may post, such as rent, a loan
payment, or a paycheck. An estimate fills a planning gap, such as groceries or an
irregular utility amount. The Dashboard and Scheduled's **Upcoming** list show
commitments as obligations;
estimates belong in Plan and Projection and are not presented as bills already due.

**Suggest** (Suggest Estimates from History) creates reviewable estimate drafts. It
never writes a schedule directly. Review the inferred account, purpose, amount,
cadence, dates, seasonal profile, and evidence, then save or cancel. Accepted
estimates retain their evidence as provenance. An accepted estimate can still be
made a commitment by choosing that **Kind** in its editor; it then no longer
carries the evidence, which described the estimate it began as. The evidence names the versioned
inference rules used for anomaly handling, cadence, trend, seasonality, confidence,
and funding selection, so a later rule revision does not disguise how an older
suggestion was produced.

### Actuals and planned occurrences

When a real transaction resolves a planned occurrence, BreadSched retains the
original expected date and amount. Editing a schedule later therefore does not
rewrite historical variance. A scheduled occurrence is matched by amount only to
an actual in the same transaction currency. If an older link connects different
currencies, its occurrence variance is unavailable. Plan totals convert other
currencies as described under [Plan](#plan). In Plan, open a value to inspect its
occurrences and actual splits, and use **Resolve Actuals** when an actual needs to be
matched, marked unexpected, or reviewed. Correct a posted split's planning purpose
in the transaction editor; correct a scheduled purpose in the schedule editor.

An estimate fills from many purchases. Matching a $120 grocery purchase to a $600
groceries estimate counts $120 toward it and leaves $480 still expected: Review keeps
offering the estimate for the month's other purchases, the Projection still counts
what remains of it, and its jar is drawn by each purchase on its own date. When its
period ends, what remains lapses, and a purchase that arrives late may still be
matched to it. A scheduled payment (a bill) is done once a transaction is matched to
it or posted from it, even for a different amount.

**Match to Plan** matches by split and amount, the way a statement is reconciled.
From a planned item (**Match…** beside it in a Plan value's detail, **Match** in
Scheduled on a schedule or one of its upcoming occurrences, and **Match…** beside each
scheduled jar in Budget jars; a schedule opens on its latest occurrence up to today),
the window shows
what was expected, what has counted toward it so far, and what remains, and below,
the splits in its period that could count, none checked: check a split to count the
amount beside it (all that is left of the split, or what you type), and uncheck it to
take it back. **Close occurrence** lets what remains lapse now, as if its period had
ended; **Reopen occurrence** undoes that. From a transaction (**Match to Plan…** in
the register, or **Match by Split…** in Review), each split it was for lists the
planned items it could count toward, best first: a store receipt can count its
groceries toward the groceries estimate and its light bulbs toward the household one.
A split that spent what a savings goal set aside is matched to that goal in the same
window ([Spending a goal](#spending-a-goal)).
A split that needed no plan can be marked **Not planned**. **Match** there counts the
amount typed on top of what the split already counts toward that item. A transaction
leaves Review once each split it was for is matched or not planned, and the Plan says
how many in its range still need it (the desktop under its summary, beside **Resolve
Actuals…**; the browser on its **Resolve actuals (N)…** button). The browser has
the same windows: **Match…** in a Plan value's detail and on each schedule, **Match
to plan…** on each register row, and **Match by split…** in Review.

Review lists the actuals waiting for a decision grouped by category (the first
expense or income account each was for; those with none last), each group oldest
first, so a month's grocery purchases are worked through together. It shows each
actual with what it was for (its income or expense accounts), where the money came
from, and its notes; the one you choose also lists its legs with their
memos. Review explains its suggestions, and ranks them by what the transaction was
for:

1. A planned item for the same category (the same expense or income account, or the
   same planning purpose on the same account) comes first.
2. Within one category, an estimate comes before a scheduled payment, which usually
   posts itself.
3. An item whose period holds the transaction's date comes next: all of a monthly
   estimate's month, or within seven days of a payment's date.
4. Then an item the amount fits within what remains of it, the closer the better.
5. Then one paid from the same account, then one whose description shares words.

A planned item that shares no account with the transaction is never offered. Each
item is a **Close match** (an estimate of the same category whose period holds the
date and whose remainder the amount fits; a payment within two days and 5% of its
amount) or a **Possible match**, with the reasons in the same order, and an estimate
says how much of it remains. When nothing is offered, Review says why: the nearest planned item using those accounts is outside the seven-day
window, is planned in another currency, or was rejected, or no schedule uses the
accounts at all. Each action says what it will do: **Match** counts the transaction
toward the planned item, **Reject** stops offering it for this transaction, **Skip** removes the planned
item from the plan, and **Unexpected** records the transaction as unplanned. A
transaction that moves FSA money also says which FSA flow it is (payroll funding, a
payment from the FSA card, a reimbursement, or a provider refund) and whether and how
to attach it to a claim.

### Jars: how the pieces fit together

BreadSched plans with **jars**. Every scheduled payment (a bill such as rent) and
every scheduled estimate (such as groceries) is a jar, and so is every
[savings goal](#savings-goals). Money flows through them in four steps:

1. **Planned income fills the jars.** Each occurrence of a scheduled payment or
   estimate is filled by the income that arrives in its cycle, the time since its
   previous occurrence. Each income sets aside the occurrence's amount times that
   income's share of the cycle's income, so the whole amount is ready on the due
   date. Income that was scheduled but never arrived fills nothing; future income is
   expected to. A goal fills the same way from its start date to its target date,
   plus any extra money you add to its jar. A goal stays a shadow sub-account: the
   money really sits in the goal's account, and the jar says how much of it is
   spoken for.
2. **Actual transactions draw the jars.** When Review (or posting a due item)
   matches a real transaction to a planned occurrence, that transaction draws the
   jar on its own date for its own amount; an estimate is drawn by every purchase
   matched to it. Spending less leaves money in the jar;
   spending more shows as a variance. Spending you never match is still spending:
   every transaction posted to a jar's account draws that account's jar on its own
   date (a refund puts money back), just as the Plan counts it. When the account
   has several jars and the spending could belong to any of them, it shows as
   **Unmatched spending** in that account instead. A goal's jar is drawn only by
   payments you [match to the goal](#spending-a-goal), and those draw no other jar;
   closing the goal releases what is left.
3. **An estimate's leftover lapses.** An estimate is an allowance for its period,
   from its date to the day before its next occurrence. The day after the period
   ends, whatever it left is released (**Lapsed**), and an overspent period is
   brought back to zero the same way, so nothing carries into the next period.
   Money that should carry forward belongs in a [savings goal](#savings-goals), or
   in an estimate over the period it really covers, such as a yearly one. A
   scheduled payment's money stays in its jar until it is paid or skipped.
4. **Views read the same dated events.** The Dashboard holds the jars of
   commitments and estimates that are filling now; the Plan compares planned and actual amounts
   by category; [Budget jars](#budget-jars) shows each jar's fills, planned and
   actual draws, and level by period and account; and the Projection carries
   scheduled payments, estimates, and goals forward. Grouping only gathers dated
   events, except in the Plan's table, which
   [spreads estimates](#how-the-plan-spreads-estimates) over the periods they cover.

The three kinds of jar differ in what they are for and in what happens to money left
in them:

| | Scheduled payment | Estimate | Savings goal |
|---|---|---|---|
| Belongs to | The expense (or loan) it pays | The expense it allows for | The asset account that holds the money |
| Repeats | Yes | Yes | No |
| Fills over | The time since its last occurrence | The time since its last occurrence | Its start date to its target date |
| Extra money by hand | No | No | Yes, up to its target |
| Money left over | Stays until paid or skipped | Lapses when the period ends | Stays until you close the goal |
| Overspending | Carries forward | Back to zero when the period ends | Comes from your other money |
| In the Plan | On its date | Spread over its period | When you spend it |
| In a scenario | Changed, replaced, or left out | Changed, replaced, or left out | Another target or date, left out, or its purchase modeled |

In short, an estimate is *use it or lose it*, and a goal is *keep it until I need
it*.

**Worked example.** A paycheck of 1,000 arrives on the 1st and the 15th, and an
estimate, starting in June, plans about 600 of groceries on the 20th of each month.

- *Scheduled.* Both appear in the scheduled list: the paycheck as a commitment you
  post, the groceries as an estimate that is never posted for you.
- *Filling.* The June 20 groceries occurrence's cycle runs from May 20 to June 20.
  It contains the June 1 and June 15 paychecks, each half of the cycle's income, so
  each sets aside 300. If the June 15 paycheck never arrives, the June 1 paycheck
  alone is the cycle's income that counts and sets aside the whole 600.
- *Dashboard.* The paycheck appears as next income. The groceries estimate's jar
  is kept back by exactly this rule (300 after June 1, 600 after June 15), as a
  commitment such as rent would be, so neither counts as Free to spend.
- *Actual.* On June 21 you spend 550 at the market. Review offers the June 20
  groceries occurrence as a match; choose **Match**. The transaction keeps the
  planned date and amount.
- *Plan.* June's Groceries row shows 600 planned and 550 actual, a variance of 50
  under plan.
- *Budget jars.* The Groceries jar in Expenses:Groceries shows June filled 600,
  planned 600, actual 550, and a level of 50: until July 19 the 50 is still June's
  to spend. On July 20 June's period ends and the 50 lapses, so July shows filled
  and planned 600, no actual, lapsed 50, and a level of 600, the money set aside
  for July. Had you skipped **Match**, the 550 would still be June's actual,
  because it was posted to Expenses:Groceries.
- *Projection.* The paycheck and the groceries estimate continue as dated events
  in every future month; a matched actual takes the place of its planned
  occurrence.

## Work areas

The desktop application and the browser offer the same work areas:

- **Dashboard** summarizes household position, expected income, pending bills,
  liquidity, emergency-fund information, and linked assets and loans.
- **FSA Dashboard** shows benefit-year availability and open healthcare claims.
- **Accounts** is the hierarchical chart of accounts with balances and metadata.
- **Register** shows the transaction history for one account.
- **Scheduled** separates commitments and account payments from estimates.
- **Plan** compares dated planned and actual activity over a selected horizon.
- **Review** resolves actual activity and supports related review queues.
- **Projection** calculates future state under Base or saved scenarios.
- **Reports** runs report breadlets: charts of where the money went, income beside
  spending, net worth over time, and the budget jars, tax year and realized gains
  reports.

Categorization rules, reimbursable expenses, imports, and this guide have their own
screens. How to reach each one is in the
[Desktop guide](guide/desktop.md#find-your-way-around) and the
[Browser guide](guide/web.md#find-your-way-around).

## Accounts

### Choose an account type

Each account has one visible BreadSched type. It determines its accounting class
and default household-planning behavior:

- **Cash** is immediately spendable physical or on-hand money.
- **Bank** is immediately spendable institutional money and supports statement,
  reconciliation, import, and payment-source workflows.
- **Asset** is property or non-liquid value included in net worth. A car or household
  goods can [lose value over time](#cars-and-household-goods-that-lose-value).
- **Investment** holds market-valued securities and investment activity.
- **Retirement** holds restricted or tax-advantaged savings. Investment children
  inherit the retirement context.
- **FSA / benefit** uses plan-year elections and claims to determine availability.
- **Escrow** is restricted funding whose later disbursement must not count the same
  expense twice.
- **Receivable** holds money others owe you back, such as a reimbursable expense.
  It counts toward net worth but never toward liquidity, because it cannot be spent
  until it arrives. A GnuCash A/Receivable account imports as this type, and so does
  a new GnuCash Asset account under an asset account named Receivable, Receivables,
  or Accounts Receivable (such as Assets:Receivables:Insurance). An account already
  in the book keeps its type when the file is imported again.
- **Credit card** is a revolving purchase and payment channel.
- **Loan** is amortizing debt with principal and interest behavior.
- **Liability** is an obligation without credit-card or loan assumptions.
- **Income** and **Expense** are household flow categories.
- **Equity** is used for opening balances and ledger adjustments.

Root and Technical types are structural or import-only. An explicit planning
purpose on a split can override normal type inference when a particular transaction
has a different household meaning.

### Organize and edit accounts

Use parent accounts to create a readable hierarchy. Placeholder accounts organize
children but should not receive transaction splits. Hiding an account only keeps it
out of the way: it remains visible where old records refer to them but is omitted
from new-entry choices, until **View → Show Hidden Accounts** is on. Then a hidden
account is listed, marked **(hidden)**, and usable everywhere an account is chosen,
its own register included. A hidden account is never refused: typing its name in
the browser uses it too.

An account imported from GnuCash is yours to change like any other: its name,
parent, code, description, commodity, placeholder and hidden state, and the other
GnuCash fields under **Details…** (a color or tax code, say). GnuCash is not the
system of record. A later import keeps what you changed and still brings what
changed only in GnuCash; a field changed in both keeps your value, and the import
summary says how many it kept. Account changes are not written back to GnuCash.

### Cars and household goods that lose value

A car, furniture, or an appliance is worth less each year than you paid. Left at its
price, it makes your net worth look better than it is. Turn on **Loses value over
time** in an **Asset** account's settings and give a yearly percentage, and BreadSched
works out what is left ([desktop](guide/desktop.md#accounts),
[browser](guide/web.md#accounts)). It is off until you turn it on, and it applies only
to accounts of type Asset.

**How it works.** Each year takes the same percentage of what the thing is *still*
worth, not of what it cost, so it loses most when it is new and never quite reaches
zero. A 30,000 car at 15% a year:

| After | Worth | Lost that year |
|---|---|---|
| Bought | 30,000 | – |
| 1 year | 25,500 | 4,500 |
| 2 years | 21,675 | 3,825 |
| 5 years | 13,311 | 2,349 |

The value goes down a little every day, not once a year. Anything you add to the
account later, such as a second car or a new sofa, loses value from its own date.

**Choosing a percentage.** BreadSched proposes 15%, a rough figure for a car. Many
cars lose more than that in their first year, furniture and appliances often lose
about 20% a year, and electronics more. These are starting points, not appraisals:
look up what yours would sell for now and then. If things lose value at different
rates, give each its own account, such as **Car** and **Household goods**.

**If you know what it is worth.** Enter the **Known value** and the date it was worth
that, from a price guide or an insurance valuation, say. The value then declines from
that figure and date. A car worth 14,000 on June 1 at 15% is worth 11,900 a year later,
whatever it cost. Enter a newer figure whenever you have one; it replaces the last.
Before that date, the value is still worked out from the purchase, so a known value
shows in the net worth history as a step. Use a known value also when you have been
writing the car down with your own entries. Otherwise it would lose value twice: once
through your entries and once more here.

**What changes, and what does not.** Nothing is posted.

- **Net worth, the Dashboard's groups, and net worth history** use what it is worth on
  each date, past dates included, so turning it on changes the history too. A car
  grouped with its loan shows the equity you really have, which can be below zero.
  A period's change in net worth lists **Depreciation** on its own line, apart from
  market and exchange-rate changes.
  For an asset kept in a foreign currency the value is right, but its decline is counted
  with the exchange-rate changes instead.
- **Accounts** shows both figures: **Balance** is what you paid, and **Value** what it is
  worth, with the cost and percentage beside it. In the browser, the table shows the
  value, and the cost beside it.
- **Projection** starts from what it is worth and carries on at the same percentage,
  as **Depreciation**, apart from investment growth. A car a scenario buys, or one a
  [savings goal](#spending-a-goal) buys there, loses value from the day it is bought.
- **The register** keeps what you paid, and so do GnuCash exports.
- **Free to spend, the Plan, Budget jars, and spending reports** do not change. Losing value
  moves no money, so it is not spending. Saving for the next car is what a
  [savings goal](#savings-goals) is for.

**Selling it.** The register still holds what you paid, so take all of that out when you
sell. You sell the 30,000 car after five years for 12,000:

| Account | Amount |
|---|---|
| Checking | 12,000 |
| Loss on sale | 18,000 |
| Car | (30,000) |

The car's account is then empty and worth nothing. Your net worth falls by 1,311 that day,
not 18,000, because the other 16,689 had already been taken off as the car aged. If
**Loss on sale** is an Expense account, the 18,000 shows in that month's spending; use
an Equity account if you would rather it did not. Taking out part of the cost takes out
the same part of the value: take out 10,000 of the 30,000 and a third of the value
goes with it. For a trade-in, enter the old car out and the new one in on the same day.

**When not to use it.** Not for a home, which often gains value; adjust that with an
entry when you have a new valuation. Not for investments, which have prices of their
own. And this is not tax depreciation: it follows no tax schedule, and the
[Tax year](#tax-year) report does not use it.

### Currencies and exchange rates

In Accounts, a foreign-currency ledger balance can be shown in the reporting
currency when a dated direct quote exists, or by inverting a reverse pair if no
direct quote applies. The quote evidence shows its date, source, and any
inversion (**inverse rate**); a missing quote keeps the original ledger amount and
names its currency. Do not interpret a missing-quote fallback as a converted
balance. Account chart rollups and cash/net-worth summaries require a direct or
inverse pair quote for each nonzero foreign balance. If one is absent, the total
reads **Missing reporting-currency quote**, and the browser and its data list the
affected accounts. Once quotes exist, exact converted amounts are summed
before display. Other reports follow the policies in
[Complete, partial, and unavailable values](#complete-partial-and-unavailable-values).

An eligible direct dated quote is preferred; if none exists, the latest eligible
reverse pair is inverted. The direct quote wins even when the reverse quote is newer.
An older quote remains eligible and visibly dated; BreadSched does not apply an
automatic age cutoff. BreadSched converts only with a rate between the two
currencies themselves (or its inverse); it never goes through a third currency. If
you hold Swiss francs and have only franc-to-euro and euro-to-dollar rates, enter a
franc-to-dollar rate to value them in dollars. Do not add values in unlike
currencies when estimating net worth.

A manual exchange rate is entered as target units per one source unit, for currencies
already in the book ([desktop](guide/desktop.md#exchange-rates-and-security-prices),
[browser](guide/web.md#exchange-rates-and-security-prices)). A repeated manual entry for the same
pair and date updates that manual quote without replacing imported evidence.
Entering a rate never creates a currency or alters ledger transactions. Imported
exchange quotes remain available offline. When an OFX card or bank statement shows a
foreign-currency purchase with its exchange rate, that rate is saved as the day's
exchange quote and the purchase is posted in the account's currency at that rate.

Plan totals and Expense Explorer convert foreign amounts with these rates (see
[Plan](#plan)). Other views still require a compatible reporting-currency value.
Review the quote date and source before treating a market-valued total as current.

### Complete, partial, and unavailable values

Every value in the reporting currency is in one of four states:

- **Complete:** every amount it covers was converted. An old quote still counts;
  its date and source stay visible in the currency note or quote evidence.
- **Genuine zero:** nothing to convert, such as a foreign account with a zero
  balance, which needs no quote. A zero is always complete.
- **Partial:** a subtotal of the amounts that converted, labelled
  **Partial: excludes N unconverted amounts** beside the number.
- **Unavailable:** withheld rather than shown partial, labelled
  **Unavailable: N amounts lack a quote**, or with the older wording
  **Missing reporting-currency quote**.

Each report applies one policy:

| Report | Policy when an amount has no quote |
|---|---|
| Plan totals, period columns, category cells, and the cash bridge | Partial subtotal; a period or cell that leaves something out is marked **partial** |
| Plan summary through the as-of date | Partial, counting only exclusions dated on or before the as-of date |
| Expense Explorer charts and tables | Partial for each period; **Remaining** is unavailable ("Currency conversion unavailable"), and rollover stops at that period |
| Projection and its chart | Partial from the first month that leaves out a balance or event; the chart shades those months |
| Scenario comparisons (Plan and Projection) | As complete as both scenarios together: a difference between partial values is partial |
| Accounts rollups, Dashboard net worth and liquid cash, Dashboard groups | Unavailable |
| Net worth history and net worth change | Unavailable for that point or change; the charts leave it out and say so rather than drawing zero |

A partial or unavailable value comes with a list of what it leaves out. The browser
shows the list when you expand the label, the desktop application shows it in the
tooltip or note, and printed reports include it. Each entry gives the account or event, its unconverted amount and
currency, the date, and whether an exchange rate or a security price is missing,
followed by the fix: for example, "Add a EUR exchange rate in Accounts to include
it." A security with no price at all lacks a *price*; one priced only in another
currency lacks an *exchange rate*.

For example, a Plan for October with a 1,000.00 USD rent and a 500.00 EUR rent,
and no EUR quote, shows rent of 1,000.00 marked partial and a note listing
"Flat in Lyon 500.00 EUR (planned 2026-10-03): no exchange rate". The EUR amount is
never counted as dollars. After you enter a EUR→USD rate of 1.10 dated before the
as-of date, the same cell reads 1,550.00 and the label disappears. Being
unavailable because of a missing quote is different from being **not applicable**
(**—**) because a period has not started yet (see
[Reporting terms](#reporting-terms)).

### Security prices and current value

Record a security and its exact dated price for an Investment or Retirement account
([desktop](guide/desktop.md#exchange-rates-and-security-prices)), and assign the
account's commodity to that security. Accounts, Dashboard, and Projection use the
latest applicable direct quote in the reporting currency; if no usable quote exists,
BreadSched explicitly retains the ledger value instead of inventing a market value.
The Accounts views show the date and source of a selected security quote.

A security priced only in another currency (for example a fund quoted in euros) is
valued in that currency and converted with the exchange rate in effect on the same
date; the evidence then shows both, such as `2026-03-01 · ofx; EUR→USD 2026-03-02 ·
bank`. Without that exchange rate the account says so, shows its value in the quote
currency, and is left out of reporting-currency totals until you enter the rate.

Security prices come in with imports too: GnuCash prices, a QIF file's price list,
and the security prices in an OFX investment statement are recorded for securities
already in your book (matched by symbol). A price for a security the book doesn't
have is listed as skipped rather than creating a new security. Imported prices never
replace one you entered yourself.

### Online quotes

BreadSched can fetch prices and exchange rates for you, but only when you ask, and
only for commodities that have a quote source:

- **`tsp`**: Thrift Savings Plan funds (G, F, C, S, I, and the L funds such as
  `L2050`), from tsp.gov.
- **`currency`**: a foreign currency's rate into your reporting currency, from the
  European Central Bank's daily reference rates.
- **`alphavantage`**: stocks and funds, from Alpha Vantage. It needs your free
  Alpha Vantage API key, set in BreadSched's settings or in the
  `ALPHAVANTAGE_API_KEY` environment variable (the one GnuCash's Finance::Quote
  reads).
- **A Finance::Quote method**, such as `usa` or `nyse` (US stocks and funds,
  Vanguard funds included) or `europe`: fetched by Finance::Quote, the Perl library
  GnuCash uses, when it is installed on your computer. Online quotes lists every
  method your Finance::Quote offers to choose from, and warns when a source you
  type is not one of them (a fund company's name, such as `vanguard`, usually is
  not); the source is kept, but it will not fetch. The Flatpak cannot use it; the native Linux packages and installs from
  the Python package can. Quote websites change often, so use a current
  Finance::Quote: in October 2026 version 1.71 fetched US stock quotes, while
  1.59 (the version Ubuntu 24.04 packages) was refused by every source that needs
  no key. On such a system, install the current release with `sudo cpanm
  Finance::Quote` (from the `cpanminus` package), or use `alphavantage`. The line
  under Finance::Quote in Online quotes shows the version in use.

Importing a GnuCash book carries over the quote source of every commodity GnuCash
fetches quotes for. Each fetched price is stored like any other dated price, with
its source shown as, for example, *Online: tsp.gov*. Fetching again on the same
day replaces that day's online price rather than adding another. A source that
fails is listed with its reason and changes nothing, so the prices you already
have stay in use. Quotes are fetched from the
[desktop](guide/desktop.md#online-quotes), the
[browser](guide/web.md#online-quotes), and the
[command line](#fetch-online-quotes). An Alpha Vantage key you enter is kept
in your own settings, readable only by you, never in the book.

## Transactions and registers

A register lists one account's entries oldest first, like a check register, with a
full-ledger running balance. Headings use account-appropriate household language
such as Deposit/Withdrawal or Payment/Charge. Filtering the register searches
everything a transaction holds: its date, number, description, notes, tags, split memos, account names, and amounts, as shown (1,067.25)
or as typed (1067.25), so 67 finds a 67.00 charge as well as check 1067. It does
not change the running balance. A transaction cannot be saved unless its exact splits
balance. While split lines do not balance, the empty last line (in the desktop
transaction editor too, whose splits are typed as a register's are) holds the
amount left, waiting for its account, as in GnuCash.

For entering one purchase or payment quickly, as on a phone, the browser interface
also has a small **Quick entry** page apart from the full interface
([browser](guide/web.md#quick-entry-from-a-phone)).

Both the desktop and browser registers end in a blank row for typing a new entry
(the desktop register opens there, scrolled to the newest entries),
with split lines for entries of more than two splits, and let you edit an existing
entry in place ([desktop](guide/desktop.md#enter-transactions-in-a-register),
[browser](guide/web.md#enter-transactions-in-a-register)).

An account that holds a security (a fund or stock, with shares rather than a
currency) shows each transaction's shares and price and the shares held after it,
and takes shares with each purchase or sale: any two of shares, price, and amount
give the third ([desktop](guide/desktop.md#shares-in-an-investment-register)). With
all three filled, changing one asks which of the other two should change. A cash
register that a security has moved through shows the security leg's shares and
price too, and takes them in its split lines.

An exchange of one security for another needs the shares of both. Type it on one line
of either register, and saving opens its splits at the other security's shares; add
them and save again. Moving shares of one security between two of your accounts needs
them only once.

### How dates are shown

The desktop shows every date one way, chosen in **Edit → Preferences** under
**Dates** ([desktop](guide/desktop.md#preferences)): as your computer's locale
writes dates (the default), or as `2026-03-15`, `03/15/2026`, `15/03/2026`, or
`15.03.2026`. Registers, lists, dialogs, date fields, reports, the Dashboard, and
printed reports all follow it, and tables still sort dates by date. The choice also
sets how a typed `3/4` is read: month first, or day first when dates are shown day
first, so you can type a date the way you see it; `2026-03-15` is always read as
such. The browser shows dates as it always has, and the command line, exported
files, and the book itself use `2026-03-15`.

### Typing shortcuts in the register

The desktop and browser registers read what you type the same way:

- **Dates.** Type a full date (`2026-03-15`), a month and day (`3/15`, in the year
  that puts it nearest the date shown, so `1/5` typed in December is next January
  and `12/20` typed in January is last December), a day in this month (`15`), or a
  two- or four-digit year after the day (`3/15/27`; a two-digit year is the one
  nearest the date shown, within 50 years).
  On the desktop, a date shown day first (see [How dates are
  shown](#how-dates-are-shown)) is typed day first too: `15/3`, `15.3.27`.
  `2026-03-15` is read the same way everywhere.
  While the field holds a whole date, single keys change it in place: `+` and `-`
  move a day, `]` and `[` move a month (keeping the day, or the month's last day
  when it is shorter), `t` is today, `m` and `h` are the first and last day of
  the month, and `y` and `r` the first and last day of the year.
- **Amounts.** Type arithmetic such as `12.50+3*2` or `(100-20)/4` and leaving the
  field shows the result. The result is rounded half up to the currency's smallest
  unit (cents), and a negative result moves to the other column. A single number is
  kept exactly as typed, and needs no leading zero: `.1` is 0.10. Only numbers,
  `+ - * /`, and parentheses are accepted.
- **Accounts.** Account names match segment by segment: `Ex:Gr` matches
  **Expenses:Groceries**, because `Ex` begins `Expenses` and `Gr` begins
  `Groceries`. Accounts exactly as deep as what you typed come first. Text without
  a `:` also finds accounts that contain it anywhere in their name, listed after
  those: `groc` lists **Expenses:Groceries**. The desktop
  register completes the account as you type, GnuCash style: the rest of the best
  match appears selected so the next letter replaces it, `:` accepts the segment
  shown and moves on to its subaccounts, and the matching accounts are listed under
  the cell (Up/Down choose one, Tab or Enter accepts it). The browser register lists
  the matches and the line under the register says which account was picked.
- **Descriptions, notes, and memos.** As in GnuCash, typing a description, a note,
  or a split's memo lists the earlier entries like it under the field, narrowing
  with each letter: those that begin with what you typed first, then those with a
  word that begins with it (`ch` finds "Gifts for Christmas"), then any that
  contain it, the most recent first in each. Descriptions come from the earlier
  transactions in the account you are entering into; notes and memos written for
  the same description come first, then any other. Nothing in the list is chosen
  until you pick it, so what you typed stays: Down and Up choose one, Enter or a
  click takes it, and Escape closes the list. Picking a description proposes from
  its latest use, as typing it out does. The desktop register also completes a new
  entry's description, note, or memo in place to the first one that begins with
  what you typed. The lists are the same in the desktop register and transaction
  editor and in the browser's register, **Add transaction** form, and quick entry.
- **Numbers.** In **Num**, `+` and `-` step a number up or down, keeping leading
  zeros (`0099` → `0100`). In an empty field they continue from the register's last
  numbered transaction.

When you type a description for a new entry, BreadSched looks for the latest
earlier transaction in this account whose description matches (ignoring case,
punctuation, and words containing digits, such as store numbers). It fills only what
you have not yet typed or chosen: the transfer account (or every split line of a
multi-split entry) and the amount under the same heading, and says where they came
from. In the desktop register and transaction editor, the earlier transaction's
notes also fill the new entry's notes when you have typed none. Nothing is saved
until you confirm. Reconciliation, planning links, and FSA claims are never copied,
and editing an existing transaction never proposes anything. If you keep typing past
a completed description (or account) that no longer matches, the letters you typed
stay as you typed them.

Editing in place keeps planning purposes, investment classifications,
reconciliation, and FSA links, which the row does not show; notes are shown and
typed on the second line of the desktop register's **Double Line** mode and are
otherwise kept as they are. Changing an amount in an
existing transaction updates both of the numbers BreadSched keeps for each split. A
split in an account held in another currency or commodity is the exception:
BreadSched refuses to change its amount without its converted quantity, rather than
keep a quantity that no longer matches. Use the full transaction editor for
additional splits, notes, reconciliation metadata, FSA links, or investment
classifications.

### Tags and linked documents

A **tag** is a short label of your own, such as *Tax* or *Home repair*, and a
transaction can carry several. Tags are matched regardless of capitals, and a new
tag takes the spelling the book already uses. A tag cannot contain a comma or be
longer than 64 characters.

A transaction can also link **documents**: a receipt, statement, or invoice file,
or a web address. As in GnuCash, the files stay outside the book. Attaching a file
copies it into an **attachment folder** beside the book (for `household.breadsched`,
the folder `household attachments`) and links it by its name there, so the book
and folder can move together. A Flatpak book outside Documents has no default
attachment folder, because the sandbox cannot use the folder beside it; choose one
first. An existing file of the same name is never
overwritten; the copy gets a numbered name. A file can instead be linked where it
is, and a web address is only linked, never fetched. Removing a document only
unlinks it: the file is kept. The browser can link only web addresses and files
inside the attachment folder, so that it cannot be used to read other files on the
computer; the desktop can link a file anywhere. A document linked somewhere else
opens only on the book's own computer: the desktop, or the browser page that
BreadSched itself opened there. Another device signed in to a shared book is told
that the document is kept outside the book's document folders. For example, a
receipt attached from a phone is copied into the attachment folder and opens
everywhere, while a statement linked on the desktop at `~/Documents/bank/2026-03.pdf`
opens on that computer only; attach it instead to make it available to everyone who
may read the book.

A file can go missing: moved, renamed, or on a drive that is not connected. It is
then marked **missing** wherever documents are shown, and the link is kept so that
you can restore the file or **relink** it to where it is now. A missing document
never stops the book from opening or verifying.

A document linked in GnuCash (its **Linked Document**) comes across with the
transaction and is shown beside yours. It is kept as a link, never copied, and it
is refreshed from GnuCash on every re-import, while your own tags and documents
are kept. A relative GnuCash link is looked up under GnuCash's *Path head for
linked files*, which is your home folder unless you tell BreadSched otherwise
([command line](#document-folders)). Other devices can open a GnuCash-linked
document only once you have chosen that folder, and only when the file is inside it
or inside the attachment folder: until then BreadSched would be looking in your
whole home folder, which it never opens to another device.

A **schedule** can carry a number, tags, notes, and documents too, such as a lease
on the rent schedule; every transaction it posts carries them, and a transaction
made scheduled takes its own with it. Unlinking a schedule's document leaves the
transactions already posted linked to it.

A transaction CSV export includes a **tags** column and a **documents** column. A
book backup does not include the attachment folder: back it up with your other
files. See [desktop](guide/desktop.md#tags-and-linked-documents) and
[browser](guide/web.md#tags-and-linked-documents).

### Reconcile a statement

Bank, Cash, Asset, Investment, Retirement, FSA, Escrow, Receivable, Credit card,
Loan, Liability, and Technical registers can be reconciled: enter the statement date
and ending balance, check eligible entries until the exact difference is zero, and
finish the session to mark the selected splits reconciled
([desktop](guide/desktop.md#reconcile-a-statement),
[browser](guide/web.md#reconcile-a-statement)).

An account reconciles in what it holds. A fund held in shares reconciles its shares:
the ending balance is the shares the brokerage statement lists, and every entry,
total, and difference counts shares, to the fund's own decimal places and named by
its symbol (`14.625 TDF2050`), never what they cost. An account in another
currency reconciles in that currency. Such an account has no quick charge or credit
lines; enter a missing buy, sale, or fee in its register.

Before you start, the starting balance is what the account has reconciled as of the
statement date; compare it with the statement's previous balance, since a difference
there was made before this statement. Entries are listed as Funds In (deposits, or
payments on a card or loan) and Funds Out (withdrawals, or charges), each with its
checked total. Entries dated after the statement are listed too, marked, in case a
date is wrong; they are never checked for you, but one you check is reconciled with
the statement. Each list can be ordered by date, description, amount (by size), or
checked first, either way, to find an entry that is missing from it; entries after
the statement stay last. Checks are saved with the open statement as you make them, so a
statement can be left and resumed later.

A new statement proposes its date: a month after the last statement reconciled
(a month's last day goes to the next month's last), or with none yet, the end of
last month. When a month after the last would be in the future, it proposes the
end of last month, or today once last month is reconciled. A statement already
reconciled is not started again: starting one says so and points at its **Reopen**
button. The accounts of the charges and credits added to the last few statements
are offered again, each on its own blank line with the description it was last
added under (not its amount), and one more line is there to type into; an account
is never offered twice. **+** adds another line and **−** removes the line you last
clicked or typed in. Removing a line stops its account being offered on later
statements, whether the line was offered or you typed an entry on it and added it
(the entries it added stay). Starting a statement with an amount typed on a line
but not added asks first: go back and add it, or start without it and discard the
amount.

Between statements, a register's **R** column marks entries cleared (**c**) or not
(**n**) one at a time, and an open statement picks up the change. Reconciled
entries (**y**) change only through their statement. Editing a transaction asks
before it changes the account, amount, or shares of a reconciled split, or removes
one, since the statement's reconciled balance would no longer match it.

Cancel (**Abandon** on the desktop) leaves ledger splits unchanged and retains an
audit record; a transaction you added or edited while reconciling stays in the book. The most recent
completed statement can be reopened for correction; its entries return to Cleared
until it balances and is finished again. Reopen later completed statements first.

Reconciling imported GnuCash transactions is safe: re-import keeps their Reconciled
state and holds any GnuCash change to them for review. See
[Review GnuCash changes to reconciled transactions](#review-gnucash-changes-to-reconciled-transactions).

### Find and replace

A register's filter narrows the register you are in. **Find** searches one register or
all of them ([desktop](guide/desktop.md#find-and-replace),
[browser](guide/web.md#find-and-replace)): opened from a register it starts with that
account, and you can widen it. It can replace what it finds, and is the basis for simple
reports: every split in an account over a period, sorted and totalled, or every
split matching other choices, with subtotals.

**What it finds.** The search matches *splits*, because an amount, an account, and a
direction belong to one leg of a transaction. Each transaction found is shown whole,
as a register shows it: its date, number, and description, then every leg. The legs
that matched are in the **Amount** column, which the totals add; the others are in
**Other legs**.

- Text, dates, and tags choose transactions. The text matches anything the
  transaction holds, as the register filter does.
- Accounts (any number of them, with their subaccounts), an amount or a range of
  amounts, a direction, and whether they are reconciled choose the splits that match.
  A cleared split is not reconciled until its statement is.
- An amount matches a split's size in either direction: 67 finds both legs of a
  67.00 charge, never check 1067.
- With no account or amount chosen, every leg of each matching transaction
  counts, so the grand total of a balanced book is zero; choose an account (such as
  Expenses) to total spending.

**Groups and totals.** Rows can be grouped by account, month, year, tag,
description, or notes, each with a subtotal, and the groups can nest in the order
you choose: by account, then month within each account, then description within
each month, say. A transaction with two tags appears under both tags but counts once
in the total. Totals are kept per currency and never converted.

**As a report.** The result prints, groups and subtotals included. On the desktop,
**Reports → Transaction Detail…** opens the same window as the Transaction Detail
report.

**Replacing.** A replacement changes one thing in the transactions found:

- A **description** or **notes**: the text found, or the whole field when it contains
  the text.
- A **memo**: only in the splits that match, so choose an account to leave the other
  legs' memos alone.
- A **tag**: renamed, merged into a tag the transaction already has, removed (replace
  with nothing), or added (find nothing).
- An **account**: every matching split in one account moves to another, to
  recategorize a payee, say. It keeps its amount, shares, memo, and planning purpose.
  This changes both accounts' balances and every report, budget, and plan that reads them.

Dates, amounts, and shares are never replaced. You first see a list of every change,
before and after, and choose which to make; they are then made together as one change,
which **Undo** puts back, or not at all. If a listed transaction was changed
meanwhile, nothing is replaced and you are asked to list the changes again.

Some changes are listed but cannot be made, each with its reason:

- A **reconciled** split does not move to another account, because it was agreed with a
  statement. Its description, notes, memo, and tags can still change.
- A split moves only between accounts that hold the same commodity: shares never
  become another fund or cash.
- A transaction cannot end up with a single account, or without a description.
- An entry BreadSched keeps for a receivable is changed from the receivable.

## Scheduled activity

Scheduled transactions support recurrence bounds, weekend adjustment, skipped
occurrences, versions (below), multiple splits, and bounded formulas. Use a new
schedule for a fixed or formula-driven commitment or estimate, and review all split
signs and purposes. If an edit is rejected, the existing schedule is retained; complex
imported definitions remain protected when a simple editor cannot preserve their
structure.

A schedule repeats every so many days, weeks, months, or years (every 4 weeks, every
2 months, every 3 years), on the same weekday of the month, on the last weekday, twice
a month, or once. The day comes from the first due date: a weekly schedule repeats on
that weekday, a monthly one on that day of the month. A schedule made from a recorded
transaction is first due one repeat after it, whatever frequency you choose, unless
you type another date. Any interval GnuCash imports is
an ordinary choice in the editors, so those schedules are edited like any other. An
amount may be a calculation, such as `76.84*1.06`, as in the register; the result is
rounded to the cent.

The schedule editors show first what most schedules need: name, kind, its splits,
and when it repeats. On the desktop the splits are typed on the register's own split
grid, as a transaction's are, and a scenario estimate is edited in that same editor.
Future changes (versions and skipped occurrences) and defaults set
once (projection growth, weekend rule, posting, enter and remind days) are a tab or
a fold away, and a section that holds something says so. Their **Upcoming** list shows the next
occurrences not yet entered, from the day after the last one posted (or from today,
for an estimate or a schedule never posted), each at the amount it will have with
every version applied, and says which kind of version it is (**Changed version**,
**Month version**, **One-time version**). Investment activity is offered only for an
investment or retirement account. The transaction editor likewise keeps tags and
documents on a second tab and shows each split's planning purpose and investment
activity on request ([desktop](guide/desktop.md#scheduled-activity),
[browser](guide/web.md#scheduled-activity)).

### Columns of a list of schedules

Scheduled's three lists (**Upcoming**, **Commitments and account payments**, and
**Estimates**) and the Dashboard's **Pending bills** and **Expected income** offer
the same columns, worded the same way in the desktop and the browser:

| Column | What it shows |
| --- | --- |
| Name (**Item** on the Dashboard, **Schedule** in Upcoming) | The schedule; it always shows, first |
| **Due** (**Next** for a definition) | The date it is next due (several missed dates as a range, each listed below it); *finished* when none is left; in Upcoming, marked *(overdue)* or *(today)* |
| **Due in** | How many days until then, or how many days overdue |
| **Frequency** | How often it recurs, in the schedule's own words |
| **Amount** | What that occurrence moves, with any version in force by then |
| **Monthly** and **Annual** | That amount per month and per year, from its own cycle; blank for a card payment, which follows the card's balance |
| **In the jar** | What of today's cash is already in its [jar](#jars-how-the-pieces-fit-together), as the Dashboard counts it; blank for income |
| **Kind** | Commitment, Estimate, Account payment, or (on the Dashboard) Income |
| **Last paid** and **Last amount** | When the latest transaction counted toward it (entered from it, or matched to it) was dated, and how much it paid; for a card's payment, the latest payment into the card |
| **Paid from** and **Paid to** | The accounts the money leaves and the accounts it goes to |
| **Automatic** | Whether it is entered for you (*account* for a card payment, which follows its account) |
| **Enabled** | Whether the schedule is on |
| **Notes** | The schedule's notes |

Each list shows at first the columns it always has: Pending bills its jar
columns, Upcoming its date, name, kind, frequency, and amount, and a definition list
its kind, frequency, next date, amount, posting, and state (and, on the desktop, a
split's planning purpose). The others are hidden until you show them in that list's
column chooser (on the Dashboard, in its settings), where the arrows move a column
earlier or later. Income has no jar, so Expected income leaves that column out.

### Versions of a scheduled transaction

A **version** is the whole transaction for some of a schedule's occurrences: every
leg, with its account, memo, and amount, typed as a register's splits. A version
can add a leg (a fee that starts next year), leave one out, or change any amount.
There are three kinds:

- **From a date on**: every occurrence from that date, until a later dated version.
- **Every year in a month**: each occurrence in that calendar month, such as a
  heating bill that is higher every January.
- **On one date only**: that single occurrence.

Entering continues from the next occurrence, so a version dated on or before an
occurrence already entered never changes what is posted; it only changes the plan's
record of that date. The schedule editors ask before saving one (see below); the
book API refuses it unless the request confirms it: date it on the next occurrence or
later. Versions saved before then stay as they are.

Versions are layered. An occurrence starts as the schedule's own splits; the latest
dated version in force replaces them; that month's version, if any, applies on top;
and a one-date version on top of both. So a month's version keeps applying after a
later dated version changes the usual amount.

In a projection, a dated version that changes the amounts also restarts growth and
inflation from its date, while a one-date version affects only that occurrence: see
[Growth and planned changes](#growth-and-planned-changes).

An amount may be a **formula**. `base` is the leg's amount in the layer below (in
the column it is typed in, so `base * 1.2` is 20% more in either column), and
`base_total` is the amount the transaction below moved; a leg the layer below did not
have has `base` 0. `base * 1.2` raises a leg by 20%, `base * 650 / base_total` scales
the whole transaction to move 650, and `base + 25` adds 25. A formula schedule's
variables, such as `principal`, may be used too, so a month's adjustment can follow
an amount that changes over time.

### A schedule with formula legs

A schedule whose legs include formulas, such as a loan payment created here or
imported from GnuCash (its `ipmt` and `ppmt` legs computing interest and principal
from `period`), is edited on the same split grid as its versions: every leg's account,
memo, and amount, a formula typed in either amount column and the rest fixed amounts,
with its variables (`principal=320000; rate=0.06`) beside them. A mortgage's escrow is
such a fixed leg: when the escrow changes, type its new amount and change the paying
leg's formula to match, for example from `-(pmt(...)) - 450` to `-(pmt(...)) - 500`.
**Save** is refused while the legs do not balance on the next occurrence to enter,
and the editor says by how much; nothing is balanced for you
([desktop](guide/desktop.md#scheduled-activity),
[browser](guide/web.md#scheduled-activity)).

A new version starts from what the schedule then is: a version from a date as the
legs in force the day before; a month's as every leg `base * 1.0`, so it is the
usual transaction until you type a factor (`base * 1.15` for 15% more that month);
and a one-date version as that occurrence's amounts. A version whose amounts are all
numbers must balance; one with formulas must balance on its first occurrence. Each
version names its date or month once, a dated version starts on or after the
schedule, and a one-date version is on an occurrence that is not also skipped. Edit
versions in the schedule editors' **Future changes** ([desktop](guide/desktop.md#scheduled-activity),
[browser](guide/web.md#scheduled-activity)).

A saved schedule's editor sorts its changes by time. Its main form shows the
**current** transaction: the one the next occurrence to enter will take (the latest
version from a date on or before it, or else the schedule's own legs). A one-date
version or a month's version is never the current one, even on the next occurrence;
it is listed as a change. **Future changes** holds the changes still to come, and
**Earlier changes**, folded away and not counted, holds those already entered: the
versions a later one replaced (and the original legs, "in force until" the day before
the first version), and the one-date versions and skipped dates already past. BreadSched
keeps every earlier change: the plan uses each for the dates it covered.

Change the current transaction and the change starts at the next occurrence: if the
transaction was already in force for an entered occurrence, it stays as the record of
those dates and the change becomes a new version from the next occurrence. An earlier
change can still be edited, re-dated (to extend it into the future, say), or removed.
Saving such a change asks first: it changes the plan's figures for the occurrences
already entered, not the transactions entered for them. A scenario's estimate is never
entered, so its editor lists every change as before.

Books from before schema 16 kept narrower changes: an amount from a date, each leg's
amount from a date, a month's amount, and one date's amount. Opening such a book
(after a backup) keeps each as a version with the same amounts. One thing differs:
a month's amount used to stop applying once a whole-schedule amount change took
effect, and as a version it keeps applying on top of it.

To make a transaction you have recorded repeat, choose **Make Scheduled…** for it in
a register: a new scheduled transaction opens with its splits, repeating monthly
from a month after it, so the one already recorded is not posted again. Change how often it
repeats, and whether it is a commitment or an estimate, before saving
([desktop](guide/desktop.md#scheduled-activity),
[browser](guide/web.md#scheduled-activity)).

For alternate assumptions, add a scenario-only estimate or alter an eligible
baseline schedule within a saved scenario. The original baseline definition stays
intact. A scenario's estimates and changes can be edited or removed later
(**Scenario events…** in the desktop scenario manager, **Edit** and **Remove** in
the browser's scenario events); removing a change to a baseline schedule leaves the
baseline as it is in the book. An invalid exception, such as skipping and overriding the same occurrence,
is rejected without changing the saved scenario.

Imported schedules that BreadSched cannot reproduce safely remain visible but
read-only and are excluded from planning, projection, and posting. Duplicate one
into an independent definition if you want to translate and review it without
altering the imported evidence.

### Review due and missed transactions

Nothing scheduled is posted until you decide
([desktop](guide/desktop.md#review-due-transactions),
[browser](guide/web.md#review-due-transactions)). Due and missed dates are
grouped by schedule with a count and total, and each date has its own choice:

- **Post now** writes that date's transaction;
- **Remind me later**, the default, leaves it due;
- **Never (mark as done)** skips that one date without posting anything.

A schedule with several dates also offers a choice that sets all of them at once.
Applying re-checks every chosen date first: if one was already posted or skipped
elsewhere (another window or the browser), nothing is written
and the review says so instead of posting it twice. The whole batch is one undo
step. Plan-only estimates are never offered for posting.

A schedule can also be reviewed before its date, as in GnuCash
([desktop](guide/desktop.md#enter-or-skip-the-next-occurrence),
[browser](guide/web.md#enter-or-skip-the-next-occurrence)):

- **Enter in advance** (days) lists each occurrence that many days before its
  date, marked *in advance*. A schedule set to post automatically posts it then,
  dated on its own date, as GnuCash's *create in advance* does.
- **Remind in advance** (days) lists each occurrence that many days before its
  date as a *reminder*. A reminder is never posted automatically.
- **Enter Next** and **Skip Next** in Scheduled enter or skip a schedule's next
  occurrence now, however far ahead it is. The transaction keeps the occurrence's
  date, the schedule moves on to the following one, and either can be undone.

Both are kept from a GnuCash import. Each is from 0 to 999 days; anything else is
refused and the schedule is left as it was.

#### Schedules that buy or sell shares

A schedule keeps what each leg is worth, not a number of shares: a payroll
schedule that puts $500.00 into a 401(k) fund each payday buys a different number
of shares each time. When an occurrence is entered, the fund leg's shares are its
amount over the fund's latest price on or before that date, rounded to the fund's
smallest unit. A leg in a foreign-currency account takes its amount from the
exchange rate the same way.

Before entering, BreadSched fetches an [online quote](#online-quotes) for each
such fund that has a quote source and no price as recent as the occurrence. It
then shows **Share prices**: each leg's amount, the price it will use (with its
date and source), and the shares that buys. Type a different share price, or the
number of shares the statement shows, to change it. A fund with no price at all
needs one or the other before it can be entered. A price you type, or the price
that typed shares imply, is saved as that date's price. It is saved in the same
undo step as the transaction.

A schedule set to post automatically fetches quotes first too. If nothing prices
its shares, that date is left due, and the review asks for the price.

To plan a number of shares rather than an amount, write the fund leg's amount (and
the cash leg's) as a formula using `price`, the fund's price per share, or
`shares`, the shares the account holds: `10 * price` sells ten shares, and
`0.1 * shares * price` a tenth of the holding. The schedule needs exactly one leg in
a retirement or investment account that holds a security. When an occurrence is
entered, and in the Plan, `price` is the latest quote on or before its date (never
a later one), so the Plan does not guess where the price is going. In the
Projection, `price` is the scenario's modeled price: the latest quote, growing from
the projection's start at the account's projected return (its own rate, the
scenario's account rate, or the scenario's investment return), and `shares` the
shares the projection holds then. A security with no quote has no `price`, so such
a schedule is left out until it has one.

In the desktop window, what was posted opens next in **Posted transactions**: a
list of what was posted, with the chosen one open in the transaction editor (the
same one as everywhere else), so you can check and correct its accounts, amounts,
tags, and documents. **Save** stores a correction and **Delete…** removes it; both
can be undone. Choosing another transaction in the list, or closing the window, with
a correction not saved asks first: **Save** it, **Discard** it, or **Cancel** to
stay on it. The same holds for the transaction window, and for the FSA claims
window when a claim has changes not saved.

### Credit-card payments

Configure payment behavior on the Credit card account: paid in full or carried
balance, payment day, usual carried-balance payment, and optional **Paid from** Bank
or Cash account. BreadSched then shows the known obligation consistently in
the Dashboard and Scheduled (its definitions and its **Upcoming** list). An explicit
or imported payment schedule takes
precedence. The generated account-linked row is informational and is not posted
automatically.

When you finish reconciling a card statement that still owes something, BreadSched
offers to pay it: the payment opens ready to change (its amount, date, and the
account it is paid from), dated today, for what the statement still owes. Saving
it settles the statement's payment due when it pays the whole statement. A payment
for less asks once for the statement's minimum payment, which the statement keeps:

- At or above the minimum, the payment due is settled, and what is left of the
  statement carries to the next one.
- Below the minimum, the rest of the statement stays due on the due date, in
  Upcoming, the due review, and the Projection. A later payment counts with the first.

When a schedule pays the card, the payment counts toward its next occurrence: the due
review stops offering one that is settled, and offers one only partly paid for what
remains ([desktop](guide/desktop.md#reconcile-a-statement),
[browser](guide/web.md#reconcile-a-statement)).

### Paychecks and pay changes

A paycheck is an ordinary schedule whose gross pay goes into an income account and
whose net reaches a bank or cash account; every other line takes money out of the
gross. **Payroll** ([desktop](guide/desktop.md#paychecks-and-pay-changes),
[browser](guide/web.md#paychecks-and-pay-changes)) reads each such schedule as
of a date and groups its lines:

- **Taxes**: an expense account with “tax” anywhere in its full name, such as
  *Expenses:Taxes:Federal*;
- **Deductions**: any other expense, such as a health insurance premium;
- **Saved**: a retirement, FSA, investment, or other non-cash asset account;
- **Repayments**: a liability, such as a 401(k) loan;
- **Net deposit**: what reaches the bank, so gross minus all of the above.

A **pay change** sets a new gross from a date. Taxes scale with gross unless you
choose otherwise; you may also scale any other line, set it to a new amount, or keep
it. The net deposit takes the difference. The change is saved as a version from
that date, so earlier paychecks, and the Plan and Projection before that date, keep
their amounts. A paycheck already changing after that date, one with formula
amounts, a month version, or a one-date version on or after that date is refused
with a reason, and nothing is written.

A **payroll template** describes one employer's paycheck: the income and deposit
accounts, a usual gross, and each line as a fixed amount or a percentage of gross
(for example 6.2% for Social Security). **Fill from paycheck** describes an existing
paycheck; tax lines become percentages when a percentage reproduces the amount to
the cent. A new paycheck schedule from a template takes a name, first payday, pay
period (weekly, every two weeks, twice a month on the 15th and last day, or monthly),
and optionally a different gross. Templates are kept in the book; each save or
delete is one undo step.

### Create a loan

A new loan takes the amount borrowed, annual rate, term, first payment, loan
account, interest expense account, and payment account. Review the level payment
and the first year of principal/interest allocation before saving. BreadSched
creates one formula schedule and can record the opening liability
([desktop](guide/desktop.md#scheduled-activity)).

The schedule ends with the last payment of the term, so the Plan and Projection stop
taking it from your cash once the loan is repaid. A loan created by an older version
ends the same way. If the payment also covers escrow, that ends with it: schedule the
taxes and insurance you will then pay yourself. To end a loan sooner, give its schedule
its own end.

## Dashboard and near-term cash

The Dashboard is where a book opens. On the desktop it is always the first tab and
cannot be closed or moved; in the browser it is the first view.

**Cash flow over the next N days** charts the cash you will have on hand each day
of the liquidity period (the N in *Needed within N days*). The line starts at
today's cash, less any bill already overdue, then steps down on the date of
each bill and each estimate and up on each scheduled pay; hover over a day for what
moved it. The two largest bills and the next pay are named. A second line shows what is
kept for goals and the reserve: only the cash above it is free. Its lowest day is marked,
which is the day to watch: if the line goes below zero, a bill falls due before the
money to pay it arrives. It uses the same bills, estimates, and pay that *Needed*
counts. A
period longer than about two months is drawn by the week. The chart is not shown
when nothing is scheduled inside the period, and the Dashboard settings can hide
it.

**The bar at the top** is today's cash and what it is for: **Free to spend**, **Needed
in N days**, **Kept for goals**, and the **Reserve**, which add up to all of it. When
they come to more than the cash there is, nothing is free and the heading says how much
is short.

Net worth, Assets, and Debts always cover every asset and liability account in the
book, and Cash always covers every cash-like account, each valued in the reporting
currency as of the Dashboard date; a missing quote makes the affected figure
unavailable. Dashboard groups only arrange accounts into rows for reading: adding,
removing, or rearranging groups never changes those totals, Needed within N days,
Months covered, or the pending bills and income. Selecting a chart parent for a
group includes its descendants in that group's row, except a descendant you put
in another group: that account (with its own descendants) is counted in its own
group and left out of the parent's row, so each account is counted once. The row shows only the group
and the selected account's own valuation note, and hovering over the row lists every
included account, one per line, with its quote date and source where it has one.
Groups are listed in the order you give them. An asset whose linked loan is in the
same group (a loan's linked asset is set on the loan; choosing either one brings the
other into the group) has one row: the asset's value, what its loans owe, its
equity, loan-to-value, and loan end, with each loan named when you hover over the
row. The loan is not a row of its own. A liability's balance, and the total of a
group of liabilities only, is what is owed, so it is under **Owed** rather than
Value or Equity / total.

**Emergency target** is how much would keep the household for the months you choose with
no income, and **Months covered** is how long today's cash would last. Both use
**Monthly needs**: scheduled bills and your estimates, such as groceries and fuel,
whether paid from the bank or charged to a card you pay in full. (A card that carries a
balance counts its usual payment instead of its purchases, so nothing counts twice.)
Clear **Carry in emergency fund** on an account, such as travel, that you would stop
spending on.

When there are no scheduled outgoings or estimates, Emergency target and Months covered say
“No committed outgoings” instead of presenting zero as a measured need or duration.
Add schedules for known commitments and review Dashboard groups before relying on
those figures. The [synthetic sample book](#synthetic-sample-book) provides a
separate place to explore these controls.

After importing a GnuCash book, Dashboard starts without invented groups. Its
Net worth uses imported posted balances, and supported imported schedules
can appear as pending bills. Review the account groups and reporting-currency
quotes before relying on liquid or emergency figures; an unvalued foreign cash
balance makes dependent figures unavailable while the bill list remains visible.
Imported securities use their imported price quotes. When no income is scheduled,
next income says “No scheduled income”. A credit card that owes a balance but has
no payment day or payment schedule is not part of Needed within 30 days; the
Dashboard says so in a “Card payments not set up” note until you configure the
card's payment behavior (see [Credit-card payments](#credit-card-payments)).

Dashboard keeps expected income and committed bills separate. Each bill and each
estimate is a [jar](#jars-how-the-pieces-fit-together), and **In the jar** is what of
current cash is already in it. A jar fills on actual income dates in proportion to
the income received during its cycle. If there is no identified income before the
due date, the jar holds the full amount.

**Needed within N days** is what today's cash must cover: every bill already
overdue, everything already in a bill's or an estimate's jar, and what the bills
and estimates due within the N days still need beyond their jars, less the pay
scheduled in those days. Money in a jar has already been set aside, so pay arriving
later only funds what the jars still lack; it never makes jar money available
again. **Free to spend** is Cash less Needed, less what savings goals keep out, less
the reserve. For example, with rent of 1,800 due on the 30th, half of it in its jar
from the pay of the 1st, and 2,000 of pay due on the 25th, Needed counts the 900 in
the jar; the pay of the 25th covers the other 900. An estimate's past date is not
owed: only its jar, filling for the next occurrence, is kept back.

When a schedule has missed two or more dates, Dashboard shows it once: the missed
date range and count, the total, and how often it recurs (for example “every
month”). Its monthly and annual figures describe the schedule once rather than
repeating per missed date. Each interface can show every missed date and amount.

An overdue bill remains in liquidity until resolved. A paid-in-full card contributes
its balance on the payment date; a carried card contributes the lesser of its
balance and usual payment. Scheduled card purchases remain planning expenses but do
not become immediate cash bills, preventing a purchase and its later payment from
being counted twice.

**In goal jars** shows what your [savings goals](#savings-goals) have set
aside so far, and a **Savings goals** table lists each goal's target date, target,
amount in the jar, what is still to save, and status. Free to spend leaves it out, exactly as it leaves out what is in bills' jars. If a goal's
money is kept in a non-cash account (a brokerage account, say), only the part not
yet moved there is kept out of Free to spend, and the card says how much that is.

**Reimbursements due** shows what payers still owe you on
[reimbursable expenses](#reimbursable-expenses), with the part that is disputed or
past its expected date. It is part of net worth and never of liquidity.
A **Pending reimbursables** table can list each of them, as Pending bills lists
bills: the expense, payer, when it was incurred, when the money is expected (marked
overdue once that date passes), what is still owed, and its status. It is off until
you turn it on.

The Dashboard settings hold everything the Dashboard can be told: on the desktop
they are the **Dashboard** tab of **Edit → Preferences**
([desktop](guide/desktop.md#configure-the-dashboard)), in the browser **Configure
Dashboard** ([browser](guide/web.md#configure-the-dashboard)). They hold the two horizons (how many days of
bills cash must cover, and how many months of outgoings the emergency fund should
last), which items show (the summary figures, the cash-flow chart, account groups, pending bills, expected income, pending reimbursables (off until you turn it on), FSA claims needing attention, and savings goals), the groups and their accounts, and each table's
columns: which show and in what order. All of it is each person's own: when a book is shared with other people,
each arranges the Dashboard as it makes sense to them, starting from the book's
arrangement, and an account's **Dashboard group** set while editing the account is
your own too. The columns are kept in each browser. The printed Dashboard shows the sections
chosen there, each table with the columns it shows until you choose others.

**Pending bills** and **Expected income** can show the same columns as Scheduled's
lists (see [Columns of a list of schedules](#columns-of-a-list-of-schedules)),
so a bill reads the same wherever it is listed.

**Arrange** places and sizes the items
([desktop](guide/desktop.md#arrange-the-dashboard),
[browser](guide/web.md#arrange-the-dashboard)). Each item is a tile on a grid four
columns wide: drag it by its title to move it, drag its corner to make it wider or
taller (up to four columns and eight rows), hide it, or add a hidden one back. A
small item fills a gap a larger one leaves, an item with more than its tile holds
scrolls inside it, and a narrow window or a phone stacks the same items in the same
order. The arrangement is your own, like the rest of these settings, and the
printed Dashboard follows its order.

Dashboard groups accept account-style paths such as `Investments:Plan A`. Generated
headings total their children without double-counting account subtrees. Link an
asset and loan to show equity, loan-to-value, and a bounded repayment date together.
When an account needs a reporting-currency quote, Dashboard marks Net worth (and
that account's group row) unavailable. If a cash-like account needs a quote,
Cash, Free to spend, emergency shortfall, and Months covered are unavailable too.
Account rows identify the missing quote, and each withheld total lists the
balances it leaves out and the quote to add (see [Complete, partial, and unavailable values](#complete-partial-and-unavailable-values)); unaffected bills,
reserves, and income still appear. Every interface and the printed Dashboard share this disclosure.
Adding a direct or inverse pair quote can restore the totals without changing the
ledger.

### Net worth history

Net worth history shows how net worth has moved: assets, debts, and net worth
valued at the end of each week, two weeks, month, quarter, or year, with the change from the
previous period. It uses the same whole-book valuation as the Dashboard's Net
worth, including market prices for securities and exchange rates as they were on
each date. The period containing today is valued on today and marked **to date**;
later periods are not shown, because the ledger has no future balances (use
Projection for those). If an account needs a quote that did not exist on a date,
that point shows no totals and names the account instead of guessing a
conversion, the charts leave it out and say so instead of drawing zero, and the
change on either side of it is left blank (see
[Complete, partial, and unavailable values](#complete-partial-and-unavailable-values)).

Three charts sit above the table. The first draws assets, debts, and net worth as
lines. **What moved net worth** shows, for each period after the first, what came in
above zero, what went out below, and **Changes in value**: prices, exchange rates, and
assets losing value. A transaction counts by what it changed as a whole, so a paycheck
is its take-home pay, and moving money between your own accounts counts as nothing. The
last chart is net worth's composition, with each group of accounts stacked (assets above zero, debts
below) so every column adds up to that period's net worth. A group is a top-level
account tree; when all your assets sit under one **Assets** account (or all your
debts under one **Liabilities** account), its subaccounts are the groups instead,
such as **Assets:Current Assets** and **Assets:Investments**. The seven largest
groups are named and the rest combined as **Other**. Each point also lists the
value of each group. Hover over a chart for exact amounts. Open it from the Dashboard
([desktop](guide/desktop.md#net-worth-history), [browser](guide/web.md#net-worth-history)).

To see why net worth moved, choose a period's change. The drill-down values net
worth at the end of the day before the period and at its end (or today), and lists
every transaction in between that changed it. It shows each transaction's asset and
debt accounts and its effect, converted with the exchange rate applicable on the
transaction's date. **Market and exchange-rate changes** is the rest of the change:
price moves on securities and currencies you already held. When an asset
[loses value over time](#cars-and-household-goods-that-lose-value), that is a line of
its own, **Depreciation**. Postings plus those lines
always equal the change exactly. Transfers between your own accounts, such as
paying a credit card from checking, do not change net worth and are only counted. If
a transaction needs a quote that did not exist on its date, it shows **Missing
quote** and the totals are withheld rather than guessed. The printout and CSV export
carry the same totals as the screen.

## Plan

Choose From, Through, Group by, Show, scenario, and comparison values, then apply
them. These controls are your own for this book, shared between the desktop
application and the browser on the computer that keeps the book; anyone else the
book is shared with keeps their own. **Group by** offers **Week** (Monday through
Sunday), **Two weeks**, **Month**, **Quarter**, and **Year**; a column of weeks is
headed by its first day, and one at either end of the range covers only the days inside
it. Weeks can cover about three years and two weeks about six; a longer range needs a
longer **Group by**. **Show** chooses **Plan**, **Period actual**, **Period variance**,
or **Expected**, described next. To compare assumptions, select a different saved
scenario or Base as the comparison and apply the controls. The comparison shows
amounts for both cases and differences for matching categories, cash-bridge entries,
mortgage requirements, and planning flows; the original scenarios and recorded
actuals remain unchanged.

The first section is a signed spendable-cash bridge. Income and retirement
distributions add cash. Ordinary expenses, retirement saving, benefit funding,
debt principal, and escrow funding use cash. **Charged to cards (paid later)** adds
back spending on a card, which leaves cash only when the card is paid; **Card and
loan payments** is that cash leaving; **Transfers to and from other accounts** is
money moved to or from an account that is not cash (a savings fund, a brokerage
account) with no planning purpose; and **Other cash timing** is whatever is left.
A card with a payment day and a payment account (and no schedule of its own paying
it) is paid in the Plan and in the Projection as its settings say, all of its
balance or its usual payment, from its payment account, so its spending leaves
cash and its debt does not grow without end. A card paid in full accrues no
interest in the Projection. The bridge reconciles to the projected change in
spendable cash. The lowest balance ahead, its date, and the balance at the end start
from the cash you have today and count what is still to come. What is left of an estimate
already begun, and any payment due this month and not yet made, count today; for a range that is over, they are what was planned. Each of its cells opens,
as a category's does, the planned occurrences and recorded transactions it sums,
each by its share of that row; for transfers, card charges, and card and loan
payments, each one names the account its cash moved to or came from (**To
Assets:Brokerage: 500.00**).

Income and expense detail uses familiar positive magnitudes followed by Income less
expenses. Balance-sheet classifications are informational and deliberately have no
mixed grand total. Mortgage cash requirements show the whole payment while the
interest, escrow, principal, and fee components retain their classifications; never
add the whole-payment row to its components.

### How the Plan spreads estimates

An income or expense estimate stands for spending over a stretch of time, not for a
bill on one day. When it repeats less often than **Group by**, the Plan's table shares
it equally among the periods it covers: an estimate of 300 every three months is 300 in
a quarter's column, 100 in each month's, and about 23 in each week's. A yearly one is a
twelfth in each month. A **scheduled payment is never spread**, since you know when it
will be paid: enter one annual bill as a scheduled transaction rather than an estimate.
Transfers you plan as estimates (savings, loan payments) are not spread either.

The four choices in **Show** each answer one question:

| Show | Answers | For an estimate |
|---|---|---|
| **Plan** | What did I set out to spend? | An equal share in each period; spending never changes it |
| **Period actual** | What have I spent? | What was posted in the period |
| **Period variance** | How far off plan am I? | Period actual less Plan: positive means more spent |
| **Expected** | Where will I end up, given what I have spent so far? | What was spent, plus the rest of the estimate shared among the periods still to come |

**Example.** Car repairs are estimated at 300 a quarter, starting January 1. By the
middle of February you have spent 160 in January and 20 so far in February:

| | January | February | March | Quarter |
|---|---|---|---|---|
| Plan | 100 | 100 | 100 | 300 |
| Period actual | 160 | 20 | 0 | 180 |
| Period variance | 60 | (80) | — | |
| Expected | 160 | 70 | 70 | 300 |

January cost 60 more than its share, so Expected leaves 140 of the 300 for the other two
months, 70 each. February's 20 counts toward its 70. The quarter still comes to 300.

- **Overspent.** 320 in January uses up the whole estimate: Expected is 320, 0, and 0,
  and January's variance is 220.
- **Underspent.** 40 in January, once January is over, moves the 60 left forward:
  Expected is 40, 130, and 130.
- **Finished.** When the quarter ends, whatever is left lapses, and Expected is exactly
  what was spent.

**Why spread at all?** If the whole 300 counted on its date, the same household would
see this instead:

| | January | February | March | Quarter |
|---|---|---|---|---|
| Plan on its date | 300 | 0 | 0 | 300 |
| Period actual | 160 | 20 | 0 | 180 |
| Variance | (140) | 20 | — | |

January would look 140 under plan when it was running at more than half again its
share, February would look overspent for buying anything at all, and nothing would say
what the rest of the quarter can bear. Spread, a month's variance says whether that
month ran ahead or behind, and Expected says what is left for the others.

What counts as spending against an estimate is everything posted to its category (or a
category under it) that is not matched to a scheduled payment, so a purchase counts
before you match it. If several estimates cover the same category and period, spending
fills the ones covering the fewest periods first. A purchase you match to an estimate
counts toward that one.
In **Expected**, a scheduled payment counts on its date until it is paid, and a partly
paid one counts what remains.

Above the table, **Cash through the plan** charts the cash at each period's end and the
least on any day of it: what the ledger holds until **Today**, and what the plan expects
after it. The lowest day still to come is marked with its amount and date. The table
opens at the period that holds today, which is underlined; scroll left for earlier ones.

The **opening, ending, and lowest cash**, the projected change, and the figures through
the as-of date still count each estimate whole on its own date, as the Projection does,
so spreading never hides a day when cash runs short (one already begun counts what is
left of it today). The projected change can therefore
differ from the table's total when an estimate reaches past either end of the range.
Open a cell to see each estimate's whole amount, the dates it covers, and which share
the cell shows. Expense Explorer and the printed Plan use the same spread amounts.

### Budget jars

**Budget jars** (**Actions → Budget Jars…** in the desktop Plan, **Budget jars…**
in the browser Plan) shows every jar in
the Plan's range, bundled by account: the expense account of a scheduled payment or
estimate (or, for a payment with no expense, the loan or asset it pays into), and
the account of a savings goal. For each period it lists what was **Filled** from
income, the **Planned** and **Actual** draws, their **Variance** (actual less
planned), what estimates' ended periods left and released (**Lapsed**, in
parentheses when a period was overspent), and the jar's **Level** at the period's
end. Open an account to see each
jar on its own. Each account also has two charts, each with a table of its exact
values beside it: **planned and actual** draws side by side for every period, and
**jar levels**, each jar's level at the end of the range beside its target (the next
planned payment, or a goal's target amount). Hover over a column to see its exact
amount. A level accounts for everything before the range too: every fill, actual
draw, and lapse since the schedule began. A scheduled payment's earlier leftovers (or
overspending) are carried in; an estimate's lapse at the end of each period, so its
level is only what is set aside for its current and coming periods. A period that
ends after today is shown lapsing what it would hold if nothing more were spent.
Every transaction posted to the account counts as an actual
draw, matched or not, so an account's actual is the same as its Plan row, less
anything a savings goal paid for, which draws the goal's jar instead; spending
that could belong to more than one jar in the account is listed as **Unmatched
spending**. Amounts in different currencies
are kept apart. Print
the report from either interface. See
[Jars: how the pieces fit together](#jars-how-the-pieces-fit-together).

### Reporting terms

Plan, Expense Explorer, and printed or exported reports use
these terms with one meaning each. The **as-of date** defaults to today.

| Measure | Time window | Operands and sign | Dated after the as-of date | Shown as **—** or not applicable |
|---|---|---|---|---|
| **Plan** | Every scheduled occurrence dated in the period or horizon, the share of each estimate that falls in it, and what [savings goals paid for](#spending-a-goal) in it | Expected amounts of scheduled occurrences, [shares of estimates](#how-the-plan-spreads-estimates), and payments matched to a goal up to its target, as positive income or expense | Included: it is the plan | Never; zero when nothing is planned |
| **Period actual** | Every posting dated in the period | Recorded splits; refunds reduce it; income and expense are positive magnitudes | Included | Never; zero when nothing is posted |
| **Period variance** | Periods that have started by the as-of date | Period actual less Plan: positive means more spent (expense) or more received (income) | Included, because Period actual includes it | Periods that start after the as-of date |
| **Expected** | The period | Everything posted, plus what scheduled payments and estimates still expect in it | Included | Never; a period that has ended shows its actual |
| **Planned through as-of** | Occurrences dated on or before the as-of date | Planned change in spendable cash (income adds, spending subtracts); each occurrence, estimates too, counts whole on its date | Excluded | Horizons that start after the as-of date |
| **Actual through as-of** | Postings dated on or before the as-of date | Actual change in spendable cash, same signs | Excluded | Horizons that start after the as-of date |
| **Variance** (Plan summary) | Through the as-of date | Actual through as-of less planned through as-of: positive means more cash than planned | Excluded on both sides | Horizons that start after the as-of date |
| **Remaining** (Expense Explorer) | The full period, with optional carry-in | Carry-in plus Plan less actuals posted through the as-of date; negative means overspent | Excluded until that date passes | Future periods, and categories with an unconverted currency |

None of these is a bank balance. A matched occurrence
counts once on each side: its expected amount stays in Plan as it was planned and
the matching transaction counts as actual on its posting date, so the two never add
up to twice the bill. An unresolved occurrence and an estimate both remain in Plan
until their dates, whether or not an actual arrives. Amounts in another currency with
no applicable exchange rate are left out of every measure and named in the currency
note rather than counted as zero (see below).

For example, with nothing planned in September, 40 spent on September 5 and 100
entered ahead for September 25, and an as-of date of September 15, the September
column shows a period actual of 140 and a period variance of 140. The summary shows
planned 0.00, actual (40.00), and variance (40.00) through September 15, and the
detail for the September 25 transaction says it is counted in the period figures
but not through as-of. Because the summary counts occurrences whole on their dates, a bill paid
before its planned date shows as spending ahead of plan until that date passes.
Through-as-of summaries are not applicable, rather than zero, when the whole
horizon starts after the as-of date.

Schedules and transactions in another currency are converted to the reporting
currency before any Plan value is added up. Each currency uses one exchange rate:
the latest one recorded on or before the as-of date. A direct rate (for example
EUR→USD) is preferred; otherwise the reverse rate (USD→EUR) is inverted. A note with
the Plan states the rate, its date, source, and age on the as-of date, and whether
it was inverted. Judge an old rate yourself; BreadSched does not reject it.
Converted amounts are not rounded to cents before they are added up. When no rate
applies, those amounts are **not included in totals**: the note lists each one with
its currency and date rather than counting euros as dollars, and the totals, periods,
and cells they affect are marked partial (see
[Complete, partial, and unavailable values](#complete-partial-and-unavailable-values)).
Add an exchange rate in Accounts to include them.

Open a Plan value to inspect its dated planned occurrences and actual transactions,
including matching status and explanations. Category values show their account
class; planning-flow values identify the flow kind, and mortgage cash requirements
show the whole payment. These details follow the chosen scenario; Base uses the
book's saved Base assumptions. This is a read-only explanation and does not change
the selected Plan or ledger.

### Expense Explorer

Expense Explorer uses the applied Plan horizon, **Group by** period, and scenario,
with estimates [spread](#how-the-plan-spreads-estimates) as in the Plan; changing them changes the periods and planned
amounts it shows. Actuals are recorded transactions, with the same treatment of
refunds and other special flows as Plan. Remaining uses only actuals posted through
the as-of date. Open it from Plan or Reports
([desktop](guide/desktop.md#expense-explorer), [browser](guide/web.md#expense-explorer)).

- **Spending over time** charts every period in the applied Plan range three ways:
  total plan (blue) against actual (orange), actual stacked by your top-level
  expense categories, and each category's share of that period's actual. The
  seven categories with the most actual over the range are named; the rest are
  combined as **Other**, so each column still adds up to the period's actual. A
  table below splits each period's actual across every top-level category. A
  period marked **to date** contains the as-of date, and a rule labelled **As of**
  marks it (or the first **future** period, which shows only what is already
  posted); **missing quote** means a foreign-currency amount could not be converted
  and is left out, and the charts shade from the first such period with a note.
  Hover over a chart for exact amounts and shares. Choosing a period, in a chart or
  the table, makes it the comparison period below. If all your categories sit under
  one **Expenses** account, the split uses its subcategories, and anything posted
  to **Expenses** itself gets its own column.
- **Income over time** follows it with the same charts, periods, markers, and
  notes for income: total planned and actual income per period, split across your
  top-level income categories (or the subcategories of a single **Income** account). Choosing
  a period there also makes it the comparison period; the comparison, category
  trend, and merchants below cover expenses only.
- **Income detail** lists what makes up one income category's total for the chosen
  period: each scheduled occurrence with its planned date and expected amount, and
  each receipt with its date and amount, grouped by payer. A receipt with no
  description is grouped as **Unknown payer**.
- The **Period** comparison shows a plan bar and an actual bar for each category,
  plus exact Plan, Period actual, Period variance, and Remaining values, sorted by
  Period actual, Plan, Period variance, or name.
- **Category trend** charts one category's plan and period actual across all periods
  in the applied Plan range, beside a table of its Plan, Period actual, Period
  variance, Carry in, and Remaining, and stays on that category when you change the
  comparison period or sort order.
- **Merchants — actual only** groups that category's transactions in the comparison
  period, each group with an actual total and its dated transactions.

Category values and section totals come from Plan; category hierarchy rows can
include child accounts, so do not add parent and child rows together. Period
variance may show **—** where actuals are not yet applicable, including future-only periods.
Merchant groups are temporary views of transaction descriptions, trimmed and matched
without regard to case; blank descriptions appear as **Unknown merchant**. They
include refunds in the same actual total. A category plan is never split into
merchant budgets: for example, a plan of 100 and purchases totaling 120 show a
category variance of 20, even if the purchases appear under several merchants.
The explorer does not create or save merchant rules or change the ledger.

Remaining answers how much of the selected full-period expense plan is left after
actuals posted through the as-of date. A refund increases it; overspending shows a
negative amount. Period actual and Period variance still describe the full selected
period, so a future-dated transaction may appear in Period actual before it affects
Remaining (see [Reporting terms](#reporting-terms)). A
future-only period says “Future period.” Foreign-currency amounts use Plan's
converted values; a category with an amount that no exchange rate converts says
“Currency conversion unavailable,” and rollover stops there. Remaining has no
merchant allocation and is a planning comparison, not a bank balance.

Rollover is off by default. **Carry prior periods** adds a completed period's surplus
or deficit to the next selected period. The first period starts with zero carry.
Read the displayed Carry in, Plan, actual through as-of, and Remaining as a period
bridge. A prior unavailable currency period blocks later carry with “Prior period
unavailable”; future periods never provide a carry. Turning it off returns each
period to its own remaining amount. This view choice does not change transactions,
schedules, or saved Plan settings.

## Reports and breadlets

A *breadlet* is a small plug-in that shows or moves a book's information: a report,
an item on the Dashboard, an importer, or an exporter (such as **New GnuCash book**,
which [moves a book to GnuCash](#move-to-gnucash)). Every report breadlet reads
the book through the same book server as the rest of BreadSched, so it shows
exactly what your role in the book allows, and it describes its output once (its
headings, notes, charts and tables) for the desktop, the browser, the command line
and printing to draw alike. A chart is never the only place a number appears: the
table of its exact values is beside it.

The shipped report breadlets, in the spirit of HomeBank's charts:

- **Spending by category** shows where the money went in a range: each top-level
  expense category as its share of a ring, the largest seven named and the rest one
  *Other* slice. A category whose refunds exceed its spending is left out of the
  ring, and the net total is noted below it.
- **Income and spending** puts each month's (or quarter's, or year's) income beside
  its spending, with what was left over. Both are actual posted amounts, so a period
  still under way shows only what has happened so far.
- **Net worth over time**, **Budget jars**, **Tax year** and **Realized gains** are
  the reports of those names, reached the same way.

Every item on the Dashboard is a dashboard breadlet: its own sections (the summary
figures, the cash-flow chart, account groups, pending bills, expected income, pending
reimbursables, FSA claims needing attention, and savings goals) and any other. A
row or figure on it opens what it is (a bill's schedule, a card's payment settings,
the savings goals), and its tables sort by any column. Two more show below them until
you turn them off in the Dashboard settings: **Spending this month** and **Income and
spending** for the last six months. **Spending this month** has a bar for each category
with a mark at a usual month's amount, so a category that is running high stands out. A
usual month is the median of up to six full months before this one, which one large
purchase does not move. Tax withheld from a scheduled paycheck is left out, since it is
taken before the pay arrives; tax you pay yourself is counted. A range that starts before the book's first month
starts with that month. Foreign-currency activity without an exchange rate for its
date is left out of both, and the report says so.

### Add and remove breadlets

Anyone can write a breadlet and publish it as a Python package (a *wheel*, a `.whl`
file) that registers it under the `breadsched.breadlets` entry point. Add one you
trust on the computer that runs BreadSched: **Edit → Preferences → Breadlets → Add
breadlet package…** in the desktop ([desktop](guide/desktop.md#breadlets)), or
`breadsched breadlets add FILE` (`--replace` for a newer version). It is kept for
your computer account and its breadlets appear at once, marked *added*; **Remove**
(or `breadsched breadlets remove NAME`) takes them away. Adding a breadlet runs its
code, as installing a program does, so BreadSched first checks that the package only
adds breadlets: it must be pure Python, keep every file in its own folder, name a
breadlet, and not replace a module BreadSched or Python already uses, and it is
loaded once on its own and kept only if it loads. A package installed into
BreadSched's own Python (with `pip`) is listed as *installed* and removed with
`pip`. The breadlets shipped with BreadSched are *built in* and cannot be removed.
The browser lists every breadlet and added package but never adds one
([browser](guide/web.md#breadlets)), since that would run code on the computer
serving it. A package that fails to load is named, and the rest of BreadSched
carries on. How to reach Reports is in the
[Desktop guide](guide/desktop.md#reports-and-breadlets), the
[Browser guide](guide/web.md#reports-and-breadlets), and
[Run a report](#run-a-report) on the command line.

## Projection and scenarios

Base is the household's current expected plan: the ledger, baseline schedules and
estimates, and Base assumptions. A saved scenario is an alternative over Base, not
a separate ledger or cached forecast. New actuals and unchanged Base schedules
therefore continue to affect it.

To compare an alternative:

1. Create a scenario derived from Base or another scenario.
2. Override only assumptions that differ, such as income growth, inflation, return,
   or an account-specific rate.
3. Add, replace, or suppress scenario events where the alternative changes dated
   activity.
4. Calculate the scenario and compare it with Base or another saved scenario.
5. Inspect warnings and detail rather than relying only on the chart.

The Projection chart shows projected cash, investments, and net worth by month, and
**Other assets** (a home, a car, and other property) when you have any, with
the month the money runs out marked (and, if it comes first, the month savings
goals' set-aside money exceeds cash). **Unfunded** joins it when there are bills that
nothing covers (see [When cash runs short](#when-cash-runs-short)). Comparing with
another scenario adds that
scenario's net worth as another line. Up to five events are marked too: a loan paid off,
a savings goal's date, an account's scenario withdrawals starting, an account
running out, contributions pausing, and investments starting to pay bills. Every event is in its month's hover text. Months whose values leave out an amount in a
currency without an exchange rate are shaded and named under the chart. Hover over
the chart to see every line's exact amount for that month; in the browser, **Chart
values** lists every month, and printing can include them as the optional
**Projection chart values** section.

A second chart, **Year-end balances by account**, shows each projection year's
last month as one column: cash and each investment account stacked above zero,
each debt below, so the column adds up to that year's net worth. The seven
largest balances are named (cash always is) and the rest combined as **Other**.
Hover for each account's exact balance; its values print in the same optional
section. On the desktop, choose **Balances by account** above the chart to see it.

To keep several scenarios in view, open each one's Projection in a tab of its own:
**New tab** on the desktop, where the book remembers its tabs for next time, or
**Open in new tab** in the browser. See the
[Desktop guide](guide/desktop.md#find-your-way-around) and the
[Browser guide](guide/web.md#find-your-way-around).

A child scenario starts as everything its parent is, and keeps following it. It
inherits, through a deterministic, cycle-free scenario chain:

- the parent's assumptions and account-specific rates;
- its dated assumption periods;
- its scenario events: estimates, and changes to and suppressions of baseline
  schedules;
- its retirement drawdowns;
- its savings-goal and expected-reimbursement changes.

That includes everything the parent itself inherits, and later changes to the
parent. Each list names where an inherited item comes from. Changing an item in the
child makes the child's own copy, which replaces the parent's there only; removing
or clearing one leaves it out of the child only (a cleared goal change means the
goal unchanged in the child). **Inherited items…** in the desktop scenario manager,
and the **Left out of this scenario** lists in the browser bring a left-out item
back. Review each effective assumption's source
after changing a parent to see which values a child still inherits.

The Plan and the Projection count
the same things: the Plan is the Projection's own calculation run with no income
growth, inflation, interest, or investment return, and without
[covering months short of cash](#when-cash-runs-short). Both count each schedule's and
estimate's occurrences, each card's payments as its settings make them (sized from
the card's balance on the day), and a scenario's retirement drawdowns; the Plan then
totals them by category and period, beside what was recorded.

Projection advances account state between dated actual, scheduled, estimated, and
one-off events. Months and years are reports of those transitions, not the engine's
clock. A projection that starts in the past (the desktop's Base starts on 1 January)
opens with each account's balance the day before its start, then counts what the book
records from then on as it happened: a payment or a loan paid off by hand, or one
entered ahead for a later date, on its own date. An estimate whose period ended
before today counts what was recorded instead, and a card's payments before today are
those recorded; from today on the plan applies. A transaction already counted as a
scheduled occurrence's actual is counted once.

A holding earns its projected return only on what it holds. One below zero, usually a
withdrawal entered the wrong way or shares sold that were never recorded as bought,
earns nothing, and the notes under the chart name it, so a higher return never lowers
the projection. A planned withdrawal from an investment or retirement account (a
scheduled sale, as a drawdown already does) takes no more than the account holds:
the one that empties it takes what is left and later ones move nothing into cash
(unless [the rule for months short of cash](#when-cash-runs-short) then covers them).
The Plan lists those smaller amounts, and the Projection's summary says when the
account runs out. A recorded transaction counts as entered.

Changing an assumption changes nothing by itself. Set as many as you like, by slider or
by typing the percentage, then choose **Apply** to calculate them together. Applying
changes to a saved scenario tries them out: they are kept only when you save the
scenario. On the desktop, applying changes to Base also saves them in the book, since
Plan and every scenario that inherits from Base follow them; in the browser, **Save Base
assumptions** does that. The Projection summary and scenario comparison use
the same dated calculation.

### Cash runway

Every projection says how long your money lasts: either that it lasts the whole
projection, or the first month with bills that nothing can pay and how many months are
covered before then. While [months short of cash](#when-cash-runs-short) are covered,
that means cash and the investments that may be sold; with the cover turned off, it
means spendable cash alone. It also gives the lowest projected cash and when, and the month any
[retirement drawdown](#retirement-drawdown) empties its account. When you compare
two scenarios, BreadSched says which one's cash lasts longer and by how many months.
The desktop shows this in the notes under the Projection chart, the browser under
**Cash runway**, and the printed Projection in its own section.

### When cash runs short

A household that runs out of cash does not go on investing every month, or borrow
without limit at the interest its savings account pays. So when a month would end with
less than the minimum cash you set, the Projection does what a household would, in this
order:

1. **Contributions pause.** A contribution paid from cash is skipped for that month. One
   taken from a paycheck goes on, because it comes with the pay. Contributions start
   again in the first month with enough cash for them.
2. **Investments are sold**, only as much as the month needs, largest account first.
   Taxable accounts come first. Retirement accounts follow, but only from the date you
   give; without a date they are never used. A home, a car, and other property are never
   sold.
3. **What is still missing is Unfunded.** It is a debt: it counts against net worth and
   grows at the borrowing rate until later cash pays it off.

The notes give the month each of these starts, how much is sold, and the largest
payments in the first short month. Read those first: a projection that runs short sooner
than you expect often has income that is not scheduled, or a bill counted twice (a card
payment and the purchases on it, for example). **Explain** on a month lists each sale,
the tax on it, and each contribution that was paused.

For example, a household has 10,000 in checking and 300,000 invested at 6%. It earns
4,000 a month, spends 5,000, and invests 500. After ten years:

| | Cash | Investments | Net worth |
| --- | ---: | ---: | ---: |
| Not covered | (178,231) | 618,994 | 440,762 |
| Covered | 0 | 392,625 | 392,625 |
| Covered, 15% tax on sales | 0 | 366,121 | 366,121 |

Without the cover, the household seems to earn 6% on money it does not have. Covered,
contributions pause in July 2027 and sales begin in August.

These settings are with the assumptions in Projection, and like them need **Apply**:

- **Pause contributions, then sell** turns the rule on or off. Off, cash goes below
  zero, as the first row shows.
- **Minimum cash** (0 at first) is kept while there is anything to sell. An amount such
  as your emergency target means investments are sold before cash falls below it. When
  nothing is left to sell, the kept cash pays bills before anything is unfunded.
- **Tax on investment sales** and **Tax on retirement withdrawals** (0% at first) are
  the part of each sale that goes in tax. To leave 1,000 after 15% tax, 1,176.48 is
  sold, and the tax counts as an expense. The notes say so while a rate that matters
  is 0%. Use your own estimate: BreadSched does not work out gains or tax brackets.
- **Use retirement accounts from** is the date you can, or want to, begin.
- **Borrowing rate** (10% at first) is what unfunded bills cost a year.

A saved scenario uses its parent's settings until you change them there, and then keeps
all of its own; setting them the same as the parent's again goes back to following it.
Comparing a scenario that covers shortfalls with one that does not compares two
different rules, so keep them the same unless that is what you want to see.

A scenario's own [retirement drawdown](#retirement-drawdown) happens first, and this
covers only what it leaves short. The Plan, the Dashboard, and months already over are
never covered: they show the shortfall itself, so you can see what needs fixing. Older
BreadSched versions ignore these settings, and drop them if they save the scenario or
the Base assumptions.

### Retirement drawdown

A scenario can draw down a retirement or investment account into a cash account,
monthly from a start date, to model living on savings. Choose one method:

- **A fixed yearly amount**, withdrawn in twelve equal monthly parts. By default it
  rises with the scenario's expense inflation on each anniversary of the start, so
  it keeps its spending power; turn that off for a level amount.
- **A yearly share of the balance**, such as 4%, withdrawn as one twelfth of that
  share of the account's projected balance each month. Withdrawals then shrink or
  grow with the account.

An optional end date stops the withdrawals. A drawdown is always an amount of
money; from an account holding a security, the Projection's month detail shows the
shares it sells at the modeled price (see
[Schedules that buy or sell shares](#schedules-that-buy-or-sell-shares)). A withdrawal never takes more than the
account holds; when the money runs out, the projection warns and takes what is left.
A withdrawal from a retirement account shows as a retirement distribution in the
month's detail. Drawdowns belong to the scenario: they are not posted. The Plan of
that scenario counts them too, sized as the Projection sizes them but without
growth or inflation (see [Projection and scenarios](#projection-and-scenarios)). A child scenario has its parent's drawdowns too (see
[Projection and scenarios](#projection-and-scenarios)); editing one there makes the
child's own copy, and removing one leaves it out of the child only. Older BreadSched
versions ignore a scenario's drawdowns and drop them if they save that scenario.

Set drawdowns up from a saved scenario in the
[desktop](guide/desktop.md#plan-and-projection) or
[browser](guide/web.md#plan-and-projection) scenario manager.

### How a projection reconciles

Every projected balance is explained, not estimated from a total. For each month,
and across the whole projection, BreadSched shows four bridges
([desktop](guide/desktop.md#plan-and-projection),
[browser](guide/web.md#plan-and-projection)):

- **Cash**: opening cash, plus the planned events into and out of cash, plus cash
  interest, equals closing cash.
- **Investments**: opening investments, plus planned movements (contributions,
  withdrawals and distributions, reinvested income, fees, rollovers), plus
  investment performance, equals closing investments. An asset that
  [loses value over time](#cars-and-household-goods-that-lose-value) adds a
  **Depreciation** line here and in net worth.
- **Debts**: opening debts, plus principal borrowed less repaid, plus debt
  interest, equals closing debts. Bills that are
  [unfunded](#when-cash-runs-short) are borrowed here, and enter cash to pay them.
- **Net worth**: opening net worth, plus the planned events net of transfers, plus
  cash interest and investment performance, less debt interest, equals closing net
  worth. A contribution leaves cash and enters investments, and a principal payment
  leaves cash and reduces a debt, so those moves cancel here.

Interest and performance are the effects of the scenario's assumptions; the month's
detail lists each account's rate and where it came from. Every bridge ends with
**Unexplained**, which is always zero: the projection refuses to produce a month
whose balances its terms do not explain, so a non-zero value would be a defect to
report.

Amounts in another currency are converted once with the exchange rate known on the
day before the projection starts, the same date used for opening balances. This
applies to schedules, estimates, scenario events, and foreign-currency account
balances. Projection warnings state the rate, its date, source, and age, and whether
it was inverted. When no rate applies, the amount or opening balance is left out of
the projection and listed in the warnings; it is never counted as reporting
currency. The summary figures are then marked partial, and the chart shades the
months from the first one affected (see [Complete, partial, and unavailable values](#complete-partial-and-unavailable-values)). Add an exchange rate in Accounts,
then recalculate, to include it. Scenario comparisons use each scenario's converted
projection, and a difference is marked partial when either scenario is. Compare scenarios
over the same horizon to read month-by-month cash and net-worth differences.

Schedule and scenario events have a growth policy:

- `auto` infers ordinary household behavior;
- `none` keeps the nominal amount fixed;
- `income` applies the income-growth assumption;
- `inflation` applies the expense-inflation assumption.

A schedule with formula legs grows only its fixed legs: a loan payment's escrow grows
(with expense inflation in `auto`) while its interest and principal legs stay as the
loan computes them, and its paying leg (the bank account, or a card it is charged to)
pays the difference, so the payment stays balanced. A leg in a liability account never
grows. A mixed gross-to-net payroll schedule grows as one balanced event under income
growth.

#### Growth and planned changes

Growth and inflation are general assumptions for when nothing better is known. A
future change you enter on a schedule is something you do know about that time, so the
general assumptions move aside for it:

- **From a date on**, when it changes the amounts: growth stops and starts again
  there. The new amounts are projected exactly as you entered them, without the growth
  assumed up to then, and grow again on each anniversary of that date. If rent of
  1,000 grows 3% a year and you enter 1,500 from July 2028, July 2028 is 1,500, and the
  first increase after it is in July 2029.
- **From a date on**, when the amounts stay the same (it is paid from another account,
  or a memo changes): growth carries on as if there were no change.
- **On one date only**: only that occurrence changes, and growth is not restarted. An
  amount entered for it is used exactly; the next occurrence is what it would have been
  anyway. A formula such as `base * 1.2` adjusts the amount as grown by then.
- **Every year in a month**: adjusts the amount as grown by then, and does not restart
  growth.

So enter future amounts as you expect them to be on that date, in that year's money.

## Special household workflows

### Investments and retirement

Classify the split that changes an Investment or Retirement holding as Contribution,
Taxable withdrawal, Retirement distribution, Reinvested dividend, Reinvested
interest, Investment fee, or Retirement rollover. Projection separates these
activities from market performance. A rollover requires two balanced
retirement-context holding legs and does not change total holdings.

Unclassified legacy movements use a compatible directional fallback, but explicit
classification is needed to distinguish income, fees, and rollovers. BreadSched does
not calculate tax.

### Holdings and cost basis

**Holdings and cost basis** lists each security you hold with its shares, what they
cost, their market value at the latest price, and the unrealized gain or loss. Open a
holding to see its lots (each purchase still held, with its cost) and each sale with
what it brought, what the shares sold had cost, and the realized gain; realized gains
are also totalled by year. A chart above the list shows each holding's cost, market
value, and unrealized gain side by side (one chart per currency the holdings cost
in), with the same values in the table. A sale takes the oldest shares first ("first in, first
out") unless the account is set to **Average cost**, where each share sold costs the
average of every share held and each lot gives up the same fraction of itself.
Choose the method in the account's settings (**Cost of shares sold** in the desktop
account editor, **Cost of shares sold** in the browser's Accounts settings); changing it
recalculates every past sale.

Moving shares between your own Investment or Retirement accounts is not a sale:
when a transaction takes shares out of one account and puts the same number of the
same security into another, the shares keep their purchase dates and cost, nothing
is realized, and later sales from the receiving account use that cost. A share split
is a transaction that changes the number of shares with no value on any leg (enter
the new shares at zero value, balanced by a zero amount to any account, such as
Opening Balances); every lot then holds proportionally more (or, for a reverse
split, fewer) shares at the same cost. Each transfer and split is listed with the
holding's lots and sales. On a single day, shares received count before shares sent
or sold; shares moved both ways between the same two accounts on one day cannot be
traced to lots, so they count as a sale and a purchase at their recorded values and
are named. GnuCash records a stock split as a single split that changes shares
with no value; importing adds the zero-value balancing leg in **Equity:Share
splits** (created when first needed), so the shares arrive and the lots scale. That
leg is BreadSched's own: GnuCash write-back never sends it, and re-importing keeps
it.
Nothing is stored: the figures come from the security account's transactions
each time, so correcting a transaction corrects them.

BreadSched says when it cannot be exact rather than guessing. Shares that arrived
with no recorded cost from outside your security accounts (or with no shares already
held to split) count at zero cost and are named; shares moved out beyond what the
account's history bought reach the other account with no cost and are named; shares sold beyond the recorded purchases have no known
cost; and without a price, or with a price in another currency than the cost, there
is no unrealized gain. Open it from **Actions → Holdings and Cost Basis…** in the
desktop Accounts view, or **Holdings and cost basis…** in the browser's Accounts
page.

### Specific lots and realized gains

A sale can name the lots it sells instead of using the account's method ("specific
identification"), for example to sell the shares that cost the most. Choose the
shares to take from each lot held just before the sale; shares you do not assign
are still sold by the account's method, and clearing the choice returns the whole
sale to it. A lot is named by the purchase that opened it, so the choice still
holds after a share split (enter the shares as held at the sale) or after the
shares moved from another of your accounts. If a named lot no longer has the
shares (because an earlier sale took them, for instance), the rest is sold by the
method and the holding names the shortfall. The choice is BreadSched's own: it
survives editing the sale and re-importing it from GnuCash, and it is not written
back to GnuCash.

**Realized gains** lists every sale with what it brought, what the lots it took had
cost (each with its purchase date), the gain, and whether it sold named lots or
used the account's method, with totals by year. Amounts in different currencies are
totalled separately. Choose a year to see only that year's sales, and print the
report. On the desktop use **Choose lots…** and **Realized gains…** in
[Holdings and Cost Basis](guide/desktop.md#choose-the-lots-a-sale-sells), and in the
browser the same buttons in
[Holdings and cost basis](guide/web.md#choose-the-lots-a-sale-sells).

### Tax year

**Tax year** gathers what a calendar year's US return draws on from the book. It
is a summary of your records, not tax advice or a tax form.

- **Realized gains by term.** Each sale's lots are split into short-term and
  long-term: a lot is long-term when it was sold more than a year after it was
  bought (a lot bought on 5 January 2025 is long-term from 6 January 2026). Shares
  moved from another of your accounts keep their purchase date, and a sale that
  [names its lots](#specific-lots-and-realized-gains) uses those lots. A sale with
  both kinds is shown as two lines; its proceeds are shared by shares, to the cent.
  A part whose lots were bought on several dates shows *Various*. Shares sold beyond
  the recorded purchases are named as a problem and left out.
- **Tax-relevant accounts.** Mark the accounts the year should total, such as
  medical expenses or charitable giving; a marked account counts with the accounts
  beneath it. An account GnuCash marks *tax related* is tax-relevant until you change
  it in BreadSched; your choice is kept when you re-import and is not written back.
- **Tax-relevant tags.** Mark tags (for example *Charity*) to total what their
  transactions spent on expenses and received as income.
- **Income by source.** Every income account with activity in the year, with a
  total.

Amounts in different currencies are totalled separately. Open it from **Actions →
Tax Year…** in the desktop [Accounts view](guide/desktop.md#tax-year), or **Tax year…**
in the [browser](guide/web.md#tax-year).

### Escrow

Funding an Escrow account from cash or income is the household expense. A later tax
or insurance payment from escrow draws restricted funds without counting the same
expense again. Vendor credits, refunds to spendable cash, transfers between escrow
accounts, and balance corrections have distinct treatment. Projection leaves a
negative escrow balance visible and warns when an event creates or worsens it.

### FSA and benefit accounts

FSA accounts can hold funding years with election and run-out dates. Benefit
availability is separate from the custodial ledger balance. A funding year can also
record the plan's rules for unused money: a **carryover limit** carries up to that
much of the unused election into the next funding year once the run-out ends (only
the rest is forfeited), and a **grace period** lets services up to its end date be
claimed against the earlier year, choosing the funding year on the claim. A plan may
have either or both; with both, grace-period claims use the earlier year first and
the carryover is what is still unused when the run-out ends. The FSA Dashboard shows
what each year carried in and carried over. Claims can associate
healthcare payments, reimbursements, allocations, refunds, and rejected attempts.
One payment can be on several claims (two visits paid together): each claim then
counts only its part of it, in proportion to what each claim is for, its
allocations' amounts (or, without them, its EOB responsibility), and equally when
neither says. So with allocations of 120 and 180 on a payment of 300, the claims
show 120 and 180 paid, and the totals count the 300 once. A refund shared by claims
is divided the same way. To link exactly part of a payment instead, split the
payment's expense side into one leg per claim in the register (120 and 180 to
Medical, say, against one card payment of 300): every expense leg is offered on its
own, with its account and memo, and each claim links its leg. Splitting the paying
side (two card payments for one 300 expense) still leaves one 300 expense leg.
Once one claim links a leg of a payment, the other legs of that payment are offered
to every other claim, however far its visit is from the payment's date. Paid from
the FSA card, one FSA leg paying several visits counts on each claim as the part
that claim paid.

A claim stays open while its EOB says you owe more than its payments: with 200
paid and reimbursed but an EOB of 300, it is **Partially reimbursed**, not fully,
and needs attention because another bill is expected. Link that bill's payment
when it comes (or correct the EOB), and the claim settles once it is reimbursed.
Use FSA Dashboard to review open and recently closed benefit years and unresolved
claims. Money waiting in an FSA is an FSA asset: net worth, never liquidity.

Mark an FSA as a **dependent care FSA** when it pays for child or dependent care
rather than health care. It follows that plan's rules: only what has been
contributed so far is available (never more than the election), so a large daycare
bill early in the year is paid as payroll contributions arrive and the claim stays
open meanwhile; a claim needs no EOB, so what was paid is what the FSA owes; and
nothing carries over, so a carryover limit is refused. A grace period and a run-out
still apply. The FSA Dashboard marks the account **(dependent care)**.

A claim needs attention when something is left for you to do:

- its figures disagree and it shows **Needs review**;
- the FSA reimbursed more than the claim allows, or, before its EOB is entered, more
  than was paid, and it shows **Over-reimbursed**;
- it was **overpaid**: the provider was paid more than the EOB says you owe, after
  refunds and what a payer covers. Link the provider's refund when it comes, correct
  the EOB, or close the claim if you are not asking for the money back;
- it was reopened, or its EOB was raised after the FSA reimbursed part of it, and
  money is still to be reimbursed;
- no EOB has been entered 30 days after the service;
- money is still to be reimbursed and a funding year it draws on must be claimed
  within 30 days (by its run-out date, or the plan-year end when there is none);
- a reimbursement was rejected and money is still to be reimbursed.

The Dashboard counts these claims, and the FSA Dashboard says why each one needs
attention. Its **Claims report** totals every claim by status, FSA account, funding
year, or provider: what was paid, reimbursed, rejected, and is still to come.

A benefit year's **Used** counts all the FSA money that left the account for that year,
on a claim or not, while a claim's **Reimbursed** counts only the money linked to it. The
FSA Dashboard shows the difference for each year as **Not on a claim** and lists those
transactions under **Used but not on a claim**: open one to see it in the FSA's
register, and link it to its claim. One that needs no claim, such as a plan fee, can
stay listed. The claims report covers every claim you have, so compare the two with its
**Group by** set to **Funding year**.

FSA money moves in several ways, and each is counted once. **Funding** (payroll or
a contribution into the FSA) adds to the account but never changes what the
election lets you spend. A **direct payment** from the FSA card to a provider and a
**reimbursement** from the FSA to your bank account both use the election; a
**provider refund** credited back to the FSA card gives that much back. The FSA
Dashboard's **How used** column shows each part, for example "80.00 paid from the
card; 200.00 reimbursed; 30.00 refunded to the card". The medical expense is counted
where it was charged, whichever way it was paid: a charge on a credit card that you
later pay from the bank, then claim from the FSA, is one expense, and neither the
card payment nor the reimbursement is a second one. In Plan, an FSA account's
funding and spending appear as one net **Benefit funding** row, so the cash bridge
explains every dollar the FSA covered.

When you link a transaction to a claim, BreadSched offers the roles that fit it. A
payment made with the FSA card is **Paid from the FSA card**: the claim records it as
both the healthcare payment and its reimbursement. A provider refund to the FSA card
is **Refunded to the FSA card**: the claim records it as a refund and as money
repaid to the FSA, so the claim is not left over-reimbursed. A charge paid by card or
bank is a **Healthcare payment**, and the money the FSA later sends to your bank is
an **FSA reimbursement**. Linking a payment made with the FSA card as a claim's
healthcare payment in the claims editor links its FSA side too, the same as **Paid
from the FSA card**, and a refund to the card linked as a provider refund likewise
repays the FSA.

**Track as FSA Claim** starts a new claim from a transaction you already recorded,
much as **Track as Reimbursable** starts a reimbursable expense
([desktop](guide/desktop.md#fsa-claims), [browser](guide/web.md#fsa-claims)). The claim editor opens with the
transaction's date as the service date, its description as the provider, and its
spending on expense accounts as the healthcare payment; nothing is saved until you
save the claim. The FSA account and funding year are worked out from the
transaction's accounts:

- a payment made with the FSA card uses that FSA, and is linked as **Paid from the
  FSA card**;
- otherwise, the FSA that your latest earlier claim on the same expense account used;
- otherwise, the only FSA account with a funding year covering the date.

The funding year is the one covering the date; inside a grace period it is the
earlier year. When a transaction spends on several expense accounts, only those
earlier claims used are linked, if that narrows them. A reimbursable expense that
already tracks the same cost becomes **Payer covers part**. Whatever cannot be told
apart (two FSA accounts and no earlier claim, say) is left for you to choose, and a
line under the claim says how each choice was made. A cost already on a claim opens
that claim instead. A transaction that spends nothing on an expense account, such as
an FSA reimbursement to your bank, starts no claim: attach it to its claim in Review.

The FSA Dashboard lists every claim of a benefit year that can still be claimed,
settled or not, so you can tell a claim already filed from a new one, as well as any
older claim still open or needing attention.

An FSA administrator's statement, imported or reconciled, brings FSA transactions
you did not enter yourself. When one clearly belongs on a claim, the FSA Dashboard
lists it under **Proposed claim links** with the claim and the role it takes
(**Paid from the FSA card**, **FSA reimbursement**, or **Refunded to the FSA card**)
and why; untick any that does not belong, then choose **Link Lines** on the desktop
toolbar (**Actions → Link Chosen Statement Lines**) or **Link selected** in the
browser to link the ticked ones. A line is proposed only
when it falls within, or within 30 days of, one of its FSA account's funding years
(from the year's start to the end of its run-out), and only
when exactly one claim fits it with a matching amount, and each claim is proposed at
most once at a time; anything else waits for you in Review. A reimbursement is
proposed once the claim has the payment you made, and a refund to the FSA card even
after the claim is fully reimbursed. A claim whose payments already cover it (what
its EOB says you owe, or before an EOB, any payment) is not proposed another payment.
On the desktop the proposed links shown are those of the claim selected in the
claims table, and the heading counts the other claims that have some. Import and
reconciliation say when proposals are waiting.

Claims change after they are filed. When a corrected EOB arrives, change the
claim's EOB and say why in **EOB change note**: the claim keeps a history of each
change. A lower EOB after the FSA has paid leaves the claim **Over-reimbursed** by
the difference; when you pay that back, record the payment into the FSA account and
link it under **Repaid to the FSA** on the claim's FSA allocation. A repayment
counts against what the FSA reimbursed and gives that much of the year's election
back; it is never counted as payroll funding. A higher EOB reopens a reimbursed
claim for the rest. **Close claim** stops pursuing what is left (the claim shows
**Closed** and what it gave up, and needs no more attention), and **Reopen** takes
it up again; both are kept in the history. See
the [desktop](guide/desktop.md#reimbursable-expenses) and
[browser](guide/web.md#reimbursable-expenses) guides.

### Savings goals

A savings goal is money you want set aside by a date, such as a new roof or a
holiday ([desktop](guide/desktop.md#savings-goals),
[browser](guide/web.md#savings-goals)).
A goal names the account that holds (or will hold) its
money, a target amount, a start date, and a target date. It can also say what the
money is **For**, an expense or an asset account, so that a payment there suggests
the goal.

A goal works like a pending bill. From its start date, each income you receive sets
aside a share of what the goal still needs: that income's share of all the income
expected between the goal's start date and its target date. So by the target date
the whole target is set aside. Twelve equal monthly paychecks toward a 1,200 goal
set aside 100 each. Income that was scheduled but never arrived sets nothing aside.
If no income is scheduled before the target date, the gap is set aside evenly by
day instead.

The goal list is charted too: one column per open goal, labelled with its target
month, with what is set aside, what is still to save, and what has been spent
stacked, so each column reaches the goal's target. **Needed a month** is what is still
to save divided by the months left before the target date, this month counting as one
when the date is in it.

You can add extra money to a goal's jar at any time, for example a bonus. It is set
aside in full on its date, and later income spreads only what is still missing.
Allocations cannot add up to more than the target.

What a goal's jar holds is a claim on part of its account, not the whole account. One savings account can
hold money for several goals and for other purposes, and a goal never creates or
changes transactions. Moving money into the goal's account is an ordinary transfer
you record, never an expense.

The target date is a milestone: nothing is spent then, and the whole target stays
set aside until you spend it. Only goals in the reporting
currency are supported, held in an asset account.

#### Spending a goal

When you pay for what you were saving for, match the payment to the goal. That says
*this is what the money was for*, and the jar goes down by what you spent:

> **In the jar = saved so far − spent so far.**

Money you have spent never has to be saved again, so spending does not restart the
saving.

**Example.** A roof goal of 6,000 is fully saved. You pay the roofer a deposit, then
the final bill:

| | In the jar | Still to save |
|---|---|---|
| Fully saved | 6,000 | 0 |
| Match the 2,000 deposit | 4,000 | 0 |
| Match the final 3,600 | 400 | 0 |
| Close the goal | 0 | – |

The roof cost 5,600, and closing the goal releases the 400 left over. **Free to spend** on
the Dashboard does not move when a goal pays: cash falls by 2,000, and so does the
amount held back for the roof. Until you match the payment, the 2,000 is counted
twice, once as spent and once as still held, so Free to spend is too low by that much.

- **Paying before enough is saved.** With 1,000 saved, a 2,500 payment empties the
  jar, and the other 1,500 comes from your other money, so Free to spend falls by 1,500.
  3,500 is then still to save. In all, the goal still costs you 6,000.
- **Going over the target.** The jar stops at zero, and the goal's status shows how
  far over you went.
- **A refund.** Match it to the goal too, and it goes back in the jar.

**What you can match.** Any part of a payment that bought something: an expense, an
asset such as a car, or a loan paid down. Any account or card may have paid it; it
need not be the account the goal's money is in. Moving the money from savings to
checking is not spending it, and neither is paying the card, so neither can be
matched; if they could, the goal would be drawn twice for one roof. One payment can
be split between a goal and an estimate, and a goal can take as many payments as it
needs.

Match from the payment with **Match to Plan** ([Actuals and planned
occurrences](#actuals-and-planned-occurrences)), where savings goals are listed
after the planned items and are never chosen for you, or from the goal with
**Payments…**, which lists the payments to the account the goal is for. When you say
what a goal is for, it is listed first for payments there.

**How it works with everything else:**

- **Estimates.** A payment matched to a goal does not use up an estimate in the same
  category. Pay 6,000 for the roof out of Home repairs, which also has an estimate of
  300 for the quarter, and the 300 is still there for the leaking tap.
- **Budget jars.** The payment draws the goal's jar, not the category's.
- **Plan.** What a goal paid for counts as planned, up to the goal's target, on the
  day you paid, because saving for it was the plan. The 5,600 roof shows as 5,600
  planned and 5,600 actual, with no variance; if it had cost 6,500, the 500 beyond
  the target would be over plan. So matching a payment changes that month's planned
  figure. Without the match, the whole roof would be over plan.
- **Projection.** It starts from what is left in the jar. If a scenario models the
  purchase, what you have already paid is taken off it.
- **Dashboard.** Only what is left in the jar is kept out of Free to spend.

**Closing a goal** releases whatever is left in its jar. BreadSched never closes a
goal for you, because another bill may still be coming; when the whole target has
been spent, its status suggests it. A payment dated on or before the day the goal
closed can still be matched to it, and you can reopen a closed goal. If you close a
goal without matching any payment, its money is simply released, and Budget jars
counts it as spent that day.

**Deleting a goal** keeps every payment. Payments matched to it go back to waiting for
a match in Review.

#### Goals in scenarios, Projection, and Plan

Goals are pinned: every scenario carries every open goal. A scenario can change a
goal's target amount or target date, or leave the goal out, without changing the goal
itself or any other scenario. The change applies from the goal's start date, as if
the scenario's target had always applied.

A scenario can also model what the goal is for: give a purchase date, on or after
the target date, and the expense or asset account it buys into (a roof repair
expense, say, or a car asset). On that date the scenario moves the target, as that
scenario sets it, out of the goal's account into the purchase account, and from that
month the goal sets nothing aside. What you have already spent from the goal is taken
off the purchase. The purchase shows in the scenario's Plan and
Projection as a one-off; it never posts, is never raised by inflation, and other
scenarios, including Base, are unchanged. Leaving the goal out of a scenario drops
its purchase too.

In **Projection**, each month shows what goals have set aside by its end. The
projection starts from what each goal has actually set aside, then applies the same
rule to the scenario's own projected income, month by month, so a scenario with
more income or a later target sets money aside more slowly. Each goal's target
month appears as a milestone. It says whether the projected cash then covers
everything set aside for goals in cash accounts. If cash covers bills but not goal
money, the projection names the first month that happens. A goal held in a
non-cash account, such as a brokerage account, is compared instead with that
account's projected balance in its target month: the milestone says whether the
balance covers everything goals in that account have set aside. An account left
out of projections has no projected balance, so its goals are listed without a
comparison. The projection CSV export
adds each month's goal money and the cash left after it.

In **Plan**, goals whose target date falls in the range are listed with their
target (as the scenario changes it), what is in the jar, what has been spent, and what
is still to save. Money moved into a goal's account is a transfer, never an expense.

### Reimbursable expenses

A reimbursable expense tracks what you paid out of pocket and what an insurer,
employer, or other payer is expected to send back, without ever rewriting the
expense or counting the reimbursement as new income
([desktop](guide/desktop.md#reimbursable-expenses),
[browser](guide/web.md#reimbursable-expenses)).

#### Two ways to record a reimbursable cost

Money someone owes you back can be recorded in either of two ways, and BreadSched
tracks both. The difference is whether the cost was ever *your* expense.

**As an expense you hope to get back.** Use this when the cost really is yours
until someone agrees to pay: a doctor's bill an insurer may cover in part, a
repair a warranty might refund. You record the payment as usual, to an expense:

| Transaction | Account | Amount |
|---|---|---|
| Clinic visit | Expenses:Medical | +150 |
| | Assets:Checking | −150 |

Then you track it as reimbursable. BreadSched moves what you expect back out of
the expense and into a Receivable account with a transaction of its own, so your
spending shows only what you will really bear. When the insurer pays, record the
check as a credit to the same expense, like a refund (Checking +120,
Expenses:Medical −120), and link it. If the insurer pays less than you hoped, the
rest is simply your expense: write it off and it returns to Expenses:Medical.

**As a charge to a reimbursable expense from the start.** Use this when the cost was never
yours: a hotel your employer will repay, something you bought for a friend. You
record the charge straight to a Receivable account and never touch an expense:

| Transaction | Account | Amount |
|---|---|---|
| Conference hotel | Assets:Receivables:Employer | +100 |
| | Liabilities:Credit Card | −100 |

Your spending and net worth do not change: the card owes 100 more and the employer
owes you 100. Track the charge as reimbursable to give it a payer, an expected date,
and a status; BreadSched posts nothing, because the money is already where it
belongs. The payback credits the same receivable account: if it comes on your
paycheck, give the paycheck a line for it, such as Checking +100 and
Assets:Receivables:Employer −100, rather than counting it as salary. Link that
credit (BreadSched proposes it) and the reimbursable expense is settled. Such a charge is
owed in full; if the payer will not cover part of it, write that part off and
choose the expense account it becomes, since there is no expense to return it to.

Either way, what is owed sits in an account of type **Receivable**, which counts
toward net worth but never toward liquidity, Free to spend, or the emergency fund,
because you cannot spend it yet. Money back is never income. One reimbursable expense can
gather several charges, say every cost on one expense report, when they are repaid
together; a single payback links to one reimbursable expense.

#### How BreadSched holds what is owed

What the payer still owes is held in a **Receivable** account. When you track an
expense, BreadSched moves the amount expected back (or the whole expense, if you
gave no expected amount) out of the expense account and into the reimbursable expense
account. So your spending shows only what you will really bear, and your net worth
includes what is owed. Liquidity, Free to spend, and the emergency fund never count it,
because you cannot spend it yet. Money back moves it out of the receivable account
again; money back beyond what was owed stays a refund in the expense account. A
write-off returns the unpaid balance to the expense. A dispute posts nothing.
BreadSched keeps these moving transactions itself and recomputes them whenever the
reimbursable expense or a linked transaction changes, including after an import; they are
marked in their notes, and editing or deleting one as a transaction, or linking one
to a reimbursable expense or an FSA claim, is refused (change the reimbursable expense instead). You can choose the receivable account, which must have the
**Receivable** type: an Asset account cannot hold one, because its balance would count
as money you can spend. By default BreadSched uses, or creates, a "Reimbursements
Receivable" account under Assets for the expense's currency. An imported GnuCash
reimbursable expense is used only when you choose it.

When money comes back, record it as a credit to the same expense account, as an
ordinary refund, and link it to the reimbursable expense. BreadSched proposes such a credit
for one open reimbursable expense only if all of these hold:

- it is in the same account as the expense, or in the reimbursable expense's own account
  (such as a paycheck line repaying a charge recorded there);
- it is in the same currency as the expense;
- it is dated on or after the expense;
- it is no more than what is still owed.

If a credit could belong to more than one reimbursable expense, it is proposed only when the
payer's name appears in its description. Nothing is linked until you accept. After
an import, and when you reconcile the account a deposit landed in, BreadSched tells
you how many such credits are waiting for review.

Status is always recomputed from the linked splits plus any dispute or write-off,
never stored: open, then partially reimbursed once some money is back, disputed
while a balance remains and a dispute is recorded, written off once you record
giving up on the remainder (even after a partial reimbursement), or settled once the
linked reimbursements cover what is owed (the expected amount, or the whole
expense). Unlinking, disputes, and deleting a reimbursable expense never change your linked
transactions. If an expense you track is also on an FSA claim, the reimbursable expense shows
a warning, so the same cost is not expected back twice.

When an insurer pays part of a bill and the FSA pays the rest, link the two instead:
on the FSA claim, choose the reimbursable expense as the payer that covers part. The claim and
the reimbursable expense then show one allocation of the bill: what the payer pays (the
expected amount, or what it actually paid once that is more), what the FSA covers,
and what is left for you. The FSA share stays zero until you enter the claim's EOB
responsibility, and never exceeds what the payer leaves. If the payer and the EOB
together come to more than was paid (say the insurer paid more than expected), the
claim shows **Needs review**. Nothing is refused or rewritten; adjust the expected
amount or the EOB, or write off the difference. The link is made only on the claim,
never guessed, and changes no transactions; deleting the reimbursable expense removes it.

A GnuCash re-import that
would delete a transaction a reimbursable expense depends on is refused, the same protection
FSA claims already have.

Give a reimbursable expense an **expected by** date and the Plan and Projection expect the
money on that date: what is still owed moves from the receivable account into the
cash account that paid the expense (or, for a card, the account the card is paid
from), so projected cash rises only from the day it is due, and net worth is
unchanged. It is an expectation, never posted; the real reimbursement, once linked,
replaces it. For a charge recorded straight to a reimbursable expense, a scenario that expects
less leaves the rest owed rather than turning it into an expense. A disputed reimbursable expense, one whose expected date has passed, and one
settled or written off are not counted on, so a doubtful reimbursement never shows
as spendable cash.

The Plan's Actual figures for an expense category are your net household cost: what
you bear after reimbursements, and after what is still expected back. Under
**Reimbursable expenses: gross and net cost**, the Plan lists each category whose
cost a reimbursable expense changed in the range, with its gross cost (what was spent),
what was reimbursed or is still expected back, and the net household cost. A
reimbursement is never counted twice: money back only replaces what was already
expected. A write-off stays part of the net cost; when one falls in a later range
than the expense, that range's line says so. Opening a Plan cell shows the same gross
and net cost for that period, and the printed Plan includes the list
([desktop](guide/desktop.md#reimbursable-expenses),
[browser](guide/web.md#reimbursable-expenses)).

A projection scenario can ask "what if the payer pays less, nothing, or later?" for
any reimbursement still expected: it can expect a smaller amount (or nothing) and
move the expected date. Whatever that scenario does not expect back is projected
as written off on the expected date, back into the expense, so its projected
spending and net worth carry the shortfall while other scenarios still expect the
whole amount. Under **Reimbursable expenses: gross and net cost**, each Projection
(and the printed Projection) lists every reimbursement expected in its range with
the gross cost, anything already reimbursed or written off, what the scenario
expects back and when, and the net household cost. Change a scenario's
expectation from the reimbursable expense's **In scenario** row in the
[desktop](guide/desktop.md#reimbursable-expenses) or
[browser](guide/web.md#reimbursable-expenses).

## Import and GnuCash interoperability

BreadSched imports GnuCash SQLite and compressed XML books and preserves source
identifiers where possible. It supports accounts, transactions, commodities, dated
prices, schedules, bounded formulas, reconciliation state, and selected metadata.
Unsupported source details remain visible instead of being silently simplified.
Commodities with the same mnemonic in different namespaces remain distinct during
import and re-import. If a price refers only to an ambiguous mnemonic, inspect its
import warning and resolve the source identifier before relying on that quote.
Imports run as one atomic undo step; a cancelled import writes nothing
([desktop](guide/desktop.md#import-files), [browser](guide/web.md#import-files),
[command line](#import-export-and-gnucash)). On the desktop, undoing a large step
such as an import first says what it undoes (the step's name and how many
transactions, accounts, and other records it removes or puts back) and asks, then
shows its progress.

### Import a date range or chosen accounts

An import of a GnuCash, QIF, or OFX/QFX file can be limited to the transactions
you want:

- **Dates.** Give the first date, the last date, or both. A transaction dated
  outside them is not imported.
- **Accounts.** Choose accounts already in the book. Only transactions with a split
  in one of them, or in an account below one, are imported. A new book has no
  accounts to choose until its first import.

A file you have imported before **starts at the day you last imported it**, so a
regular import brings in only what is new and finishes sooner. A file imported for
the first time takes every date. Choose **All dates** (`--since all` on the command
line) to compare everything again.

What is outside the limit is left exactly as the book has it:

- it is not added, and a change made to it in GnuCash is not brought in;
- it is never mistaken for a transaction deleted in GnuCash. A transaction you did
  delete in GnuCash is still removed here, whatever its date.

So after editing or reconciling **older** transactions in GnuCash, import with all
dates. The summary says what the import was limited to and how many transactions in
the file it left alone.

Accounts, securities, prices, and scheduled transactions are always imported in
full. Asking to include possible duplicates compares every date, since the rows
held back came from an earlier import. A CSV statement has no date limit: its
preview already marks the rows imported before.

Every import ends with a summary. **Skipped records by reason** gives one line per
reason, most frequent first, with how many records it stopped and the first few of
them, for example *4 x only one split, with no value (for example "Coffee",
"Lunch", "Fuel", and 1 more)*. Warnings that are not about one skipped record
(such as a guessed number format) follow on their own, and **No problems found**
means neither kind occurred.

Re-import updates source-owned data and removes source transactions that have
disappeared. A deleted source transaction still referenced by a BreadSched
reconciliation or FSA claim is retained and reported for review, and one that is
reconciled is held for your decision (see
[Review GnuCash changes to reconciled transactions](#review-gnucash-changes-to-reconciled-transactions)).
Local planning
decisions are not overwritten by source refreshes. BreadSched does not connect to
banks itself; see [Bank downloads through AqBanking](#bank-downloads-through-aqbanking).

A GnuCash schedule keeps the date of the last occurrence GnuCash entered (by
**Since Last Run** or **Create transactions**), and each transaction it entered names
its schedule. BreadSched imports both, so an occurrence GnuCash already entered is
neither due nor upcoming again, and the Plan shows it matched by that transaction.
These transactions are settled history and never appear in Review. Importing the GnuCash book again adds any that are
missing without changing anything you set in BreadSched. An occurrence you entered by hand
in GnuCash, without its schedule, is not linked to it, as in GnuCash, where Since
Last Run would still offer it.

GnuCash has no twice-a-month rule: its editor saves one as two monthly rules (the
1st and the 15th, say, or a day and the month's end). BreadSched imports such a pair
as twice a month, to plan and post like any other schedule; any other set of
several rules is kept as GnuCash had it, to inspect but not to plan or post. A
reconciled split's reconcile date comes with it, unless you reconciled the split in
BreadSched, whose date it keeps. The kind of a schedule (estimate or commitment) is
BreadSched's own, so importing the book again keeps the one you chose.

GnuCash books saved as SQLite by GnuCash before 2.6.10 stored each date as local
midnight in UTC. BreadSched reads those dates as the calendar day you entered,
including in time zones ahead of UTC, where an earlier BreadSched placed them a day
early; importing such a book again moves those transactions to their correct date.

### Keep GnuCash and BreadSched side by side

Because import is one-way, choose one application as the ledger of record for
each period rather than recording the same activity in both.

**While GnuCash remains the ledger of record:**

- Enter, edit, and delete transactions in GnuCash, then re-import. For an imported
  transaction with no split reconciled in BreadSched, re-import restores
  GnuCash's date, description, number, accounts, amounts, memos, and reconcile
  state. A BreadSched edit to those facts does not survive; the import summary
  counts the transaction as refreshed.
- You may reconcile statements in either application. A split reconciled in
  BreadSched keeps its Reconciled state and statement date across re-import, even
  though GnuCash still shows it unreconciled.
- If GnuCash changes a transaction that has a split reconciled in BreadSched,
  re-import leaves the transaction unchanged and holds the GnuCash version for
  review (see below). Changes to its date, description, number, or currency, or
  to a reconciled split's account, amount, quantity, memo, or action, are held.
  Changes confined to its other splits apply normally.
- Change an imported account's name, parent, hidden state, or other fields freely;
  re-import keeps your changes (see [Organize and edit accounts](#organize-and-edit-accounts)).
- Use BreadSched for planning work: account types and Dashboard groups, Plan
  matches and rejections, split planning/FSA/investment classifications, FSA
  claims, estimates, scenarios, and schedule planning timelines. These survive
  re-import.
- Each transaction and account has one note. The first import fills it with
  GnuCash's notes; after that it is yours. A re-import brings GnuCash's new notes
  only while you have not edited the note in BreadSched. If you both changed it,
  BreadSched keeps your note and the import summary says how many notes it kept.
  Write-back sends transaction notes to GnuCash (next section).
- Do not post schedules or add transactions in BreadSched for activity you also
  record in GnuCash, unless you write them back (next section). BreadSched-created
  transactions are otherwise never written to GnuCash and are never removed by
  re-import, so recording the same activity in both produces duplicates.

**To make BreadSched the ledger of record:** re-import once from the final
GnuCash book, verify and back up the BreadSched book, and from then on record
activity only in BreadSched. Keep the GnuCash file as a read-only archive;
importing a later GnuCash copy would restore GnuCash's values over any imported
unreconciled transactions you have since edited.

### Write changes back to a GnuCash book

BreadSched can write your changes back to the GnuCash book you imported, whether it
is saved as SQLite or as XML (GnuCash's default, compressed or not)
([desktop](guide/desktop.md#write-changes-back-to-gnucash),
[browser](guide/web.md#write-changes-back-to-gnucash),
[command line](#import-export-and-gnucash)). Close the book in
GnuCash first. The preview lists, for each transaction, exactly what would be
written:

- transactions you entered in BreadSched, with any number of splits, when every
  account exists in GnuCash and the transaction is in a currency the book has (a
  split in a security or foreign-currency account keeps its own quantity);
- edits to transactions that came from GnuCash: date, description, number, notes,
  split memos and actions, amounts, accounts, and added or removed splits;
- transactions you deleted in BreadSched, which are deleted in GnuCash too, with
  their notes and other details; and
- reconcile marks you set in BreadSched.

A transaction GnuCash has reconciled only takes reconcile marks and notes: other edits to it,
and deleting it, are listed as not written, as is a transaction in a GnuCash lot
(investment lots). Anything else that cannot be written is listed too, with the
reason. Nothing is written until you choose which transactions to write.

BreadSched refuses if GnuCash has the book open or if the book changed since you
last imported it; import it again first. Before writing it copies the book to a
backup folder next to your BreadSched book (keeping 10 backups unless you choose
another number) and writes everything in one step. An XML book is rewritten only
where a chosen transaction changes; the rest of the file stays exactly as GnuCash
wrote it. BreadSched then reads the book back to confirm GnuCash will see exactly
what you have, and restores the copy if anything fails. Changes you did not choose
stay as they are in BreadSched and are offered again next time. Each release is
tested by opening written books in GnuCash itself.

### Move to GnuCash

To switch from BreadSched to GnuCash, write the book as a new GnuCash book
([desktop](guide/desktop.md#move-to-gnucash), [browser](guide/web.md#move-to-gnucash),
[command line](#import-export-and-gnucash)). It is written as GnuCash writes its own
books (compressed XML), so GnuCash opens it with **File → Open**, and it holds
everything GnuCash has a place for:

- every account, with its type, currency or security, code, description, notes, and
  whether it is a placeholder or hidden, and anything else GnuCash kept on an
  account you imported from it;
- every currency and security, with its exchange and quote source, and every price;
- every transaction, with its number, dates, description, notes, a linked document,
  and each split's memo, action, amount, quantity, and reconcile mark and date; and
- every scheduled transaction, with how often it repeats, its start, end or count,
  the last date entered, whether it is enabled or entered automatically, its advance
  and reminder days, and each split's account, memo, and amount or formula.

What GnuCash has no place for is left out, and BreadSched lists it, with how much of
it this book has, when it writes the file: the plan and its matches, jars, scenarios,
savings goals, FSA claims, reimbursable expenses, the Dashboard, tags, a card's
payment settings or a loan's terms, how an asset loses value, each account's kind and
planning settings,
reconciliation statements, and a schedule's future changes (GnuCash gets the amounts
in force at its next date) and skipped dates. An estimate becomes a disabled
scheduled transaction named "(estimate)", which GnuCash keeps but never enters. A
book that came from GnuCash goes back with GnuCash's own identities for every
account and transaction. Only the book's owner may write it, and your BreadSched
book is not changed; keep it until you are settled in GnuCash.

The new book imports back into BreadSched like any GnuCash book, so you can also
keep working in GnuCash and bring what you enter there back: imported into the
BreadSched book it came from, every account, transaction, and schedule it had is
recognized as unchanged (a reconciled transaction is not held for review), what you
entered in GnuCash is added, and each estimate comes back as that estimate, under
its own name, with its future changes and skipped dates. Imported into a new book,
the "(estimate)" schedules become estimates again.

### Review GnuCash changes to reconciled transactions

When re-import holds GnuCash changes, the import summary reports how many, and each
desktop and the browser offer the review
([desktop](guide/desktop.md#review-held-gnucash-changes),
[browser](guide/web.md#review-held-gnucash-changes)). Each row lists the
transaction and what GnuCash changed:

- **Keep BreadSched version** leaves the transaction as reconciled. That GnuCash
  version is not raised again; a later, different GnuCash change is.
- **Use GnuCash version** applies the change, keeping your notes, Plan
  links, and classifications. A split in a completed BreadSched statement stays
  Reconciled when its account and amount are unchanged. If GnuCash would change
  that split's account or amount, or remove it, the row names the statement
  instead of offering this choice: reopen that statement first.
- **Decide later**, the default, asks again next time.

A transaction deleted in GnuCash is held the same way when any of its splits is
reconciled, whether you reconciled it in GnuCash or in BreadSched. Its row says
**Deleted in GnuCash**, and the choices read **Keep the transaction** (not asked
again while GnuCash still lacks it), **Delete it here too**, and **Decide later**.
Deleting is refused while a BreadSched reconciliation, FSA claim, or reimbursable expense
refers to the transaction; the row names what still uses it. An unreconciled
transaction deleted in GnuCash is still removed on re-import, as before.

Applying commits all rows as one undo step; nothing is written if any row is
refused.

### QIF and OFX statements

QIF and OFX/QFX imports infer decimal and date conventions from whole-file evidence;
when a format is ambiguous, choose an explicit override. Import problems are
reported per record when safe recovery is possible: a row whose date or amount
cannot be read is skipped and listed, and the rest of the file is imported. An
OFX/QFX file that holds statements for several accounts (a download of "all
accounts") imports each statement into its own account, in its own currency. A QIF
export's lists of categories and classes are passed over: categories are created as
the transactions that use them are read. Re-importing a QIF or OFX/QFX
statement refreshes only the statement account's side of each transaction. A
category you chose or split after the first import is kept. If the bank corrects an
amount, a single category follows the new amount. A transaction you split across
several categories is left unchanged, with a warning to review it.

A QIF or OFX/QFX bank or card statement can repeat what is already in the account: a
payment you typed in, a CSV statement you imported, or the same activity downloaded
again under a different bank identifier. A new statement row is therefore held back
as a **possible duplicate** when the account already has a transaction from
elsewhere on the same date for the same amount. Each existing transaction answers
for one row, so two identical payments on one day are held back only as often as the
book already has them, and the statement's own transactions never count. The import
summary says how many were held back; import again with **Include possible
duplicates** (`--include-duplicates` on the command line) to add them. QIF
investment records are not checked.

An OFX/QFX file from a brokerage imports its transactions too. BreadSched creates
an account under **Assets** named for the brokerage and account number, with a
**Cash** account and one account per security you traded (using a security already
in your book when the ticker matches). Purchases and sales move units and cash,
with commissions and fees in **Expenses:Investment Fees**; reinvested dividends add
units from **Income:Investment Income**; dividends, interest, and cash deposits or
withdrawals post to cash. Gains are not calculated: a sale is recorded at its
proceeds.

Some brokerage activity is not imported, and is not planned for now: option
purchases, sales, exercises, assignments, and expiries; transfers of shares in or
out; stock splits; return of capital; margin interest; and cash or share moves
between a brokerage account's sub-accounts. Each such record is listed in the import
summary under **Skipped records by reason** with its date and the brokerage's
description (for example *"A stock split is not imported; enter it yourself"*),
and a later import of the same file reports it as repeated rather than new. Enter
these yourself in the brokerage's accounts.

A QIF export with investment accounts (Quicken types **Invst** or **Port**) is
imported the same way: each becomes an account under **Assets** with **Cash** and
one account per security, using the export's security list for tickers. Buys,
sells, reinvested and cash dividends, interest, capital-gain distributions,
miscellaneous income and expenses, and cash transfers are imported; a **BuyX**,
**DivX**, or other "X" action moves the money through the named account (for
example **[Checking]**). Transfers to an investment account from a bank register go
to its **Cash** account. Share transfers (**ShrsIn**/**ShrsOut**), stock splits
(**StkSplit**), employee stock option grants, vesting, exercises, and expiries,
option trades, and reminders are not imported; each is listed as skipped in the
same way, for you to enter yourself.

When a QIF export contains several accounts, each transfer between them appears in
both registers. BreadSched imports it once: the copy with the same date and
opposite amount in the other account is matched and not imported again (an
investment account's record is the one kept), and the import summary says how
many copies were matched. A transfer whose other side is not in the file is
imported as usual. A transfer names its other account only by name, so BreadSched
uses the type the file declares for that name, wherever in the file that is, or
else the account an earlier QIF import made under that name: a payment from
Checking to `[Card]` reaches the credit card named Card. Only a name found in
neither place becomes a new bank account.

### Import a CSV statement

Most banks and card issuers can export a statement as CSV, but every layout
differs, so BreadSched asks which columns hold which facts rather than guessing
([desktop](guide/desktop.md#import-a-csv-statement),
[browser](guide/web.md#import-a-csv-statement)). Choose the account the
statement belongs to, then map the date column and either one signed amount column
(negative for money out, or for a card charge) or separate debit and credit
columns. A description and memo column are optional.

Always preview first. The preview lists every row with its status:

- **new** rows will be imported;
- **imported** rows are already in the book from an earlier import of the same
  rows and are left exactly as they are, including any category you chose since;
- **possible duplicate** rows match a transaction already in that account on the
  same date and amount, for example one you typed in or imported from OFX. They
  are held back unless you include them;
- **possible transfer** rows look like the other side of a transfer already
  imported from another account's statement: the opposite amount, within three
  days, still posted against **Uncategorized CSV** or **Uncategorized OFX**. The
  reason names that account and date. Linking possible transfers turns each pair
  into one transfer between the two accounts; otherwise the row is imported as new
  and the other transaction is left as it is. A transaction you have categorized is
  never offered;
- **invalid** rows give the line number and the reason, such as a date or amount
  that cannot be read, and are skipped.

The file's encoding (UTF-8 or Windows-1252), delimiter, date order, and decimal
convention are detected from the whole file and shown in the preview. If every date
could be read either day-first or month-first, the preview stops and asks you to
choose. You can override detection, and invert the sign for exports that show money
out as a positive number. The whole import is one undo step. New rows are posted
against **Uncategorized CSV** under Expenses or Income for you to categorize. Two
identical rows on the same day remain two transactions.

Two more columns are optional. A **category** column posts each row to an account
you already have, named by its full name such as `Expenses:Groceries`, or by its own
name when no other account shares it; a row whose category names no account, or
several, is invalid and says so, and an empty cell uses **Uncategorized CSV**. A row
with a category is not offered as a possible transfer. A **currency** column must
match the account's currency; a row in another currency is invalid rather than
imported at the wrong value. BreadSched never creates accounts or currencies from
these columns. Re-importing a
row already imported leaves it untouched even if its category cell has changed.

A statement that splits one charge across several categories, such as a warehouse
store receipt or a payroll deposit, can be mapped with **split columns** instead of
one category column: a category column and an amount column for each split. Each
filled pair becomes one split of the transaction, its amount written in the same
sign as the row's amount (an export that shows money out as positive is inverted,
splits included). The filled splits must add up exactly to the row's amount; if
they do not, or a pair has a category without an amount (or the reverse), or a
category names no account, the row is invalid and the preview says why. BreadSched
never adds a balancing split. A row with no filled pair uses **Uncategorized CSV**,
and a split row is not offered as a possible transfer.

### Bank downloads through AqBanking

BreadSched does not connect to banks directly, and does not bundle AqBanking (the
online-banking library GnuCash uses). AqBanking mainly serves German and other
European banks through FinTS/HBCI and EBICS; its United States route, OFX Direct
Connect, is being withdrawn by major banks. If your bank works with AqBanking, set
it up with AqBanking's own tools, which keep your bank login, PIN, and TAN
handling, then download a statement and export it as CSV:

```bash
aqbanking-cli request --transactions -c statement.ctx --fromdate=20260901
aqbanking-cli export -c statement.ctx --exporter=csv --profile=default -o statement.csv
```

Import `statement.csv` as a [CSV statement](#import-a-csv-statement) into the
matching account, choosing the **date** column for the date, **value_value** for
the amount, **remoteName** for the description, and **purpose** for the memo. The
preview and duplicate review work as for any CSV statement, so downloading
overlapping days again adds nothing twice.

### Categorization rules

Imported transactions start in **Uncategorized CSV** or **Uncategorized OFX**. A
categorization rule proposes a category for them, matched by description: case,
punctuation, and any word containing a digit are ignored, so "CORNER GROCER #1234"
and "Corner Grocer 0987" both match a rule made from either, and matching is exact
after that, never a guess ([desktop](guide/desktop.md#categorization-rules),
[browser](guide/web.md#categorization-rules)). Rules are ordered: the first rule
that matches decides, and proposals name any later rule that would have chosen
differently so you can reorder them. Only transactions still on those placeholders
are ever proposed, so a category you chose yourself is never replaced, and a
transaction split across several placeholder lines is left for you. Nothing changes
until you accept, and accepting is one undo step.

A transaction's description is its only name, as in GnuCash.

## Print, export, and inspect

Dashboard, Plan, and Projection print what the view shows, with the controls and
calculation already applied. The desktop prints through the system print dialog,
for a printer, a preview, or a PDF file, and can also open the same report in your
web browser; the browser interface prints its page
([desktop](guide/desktop.md#print-and-export), [browser](guide/web.md#print)).
Plan printing leads with the cash outlook and omits the private book path.
Optional category detail begins on a new page. Transactions
can be exported, and Projection exposes its dated state and explanations in its
supported outputs.

## Protect and recover a book

Native books use the `.breadsched` suffix and SQLite storage. The application
version and the separate native schema version appear in the version output and
Verify diagnostics. Regularly:

- **back up** the book: an independent verified backup (linked documents live in
  the attachment folder beside the book, which a book backup does not include);
- **verify** it: SQLite integrity and financial relationships such as balanced
  transactions, valid references, precision, scheduled realization, and
  reconciliation consistency;
- when needed, **restore** a backup as a new book: the backup is verified and
  written to a different path, never over the open live book.

After you upgrade to a version with a newer native schema, a book from the previous
schema is migrated the first time it is opened for writing: the desktop and browser
do this when they open it, and on the command line `breadsched migrate` does it. A
verified backup of the old book is written next to it first (for a book the
Flatpak reaches only through the file chooser, in BreadSched's data folder; see
[Install on Linux](guide/desktop.md#install-on-linux)), and the desktop
application says where. A large book can take several seconds to upgrade; the
desktop window says that it is upgrading the book while it works, and the notice
that follows comes up in front of the window. Anything else waiting at start-up,
such as GnuCash changes to review or schedules that are due, follows once you close
the notice, one window at a time. Read-only commands never migrate; they ask you to migrate
instead.

See [desktop](guide/desktop.md#protect-and-recover-a-book) and
[command line](#create-check-and-recover-a-book).

A writable book has a sidecar lock. A second process may open it read-only but
cannot become a competing writer. A lock whose
process is certainly gone is replaced by itself. When that cannot be checked (the lock
is from another computer, say), BreadSched says where the lock file is; if you are
certain the other process no longer runs, remove that file, or choose **Remove lock and
open** on the desktop. A read-only open, each browser page, and each
desktop projection works from a copy of the book taken when it starts, so what it
shows belongs to one saved state even if another window saves meanwhile; the next
read shows the save.

Do not keep the only copy of a book in a synchronization location that is unsafe for
SQLite. BreadSched warns about recognized OneDrive, iCloud Drive, Dropbox, and Google
Drive roots. Keep independent backups on separate storage.

## Troubleshooting

- If a book opens read-only, check whether another BreadSched process has it open and
  inspect the lock information before assuming the lock is stale.
- If imported values or dates are ambiguous, rerun the import with an explicit
  decimal or date-order choice instead of editing many misread transactions.
- If Plan and actuals disagree, open value detail and the actual-resolution queue.
  Check dates, account types, explicit split purposes, and occurrence matches.
- If Projection warns that a period does not reconcile, inspect its opening state,
  dated events, accruals, and closing state. BreadSched refuses to hide that error.
- Before reporting a problem, run Verify and record the BreadSched version. Never
  attach an unsanitized financial book to a public issue.

Each interface part ends with its own troubleshooting notes.
