"""The mutation gate says which test killed a mutant, not only that one did.

mutmut discards the output of the worker that runs a mutant's tests, so a mutant
killed unexpectedly in CI left nothing to trace. These tests cover the pieces that
make it traceable: the failure the test run records, the exit codes read back from
mutmut's records, and the report kept for CI.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

from conftest import pytest_runtest_logreport

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_mutation_baseline.py"
_SPEC = importlib.util.spec_from_file_location("check_mutation_baseline", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
baseline = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(baseline)


def _report(failed: bool, nodeid: str = "tests/test_currency.py::test_x"):
    return SimpleNamespace(
        failed=failed, nodeid=nodeid, when="call", longreprtext="AssertionError: simulated"
    )


def test_a_failing_test_is_recorded_under_the_mutant_being_run(tmp_path, monkeypatch):
    folder = tmp_path / "failures"
    monkeypatch.setenv("BREADSCHED_MUTATION_FAILURES", str(folder))
    monkeypatch.setenv("MUTANT_UNDER_TEST", "pkg.mod.x_f__mutmut_2")
    pytest_runtest_logreport(_report(failed=True))
    pytest_runtest_logreport(_report(failed=False, nodeid="tests/test_currency.py::test_ok"))
    recorded = (folder / "pkg.mod.x_f__mutmut_2.log").read_text(encoding="utf-8")
    assert "tests/test_currency.py::test_x failed in call" in recorded
    assert "AssertionError: simulated" in recorded
    assert "test_ok" not in recorded
    # Outside a mutant the failure is still kept, under its own name.
    monkeypatch.delenv("MUTANT_UNDER_TEST")
    pytest_runtest_logreport(_report(failed=True))
    assert (folder / "no-mutant.log").exists()


def test_nothing_is_recorded_outside_the_mutation_check(tmp_path, monkeypatch):
    monkeypatch.delenv("BREADSCHED_MUTATION_FAILURES", raising=False)
    monkeypatch.chdir(tmp_path)
    pytest_runtest_logreport(_report(failed=True))
    assert list(tmp_path.iterdir()) == []


def test_exit_codes_are_read_from_mutmuts_records_and_kept_in_the_report(tmp_path):
    work = tmp_path / "work"
    meta = work / "mutants" / "src" / "pkg" / "mod.py.meta"
    meta.parent.mkdir(parents=True)
    meta.write_text(
        json.dumps(
            {
                "exit_code_by_key": {
                    "pkg.mod.x_f__mutmut_1": 1,
                    "pkg.mod.x_f__mutmut_2": 0,
                    "pkg.mod.x_f__mutmut_3": 36,
                },
                "durations_by_key": {"pkg.mod.x_f__mutmut_1": 0.5},
            }
        ),
        encoding="utf-8",
    )
    (work / "mutants" / "mutmut-stats.json").write_text("{}", encoding="utf-8")
    failures = work / "failures"
    failures.mkdir()
    (failures / "pkg.mod.x_f__mutmut_1.log").write_text("== failed\n", encoding="utf-8")

    results = baseline._exit_codes(work)
    assert results["pkg.mod.x_f__mutmut_1"] == {"exit_code": 1, "duration": 0.5}
    assert [baseline._status(item["exit_code"]) for item in results.values()] == [
        "killed",
        "survived",
        "timeout",
    ]
    assert baseline._status(None) == "not checked"
    assert baseline._status(99) == "suspicious"

    report = tmp_path / "report"
    report.mkdir()
    baseline._keep_report(work, report, results, failures)
    rows = (report / "mutants.txt").read_text(encoding="utf-8").splitlines()
    assert rows[1].split() == ["survived", "0", "pkg.mod.x_f__mutmut_2"]
    assert (report / "mutmut-stats.json").exists()
    assert (report / "failures" / "pkg.mod.x_f__mutmut_1.log").exists()
