# Dated planning and scenarios

Part of the [BreadSched design](../../DESIGN.md).

## Event-driven Plan

BreadSched's Plan is derived from actual, scheduled, and estimated dated events.
Scheduled occurrences retain the schedule's transaction currency (or the book's
reporting currency for legacy untagged schedules). Candidate matching requires
the actual transaction currency to agree before comparing gross numeric amounts.
For an already linked actual with a different currency, occurrence variance is
unavailable; this does not convert Plan period totals or scenario estimates.
A month is a reporting window, not a stored planning cell. This is important for
cash flow: an annual insurance premium and a twice-monthly pay schedule retain their
real timing instead of being converted into fictional monthly transactions. An estimate
has no real timing within its period, so the Plan's table spreads it (next section);
nothing stored changes.

### Spreading estimates over the Plan's periods

`engine/periods.ReportingPeriod` names the groupings (week, two weeks, month, quarter,
year) with their labels and calendar arithmetic; every picker lists the enum. Weeks run
Monday through Sunday, and two-week periods are counted from one fixed Monday so that a
column does not move when the range does.

`engine/estimate_spread.spread_estimates` places the Plan's events in periods.
Commitments, transfers, one-time estimates, and estimates repeating at least as often as
the period stay whole on their dates. Any other income or expense estimate is shared
equally over its window, from the period of its nominal date to the one before the
period of its next, in whole cents that add up exactly. `still_expected` then answers
**Expected**: a finished period expects nothing more; within a window, each open period
gets an equal part of what is left, never less than it already spent (a water-fill).
Spending is what is posted to the category or below it and not matched to a commitment;
overlapping estimates divide a period's spending, those covering the fewest periods
first, and an amount allocated to an estimate counts for it.

`build_activity_report(spread=True)` turns this on, for the Plan and what reads its
report (Expense Explorer, print). `/activity`, Budget jars, the Dashboard, and the
Projection keep dated events. The cash position line and every through-as-of figure use
the dated events too (`ActivityReport.dated_cash_change`): a cash minimum needs a day,
and an equal share has none. While the range is under way, the lowest and closing cash
start from the ledger's balance on the as-of date and add what is **Expected** after it
(`category_report._cash_still_to_move`), whole on its own date or on the as-of date if
that has passed; income due by then and not received is left out. It is worked out by
month whatever the grouping, so **Group by** never changes it. For a range that is over
or not begun, the dated plan is the position. So planned and expected column totals reconcile with the
bridge, not with the dated change, and `PLAN_SPREAD_NOTE` says so on each interface.
Every `plan_detail.explain_*` takes the period, so a drill-down shows the same share
(`PlannedEvent.share`) as its cell.

`plan.MAX_WEEK_PERIODS` bounds the columns of a plan by weeks, which are drawn as
widgets. **Apply** calculates in the background from a snapshot, like any other redraw
of the Plan.

Plan presentation state is per-book metadata because its selected horizon and saved
scenario refer to that book. GTK and web share the same From, Through, reporting
period, measure, scenario, and comparison record. Applying controls persists them;
merely editing controls does not rewrite the Plan or its financial events.

Plan totals preserve hierarchy and dimensions. A displayed category row totals its
own rollup across the selected reporting periods. Section column totals use only
outermost active category rollups, so a parent and descendant cannot both contribute
the same ledger value. Income and expense detail uses positive budget magnitudes;
the separate signed Income less expenses row exposes the operating result.

Category-report construction keeps event accumulation separate from presentation-row
assembly. Category hierarchy roll-up, cash-bridge rows, planning-flow rows, mortgage
rows, and as-of variance calculation are independent transformations over the same
exact period totals; the final report still executes the cash-conservation check.

The primary reconciliation is a signed, non-overlapping spendable-cash bridge:
income received minus ordinary expense, plus retirement distributions, minus
retirement saving, benefit funding, debt principal, and escrow funding, plus an
rows for what the residual is made of: charges to cards (spending not yet paid in
cash), card and loan payments, and transfers to or from other accounts (each leg on
a balance-sheet account that no classified row explains, `_cash_timing`), and a
last residual, Other cash timing, for anything they leave. The bridge must equal
cash movement derived directly from every event's spendable-cash splits for planned
and actual measures. The residual stays visible rather than silently forcing a
timing difference into another row.
Opening and ending balances anchor the bridge to ledger cash, and exact-dated event
application identifies the minimum projected spendable-cash balance and its date.

Planning-purpose rows are balance-sheet classifications, not one additive financial
dimension, so they have no mixed grand total. A transaction may carry the same
retirement-distribution purpose on both the investment source and cash destination;
the cash leg is only the counterpart and must not appear as a second logical flow.
The non-cash source remains the inspectable planning-purpose row, while the bridge
shows the distribution once as a positive cash contribution. Planned totals cover
the selected horizon.

`engine/activity` dates planned occurrences and actual ledger activity into display
periods (`build_activity_report`); `engine/category_report` turns that report into
the Plan's rows (`build_category_report`: income and expense categories, the cash
bridge, planning flows, mortgage payments), the projected spendable-cash position,
and the currency notes and completeness. `activity` never imports it, and the
classification helpers both need (`split_totals`, `economic_planning_flow_amounts`,
`redundant_cash_flow_split`, `inferred_planning_flow`, `escrow_planning_flows`,
`mortgage_payment`) are public in `activity`, so no private name crosses the
boundary; an architecture test checks both.

Plan detail lives in `engine/plan_detail`, beside the grid it explains: `explain_category_period`, `explain_planning_flow_period`,
`explain_mortgage_payment_period`, and `explain_cash_bridge_period` rebuild one cell from `build_activity_report` (or,
for categories, `category_period_detail` explains one from activity already built) and
the same public classification helpers the grid uses (`planning_flow_decision`,
`escrow_planning_flows`, `mortgage_payment`), so a drill-down cannot disagree with
its cell. A bridge cell counts each occurrence and transaction by
`category_report.cash_bridge_contributions`, the function the grid sums, and names the
other account of each transfer, card charge, or card or loan payment from
`category_report.cash_timing_legs`, which the bridge's own residual rows are built
from. `services.plan_cells.PlanCellQuery` asks for one with `bridge_kind` and no
account (an account with it is refused, `plan.bridge_kind.combined`); it is the same
book operation, `explain_plan_cell`. `activity` never imports the explanations, and an
architecture test keeps private helpers from crossing that boundary.

Classification decisions are report data, not presentation guesses. Plan detail
names the account type and accounting class that caused an Income/Expense split to
appear, and distinguishes an explicit split planning purpose from the narrow
account-type/direction inference used for Retirement, FSA, and Loan movements.
Resolution explanations similarly distinguish pending expected occurrences,
unresolved actuals, explicit unexpected decisions, historical actuals, and matched
occurrences. GTK and web render those shared reasons. Corrections write the explicit
split purpose through the ordinary transaction or schedule editor; they do not add
a separate classification record or mutate the account's ledger type.

Review decisions cross one typed service boundary for GTK and web. Matching,
candidate rejection, occurrence skipping, unexpected classification, and attaching
an actual to an FSA claim validate stable identities before owning their respective
atomic transaction, schedule, or claim write. Expected stale-state failures use
stable codes and field paths; candidate ranking remains read-only engine logic.

`planning.match_candidates` ranks by the [matching rules](matching.md#candidates-ranked-by-category-first), recorded on each
`MatchCandidate`: `same_category` (an income or expense account the occurrence plans,
or the same planning purpose on the same account), then estimates before commitments,
`in_period` (an estimate's period, `planning.period_end`, holds the date; a
commitment within the seven-day window), `fits` and `remaining_difference` (the
actual's gross against what remains), `same_funding`, and `shared_words`
(`planning.description_words`); the date distance and planned date settle the rest.
It looks a year back for an estimate whose period holds the date, and never offers
an occurrence sharing no account. `engine.review_explain` explains the ranking for
every interface, its reasons in the same order, with a confidence: *close* for an
estimate of the same category in its period that the amount fits, or a commitment
within two days and 5% of its amount; otherwise *possible*. `services.review` gives
each pending actual its `categories` (its plan legs' accounts), `funding`, and
`notes`, and the detail its `splits` with memos, so every interface shows what an
actual was for beside its candidates. Every interface lists the queue grouped by
category with `presentation.review_groups` (each actual under its first category,
groups in name order with *No category* last, each oldest first); `/api/review`
carries each actual's `group`.

`services.plan_matching` owns the Match windows' writes: `allocate` sets,
changes, or (amount zero) removes what one split counts toward one occurrence, by
default all that is left of the split; `mark_split_not_planned` sets
`Split.not_planned` and clears the split's allocations; `close_occurrence` and
`reopen_occurrence` keep `closed_occurrences` on the schedule. Each refuses, under a
stable `matching.*` code and leaving the book unchanged, a missing transaction,
split, or occurrence, another currency, a closed-early occurrence the split is not
already in, an amount of the other sign, or one that would pass the split's value.
After each write the transaction's resolution follows from its plan legs (matched
when every one is allocated in full or not planned, unexpected when all are not
planned, otherwise unresolved), and a whole-transaction link (`planned_occurrence`)
stays only while one occurrence holds every leg. `occurrence_matching` reads an
occurrence's figures, what counts toward it, and the candidate splits on its category
accounts in its period (none chosen); `transaction_matching` reads each plan leg
with its allocations and the ranked occurrences that plan its account. They are the
book server's `occurrence_matching`, `transaction_matching` (READ), `allocate`,
`mark_split_not_planned`, `close_occurrence`, and `reopen_occurrence` (WRITE), with
`/api/v1` routes, and `breadsched plan-allocate` and `plan-close` use them. The GTK
windows (`gui.dialogs.match_dialog`) open from a Plan cell's detail, the register,
Review, Scheduled, Upcoming, and Budget jars; the browser's (`static/matching.js`)
from a Plan cell's detail, a schedule, a register row, and Review, writing through
those routes. A schedule opens on `ScheduledTransaction.current_occurrence` (the
latest occurrence up to today not skipped, else the next), which the browser's
schedule rows carry as `current_occurrence`. **Match** in the window from a
transaction adds the amount typed to what the split already counts toward that
occurrence, and Review keeps offering an occurrence that a transaction counts toward
only in part. With no candidate, `no_candidate_reason` searches 60 days either side for
an open occurrence sharing an account and reports the first applicable cause: a
nearby one in another currency, every nearby one rejected, the nearest outside the
seven-day window, or no schedule using the accounts. `fsa_hint` classifies an FSA
movement with `fsa_flows` and says whether and how to attach it to a claim. The
wording for each action is `presentation.REVIEW_ACTION_HELP`; GTK shows it as
tooltips and a help line, and the web as titles and a list.

When an actual resolves a planned occurrence, BreadSched preserves the original
occurrence identity, planned date, and expected value so later schedule changes do
not rewrite historical variance.

That link is kept by split:
`Split.plan_allocations` names each occurrence a split counts toward, for an amount,
with the planned date and expected amount at matching. `engine.plan_allocations`
reads them back by occurrence (`occurrence_actuals`) and writes the whole-transaction
form that posting a schedule and Review's **Match** make (`allocate_whole`): the
transaction's *plan legs*, those on income or expense accounts or carrying a
planning purpose (else its positive legs), each allocated in full. A transaction's
share of an occurrence is what it allocates over its plan legs' value, and the
occurrence's applied amount is that share of the transaction's gross, so a whole
match counts exactly what it counted before. `PlannedEvent` carries every actual
(`actuals`), the applied and remaining amounts, and `closed`: a commitment is closed
by a whole match or posting, by being paid in full, or by `closed_occurrences` on
its schedule; an estimate by the end of its period (`planning.period_end`) or
`closed_occurrences`. Review offers and accepts any occurrence that is not closed,
and an estimate whose period ended, for a late purchase (`matchable`). Projection
reads `scenario_events(..., remainders=True)`, which adds after each partly met open
occurrence what remains of it (`remainder_event`); Budget jars draw each actual on
its own date, and only what it allocates when it counts in part, leaving the rest
to unmatched spending. Re-import and editing keep allocations, cut to fit a lowered
split (`fitting_allocations`). Verification no longer reports two actuals on one
estimate as a duplicate occurrence.

## Schedules and formulas

Schedules are templates for dated future events. Recurrence, skips, versions, and
formula-driven splits are part of the schedule semantics.

A **version** (`gen.lib.schedule_versions.ScheduledVersion`, schema 16) is the whole
transaction for some occurrences: a list of `ScheduledSplit` legs that may add,
drop, or change any leg. Its kind is `from` (a date on), `month` (one calendar month
every year), or `once` (one date). `layered_legs` resolves an occurrence: the
template, then the latest `from` version in force, then that month's version, then
that date's `once` version, each applied to the layer below. A version leg's formula
sees the schedule's variables plus `base` (the leg on the same account below, 0 for a
new leg) and `base_total` (the positive total below); `direction = -1` marks a leg
typed in the Decrease column, whose `base` is negated going in and whose result is
negated coming out, so `base * 1.2` means 20% more in either column. A formula over
`base_total` when the layer below moved nothing keeps the leg's `base`. Each
`ResolvedLeg` carries its source (`amount from 2027-01-01`, `formula every
December`), which follows each planned split into Plan and Projection explanations. A
planned occurrence's splits are its legs (`legs_at`), each with its own planning
purpose, investment activity, and source, never the template's splits paired with
them by position: a version may add or drop a leg.
The service (`_version_errors`) refuses a duplicate date or month, fewer than two
legs, an unknown account, a formula that does not read, a `from` version before the
schedule, a `once` version off the recurrence or on a skipped date, and a version
that does not balance (exactly for fixed legs; for formulas, on its first
occurrence). A caller that does not confirm changes to entered occurrences (v1's
`PATCH /schedules/{handle}/versions`, a v1 save without `confirm_entered`, a pay
change) keeps the older rule: a dated version, added or
changed, on or before the schedule's `last_posted` is refused
(`schedule.versions.already_entered`), since entering resumes the day after it (a
version kept unchanged stays, as the record of earlier occurrences).

The editors sort a schedule's changes by time (`schedule_versions.change_timeline`).
The first date not yet entered is the day after `last_posted` for a commitment (its
start, if none was entered) and today for an estimate or a scenario's schedule; the
next occurrence is the first from then that is not skipped. The **current**
transaction is the latest `from` version starting on or before that occurrence, else
the template; a `once` version (even on that occurrence) and a `month` version never
are. **Future changes** are the later `from` versions, every `month` version, and the
`once` versions and skipped dates not yet entered; **earlier** changes are the
superseded `from` versions (and the template, once a version has replaced it; it was in
force until the day before the first one, `template_until`) and the `once` versions
and skipped dates already entered. Nothing is discarded: the plan uses earlier
changes for the dates they covered. A fixed editor cannot show a `from` version with a
formula in its main form, so such a version stays among the future changes and the
template is shown (`places_edits` false, `template_shown`).

The editors' main form shows the current transaction (`shown_schedule`), and its save
carries `ShownCurrent` (the start of the version shown, or none for the template, and
the template as edited among the earlier changes). The service places the edit
(`_place_current` → `schedule_versions.place_current`): unchanged, the current
transaction stays; changed, it is changed in place unless it was already in force for
an entered occurrence, when it stays as their record and the change becomes a new
`from` version on the next occurrence. A version shown that is gone is refused
(`schedule.current.moved`). An editor's save also carries `confirm_entered`: false
refuses, with `schedule.entered.unconfirmed` (its count and first and last dates), any
save that redefines an occurrence already entered (`entered_dates_changed`: a changed
skip, or a changed template or version in force on that date), so the editor warns
that the plan's figures for those dates change but the transactions entered do not,
and saves again with true. `starting_version` gives the editors' (and `scheduled-versions`') new
version: a `from` version as the legs in force the day before, a `month` version as
every leg `base * 1.0`, a `once` version as that occurrence's amounts.

Schema 16 (`migrations._v15_to_v16`) rewrites the four narrower schema-15 changes,
in schedules and in each scenario's schedules, with `versions_from_legacy`: each date
where the transaction's or a leg's amount changed becomes a `from` version with the
amounts then in force (exact for fixed legs), each seasonal month a `month` version
and each one-time amount a `once` version, both `base * A / base_total`. The one
semantic change is deliberate: a month version keeps applying after a later `from`
version, where a seasonal amount stopped once a whole-schedule amount took effect.
Imported schedules must be preserved losslessly when BreadSched cannot reproduce
them safely.

The representative schedule-fidelity matrix defines the current ownership and
execution boundary across native books and generated GnuCash SQLite/XML books:

| Schedule fact | Native definition | Supported GnuCash definition | Unsupported GnuCash definition |
|---|---|---|---|
| Recurrence, bounds, weekend rule | Persist and execute | Refresh from source and execute | Preserve original source structure; read-only and never execute |
| Enabled/automatic flags, enter- and remind-in-advance days | Persist and execute | Refresh from source | Preserve with the protected definition |
| Split accounts, memos, amounts/formulas | Persist exactly | Refresh from source; execute only through the bounded formula engine | Preserve inspectably; never execute |
| Growth policy and dated amount rules | Persist exactly | BreadSched-owned and retained on source refresh | Retained, but cannot make a protected definition executable |
| Skips, one-time adjustments, local formula inputs | Persist exactly | BreadSched-owned and retained on source refresh | Retained as local context only |
| Split planning/investment classifications | Persist exactly | Retain only when the account identifies one split unambiguously before and after refresh | Never guess across ambiguous/restructured splits |

GnuCash may express one schedule as a union of multiple recurrence rows. Its
twice a month is such a union: two `month` (or `end of month`) rows with the same
multiplier and weekend rule on different days, the second starting on its first day
after the first (`gnucash_common.twice_a_month`, for both importers), which is
exactly a `SEMI_MONTH` recurrence and is imported as one. For any other union
BreadSched has no equivalent, so both importers retain all rows, report one
actionable reason, and prevent planning or posting. Selecting the first row would
be a lossy semantic change, even when that row is independently supported.

A schedule's kind (estimate or commitment) is BreadSched-owned: a source refresh
keeps an estimate an estimate, and a disabled schedule named "... (estimate)" (how a
book written to move to GnuCash carries one, `gnucash_common.ESTIMATE_SUFFIX`) is
read back as that estimate under its own name. An estimate suggested from history
keeps its evidence only while it is an estimate: made a commitment in the editor,
the schedule service drops the evidence (`_commitment_keeps_no_evidence`) rather
than refusing the change, as `validate_historical_estimate_adjustment` would.

Unsupported source structure is data, not permission to guess. BreadSched retains
the original formula text and source recurrence representation, exposes an
actionable read-only reason, and excludes the definition from planning, projection,
and posting. A protected definition can be copied exactly with a new identity and
cleared completed/skipped-occurrence state; this does not claim the copied source
structure has become executable. Editing/translation is enabled only after the
current recurrence and bounded formula engines can validate the result.

Editable schedule presentation is an engine-owned projection, not a UI heuristic.
The projection names the primary, funding, and additional fixed splits together
with their ledger directions, or that the schedule is a formula schedule. GTK and
web consume that projection. A formula schedule is edited on the split grid, every
leg as a register's split: its account, memo, and a fixed amount or a formula typed
in an amount column (`FormulaScheduleInput.splits`), so an imported loan payment's
escrow leg changes beside its `ipmt` and `ppmt` formulas. The service
(`services.schedules._formula_legs`) checks every leg — an existing account, a
fixed amount other than zero or a formula the evaluator reads, two legs at least —
and refuses legs that do not balance on the next occurrence to enter
(`schedule.formula.unbalanced`, whose message names the amount and the date). The
user corrects the paying leg's formula; nothing is balanced for them. Formula saves
clone the complete definition and replace the legs, named variables, recurrence,
and ordinary metadata. Every other save path keeps a formula schedule's legs as
they are (`schedule.formula.ownership`).

Import acceptance for a GnuCash formula is defined by the same bounded AST evaluator
that executes it, not by a second character whitelist. Safe arithmetic, supported
financial functions, and the occurrence variables `period`/`i` therefore behave the
same in SQLite and XML imports. Expressions outside that language never gain broader
execution privileges merely because they came from a trusted local book.

Schedule lifecycle operations distinguish a reusable definition from its ledger
history. A duplicate receives a new stable handle and clears `last_posted` and skip
state, while retaining the template's split accounts, values, memos, planning
purposes, formulas, and dated amount rules for review. A draft made from an actual
likewise copies every financial split into an unsaved monthly definition. Its first due
date is one repeat after the actual, which is already in the ledger:
`Recurrence.repeating_after` works it out for each frequency an editor offers, with the
days it falls on, and both editors follow it until a date is typed (#517). The draft
carries the actual's date as `repeats_after`; the browser asks
`POST /api/scheduled/first-due` and sends the date back with the save. Deleting a definition is one
undoable database transaction and never deletes actuals already posted from it.
Deletion is refused while a saved scenario override still names the definition,
rather than leaving an ambiguous dangling replacement. A later authoritative
re-import may restore a deleted imported definition with its stable source identity.

A recurrence occurrence has both a nominal date and an adjusted cash date, plus a
stable one-based occurrence number. Weekend/business-day adjustment may move the
cash date across a month boundary, but it must never change that ordinal. Formula
period variables such as ``period`` and GnuCash-compatible ``i`` use the recurrence
ordinal, not a number reconstructed from the adjusted calendar date.

Any UI that resolves a formula schedule for display must choose a real occurrence
date and use the schedule's complete occurrence context. Resolving a split against
only its persisted named variables omits derived `period`/`i`, incorrectly reports
valid imported loan formulas as unusable, and can display zero. Presentation may
normalize the formula for safe evaluation but must preserve its source text.

The formula language is parsed through a restricted evaluator, never Python
`eval()`. Formula expressions are treated as untrusted imported/user input and must
have bounded, predictable evaluation behavior. Expression depth, node count, and
power magnitude are bounded, raw and normalized text have fixed limits, and all
decimal construction and arithmetic run in a local 64-digit context with bounded
exponents independent of process settings. Non-finite values and syntax, decimal,
arithmetic, recursion, or resource failures cross the API boundary as
`FormulaError`. GnuCash colon-delimited argument syntax and grouping commas are
normalized without rewriting ordinary comma-delimited function calls.

Formula-driven loans own their payment arithmetic. Projection must not separately
inflate a formula loan payment or add generic liability interest to a liability
whose interest is already represented by schedule formulas. Growth scales only a
formula schedule's fixed legs (`projection._escalated_amounts`): an escrow leg grows
while the `ipmt` and `ppmt` legs stay as the loan computes them, and the paying leg
(its spendable-cash leg, else a fixed liability leg such as a card) pays the
difference, so the event stays balanced. A leg in a liability account never grows.
Without a paying leg nothing grows. Each `PlannedSplit` carries whether a formula
computes it (`formula`).

## Due and missed occurrences

Due and missed occurrences are decided through `gen.services.due_review`. It lists
`schedule.review_occurrences`, grouped by schedule: every occurrence through the
review date, plus each schedule's occurrences within its `advance_days` (*enter in
advance*, GnuCash's `advanceCreateDays`/`adv_creation`) or `remind_days` (*remind in
advance*, `advanceRemindDays`/`adv_notify`), each tagged with a `ReviewStage`
(`overdue`, `due`, `advance`, `reminder`). It excludes plan-only estimates,
disabled schedules, and unusable imported definitions. `post_due` posts an automatic
schedule's occurrences up to its `advance_days` ahead, never a reminder. The schedule service
refuses either day count outside 0–999. `resolve_next` enters or skips the one
occurrence `schedule.next_pending` returns (the first after `last_posted` not
already skipped or posted, however far ahead), refusing a stale date, a deferral,
or a schedule with nothing left, through the same write as `resolve_due`. Every caller of `pending_occurrences`
reads the book's payments toward occurrences (`plan_allocations.occurrence_actuals`,
a scan of every linked transaction) through `schedule._payments`, which keeps one
reading per book file and revision and reads afresh inside an open write, so the
Dashboard asking about each schedule costs one scan, not one per schedule. A list of
schedules (the desktop's Scheduled, the browser's Schedules) shows each at
`schedule.listed_date`: its next date from `schedule.next_dates` (which both
`ScheduledPage` and `SchedulesView` carry), or its last occurrence when none is
left; its amount and the legs listed beneath it are that occurrence's `legs_at`,
versions and formulas applied. Every list of schedules (Scheduled's Upcoming and
definition lists in both interfaces, the Dashboard's Pending bills and Expected
income) is rows of `schedule_lines.ScheduleLine`: `line_for_definition`,
`line_for_occurrence`, and `line_for_bill` fill one from a definition, an occurrence,
or a Dashboard row with the facts `book_facts` reads once (the Dashboard's jars from
`dashboard.pending`; the last payment, the latest transaction counted toward any
occurrence through `schedule.occurrence_payments`, or for a card's payment the latest
payment into the card, `inference.card_payments`, looked for in the last 120 days
before the whole history; the accounts of the credit and debit legs).
`ScheduledPage` and `SchedulesView` carry each definition's line by handle and each
occurrence's by `occurrence_key`. `report_layout.SCHEDULE_COLUMNS` is every column,
`SCHEDULE_TABLES` each list's columns shown at first (its earlier default display,
with its own first-column label), and `schedule_cells` words every cell, in the
desktop's date format where it draws them; GTK builds its columns from these, the
browser gets the columns and each row's cells in `/api/scheduled`, and the
Dashboard's tables are `schedule_table`s. A decision names only a schedule handle, a date, and post, skip, or
defer. `resolve_due` recomputes the currently due set immediately before writing
and refuses a whole batch that names a date no longer due, a missing schedule, or
the same date twice, so a stale GTK window, browser page, or script cannot post an
occurrence that another surface already posted or skipped. Accepted posts and skips
commit in one database transaction and one undo step; defer writes nothing. GTK's
due dialog and the web review panel are adapters over this service; the older unreviewed post-all helpers remain for callers that explicitly
post automatic schedules. `DueResolution.transactions` names what was posted, and
GTK opens it in `dialogs/posted_dialog.PostedTransactionsDialog`: a list of what
was posted, the chosen transaction open in the one transaction editor
(`widgets/transaction_editor`, its pages and its split grid), with **Save**
(`save_transaction`) and **Delete…** (`delete_transaction`), each an ordinary
undoable change after which the list rereads the book. The browser review still reports a
count; showing what it posted is on the roadmap.

A schedule stores each leg's value in the transaction currency, never a quantity. Every posting path builds the ledger entry with
`schedule.entered_transaction`, and `schedule.price_legs` gives each leg whose
account holds another commodity its quantity. That quantity is the value over the
latest direct quote on or before the date (else the inverse of one), rounded to the
commodity's fraction. With no quote it raises `UnpricedLegError`: `resolve_due` and
`resolve_next` refuse with `schedule.due.no_quote`, and `post_due` leaves that
occurrence due. Interfaces call `due_quotes` (`DueQuotes` → `DueQuoteNeeds`) before
entering. It names each such leg with its latest price and shares, and the
`QuoteRequest`s worth fetching: a commodity with a quote source whose stored quote
is older than the earlier of the occurrence date and today.
`plugins.quotes.fetch_due_quotes` fetches those requests and stores them through
`store_quotes`; GTK fetches them in a `BackgroundJob`. The interface then asks for
a price or shares where none exists. `ResolveDue.prices` and `ResolveNext.prices`
carry `LegPrice`s. Each is checked against a leg of an occurrence being entered,
saved as a dated `breadsched` price by `schedule.record_leg_price` in the same
database transaction, and, for typed shares, sets the quantity exactly.

## Payroll

`engine.payroll` reads a paycheck from an ordinary schedule; there is no payroll
schedule type. A schedule is a paycheck as of a date when, with its amounts resolved
for that date, it credits at least one income account (gross), debits at least one
Bank or Cash account (net deposit), and every other leg is a debit into an expense
(**tax** when the full account name contains "tax", otherwise **deduction**), a
non-cash asset (**saved**), or a liability (**repayment**). Anything else, including
an unresolvable formula, is not a paycheck, and the breakdown is `None` rather than a
guess. The tax rule is a naming heuristic; it only chooses a group label and the
default lines a pay change scales. `services.payroll.paychecks` lists enabled,
usable schedules whose recurrence has not ended before the date.

A `PayrollTemplate` (income account, deposit account, usual gross, lines each a fixed
amount or a percentage of gross) is BreadSched-owned book metadata under
`payroll_templates`, saved and deleted by `services.payroll` in one undoable metadata
transaction; names are unique ignoring case. `compute_paycheck` rounds each
percentage line to the cent and refuses a non-positive line or net. A paycheck
created from a template goes through `save_fixed_schedule` as an ordinary fixed
schedule; an investment-account line is classified as a contribution and a liability
line pays it down.

A pay change (`plan_pay_change`) is computed from the breakdown on its start date:
the new gross (several income legs are scaled in proportion), each other line set,
scaled by new/old gross, or kept, the first deposit absorbing the difference. The
service saves it as a `from` version at the start date with every leg as a fixed
amount (gross, net, and every changed line), through `save_schedule`, so the
schedule's balance validation and undo apply and earlier occurrences keep their
amounts. It refuses a start before the recurrence, formula legs, month versions,
`once` versions on or after the start (which would change the legs it computed), an
account on two legs, and any `from` version after the start, rather than
reinterpreting them.

## Loans and mortgages

Loan creation is an application-service workflow around `LoanTerms`: GTK and web
collect the same lender-facing terms, preview the shared amortization table, and
submit a typed `SaveLoan` request. The service validates account roles and owns the
atomic schedule/opening-balance mutation. The stored schedule uses `ipmt`/`ppmt`
formulas and an optional opening liability rather than freezing the preview into
fixed splits.

A loan ends with its term: `build_schedule` sets the recurrence `count` to the number
of payments. Schedules stored without one get it when loaded
(`ScheduleLegs.end_with_loan`, for a book's schedule and a scenario's), from the third
argument of an `ipmt` or `ppmt` whose second is `period`, so every consumer of the
recurrence sees the same end and no migration is needed. It leaves alone an end already
chosen, a loan whose latest `from` version is all fixed amounts, and an imported GnuCash
loan, whose formulas number the payment `i` and whose end GnuCash states.

A mortgage payment is one balanced transaction described along several financial
dimensions. BreadSched must show the complete amount leaving the payment account
because that is the household's dated liquidity requirement, while also classifying
the transaction's components so expense, debt, escrow, and net-worth reporting remain
economically correct. The complete payment and its components are two descriptions
of the same dollars: a parent payment row is informational and must never be added to
its children in a section or grand total.

The approved representative monthly payment is:

| Component | Amount | Ledger and economic effect |
| --- | ---: | --- |
| Principal | `$800` | Checking decreases and the mortgage liability decreases |
| Interest | `$1,150` | Checking decreases and interest expense increases |
| Escrow funding | `$450` | Checking decreases and the restricted Escrow asset increases |
| **Complete payment** | **`$2,400`** | **Checking decreases once by `$2,400`** |

Plan must present the `$2,400` prominently as cash required. Its classified detail is
`$1,150` ordinary interest expense, `$450` escrow planning expense, and `$800`
debt-principal flow. Net cash change is negative `$2,400`; it is not the payment plus
those three components. Projection applies the balanced ledger effects on the payment
date: Checking falls by `$2,400`, the mortgage liability falls by `$800`, Escrow rises
by `$450`, and immediate ledger net worth falls only by the `$1,150` interest. The
linked house's market value does not change because a payment occurred; equity rises
through the separate reduction in debt.

Escrow intentionally has different Plan and ledger timing. Monthly escrow funding is
the household commitment Plan recognizes, while Projection retains it as movement
from spendable cash to a restricted asset. When accumulated Escrow later pays tax or
insurance, Projection reduces the asset and recognizes the ledger expense and
net-worth effect, but Plan does not count a second expense because the funding was
already planned. Shortages, refunds, vendor credits, and cash returns retain the
direction-sensitive escrow rules rather than being forced through the ordinary
monthly-payment case.

Dashboard and other liquidity views use the complete `$2,400` pending obligation,
not merely its interest component. Plan, Projection, Dashboard, comparisons, GTK,
web, and printable reports must consume shared mortgage-payment report data so every
surface uses the same non-additive grouping. One actual mortgage transaction resolves
the entire scheduled occurrence even when the realized principal/interest/escrow
allocation differs from the estimate; variance retains the expected and actual
component detail without creating several competing occurrences.

Extra-principal payments, lender fees, escrow adjustments, refinancing, sale, and
origination remain explicitly distinguishable. In particular, purchasing a
`$400,000` house with an `$80,000` down payment and a `$320,000` mortgage creates a
`$400,000` asset, reduces Checking by `$80,000`, and creates a `$320,000` liability.
Excluding closing costs, immediate net worth is unchanged: the purchase price is not
a `$400,000` household expense, the down payment is an asset conversion, and the loan
is financing. Closing costs and later interest are expenses; principal remains debt
reduction. Every report must therefore count each dollar exactly once within each
financial measure while keeping the full dated cash requirement visible.

## Escrow

Escrow is a restricted asset kind even when GnuCash stores it as `BANK`. Projection
therefore tracks its balance as a holding rather than spendable cash. Funding an
escrow asset from cash is recognized as household planning expense at funding time.
A later expense-account payment out of escrow reduces the asset but subtracts the
covered portion from planning expense, including proportional treatment of partial
escrow payments. The ledger transaction remains unchanged and balanced throughout.

Escrow recognition is a shared transaction-boundary interpretation, not a mutation
of splits or account classes. It first removes transfers between escrow accounts,
then allocates draws across positive expense legs and vendor credits across escrow
restorations. A remaining positive escrow movement is funding only when the event
has a spendable-cash outflow or income source; otherwise it is a manual/balance-sheet
adjustment. A remaining negative movement reverses planning expense only when it is
returned to spendable cash; otherwise it is an adjustment. Allocations are exact and
proportional when multiple escrow or expense accounts share one transaction.

This distinction makes combined mortgage payments dimensionally clear without
settling the separate mortgage Plan-presentation design question: interest remains
ordinary expense, escrow funding is an `ESCROW_FUNDING` planning flow and expense,
and principal remains a `DEBT_PRINCIPAL` flow that reduces the liability. Plan detail,
Projection detail, web responses, and printable Projection reports use explanations
from the same recognition result. Projection does not hide or clamp a negative
escrow holding; it preserves the reconciled state and emits a warning when an event
creates or worsens the shortfall. Exact imported GnuCash ledger facts remain source
owned, while the locally selected Escrow account type remains BreadSched owned on
re-import.

## Credit-card payments

Credit-card payment configuration is account-owned: paid-in-full versus carried
balance, usual carried payment, payment day, and optional Bank/Cash payment account
are one durable definition. Scheduled and Upcoming derive a non-persisted
`AccountPaymentDefinition` from it, and Dashboard consumes that same definition.
This avoids a copied schedule becoming a conflicting second source of truth. A
stable derived handle supports selection, but the editor returns to the account and
the derived occurrence is never posted automatically.

Before the due date, the current obligation is the live balance for a paid-in-full
card or the lesser of live balance and usual payment for a carried card. Once
unpaid and overdue, that occurrence is frozen at the account balance on its due
date; a second next-cycle occurrence contains only subsequent card activity, so the
statement amount is held exactly once. Any positive card payment funded by a
cash-like account resolves the overdue occurrence, even when partial, and the next
occurrence then uses the entire current balance normally. Merchant refunds and
payment reversals do not resolve it. Any enabled usable explicit/imported schedule with a
positive leg against the card suppresses the derived definition. Plan and
Projection pay the same cards (`schedule.planned_card_accounts`: a payment day and
payment account, not hidden, not covered by a schedule). The projection sizes each
payment from the card's projected balance on its payment day, after that day's
events, as it sizes drawdowns, and the Plan takes the same payments from that run
(`plan_timeline`, below); they pay what the card's settings say (`card_payment_amount`: the whole balance, or the
usual payment capped at it) from its payment account, as `EventSource.CARD_PAYMENT`
events that inflation and growth never scale. A card paid in full accrues no
Projection interest, its purchases paid within the grace period. Earlier the
derived definition produced no future payments at all, so planned spending on a
card never left cash and the Projection's card debt grew without end. A finished
bounded schedule stops suppressing the account definition once all of its
occurrences have been posted or skipped.

## Scenarios and Projection

Scenarios change assumptions and planned activity without rewriting the base ledger.
They may add, alter, suppress, or override planned schedules. Assumptions may be
dated and account-specific so future behavior can change without hard-coded
retirement or lifecycle special cases in the engine.

Projection advances state through dated financial events and the intervals between
them. Base is the canonical expected plan, or "reality": it is derived from the
current ledger, book-level baseline schedules and estimates, and Base assumptions.
A saved scenario is an alternative layered over that state, never a second ledger
or an independent copy of Base. Reopening any scenario therefore recomputes it
against the current book, so new actuals and unmodified baseline schedules remain
honest inputs.

Scenario differences are explicit and explainable. Schedule replacements and
suppressions are sparse overrides of Base, while scenario-only events add to it.
Annual and account-specific assumptions use the same rule: a newly derived scenario
inherits each Base value until the user enables and changes that particular override.
Changing Base then flows through every inherited field without disturbing local
overrides. Plan, Projection, comparisons, and both scenario managers expose whether
an effective value came from Base, the saved scenario, or one of its dated overrides.

`Projection.runway()` returns a `CashRunway`: the horizon in months, the months
covered before the first month that closes with negative cash, that month, the
lowest cash and its month, the first goal shortfall, and each drawdown account the
engine recorded as running out (`Projection.depletions`, set the first time a
drawdown withdraws less than it asked for). `presentation.runway_lines` and
`runway_comparison_text` word it for GTK's projection notes, the browser
(`runway`, `runway_notes`, and the comparison's `runway` and `runway_comparison`),
and print.

`engine/projection` calculates; `engine/projection_result` holds what it returns
(`Projection`, `MonthRow`, `MonthLedger`, `ProjectionProgress`, the month-detail
types, and `compare`), which `projection` re-exports. The bridge, print, CSV
export, and presentation import only the result module, and an architecture test
keeps the result module from importing the engine.

Each reporting month's `MonthLedger` records opening and closing stocks per account
and the exact flows and effects between them, and the engine raises rather than
return a month whose `reconciles()` check fails. `engine.projection_bridge` states
that identity for people without recomputing anything: from one ledger, or a run of
consecutive ledgers (a month or the whole horizon), it builds a `StockBridge` for
Cash (opening + planned cash flow + cash interest), Investments (opening + planned
movements + performance), Debts (opening + principal movement + interest), and Net
worth (cash + investments − debts, so planned flows net of transfers + cash interest
+ performance − debt interest). Each bridge reports its explained total and the
unexplained difference, which is zero for any month the engine accepted; the terms
are summed from the ledgers, so a defect would show as a non-zero difference rather
than being absorbed. GTK's month explanation, the web month report and projection
response (`bridges`), and `breadsched project --bridge` all render these bridges.

Scenario records persist an explicit inheritance flag and stable sets of field/account overrides;
cached projection results are never stored. A saved scenario may name Base or another
saved scenario as its assumption parent. Resolution walks that chain from Base through
each parent and then applies the child's stable field/account overrides; provenance
continues to name the scenario that supplied each effective value. Writes reject
missing parents and cycles, and deletion refuses a scenario that still has children,
so reparenting is always explicit. Every other scenario item is inherited the same
way (`Scenario.INHERITED_ITEM_KINDS`): dated periods, schedule overrides (estimates,
alterations, suppressions), one-offs, opening overrides, goal and reimbursement
overrides, and drawdowns. `item_key` gives each list item an identity (a period's
start and end, an alteration's baseline schedule or an estimate's handle, a
drawdown's handle; the keyed kinds use their dict key), so a child's own item of the
same identity replaces the parent's, and `inherited_removals` (stored by kind and
key) leaves an inherited one out. The store attaches the parent's effective items
on load (`attach_parent_items`, beside its assumptions) and never stores them in the
child; the engines read `effective_*`, which is the parent's kept items then the
child's own (a child's period applies after the parent's on the same start). Over
the book server a scenario travels in `wire_serialize` form, the stored form plus
what it resolved, so a remote client sees the same inheritance. `set_inherited_item`
leaves out or restores one item; removing a drawdown or deleting a period removes
the inherited one as well, and clearing a goal or reimbursement change leaves the
parent's out, so each reads as "not in this scenario". Skipping an inherited
estimate's occurrence from a child's Plan copies the estimate into that child. An
older record has no removals, so its children simply begin to see their parents'
items.

A projection counts every recorded transaction in its window that no planned event
counts as its actual (`planning.recorded_event`, `EventSource.RECORDED`), so one
that starts in the past reaches each account's ledger balance by `today` (a
`project` argument, defaulting to the real date). Before `today` the ledger stands
in for the plan where both would count the same money: an estimate's occurrence
whose period ended with nothing linked to it is left out (`_lapsed_estimate`), and
generated card payments start at `today`. A past commitment still unmet stays, as
it is still due; one paid by hand without being linked counts twice until Review
links it.

`_advance_event_state` grows a holding only while it is above zero: a negative
balance compounded at the investment return fell faster as the return rose, so a
higher return lowered investments and net worth. Each such holding is named once in
the projection's warnings.

The Plan and the Projection are one engine. `planning.plan_events` is
`projection.plan_timeline`: a projection run over the Plan's window with `flat`
set, so no growth, inflation, interest, or return applies anywhere (a zero
assumption timeline and every account's own rate zero), and the run's
`Projection.planned_events` are the Plan's events. Those are every planned
occurrence (each estimate's, past or not, for plan-versus-actual), the card payments
the run sizes from each card's balance on its payment day (applied from `today`,
listed for the Plan before it too), and the drawdowns it sizes; not the recorded
transactions, which the Plan reads as actuals. The runs are cached per book revision,
scenario, window, and `today`, since one Plan asks for the same run several times.

A schedule's formulas may name `price` and `shares` (`lib.scheduled.SHARE_NAMES`)
when exactly one of its legs is in a security account
(`engine.share_prices.security_leg`; the schedule service refuses any other with
`schedule.price.account` and checks the amounts at a stand-in price). The store
attaches a `share_values` resolver to each such schedule it loads, baseline or
scenario: the latest quote on or before the occurrence, never later than today, in
the reporting currency per share, and the shares held then. So entering, previews,
and the Plan use it unchanged, and a security without a quote leaves the formula
unreadable and the schedule unusable rather than valued at zero. The Projection
models each security holding as shares at a price: the opening price is that
latest quote, `_advance_event_state` grows it at the holding's own rate (so value
stays shares × price), rounded to the projection's money precision as each step's
growth is (an exact unrounded product gains digits every step, so a long projection
slowed year by year), and every movement of a holding buys or sells shares at the
current price, rounded to the security's unit. An occurrence of a `price`
schedule is re-evaluated on its date at that modeled price and the shares held
(`_priced_event`) and is never escalated as well. `MonthLedger` carries each
holding's closing price and shares and the shares moved, and
`ProjectionAccountDetail` reports them. A drawdown stays an amount of money; the
shares it sells are those moved.

`services.schedules.remove_scenario_schedule` takes one scenario event out (its own
copy, and the inherited one through the removals). Saving an estimate given as
`current` keeps its handle, so an edit replaces it rather than adding a second. An older record that stored a
complete assumption snapshot loads each stored value as a local override, so an
established forecast cannot change on upgrade.

Saved-scenario lifecycle writes use one typed service across GTK and web.
Creation/update, duplication, deletion, reparenting, and baseline-schedule
suppression validate stable scenario identity, unique names, parent existence and
cycles, dependent children, and source schedules before an atomic write. Base
assumption persistence and dated overrides share a separate projection-assumption
service because Base is book metadata rather than a saved scenario record.

Reporting periods aggregate projection state but do not drive it.

### Months short of cash

`Assumptions.shortfall` is a `lib.shortfall.ShortfallRule`: whether months short of cash
are covered, the minimum cash, a tax rate for each kind of account sold from, the date
retirement accounts may be used, and the borrowing rate. It is on by default and stored
with the Base assumptions and with each scenario. A scenario inherits it whole:
`Scenario.set_shortfall` marks it the scenario's own (`overrides_shortfall`) only while
it differs from the parent's, and the scenario then stores it. It is not in
`assumption_overrides`, whose unknown names an older version refuses to load; an older
version ignores the rule and drops it on saving, so there is no schema change.

`_ProjectionRun._run_month` plays a month, and only when it ends below the minimum
(or anything is unfunded) covers it. If a contribution could be paused
(`engine.shortfall.pausable`: every leg takes from spendable cash or adds to an
investment account, so never a paycheck's), the run goes back to the state it copied at the
start of the month and plays it again without them. Replaying keeps the interest and
drawdowns of the days after a skipped contribution right, which undoing it at the month's
end would not. `_cover_shortfall` then sells on the month's last day, in `sale_order`
(taxable before retirement, each largest first), grossed up for tax and never more than
is held. Each sale is an ordinary two-legged placeholder event, so classification,
shares, and month detail need no special case; its tax is an expense. What is left goes
into `debts["Unfunded"]`, a liability that has no account, accrues at the borrowing rate, and
is repaid from cash above the minimum. So every reconciliation, bridge, and balances
chart includes it as a debt. Cash is allowed below zero between two dates of one month,
and earns nothing there, as only the month's end decides whether it is short.

A month that is over is never covered, as the ledger says what happened, and neither
is a `flat` run, so the Plan shows the shortfall itself. `Projection.cover`
(`ShortfallCover`, `None` when the rule is off) carries the first month of each step,
the totals, and the first short month's largest payments;
`presentation.shortfall_cover_lines` words them for every interface.

GTK's Projection controls edit nothing until **Apply** (`ProjectionView._apply`): a
refresh keeps what is waiting, `_collect` returns a detached scenario, and a percentage's
text, not its slider, is the value, so one outside the slider's range is not cut back.

Schedule growth is explicit enough to be explainable. The current model supports
`auto`, `none`, `income`, and `inflation`; `auto` is a compatibility/default policy,
not an excuse to hide ambiguous economics. A formula schedule's formula legs never
grow; its fixed legs grow (with income if one is income, else with expense
inflation, under `auto`), its paying leg absorbing the difference. Mixed
gross-to-net payroll grows as one balanced income event.

A planned change states the amounts for its date, so growth is anchored there
(`_ScheduleGrowth.anchor`, `_AssumptionTimeline.escalation_since`): factor one on the
start of the last `from` version that changes the amounts (`amount_change_dates`; one
that only moves them to another account or rewords a memo is no anchor), then one year's rate, as assumed then, on each
anniversary of its month. A version starting before the projection is anchored at the
projection's start, as the template is. A `once` version whose legs state their
amounts (`ScheduledVersion.states_amounts`) is never grown; one that adjusts `base`,
and every `month` version, scales what is in force and grows with it.

Economic-sense tests are required in addition to bookkeeping reconciliation. A
projection that balances mathematically can still be financially wrong.

## Historical estimates

`engine/estimates` gathers a category's planned and actual history from the book and
turns it into proposals; the statistics it applies (robust sample, typical amount,
recurrence and next start, cadence, trend, seasonality, and confidence, with their
evidence types) are pure functions in `engine/estimate_history`, which never reads
the book. `estimates` calls them through the module (`estimate_stats.…`), and an
architecture test keeps `estimate_history` free of database and planning imports.

Scheduled commitments and estimates use the same underlying event model. Historical
analysis produces an unsaved schedule draft; Base and saved-scenario UIs must route
that draft through their ordinary schedule editor before persistence. The draft
preserves inferred cadence and seasonal month amounts, but the user's reviewed
values are authoritative. Cancelling performs no write. Once saved, the estimate
becomes planned activity itself, so rerunning analysis asks only for residual
unplanned need rather than repeatedly suggesting the same amount.
Historical category actuals supply gross inferred need, including actuals matched
to an earlier schedule. The selected future plan supplies coverage: committed
schedules and planning-only estimates contribute their category splits once, using
the next twelve planning months as a calendar-month profile. One monthly-history
pass records gross activity, applied coverage, residuals, escrow adjustments,
transaction counts, and month-of-year samples before any proposal scoring. This
observation result is kept separate from cadence, trend, seasonality, confidence,
funding, and final proposal assembly. Historical scheduled
occurrences are not also subtracted, since a schedule may have ended or changed
amounts. Calendar-month matching retains the exact future year/month rather than
collapsing it to a month number. Sustained full coverage through the remainder of
that rolling year may bound a monthly bridge estimate before the replacement starts;
an isolated future event cannot do so. Annual, biennial, and triennial history keeps
its inferred interval and advances the last observed date to the next due date.
One observed event alone is insufficient evidence for recurrence and is therefore
offered only as a reviewed one-time draft.

Estimator confidence is evidence, not a probability claim. It combines completed-
month coverage, sample depth, the proportion retained after conservative anomaly
handling, and median absolute deviation relative to the typical amount. Outlier
removal requires at least six active months and must retain at least three; every
exclusion is reported to the user. Calendar-month cadence inference recognizes
stable multi-month intervals independently of day-of-month drift, while weekly and
multi-year rules retain their dedicated date-gap semantics.

Those thresholds, confidence weights, cadence and trend tolerances, seasonal
criteria, variability bands, and funding-candidate tie-breaks belong to one immutable
versioned rule object passed through the estimator. Each proposal's structured
evidence contains the complete applied policy and its stable version; an accepted
draft retains that evidence. A policy change therefore receives a new version and is
rechecked against the independent historical-estimation golden book, whose authored
calculations cover spike handling, funding selection, recurrence anchors,
seasonality, trend selection, and confidence arithmetic. The rule version is
explanatory evidence, not a claim that the confidence score is a probability.

Historical estimation also interprets transactions before aggregating account
history. Flow-account legs paired with reinvested dividend/interest, investment-fee,
or rollover activity are investment bookkeeping rather than recurring household
income or expense. Funding-account inference retains occurrence frequency and uses
spendable cash only as the deterministic tie-breaker, so a loan-principal,
retirement, or restricted-asset leg cannot displace an equally observed cash
counterpart. The same transaction-boundary exclusions apply to historical cadence
evidence and matching future coverage.

Planning-relevant balance-sheet legs are estimated separately from flow-account
categories. The estimator uses the same explicit-or-inferred classification as
Plan for retirement saving/distributions, debt principal, and benefit/FSA funding;
taxable investment contributions and withdrawals retain their investment-activity
classification. A proposal identity includes account, counterpart, and purpose so
opposite activity on one holding remains independently reviewable. Future coverage
matches the account and classifications before it is subtracted, and duplicate
cash-counterpart annotations on a retirement distribution count only once.

## Savings goals

A `SavingsGoal` (`gen/lib/savings_goal.py`, table `savings_goal`) names an asset
account, a target amount, a start date, a target date, dated extra allocations, and
an optional closing date. The goal owns no ledger transactions: what it sets aside is
an earmark on its account derived on demand, never stored, so a back-dated income
posting or allocation is reflected immediately.

`engine.savings_goals.goal_progress` computes the earmark the way a bill's reserve is
computed, with the same income rules (`engine.cash_flow`: an income occurrence counts
once posted, or while still in the future), so a missed paycheck funds neither a bill
nor a goal. From the start date the timeline is cut at each allocation; in each
segment the open gap is funded in proportion to *income received in the segment /
income expected through the target date* (elapsed time when no income is expected).
Allocations are set aside in full on their dates, the whole target is set aside from
the target date on, a closed goal sets nothing aside, and amounts stay exact until
they are quantized once to the reporting fraction. Goals are limited to
reporting-currency asset accounts, so no conversion is implied.

Payments are the splits allocated to the goal's key
(`goal_spending.goal_payments`; [matching](matching.md#spending-a-goal)). `set_aside` is
what was saved less what was spent, floored at zero; a payment larger than the jar
advances the rest from other money (`advanced`), which counts as funded, so the timeline
is also cut at each such payment and later income funds only what is still open.
`remaining` is what is still to save and `over` what was spent beyond the target.
`planning.goal_payment_events` puts the payments in the Plan as planned up to the
target; the Projection does not read them, since they are past and in its opening
balances, and `goal_purchase_events` models only what is not yet spent.

The liquidity requirement (`Dashboard.required_liquid`, *Needed within N days*)
keeps every jar's money back: each overdue bill's unpaid amount, every bill's and
estimate's `held` (`Dashboard.jar_rows`, `jars_held`; an overdue row's `held` fills
the next occurrence, a generated card payment's is the payment itself and is counted
once, and an estimate's past date is not owed), plus what the bills and estimates
due within the period still need beyond their jars less the pay scheduled in the
period, never below zero. Pay in the period funds only what the jars lack; it never
releases money already in a jar. The cash-flow chart steps down by the same bills
and estimates.

The Dashboard subtracts `goals_held` from Free to spend (`available`) alongside the liquidity
requirement: the whole earmark of a goal in a cash-like account, but only the part
of a non-cash account's earmarks its balance does not yet cover. Cash, months
covered, and the emergency fund are unchanged. Transfers into a goal's account stay
transfers and are never projected as expenses.

Goals are pinned across scenarios. `Scenario.goal_overrides` changes a goal's target,
date, or inclusion in one scenario, applied to copies by
`engine.goal_projection.effective_goals`; the goal itself is never written.
`project_goals` runs after the event projection: it starts from the actual earmark
the day before the scenario, funds each month's gap from that scenario's own
projected income, and holds the whole target from the target month. Projection rows
carry `goals_set_aside`, `goals_held`, and `cash_after_goals`, milestones record
whether projected cash covers goal money, and `first_goal_shortfall` is the first
month cash covers bills but not goals. A goal in a non-cash asset account is
compared with that account's projected closing balance (`MonthLedger.closing_holdings`,
passed to `project_goals`) in its target month against every earmark on that account
then (`GoalMilestone.account_close` and `account_held`); an account excluded from
projection has no balance, so `covered` stays `None`. `GoalMilestone.as_dict` is the
one JSON shape the web returns. Plan lists goals whose target date falls in its
range with what they have actually set aside.

A goal override can also model the purchase (`GoalOverride.purchase_on`,
`purchase_account`). `planning.goal_purchase_events` turns it into a scenario-only
`ONE_OFF` planned event (placeholder, two balanced splits: the target into the
purchase account, out of the goal's account), so Plan and Projection share it and it
is never escalated. `project_goals` sets nothing aside from the purchase month on,
and the milestone records the purchase. `services.savings_goals.set_goal_override`
refuses an incomplete purchase, a date before the target date, and an account that
is not a non-placeholder expense or asset other than the goal's own; leaving the
goal out drops the purchase.

`services.savings_goals` owns validation and every write (save, allocate, close,
reopen, delete, and scenario overrides, which a goal deletion removes in the same
undo step); allocations cannot exceed the target, and deleting a goal's account is
refused by reference verification. `presentation` gives GTK, web, and print the
same status and milestone wording.

## Budget jars

`engine.budget_jars` treats every scheduled outflow and every savings goal as a jar
and reports dated fills and draws; nothing is stored. A schedule's jar is per account
it spends into: its expense legs, or, with none, its non-cash asset or liability
legs (a loan payment). Each occurrence is filled by the dated income occurrences of
its cycle (`cash_flow.income_occurrences`, so missed past income fills nothing and
future income is expected), in proportion to each income's share of the cycle's
income, exactly the Dashboard's bill reserve; the shares are rounded to the
reporting fraction with the last taking the remainder. With no income in the cycle
the whole amount fills on the cycle's first day. The occurrence's planned draw is on
its planned date, and the actual draw is the matched transaction's legs in that
account on its posting date (`planning.scheduled_events`). Every other posting to a
jar account in the jar's currency, from the account's first cycle start, is an
actual draw too (`_unmatched_draws`), so a bundle's actual equals the Plan's
category actual for that account less what a goal paid for: it joins the account's only jar, or its only
estimate, and otherwise a `JarKind.UNMATCHED` "Unmatched spending" jar with no fills.
A matched transaction's leg is drawn once, by its occurrence. Occurrences up to
`_HORIZON_DAYS` after the range are read so a later-due occurrence still fills inside
it. A goal's fills are the changes in what it has ever saved
(`target − goal_progress(...).remaining`) on
income, allocation, payment, target, and period-end dates. Its payments are its actual
draws, and no other jar's; one beyond the target is brought back to zero with a
`lapsed` event. Closing it lapses what is left, or, when no payment was ever matched,
draws it as the purchase.
`reporting_periods` only groups those dated events. A scheduled jar's level carries
in every earlier event: occurrences are read from the earliest schedule's start, and
the opening level is every fill less every actual draw and lapse dated before the
range. A bill's earlier leftovers and overspending count, and an unmatched
occurrence's money stays in the jar until matched or skipped. An estimate's period
runs from its date to the day before its next occurrence (or through its end date
when it is the last), and `_lapses` adds a `lapsed` event the day after it ends:
the jar's level then less the fills already made for later occurrences, so a
leftover or an overspend never carries forward. Periods ending
after today lapse what they would hold with no more spending, as later levels
assume; `JarPeriod.lapsed` totals them. A goal's level is its earmark. Jars
bundle by account and currency, and totals never add
currencies together. `report_layout.budget_jars_layout` prints the report; the GTK
`BudgetJarsDialog` (Plan → Budget Jars) and the browser (`/api/budget-jars`) show
it.

## Retirement drawdown

`Scenario.drawdowns` holds `Drawdown` rules: monthly withdrawals from a holding
account into spendable cash from `start` (on its day of the month, clamped to short
months) until an optional `end`. A rule withdraws either `annual_amount` / 12, grown
by the scenario's expense inflation at each anniversary of `start` when `escalate`
(the rate in effect on that anniversary, from the dated assumption timeline), or
`annual_rate` / 12 of the account's projected balance on the withdrawal date. The
amount depends on projected state, so the projection's `_Drawdowns` sizes each
withdrawal inside the event loop: it advances balances to the date, after that day's
planned events, then applies an ordinary scenario-only `ONE_OFF` placeholder event
(two balanced splits), so ledger classification (a retirement account's withdrawal
is a retirement distribution), the conservation bridge, and month detail need no
special case. A withdrawal is capped at the balance (in whole units of the reporting
fraction, rounded down, so the applied leg never overdraws it), with one "runs out of
money" warning. Every other planned event that withdraws from an investment or
retirement account is held to it the same way (`_within_holdings`): all its legs are
scaled by the share the account can still pay, so what reaches cash shrinks with it,
the scaled event replaces the listed one the Plan shows, and the account is added
once to the depletions and warnings. Recorded transactions are never scaled; a rule whose account is not a projected holding, or whose target is not
projected spendable cash, is left out with a warning. Drawdowns never post; the
Plan counts them as the projection sizes them (below), and a child scenario inherits
them like its other items. Rules are stored inside the
scenario's serialized document, so there is no schema change; a version without
drawdowns ignores them and drops them if it saves that scenario.
`services.scenarios.save_drawdown` and `remove_drawdown` own validation and writes:
the source must be a non-cash asset and the target spendable cash
(`drawdown_accounts`, both excluding placeholders and projection-excluded accounts),
exactly one of a positive amount or a rate in (0, 1], and an end not before the start.
`Scenario.account_references` names every account a scenario uses (rates, opening
overrides, one-offs, dated periods, goal purchase accounts, and both drawdown
accounts); whole-book and change verification both use it, so deleting any of
those accounts is refused. The GTK `DrawdownsDialog` (from the scenario manager) and
the browser's **Retirement drawdowns** section call the same services through
`/api/scenario/drawdown/save` and `/delete`, whose adapter only parses input (a
browser percent is divided by 100 as a decimal, never a float) and returns the
scenario payload with its `drawdowns`; `/api/scenarios` lists `drawdown_sources` and
`drawdown_targets`.

