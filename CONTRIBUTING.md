# Contributing to BreadSched

BreadSched manages financial records and projections, so changes should favor
correctness, explainability, and preservation of user data over convenience.
These expectations apply to every contribution.

## Developer Certificate of Origin

Every commit contributed through a pull request must carry a `Signed-off-by:`
trailer certifying the [Developer Certificate of Origin, version 1.1](https://developercertificate.org/).
The name and email in that trailer must match the commit author's canonical identity
after applying the repository's `.mailmap`. Create it with `git commit --signoff` (or
`git commit -s`) after setting the author identity that should appear in project
history. A sign-off is a contributor certification, not a substitute for reviewing
the patch.

You are the author of what you submit and are responsible for its financial
behavior, tests, licensing, privacy, and source provenance, whatever tools helped
write it. If a tool wrote a material part of a commit, name it in an `Assisted-by:`
trailer directly below the sign-off (not `Co-authored-by:`; a tool makes no
certification). [`AGENTS.md`](AGENTS.md) has the instructions for coding agents.
Never put user financial data or credentials in a commit message or pull request.

## Development principles

- Keep accounting, persistence, and projection rules in shared domain/service  
  layers. GTK, web, and CLI code should present shared services rather than
  reimplement financial logic. Apply presentation changes consistently to GTK,
  web, CLI, API, and printable output wherever that behavior is exposed.
- Give each rule one implementation, and call it wherever the rule applies: GTK,
  web, CLI, the Plan, the Projection, and reports reach the same function rather
  than each computing the answer again (a schedule's next date, what counts as an
  occurrence's actual, how a value is classified). Before writing logic, look for
  the function that already decides it; when two places decide the same thing
  differently, move them both onto one shared function in the same change, and
  test that function rather than each copy.
- Keep web route parsing in `web.resources` and every request handler in a
  `web/*_resource.py` adapter; the `web.context.Api` request context carries only
  the open book. Parse controls several adapters share once, in `web.controls` or
  `web.schedule_controls`. Moving a handler should preserve the full response, saved
  controls, scenario comparison, and error contract in route-level tests.
- A book is used in the desktop and the browser. The command line starts them and
  keeps only work that has no window or that a script runs: creating, checking,
  migrating, backing up, and restoring a book; the server's users, tokens, and
  sharing; GnuCash and file import, export, and write-back; online quotes; document
  folders; and reports. Do not add a command that repeats what a window does. Add a
  kept subcommand to the `cli/*_commands.py` module for its area, with its parser in
  that module's `register(add)` and its handler beside it; `cli/main.py` only builds
  the parser and dispatches. Shared helpers belong in `cli.common`; document
  each command in the User Guide overview's **Command line** section.
- For web financial writes, presentation adapters may assemble typed service inputs,
  but the shared service must own financial validation and the entire transaction.
  Cover a rejected request with a before/after persistence assertion.
  Scenario schedule changes require that same assertion against the saved scenario,
  including its override list.
- Keep `gen/` (domain, storage, engines, services) standard-library only. A
  third-party package may be used in an adapter or presentation only once
  [the design](docs/design/architecture.md#dependencies) records its reason, licence,
  packaging (wheel, Flatpak, Windows, RPM, DEB), and behavior when it is missing;
  make network-facing packages optional extras and add each package to the
  architecture test's allowlist for that layer only.
- Preserve exact monetary arithmetic and double-entry invariants. Do not
  introduce binary floating-point calculations for money.
- Valuation presentation must disclose the selected quote's date and source, or
  a missing reporting-currency quote and ledger fallback. A quote disclosure is
  not a currency-conversion rule; never silently add unlike currencies.
- Preserve imported or otherwise unsupported data losslessly. If an editor
  cannot safely reproduce a structure, expose it read-only rather than silently
  normalizing or discarding it.
- Maintain GTK/web parity when a feature is intended to exist on both surfaces.
- Declare a desktop view's command in `gui/view_catalog.VIEW_ACTIONS` rather than
  adding a button to the view: the menus then list it, the toolbar shows it while
  its view is current, and a command on the selected row (`row=True`) is also in
  that row's right-click menu and greyed out until the view enables it
  (`BaseView.enable_commands`). Buttons inside a view only change what it shows;
  see the placement rule in
  [User interfaces](docs/design/user-interfaces.md#gtk-window-toolbar-and-tabs).
- Build a desktop dialog on `widgets.bounded.BoundedWindow`: start it with
  `self.frame(topic)` and end it with `self.actions(...)`, and take a notes field
  from `notes_view()`. Its margins, Help row, button order, main button, labels,
  and fields then follow the
  [desktop consistency rules](docs/design/user-interfaces.md#desktop-consistency-rules),
  which `TestDesktopConsistency` checks in `tests/test_architecture.py` and
  `tests/test_gui.py`.
- Add a report, a Dashboard item, a setup guide, or a file format as a breadlet
  registered in `gen/plug` (shipped ones in `plugins/breadlets`, `plugins/importer`,
  `plugins/export`), so every interface lists it. A report or Dashboard breadlet
  reads only through the book server it is given and returns a `ReportDocument`
  with each chart's exact values beside it; a setup breadlet reads the same way and
  returns a `SetupProposal`, which only the book server's `apply_setup` writes; see
  [Breadlets](docs/design/breadlets.md).
- Treat the repository's [`ROADMAP.md`](ROADMAP.md) as the canonical backlog of
  unfinished work. When a pull request delivers part or all of a roadmap outcome,
  remove what it delivered (narrowing a bullet to what remains) rather than
  appending status to it, and record the delivered outcome in
  [`CHANGELOG.md`](CHANGELOG.md).
- Record each changelog entry under `## Unreleased`, newest first. Preparing a
  release renames that heading to the release's version.
- Keep documentation roles distinct:
  - `README.md` is the product/developer entry point, not a place for feature
    walkthroughs (those belong in the User Guide);
  - `website/` holds the website's own pages (the staged walk-through and money
    basics); the site renders the User Guide, changelog and roadmap rather than
    copying them, so keep a feature's description in the guide. Rerun
    `scripts/site_screenshots.py` when an interface changes enough that its
    pictures would mislead. To preview search, install Pagefind
    (`pip install "pagefind[extended]"`) and run `scripts/build_site.py --search`;
    the application never needs it;
  - `PRIVACY.md` is the privacy policy, also a page of the site. A change that sends
    anything new over the network, or adds to what a problem report fills in, updates
    it and its *Last changed* date in the same pull request;
  - `src/breadsched/USER_GUIDE.md` is the packaged user guide's interface-neutral
    overview, with the `breadsched` command in its **Command line** section, and
    `src/breadsched/guide/desktop.md` and `guide/web.md` give each interface's
    steps. Put what a feature does and its
    rules in the overview and the steps in the matching part, and link between
    them;
  - `DESIGN.md` and its parts under `docs/design/` record the implemented
    architecture, ownership, invariants, and rationale, not development history or
    future work; put a topic in the part that owns it;
  - `ROADMAP.md` is the only future-work list; and
  - `CHANGELOG.md` records what each release changed for its users, concisely,
    with schema, compatibility, security, and financial-correction notes. It starts
    at the first beta.
  Every pull request reviews these documents and records a disposition for each,
  as described in [Document review](#document-review).

## Tests are part of the change

Every pull request that changes behavior must add or update tests for that behavior
and run them. Prefer a focused regression test that fails for the original defect
and passes after the fix. Documentation-only work is validated by the existing
documentation checks (local links, packaged guide parts and their links, release
notes); add a test when the change introduces a contract such checks can hold, such
as a new executable example, packaged file, or cross-document link. Never write a
test that asserts preferred wording, and never edit a test file only to satisfy a
rule.

Write the complete tests even when the machine at hand cannot run them. No
internet access, no display or desktop library, or no Perl is a reason to gate a
test, never to leave it unwritten, weaken its assertions, or replace it with only a
mocked double. Keep
the fast, deterministic tests that fake the outside world, and also write the tests
that exercise the real thing: live services, the real external tool, the installed
package. Gate each with a marker or a skip whose reason names the missing
capability and how to supply it (for example `@pytest.mark.network`, which runs
only with `BREADSCHED_NETWORK_TESTS=1`, or a skip when Finance::Quote is not
installed), so a less constrained machine or a scheduled workflow runs them as
written. Each pull request reports which of its tests ran, and which were skipped
or failed only for a missing capability and where they are expected to run.

Tests must be generic. Do not copy names, account identifiers, transaction labels,
amounts, dates, memos, institutions, or other user-specific data into fixtures just
because real user data exposed a defect. Reduce the case to the smallest neutral
example that still exercises the behavior. For example, a bug involving two splits
against the same expense account should be represented with neutral labels such as
`component A` and `component B` and arbitrary balanced values.

When a bug is specific to imported structure, use synthetic or deliberately
sanitized fixture data that reproduces the relevant format semantics without
embedding personal financial information.

Core tests may run concurrently under pytest-xdist. Tests must therefore use
pytest-provided temporary paths or other worker-local resources and must not assume
exclusive ownership of fixed ports, filenames, environment state, or process-global
mutable objects. GTK runtime tests also run in four xdist workers in CI (`make
test-gui-parallel`, under a session bus). Each test's application gets an identity
that includes its worker, its own settings directory, and its own book, so keep new
GTK tests free of process-global widget state; `make test-gui` remains the serial
path for diagnosing a failure. The `populated_book` fixture is imported once per
pytest process and copied for each test (importing it for every test was most of the
GTK suite's time); a test that also asks for `gnucash_sqlite_path` gets a book
imported from that file, so the import source the book remembers is its own. Prefer
`populated_book`, or a small book the test builds, to a fresh import. The GTK CI job
runs the GTK tests serially and in four workers, and the rest of the suite with a
display present (`pytest -m "not gui and not performance" -n auto`), so a GTK test
is never run a third time. Its serial run is four jobs, each a quarter of the tests
(`BREADSCHED_TEST_PART=2/4`), because a process keeps the windows it built
and slows with each one. To repeat a failure, run the same part
with the seed the job printed (`--randomly-seed=N`). The **GTK4 interface**
check passes only when all of these jobs do. Every test run, including a plain `pytest` or
`pytest -n auto`, puts the windows on a private virtual X display when `Xvfb` is
installed (`xvfb` on Debian and Ubuntu, `xorg-x11-server-Xvfb` on Fedora): each
pytest process starts its own server before GTK loads (`tests/private_display.py`)
and uses GTK's X11 backend even from a Wayland session. The windows therefore never
reach your desktop, and many workers cannot overload your compositor, which on
GNOME/Wayland crashed GTK inside its Wayland event handling. Set `GUI_VISIBLE=1`
(for example `GUI_VISIBLE=1 pytest -m gui`) to watch them on your own display;
without `Xvfb` the current display is used.

Rendered web views are checked in `tests/test_web_browser.py`, which drives
headless Chromium through Playwright and skips when Playwright or Chromium is not
installed. The page's JavaScript is one classic script per area in
`web/static/` (listed, in load order, by `web.transport.SCRIPTS`); add a view's code
to its area's script, keep `core.js` free of view code, and leave start-up in
`app.js`, which loads last. Check every script with `node --check`. When you change
how a script builds a view, install `playwright` in the
development environment and run that file (set `BREADSCHED_CHROMIUM` to a Chromium
executable if Playwright cannot find one). Keep a static assertion in `test_web.py`
for anything the browser test guards, so CI without a browser still catches it.

Randomized/property-based tests should use generic generated data and state the
invariant they protect. Realistic performance tests belong under the `performance`
marker and must time only the operation under test, not fixture/book construction.
Performance thresholds should be loose enough for ordinary CI variability while
still detecting the regression class they were introduced to prevent.

The Linux-only bounded mutation gate covers reporting currency selection and
commodity-tagged Amount behavior. Install `mutmut==3.8.1` in the development
environment and run `python scripts/check_mutation_baseline.py` to reproduce the
fresh measured baseline. The script creates its own temporary checkout to avoid
reusing mutation cache. When a mutant's result is unexpected, it prints the test that
killed it and a replay of its tests, and it leaves a report in `build/mutation-report`
(CI keeps it as the `mutation-report` artifact); see `docs/quality/mutation-baseline.md`. Review survivors and update the documented exemption and
ratchet only after a deliberate measurement, not merely to make a failing gate pass.

## Issues and security reports

Report bugs and limited feature requests with the issue forms; broader plans belong
in `ROADMAP.md`. Report a suspected vulnerability privately, as `SECURITY.md`
describes, never in a public issue. No issue, report, or pull request may attach an
unsanitized financial book, GnuCash file, statement, or screenshot of real accounts;
the forms require confirming this. `.github/CODEOWNERS` names the maintainer as
reviewer for every path.

## Pull-request workflow

BreadSched development uses focused GitHub pull requests. When work is naturally
sequential, use a stacked series whose bases preserve the intended review order.
Retarget a dependent pull request to `main` after its parent merges.

Use `Fixes #N` or `Closes #N` only on the pull request that completes the entire
issue. Earlier members of a stack should use `Related to #N` so merging a partial
slice cannot close the issue prematurely.

Before opening or updating a pull request:

1. Start from the 'main' branch on GitHub.
2. Make one coherent change at a time. Review every major document and record its
   disposition in the pull-request description, as described in
   [Document review](#document-review). The application version changes only when
   a release is prepared (see [Releases](#releases)).
3. Add or update focused tests for changed behavior (see
   [Tests are part of the change](#tests-are-part-of-the-change)).
4. Run `git diff --check` while developing and `git show --check` on the final
   commit.
5. Compile changed Python modules.
6. Run focused tests, then the broadest practical suite. GTK runtime tests on a
   real GTK environment are authoritative for GUI behavior.
7. Run the repository quality gates, especially Ruff and mypy. `make check` is the
   preferred final local verification when dependencies are available. The
   `make typecheck-extended` gate covers CLI, web, and GUI modules, including
   diagnostics from their imports. GTK runtime tests remain necessary: dynamic
   PyGObject APIs without type stubs cannot be fully checked by mypy.
8. Preserve a single coherent commit where practical and verify its parent and
   tree before publication.
9. Verify every commit has the required DCO sign-off
   (`git interpret-trailers --parse`).
10. Push a named feature branch and open a pull request against `main` or the exact
   preceding branch in a documented stack. Record scope, tests, version, related
   issues, and dependency/merge order in the description.
11. Monitor the complete GitHub Actions run. Correct failures on the same branch
    and refresh every dependent stacked branch so its parent is exact.

## Document review

Every pull request **reviews** each of these documents against its changes and
records a **disposition** for each one in the pull-request description:

- `README.md`, `AGENTS.md`, `CONTRIBUTING.md`, `DESIGN.md` (with its parts under
  `docs/design/`), `ROADMAP.md`, `CHANGELOG.md`, `src/breadsched/USER_GUIDE.md`,
  and each part in `src/breadsched/guide/` (`desktop.md`, `web.md`).

A disposition is one of:

- **Updated** — what changed and why.
- **Reviewed; no change needed** — with a short, concrete reason, such as "no
  command-line behavior changed" or "makes no claim this change affects".
- **Not applicable** — only when the document cannot be affected, with the reason.

A document must be changed when the pull request makes it inaccurate or
incomplete: new or changed user behavior needs its rules in the User Guide overview
and its steps in each affected interface part; architecture, invariants, and
their reasons need `DESIGN.md`; delivered roadmap outcomes leave `ROADMAP.md`; every
change a user would notice needs a `CHANGELOG.md` entry; a changed workflow or instruction needs `CONTRIBUTING.md` or
`AGENTS.md`. Otherwise "reviewed; no change needed" is the right answer: do not add
status sentences, restate implementation history, or make content-free edits just
to touch a document. A no-change disposition is still a review, not a blanket
exemption, and the documents must be accurate when the pull request merges.

The User Guide explains how a feature works, not only which button to press. For a new
or changed feature, say what it means in plain words, give a small worked example with
numbers, cover the cases a user will meet (too much, too little, too early, undone), and
say how it affects the features around it: what it changes in the Plan, the Dashboard,
the Projection, and the jars, and what it leaves alone. If the design of the feature was
explained to someone to get it agreed, that explanation belongs in the guide. The
sections on [spending a goal](src/breadsched/USER_GUIDE.md#spending-a-goal) and
[how the Plan spreads estimates](src/breadsched/USER_GUIDE.md#how-the-plan-spreads-estimates)
are the pattern.

Examples:

- **Runtime feature** (for example a new Dashboard card): User Guide overview and
  the desktop and web parts updated; `DESIGN.md` updated if it adds or
  changes architecture; `CHANGELOG.md` updated;
  `ROADMAP.md` updated if it delivers a listed outcome; `README.md` "reviewed; no
  change needed" unless it changes what the README promises.
- **Internal refactor** with no behavior change: `DESIGN.md` updated if module
  ownership or boundaries moved; the User Guide and its parts "reviewed; no change
  needed — no user-visible behavior changed"; `CHANGELOG.md` "reviewed; no change
  needed" for the same reason.
- **CI or packaging change**: `CONTRIBUTING.md` or `DESIGN.md` updated where they
  describe the changed workflow; User Guide install steps updated only if what
  users download or run changed.
- **Documentation-only correction**: the corrected document updated; the others
  "reviewed; no change needed" unless they repeat the corrected claim; existing
  documentation checks run.

Report any verification gap (a platform or runtime not run locally) in the
pull-request description.

## Releases

Versions are calendar versions, `YYYY.M.D.PATCH`: the day the release was prepared,
without leading zeros (as PEP 440 writes them), and a patch number that counts fixes
to that release. `breadsched.RELEASE_STAGE` says whether it is a `beta` or `stable`
release; a beta is published as a GitHub pre-release.

Releases are opt-in, not automatic for every merge. To prepare one:

1. build the Flatpak on the newest GNOME runtime Flathub supports: with Flatpak and its
   `flathub` user remote set up, `python scripts/flatpak_runtime.py` compares it with the
   manifest's `runtime-version`, and `--update` changes the manifest. Merge the change
   only when CI's Flatpak job passes on it;
2. set `__version__` in `src/breadsched/__init__.py`;
3. move the changelog's `## Unreleased` entries under a heading for that version,
   keeping an empty `## Unreleased` above it;
4. add `docs/releases/vVERSION.md` using the exact application version and the
   required compatibility, upgrade/rollback, and verified-artifact headings enforced
   by `scripts/check_release_notes.py`;
5. add the version, newest first, to the `<releases>` of
   `data/org.breadsched.BreadSched.metainfo.xml`, which software centres show
   (`tests/test_desktop_integration.py` holds it to the version, the stage, and the
   notes); and
6. refresh the website's pictures with `scripts/site_screenshots.py` when the
   interface they show has changed.

The **GNOME runtime** workflow makes the same comparison every week and opens a pull
request when Flathub supports a newer GNOME. It needs **Settings → Actions → General →
Allow GitHub Actions to create and approve pull requests**. An automated commit carries
no DCO sign-off, so the maintainer takes it over with
`git commit --amend --reset-author --signoff` and pushes it, which also starts its CI.
It proposes each version once: closing the pull request declines that version.

A merge to `main` whose version has no notes, or whose version is already tagged at
an earlier commit, runs the release workflow but publishes nothing. Merging the
release also republishes the website, whose guide pages include the changelog.

After that notes file reaches `main`, the release workflow waits for the
complete CI push run to succeed and verifies that the tested commit is still
the tip of `main`. It then builds and installs the distribution, checks that
the installed wheel's `breadsched --version` line equals the one
`breadsched.versioning.version_summary()` gives for the tested source (so the
check follows the native schema; it must never hard-code a schema window),
creates an annotated tag on that exact commit, publishes the human-reviewed
notes, and attaches:

- the wheel and source distribution;
- the Windows installer, built, installed over the newest published installer,
  exercised, and uninstalled on Windows from the same commit by the workflow's
  `windows-installer` job;
- the Flatpak bundle, built and installed in its sandbox (`flatpak-bundle`);
- the Debian/Ubuntu and Fedora packages, built and installed on their
  distributions (`linux-packages`); and
- `SHA256SUMS` covering all of them.

An existing tag must resolve to the same commit; an existing release is never
overwritten. A later `main` commit that keeps an already-tagged version, such as a
documentation-only or CI change, is reported as not selected rather than failing
the release run; set a new version to select a new release.

## Static and style hygiene

- Keep Ruff import ordering and formatting clean.
- Run `make fmt` to apply lint fixes and formatting. `make check` and CI enforce
  `ruff format --check` across source, tests, examples, scripts, and `packaging/`
  alongside lint checks.
- Keep lines within the configured length limit.
- Avoid mypy type reuse problems such as assigning incompatible meanings to one
  local variable.
- Do not commit generated files, build artifacts, or `__pycache__` directories.
- Do not regress the versions of GitHub Actions already in use without a deliberate
  reason and corresponding roadmap/documentation update.

## Commit and review scope

A patch should be small enough that its accounting, persistence, or UI effects can
be understood during review. If a change uncovers a larger design problem, fix the
safe, well-understood part and record the remaining work in `ROADMAP.md` rather
than expanding the patch unpredictably.

The full CI matrix takes roughly half an hour on every pull request and again on
`main`, so prefer fewer, larger pull requests: a pull request should carry a
complete feature across its interfaces (service, GTK, web, and print) as
separate reviewable commits, rather than one pull request per layer. Keep each
commit coherent so the review can still follow it step by step.

For changes that affect imported GnuCash data, scheduled transactions, scenarios,
projection, reconciliation, or persistence, explicitly consider round-trip and
backward-compatibility behavior before making the data editable.
