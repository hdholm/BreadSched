# Security policy

BreadSched keeps household financial records on your own computer. Please report
security problems privately so they can be fixed before they are described in
public.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting: on the repository's **Security** tab,
choose **Report a vulnerability**. Do not open a public issue, discussion, or pull
request for a suspected vulnerability.

Describe the problem, the BreadSched version (`breadsched --version`), the
interface (desktop, browser, or command line), and the steps that show it.

**Never attach an unsanitized financial book**, GnuCash file, bank statement, or
anything else containing real account numbers, balances, or transactions. Reduce
the problem to a synthetic example (for instance, `breadsched sample` creates a
synthetic book) or describe the structure that triggers it. The same rule applies
to every issue and pull request; see `CONTRIBUTING.md`.

## Submitting a fix

Submit a fix through the private report, not a public pull request, whose diff would
disclose the problem before a release corrects it:

1. Report the vulnerability as above, and say that you have a fix.
2. Work in the advisory's temporary private fork. If the advisory does not offer you
   **Start a temporary private fork**, ask the maintainer there to create it.
3. Branch from the latest `main` and follow [`CONTRIBUTING.md`](CONTRIBUTING.md):
   include a regression test that uses synthetic data, and sign off every commit
   (`git commit -s`).
4. Run `make check` and report the result. GitHub Actions does not run in a temporary
   private fork, so say which checks you could not run.
5. Open the pull request inside the private fork, with the usual description. Do not
   push the fix to a public fork or branch.

The maintainer reviews and merges the fix from the advisory, releases it, and then
publishes the advisory. Hardening that corrects no exploitable problem can be an
ordinary public pull request.

## Supported versions

Only the newest release is supported. Fixes are made on `main` and released in the
next version; earlier versions are not patched.

## Scope

Examples of what to report:

- the browser interface accepting a request from another site or another local
  user, or serving anything other than its own page, stylesheet, and scripts;
- an imported file (GnuCash, OFX, QIF, CSV) that can write outside the book, run
  code, or exhaust memory or disk;
- a book, backup, or attachment written with broader permissions than the user's
  own, or financial data written to logs.

Wrong financial results are serious bugs but not usually security issues; report
them as an ordinary issue with a synthetic example.
