#!/usr/bin/env python3
"""Run a fresh, bounded mutation slice and ratchet its measured baseline.

When the result is not what the baseline expects, the check explains it before it
fails: each unexpected mutant's status and exit code, the failure the tests recorded
while mutmut ran it (see ``pytest_runtest_logreport`` in ``tests/conftest.py``), and a
replay of its tests with and without the mutation. A report of the whole run is left
in ``MUTATION_REPORT_DIR`` (``build/mutation-report`` by default) for CI to keep.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_KILLED = 125
BASELINE_ELIGIBLE = 129
EQUIVALENT = {
    "breadsched.gen.engine.currency.x_reporting_fraction__mutmut_2": (
        "commodity_fraction(db, None) selects book_currency(db), the same currency "
        "as reporting_currency_handle(db), including the empty-book fallback"
    ),
}
INCOMPLETE = ("no_tests", "skipped", "suspicious", "timeout", "segfault")
# mutmut's own names for its exit codes (mutmut.stats.status_by_exit_code).
STATUS_BY_EXIT_CODE = {
    0: "survived",
    1: "killed",
    3: "killed",
    2: "interrupted",
    5: "no tests",
    33: "no tests",
    34: "skipped",
    35: "suspicious",
    36: "timeout",
    37: "caught by type check",
    24: "timeout",
    -24: "timeout",
    152: "timeout",
    255: "timeout",
    -9: "segfault",
    -11: "segfault",
    None: "not checked",
}


def _status(exit_code: int | None) -> str:
    return STATUS_BY_EXIT_CODE.get(exit_code, "suspicious")


def _environment(cwd: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(cwd / "src")
    # The money tests open no window. Without this, tests/conftest.py starts a private
    # X server for every mutant, and mutmut's workers exit without stopping it.
    env["GUI_VISIBLE"] = "1"
    env.update(extra or {})
    return env


def _run(args: list[str], cwd: Path, extra: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        args, cwd=cwd, env=_environment(cwd, extra), text=True, capture_output=True, check=False
    )
    output = result.stdout + result.stderr
    if result.returncode:
        raise RuntimeError(f"{' '.join(args)} failed:\n{output[-6000:]}")
    return output


def _exit_codes(work: Path) -> dict[str, dict]:
    """Each mutant's exit code and duration, from mutmut's per-file records."""
    found: dict[str, dict] = {}
    for meta in sorted((work / "mutants").rglob("*.meta")):
        data = json.loads(meta.read_text(encoding="utf-8"))
        durations = data.get("durations_by_key", {})
        for name, code in data.get("exit_code_by_key", {}).items():
            found[name] = {"exit_code": code, "duration": durations.get(name)}
    return found


def _replay(work: Path, mutant: str, tests: list[str]) -> str:
    """Run a mutant's tests the way mutmut does, with and without the mutation, in full."""
    mutants = work / "mutants"
    args = [sys.executable, "-m", "pytest", "--rootdir=.", "-p", "no:randomly"]
    args += ["-p", "no:cacheprovider", "-v", "-rA", "--tb=long", *tests]
    sections = []
    for label, chosen in (("with the mutation", mutant), ("without it", None)):
        env = _environment(mutants)
        env.pop("MUTANT_UNDER_TEST", None)
        env.pop("BREADSCHED_MUTATION_FAILURES", None)
        if chosen is not None:
            env["MUTANT_UNDER_TEST"] = chosen
        result = subprocess.run(
            args, cwd=mutants, env=env, text=True, capture_output=True, check=False
        )
        output = (result.stdout + result.stderr)[-20000:]
        sections.append(f"--- Replay {label}: pytest exit code {result.returncode}\n{output}")
    return "\n".join(sections)


def _explain(
    work: Path, report: Path, mutants: list[str], results: dict[str, dict], failures: Path
) -> None:
    """Print what is known of each unexpected mutant, and keep it in the report."""
    stats = json.loads((work / "mutants" / "mutmut-stats.json").read_text(encoding="utf-8"))
    tests_by_function = stats.get("tests_by_mangled_function_name", {})
    for mutant in mutants:
        result = results.get(mutant, {"exit_code": None, "duration": None})
        code = result["exit_code"]
        lines = [
            f"=== {mutant}",
            f"status {_status(code)}, exit code {code}, took {result['duration']} s",
        ]
        recorded = failures / f"{mutant}.log"
        if recorded.exists():
            lines.append("Failure recorded while mutmut ran it:")
            lines.append(recorded.read_text(encoding="utf-8"))
        else:
            lines.append("No test failure was recorded while mutmut ran it.")
        tests = sorted(tests_by_function.get(mutant.rpartition("__mutmut_")[0], ()))
        if tests:
            lines.append(f"Its {len(tests)} tests:")
            lines.extend(f"  {test}" for test in tests)
            lines.append(_replay(work, mutant, tests))
        else:
            lines.append("mutmut mapped no tests to it.")
        text = "\n".join(lines)
        print(text, flush=True)
        (report / f"{mutant}.txt").write_text(text + "\n", encoding="utf-8")


def _keep_report(work: Path, report: Path, results: dict[str, dict], failures: Path) -> None:
    mutants = work / "mutants"
    for name in ("mutmut-stats.json", "mutmut-cicd-stats.json", "mutmut-debug.log"):
        if (mutants / name).exists():
            shutil.copy2(mutants / name, report / name)
    rows = [
        f"{_status(item['exit_code']):<12} {item['exit_code']!s:>5}  {name}"
        for name, item in sorted(results.items())
    ]
    (report / "mutants.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")
    if failures.exists():
        shutil.copytree(failures, report / "failures")


def main() -> int:
    report = Path(os.environ.get("MUTATION_REPORT_DIR") or ROOT / "build" / "mutation-report")
    shutil.rmtree(report, ignore_errors=True)
    report.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="breadsched-mutation-") as directory:
        work = Path(directory)
        shutil.copy2(ROOT / "pyproject.toml", work / "pyproject.toml")
        shutil.copytree(ROOT / "src", work / "src", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(
            ROOT / "tests", work / "tests", ignore=shutil.ignore_patterns("__pycache__")
        )
        failures = work / "failures"
        recording = {"BREADSCHED_MUTATION_FAILURES": str(failures)}
        _run([sys.executable, "-m", "mutmut", "run", "--max-children", "4"], work, recording)
        _run([sys.executable, "-m", "mutmut", "export-cicd-stats"], work)
        stats = json.loads((work / "mutants" / "mutmut-cicd-stats.json").read_text())
        results = _exit_codes(work)
        _keep_report(work, report, results, failures)

        problems = []
        unexpected = []
        if any(stats[key] for key in INCOMPLETE):
            problems.append(f"mutation run is incomplete: {stats}")
            unexpected += [
                name
                for name, item in sorted(results.items())
                if _status(item["exit_code"]) not in ("killed", "survived")
            ]
        for mutant in EQUIVALENT:
            if _status(results.get(mutant, {}).get("exit_code")) != "survived":
                problems.append(f"review equivalent mutant before changing exemption: {mutant}")
                unexpected.append(mutant)
        if problems:
            print(f"Mutation statistics: {stats}", flush=True)
            _explain(work, report, unexpected, results, failures)
            raise AssertionError("; ".join(problems))

    for mutant, reason in EQUIVALENT.items():
        print(f"Equivalent excluded: {mutant} — {reason}")
    eligible = stats["total"] - len(EQUIVALENT)
    killed = stats["killed"]
    if stats["killed"] + stats["survived"] != stats["total"]:
        raise AssertionError(f"unexpected mutation result statuses: {stats}")
    print(f"Mutation baseline: {killed}/{eligible} eligible killed ({stats['total']} generated)")
    if eligible <= 0 or killed * BASELINE_ELIGIBLE < BASELINE_KILLED * eligible:
        survivors = [
            name
            for name, item in sorted(results.items())
            if _status(item["exit_code"]) == "survived"
        ]
        print("Survivors:\n  " + "\n  ".join(survivors))
        raise AssertionError("mutation score fell below measured baseline 125/129")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
