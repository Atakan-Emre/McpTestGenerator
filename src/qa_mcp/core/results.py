"""
Typed tool results.

These models are the published contract of every QA-MCP tool. The MCP runtime
derives each tool's ``outputSchema`` from them and validates the structured
content it returns, so a change here is a change to the public API.

The tool implementations in ``qa_mcp.tools`` stay dict-based and free of MCP
imports; the dicts are validated into these models at the server boundary.

Every model allows extra keys. A tool may add a field without breaking a client
that has not been updated, and error-shaped results (which carry an extra
``error``) validate against the same model as successful ones.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Result(BaseModel):
    """Base for every tool result: open to extension, forbidding nothing."""

    model_config = ConfigDict(extra="allow")


# ---------------------------------------------------------------------------
# testcase_generate
# ---------------------------------------------------------------------------


class CoverageSummary(_Result):
    positive_scenarios: int = Field(description="Number of positive scenarios generated")
    negative_scenarios: int = Field(description="Number of negative scenarios generated")
    boundary_tests: int = Field(description="Number of boundary test suggestions")
    acceptance_criteria_covered: list[str] = Field(description="Acceptance criteria ids covered")


class GenerateResult(_Result):
    testcases: list[dict[str, Any]] = Field(description="Generated standard test cases")
    suggestions: list[str] = Field(description="Additional testing suggestions")
    coverage_summary: CoverageSummary
    total_generated: int = Field(description="Number of test cases generated")


# ---------------------------------------------------------------------------
# testcase_lint / testcase_lint_batch
# ---------------------------------------------------------------------------


class LintIssue(_Result):
    severity: Literal["error", "warning", "info"]
    field: str = Field(description="Field the issue concerns")
    rule: str = Field(description="Lint rule id")
    message: str
    suggestion: str | None = None


class LintSummary(_Result):
    total_issues: int
    errors: int
    warnings: int
    info: int
    minimum_score: int = Field(description="Score required to pass")


class LintResult(_Result):
    score: int = Field(ge=0, le=100)
    grade: Literal["A", "B", "C", "D", "F"]
    passed: bool = Field(description="Met the minimum quality threshold")
    schema_valid: bool = Field(description="Conforms to the QA-MCP standard's schema constraints")
    schema_errors: list[str] = Field(default_factory=list)
    issues: list[LintIssue] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    improvement_plan: list[dict[str, Any]] | None = None
    summary: LintSummary | None = None


class CommonIssue(_Result):
    rule: str
    count: int


class LintAggregate(_Result):
    total_testcases: int
    average_score: float
    pass_rate: float
    passed_count: int
    failed_count: int
    total_issues: int
    common_issues: list[CommonIssue] = Field(default_factory=list)


class LintBatchResult(_Result):
    results: list[LintResult]
    aggregate: LintAggregate
    recommendations: list[str] = Field(default_factory=list)
    grade_distribution: dict[str, int] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# testcase_normalize
# ---------------------------------------------------------------------------


class NormalizeResult(_Result):
    testcase: dict[str, Any] | None = Field(
        description="Test case raised to the standard; null when it could not be parsed"
    )
    source_format_detected: Literal["markdown", "gherkin", "json", "plain"]
    transformations: list[str] = Field(description="Transformations applied")
    warnings: list[str] = Field(description="Fields that were padded or changed")


# ---------------------------------------------------------------------------
# testcase_to_xray / testcase_to_xray_batch
# ---------------------------------------------------------------------------


class FieldMappingReport(_Result):
    mapped_fields: list[str] = Field(
        default_factory=list, description="Written to first-class Xray fields"
    )
    embedded_in_description: list[str] = Field(
        default_factory=list,
        description="No Xray equivalent, rendered into the description body",
    )
    unmapped_fields: list[str] = Field(
        default_factory=list, description="Genuinely could not be carried over"
    )
    custom_fields_used: list[str] = Field(default_factory=list)


class XrayConversionResult(_Result):
    xray_payload: dict[str, Any] | None = Field(description="Import-ready Xray JSON")
    field_mapping_report: FieldMappingReport
    warnings: list[str] = Field(default_factory=list)


class XrayBatchSummary(_Result):
    total: int
    successful: int
    failed: int


class XrayBatchResult(_Result):
    xray_payloads: list[dict[str, Any]] = Field(default_factory=list)
    import_payload: dict[str, Any]
    summary: XrayBatchSummary
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# suite_compose / suite_coverage_report
# ---------------------------------------------------------------------------


class SuiteCompositionResult(_Result):
    suite: dict[str, Any] | None = Field(description="Composed suite; null on error")
    selected_testcases: list[dict[str, Any]] = Field(default_factory=list)
    excluded_count: int = 0
    selection_rationale: list[dict[str, Any]] = Field(
        default_factory=list, description="Why each test case was included or excluded"
    )
    coverage_summary: dict[str, Any] = Field(default_factory=dict)
    recommendations: list[str] = Field(default_factory=list)
    duration_warning: bool = False
    errors: list[str] | None = None


class CoverageReportResult(_Result):
    total_testcases: int
    skipped_testcases: list[dict[str, str]] = Field(
        default_factory=list, description="Inputs that did not conform and were left out"
    )
    requirement_coverage: dict[str, Any] | None = None
    requirement_mapping: dict[str, Any] = Field(default_factory=dict)
    module_coverage: dict[str, Any] | None = None
    module_test_count: dict[str, int] = Field(default_factory=dict)
    risk_distribution: dict[str, int] = Field(default_factory=dict)
    scenario_distribution: dict[str, int] = Field(default_factory=dict)
    gaps: list[dict[str, Any]] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# xray_get_mapping_template
# ---------------------------------------------------------------------------


class XrayMappingTemplate(_Result):
    standard_mappings: dict[str, Any]
    custom_field_suggestions: dict[str, Any]
    xray_specific: dict[str, Any]
    notes: list[str]


# ---------------------------------------------------------------------------
# Jira/Xray integration (only registered when a tenant is configured)
# ---------------------------------------------------------------------------


class XrayAccount(_Result):
    display_name: str | None = None
    email: str | None = None
    account_id: str | None = None
    active: bool | None = None


class XrayApiStatus(_Result):
    reachable: bool = Field(description="Whether Xray's own API (test steps) is reachable")
    detail: str | None = None
    missing_settings: list[str] = Field(default_factory=list)


class XrayConnectionStatus(_Result):
    connected: bool
    base_url: str | None = None
    api_version: str | None = None
    auth_mode: str | None = None
    deployment: str | None = Field(None, description="'cloud' or 'server'")
    account: XrayAccount
    xray_api: XrayApiStatus | None = None
    write_tools_enabled: bool


class XrayTestSummary(_Result):
    issue_key: str | None = None
    issue_id: str | None = None
    summary: str | None = None
    status: str | None = None
    priority: str | None = None
    issue_type: str | None = None
    labels: list[str] = Field(default_factory=list)
    components: list[str] = Field(default_factory=list)


class XraySearchResult(_Result):
    jql: str
    total: int | None = Field(
        None, description="Null when Jira Cloud has more matches than returned; it gives no total"
    )
    returned: int
    tests: list[XrayTestSummary] = Field(default_factory=list)


class XrayCreateResult(_Result):
    created: bool
    issue_key: str | None = None
    issue_id: str | None = None
    url: str | None = None
    steps_imported: int = Field(0, description="How many test steps actually landed in Xray")
    api_used: str | None = Field(None, description="Which API created the test")
    warnings: list[str] = Field(default_factory=list)


class XrayImportResult(_Result):
    imported: bool
    test_execution_key: str | None = None
    url: str | None = None
    tests_in_report: int
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# testrun_analyze
# ---------------------------------------------------------------------------


class RunSummary(_Result):
    total: int
    passed: int
    failed: int
    errors: int
    skipped: int
    duration_seconds: float
    pass_rate: float | None = Field(description="Percent of executed tests; null if none ran")


class FailureCluster(_Result):
    signature: str = Field(description="The failure with its variable parts removed")
    count: int
    example_message: str
    tests: list[str]


class TestHistory(_Result):
    __test__ = False

    test: str
    runs: int = Field(description="Runs in which the test executed")
    failures: int
    history: str = Field(description="One letter per run, oldest first: P, F or S (skipped)")


class SlowTest(_Result):
    test: str
    seconds: float


class EnvironmentSummary(_Result):
    environment: str = Field(description="Browser or device project")
    total: int
    failed: int


class EnvironmentSpecificFailure(_Result):
    test: str
    failing_in: list[str]
    passing_in: list[str]


class RunAnalysisResult(_Result):
    runs: list[RunSummary] = Field(description="Oldest first, as given")
    failure_clusters: list[FailureCluster] = Field(
        description="Failures of the latest run grouped by cause"
    )
    flaky: list[TestHistory] = Field(description="Outcome changed back and forth, or on retry")
    regressions: list[TestHistory] = Field(description="Passed until some run, failing since")
    consistently_failing: list[TestHistory]
    recovered: list[TestHistory]
    environments: list[EnvironmentSummary] = Field(
        description="Latest run per browser or device; empty if the report does not name them"
    )
    environment_specific: list[EnvironmentSpecificFailure] = Field(
        description="Latest run: fails in some environments, passes in others"
    )
    slowest: list[SlowTest]
    truncated: bool
    recommendations: list[str]


# ---------------------------------------------------------------------------
# testcase_from_openapi / testcase_export / testcase_find_duplicates
# ---------------------------------------------------------------------------


class SkippedTestCase(_Result):
    index: str
    reason: str


class OpenApiGenerateResult(_Result):
    api_title: str
    testcases: list[dict[str, Any]] = Field(description="Generated standard test cases")
    total_generated: int
    operations_matched: int
    operations_covered: int
    remaining_operations: list[str] = Field(
        description="Left out by max_testcases; request them with path_prefix, methods or tags"
    )
    spec_gaps: list[str] = Field(description="What the document leaves too vague to test")
    warnings: list[str]


class ExportResult(_Result):
    format: str
    content: str
    suggested_filename: str
    exported_count: int
    skipped_testcases: list[SkippedTestCase]


class TestCaseReference(_Result):
    __test__ = False

    index: int
    id: str | None = None
    title: str


class DuplicatePair(_Result):
    first: TestCaseReference
    second: TestCaseReference
    similarity: float


class DuplicatesResult(_Result):
    total_testcases: int
    duplicate_pairs: list[DuplicatePair]
    removable_count: int
    skipped_testcases: list[SkippedTestCase]


# ---------------------------------------------------------------------------
# testdata_boundary / testdata_pairwise
# ---------------------------------------------------------------------------


class BoundaryValue(_Result):
    value: Any = Field(description="Null with a length set: a string too long to write out")
    valid: bool = Field(description="Whether the system should accept it")
    reason: str
    boundary: bool
    length: int | None = None


class BoundaryField(_Result):
    field: str
    values: list[BoundaryValue]


class BoundaryResult(_Result):
    fields: list[BoundaryField]
    total_values: int
    warnings: list[str]


class PairwiseResult(_Result):
    combinations: list[dict[str, Any]]
    total_combinations: int
    exhaustive_combinations: int
    reduction_percent: float
    pairs_covered: int
    excluded_pairs: list[dict[str, Any]] = Field(
        description="Pairs the forbidden rules make impossible"
    )


# ---------------------------------------------------------------------------
# SonarQube integration (only registered when an instance is configured)
# ---------------------------------------------------------------------------


class SonarConnectionStatus(_Result):
    connected: bool
    base_url: str | None = None
    deployment: str | None = Field(None, description="'cloud' or 'server'")
    project_key: str | None = None
    project_accessible: bool | None = Field(
        None, description="Whether the default project is readable; null when none is configured"
    )
    detail: str | None = None


class SonarGateCondition(_Result):
    metric: str | None = None
    status: str | None = None
    comparator: str | None = None
    threshold: str | None = None
    actual: str | None = None


class SonarQualityGateResult(_Result):
    project_key: str
    status: str = Field(description="OK, WARN, ERROR, or NONE when no gate was evaluated")
    passed: bool
    failed_conditions: list[SonarGateCondition] = Field(default_factory=list)
    conditions: list[SonarGateCondition] = Field(default_factory=list)


class SonarImpact(_Result):
    software_quality: str | None = None
    severity: str | None = None


class SonarIssue(_Result):
    key: str | None = None
    rule: str | None = None
    message: str | None = None
    file: str | None = None
    line: int | None = None
    status: str | None = None
    impacts: list[SonarImpact] = Field(default_factory=list)


class SonarIssueSearchResult(_Result):
    project_key: str
    total: int
    returned: int
    issues: list[SonarIssue] = Field(default_factory=list)


class SonarFileCoverage(_Result):
    path: str | None = None
    coverage: float | None = None
    lines_to_cover: int = 0
    uncovered_lines: int = 0
    uncovered_conditions: int = 0


class SonarCoverageGapsResult(_Result):
    project_key: str
    coverage_reported: bool = Field(
        description="False when the analysis imported no coverage; an empty list then means nothing"
    )
    overall_coverage: float | None = None
    files: list[SonarFileCoverage] = Field(
        default_factory=list, description="Files with uncovered code, most uncovered lines first"
    )
    detail: str | None = None


# ---------------------------------------------------------------------------
# testcase_mobile / testdata_device_matrix
# ---------------------------------------------------------------------------


class MobileTestCasesResult(_Result):
    app_name: str
    testcases: list[dict[str, Any]] = Field(description="Test cases in QA-MCP standard format")
    total: int
    features_not_covered: list[str] = Field(
        description="Features left out because they were not requested"
    )


class SelectedDevice(_Result):
    name: str
    platform: str
    os_version: str
    usage: float
    reason: str
    cumulative_coverage_percent: float


class DeviceMatrixResult(_Result):
    selected: list[SelectedDevice] = Field(description="In the order worth testing")
    coverage_percent: float = Field(description="Share of the listed usage, not of the market")
    target_reached: bool
    not_represented: list[str] = Field(description="Platforms and OS versions without a device")
    omitted_devices: int
    recommendations: list[str]


# ---------------------------------------------------------------------------
# BrowserStack
# ---------------------------------------------------------------------------


class BrowserStackBuild(_Result):
    build_id: str | None = None
    name: str | None = None
    status: str | None = None
    duration_seconds: float | None = None


class BrowserStackBuildsResult(_Result):
    product: str
    builds: list[BrowserStackBuild] = Field(description="Newest first")


class BrowserStackFailure(_Result):
    test: str
    scope: str = Field(
        description="everywhere, environment_specific, unstable (passed and failed in one "
        "environment), single_environment (ran in only one), or inconclusive"
    )
    failing_in: list[str]
    passing_in: list[str]
    reason: str | None = None


class BrowserStackEnvironment(_Result):
    environment: str
    passed: int
    failed: int
    unmarked: int


class BrowserStackBuildAnalysis(_Result):
    build_id: str
    product: str
    sessions: int
    passed: int
    failed: int
    unmarked: int = Field(description="Sessions no test marked as passed or failed")
    failures: list[BrowserStackFailure]
    total_failures: int
    environments: list[BrowserStackEnvironment]
    sessions_truncated: bool
    recommendations: list[str]


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

RESULT_MODELS: dict[str, type[_Result]] = {
    "testcase_generate": GenerateResult,
    "testcase_lint": LintResult,
    "testcase_lint_batch": LintBatchResult,
    "testcase_normalize": NormalizeResult,
    "testcase_to_xray": XrayConversionResult,
    "testcase_to_xray_batch": XrayBatchResult,
    "suite_compose": SuiteCompositionResult,
    "suite_coverage_report": CoverageReportResult,
    "xray_get_mapping_template": XrayMappingTemplate,
    "xray_verify_connection": XrayConnectionStatus,
    "xray_get_test": XrayTestSummary,
    "xray_search_tests": XraySearchResult,
    "xray_create_test": XrayCreateResult,
    "xray_import_results": XrayImportResult,
    "testcase_from_openapi": OpenApiGenerateResult,
    "testcase_export": ExportResult,
    "testcase_find_duplicates": DuplicatesResult,
    "testdata_boundary": BoundaryResult,
    "testdata_pairwise": PairwiseResult,
    "testrun_analyze": RunAnalysisResult,
    "sonar_verify_connection": SonarConnectionStatus,
    "sonar_quality_gate": SonarQualityGateResult,
    "sonar_search_issues": SonarIssueSearchResult,
    "sonar_coverage_gaps": SonarCoverageGapsResult,
    "testcase_mobile": MobileTestCasesResult,
    "testdata_device_matrix": DeviceMatrixResult,
    "browserstack_list_builds": BrowserStackBuildsResult,
    "browserstack_analyze_build": BrowserStackBuildAnalysis,
}
