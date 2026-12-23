"""Run a setup breadlet and lay out what it proposes, the same way everywhere.

The desktop's setup guide and the browser's both call :func:`propose_setup`: the
breadlet's answers are validated by the shared ``resolve_options``, the breadlet
reads the book through the book server it is given, and the proposal comes back
with a printable document (``report_layout.setup_layout``) to show before the book
server's ``apply_setup`` writes it. Nothing here writes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from ...gen.engine.setup import SetupProposal
from ...gen.plug._breadlets import SETUP
from ...gen.plug._manager import Plugin
from ..export.report_layout import ReportDocument, setup_layout

__all__ = ["SetupPreview", "propose_setup"]


@dataclass(frozen=True, slots=True)
class SetupPreview:
    proposal: SetupProposal
    document: ReportDocument


def propose_setup(
    book: Any, plugin: Plugin, answers: Mapping[str, str], today: date
) -> SetupPreview:
    """What ``plugin`` (a setup breadlet) proposes for ``book`` from ``answers``.

    Raises ``BreadletOptionError`` for an answer it cannot use."""
    if plugin.category != SETUP:
        raise ValueError(f"{plugin.name} is not a setup breadlet")
    proposal = plugin.produce(book, answers, today)
    if not isinstance(proposal, SetupProposal):
        raise TypeError(f"{plugin.name} did not propose a setup")
    existing = frozenset(record.full_name.casefold() for record in book.accounts())
    return SetupPreview(proposal, setup_layout(proposal, existing))
