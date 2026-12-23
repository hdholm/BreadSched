"""HTTP input and output for the setup guide: propose, then apply.

``POST /api/setup/propose`` runs a setup breadlet on the answers given and returns
its proposal with the document that shows it (``setup_preview.propose_setup``);
nothing is written. ``POST /api/setup/apply`` hands a proposal back to the book
server's ``apply_setup``, which checks it against the book and writes all of it or
none of it. This adapter only parses and translates: the questions are validated
by the shared ``resolve_options``, and every check and write is in
``gen/services/setup``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import TYPE_CHECKING, Any

from ..api.contract import ApiError
from ..api.views import applied_setup_json, setup_preview_json, setup_proposal_from_json
from ..gen.plug import SETUP, BreadletOptionError, PluginManager
from ..gen.services.setup import ApplySetup

if TYPE_CHECKING:
    from .context import Api


def setup_propose(api: Api, payload: Mapping[str, Any]) -> dict[str, object]:
    """``id`` names the setup breadlet; ``answers`` holds each question's text."""
    from ..plugins.breadlets.setup_preview import propose_setup

    breadlet_id = payload.get("id") or "household-setup"
    answers = payload.get("answers") or {}
    if not isinstance(breadlet_id, str):
        raise ApiError(400, "request.invalid", ("id",), "id must be text")
    if not isinstance(answers, dict) or not all(
        isinstance(value, str) for value in answers.values()
    ):
        raise ApiError(400, "request.invalid", ("answers",), "answers must be text by key")
    plugin = PluginManager.instance().get(SETUP, breadlet_id)
    if plugin is None:
        raise ApiError(404, "breadlet.not_found", ("id",), "There is no such breadlet.")
    try:
        preview = propose_setup(api.book, plugin, answers, date.today())
    except BreadletOptionError as error:
        raise ApiError(400, "breadlet.option.invalid", (error.key,), str(error)) from None
    return {"breadlet": plugin.describe(date.today()), **setup_preview_json(preview)}


def setup_apply(api: Api, payload: Mapping[str, Any]) -> dict[str, object]:
    """``proposal`` is one ``/api/setup/propose`` returned."""
    try:
        proposal = setup_proposal_from_json(payload.get("proposal"))
    except ValueError as error:
        raise ApiError(400, "request.invalid", ("proposal",), str(error)) from None
    return {"setup": applied_setup_json(api.book.apply_setup(ApplySetup(proposal)))}
