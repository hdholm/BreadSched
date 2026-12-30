"""Run one part of a suite in a process of its own.

A process that has built many GTK windows keeps their widgets, and each later test
takes longer: the last tests of a serial CI run took several times as long as the
first. ``BREADSCHED_TEST_PART=2/4`` keeps the second of four parts of what the command
selected, so four fresh processes run every test once between them.
"""

from __future__ import annotations

from collections.abc import Collection


def names_in_part(names: Collection[str], part: str) -> set[str]:
    """The test names that belong to ``part`` ("2/4").

    Parts follow the sorted names, never the order given: pytest-randomly shuffles each
    process differently, so parts cut by position would run some tests twice and others
    not at all."""
    try:
        number, count = (int(piece) for piece in part.split("/"))
    except ValueError:
        number, count = 0, 0
    if not 1 <= number <= count:
        raise ValueError(f"BREADSCHED_TEST_PART must be like 2/4, not {part!r}")
    start, end = (len(names) * edge // count for edge in (number - 1, number))
    return set(sorted(names)[start:end])
