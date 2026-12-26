# BreadSched Household Financial Manager roadmap

This file is the **authoritative source for unfinished BreadSched feature work**.
What each release delivered is in [`CHANGELOG.md`](CHANGELOG.md).

Published releases are listed on the repository's GitHub Releases page, each with
its notes and verified artifacts. A version is released only when `main` carries
its release notes; a merge without new notes publishes nothing.

## Next

- **Book-server requests over HTTP sometimes go unanswered on Windows CI.** A test
  request to the local server occasionally gets no status line within its timeout
  (30 s), after a refused request and on an ordinary read alike; seen only on
  Windows under pytest-xdist, in about one Windows test job in fifty. A log showed
  the server answering after the client had given up, so the request waits inside
  the server. The server holds its port exclusively, every refusal reads its body
  first, each test has its own user directory, the user directory runs its schema
  script only while a table is missing, and a token's use is written down at most
  once a minute, so an ordinary request no longer takes a write lock on the user
  directory. Keep this item until the Windows test jobs run a week
  without it; until then, time each step of a request on Windows.

## Soon

- **Signed builds.** The betas so far are unsigned. The release workflow can have the
  SignPath Foundation sign `setup.exe`, but stays off until the maintainer's application
  is accepted and [the settings](docs/design/validation-and-releases.md#signing-the-windows-installer)
  are made. Then release a signed installer and replace the "not yet code-signed"
  notes in the README, User Guide, and website. The uninstaller stays unsigned: NSIS
  makes it inside the build, which must not be able to sign.
- **Submit the Flatpak to Flathub** (the maintainer's account and review; releases
  already attach a tested bundle). Keep wheel and source releases available.
- **Documentation site.** The website (`scripts/build_site.py`) already carries the
  packaged guide with its navigation and Pagefind search; give it a version per
  release, so the online guide can match an installed version, keeping the guide
  usable as a standalone document and packaged for offline help; a documentation
  generator must not become a runtime requirement.
- **Setup guide beyond the United States.** The setup guide (a `setup` breadlet)
  splits only US Social Security and Medicare out of a paycheck and lumps the rest
  of the withholding into one income tax line. Add each supported country's payroll
  contributions (Canada's CPP and EI, the UK's National Insurance) and a separate
  state income tax line, from tables kept current each year, and let the guide
  suggest savings goals and an emergency-fund target from its answers.
- **Ask before losing changes in every editor window** (#504). The register, the
  transaction and posted transactions windows, and the FSA claims window now ask
  **Save**, **Discard**, or **Cancel** before changes are lost, through
  `BoundedWindow.unsaved_changes`. Give the remaining editor windows (account,
  schedule, payroll template, savings goal, rule, scenario, and reimbursable expense
  editors) the same check, and the browser's editors (whose **Close** still discards a
  changed form) a shared equivalent.
- **First-run tour.** A guided, skippable tour for opening or importing a book
  (a new book can already start from the setup guide), reviewing the Dashboard's setup state, due items, category remaining, backup, and
  Plan, using the same offline guide content with contextual GTK and web entry
  points and no tutorial transactions written into a real book.

## Later

The rest of this file is unscheduled.

### Architecture

- **Interactive screens as breadlets.** The Plan, Projection and Expense Explorer stay
  their own screens. Make them breadlets only once breadlets integrate with the
  whole application (choosing a scenario, a category cell, or a period, and editing
  what the screens edit), not as read-only copies of the screens.

- **Book server follow-ups.** Long operations (imports, quote fetches, projections)
  as jobs with progress and cancellation once a client is another process (a
  projection over a host shows its result without progress), and Expense Explorer
  reusing its own result for a cell's detail over a host rather than asking the host
  again.

- Split oversized modules/functions where ownership is clear. Split large GUI test
  modules only when the resulting fixture ownership and runtime isolation improve;
  do not optimize for a line-count threshold alone.

### Register workflow

- Consider whether split transactions can be supported with explicit per-split
  categorization rules rather than a guess.

### Scheduled transactions and loans

- Continue widening safe editing only where complete split/recurrence/import
  semantics can be round-tripped accurately.

- Consider additional custom recurrence patterns only when their occurrence
  identity, bounded generation, import mapping, editing, and round trip are all
  unambiguous.

- Consider richer formula assistance only on top of the existing safe formula
  language; never add Python `eval` or a second formula dialect.

- Link and unlink a schedule's documents in the browser, as its transactions'
  documents are linked there; today the browser lists them and only the desktop
  links them.
- Show the browser's due review results with edit and delete, as the desktop's
  Posted transactions window opens each in its transaction editor (#328).

### Investment and retirement modeling

- Keep deterministic projection as the normal model; any later Monte Carlo engine
  should remain a separate optional analysis.

### Projection and scenarios

- Add deeper account explanations to Projection.

- Evolve assumptions toward extensible dated rules (salary changes, retirement,
  pensions/Social Security, temporary expenses, mortgage payoff) instead of
  hard-coded special cases, as dated assumption periods already do for rates.

- Add a custom per-schedule growth rate only if it can be explained cleanly
  within the scenario-assumption model.

- Improve projection caching/reuse without storing stale calculated scenario
  results.

### FSA / benefit accounts and claims

- Expand claim/import automation without conflating benefit availability with the
  custodial account ledger balance.

### Import and GnuCash interoperability

- Continue representative GnuCash compatibility fixtures for accounts,
  transactions, reconciliation, commodities, schedules, formula loans, and unusual
  but valid structures.

- Add reviewed commodity/security mapping where imported identifiers cannot be
  matched safely and extend price import to additional source formats where present.

- Import scheduled transactions from additional formats where represented
  reliably.

- Cover richer transfer/category mapping and real-world QIF/OFX deviations.

- **Portable archives.** A versioned portable archival format for the household's
  ledger and planning data, with a human-readable manifest, integrity verification,
  provenance, re-import tests, and explicit disclosure of anything that cannot be
  represented. (Moving a book to GnuCash as a new GnuCash book is done.)


### Storage, integrity, and recovery

- Longer term, separate planning resolutions/classifications from imported ledger
  records where doing so materially simplifies synchronization and ownership.

### GTK, web parity, and reporting

- Continue real GTK runtime testing for selections, dialogs, focus transitions,
  model replacement, multiple windows, and GTK API-version differences.

- Improve actionable errors and native desktop polish without moving financial
  logic into GUI code (first-run help is the tour above).

- **Accessibility baseline.** Audit complete keyboard operation,
  logical focus order and visible focus, screen-reader names/relationships for
  controls and tables, text/UI scaling, and contrast. Add automated coverage where
  reliable and keep a short manual GTK checklist; accessibility remains required
  for release quality but is intentionally below the current financial workflows.

### Packaging and release quality

- Keep macOS behavior isolated behind a small platform layer and evaluate a native
  macOS artifact now that releases carry the Flatpak.

- Improve crash recovery, diagnostic logging, and privacy-safe error reporting.

### Project governance and community health

- Extend the pull-request template and issue forms as contribution patterns
  emerge. Add a code of conduct when the project is ready to invite a broader
  contributor community rather than copying one without an enforcement/contact plan.
