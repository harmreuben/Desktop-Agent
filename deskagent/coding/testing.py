"""Runs a project's tests and reads the counts from the output."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from deskagent.coding.runner import CommandResult, base_python, run_command, venv_python


@dataclass(frozen=True)
class TestReport:
    command: CommandResult
    framework: str
    passed: int
    failed: int
    errors: int
    ran: bool          # the test tool ran and reported (even if some tests failed)
    tests: tuple[str, ...] = ()   # "PASSED tests/test_x.py::test_y" lines (pytest)
    note: str = ""               # an explanation to show with the headline (e.g. pytest is not installed)

    @property
    def all_passed(self) -> bool:
        return self.ran and self.failed == 0 and self.errors == 0 and self.passed > 0

    def headline(self) -> str:
        if not self.ran:
            return f"The tests could not run ({self.framework})."
        if self.passed == self.failed == self.errors == 0:
            return f"No tests were found ({self.framework})." + (f" {self.note}" if self.note else "")
        parts = [f"{self.passed} passed"] + ([f"{self.failed} failed"] if self.failed else []) + \
                ([f"{self.errors} errors"] if self.errors else [])
        text = f"Tests ({self.framework}): {', '.join(parts)}."
        if self.tests:
            shown = "\n".join(f"  {t}" for t in self.tests[:40])
            more = f"\n  … {len(self.tests) - 40} more" if len(self.tests) > 40 else ""
            text += f"\nTests that ran:\n{shown}{more}"
        return text


def _count(pattern: str, text: str) -> int:
    found = re.findall(pattern, text)
    return int(found[-1]) if found else 0


def parse_node_counts(out: str) -> tuple[int, int]:
    """node --test prints "# pass 1" (older) or "ℹ pass 1" (Node 22+); also Jest and Mocha summaries."""
    passed = _count(r"(?m)^\S{0,2}[ \t]*pass (\d+)", out) or _count(r"Tests:.*?(\d+) passed", out) or \
        _count(r"(\d+) passing", out)
    failed = _count(r"(?m)^\S{0,2}[ \t]*fail (\d+)", out) or _count(r"Tests:.*?(\d+) failed", out) or \
        _count(r"(\d+) failing", out)
    return passed, failed


def test_command(project: Path) -> tuple[list[str], str]:
    package = project / "package.json"
    if package.exists():
        try:
            if json.loads(package.read_text(encoding="utf-8")).get("scripts", {}).get("test"):
                return ["npm", "test"], "npm test"
        except ValueError:
            pass
    py = venv_python(project)
    return [str(py or base_python()), "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider"], "pytest"


PYTEST_MISSING = "No module named pytest"
UNITTEST_NOTE = ("pytest is not installed on this PC, so the tests were run with unittest (part of Python). "
                 "Write the tests with unittest (import unittest, class ...(unittest.TestCase)), or install pytest "
                 "in the project's own environment (code.create_venv, then pip install pytest).")


def unittest_command(project: Path, path: str = "") -> list[str]:
    py = venv_python(project)
    argv = [str(py or base_python()), "-m", "unittest"]
    if path:
        return argv + ["-v", path]
    return argv + ["discover", "-v", "-s", "tests" if (project / "tests").is_dir() else "."]


def parse_unittest_counts(out: str) -> tuple[int, int, int, bool]:
    """(passed, failed, errors, ran) from unittest's summary: "Ran 5 tests ... FAILED (failures=1, errors=1)"."""
    ran = re.findall(r"(?m)^Ran (\d+) tests?", out)
    if not ran:
        return 0, 0, 0, False
    total = int(ran[-1])
    failed = int((re.findall(r"failures=(\d+)", out) or ["0"])[-1])
    errors = int((re.findall(r"errors=(\d+)", out) or ["0"])[-1])
    return max(0, total - failed - errors), failed, errors, True


def _run_unittest(project: Path, path: str, timeout: int, token, redact) -> TestReport:
    result = run_command(unittest_command(project, path), project, timeout=timeout, token=token, redact=redact,
                         checked=True)
    passed, failed, errors, ran = parse_unittest_counts(result.output)
    states = re.findall(r"(?m)^(\S+) \(([\w.]+)\)(?:\n.*)? \.\.\. (ok|FAIL|ERROR)\b", result.output)
    names = tuple(f"{ {'ok': 'PASSED', 'FAIL': 'FAILED', 'ERROR': 'ERROR'}[state] } {dotted}"
                  for _name, dotted, state in states)
    return TestReport(result, "unittest", passed, failed, errors, ran, names, UNITTEST_NOTE)


def run_tests(project: Path, *, path: str = "", timeout: int = 300, token=None, redact=None) -> TestReport:
    argv, framework = test_command(project)
    if path:
        argv = argv + ([path] if framework == "pytest" else ["--", path])
    if framework == "pytest":
        result = run_command(argv, project, timeout=timeout, token=token, redact=redact, checked=True)
    else:
        result = run_command(argv, project, timeout=timeout, token=token, redact=redact)
    out = result.output
    if framework == "pytest" and PYTEST_MISSING in out:
        # Task #64: the PC's Python has no pytest, so a whole run of tests could never start. unittest is always there.
        return _run_unittest(project, path, timeout, token, redact)
    if framework == "pytest":
        passed, failed = _count(r"(\d+) passed", out), _count(r"(\d+) failed", out)
        errors = _count(r"(\d+) errors?\b", out)
        ran = result.exit_code in (0, 1, 5)  # 5 = no tests collected
        names = tuple(dict.fromkeys(re.findall(r"(?m)^(PASSED|FAILED|ERROR) (\S+)", out)))
        tests = tuple(f"{state} {name}" for state, name in names)
    else:
        passed, failed = parse_node_counts(out)
        errors = 0
        ran = result.exit_code is not None and (passed + failed > 0 or result.exit_code == 0)
        tests = ()
    return TestReport(result, framework, passed, failed, errors, ran, tests)


test_command.__test__ = False
