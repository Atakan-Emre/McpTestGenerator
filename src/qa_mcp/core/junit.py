"""
JUnit XML parsing.

JUnit XML has no single schema; it is a convention that pytest, Surefire,
Gradle, Jest, Playwright, Cypress and others each bend a little. This reads what
they agree on and ignores the rest.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from qa_mcp.core.errors import InvalidInputError

Outcome = Literal["passed", "failed", "error", "skipped"]
FAILING: tuple[Outcome, ...] = ("failed", "error")

# Surefire records a test that passed on retry with these instead of <failure>.
_FLAKY_TAGS = {"flakyFailure", "flakyError"}


class JUnitError(InvalidInputError):
    """The input is not a JUnit report."""


@dataclass
class TestOutcome:
    """The result of one test in one run, with its retries folded in."""

    __test__ = False  # the name would otherwise make pytest collect it

    test_id: str
    outcome: Outcome
    # The browser or device project it ran in, when the report names one.
    environment: str = ""
    duration: float = 0.0
    message: str = ""
    error_type: str = ""
    flaked: bool = False

    @property
    def key(self) -> str:
        """Identity within a run: the same test in another browser is another result."""
        return f"[{self.environment}] {self.test_id}" if self.environment else self.test_id


@dataclass
class TestRun:
    """Every result of one run, by ``TestOutcome.key``."""

    __test__ = False

    tests: dict[str, TestOutcome] = field(default_factory=dict)

    def count(self, *outcomes: Outcome) -> int:
        return sum(1 for test in self.tests.values() if test.outcome in outcomes)


def parse_run(documents: list[bytes]) -> TestRun:
    """Parse the report files of a single run."""
    return collect(result for document in documents for result in parse_document(document))


def collect(results: Iterable[TestOutcome]) -> TestRun:
    """Build a run, folding repeated results of one test together."""
    run = TestRun()
    for result in results:
        seen = run.tests.get(result.key)
        run.tests[result.key] = _merge_retry(seen, result) if seen else result
    return run


def _merge_retry(first: TestOutcome, second: TestOutcome) -> TestOutcome:
    """The same test twice in one run is a retry; the last attempt decides."""
    second.duration += first.duration
    second.flaked = (
        first.flaked
        or second.flaked
        or {first.outcome in FAILING, second.outcome in FAILING} == {True, False}
    )
    return second


def parse_document(document: bytes) -> list[TestOutcome]:
    try:
        root = ElementTree.fromstring(document, forbid_dtd=True)
    except DefusedXmlException as exc:
        raise JUnitError("Rapor DTD veya entity içeriyor; güvenlik nedeniyle reddedildi.") from exc
    except (ElementTree.ParseError, LookupError, ValueError) as exc:
        raise JUnitError(f"Geçerli XML değil: {exc}") from exc

    if _tag(root) not in ("testsuites", "testsuite"):
        raise JUnitError(f"JUnit raporu değil: kök eleman <{_tag(root)}>.")

    found = [(host, _parse_case(node)) for host, node in _cases(root)]
    # Playwright writes one suite per project and keeps the project only as the
    # suite's hostname. Elsewhere hostname is the build machine, which says
    # nothing about the test, so it counts only when it tells two results apart.
    hosts = defaultdict(set)
    for host, result in found:
        hosts[result.test_id].add(host)
    for host, result in found:
        if len(hosts[result.test_id]) > 1:
            result.environment = host
    return [result for _, result in found]


def _cases(root) -> Iterator[tuple[str, Any]]:
    """Every testcase with the hostname of its closest suite, in document order."""
    pending = [("", root)]
    while pending:
        host, node = pending.pop()
        if _tag(node) == "testcase":
            yield host, node
        else:
            host = node.get("hostname") or host
            pending += [(host, child) for child in reversed(node)]


def _tag(node) -> str:
    """Tag name without its namespace."""
    return str(node.tag).rpartition("}")[2]


def _parse_case(node) -> TestOutcome:
    owner = node.get("classname") or node.get("file") or ""
    name = node.get("name") or "?"
    result = TestOutcome(
        test_id=f"{owner}::{name}" if owner else name,
        outcome="passed",
        duration=_seconds(node.get("time")),
    )
    for child in node:
        tag = _tag(child)
        if tag in _FLAKY_TAGS:
            result.flaked = True
        elif tag in ("failure", "error"):
            result.outcome = "failed" if tag == "failure" else "error"
            result.error_type = child.get("type") or ""
            result.message = _failure_message(child)
        elif tag == "skipped" and result.outcome == "passed":
            result.outcome = "skipped"
    return result


_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# Playwright's failure message is only the location; the error is in the text,
# below a "[project] > file > title" header.
_LOCATION_ONLY = re.compile(r"\S+\.[cm]?[jt]sx?:\d+:\d+ ")


def plain_text(text: str) -> str:
    """Drop terminal colours."""
    return _ANSI.sub("", text).strip()


def _failure_message(node) -> str:
    message = plain_text(node.get("message") or "")
    text = plain_text(node.text or "")
    if _LOCATION_ONLY.match(message):
        body = text.partition("\n")[2].strip()
        return body or message
    return message or text


def _seconds(value: str | None) -> float:
    try:
        # Surefire groups thousands: "1,234.5".
        return max(0.0, float((value or "0").replace(",", "")))
    except ValueError:
        return 0.0


# Applied in order: the specific shapes first, bare numbers last.
_VOLATILE = [
    (re.compile(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.I), "<uuid>"),
    (
        re.compile(r"\b\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?"),
        "<time>",
    ),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), "<hex>"),
    (re.compile(r"https?://\S+"), "<url>"),
    (re.compile(r'"[^"\n]*"|\'[^\'\n]*\''), "<value>"),
    (re.compile(r"(?:[A-Za-z]:)?(?:[\\/][\w.\-]+){2,}"), "<path>"),
    (re.compile(r"\d+(?:\.\d+)?"), "<n>"),
]


def failure_signature(result: TestOutcome) -> str:
    """The failure with everything that varies between occurrences removed."""
    line = next((ln.strip() for ln in result.message.splitlines() if ln.strip()), "")
    # Bounded before the substitutions: a minified page can be one long line.
    line = line[:500]
    for pattern, placeholder in _VOLATILE:
        line = pattern.sub(placeholder, line)
    return f"{result.error_type}: {line}".strip(": ")[:200] or "(mesaj yok)"
