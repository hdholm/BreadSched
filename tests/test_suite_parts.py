"""CI runs the GTK tests in parts; together they must run every test once."""

from __future__ import annotations

import random
import re
from pathlib import Path

import pytest
from suite_parts import names_in_part

WORKFLOW = Path(__file__).resolve().parent.parent / ".github/workflows/ci.yml"


@pytest.mark.parametrize("size", [0, 3, 4, 735])
def test_processes_that_shuffle_differently_still_run_every_test_once(size):
    names = [f"tests/test_gui.py::test_{number}" for number in range(size)]
    parts = []
    for number in range(1, 5):
        shuffled = random.Random(number).sample(names, size)
        parts.append(names_in_part(shuffled, f"{number}/4"))
    assert sorted(name for part in parts for name in part) == sorted(names)
    assert max(map(len, parts)) - min(map(len, parts)) <= 1


@pytest.mark.parametrize("part", ["", "2", "0/4", "5/4", "a/b", "1/2/3"])
def test_a_part_that_would_run_nothing_is_refused(part):
    with pytest.raises(ValueError, match="BREADSCHED_TEST_PART"):
        names_in_part(["a", "b", "c"], part)


def test_ci_runs_every_part_and_the_required_check_waits_for_all_of_them():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    parts = re.findall(r'part: "(\d+)/(\d+)"', workflow)
    count = int(parts[0][1])
    assert count > 1
    assert parts == [(str(number), str(count)) for number in range(1, count + 1)]
    # Branch protection requires the check by this name.
    required = workflow.split("    name: GTK4 interface\n")[1]
    assert "needs: gui-suite" in required and "if: always()" in required
    assert 'test "${{ needs.gui-suite.result }}" = success' in required


def test_windows_ci_saves_its_test_books_off_the_slow_system_disk():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    assert "runner.os == 'Windows' && format('--basetemp={0}/pytest', runner.temp)" in workflow
