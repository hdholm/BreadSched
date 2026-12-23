"""The packaged user guide: an overview plus one part per interface (#181).

``USER_GUIDE.md`` is the interface-neutral overview, with the command line in its
own section; ``guide/desktop.md`` and ``guide/web.md`` give the steps for the two
interfaces a book is used in. Every interface shows all three parts through this
module, so relative Markdown links between the files (which also work when browsing
the repository) resolve to a part and heading the same way everywhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources
from posixpath import basename

__all__ = [
    "GUIDE_PARTS",
    "HELP_TOPICS",
    "GuidePart",
    "GuideLink",
    "guide_part",
    "ONLINE_GUIDE",
    "heading_slug",
    "help_target",
    "online_url",
    "read_guide",
    "resolve_link",
]


@dataclass(frozen=True, slots=True)
class GuidePart:
    #: Stable identifier used by the CLI, the web route, and the GTK switcher.
    id: str
    title: str
    #: Path of the Markdown file inside the ``breadsched`` package.
    resource: str


GUIDE_PARTS: tuple[GuidePart, ...] = (
    GuidePart("overview", "Overview", "USER_GUIDE.md"),
    GuidePart("desktop", "Desktop", "guide/desktop.md"),
    GuidePart("web", "Browser", "guide/web.md"),
)

_BY_ID = {part.id: part for part in GUIDE_PARTS}

#: The guide on the website, where each part is ``<part id>.html`` and has search.
#: It follows the newest version; the packaged guide matches the installed one,
#: and needs no network.
ONLINE_GUIDE = "https://hdholm.github.io/BreadSched/guide/"
_BY_FILE = {basename(part.resource): part for part in GUIDE_PARTS}


def online_url(part_id: str = "overview", anchor: str | None = None) -> str:
    """The website's copy of part ``part_id``, at heading ``anchor`` when given."""
    page = f"{ONLINE_GUIDE}{guide_part(part_id).id}.html"
    return f"{page}#{anchor}" if anchor else page


def guide_part(part_id: str) -> GuidePart:
    """The part with ``part_id``; raises ``KeyError`` for an unknown one."""
    return _BY_ID[part_id]


def read_guide(part_id: str = "overview") -> str:
    """The Markdown of one part, exactly as shipped in the installed package."""
    resource = resources.files("breadsched").joinpath(guide_part(part_id).resource)
    return resource.read_text(encoding="utf-8")


def heading_slug(heading: str) -> str:
    """The anchor a heading gets, as GitHub forms it: ``"Plan and projection"`` →
    ``"plan-and-projection"``."""
    text = re.sub(r"[`*_]", "", heading).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


#: Contextual help: a workflow's **Help** button opens this heading in the
#: guide part for its interface (``desktop`` or ``web``). Each heading exists in
#: both parts; a test keeps them so.
HELP_TOPICS: dict[str, str] = {
    "csv-import": "Import a CSV statement",
    "import": "Import files",
    "held-import": "Review held GnuCash changes",
    "writeback": "Write changes back to GnuCash",
    "move-to-gnucash": "Move to GnuCash",
    "breadlets": "Breadlets",
    "reconcile": "Reconcile a statement",
    "online-quotes": "Online quotes",
    "specific-lots": "Choose the lots a sale sells",
    "tax-year": "Tax year",
    "jars": "Budget jars",
    "scheduled": "Scheduled activity",
    "due-review": "Review due transactions",
    "payroll": "Paychecks and pay changes",
    "plan": "Plan and projection",
    "expenses": "Expense Explorer",
    "net-worth": "Net worth history",
    "rules": "Categorization rules",
    "reimbursables": "Reimbursable expenses",
    "goals": "Savings goals",
    "find": "Find transactions",
    "accounts": "Accounts",
    "dashboard": "Configure the Dashboard",
    "prices": "Exchange rates and security prices",
    "loans": "Loans",
    "fsa-claims": "FSA claims",
    "transactions": "Enter transactions in a register",
    "protect": "Protect and recover a book",
    "preferences": "Preferences",
    "reports": "Reports and breadlets",
    "setup": "Set up a new book",
}

#: The interfaces that show contextual help, and the guide part each opens.
HELP_PARTS = ("desktop", "web")


def help_target(topic: str, interface: str) -> tuple[str, str]:
    """The guide part and heading slug a **Help** button opens.

    Raises ``KeyError`` for an unknown topic or an interface without help.
    """
    if interface not in HELP_PARTS:
        raise KeyError(interface)
    return interface, heading_slug(HELP_TOPICS[topic])


@dataclass(frozen=True, slots=True)
class GuideLink:
    """Where a link points: a guide part and heading, or an external address."""

    part: str | None
    anchor: str | None
    external: str | None = None


def resolve_link(href: str, current: str) -> GuideLink:
    """Resolve a Markdown link found in part ``current``.

    A link to one of the guide's files (by file name, whatever the relative path)
    or to ``#heading`` stays inside the guide; anything else is external.
    """
    path, _, anchor = href.partition("#")
    if not path:
        return GuideLink(current, anchor or None)
    if "://" not in path and not path.startswith("mailto:"):
        target = _BY_FILE.get(basename(path))
        if target is not None:
            return GuideLink(target.id, anchor or None)
    return GuideLink(None, None, href)
