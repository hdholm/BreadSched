# Code signing policy

BreadSched is applying to have its Windows installer signed by the
[SignPath Foundation](https://signpath.org/). **No release is signed yet**: until a
release's notes say that its installer is, check the download against that release's
`SHA256SUMS`. This page says how signing works once it starts.

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by
[SignPath Foundation](https://signpath.org/).

## What is signed

- `BreadSched-<version>-setup.exe`, the Windows installer, is signed. Windows then
  shows **SignPath Foundation** as its publisher.
- The Python and GTK programs and libraries inside the installer come from
  [MSYS2](https://www.msys2.org/) and carry no signature of ours. The uninstaller,
  which the installer writes on your computer, is not signed either.
- The Linux packages, the Flatpak bundle, and the Python packages are not signed this
  way. `SHA256SUMS` covers every file of a release, the signed installer included.

## How a release is signed

The installer is built from the public
[source code](https://github.com/hdholm/BreadSched) by GitHub Actions, on GitHub's own
machines, from the commit on `main` that passed every test. The build is submitted to
SignPath, which checks that it came from that repository, and a person approves each
release before it is signed. The signed installer is then checked, installed and
exercised again before it is published. Nothing else is signed: not pull requests,
test builds, or programs from other projects.

## Who does what

- Committers and reviewers: [hdholm](https://github.com/hdholm), the maintainer. A
  change proposed by anyone else is reviewed before it is merged.
- Approver of signing requests: [hdholm](https://github.com/hdholm).

Everyone with one of these roles uses multi-factor authentication on GitHub and on
SignPath.

## Privacy

This program will not transfer any information to other networked systems unless
specifically requested by the user or the person installing or operating it.

Two features reach other computers, and only when you use them:

- **Online quotes.** When you ask for current prices, BreadSched contacts the source
  you chose for each security or currency: [tsp.gov](https://www.tsp.gov/), the
  [European Central Bank](https://www.ecb.europa.eu/), or
  [Alpha Vantage](https://www.alphavantage.co/), which receives the symbol and your
  own Alpha Vantage key. If Finance::Quote is installed, it contacts the sources it
  supports for the symbols you gave it. Amounts and account names are never sent. Those
  services' own privacy policies apply.
- **A shared book.** Opening a book that another computer shares connects to the
  server you name.

## Reporting a problem

If a signed file looks wrong, or you think something was signed that should not have
been, report it privately as the
[security policy](https://github.com/hdholm/BreadSched/security/policy) describes. You
can also write to SignPath at support@signpath.io.
