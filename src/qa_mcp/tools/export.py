"""
Export Tool.

Renders standard test cases for the tools that do not speak QA-MCP: Gherkin for
BDD runners, CSV for test management imports, Markdown for review, and pytest,
Playwright or Appium skeletons for automation.

The skeletons are marked as not implemented rather than left empty: an empty
test body passes, and reports coverage nobody has.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from qa_mcp.core.errors import InvalidInputError
from qa_mcp.core.models import TestCase

CSV_COLUMNS = [
    "ID",
    "Title",
    "Description",
    "Module",
    "Priority",
    "Preconditions",
    "Step",
    "Action",
    "Expected Result",
    "Labels",
    "Requirements",
]


def export_testcases(testcases: list[dict[str, Any]], target: str) -> dict:
    """
    Export test cases to another format.

    Args:
        testcases: Test cases in QA-MCP standard format
        target: One of the names in ``_RENDERERS``

    Returns:
        Dictionary containing the rendered content, a suggested file name, and
        the inputs left out because they do not conform to the standard
    """
    if target not in _RENDERERS:
        raise InvalidInputError(f"Bilinmeyen format: {target!r}. Geçerli: {', '.join(_RENDERERS)}")

    cases = []
    skipped = []
    for index, raw in enumerate(testcases):
        try:
            cases.append(TestCase(**raw))
        except (TypeError, ValidationError) as exc:
            skipped.append({"index": str(index), "reason": str(exc).splitlines()[0]})

    render, filename = _RENDERERS[target]
    return {
        "format": target,
        "content": render(cases) if cases else "",
        "suggested_filename": filename,
        "exported_count": len(cases),
        "skipped_testcases": skipped,
    }


def _line(text: Any) -> str:
    """Collapse to one line, so no value can break out of the line it is on."""
    return " ".join(str(text).split())


def _gherkin(cases: list[TestCase]) -> str:
    features: dict[str, list[TestCase]] = {}
    for case in cases:
        features.setdefault(_line(case.feature or case.module or "Test Suite"), []).append(case)
    if len(features) > 1:
        # A .feature file holds exactly one Feature.
        features = {"Test Suite": cases}

    out = []
    for feature, members in features.items():
        out.append(f"Feature: {feature}")
        for case in members:
            tags = dict.fromkeys(
                re.sub(r"[\s@]+", "-", tag.strip())
                for tag in [*case.labels, case.priority.value, *case.requirements]
                if tag.strip()
            )
            out += [
                "",
                "  " + " ".join(f"@{tag}" for tag in tags),
                f"  Scenario: {_line(case.title)}",
            ]
            for index, condition in enumerate(case.preconditions):
                out.append(f"    {'And' if index else 'Given'} {_line(condition)}")
            for step in case.steps:
                out.append(f"    When {_line(step.action)}")
                out.append(f"    Then {_line(step.expected_result)}")
    return "\n".join(out) + "\n"


def _cell(value: Any) -> str:
    """Neutralize a cell a spreadsheet would run as a formula."""
    text = str(value)
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def _csv(cases: list[TestCase]) -> str:
    """One row per step; case-level columns only on the first, as importers expect."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for case in cases:
        for index, step in enumerate(case.steps):
            head = [
                case.id or "",
                case.title,
                case.description,
                case.module or "",
                case.priority.value,
                "\n".join(case.preconditions),
            ]
            tail = [", ".join(case.labels), ", ".join(case.requirements)]
            row = [
                *(head if index == 0 else [""] * len(head)),
                step.step_number,
                step.action,
                step.expected_result,
                *(tail if index == 0 else [""] * len(tail)),
            ]
            writer.writerow([_cell(value) for value in row])
    return buffer.getvalue()


def _markdown(cases: list[TestCase]) -> str:
    def cell(text: Any) -> str:
        return _line(text).replace("|", "\\|")

    out = []
    for case in cases:
        out += [f"## {_line(case.title)}", "", _line(case.description), ""]
        out.append(
            f"**ID:** {_line(case.id or '-')} · **Öncelik:** {case.priority.value} · "
            f"**Risk:** {case.risk_level.value} · **Modül:** {_line(case.module or '-')}"
        )
        if case.preconditions:
            out += ["", "**Ön koşullar**", ""]
            out += [f"- {_line(p)}" for p in case.preconditions]
        out += ["", "| # | Adım | Beklenen sonuç |", "|---|------|----------------|"]
        out += [
            f"| {s.step_number} | {cell(s.action)} | {cell(s.expected_result)} |"
            for s in case.steps
        ]
        out += ["", f"**Beklenen sonuç:** {_line(case.expected_result)}", ""]
    return "\n".join(out)


_ASCII = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def _pytest(cases: list[TestCase]) -> str:
    return _python(cases, ["import pytest", ""], "")


def _playwright_python(cases: list[TestCase]) -> str:
    header = ["import pytest", "from playwright.sync_api import Page", ""]
    return _python(cases, header, "page: Page")


_APPIUM_HEADER = """\
import os

import pytest
from appium import webdriver
from appium.options.android import UiAutomator2Options
from appium.options.ios import XCUITestOptions


@pytest.fixture
def driver():
    ios = os.environ.get("APPIUM_PLATFORM", "android").lower() == "ios"
    options = XCUITestOptions() if ios else UiAutomator2Options()
    options.app = os.environ["APPIUM_APP"]
    server = os.environ.get("APPIUM_SERVER_URL", "http://127.0.0.1:4723")
    driver = webdriver.Remote(server, options=options)
    yield driver
    driver.quit()
"""


def _appium(cases: list[TestCase]) -> str:
    return _python(cases, _APPIUM_HEADER.split("\n"), "driver")


def _python(cases: list[TestCase], header: list[str], argument: str) -> str:
    """Pytest functions taking ``argument``, all skipped until implemented."""
    out = ['"""Generated by QA-MCP. Each test is a skeleton until it is implemented."""', ""]
    out += header
    used: set[str] = set()
    for case in cases:
        slug = re.sub(r"[^a-z0-9]+", "_", case.title.translate(_ASCII).lower()).strip("_")[:60]
        name = base = f"test_{slug or 'case'}"
        suffix = 2
        while name in used:
            name = f"{base}_{suffix}"
            suffix += 1
        used.add(name)
        out += ["", '@pytest.mark.skip(reason="QA-MCP skeleton: not implemented")']
        # json escapes are a subset of Python's, so the literal cannot be escaped.
        out += [
            f"def {name}({argument}):",
            f"    {json.dumps(_line(case.title), ensure_ascii=False)}",
        ]
        out += [f"    # Given: {_line(p)}" for p in case.preconditions]
        for step in case.steps:
            out.append(f"    # {step.step_number}. {_line(step.action)}")
            out.append(f"    #    -> {_line(step.expected_result)}")
        out += ["    raise NotImplementedError", ""]
    return "\n".join(out)


def _playwright(cases: list[TestCase]) -> str:
    def text(value: Any) -> str:
        return json.dumps(_line(value), ensure_ascii=False)

    out = ["// Generated by QA-MCP. test.fixme keeps each skeleton from counting as passed."]
    out += ["import { test } from '@playwright/test';", ""]
    for case in cases:
        out.append(f"test.fixme({text(case.title)}, async ({{ page }}) => {{")
        out += [f"  // Given: {_line(p)}" for p in case.preconditions]
        for step in case.steps:
            out.append(f"  await test.step({text(step.action)}, async () => {{")
            out += [f"    // Expect: {_line(step.expected_result)}", "  });"]
        out += ["});", ""]
    return "\n".join(out)


_RENDERERS: dict[str, tuple[Callable[[list[TestCase]], str], str]] = {
    "gherkin": (_gherkin, "testcases.feature"),
    "csv": (_csv, "testcases.csv"),
    "markdown": (_markdown, "testcases.md"),
    "pytest": (_pytest, "test_generated.py"),
    "playwright": (_playwright, "generated.spec.ts"),
    "playwright-python": (_playwright_python, "test_generated.py"),
    "appium": (_appium, "test_mobile_generated.py"),
}
