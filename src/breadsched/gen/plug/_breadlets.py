"""Breadlets: the plug-ins that show a book.

A breadlet is a registered :class:`~breadsched.gen.plug.Plugin` of one of five kinds:
an importer or exporter reads or writes a file, a report breadlet builds a printable
report, a dashboard breadlet builds a small report the Dashboard shows below its
own sections, and a setup breadlet asks a household questions and proposes the
accounts and plan to start a book with (``engine.setup``), which the book server's
``apply_setup`` checks and writes. A breadlet never writes the book itself.
Report and dashboard breadlets take the open book (any book server: in process or
over HTTP) and their typed options, and return a
:class:`~breadsched.plugins.export.report_layout.ReportDocument`, which the desktop,
the browser, the command line and printing all draw the same way. A breadlet reads
the book only through the book server, so it can do nothing its user's role does
not allow.

Options are declared, not drawn: each interface builds its own form from
:class:`BreadletOption` and hands the text it collected to :func:`resolve_options`,
which validates it once for all of them. A setup breadlet's questions are options
too, grouped into pages, and one may be asked only after an earlier answer
(``shown_if``).

Breadlets shipped with BreadSched register in ``register_builtins``. A separately
installed Python package can add more by naming a ``register(manager)`` function
under the ``breadsched.breadlets`` entry-point group, installed into BreadSched's
Python or added from a wheel file (``_store``: Preferences → Breadlets, or
``breadsched breadlets add``). Nothing is loaded from a folder a person did not add
a checked package to.
"""

from __future__ import annotations

import calendar
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

__all__ = [
    "BREADLET_KINDS",
    "DASHBOARD",
    "ENTRY_POINT_GROUP",
    "SETUP",
    "BreadletOption",
    "BreadletOptionError",
    "LoadProblem",
    "asked_options",
    "load_installed",
    "month_end",
    "month_start",
    "register_point",
    "resolve_options",
]

log = logging.getLogger(__name__)

#: A small report the Dashboard shows below its own sections.
DASHBOARD = "dashboard"
#: Questions for a household, answered with a proposal for its book (``engine.setup``).
SETUP = "setup"
#: The entry-point group an installed package names its ``register(manager)`` under.
ENTRY_POINT_GROUP = "breadsched.breadlets"

#: Option kinds: a date, a whole number, one of ``choices``, or on/off; text; an
#: amount of money (not negative); a percentage (0 to 100); or any of ``choices``
#: (given as their values separated by commas).
DATE, INTEGER, CHOICE, FLAG = "date", "integer", "choice", "flag"
TEXT, MONEY, PERCENT, CHOICES = "text", "money", "percent", "choices"


def month_start(day: date, months_back: int = 0) -> date:
    """The first of ``day``'s month, ``months_back`` months earlier."""
    index = day.year * 12 + day.month - 1 - months_back
    return date(index // 12, index % 12 + 1, 1)


def month_end(day: date) -> date:
    return date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])


@dataclass(frozen=True, slots=True)
class BreadletOption:
    """One setting a breadlet takes, with its default for a given day."""

    key: str
    label: str
    kind: str
    #: The default as text, or a function of today giving it ("" is "not set").
    default: str | Callable[[date], str] = ""
    #: For a choice, (value, label) pairs.
    choices: tuple[tuple[str, str], ...] = ()
    minimum: int | None = None
    maximum: int | None = None
    help: str = ""
    #: The page of a setup breadlet's questions this one is on.
    page: str = ""
    #: Asked only when the option keyed first has one of these values (for a
    #: ``choices`` option, includes one of them; for an integer, at least the
    #: smallest of them); otherwise it is not used.
    shown_if: tuple[str, tuple[str, ...]] | None = None

    def default_text(self, today: date) -> str:
        return self.default(today) if callable(self.default) else self.default

    def shown(self, values: Mapping[str, object]) -> bool:
        """Whether this option is asked, given the typed values of those before it."""
        if self.shown_if is None:
            return True
        key, wanted = self.shown_if
        value = values.get(key)
        if isinstance(value, tuple):
            return any(item in wanted for item in value)
        if isinstance(value, bool):
            return ("yes" if value else "no") in wanted
        if isinstance(value, int):
            return value >= min(int(item) for item in wanted)
        return value in wanted

    def as_dict(self, today: date) -> dict[str, object]:
        return {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "default": self.default_text(today),
            "choices": [list(choice) for choice in self.choices],
            "minimum": self.minimum,
            "maximum": self.maximum,
            "help": self.help,
            "page": self.page,
            "shown_if": (
                {"key": self.shown_if[0], "values": list(self.shown_if[1])}
                if self.shown_if
                else None
            ),
        }


class BreadletOptionError(ValueError):
    """An option's text that cannot be used; ``key`` names the option."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key


def _value(option: BreadletOption, text: str) -> object:
    if option.kind == DATE:
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise BreadletOptionError(
                option.key, f"{option.label} must be a date (YYYY-MM-DD)."
            ) from None
    if option.kind == INTEGER:
        try:
            number = int(text)
        except ValueError:
            raise BreadletOptionError(
                option.key, f"{option.label} must be a whole number."
            ) from None
        low, high = option.minimum, option.maximum
        if (low is not None and number < low) or (high is not None and number > high):
            raise BreadletOptionError(
                option.key, f"{option.label} must be from {low} to {high}."
            ) from None
        return number
    if option.kind == CHOICE:
        if text not in {value for value, _label in option.choices}:
            names = ", ".join(value for value, _label in option.choices)
            raise BreadletOptionError(option.key, f"{option.label} must be one of {names}.")
        return text
    if option.kind == FLAG:
        lowered = text.lower()
        if lowered not in {"true", "false", "yes", "no", "1", "0", "on", "off"}:
            raise BreadletOptionError(option.key, f"{option.label} must be yes or no.")
        return lowered in {"true", "yes", "1", "on"}
    if option.kind in (MONEY, PERCENT):
        return _number(option, text)
    if option.kind == CHOICES:
        known = {value for value, _label in option.choices}
        chosen = tuple(item.strip() for item in text.split(",") if item.strip())
        if any(item not in known for item in chosen):
            names = ", ".join(value for value, _label in option.choices)
            raise BreadletOptionError(option.key, f"{option.label} may include only {names}.")
        return tuple(value for value, _label in option.choices if value in chosen)
    return text


def _number(option: BreadletOption, text: str) -> object:
    from ..lib.money import Money
    from ..utils.amount_input import parse_user_amount

    try:
        number = parse_user_amount(text.removesuffix("%"))
    except (ArithmeticError, ValueError):
        number = Decimal("NaN")
    if not number.is_finite():
        what = "an amount" if option.kind == MONEY else "a percentage"
        raise BreadletOptionError(option.key, f"{option.label} must be {what}.")
    if option.kind == PERCENT:
        if not Decimal(0) <= number <= Decimal(100):
            raise BreadletOptionError(option.key, f"{option.label} must be from 0 to 100.")
        return number
    if number < 0:
        raise BreadletOptionError(option.key, f"{option.label} cannot be negative.")
    return Money(number)


def asked_options(
    options: tuple[BreadletOption, ...], given: Mapping[str, str], today: date
) -> frozenset[str]:
    """The keys of the options asked, given the text typed so far: an option shown
    only after an earlier answer (``shown_if``) is asked once that answer reads as
    one it follows. An answer that does not read yet asks nothing after it."""
    values: dict[str, object] = {}
    asked: set[str] = set()
    for option in options:
        if not option.shown(values):
            values[option.key] = None
            continue
        asked.add(option.key)
        text = given.get(option.key)
        text = (option.default_text(today) if text is None else text).strip()
        try:
            values[option.key] = _value(option, text) if text else None
        except BreadletOptionError:
            values[option.key] = None
    return frozenset(asked)


def resolve_options(
    options: tuple[BreadletOption, ...], given: Mapping[str, str], today: date
) -> dict[str, object]:
    """Each option's typed value: the text given, else its default; blank is None.

    Raises :class:`BreadletOptionError` for text that does not fit the option, or for
    a key the breadlet does not take.
    """
    known = {option.key for option in options}
    for key in given:
        if key not in known:
            raise BreadletOptionError(key, f"This breadlet has no option named {key!r}.")
    values: dict[str, object] = {}
    for option in options:
        if not option.shown(values):
            # Not asked after an earlier answer: whatever was given is not used.
            values[option.key] = None
            continue
        text = given.get(option.key)
        text = (option.default_text(today) if text is None else text).strip()
        values[option.key] = _value(option, text) if text else None
    # A report's two dates are its range; a setup breadlet's questions are not.
    dates = [option for option in options if option.kind == DATE and not option.page]
    if len(dates) == 2:
        start, end = (values[option.key] for option in dates)
        if isinstance(start, date) and isinstance(end, date) and end < start:
            raise BreadletOptionError(dates[1].key, "The end date is before the start date.")
    return values


@dataclass
class LoadProblem:
    """An installed breadlet package that could not be loaded, and why."""

    name: str
    reason: str


def load_installed(manager, entry_points: Callable[[], object] | None = None) -> list[LoadProblem]:
    """Let each installed package's ``breadsched.breadlets`` entry point register its
    breadlets. A package that fails is reported, never fatal; nothing it registered
    before failing is kept."""
    from importlib import metadata

    found = entry_points() if entry_points else metadata.entry_points(group=ENTRY_POINT_GROUP)
    problems: list[LoadProblem] = []
    for point in found:  # type: ignore[attr-defined]
        problem = register_point(manager, point, f"installed: {getattr(point, 'name', point)}")
        if problem is not None:
            problems.append(problem)
    return problems


def register_point(manager, point, source: str) -> LoadProblem | None:
    """Let one entry point's ``register(manager)`` register its breadlets, each
    marked as from ``source``; a failure is returned, and nothing it registered kept."""
    trial = type(manager)()
    try:
        point.load()(trial)
    except Exception as error:  # noqa: BLE001 - a broken add-on must not stop the app
        log.warning("breadlet package %s failed to load: %s", source, error)
        return LoadProblem(str(getattr(point, "name", point)), str(error))
    for plugin in trial.all():
        plugin.source = source
        manager.register(plugin)
    return None


#: Every kind of breadlet, in the order interfaces list them.
BREADLET_KINDS = ("importer", "exporter", "report", DASHBOARD, SETUP)
