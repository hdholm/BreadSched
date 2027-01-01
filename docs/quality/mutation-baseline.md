# Bounded money mutation baseline

This gate checks two shared financial contracts: reporting-currency identity in
`src/breadsched/gen/engine/currency.py` and commodity-tagged arithmetic in
`src/breadsched/gen/lib/amount.py`. It selects `tests/test_money.py`,
`tests/test_currency.py`, `tests/test_valuation.py`, and `tests/test_activity.py`.
The selected tests include direct currency precedence, empty-book fallback,
commodity fractions of 1/10/100/1000, tagged amount operations and comparisons,
and the surrounding valuation and activity consumers.

The first measured pilot generated 123 mutants. Before the added direct currency
and Amount tests, 59 were killed, 40 survived, and 24 lacked an applicable test.
A new full run after those tests on Linux with mutmut 3.8.0 and Python 3.12, and
after `reporting_currency_label` (the code a chart's currency is labelled with) was
added to `currency.py` with direct tests for a configured code, the USD default,
and an empty legacy book, yielded the table below. mutmut 3.8.1, which the gate has
used since pytest 9.2 removed the private `Item._nodeid` that 3.8.0 read, reproduces
the same counts:

| Result | Count |
| --- | ---: |
| Generated | 130 |
| Killed | 125 |
| Survived | 5 |
| No tests, skipped, suspicious, timeout, segfault | 0 |

Later additions to `currency.py` (such as `fraction_places`) brought the run, as of
2027.1.1.0, to 135 generated and 130 killed; every added mutant is killed, and the
same five survive. The ratchet below still compares against the measured 125/129.

The `reporting_fraction__mutmut_2` survivor changes
`commodity_fraction(db, reporting_currency_handle(db))` to
`commodity_fraction(db, None)`. Both select `book_currency(db)` and return its
fraction or the same default in a legacy empty book; it is equivalent under the
current contract. The gate exempts only this exact mutant and verifies that it is
still present as a survivor. The other four survivors change exception wording in
Amount validation. They remain counted, so the baseline is **125 killed out of 129
eligible mutants**. There are no platform-specific exemptions: this pure-Python
slice runs only on Linux because mutmut requires fork support.

`python scripts/check_mutation_baseline.py` uses a fresh temporary copy on every
run, pins the mutation tool in CI, and fails when the killed/eligible score falls
below 125/129 or any mutant has an incomplete result. The ten-minute CI timeout
bounds a stalled run. The measured local mutation phase took under five seconds;
the timeout includes installation and CI variability. When the two selected source
files or tests change, rerun and review the survivors before deliberately raising
the threshold. Expand the source selection in a separate measured change rather
than slowing the normal cross-platform matrix.

## Tracing an unexpected result

mutmut runs each mutant's tests in a worker whose output it discards, so a failing
gate used to say only which mutant was unexpected. The check now sets
`BREADSCHED_MUTATION_FAILURES`, and a hook in `tests/conftest.py` records each failing
test's id and traceback under the mutant being run. When a mutant's status is not the
expected one (the equivalent mutant killed, or any incomplete status), the check
prints, before it fails:

- the mutant's status, mutmut exit code, and duration;
- the failure recorded while mutmut ran it, naming the test that killed it;
- a replay of its mapped tests in full, with the mutation and without it, which shows
  whether the failure reproduces and whether it needs the mutation at all.

Every run also writes a report to `MUTATION_REPORT_DIR` (`build/mutation-report`
locally): mutmut's statistics, each mutant's status and exit code (`mutants.txt`),
the recorded failures, and the explanation of any unexpected mutant. CI uploads it as
the `mutation-report` artifact even when the gate passes, so a failing run can be
compared with a passing one.
