# BreadSched changelog

What each release changed for the people using it, newest first. Unfinished work
is in [`ROADMAP.md`](ROADMAP.md); how the application is built is in
[`DESIGN.md`](DESIGN.md). The record starts at the first beta: the alpha series
(0.2.0a1 through 0.2.0a321) is kept only in the repository's history and its
GitHub releases.

## Unreleased

- **Security: another device can no longer open a file outside the book's document
  folders.** A transaction could link a file anywhere on the book's computer: a link
  made on the desktop, or the link an imported GnuCash book carries, which an editor
  could supply by importing a file of their own. The shared server sent that file to
  anyone allowed to read the book, so a signed-in user could read any file the
  server's account could. A device elsewhere is now sent a document only from the
  attachment folder, or from the GnuCash linked-files folder once you have chosen
  one; other links still open on the book's own computer. If you share a book with
  people you do not fully trust, upgrade.
- **Financial correction: an OFX/QFX file of several accounts imports each into its
  own account.** Every transaction in such a file used to go into the first account
  it named. A file imported that way has to be put right by hand: delete the
  misplaced transactions and import the file again.
- **Financial correction: a QIF transfer reaches the card it names.** A transfer to
  a credit card or cash account written before that account's own register, or in
  another file, created a second bank account of the same name, and the payment
  never reached the card. It now goes to the account the file declares, or the one
  an earlier QIF import made. An account duplicated that way is not merged: move its
  transactions to the real account and delete it.
- **A QIF export that lists its categories imports.** A category or class list was
  read as transactions, and a category's description as a date, so the whole file
  was refused when the date order was detected. Lists are now passed over, and a
  date that cannot be read skips only its own row.
- **The desktop Projection has the Plan's scenario commands.** New Scenario, Manage
  Scenarios, Add Estimate, Alter, and Suppress are now toolbar icons and **Actions**
  menu items in Projection too, and act on the scenario it shows. Before, only
  Manage Scenarios was there, and only on the menu. In both views, Suppress Baseline
  Schedule's menu shortcut is now **U**, so Projection's Save Scenario keeps **S**.

## 2027.1.1.0

The first stable release, published as a full GitHub release rather than a
pre-release. Its Windows installer and Linux packages are still not code-signed, so
check them against `SHA256SUMS`.

The native schema stays 17, so a book opened with 2026.12.31.0 needs no upgrade.

- **BreadSched is no longer a beta.** Releases from this one on are published as
  stable, and software centres list them as stable.
- **The schedule editor sorts a schedule's changes by time.** Its main form now shows the
  transaction the next occurrence will take, not the schedule's original amounts. **Future
  changes** lists and counts only the changes still to come. A closed **Earlier changes**
  section holds the ones already entered: the original amounts, versions a later one
  replaced, and past one-date versions and skipped dates. The plan still uses every
  earlier change for the dates it covered. On the desktop and in the browser.
- **A new amount starts at the next occurrence.** If the transaction shown was already in
  force for an entered occurrence, editing it adds a version from the next occurrence.
  The entered months keep their amounts in the plan.
- **Earlier changes stay editable, and saving asks first.** Editing, moving, or removing
  an earlier change, or adding a version dated on an entered occurrence, changes the
  plan's figures for those dates. Transactions already entered stay as they are. A
  version of any kind can now be moved to another date or month, for example to extend an
  earlier change into the future. Adding a version dated on an entered occurrence used to
  be refused.

## 2026.12.31.0

The twenty-sixth beta, published as a GitHub pre-release; its Windows installer and
Linux packages are not code-signed, so check them against `SHA256SUMS`.

The native schema stays 17, so a book opened with 2026.12.30.0 needs no upgrade.

- **A projection no longer lets cash fall without end while investments grow.** In a month
  short of cash, contributions paid from cash pause, then investments are sold (taxable
  accounts first, retirement accounts only from a date you give), and what is still
  missing shows as **Unfunded**, a debt that grows at a borrowing rate. The notes say when
  each starts, when the money runs out, and the largest payments behind it. Set the
  minimum cash, tax on sales, and borrowing rate, or turn it off, for Base or any scenario.
  This is on for every projection, so one that ran short before now shows a lower net
  worth. The Plan and Dashboard still show the shortfall itself. See **When cash runs
  short** in the User Guide.
- **Projection waits for Apply.** On the desktop, change any number of assumptions, then
  choose **Apply** to calculate them together; nothing is recalculated or saved before.
- **Type a percentage beside its slider**, including one past the slider's end, which the
  desktop used to cut back to the end.
- **Stopping `breadsched serve` or `breadsched web` waits for a request in progress**, such as
  a long projection, before it closes the book. It could crash instead.

## 2026.12.30.0

The twenty-fifth beta, published as a GitHub pre-release; its Windows installer and
Linux packages are not code-signed, so check them against `SHA256SUMS`.

This version upgrades a book to native schema 17, after writing a verified backup beside
it. Older versions cannot open the upgraded book.

- **Match a payment to a savings goal** to spend from its jar. The jar holds what was
  saved less what was spent, so Free to spend does not drop twice for the same purchase, and
  what a goal paid for counts as planned in the Plan up to the goal's target. It leaves
  estimates in the same category alone. Match from the payment, or with **Payments…**
  beside the goal, on the desktop and in the browser. See **Spending a goal** in the User
  Guide.
- **A car or household goods can lose value over time.** Give an Asset account a yearly
  percentage, and net worth, the Dashboard, and the Projection use what it is still
  worth. Nothing is posted: the register keeps what you paid, and the Plan and spending
  are unchanged. Enter a known value to continue from there. See **Cars and household
  goods that lose value** in the User Guide.
- **A savings goal can say what it is for**, so payments there suggest it.
- **The Plan spreads estimates over the periods they cover.** An estimate of 300 every
  three months is 100 in each month's column instead of 300 in one month and nothing in
  the next two, so each month's variance says whether that month ran ahead or behind.
  Scheduled payments stay on their dates, and spreading does not change the Plan's cash
  figures, the Projection, or the Dashboard. Expense Explorer and the printed Plan follow
  the Plan. See **How the Plan spreads estimates** in the User Guide.
- **Show has a fourth choice, Expected**: what was spent, plus what is left of each
  estimate shared among the periods still to come. Spend 160 of that 300 in January and
  February and March show 70 each. Opening a cell shows the share and what is still
  expected.
- **Group by Week or Two weeks**, in the Plan, Budget jars, Net worth history, and the
  Income and spending report, on the desktop and in the browser.
- **Applying the Plan's controls no longer holds up the desktop window** while the new
  figures are calculated.
- **The Dashboard starts with what is free to spend.** One bar shows today's cash and what
  it is for: free, needed soon, kept for goals, and the reserve. It replaces the Liquid,
  Needed, and Available cards; Available is now called **Free to spend**.
- **The cash-flow chart steps on the day money moves**, names the largest bills and the
  next pay, says on hover what moved each day, and shows what is kept for goals.
- **Spending this month shows which categories are running high.** Each has a bar with a
  mark at a usual month's amount, in place of a ring. Tax withheld from pay is left out.
- **The Plan opens on the current period, under a chart of your cash.** The chart shows the
  cash at each period's end and its lowest day, with today and the lowest day to come
  marked. On the desktop, row names now stay in sight while the periods scroll sideways.
- **The Projection marks what changes your course**: loans paid off, savings goals'
  dates, scenario withdrawals starting, and accounts running out. **Other assets**, such
  as a home or car, are no longer drawn as **Investments**; tables that add the two say
  **Investments and property**.
- **Net worth history shows why it moved**: what came in, what went out, and changes in
  prices, exchange rates, and the worth of cars and the like, for each period.
- **Each savings goal says what it needs a month** to reach its target on time.
- **Plan and Projection leave out the scenario choices until you save a scenario.** The
  button that makes one always shows. In the browser, Projection now offers a scenario you
  have just made without reloading the page.
- **The Plan's lowest and ending cash start from today's cash.** They were counted from the
  plan's first day as if everything since had gone to plan, so the lowest point could be a
  day already past, and disagree with the Dashboard and Projection. A Plan starting after
  a foreign-currency purchase from a cash account no longer fails to open, and cash held
  in another currency is no longer added as if it were your own: it is converted, or left
  out and named.
- **Months covered and the emergency target count everyday spending.** They left out
  estimates, and anything charged to a card you pay in full, so cash seemed to last longer
  than it would. Expect fewer months than before. Clear **Carry in emergency fund** on
  an account you would stop spending on.
- **A loan's payments end with its term.** The Projection and Plan went on taking the
  payment from the bank account after the loan was repaid, so later cash was too low by
  every payment after the last, with a warning that the payment did not balance. A new
  loan now has a last payment, and one already in your book, or in a scenario, gets it
  when the book is opened. A payment that includes escrow ends as a whole: schedule the
  taxes and insurance you will then pay yourself. A schedule given its own end keeps it.
- **Expense Explorer and Budget Jars open from Reports in the browser.** Both failed with
  an error unless the Expense Explorer was opened from the Plan first. **From** and
  **Through** are now months, as in the Plan.

## 2026.12.28.0

The twenty-fourth beta, published as a GitHub pre-release; its Windows installer and
Linux packages are not code-signed, so check them against `SHA256SUMS`. Books stay at
native schema 16, so 2026.12.27.0 still opens a book this version has used.

- **Find can keep only reconciled splits, or only those not reconciled** (#523). Choose
  **Reconciled**: **Yes** or **No**, on the desktop and in the browser; **Replace** changes
  only what it keeps.
- **The list of suggestions no longer covers the line being typed** (#524). Near the
  bottom of a register, a short list opened over it.
- **A proposed value stays selected until you type** (#524), so Backspace clears it and
  typing replaces it. Returning to a cell dropped the selection, and on Linux with X11 it
  could be lost at any time.
- **How to check a download**: the website and User Guide give the steps for each system.
  They replace the code signing policy page, since the installer is not being signed.
- **The FSA Dashboard lists FSA money used but not on a claim.** Each benefit year shows
  how much of **Used** no claim counts as reimbursed, which is why **Used** and the claims'
  **Reimbursed** can differ, and lists those transactions to open and link. On the desktop
  and in the browser.
- **A claim paid more than its EOB needs attention as overpaid**, so you can ask the
  provider for the refund. Linking the refund or closing the claim clears it.
- **A claim reimbursed more than was paid shows Over-reimbursed before its EOB is
  entered.** It said only **Waiting for EOB**.

## 2026.12.27.0

The twenty-third beta, published as a GitHub pre-release; its Windows installer and
Linux packages are still not code-signed, so check them against `SHA256SUMS`. Books
stay at native schema 16, so 2026.12.25.0 still opens a book this version has used.

- **Scheduling a recorded transaction, the first due date follows the frequency.**
  **Make scheduled…** set it a month after the transaction and left it there when you
  chose every two weeks or every year. It is now one repeat after the transaction, until
  you type a date. In the browser, one made from a month's last day also stays on the
  last day of shorter and longer months. On the desktop and in the browser.
- **The question whether to pay a card statement stays until you answer it.** On the
  desktop, finishing a credit card's reconciliation showed it for an instant, then went
  back to the start of a new statement.
- **The Flatpak runs on GNOME 51.** GNOME 49, which it was built on, stopped getting
  fixes in October 2026. Installing the new bundle downloads the new runtime once.
- **A privacy policy**, in the source code and on the website. BreadSched sends its
  developers nothing unless you choose to send a bug report or feature request, and the
  policy lists what those contain and what else uses the internet when you ask for it.
- **A code signing policy**, on the website: who will sign the Windows installer and what
  is signed. The installer is not signed yet; its file properties now show the product
  name and version.

## 2026.12.25.0

The twenty-second beta, published as a GitHub pre-release; its Windows installer and
Linux packages are still not code-signed, so check them against `SHA256SUMS`. Books
stay at native schema 16, so 2026.12.24.0 still opens a book this version has used.

- **Find and replace, in one register or all.** Ctrl+F now opens the one Find window,
  starting with the register you are in; choose more accounts, or all, to widen it (the
  register keeps its filter box). **Replace** (Ctrl+H) changes the description, notes,
  memo, tag, or account of what is found: rename a payee everywhere, merge two tags, or
  move a payee's splits to another category. Every change is listed before and after
  first, and those you leave checked are made together and undone together. Reconciled
  splits stay in their account, and shares move only between accounts holding the same
  security. On the desktop and in the browser.
- **A main button's label stays readable under the pointer** in the browser; it turned
  the button's own colour.
- **An exchange between two funds can be saved.** Moving money from one security to
  another, typed on one line of a register, was refused for want of the other fund's
  shares with nowhere to type them. The entry now opens into its splits with the
  cursor on that fund's **Shares**; so does a purchase typed in a cash register.
  Moving shares of the same security between two accounts takes them once. Clearing
  an amount beside shares and a price works it out again, and in the column it was
  in: a cleared **Sell** came back under **Buy**, leaving the splits out of balance.
  Showing the splits of a saved exchange keeps the other fund's shares. On the
  desktop and in the browser.

## 2026.12.24.0

The twenty-first beta, published as a GitHub pre-release; its Windows installer and
Linux packages are still not code-signed, so check them against `SHA256SUMS`. Books
stay at native schema 16, so 2026.12.23.0 still opens a book this version has used.

- **A share account reconciles its shares.** Reconciling a fund (or any account
  whose commodity is not the book's currency) counted what each entry cost, not the
  shares a brokerage statement lists. It now counts the account's own commodity:
  shares to the fund's decimal places and symbol, or a foreign account's own
  currency, on the desktop and in the browser. Such an account offers no quick
  charge or credit lines; enter those in its register.
- **Removing a reconcile line forgets its account** (#505). On the start page of a
  reconciliation, **−** on a line you typed an entry on and added now stops that
  account being offered on the next statement, as it already did for a line offered
  from a recent statement. An account is offered on one line only, with the
  description it was last added under, so removing it leaves no other line for it.
  This holds on the desktop and in the browser.
- **Changes are not lost without asking** (#504). On the desktop, **Posted
  transactions** (after posting scheduled transactions) asks whether to save a
  correction before showing another transaction or closing; the transaction window
  asks before closing with changes not saved; and the FSA claims window asks before
  **New**, another claim, or closing with a changed claim. Each offers **Save**,
  **Discard**, or **Cancel**, as the register already did. In the browser, closing or
  reloading the page while a transaction is being typed asks first.
- **An FSA claim's transactions open in their register** (#506). In the desktop's
  FSA claims window, every transaction listed, linked or offered, has **Open**, which
  shows it in its account's register with the claims window left open as it was. In
  the browser's claims editor, the transactions a claim links are listed under each
  list with **Open**; with unsaved changes to the claim it asks first.
- **A setup guide starts a new book.** On the desktop's start screen, **New book
  with the setup guide…** (or **File → Setup Guide…** for a book already open), and
  in the browser **Book → Setup Guide**, asks a page at a time where you live, about
  your home, how you get around, who is in the household, your work, and your banks
  and credit cards, asking each question only when an earlier answer calls for it.
  It then shows the accounts it would add, with today's balances, and a beginning
  plan: rent, paychecks with their withholding worked out from gross and take-home
  pay, a mortgage or car loan, and estimates for the bills you gave amounts for.
  Nothing is written until you choose **Set up the book**, and then it is all one
  step that **Undo** takes back; if any part cannot be added, nothing is. Accounts
  the book already has are used as they are, so running it again adds nothing
  twice. The guide is a breadlet of a new kind, *setup*, so an add-on can offer
  its own questions.

## 2026.12.23.0

The twentieth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.12.3.0 still opens a book this version has used.

- **Find shows whole transactions.** Each transaction found is laid out as a register
  shows it: its line, then every leg, so the linked accounts are seen together. The
  legs that matched are in the **Amount** column, which the totals add as before, and
  the rest in **Other legs**. This holds on the desktop, in the browser, and in the
  printed Transaction Detail report.
- **Find opens the transaction itself.** Double-clicking a row (or, in the browser,
  choosing its account) opens that account's register on that transaction, not only
  the register.
- **Projected growth restarts at a planned change** (financial correction). A
  schedule's future change was raised by all the growth since the projection began: a
  rent planned to become 1,500 in 2028 was projected above 1,500 on that date. The new
  amounts now apply as written from their date and grow from its anniversaries, and an
  amount set for one date is exact and restarts nothing. A change that leaves the
  amounts alone, such as another account, does not interrupt growth. Projections with future changes will differ.
- **A dead lock no longer keeps a book closed** ([#501](https://github.com/hdholm/BreadSched/issues/501)).
  On Linux, a lock left by a process that is gone is now recognized even if the
  computer's name has changed, its process number has been reused, or it has restarted.
  When that cannot be checked, as for a lock from another computer, the message names
  the lock file and the desktop offers to remove it, at start-up too.
- **Balances in the commodity's own precision** ([#502](https://github.com/hdholm/BreadSched/issues/502)).
  The Accounts list shows shares with all their decimals (four for a security kept to
  1/10000) instead of rounding to two; the browser's Units column likewise.
- **A month and day is in the nearest year** ([#496](https://github.com/hdholm/BreadSched/issues/496)).
  A date typed without a year, such as `1/5`, was always put in the year of the date
  the field held, so in December it meant last January. It is now the nearest such
  date: in December `1/5` is next January, and in January `12/20` is last December.
  This holds in every date field on the desktop and in the browser's register.

## 2026.12.3.0

The nineteenth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.12.2.1 still opens a book this version has used.

- **A loan payment's escrow can be changed.** A schedule with formula legs, such as
  a mortgage payment imported from GnuCash with its `ipmt` and `ppmt` legs, is now
  edited on the same split grid as any schedule, in the desktop and the browser:
  every leg's account, memo, and amount, a formula typed in an amount column and
  the rest fixed amounts, so its escrow leg changes as the escrow does. Saving is
  refused while the legs do not balance on the next occurrence, saying by how much;
  correct the paying leg's formula to match. In a projection the escrow, and any
  other fixed leg, now grows with expense inflation, while the loan's legs stay as
  the loan computes them and the bank leg pays the difference.
- **The toolbar follows the tab you choose** ([#491](https://github.com/hdholm/BreadSched/issues/491)).
  Going from a register tab to a Projection tab, or back, could leave the toolbar
  named for the view you left, with that view's commands. The desktop now arranges
  the toolbar, and marks the current view's icon and View menu item, from whatever
  the window shows, however you got there.
- **Reconciling: a row menu, and statement lines that come and go**
  ([#492](https://github.com/hdholm/BreadSched/issues/492)). On the desktop, right-click
  statement rows (or press Shift+F10 or the Menu key) for **Check**, **Uncheck**, and
  **Edit in register**; Check and Uncheck act on every selected row, and Edit in
  register (one row at a time) shows the transaction in its register while the
  statement stays open. Before a statement starts, **+** adds a line to **Add a charge
  or credit from the statement** and **−** removes the chosen one; a line offered from
  recent statements and removed this way is not offered again. Starting with an amount
  typed but not added asks whether to go back and add it or to start without it. The
  browser's start page has the same **+**, **−**, and question.

## 2026.12.2.1

The eighteenth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.12.2.0 still opens a book this version has used.

- **An estimate can be made a commitment.** Choosing **Commitment** as a schedule's
  Kind in its editor did not take effect for an estimate suggested from history: its
  history evidence, which only an estimate keeps, made the save fail with "Check the
  historical-estimate amounts". The evidence now goes with the estimate it no longer
  is, in the desktop and the browser, and choosing the Kind checks the form again at
  once, as every other field does.
- **GnuCash imports keep more.** A reconciled split's reconcile date comes with it,
  and a schedule GnuCash saved as two monthly rules (its twice a month) is imported
  as twice a month, to plan and post, instead of only to inspect. A schedule's kind
  (estimate or commitment) is kept across re-imports.
- **A book moved to GnuCash imports back.** Imported into the BreadSched book it came
  from, after working in GnuCash, every transaction and schedule it had is unchanged
  (none is held for review) and what was entered in GnuCash is added; each estimate
  comes back as that estimate.

- **Move to GnuCash.** A book can be written as a new GnuCash book, to switch to
  GnuCash: **File → Export to a New GnuCash Book…** in the desktop, **Move to GnuCash**
  on the browser's Import page, or `breadsched export BOOK FILE --format gnucash`.
  The book is written as GnuCash writes its own (compressed XML) and holds everything
  GnuCash has a place for: every account with its type, currency or security, code,
  description, notes, and placeholder and hidden flags; every currency and security,
  and every price; every transaction with its number, dates, description, notes,
  linked document, and each split's memo, action, amounts, and reconcile mark and
  date; and every scheduled transaction with its recurrence, dates, settings, and
  each leg's amount or formula. A book that came from GnuCash goes back with
  GnuCash's own identities. What only BreadSched has (the plan, jars, scenarios,
  savings goals, FSA claims, reimbursables, tags, a schedule's future changes, and
  more) is listed, with how much of it the book has, and not written; an estimate
  becomes a disabled scheduled transaction. Only the book's owner may do it, and the
  BreadSched book is not changed. Each change is tested by opening the new book in
  GnuCash itself.
- **Add and remove breadlets.** A breadlet someone publishes as a Python wheel can be
  added for your computer account in **Edit → Preferences → Breadlets → Add breadlet
  package…** or with `breadsched breadlets add FILE`, and removed there or with
  `breadsched breadlets remove NAME`; its breadlets appear, or go, at once. A package
  is checked first (pure Python, every file in its own folder, naming a breadlet,
  replacing no module already in use) and loaded once on its own, and refused if it
  does not load. The Breadlets tab and `breadsched breadlets` list every breadlet
  with where it came from (built in, installed with `pip`, or added), and the
  browser lists them under Reports but never adds one, since that would run its code
  on the computer serving it.

## 2026.12.2.0

The seventeenth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.12.1.0 still opens a book this version has used.

- **Pending bills and Scheduled's lists offer the same columns, and you choose their
  order.** The Dashboard's Pending bills and Expected income and Scheduled's
  Upcoming, Commitments and account payments, and Estimates lists can each show
  every column the others can: Due in, Monthly, In the jar, and Annual in Scheduled
  now too, and in every list **Last paid** and **Last amount** (the latest
  transaction entered from or matched to the schedule, or for a card's payment the
  latest payment into the card), **Paid from** and **Paid to**, **Automatic**,
  **Enabled**, and **Notes**. Each list shows the columns it showed before until you
  choose others; the rest wait in its column chooser. The Dashboard's tables' columns
  are now ordered as well as chosen, on the Dashboard tab of Preferences (desktop)
  and in Configure Dashboard (browser), with the same list each table's own column
  chooser holds, and the browser's Scheduled lists gain a **Columns** menu and start
  with the desktop's columns (Upcoming adds Kind and Frequency; the definitions show
  Kind, Next, Automatic, and Enabled where Posting and State were). On the
  Dashboard a committed bill's Kind now reads **Commitment**, as Scheduled says. The
  printed Dashboard shows the columns each table shows until you choose others.

## 2026.12.1.0

The sixteenth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.11.30.2 still opens a book this version has used.

- **Earlier descriptions, notes, and memos are listed as you type.** As in GnuCash,
  typing a description, a note, or a memo lists the earlier entries like it under the
  field, narrowing with each letter: those that begin with what you typed, then those
  with a word that does, then any that contain it, most recent first. Down and Up
  choose one and Enter or a click takes it; nothing is chosen until you pick, so what
  you typed stays. Picking a description proposes from its latest use. In the desktop
  register and transaction editor, and the browser's register, **Add transaction**
  form, and quick entry, all from one list. A note or memo no longer completes in
  place from a word inside it; such matches are listed to pick instead.
- **Opening a book is quick again.** 2026.11.30.2 took noticeably longer to open a
  book and to come back from the first due review, long enough for the desktop to
  say the window had stopped responding: building the Dashboard read every payment
  toward a schedule once for each schedule. It reads them once, as before.
- **Search the user guide online, and open it from BreadSched.** The website's guide
  pages have a search box, and a Search page finds any heading or paragraph of the
  guide, what's new, the roadmap, and money basics. **Help → User Guide Online** in
  the desktop, and **Read online** in the desktop guide or on the browser's **Guide**
  page, open the guide there. The guide inside BreadSched is
  unchanged: it matches the installed version and needs no internet connection,
  while the website's follows the newest version.
- **A sample book shows its bills whatever day it is made.** The synthetic sample's
  pay and bills recurred from the following month, so one made on the first days of
  a month had nothing in the Dashboard's next 30 days. Each now recurs from its next
  date on or after the day the sample is made.

## 2026.11.30.2

The fifteenth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.11.30.1 still opens a book this version has used. A
script that runs a command this version removed stops working; see the overview's
**Command line** section.

- **The command line keeps only what has no window.** The desktop and the browser
  are where a book is used; `breadsched` now starts them (`gui`, `web`, `serve`) and
  keeps the work that has no window or that a script runs: `init`, `sample`,
  `verify`, `migrate`, `backup`, `restore`, `guide`, `export`, `gnucash`, `import`,
  `gnucash-writeback`, `quotes`, `breadlets`, `report`, `attachment-folders` (the
  attachment and GnuCash document folders, formerly `attachments --folder` and
  `--gnucash-folder`), and the server's `users`, `password`, `two-step`, `token`, and
  `share`. The ledger, Plan, schedule, projection, claim, goal, rule, tag, CSV
  import, held-change review, and rate commands are gone; everything they did is in
  the desktop and the browser, and scripts can still use the `/api/v1` book API. The
  command-line guide is gone too: the overview's new **Command line** section
  describes every command that is left, and `breadsched guide` offers `overview`,
  `desktop`, and `web`.
- **The legs under a schedule match its amount.** In the desktop Scheduled list, a
  schedule with a change taking effect by its next date showed the changed amount,
  but the legs listed beneath it when expanded were still the original ones. They are
  now that next occurrence's legs, versions and formulas applied. The browser's
  Schedules list showed the original amount; it now shows the next occurrence's too.
- **Date shortcut keys work in every desktop date field.** `+`, `-`, `[`, `]`, `t`,
  and the other register shortcuts did nothing in date fields outside the register,
  such as a schedule's first date, and typed the character instead: the key reached
  the field's text before the shortcut could read it. They now change the date as
  in the register, which applies them through the same code.
- **A loan changed in a scenario computes its first payment.** A scenario's copy of a
  formula schedule (a loan's) whose first date the weekend rule moves could not work
  out that payment, and it numbered payments on its own; it now resolves each
  payment as the book's schedule does.
- **The Dashboard no longer counts pay or a bill entered early as still to come.** Its
  bills and expected income took each schedule's next date from the calendar, so pay
  entered four days ahead (already in the balance) was counted again as income to
  arrive, and a bill paid early was still listed as due. They now read what is still
  to come from the one function the due review uses.
- **Jump to the other account's register.** A register's **Jump** opens the register
  of a transaction's other account (a split line's account, or the transaction's one
  other account) with the cursor on the same transaction, as GnuCash's Jump does. In
  the desktop (toolbar, Actions menu, and right-click menu) and the browser.
- **A schedule's next date moves past an occurrence already entered.** The desktop
  Scheduled list's next date was the schedule's next date on the calendar, so an
  occurrence posted in advance (or entered with Enter Next, matched, or skipped) still
  showed as next while Review Due Transactions, rightly, left it out. It now shows the
  next occurrence still to enter or skip, as the browser already did, and its amount is
  that occurrence's.

## 2026.11.30.1

The fourteenth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.11.30.0 still opens a book this version has used.

- **A scenario estimate with formulas saves its edits.** In the desktop, Save on a
  scenario's own estimate whose amounts are formulas (a share sale priced by
  `price`, say) did nothing: it expected a baseline schedule the estimate replaced.
  It now saves the estimate in place.
- **See what a Plan cash bridge value is made of.** Each value in the Plan's
  spendable cash bridge now opens, as a category's does, the planned occurrences and
  recorded transactions it sums; a transfer, card charge, or card or loan payment
  names the account its cash moved to or came from. In the desktop and the browser.
- **The planning purpose list opens with the cell.** In the desktop's split lines (a
  transaction, a schedule, a scenario estimate, or a schedule's versions), the
  **Planning purpose** and **Investment activity** lists appeared only once a letter
  or Backspace was typed; they now show every choice on entering the cell, and a
  list no longer lingers under the next cell.
- **A planned withdrawal stops when an investment is empty.** A scheduled sale or
  withdrawal from an investment or retirement account kept moving money into cash
  after the account reached zero, taking it below zero. It now takes only what is
  left and later ones move nothing; the Plan lists those smaller amounts, and the
  Projection says when the account runs out. Recorded transactions still count as
  entered.
- **Manage scenarios from the Projection.** The desktop Projection's Actions menu
  and the browser's Projection now have **Manage Scenarios…**, which opens the same
  scenario manager as the Plan's.

## 2026.11.30.0

The thirteenth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.11.29.2 still opens a book this version has used.

- **A higher investment return no longer lowers the Projection.** An investment or
  retirement account below zero (usually a withdrawal entered the wrong way, or
  shares sold that were never recorded as bought) was compounded at the investment
  return, falling faster the higher the return, so raising the return could lower
  investments and net worth. It now earns nothing, and the notes under the chart name
  the account.
- **The Plan and the Projection count the same things.** The Plan is now the
  Projection's own calculation, run with no growth, inflation, interest, or return,
  so the two no longer count different card payments or occurrences. A scenario's
  retirement drawdowns now show in its Plan, as withdrawals into cash in the months
  they happen.
- **The desktop Projection fits a small screen again.** In 2026.11.29.2 its summary
  cards could wrap, which made the view's smallest height that of the cards one per
  line, taller than a 700-pixel screen; they keep one row again, which the narrow
  assumptions column leaves room for.
- **The Projection counts what the book records after its start.** A projection that
  starts in the past, as the desktop's Base does on 1 January, opened with each
  account's balance the day before and then counted only the plan, so a loan paid
  off by hand kept its old balance through every projected year, and other recorded
  spending and payments were missing too. It now counts each recorded transaction on
  its date (one already counted as a schedule's occurrence is counted once); an
  estimate whose period has ended counts what was recorded instead, and a card's
  payments before today are those recorded.

## 2026.11.29.2

The twelfth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.11.29.1 still opens a book this version has used.

- **A long projection is fast again with a security holding.** In 2026.11.29.1 a
  projection of a book with a quoted security in a retirement or investment account
  took minutes for 30 years, each year slower than the last, because the modeled
  share price was kept as an ever-longer exact fraction. It is now rounded as values
  are, and a 30-year projection takes seconds again.
- **The desktop Projection gives the chart the width.** Its assumptions took about
  half the window and the summary cards could run off the side; the assumptions now
  keep a narrow column (the divider still widens it) and the cards wrap.

## 2026.11.29.1

The eleventh beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.11.29.0 still opens a book this version has used.

- **Plan shares, and let the scenario price them.** A schedule's leg in a
  retirement or investment account holding a security can use `price` and
  `shares` in its formula: `10 * price` sells ten shares, `0.1 * shares * price` a
  tenth of the holding. Entering and the Plan use the latest quote; the Projection
  uses the scenario's modeled price, which grows from that quote at the account's
  projected return, and its month detail shows each security holding's shares at
  the modeled price and the shares bought or sold, drawdowns' included (a drawdown
  is still an amount of money). Future share prices are no longer typed in advance.
- **A scenario's estimates can be edited and removed.** **Scenario events…** in the
  desktop scenario manager, and **Edit** and **Remove** in the browser's scenario
  events, change or take out an estimate or a change to a baseline schedule.
  Editing an estimate in the browser keeps it as one estimate.
- **A child scenario starts as its parent and keeps following it.** It inherited
  only its parent's assumptions: its parent's retirement drawdowns, dated
  assumptions, estimates and changes to baseline schedules, and savings-goal and
  reimbursement changes were missing from it. A child now has all of them, including
  what the parent inherits and later changes to the parent, each listed with the
  scenario it comes from. Changing one in the child makes the child's own copy;
  removing or clearing one leaves it out of the child only, and **Inherited items…**
  (desktop), **Left out of this scenario** (browser), or `breadsched scenario …
  inherited` brings it back. A child scenario saved before projects its parent's
  items from now on. `breadsched scenario save --parent` now makes the new scenario
  a child as the guide shows; it was ignored. A desktop using a shared book now
  sees a child scenario's inherited assumptions too.
- **A future change must reach an occurrence not yet entered.** A schedule on the
  8th, entered through December 8th, accepted a change on December 8th that would
  never take effect, since its next occurrence is January 8th. A change dated on or
  before the last occurrence entered is now refused, in the desktop (when it is
  added, naming the next occurrence), the browser, and the command line; changes
  saved before are kept.

## 2026.11.29.0

The tenth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.11.28.1 still opens a book this version has used.

- **Python 3.12 or later is required.** Python 3.11 is no longer supported, and
  Python 3.15 is. The Windows installer and the Flatpak carry their own Python and
  are unaffected; the `.deb` and `.rpm` now need the system's Python 3.12, so the
  `.deb` no longer installs on Debian 12 (Python 3.11, out of regular support since
  July 2026; use the Flatpak there, or Debian 13).
- **Plan and Projection pay your cards.** A card with a payment day and a payment
  account is now paid in the Plan and the Projection as its settings say (all of
  the balance, or the usual payment), from its payment account. Spending planned on
  a card leaves cash when the card is paid, and the Projection's card debt no longer
  grows without end; a card paid in full accrues no Projection interest.
- **The Plan's cash bridge names its timing rows.** Other cash timing / financing,
  which could outweigh the income and expense rows, is now Charged to cards (paid
  later), Card and loan payments, Transfers to and from other accounts, and a much
  smaller Other cash timing.
- **The desktop Plan's sections stand apart, and its headings stay put.** Each
  section's title has a line of its own under a rule, with a rule over each total,
  so a total no longer reads as part of the next title; the period headings stay in
  place while the rows scroll.
- **A Dashboard group of liabilities shows what it owes under Owed.** Its total
  was under Equity / total, and each liability's balance under Value.
- **A security account's Balance is its shares.** In Accounts, a commodity
  account's Balance summed what its shares cost and labelled that as shares, far
  from the register's share balance. It now shows the shares held, as the register
  does (10 shares bought for 1,500 show 10, valued 1,500 until a quote says
  otherwise), and a parent holding unlike commodities rolls up in value.

## 2026.11.28.1

The ninth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.11.28.0 still opens a book this version has used.

- **A payment on two FSA claims is counted once.** A healthcare payment linked to
  several claims, each for part of it, counted in full on every claim, so the FSA
  Dashboard showed the whole payment on each and its totals counted it more than
  once. Each claim now counts its part, in proportion to its allocation amounts (or
  its EOB responsibility), and the totals count the payment once.
- **Each leg of a payment shows its account and memo.** The FSA claims window (and
  the browser's claim editor) lists every expense leg of a transaction on its own;
  it now names each leg's account and memo, so a payment split into one leg per claim
  can be told apart and each claim linked to its own part.
- **Every claim sharing a payment is offered its leg.** A payment for several
  visits, a leg per visit, was not offered to a claim whose visit was more than 60
  days before the payment, and **All dates** listed only the oldest 200
  transactions. The legs of a payment other claims link are now always offered, and
  the list shows the transactions nearest the service date first. One FSA card leg
  paying several visits counts on each claim as the part that claim paid.
- **A claim stays open while its EOB is more than was paid.** With every payment
  reimbursed but an EOB saying more is owed, a claim showed **Fully reimbursed**; it
  is now **Partially reimbursed** and needs attention, since another bill is
  expected.
- **Needed and Available keep every jar's money back.** Pay due within the
  liquidity period used to be set against the whole of each bill due in it, so money
  already in a bill's jar could show as Available. *Needed within N days* now counts
  everything already in a bill's or an estimate's jar, plus what the bills and
  estimates due in the period still need beyond their jars after the pay scheduled
  in it; pay never releases jar money. Estimates (groceries, say) are kept back the
  same way, and the cash-flow chart steps down on each estimate's date too.
- **A Dashboard asset shows its own loan.** In a group, an asset whose linked loan
  is in the group now has one row with its value, what its loans owe, its equity,
  loan-to-value, and loan end; the loan, which you never chose, is no longer listed
  as an item of the group.
- **Reorder Dashboard groups, and choose their accounts several at a time.**
  Preferences → Dashboard → Groups has up and down arrows on each group, and the
  Dashboard lists groups in that order. **Add accounts…** is a searchable checklist:
  check several (or **Check all shown** after a search, then uncheck a few) and
  **Add checked**; **Remove checked** takes several out at once.
- **Desktop dialogs move freely and leave the main window working.** Dialogs such
  as the startup review of scheduled transactions due were modal, so some window
  managers attached them to the main window and they blocked it until closed. Only
  confirmations and progress windows are modal now; a dialog still open when its
  book closes is closed with it.
- **Accounts keeps its collapsed branches and sort.** A branch you collapse stays
  collapsed, and the sort column and order stay, through edits, tab switches, and
  restarts.
- **The FSA Dashboard proposes links for the claim selected.** Its proposed claim
  links did not change when another claim was chosen; they are now the selected
  claim's, and the heading counts the other claims with some. A claim whose payments
  already cover it is not proposed another payment.

## 2026.11.28.0

The eighth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.11.27.0 still opens a book this version has used.

- **The projection works with a version that adds or drops a leg.** A schedule
  whose future change (a version) had more or fewer legs than the schedule itself
  stopped the Projection and the Plan with "zip() argument 2 is shorter than
  argument 1". Each occurrence's legs are now planned as they are, each with its own
  planning purpose and investment activity.

- **One Edit FSA Claims command.** On the FSA Dashboard, Edit FSA Claim and Manage
  FSA Claims did the same thing; **Edit FSA Claims…** now opens the selected claim,
  or the claims window as it opens anywhere when none is selected. Every view's
  Actions menu names it the same way.
- **The FSA Dashboard no longer freezes while it reads.** It proposed claim links by
  rereading every claim for each FSA statement line, which took seconds on a long
  FSA history and could bring up the not-responding prompt; it reads them once now.
  The first time it is shown it says **Loading…** while it reads in the background,
  and when it is read again its old figures are greyed under **Updating…**.
- **Proposed claim links stay near an FSA year.** Only FSA statement lines within,
  or within 30 days of, one of their account's funding years (start to run-out) are
  proposed, so lines from years before any FSA year was set up no longer appear.
- **The FSA claims window is simpler.** A **Claim** tab holds what most claims need;
  the EOB change note, a payer covering part, provider refunds, repayments, rejected
  attempts, the history, and closing are on an **Advanced** tab, which counts what it
  holds. Each allocation's **Reimbursements** and **Repaid to the FSA** lists now
  collapse too, and **Payer covers part** says why it offers only None when no
  expense is tracked as reimbursable.
- **Double-click to link a transaction to a claim.** In the claims window,
  double-clicking a transaction to add adds it, and double-clicking a linked one
  removes it, as the Add and Remove buttons do.
- **The register's right-click menu always has the transaction's commands.**
  A right-click on the cell being edited showed the text field's Cut, Copy, Paste,
  and Delete instead of the row's commands (Track as Reimbursable, Track as FSA
  Claim, and the rest), so the full menu appeared only after clicking elsewhere on
  the row.
- **Fewer register commands in the Actions menu.** Edit Transaction in Place and
  Enter Transaction are gone: the register already edits in place, and Enter (the
  key or the toolbar's Enter button) saves. Cancel Transaction stays.
- **Preferences → Dashboard → Groups no longer has Suggest from accounts**, which
  only removed every group: Dashboard groups are never made from account types.
- **A desktop crash is reported.** When BreadSched closes on its own (for example
  after a fault in GTK), where it was is written to a crash log, and the next start
  offers **Report problem…** with the version and the start of that log filled in,
  as it does after a freeze.

## 2026.11.27.0

The seventh beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 16, so 2026.11.26.0 still opens a book this version has used.

- **The desktop FSA claims window shows what a claim holds first.** **Healthcare
  payments**, **Provider refunds / credits**, and **FSA allocations** each have an
  arrow, closed when the window opens, so each section lists only the claim's
  linked transactions and allocations. Opening a section adds its search, the
  transactions to add from, and **Add allocation**.
- **A version's legs are edited without being forced.** In the desktop schedule
  editors' **Future changes**, clearing a leg's account (to leave the leg out) no
  longer pulls the cursor back to that cell on every key, so another leg's amount
  can be changed first, and Tab and the arrow keys go where they are pressed. An
  account cell still takes only an account that exists, or none; an amount that does
  not work out yet can be left and corrected later, and another version can be
  chosen meanwhile, keeping what was typed. A leg whose cells are all cleared is left out.
  Until every version reads, the status names the first that does not and Save
  waits; Enter on the grid shows it with the cursor on the line to correct.

## 2026.11.26.0

The sixth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books move
to native schema 16 when first opened for writing, after a backup; 2026.11.25.0 and
earlier cannot open a schema-16 book.

- **Choose how the desktop shows dates.** **Edit → Preferences → Dates** shows
  every desktop date (registers, lists, dialogs, date fields, reports, the
  Dashboard, and printing) as your computer's locale writes dates, which is the new
  default, or as `2026-03-15`, `03/15/2026`, `15/03/2026`, or `15.03.2026`. Dates
  shown day first are typed day first too (`15/3`); `2026-03-15` is always accepted.
  Tables still sort dates by date. The browser, command line, exports, and the book
  itself are unchanged.
- **Every desktop date field reads dates as the register does.** The savings goal's
  **Buy on** field took only `2026-03-15` and lacked the register's date keys; it now
  works like the others. No field's hint or message asks for `YYYY-MM-DD` any more:
  each shows how a date is written in the chosen style.
- **Desktop settings are all in Edit → Preferences.** Preferences has a **General**
  tab (what it held before) and a **Dashboard** tab with everything Configure
  Dashboard held: horizons, items shown, groups, and columns. The Dashboard's
  toolbar icon and Actions menu item for Configure Dashboard are gone. If an account
  is chosen in a group's list but **Add** was not pressed, **Save** asks whether to
  add it first, and **Cancel** asks before closing without it. The browser's
  **Configure Dashboard…** is unchanged.
- **A Dashboard group holding a sub-account of another group's account now shows.**
  When one group held a parent account (say `Assets:Investments`) and another held
  one of its sub-accounts (`Assets:Investments:Brokerage`), the second group
  disappeared from the Dashboard though Configure Dashboard still listed it. The
  sub-account is now counted in its own group and left out of the parent's row, so
  each account is counted once; the parent's group total falls by that amount.
  Net worth, Assets, Debts, and Liquid do not change.
- **Track a transaction as an FSA claim.** **Track as FSA Claim…** on a desktop
  register row, **FSA claim…** in the browser register, and `breadsched claims
  --draft`/`--track` start a new claim from a transaction you already recorded, as
  **Track as Reimbursable** does for reimbursable expenses. The service date,
  provider, healthcare payment, FSA account, and funding year are filled in from the
  transaction and its accounts (a payment made with the FSA card is linked as **Paid
  from the FSA card**), and each choice is explained; nothing is saved until you save
  the claim. A transaction already on a claim opens that claim.

- **A schedule's changes are versions of the whole transaction.** The schedule
  editors' **Future changes** has one versions editor in place of **Future
  amounts**, **Per-leg future amounts**, **Seasonal month amounts**, and **One-time
  amounts**. Each version is every leg of the transaction, typed as a register's
  splits, so a change can add a leg, drop one, or change any amount: from a date on,
  on one date only, or every year in one month. An amount may be a formula over
  `base` (the leg's amount before the version) and `base_total` (the transaction's),
  together with a formula schedule's own variables; a new month version starts as
  every leg `base * 1.0`, ready for a factor. Month versions apply on top of the
  dated version in force, and one-date versions on top of both. The desktop, the
  browser (also for formula schedules), and scenario schedules all edit them, and
  `breadsched scheduled-versions` lists, adds, and removes them.
- **Books move to native schema 16.** Opening a book first saves a backup, then
  keeps each schedule's (and each scenario schedule's) future, per-leg, seasonal,
  and one-time amounts as versions with the same amounts. One result differs: a
  seasonal month amount used to stop once a later whole-schedule amount change took
  effect; as a month version it keeps applying on top of it. Earlier releases
  cannot open a schema-16 book; keep the backup to go back.
- A **pay change** is saved as a version from its start date. A paycheck with a
  month version, or a one-date version on or after that date, is refused as before.

- **Saving an FSA claim on the desktop shows that it took.** In **Manage FSA
  Claims**, **Save claim** is greyed out until something in the form changes, and
  again once the claim is saved, so you can tell it was saved before closing the
  window.

## 2026.11.25.0

The fifth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books stay
at native schema 15, so 2026.11.22.1 still opens a book this version has used.

- **BreadSched has its own icon on Windows.** The Start-menu shortcut, the entry in
  Settings > Apps, and the installer and uninstaller show the BreadSched icon, where
  the shortcut showed Python's.
- **An uploaded document's name may not contain a line break.** Uploading a file
  whose name holds a line break or another control character is refused, and no
  response header the browser server writes can hold one (CodeQL
  `py/http-response-splitting`). No such header was ever sent: the name was always
  encoded.

## 2026.11.22.1

The fourth beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books move
to native schema 15 when first opened for writing, after a verified backup is
written beside them; 2026.11.22.0 cannot open a book once it has moved.

- **A note completes from the start of a word.** Typing `ch` in a note or memo
  completes to an earlier one with "Christmas" in it, but no longer to one with
  "which". And when a letter stops matching a completion found inside a note, the
  cell holds just what you typed, instead of keeping the start of that note: no
  more "whichristmas" to delete.

- **Blank goes to the new transaction.** A register's **Blank** toolbar button (and
  **Actions → Blank Transaction**), **Ctrl+End**, or **Shift+Page Down** moves to the
  blank transaction at the end, as GnuCash's Blank does, saving the transaction you
  leave if you changed it. The browser's register has the same button and keys.

- **Finishing a credit card statement offers to pay it.** The payment opens ready to
  change: what the statement still owes, dated today, from the card's **Paid from**
  account (in the transaction editor on the desktop, in a short form in the browser).
  Paying the whole statement settles the next payment due. Paying less asks once for
  the statement's minimum payment, which the statement keeps: at or above it the due
  is settled and the rest carries forward; below it the rest of the statement stays
  due. A schedule that pays the card counts the payment toward its next occurrence.

- **A bill paid by hand is not offered for posting again.** The due review no longer
  offers a scheduled occurrence that is closed or already paid in full, and offers
  one partly paid for what remains, posting only that.

- **Finish works in the browser's reconciliation.** It stayed disabled even when the
  difference was zero. The same mistake kept other buttons and checkboxes disabled
  or checked when they should not have been, in Match to Plan, the Plan's rollover
  choice, and the Projection's comparison list.

- **Every desktop window looks and answers the same way.** Each dialog has the
  same margins, its **Help** button at the top, and one row of buttons at the
  bottom right, in the same order everywhere: further actions such as **Print…**,
  then **Delete**, then **Cancel** or **Close**, then the main button, which Enter
  presses. **Print…** moved to that row in Budget Jars, Breadlet Reports, Realized
  Gains, Net Worth History, and Tax Year, and **Find** to the bottom of Find; the
  FSA claims, Net Worth History, and Reconcile buttons are no longer spread across
  the window. Windows that had no closing button (Rules, Reimbursable Expenses,
  Savings Goals, Payroll, Match to Plan) have **Close**. Notes fields have a frame.
  Button labels are in sentence case (**Choose lots…**, **Realized gains…**,
  **Reset layout**). Reconcile's **Postpone** is now **Close**, which still keeps
  the statement, and **Abandon** no longer has an ellipsis.

- **Schedules are entered like transactions on the desktop.** The schedule editor
  types its splits on the register's own split grid, as the transaction editor
  does, so a schedule can have any number of splits with their memos, planning
  purposes, and investment activity, and **Save** waits until they balance. Its
  number and notes are on **Basics**, and its tags and documents on **Tags &
  documents**, the transaction editor's own tab; every posting carries them. A
  scenario estimate, or an alternate of a baseline schedule, is edited in the same
  editor, and an alternate now keeps the baseline's per-leg future amounts instead
  of dropping them.

- **Text you delete from a note or memo stays deleted.** A description, note, or
  memo completed from an earlier one, with its start then deleted, no longer
  brings the deleted text back at the next letter typed: once anything is deleted,
  the cell stops completing until you leave it or empty it. Account cells keep
  completing.

- **A reconciled split warns before you change it**, at the first keystroke into
  its account, amount, shares, or price, in a register or the transaction editor,
  as GnuCash does. **Cancel** keeps the cell; **Change it** allows the change, and
  saving does not ask again. Before, the question came only when saving.

- **A charge or credit from the statement takes its own date.** When reconciling on
  the desktop, **Add…** opens the line in the transaction editor, dated on the
  statement date, so its date, amount, and splits can be changed before it is
  saved; it is still added cleared, and checked when it falls within the
  statement. In the browser, each line has a date that follows the statement date
  until you change it. Adding a line in the browser no longer fails with a request
  error.

- **Schedules carry a number, tags, notes, and documents**, and every transaction
  a schedule posts carries them: the rent schedule's lease, its ACH reference, its
  *Home* tag. **Make scheduled…** takes a transaction's own with it. Set them in
  the desktop schedule editor, in the browser's (**Tags & notes**), or with
  `breadsched scheduled-details`; link a schedule's documents on the desktop or
  with `breadsched attachments --schedule`. Books move to native schema 15 when first opened for writing, after
  a verified backup is written beside them. A release before this one (schema 14)
  cannot open a book once it has moved; keep the backup if you may go back.

- **One transaction editor, typed like the register.** Every desktop window that
  enters or changes a transaction now uses the same editor: New Transaction, a
  register's Edit Transaction…, reconciliation, and Posted transactions after the
  due review. Its splits are typed on the register's own grid, one line per split,
  with the same keys as a register's split lines:
  - the memo and account complete as you type;
  - an amount may be arithmetic;
  - the empty last line holds the rest of an unbalanced entry;
  - a fund's line takes shares and price.

  **Planning detail** adds planning-purpose and investment-activity columns that
  complete from their lists. The amount columns are named as the register you
  opened it from names them. The split rows with their own account drop-downs,
  **Add split**, and remove buttons are gone: type a new split on the empty last
  line, and empty a line to remove it. **Posted transactions** now lists what was
  posted and opens the chosen one in that editor, with its **Entry** and **Tags &
  documents** tabs, **Save**, and **Delete…**, instead of a list of splits with
  **Edit…** buttons.

## 2026.11.22.0

The third beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books are
unchanged (native schema 14), so it opens every book the earlier betas do. Every
change is on the desktop.

- **The toolbar and the tab row scroll by arrows**, as GnuCash's tabs do, instead of
  a scrollbar under them. When either is wider than the window, a left and a right
  arrow appear at its ends (greyed out at the start and the end), the mouse wheel
  scrolls it too, and choosing a tab brings it into view.
- **A desktop that stops responding says so, and can be quit and reported.** If
  BreadSched stops responding for 20 seconds, a separate window asks whether to
  wait or quit, and where it was stuck is written to a hang log. After quitting,
  the next start offers to open a GitHub bug report with the log's start filled in.
  Opening or upgrading a book, which blocks the window on purpose, is allowed three
  minutes, and the question then says what BreadSched has been doing.
  A dialog hidden behind another window, which can look like a freeze, now comes
  forward with the main window, and **View → Bring All Windows Forward** brings
  every window forward.
- **The row under the pointer stands out** in the desktop's tables. Every other row
  is shaded, and the theme's hover shade was as faint, so a shaded row under the
  pointer looked like any other. The row under the pointer is now tinted with a
  light shade of the selection color, distinct from both the shading and the
  selected row.
- **Share prices has room to type** on the desktop. Entering a schedule that buys or
  sells shares asks for their prices in a window that was always the same height,
  so a note above the table (a fund with no online quote, say) could squeeze the
  table to a single line until the window was enlarged. The window now opens as
  tall as its table needs, within the screen, and the table always shows its
  heading and about three legs, scrolling the rest.
- **Scheduled transactions sort by name again** on the desktop: the **Name**
  heading of the commitments and estimates tables sorts like every other column,
  schedules by name and each schedule's splits by account (#427).
- **Scheduled keeps your place** on the desktop. After you edit a schedule (or
  enter, skip, match, or duplicate one), it stays selected and in view instead of
  the list jumping back to its first row. Only one row is selected across the
  commitments and estimates tables, so the buttons act on the row that shows as
  selected; before, choosing an estimate that already looked selected left them
  acting on a commitment.
- **Commands are where you expect them** on the desktop, in every view, as in
  GnuCash and Gramps. The menus list every command; the toolbar shows the current
  view's, those on the selected row first (**Edit**, **Delete**, **Duplicate**,
  then the view's own), greyed out until a row is selected; and right-clicking a
  row (or Shift+F10, or the Menu key) lists the commands on it. Buttons inside a
  view now only change what it shows: pickers, filters, ranges and their **Apply**,
  and the register's **Enter**, **Cancel**, and **Split**. Before, a view's row
  commands were buttons beside its table while its larger tools were toolbar
  icons, and several were on no menu at all.
  - Scheduled's **View / Edit…**, **Enter Next**, **Skip Next**, **Match…**,
    **Duplicate…**, and **Delete…**, Review's six buttons, Plan's **Resolve
    actuals…**, **Add estimate…**, **Alter baseline…**, and **Suppress
    baseline…**, Projection's **Explain month…** and **Save Base as Scenario…**
    (now **Save Scenario**), and the FSA Dashboard's **Link selected** are toolbar
    icons and Actions menu items. Each FSA claim's **Review claim** button is gone:
    select the claim and choose **Edit Claim**, or double-click it.
  - New: **Open Register** and **Delete Account…** in Accounts, and **Delete
    Transaction…** for the register's cursor transaction (Ctrl+Z restores it).
    The account selected stays selected when Accounts is redrawn after an edit.
  - **Upcoming is now the first table in Scheduled**, above the definitions, with
    its look-ahead and overdue note: the separate Upcoming view is gone (a book
    that had it in a tab reopens Scheduled there), and **Review Due** is a
    Scheduled toolbar icon. The toolbar has no icons of its own for the FSA
    Dashboard and Review, which stay on the View menu and are opened by **Manage
    FSA Claims…** and **Resolve Actuals…**.
  - A register in a window of its own keeps **Edit**, **New**, **New Window**, and
    **Reconcile…** as buttons, since it has no toolbar.

## 2026.11.18.0

The second beta, published as a GitHub pre-release; its Windows installer and Linux
packages are still not code-signed, so check them against `SHA256SUMS`. Books are
unchanged (native schema 14), so it opens every book the first beta does.

- **Arrange the Dashboard.** Each Dashboard item is now a tile on a grid four
  columns wide, and **Arrange Dashboard** (desktop) or **Arrange** (browser) places
  and sizes them: drag an item by its title to move it, drag its corner to make it
  1 to 4 columns wide and 1 to 8 rows tall (or use its arrows and size controls from
  the keyboard), hide it, add a hidden one back, or reset the layout. Items pack from
  the top left so a small one fills a gap, a long one scrolls inside its tile, a
  chart is drawn at its tile's size, and a narrow window or a phone stacks the same
  items in the same order. The arrangement is saved with your own Dashboard
  settings, the printed Dashboard follows its order, and a dashboard breadlet can
  name the size it starts at.

## 2026.11.11.0

The first beta. It is published as a GitHub pre-release; its Windows installer and
Linux packages are not yet code-signed, so check them against `SHA256SUMS`.

- **Calendar versions.** A version is now the day its release was prepared,
  `YYYY.M.D.PATCH` (for example `2026.11.10.0`), with the stage (`beta` or `stable`)
  beside it. It sorts after every 0.2.0 alpha, so packages upgrade in place.
- **Older alpha books.** This version opens books written by 0.2.0a301 and later
  (native schemas 13 and 14). A book from an earlier alpha is refused with a message
  saying so: open it once with the last alpha, 0.2.0a321, which brings it forward,
  then open it here.
- **Import a date range or chosen accounts.** An import of a GnuCash, QIF, or
  OFX/QFX file can be limited to dates and to accounts, in the desktop, the browser,
  and `breadsched import` (`--since`, `--until`, `--account`). **A file imported
  before now starts at the day you last imported it**, so a regular import is
  quicker. This changes what a repeated import does by default: after editing or
  reconciling older transactions in GnuCash, choose **All dates** (`--since all`).
  Transactions outside the limit are left as they are and are never taken for
  deleted.
- **The Dashboard is the main view.** On the desktop its tab is pinned first and a
  book always opens on it, with the tabs you had open behind it. Before, a book
  reopened on whichever tab you last used.
- **Cash-flow chart on the Dashboard.** A line of the cash you will have on hand
  each day of the liquidity period, from the same bills and pay that *Needed*
  counts, with the lowest day marked. It is on the desktop, in the browser, and in
  the printed Dashboard, and **Configure Dashboard** can hide it.
- **The Dashboard is made of breadlets.** Every item on it, from the summary figures
  and the cash-flow chart to the bills, income, groups, reimbursables, FSA claims and
  goals, is a dashboard breadlet, shown, hidden and ordered the same way as any
  other, and drawn alike on the desktop, in the browser and on paper. Their rows and
  figures open what they are (a bill's schedule, the savings goals, the net worth
  history), their tables sort by any column, and the summary figures can now be
  hidden too. A group lists its accounts with their balances under it. In the
  browser, the net worth history moved from the bottom of the Dashboard to
  **Reports**; the **Net worth** figure opens it.
- **Reports in one place.** On the desktop every report opens in its own tab of one
  **Reports** window, so several can be open side by side; the **Reports** menu
  lists each report once. The Expense Explorer is a report now, in the browser too
  (**Plan** keeps an **Expense Explorer…** button that opens it with the Plan's
  range). It is called the Expense Explorer everywhere.
- **Grouped browser navigation.** The browser's bar holds **Dashboard**,
  **Reports**, and five menus (**Ledger**, **Schedule**, **Planning**, **Benefits**,
  **Book**) instead of nineteen buttons.
- **The same words everywhere.** A bill's jar on the Dashboard is **In the jar**
  (it was *Hold now*), what goal jars hold beyond spendable cash is *kept out of
  Available*, and each item on the Reimbursable Expenses page is a *reimbursable
  expense* (it was sometimes called a *receivable*; the account type keeps that
  name).
- **Savings goals speak of jars.** A goal's money is what is *in the jar*; **Add to
  jar** puts extra money in (it was *Allocate*), the Dashboard card is **In goal
  jars** (it was *Set aside for goals*), and a goal that has its whole target is
  **jar full**, in every interface and on the command line, as the guide has always
  described them.
- **A website.** <https://hdholm.github.io/BreadSched/> walks through BreadSched one
  optional step at a time, with pictures, explains money basics in plain language,
  and carries the whole user guide, this changelog, and the roadmap.
- **Breadlets: reports and Dashboard items as plug-ins.** Reports, Dashboard items,
  importers and exporters are now *breadlets*, listed and run the same way on the
  desktop (the **Reports** menu), in the browser (**Reports**), and on the
  command line (`breadsched breadlets`, `breadsched report`). New charted reports:
  **Spending by category**, a ring of where the money went, and **Income and
  spending**, each period's income beside its spending. Net worth over time, Budget
  jars, Tax year and Realized gains are reached there too. Every chart has the
  table of its exact values beside it. `breadsched plugins` is now
  `breadsched breadlets`.
- **Spending and income on the Dashboard.** Two Dashboard breadlets, **Spending this
  month** and **Income and spending** for the last six months, show below the
  Dashboard's sections; **Configure Dashboard** can hide them.
- **Add-on breadlets.** A Python package installed beside BreadSched can add its
  own breadlets; one that fails to load is named rather than stopping the
  application.
- **Reporting a problem.** Help → Report a Problem fills in the version and system
  for you, and the issue forms ask for less: what happened, in your own words.
