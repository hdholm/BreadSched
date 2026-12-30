# Breadlets

A *breadlet* is BreadSched's plug-in, after Gramps' gramplets: a small, registered
piece that shows or moves a book's information. There are five kinds, all held by
one registry (`gen/plug`, `PluginManager`):

| Kind | Does | Runs as |
| --- | --- | --- |
| `importer` | reads a file into a book | the import service calls `run`; sniffing and extensions choose it |
| `exporter` | writes a file from a book | the export commands call `run` |
| `report` | builds a printable report | `run(book, options, today)` returns a `ReportDocument` |
| `dashboard` | builds a small report the Dashboard shows as one of its items | the same signature as a report |
| `setup` | asks a household questions and proposes the accounts and beginning plan to start a book with | `run(book, options, today)` returns an `engine.setup.SetupProposal`; the book server's `apply_setup` writes it |

Every interface lists and reaches them the same way: Reports and the Dashboard in
GTK (a tab of the Reports window, `gui/dialogs/breadlets_dialog.py` with
`fixed=True`, and `gui/views/dashboard.py`), the browser
(`web/breadlet_resource.py`, `/api/breadlets` and `/api/breadlet`, drawn by
`web/static/reports.js`), and the command line (`breadsched breadlets`,
`breadsched report`). A setup breadlet is the setup guide: File → Setup Guide and
the start screen's *New book with the setup guide…* in GTK
(`gui/dialogs/setup_dialog.py`), and the browser's Book → Setup Guide
(`web/setup_resource.py`, drawn by `web/static/setup.js`); see
[The setup guide](#the-setup-guide).

## The book server is the only way in

A report or dashboard breadlet is given the open book's server (`api.BookApi`: in
process, or the HTTP client of a shared book) and nothing else. It reads with the
server's operations, each of which already declares its permission in
`api.permissions`, so a breadlet can do no more than the person running it may, and
running a breadlet is not itself a book operation. A breadlet never writes, a setup
breadlet included: it only proposes, and the person's own `apply_setup` (a `WRITE`
operation) writes what they have seen; the
writing operations are not part of what any shipped breadlet calls, and an
add-on that called one would be refused by the role exactly as a person would.

## One document, every renderer

A breadlet describes its output once, as the renderer-neutral
`plugins/export/report_layout.ReportDocument` the printed reports already use:
headings, paragraphs, summary cards, tables, and charts (`ModelChart` over a
`ChartModel`, followed by the table of its exact values). GTK draws it with
`gui/widgets/document_view.DocumentView` and prints it with the native report
printer; the HTML export renders it with `html_report.render_html`; the browser
and `breadsched report --json` receive the one JSON form
`api.views.report_document_json` (each block tagged with its `type`; a chart block
carries only the model, since its table is the next block). So a chart and its
numbers cannot disagree between interfaces, and a chart is never the only place a
number appears.

## Options are declared, not drawn

A breadlet lists its settings as `BreadletOption`s: a key, a label, a kind (`date`,
`integer`, `choice`, `flag`, `text`, `money` (an amount, not negative, read by the
shared `parse_user_amount`), `percent` (0 to 100), or `choices` (any of its values,
given separated by commas)), a default (text, or a function of today), and for a
choice its values. A setup breadlet's questions are options too: each names its
`page`, and one asked only after an earlier answer names it in `shown_if` (the
earlier option's key and the values that ask it: for `choices` any of them, for a
flag `yes` or `no`, for an integer at least the smallest). `resolve_options` treats
an option not asked as unanswered, whatever text came with it, and
`asked_options` says which are asked so far, which the desktop uses to show and
hide them (the browser applies the same rule in `reports.js`, `optionShown`). GTK
builds every breadlet form with `gui/widgets/breadlet_inputs.BreadletInputs`. Each interface builds its own form from these, and every
interface hands the text it collected to `resolve_options`, which types it, fills
defaults, and refuses text that does not fit with a `BreadletOptionError` naming
the option (also a key the breadlet does not take, and an end date before the start
date). The web answers that as `400 breadlet.option.invalid` with the option's key
as the field; the command line as a usage error; GTK as a message beside the form,
keeping the report already shown.

## The shipped breadlets

`plugins/breadlets` registers the reports and Dashboard items BreadSched ships.

- **Spending by category** (`spending-by-category`): a `PIE` chart of each
  top-level expense category's actual spending in the range, from the Expense
  Explorer's spending points. The seven largest are named and the rest are one
  *Other* slice. A category whose refunds exceed its spending is not a slice (a
  ring cannot draw a negative share); the ring's whole is the spending it shows, and
  the report notes the net total when it differs.
- **Income and spending** (`income-and-spending`): `BARS` of each period's actual
  income beside its actual spending, with a table adding what was left over.
- **Net worth over time**, **Budget jars**, **Tax year**, **Realized gains**: the
  existing layouts over the existing operations, so every report is reached the
  same way; their own windows remain for their interactive controls.
- Dashboard: **Spending this month** (`spending_against_usual`: a `RANKED` chart of each
  category's spending beside the median of the up to six months before it, less the
  accounts `withheld_tax_accounts` finds in the scheduled paychecks) and **Income
  and spending** for the last six months, shown until the household hides them.
- Exporters: **Transactions as CSV**, **Projection as CSV**, and **New GnuCash book**
  (`gnucash-book`, `plugins/export/gnucash_book`), which the book server's
  `gnucash_book` runs to move a book to GnuCash (see
  [Interoperability](interoperability.md#moving-to-gnucash)).

A range starting before the book's first month starts with that month
(`plan_bounds`), since the Plan refuses a range before the book's history. Periods
with foreign activity that has no rate are left out of the figures and the report
says so, as the Expense Explorer does.

## The setup guide

The **Household setup** breadlet (`household-setup`,
`plugins/breadlets/household_setup.py`) asks, over six pages: the country (and
in the United States the state), the home (rent, a mortgage, owned outright, or
with family; the rent and its day, the home's value, the mortgage's balance, rate,
years left, escrow and day), how the household gets around (car, electric car,
public transport, bicycle; a car loan; a transit pass), who is in it (adults,
children, pets, groceries), work (up to two jobs, each with its employer, pay
frequency, gross and take-home pay per paycheck, next payday and retirement
percentage; a health care FSA election; a business), and its banks and credit
cards (`Name: balance` separated by semicolons; whether cards are paid in full).

It answers with a `SetupProposal` (`gen/engine/setup.py`): accounts by full name,
with each one's type, opening balance, and settings (a card paid in full from the
first bank account, a mortgage's home, an FSA's election for the calendar year);
bills; paychecks; loans; `household.*` book settings; and the currency the country
uses. Nothing is made up: a bill is planned only when its amount was given (rent
exactly, groceries and a transit pass as estimates), a loan only with its balance,
rate, and years, and a paycheck only with its gross and take-home pay. A
paycheck's lines are the retirement percentage, the FSA election spread over the
year's paychecks, in the United States Social Security (6.2%) and Medicare
(1.45%), and the rest of the difference as one income tax line (federal and state
together where the state taxes wages); everything else is an account and a note
saying what to add. An account the book already has is used as it is, without an
opening balance, and a bill, loan, or paycheck whose account was already there is
not proposed again, so setting a book up twice adds nothing twice.

`plugins/breadlets/setup_preview.propose_setup` runs any setup breadlet and lays
its proposal out with `report_layout.setup_layout` (the accounts by outline with
today's balances and what is already in the book, then the plan and the next
steps), which both interfaces show before anything is written. The book server's
`apply_setup` (`gen/services/setup.py`; `POST /api/v1/setup`, and the browser's
`POST /api/setup/propose` then `/api/setup/apply`) checks the proposal's shape
first (`setup.*` codes: an account of another type already there, an opening
balance on one, a parent missing, an unknown currency, a setting outside
`household.`, a template name taken) and then writes it in one transaction with
the same checks the account editor, the schedule editor, the payroll templates and
the loan calculator use (`new_account_errors`, `new_schedule_errors`,
`paycheck_schedule_input`, `validate_loan` and `loans.record_loan`). Anything
refused aborts the transaction, so a proposal is written whole, as one step Undo
takes back, or not at all. The currency changes only while the book has no
transactions, so no amount already recorded changes its meaning.

## Dashboard items

Everything on the Dashboard is a dashboard breadlet. Its own sections are
registered by `plugins/breadlets/dashboard.py`, one per `dashboard.SECTIONS` entry
and with the same id: the summary figures, the cash-flow chart, account groups,
pending bills, expected income, pending reimbursables, FSA claims needing attention,
and savings goals. Each draws its section from `report_layout.dashboard_section_blocks`,
the same blocks the printed Dashboard (`dashboard_layout`) is made of, so screen and
print cannot disagree. Other dashboard breadlets (the shipped spending ring and
income-and-spending bars, and any add-on's) follow them.

Whether each is shown is kept with the Dashboard's configuration: a section under
its own name, any other breadlet under `breadlet:<id>`
(`dashboard_config.breadlet_key`); one the household has not chosen for takes its
`shown_by_default` (every section but pending reimbursables). Saving an unknown key
is refused. Each is a tile on the Dashboard's grid, and its place and size are kept
under the same key in the configuration's layout (see
[The Dashboard's grid](user-interfaces.md#the-dashboards-grid)); until the household
arranges it, it takes its `size`, the columns and rows it asks for (the summary
figures and the cash-flow chart four columns wide, the tables two; `DEFAULT_SIZE`,
two by two, when it names none), after the items arranged. An add-on sizes its own
breadlets the same way. `DashboardSettings.breadlets` lists every dashboard breadlet
in the order arranged, with its size, which is the one list the Dashboard settings
(Preferences → Dashboard in GTK, Configure Dashboard in the browser) and arranging
offer.
Running them together, an interface wraps the book in `breadlets.dashboard.sharing`,
so they share one `book.dashboard()` (and the browser's `/api/dashboard` sends every
shown breadlet's document at once, calculated with the horizons asked for).

## What a document can do on screen

The Dashboard's sections needed more than a printable document, and every report
gets the same abilities:

- **Links.** A `Card` or `TableRow` may carry a `link`: `schedule:<handle>`,
  `register:<account>`, `account:<account>` (a card's payment behaviour),
  `due-review`, `goals`, `receivables`, `fsa-claims`, or `report:<key>`
  (`report_layout.LINK_KINDS`). GTK follows one in `DashboardView.follow` (a row is
  activated by double-click or Enter, a card by a click or Enter), the browser in
  `followDashboardLink` (a row's first cell is a link button). Printing ignores them.
- **Actions.** An `Actions` block is a row of commands, such as **Review due
  transactions…** above the bills when something is due; printing leaves it out.
- **Interactive tables.** A `Table` with a `key` is sortable by every column (a
  cell's `sort` value, else its number or text) and lets the person choose its
  columns and their order, remembered under that key: in GTK a `Gtk.ColumnView` in a
  `table_section` with the same column settings as every other table, in the browser
  a sortable table whose columns are arranged per browser (`core.js` `columnChoice`,
  `arrangedColumns`). A `Column` with `shown=False` is hidden until chosen, and paper
  and plain text print only the shown columns (`report_layout.shown_table`). The
  Dashboard's bills, income, reimbursables and goals use the keys their tables always
  had (`dashboard`, `dashboard-income`, ...), so the Dashboard settings' Columns page
  still lists them; bills and income are lists of schedules
  (`report_layout.schedule_table`, see planning.md), carrying every column the
  Scheduled lists offer.
- A missed schedule's dates are its due cell's note, below the range, on every
  screen and on paper.

## Charts drawn as a ring

`PIE` is a ring (a donut): one series, each category a slice sized by its share of
`totals[0]`, the whole the engine reported (`ChartModel.slice_share`; a slice is
drawn only for a positive value of a positive whole). Slice *n* takes colour slot
*n + 1*, so a ring has at most eight slices. `presentation.charts.chart_pie_layout`
holds the geometry for GTK and print (clockwise from twelve o'clock, the ring 42% of
its radius, the legend beside it with each share, and `slice_at` for hover); the
browser mirrors it in `pieChart`. Adjacent slices are separated by a 2-unit line of
the surface colour, and `chart_table` gives a ring's table as amount and share with
the whole as its total row.

## Add-ons

An add-on is a Python package naming a `register(manager)` function under the
`breadsched.breadlets` entry-point group. It reaches BreadSched one of two ways:
installed into BreadSched's own Python (`pip install`; `load_installed`, source
`installed: NAME`), or **added** from its wheel file for this computer account
(`gen.plug._store`; source `added: NAME VERSION`), which needs no Python of one's own
and works however BreadSched was installed. Each entry point is called into a
scratch registry first (`register_point`), so a package that raises registers
nothing and is reported (`PluginManager.problems`, listed by every interface) rather
than stopping the application.

Adding and removing packages: `add_package(wheel, replace=False)` refuses a file
that is not a wheel, is not pure Python, would write outside its folder, unpacks to
more than `MOST_BYTES` (64 MiB), names no `breadsched.breadlets` entry point, or
takes a module name already in use; it then unpacks the wheel beside the store,
loads it once on its own (`_trial`, which afterwards forgets its modules so they
load again from where the package is kept), and keeps it only if it loaded and
registered a breadlet. Each kept package is a folder in `store_directory()`
(`breadlets` in BreadSched's data folder) and a line in its `added.json` (name,
version, breadlets, the wheel's name and SHA-256, the day added). `load_added` loads
them after the built-in and installed breadlets, each folder last on the import
path; `remove_package(name)` deletes the folder and the line and forgets its
modules; `PluginManager.reload()` rebuilds the registry after either. Built-in
breadlets are not removable. Each refusal carries a stable `code` and a sentence.

The desktop's **Preferences → Breadlets** (`dialogs.breadlet_settings`) lists every
breadlet with its kind and source and the added packages, each with **Remove**, and
**Add breadlet package…** chooses a `.whl`; it adds a newer version over an older
one and redraws the Dashboard. The command line has `breadsched breadlets [list]`,
`breadlets add WHEEL [--replace]`, and `breadlets remove NAME`. The browser lists the
same (`GET /api/breadlets` carries `packages`) on the Reports page and says where
packages are added; it never adds one (see [Security](security.md)). Nothing is
loaded from a folder a person did not add a checked package to: an application
whose job is reading other people's financial documents does not execute code found
beside them.

Tests: `tests/test_breadlets.py` (registry, options, add-on loading, the ring, the
shipped reports, Dashboard settings, the web routes and refusals, the command line),
`tests/test_breadlet_packages.py` (adding, replacing, refusing, and removing
packages, built by `tests/breadlet_fixtures.make_wheel`), `TestBreadletPackages` in
`tests/test_gui.py` and `tests/test_cli.py`,
`TestBreadletReports` and `TestDashboardIsHome` in `tests/test_gui.py`, and the
Reports and Dashboard tests in `tests/test_web_browser.py`.
