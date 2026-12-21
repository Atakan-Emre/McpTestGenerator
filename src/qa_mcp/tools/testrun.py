"""
Test Run Analysis Tool.

Turns the JUnit XML or Playwright JSON of one or more runs into what a tester
decides on: which failures share a cause, which tests are flaky rather than
broken, and which fail in only some browsers.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from qa_mcp.core.errors import InvalidInputError
from qa_mcp.core.junit import (
    FAILING,
    JUnitError,
    TestOutcome,
    TestRun,
    collect,
    encode_text,
    failure_signature,
    parse_document,
)
from qa_mcp.core.playwright_report import parse_playwright
from qa_mcp.core.workspace import read_tree


def analyze_runs(runs: list[str], workspace: Path | None = None, max_items: int = 20) -> dict:
    """
    Analyze test runs, oldest first.

    Args:
        runs: One entry per run - the report's text, or a workspace path to a
            report file or to a directory of JUnit files (Surefire writes one per class)
        workspace: Directory paths are resolved in
        max_items: Upper bound on every list in the result

    Returns:
        Dictionary containing run totals, the latest run's failures grouped by
        cause, and the tests whose history makes them flaky, regressed or broken
    """
    if not runs:
        raise InvalidInputError("En az bir test koşumu gerekli.")
    max_items = max(1, max_items)

    loaded = [_load(run, workspace) for run in runs]
    parsed = [run for run, _ in loaded]
    unread = sum(skipped for _, skipped in loaded)
    latest = parsed[-1]
    history = _classify(parsed)

    slowest = sorted(latest.tests.values(), key=lambda t: t.duration, reverse=True)
    clusters = _cluster_failures(latest)
    specific = _environment_specific(latest)
    truncated = any(len(v) > max_items for v in (clusters, specific, *history.values()))

    return {
        "runs": [_summarize(run) for run in parsed],
        "failure_clusters": [
            {**cluster, "tests": cluster["tests"][:max_items]} for cluster in clusters[:max_items]
        ],
        "flaky": history["flaky"][:max_items],
        "regressions": history["regressions"][:max_items],
        "consistently_failing": history["consistently_failing"][:max_items],
        "recovered": history["recovered"][:max_items],
        "environments": _by_environment(latest),
        "environment_specific": specific[:max_items],
        "slowest": [
            {"test": t.key, "seconds": round(t.duration, 3)} for t in slowest[:5] if t.duration
        ],
        "truncated": truncated,
        "recommendations": _recommend(parsed, clusters, history, specific, unread),
    }


def _load(run: str, workspace: Path | None) -> tuple[TestRun, int]:
    """Read one run; also return how many files had to be left out.

    A report directory often holds other XML too, such as TestNG's own files.
    """
    if run.lstrip("\ufeff \t\r\n").startswith(("<", "{")):
        documents = [encode_text(run)]
    else:
        documents = read_tree(run, "*.xml", workspace)
    parsed = []
    error: JUnitError | None = None
    for document in documents:
        try:
            parsed.append(_parse(document))
        except JUnitError as exc:
            error = exc
    if error and not parsed:
        raise error
    return collect(parsed), len(documents) - len(parsed)


def _parse(document: bytes) -> list[TestOutcome]:
    if document.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"{"):
        return parse_playwright(document)
    return parse_document(document)


def _summarize(run: TestRun) -> dict:
    executed = run.count("passed", *FAILING)
    return {
        "total": len(run.tests),
        "passed": run.count("passed"),
        "failed": run.count("failed"),
        "errors": run.count("error"),
        "skipped": run.count("skipped"),
        "duration_seconds": round(sum(t.duration for t in run.tests.values()), 2),
        "pass_rate": round(run.count("passed") / executed * 100, 1) if executed else None,
    }


def _cluster_failures(run: TestRun) -> list[dict]:
    """Group failures by signature, biggest group first."""
    groups = defaultdict(list)
    for test in run.tests.values():
        if test.outcome in FAILING:
            groups[failure_signature(test)].append(test)
    clusters = [
        {
            "signature": signature,
            "count": len(tests),
            "example_message": tests[0].message[:300],
            "tests": [t.key for t in tests],
        }
        for signature, tests in groups.items()
    ]
    return sorted(clusters, key=lambda c: (-c["count"], c["signature"]))


def _by_environment(run: TestRun) -> list[dict]:
    """Totals per browser or device project, worst first."""
    groups = defaultdict(list)
    for test in run.tests.values():
        if test.environment:
            groups[test.environment].append(test)
    rows = [
        {
            "environment": environment,
            "total": len(tests),
            "failed": sum(t.outcome in FAILING for t in tests),
        }
        for environment, tests in groups.items()
    ]
    return sorted(rows, key=lambda r: (-r["failed"], r["environment"]))


def _environment_specific(run: TestRun) -> list[dict]:
    """Tests that fail in some environments and pass in others."""
    groups = defaultdict(list)
    for test in run.tests.values():
        if test.environment and test.outcome != "skipped":
            groups[test.test_id].append(test)
    rows = []
    for test_id, tests in groups.items():
        failing = [t.environment for t in tests if t.outcome in FAILING]
        passing = [t.environment for t in tests if t.outcome == "passed"]
        if failing and passing:
            rows.append({"test": test_id, "failing_in": failing, "passing_in": passing})
    return sorted(rows, key=lambda r: r["test"])


def _classify(runs: list[TestRun]) -> dict[str, list[dict]]:
    """Read each test's history for what it says about the test.

    Any mix of passes and failures is often called flaky. A test that passed
    until some run and has failed since is a regression, and hiding it under
    "flaky" is how real bugs get ignored, so flaky needs the outcome to change
    direction at least twice, or to change within a single run through a retry.
    """
    result: dict[str, list[dict]] = {
        "flaky": [],
        "regressions": [],
        "consistently_failing": [],
        "recovered": [],
    }
    for test_id in dict.fromkeys(t for run in runs for t in run.tests):
        seen = [run.tests[test_id] for run in runs if test_id in run.tests]
        executed = [t for t in seen if t.outcome != "skipped"]
        failing = [t.outcome in FAILING for t in executed]
        changes = sum(a != b for a, b in zip(failing, failing[1:], strict=False))
        entry = {
            "test": test_id,
            "runs": len(executed),
            "failures": sum(failing),
            # Oldest first: P passed, F failed, S skipped.
            "history": "".join(
                "S" if t.outcome == "skipped" else "F" if t.outcome in FAILING else "P"
                for t in seen
            ),
        }
        flaked = any(t.flaked for t in seen)
        # An old retry does not explain a test that has kept failing since.
        broke = changes == 1 and all(failing[-2:])
        if changes >= 2 or (flaked and not broke):
            result["flaky"].append(entry)
        elif changes == 1:
            result["regressions" if failing[-1] else "recovered"].append(entry)
        elif len(failing) >= 2 and all(failing):
            result["consistently_failing"].append(entry)
    for entries in result.values():
        entries.sort(key=lambda e: (-e["failures"], e["test"]))
    return result


def _recommend(
    runs: list[TestRun],
    clusters: list[dict],
    history: dict[str, list[dict]],
    specific: list[dict],
    unread: int,
) -> list[str]:
    recommendations = []
    if not runs[-1].tests:
        recommendations.append("Son koşumda hiç test yok; raporun doğru üretildiğini kontrol edin.")
    if unread:
        recommendations.append(
            f"Dizindeki {unread} XML dosyası okunabilir bir JUnit raporu değil ve atlandı; "
            "aralarında yarım kalmış bir rapor olmadığından emin olun."
        )
    if runs[-1].repeated:
        recommendations.append(
            f"Son koşumda {runs[-1].repeated} sonuç başka bir testle aynı adı taşıyor (#2, #3 ...): "
            "yeniden deneme veya aynı testin farklı verisi olabilir."
        )
    if clusters and clusters[0]["count"] > 1:
        recommendations.append(
            f"{clusters[0]['count']} hata aynı imzayı paylaşıyor; önce bu ortak nedeni inceleyin."
        )
    if specific:
        recommendations.append(
            f"{len(specific)} test yalnızca bazı tarayıcı veya cihazlarda başarısız; ortak iş "
            "mantığından önce uyumluluğa bakın."
        )
    if history["regressions"]:
        recommendations.append(
            f"{len(history['regressions'])} test önce geçip sonra kalmış: flaky değil, muhtemel "
            "regresyon. Aradaki değişikliklere bakın."
        )
    if history["flaky"]:
        recommendations.append(
            f"{len(history['flaky'])} test kararsız; kök nedeni bulunana kadar merge kapısından "
            "ayırıp takip edin."
        )
    if len(runs) == 1:
        recommendations.append(
            "Tek koşum verildi; regresyon ve flaky ayrımı için birden fazla koşum verin."
        )
    return recommendations
