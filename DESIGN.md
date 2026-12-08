# BreadSched Household Financial Manager design

This document describes BreadSched as it is implemented: its boundaries, who owns
each concern, the invariants the code keeps, and the reasons for its main choices.
It is not a history and not a list of future work: what each release changed is in
[`CHANGELOG.md`](CHANGELOG.md), user-facing rules and steps are in the
[User Guide](src/breadsched/USER_GUIDE.md), and unfinished work is in
[`ROADMAP.md`](ROADMAP.md). Detailed acceptance evidence lives in the tests named
here and in `docs/quality/`.

This file holds the product boundary; each other part of the design is its own
document under `docs/design/`, listed below.

Contents:

1. [Product boundary](#product-boundary)
2. [Architecture and ownership](docs/design/architecture.md)
3. [Domain model and exact money](docs/design/domain-model.md)
4. [Storage, transactions, and recovery](docs/design/storage.md)
5. [Dated planning and scenarios](docs/design/planning.md)
6. [Commitments, estimates, goals, and matching](docs/design/matching.md)
7. [Valuation and reporting](docs/design/valuation-and-reporting.md)
8. [Breadlets: reports, Dashboard items, setup guides, and file formats as plug-ins](docs/design/breadlets.md)
9. [Household workflows](docs/design/household-workflows.md)
10. [Interoperability and source ownership](docs/design/interoperability.md)
11. [User interfaces](docs/design/user-interfaces.md)
12. [Security](docs/design/security.md)
13. [Users and access](docs/design/users-and-access.md)
14. [Validation, packaging, and releases](docs/design/validation-and-releases.md)

## Product boundary

BreadSched is a household-finance application. Its long-term direction is to cover
the household ledger, planning, scenario, projection, reconciliation, investment,
and related workflows needed for household finance without attempting
to introduce business-accounting breadth.

GnuCash compatibility is a core architectural constraint rather than a one-time
migration feature. Imported data
must retain enough identity and semantics for users to continue maintaining an
existing GnuCash book while using BreadSched-specific planning and projection.

GTK4 is the reference interface and Linux is the primary native desktop target.
The web interface is required to maintain functional parity. Other platforms may
ultimately use GTK packaging or a web-based presentation, but those are delivery
choices over the same application services and financial engines.
