"""
Playwright JSON report parsing (``--reporter=json``).

Preferred over Playwright's JUnit output, which drops the project name and
reports a test that passed on retry as an ordinary pass.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from qa_mcp.core.errors import InvalidInputError
from qa_mcp.core.junit import Outcome, TestOutcome, plain_text

# Playwright has already compared the result with what the test expected, so a
# test.fail() that failed is "expected" and counts as a pass.
_OUTCOMES: dict[str, Outcome] = {
    "expected": "passed",
    "flaky": "passed",
    "unexpected": "failed",
    "skipped": "skipped",
}


class PlaywrightReportError(InvalidInputError):
    """The input is not a Playwright JSON report."""


def parse_playwright(document: bytes) -> list[TestOutcome]:
    """Read every test of a report, one entry per project it ran in."""
    try:
        report = json.loads(document)
    except (ValueError, RecursionError) as exc:
        raise PlaywrightReportError(f"Geçerli JSON değil: {exc}") from exc
    if not isinstance(report, dict) or not isinstance(report.get("suites"), list):
        raise PlaywrightReportError(
            "Playwright JSON raporu değil: 'suites' yok. Raporu --reporter=json ile üretin."
        )

    outcomes = [
        _outcome(test_id, test)
        for test_id, spec in _specs(report["suites"])
        for test in _dicts(spec.get("tests"))
    ]
    # A file that failed to load has no tests; without this it would look clean.
    for index, error in enumerate(_dicts(report.get("errors")), start=1):
        outcomes.append(
            TestOutcome(
                test_id=f"(playwright)::error {index}", outcome="error", message=_message(error)
            )
        )
    return outcomes


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _specs(suites: list[Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Walk the suite tree, yielding ids in the form Playwright's JUnit uses."""
    # The outermost suite is the file itself, so its title is not part of the path.
    pending: list[tuple[dict[str, Any], str, tuple[str, ...]]] = [
        (suite, str(suite.get("title", "")), ()) for suite in reversed(_dicts(suites))
    ]
    while pending:
        suite, file, path = pending.pop()
        for spec in _dicts(suite.get("specs")):
            yield f"{file}::{' › '.join([*path, str(spec.get('title', '?'))])}", spec
        for child in reversed(_dicts(suite.get("suites"))):
            pending.append((child, file, (*path, str(child.get("title", "")))))


def _outcome(test_id: str, test: dict[str, Any]) -> TestOutcome:
    results = _dicts(test.get("results"))
    outcome = _OUTCOMES.get(str(test.get("status")), "error")
    result = TestOutcome(
        test_id=test_id,
        environment=str(test.get("projectName") or ""),
        outcome=outcome,
        duration=sum(_milliseconds(r.get("duration")) for r in results) / 1000,
        flaked=test.get("status") == "flaky",
    )
    if outcome in ("failed", "error"):
        errors = [r["error"] for r in results if isinstance(r.get("error"), dict)]
        result.message = (
            _message(errors[-1]) if errors else "Test başarısız olması beklenirken geçti."
        )
    return result


def _message(error: dict[str, Any]) -> str:
    return plain_text(str(error.get("message") or error.get("value") or ""))


def _milliseconds(value: Any) -> float:
    return max(0.0, float(value)) if isinstance(value, int | float) else 0.0
