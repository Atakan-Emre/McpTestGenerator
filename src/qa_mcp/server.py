"""
QA-MCP Server - Main Entry Point.

MCP server for test case generation, quality control, and Xray integration,
built on the mcp 2.x ``MCPServer`` API.

Tools are plain typed functions: the runtime derives each input schema from the
signature and each output schema from the Pydantic result model, so the schemas
cannot drift from the code that produces them. The behaviour itself lives in
``qa_mcp.tools``, which imports nothing from MCP.

What the server exposes depends on configuration. The analysis tools are
always available and never touch the network. The Jira/Xray and SonarQube tools
appear only once that system is configured, and the one that writes appears only
when writes have been explicitly enabled.
"""

import argparse
import asyncio
import functools
import json
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal, TypeVar, cast

from mcp.server.extension import CallNext, Extension, HandlerResult
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import (
    CallToolRequestParams,
    Completion,
    CompletionArgument,
    CompletionContext,
    PromptReference,
    ResourceTemplateReference,
    ToolAnnotations,
)
from pydantic import BaseModel, ConfigDict, Field

from qa_mcp import __version__
from qa_mcp.config import Settings, get_settings, reload_settings
from qa_mcp.core.errors import InvalidInputError, QAError
from qa_mcp.core.junit import encode_text
from qa_mcp.core.results import (
    BoundaryResult,
    BrowserStackBuildAnalysis,
    BrowserStackBuildsResult,
    CoverageReportResult,
    DeviceMatrixResult,
    DuplicatesResult,
    ExportResult,
    GenerateResult,
    LintBatchResult,
    LintResult,
    MobileTestCasesResult,
    NormalizeResult,
    OpenApiGenerateResult,
    PairwiseResult,
    RunAnalysisResult,
    SonarConnectionStatus,
    SonarCoverageGapsResult,
    SonarIssueSearchResult,
    SonarQualityGateResult,
    SuiteCompositionResult,
    XrayBatchResult,
    XrayConnectionStatus,
    XrayConversionResult,
    XrayCreateResult,
    XrayImportResult,
    XrayMappingTemplate,
    XraySearchResult,
    XrayTestSummary,
)
from qa_mcp.core.workspace import read_file
from qa_mcp.prompts.templates import PROMPT_REGISTRY
from qa_mcp.resources.standards import (
    get_bad_examples,
    get_good_examples,
    get_lint_rules,
    get_testcase_standard,
    get_xray_mapping,
)
from qa_mcp.tools.compose import compose_suite, coverage_report
from qa_mcp.tools.duplicates import find_duplicates
from qa_mcp.tools.export import export_testcases
from qa_mcp.tools.generate import generate_testcase
from qa_mcp.tools.lint import lint_batch, lint_testcase
from qa_mcp.tools.mobile import device_matrix, mobile_testcases
from qa_mcp.tools.normalize import normalize_testcase
from qa_mcp.tools.openapi import generate_from_openapi
from qa_mcp.tools.testdata import boundary_values, pairwise
from qa_mcp.tools.testrun import analyze_runs
from qa_mcp.tools.to_xray import (
    convert_batch_to_xray,
    convert_to_xray,
    get_xray_field_mapping_template,
)

logger = logging.getLogger("qa-mcp")

# PROMPT_REGISTRY is a table of factories; the values are untyped at the table.
PromptFactory = Callable[..., dict[str, Any]]

RiskLevel = Literal["low", "medium", "high", "critical"]
TestType = Literal["Manual", "Automated", "Generic"]
SourceFormat = Literal["auto", "markdown", "gherkin", "json", "plain"]
HttpMethod = Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
ExportFormat = Literal[
    "gherkin", "csv", "markdown", "pytest", "playwright", "playwright-python", "appium"
]
MobilePlatform = Literal["android", "ios"]
MobileFeature = Literal[
    "offline",
    "camera",
    "location",
    "notifications",
    "deep_links",
    "biometrics",
    "payments",
    "forms",
]
BrowserStackProduct = Literal["automate", "app_automate"]
SonarSeverity = Literal["BLOCKER", "HIGH", "MEDIUM", "LOW", "INFO"]
SonarSoftwareQuality = Literal["SECURITY", "RELIABILITY", "MAINTAINABILITY"]
SuiteTarget = Literal["smoke", "sanity", "regression", "e2e", "integration", "performance"]


F = TypeVar("F", bound=Callable[..., Any])


class FieldDefinition(BaseModel):
    """One input field for boundary value analysis."""

    # A misspelt constraint would otherwise silently mean "no constraint".
    model_config = ConfigDict(extra="forbid")

    name: str
    type: Literal["integer", "number", "string", "date", "boolean", "enum"]
    minimum: float | str | None = Field(None, description="Alt sınır; date için YYYY-AA-GG")
    maximum: float | str | None = Field(None, description="Üst sınır; date için YYYY-AA-GG")
    min_length: int | None = Field(None, ge=0)
    max_length: int | None = Field(None, ge=0)
    allowed_values: list[Any] | None = Field(None, description="enum için izin verilen değerler")
    step: float | None = Field(None, gt=0, description="En küçük artış, örn. para için 0.01")
    required: bool = True


class DeviceUsage(BaseModel):
    """One device or browser from the product's own analytics."""

    model_config = ConfigDict(extra="forbid")

    name: str
    platform: str = Field(description="örn. android, ios; web için tarayıcı adı")
    os_version: str = Field(description="örn. 14 veya 17.2; web için tarayıcı sürümü")
    usage: float = Field(ge=0, description="Kullanım yüzdesi veya kullanıcı sayısı")


# Values the qa://examples/{quality} template accepts.
EXAMPLE_QUALITIES = ("good", "bad")

# Completion suggestions for free-text prompt arguments.
PROMPT_ARGUMENT_SUGGESTIONS: dict[str, list[str]] = {
    "max_duration": ["15", "30", "60", "120"],
}

# Pre-1.0.3 dotted names, published only when legacy_tool_aliases is on.
TOOL_NAME_ALIASES = {
    "testcase.generate": "testcase_generate",
    "testcase.lint": "testcase_lint",
    "testcase.lint_batch": "testcase_lint_batch",
    "testcase.normalize": "testcase_normalize",
    "testcase.to_xray": "testcase_to_xray",
    "testcase.to_xray_batch": "testcase_to_xray_batch",
    "suite.compose": "suite_compose",
    "suite.coverage_report": "suite_coverage_report",
    "xray.get_mapping_template": "xray_get_mapping_template",
}

# Every analysis tool is a pure transformation of its arguments: nothing is
# persisted, no external system is contacted, and repeating a call changes
# nothing. Declaring that lets clients skip the approval prompts they show for
# tools that might mutate state.
READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)

# Jira, SonarQube and BrowserStack reads change nothing but do reach an external system.
REMOTE_READ = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

# Creating an issue is additive rather than destructive, but it is neither
# read-only nor idempotent: calling twice creates two issues.
REMOTE_WRITE = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=True,
)


# ==============================================================================
# Audit logging
# ==============================================================================


class AuditExtension(Extension):
    """Log every tool invocation.

    mcp 2.x has no central dispatch to hang this off, so it is an interceptor.
    Argument *names* are recorded but never their values: a test case payload
    can be large, and an Xray argument can be sensitive.
    """

    # SEP-2133 requires a reverse-DNS vendor prefix on extension identifiers.
    identifier = "com.atakanemre.qa-mcp/audit"

    async def intercept_tool_call(
        self,
        params: CallToolRequestParams,
        ctx: Any,
        call_next: CallNext,
    ) -> HandlerResult:
        if not get_settings().audit_log_enabled:
            return await call_next(ctx)

        started = datetime.now()
        entry: dict[str, Any] = {
            "timestamp": started.isoformat(),
            "tool": params.name,
            "argument_names": sorted(params.arguments or {}),
        }
        try:
            result = await call_next(ctx)
        except Exception as exc:
            self._log(entry, started, outcome="error", error_type=type(exc).__name__)
            raise

        # A failing tool usually does not reach here as an exception: the
        # runtime converts it into a result carrying isError below this
        # interceptor. Reading the flag is what makes the audit trail honest.
        failed = bool(getattr(result, "isError", None) or getattr(result, "is_error", None))
        self._log(entry, started, outcome="error" if failed else "ok")
        return result

    @staticmethod
    def _log(
        entry: dict[str, Any],
        started: datetime,
        *,
        outcome: str,
        error_type: str | None = None,
    ) -> None:
        entry["outcome"] = outcome
        if error_type:
            entry["error_type"] = error_type
        entry["duration_ms"] = round((datetime.now() - started).total_seconds() * 1000, 1)
        logger.info(f"AUDIT: {json.dumps(entry, ensure_ascii=False)}")


# ==============================================================================
# Server
# ==============================================================================

mcp: MCPServer = MCPServer(
    name="qa-mcp",
    title="QA-MCP",
    version=__version__,
    instructions=(
        "QA-MCP standardizes manual test cases. Generate test cases from acceptance "
        "criteria, lint them against a shared quality standard, normalize Gherkin/"
        "Markdown/JSON into the canonical schema, compose suites, and convert to Xray. "
        "It also derives API tests from OpenAPI, designs boundary and pairwise test data, "
        "finds duplicate cases, covers mobile-specific risks, picks a device matrix, and "
        "analyzes JUnit and Playwright results for regressions and flaky tests. "
        "It does not drive browsers or devices; use a Playwright or Appium server for that. "
        "Pass large reports and specifications as a file path rather than as text."
    ),
    extensions=[AuditExtension()],
)


def _reporting_errors(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Let the caller read the message of an anticipated failure.

    The runtime replaces the text of everything but its own ``ToolError`` with a
    generic one, which would hide advice such as which setting is missing.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except QAError as exc:
            raise ToolError(str(exc)) from exc

    return wrapper


def tool(*, title: str, annotations: ToolAnnotations) -> Callable[[F], F]:
    """Publish a function as a tool, leaving the function itself unchanged."""

    def register(fn: F) -> F:
        mcp.add_tool(_reporting_errors(fn), title=title, annotations=annotations)
        return fn

    return register


# ==============================================================================
# Tools - test case authoring
# ==============================================================================


@tool(title="Test Case Üret", annotations=READ_ONLY)
def testcase_generate(
    feature: str,
    acceptance_criteria: list[str],
    module: str | None = None,
    risk_level: RiskLevel = "medium",
    include_negative: bool = True,
    include_boundary: bool = True,
) -> GenerateResult:
    """Feature açıklaması ve acceptance criteria'dan standart test case üretir."""
    return GenerateResult.model_validate(
        generate_testcase(
            feature=feature,
            acceptance_criteria=acceptance_criteria,
            module=module,
            risk_level=risk_level,
            include_negative=include_negative,
            include_boundary=include_boundary,
        )
    )


@tool(title="Test Case Kalite Analizi", annotations=READ_ONLY)
def testcase_lint(
    testcase: dict[str, Any],
    include_improvement_plan: bool = True,
    strict_mode: bool = False,
) -> LintResult:
    """Test case'i analiz eder, kalite skoru ve iyileştirme önerileri döner."""
    return LintResult.model_validate(
        lint_testcase(
            testcase=testcase,
            include_improvement_plan=include_improvement_plan,
            strict_mode=strict_mode,
        )
    )


@tool(title="Toplu Kalite Analizi", annotations=READ_ONLY)
def testcase_lint_batch(
    testcases: list[dict[str, Any]],
    strict_mode: bool = False,
) -> LintBatchResult:
    """Birden fazla test case'i toplu analiz eder ve toplu istatistik döner."""
    return LintBatchResult.model_validate(
        lint_batch(testcases=testcases, include_improvement_plan=False, strict_mode=strict_mode)
    )


@tool(title="Test Case Normalleştir", annotations=READ_ONLY)
def testcase_normalize(
    input_data: str | dict[str, Any],
    source_format: SourceFormat = "auto",
) -> NormalizeResult:
    """Markdown, Gherkin, JSON veya düz metni QA-MCP standardına çevirir."""
    return NormalizeResult.model_validate(
        normalize_testcase(input_data=input_data, source_format=source_format)
    )


@tool(title="OpenAPI'dan Test Üret", annotations=READ_ONLY)
def testcase_from_openapi(
    spec: Annotated[
        str | dict[str, Any],
        Field(description="QA_MCP_WORKSPACE_DIR içindeki dosya yolu veya dokümanın kendisi"),
    ],
    path_prefix: str | None = None,
    methods: list[HttpMethod] | None = None,
    tags: list[str] | None = None,
    include_negative: bool = True,
    max_testcases: int = 50,
) -> OpenApiGenerateResult:
    """OpenAPI 3.x / Swagger 2.0 dokümanından API test case'leri üretir.

    Her uç nokta için geçerli istek, eksik alan, sınır değer, geçersiz değer ve
    yetki senaryolarını çıkarır. İş kurallarını bilmez; onları siz ekleyin.
    """
    return OpenApiGenerateResult.model_validate(
        generate_from_openapi(
            spec=spec,
            workspace=get_settings().workspace_dir,
            path_prefix=path_prefix,
            methods=list(methods) if methods else None,
            tags=tags,
            include_negative=include_negative,
            max_testcases=max_testcases,
        )
    )


@tool(title="Mobil Test Üret", annotations=READ_ONLY)
def testcase_mobile(
    app_name: str,
    features: Annotated[
        list[MobileFeature] | None, Field(description="Uygulamanın kullandığı özellikler")
    ] = None,
    platforms: list[MobilePlatform] | None = None,
) -> MobileTestCasesResult:
    """Mobile özgü riskler için test case üretir: kesinti, güncelleme, izin, çevrimdışı vb."""
    return MobileTestCasesResult.model_validate(
        mobile_testcases(
            app_name=app_name,
            features=cast("list[str] | None", features),
            platforms=cast("list[str] | None", platforms),
        )
    )


@tool(title="Kopya Testleri Bul", annotations=READ_ONLY)
def testcase_find_duplicates(
    testcases: list[dict[str, Any]],
    threshold: Annotated[float, Field(gt=0, le=1)] = 0.85,
) -> DuplicatesResult:
    """Aynı şeyi test eden, neredeyse aynı test case çiftlerini bulur."""
    return DuplicatesResult.model_validate(
        find_duplicates(testcases=testcases, threshold=threshold)
    )


@tool(title="Test Case Dışa Aktar", annotations=READ_ONLY)
def testcase_export(testcases: list[dict[str, Any]], target: ExportFormat) -> ExportResult:
    """Test case'leri Gherkin, CSV, Markdown veya pytest/Playwright iskeletine çevirir.

    Kod iskeletleri çalıştırıldığında geçti sayılmaz; adımların doldurulması gerekir.
    """
    return ExportResult.model_validate(export_testcases(testcases=testcases, target=target))


# ==============================================================================
# Tools - test data design
# ==============================================================================


@tool(title="Sınır Değer Analizi", annotations=READ_ONLY)
def testdata_boundary(fields: list[FieldDefinition]) -> BoundaryResult:
    """Alan kısıtlarından sınır ve geçersiz test değerlerini hesaplar."""
    return BoundaryResult.model_validate(boundary_values([field.model_dump() for field in fields]))


@tool(title="Pairwise Kombinasyon", annotations=READ_ONLY)
def testdata_pairwise(
    parameters: Annotated[
        dict[str, list[Any]],
        Field(description='Örn. {"browser": ["Chrome", "Safari"], "os": ["macOS", "Windows"]}'),
    ],
    forbidden: Annotated[
        list[dict[str, Any]] | None,
        Field(description='İmkânsız kombinasyonlar, örn. [{"browser": "Safari", "os": "Windows"}]'),
    ] = None,
) -> PairwiseResult:
    """Her değer ikilisini en az bir kez içeren küçük bir kombinasyon kümesi hesaplar."""
    return PairwiseResult.model_validate(pairwise(parameters=parameters, forbidden=forbidden))


@tool(title="Cihaz Matrisi", annotations=READ_ONLY)
def testdata_device_matrix(
    devices: Annotated[list[DeviceUsage], Field(min_length=1, max_length=500)],
    target_coverage: Annotated[float, Field(gt=0, le=100)] = 80,
    max_devices: Annotated[int | None, Field(ge=1)] = None,
) -> DeviceMatrixResult:
    """Kullanım verisinden, test edilecek en küçük cihaz veya tarayıcı kümesini seçer.

    Her platform ve yaygın her sürüm temsil edilir, kalanı kullanım oranı belirler.
    Kullanım değerlerini uydurmayın; kullanıcının analitik verisini isteyin.
    """
    return DeviceMatrixResult.model_validate(
        device_matrix(
            devices=[d.model_dump() for d in devices],
            target_coverage=target_coverage,
            max_devices=max_devices,
        )
    )


# ==============================================================================
# Tools - test results
# ==============================================================================


@tool(title="Test Sonuçlarını Analiz Et", annotations=READ_ONLY)
def testrun_analyze(
    runs: Annotated[
        list[str],
        Field(
            description="En eskiden en yeniye, her koşum için bir öğe: QA_MCP_WORKSPACE_DIR "
            "içindeki JUnit XML veya Playwright JSON dosyası, JUnit dizini ya da rapor metni"
        ),
    ],
    max_items: int = 20,
) -> RunAnalysisResult:
    """Test sonuçlarından ortak hata nedenlerini, regresyonları ve flaky testleri bulur.

    JUnit XML üreten her araçla (pytest, Surefire, Jest, Cypress, Appium) ve
    Playwright ile çalışır. Playwright için --reporter=json tercih edin: hangi
    tarayıcıda kaldığını ve retry sonrası geçen testleri yalnızca o gösterir.
    """
    return RunAnalysisResult.model_validate(
        analyze_runs(runs=runs, workspace=get_settings().workspace_dir, max_items=max_items)
    )


# ==============================================================================
# Tools - Xray conversion
# ==============================================================================


@tool(title="Xray Formatına Dönüştür", annotations=READ_ONLY)
def testcase_to_xray(
    testcase: dict[str, Any],
    project_key: str | None = None,
    test_type: TestType | None = None,
    include_custom_fields: bool = True,
    custom_field_mappings: dict[str, str] | None = None,
) -> XrayConversionResult:
    """Standart test case'i Xray import formatına dönüştürür.

    project_key ve custom_field_mappings verilmezse yapılandırılmış tenant
    değerleri kullanılır.
    """
    settings = get_settings()
    key = project_key or settings.xray.project_key
    if not key:
        raise InvalidInputError(
            "project_key gerekli. Argüman olarak verin veya QA_MCP_XRAY_PROJECT_KEY ayarlayın."
        )

    return XrayConversionResult.model_validate(
        convert_to_xray(
            testcase=testcase,
            project_key=key,
            test_type=test_type,
            include_custom_fields=include_custom_fields,
            custom_field_mappings=custom_field_mappings or settings.xray.custom_fields or None,
        )
    )


@tool(title="Toplu Xray Dönüşümü", annotations=READ_ONLY)
def testcase_to_xray_batch(
    testcases: list[dict[str, Any]],
    project_key: str | None = None,
    test_type: TestType | None = None,
) -> XrayBatchResult:
    """Birden fazla test case'i toplu olarak Xray formatına dönüştürür."""
    settings = get_settings()
    key = project_key or settings.xray.project_key
    if not key:
        raise InvalidInputError(
            "project_key gerekli. Argüman olarak verin veya QA_MCP_XRAY_PROJECT_KEY ayarlayın."
        )

    return XrayBatchResult.model_validate(
        convert_batch_to_xray(
            testcases=testcases,
            project_key=key,
            test_type=test_type,
            custom_field_mappings=settings.xray.custom_fields or None,
        )
    )


@tool(title="Xray Alan Eşleme Şablonu", annotations=READ_ONLY)
def xray_get_mapping_template() -> XrayMappingTemplate:
    """Xray alan eşleme şablonunu döner."""
    return XrayMappingTemplate.model_validate(get_xray_field_mapping_template())


# ==============================================================================
# Tools - suites
# ==============================================================================


@tool(title="Test Suite Oluştur", annotations=READ_ONLY)
def suite_compose(
    testcases: list[dict[str, Any]],
    target: SuiteTarget,
    sprint: str | None = None,
    max_duration_minutes: int | None = None,
) -> SuiteCompositionResult:
    """Test case listesinden Smoke/Sanity/Regression/E2E/Integration/Performance suite oluşturur."""
    return SuiteCompositionResult.model_validate(
        compose_suite(
            testcases=testcases,
            target=target,
            sprint=sprint,
            max_duration_minutes=max_duration_minutes,
        )
    )


@tool(title="Kapsam Raporu", annotations=READ_ONLY)
def suite_coverage_report(
    testcases: list[dict[str, Any]],
    requirements: list[str] | None = None,
    modules: list[str] | None = None,
) -> CoverageReportResult:
    """Test case koleksiyonu için gereksinim ve modül kapsam raporu üretir."""
    return CoverageReportResult.model_validate(
        coverage_report(testcases=testcases, requirements=requirements, modules=modules)
    )


# ==============================================================================
# Tools - Jira/Xray tenant (registered only when configured)
# ==============================================================================


def _xray_client() -> Any:
    """Build a client for the configured tenant.

    Imported lazily so an offline deployment never imports httpx machinery it
    does not use.
    """
    from qa_mcp.integrations.xray import XrayClient

    return XrayClient(get_settings())


def xray_verify_connection() -> XrayConnectionStatus:
    """Jira/Xray bağlantısını ve kimlik bilgilerini doğrular.

    Token verildikten sonra çalıştırılacak ilk tool budur.
    """
    with _xray_client() as client:
        return XrayConnectionStatus.model_validate(client.verify_connection())


def xray_get_test(issue_key: str) -> XrayTestSummary:
    """Jira'dan tek bir Xray test issue'sunu getirir."""
    with _xray_client() as client:
        return XrayTestSummary.model_validate(client.get_test(issue_key))


def xray_search_tests(
    jql: str | None = None,
    project_key: str | None = None,
    max_results: int = 50,
) -> XraySearchResult:
    """Xray test issue'larını JQL ile arar; jql verilmezse projedeki testleri listeler."""
    with _xray_client() as client:
        return XraySearchResult.model_validate(
            client.search_tests(jql=jql, project_key=project_key, max_results=max_results)
        )


def xray_create_test(xray_payload: dict[str, Any]) -> XrayCreateResult:
    """Jira'da yeni bir Xray test issue'su OLUŞTURUR.

    testcase_to_xray çıktısını girdi olarak alır. Bu tool Jira'da kalıcı
    değişiklik yapar ve yalnızca QA_MCP_ENABLE_WRITE_TOOLS=true iken kayıtlıdır.
    """
    with _xray_client() as client:
        return XrayCreateResult.model_validate(client.create_test(xray_payload))


def xray_import_results(
    report: str,
    project_key: str | None = None,
    test_execution_key: str | None = None,
    test_plan_key: str | None = None,
) -> XrayImportResult:
    """JUnit XML sonuçlarını Xray'e Test Execution olarak AKTARIR.

    report, QA_MCP_WORKSPACE_DIR içindeki bir dosya yolu veya XML metnidir.
    test_execution_key verilmezse yeni bir Test Execution açılır. Xray, mevcut
    bir Test ile eşleştiremediği her sonuç için yeni bir Test OLUŞTURUR.
    """
    if report.lstrip("\ufeff \t\r\n").startswith("<"):
        content = encode_text(report)
    else:
        content = read_file(report, get_settings().workspace_dir)
    with _xray_client() as client:
        return XrayImportResult.model_validate(
            client.import_results(
                content,
                project_key=project_key,
                test_execution_key=test_execution_key,
                test_plan_key=test_plan_key,
            )
        )


# ==============================================================================
# Tools - SonarQube (registered only when configured)
# ==============================================================================


def _sonar_client() -> Any:
    """Build a client for the configured instance, imported lazily as above."""
    from qa_mcp.integrations.sonar import SonarClient

    return SonarClient(get_settings())


def sonar_verify_connection() -> SonarConnectionStatus:
    """SonarQube bağlantısını, token'ı ve varsayılan projeye erişimi doğrular."""
    with _sonar_client() as client:
        return SonarConnectionStatus.model_validate(client.verify_connection())


def sonar_quality_gate(
    project_key: str | None = None,
    branch: str | None = None,
    pull_request: str | None = None,
) -> SonarQualityGateResult:
    """Projenin quality gate durumunu ve başarısız koşulları döner.

    branch ve pull_request birlikte verilemez.
    """
    with _sonar_client() as client:
        return SonarQualityGateResult.model_validate(
            client.quality_gate(project_key=project_key, branch=branch, pull_request=pull_request)
        )


def sonar_search_issues(
    project_key: str | None = None,
    severities: list[SonarSeverity] | None = None,
    software_qualities: list[SonarSoftwareQuality] | None = None,
    branch: str | None = None,
    pull_request: str | None = None,
    max_results: int = 50,
) -> SonarIssueSearchResult:
    """Projedeki açık SonarQube bulgularını listeler.

    Security Hotspot'lar dahil değildir; SonarQube onları ayrı tutar.
    """
    with _sonar_client() as client:
        return SonarIssueSearchResult.model_validate(
            client.search_issues(
                project_key=project_key,
                severities=severities,
                software_qualities=software_qualities,
                branch=branch,
                pull_request=pull_request,
                max_results=max_results,
            )
        )


def sonar_coverage_gaps(
    project_key: str | None = None,
    branch: str | None = None,
    max_results: int = 20,
) -> SonarCoverageGapsResult:
    """Testlerin kapsamadığı satırı en çok olan dosyaları döner.

    Hangi modül için test case yazılacağına karar verirken kullanın.
    """
    with _sonar_client() as client:
        return SonarCoverageGapsResult.model_validate(
            client.coverage_gaps(project_key=project_key, branch=branch, max_results=max_results)
        )


# ==============================================================================
# Tools - BrowserStack (registered only when configured)
# ==============================================================================


def _browserstack_client() -> Any:
    """Build a client for the configured account, imported lazily as above."""
    from qa_mcp.integrations.browserstack import BrowserStackClient

    return BrowserStackClient(get_settings())


def browserstack_list_builds(
    product: BrowserStackProduct = "automate",
    max_results: int = 10,
) -> BrowserStackBuildsResult:
    """Son BrowserStack build'lerini listeler. Mobil uygulama testleri için app_automate."""
    with _browserstack_client() as client:
        return BrowserStackBuildsResult.model_validate(
            client.list_builds(product=product, max_results=max_results)
        )


def browserstack_analyze_build(
    build_id: str,
    product: BrowserStackProduct = "automate",
    max_items: int = 20,
) -> BrowserStackBuildAnalysis:
    """Build'deki hataların tüm cihazlarda mı, yalnızca bazılarında mı olduğunu gösterir."""
    with _browserstack_client() as client:
        return BrowserStackBuildAnalysis.model_validate(
            client.analyze_build(build_id=build_id, product=product, max_items=max_items)
        )


# ==============================================================================
# Conditional registration
# ==============================================================================


def register_optional_tools(settings: Settings | None = None) -> list[str]:
    """Register the tools whose availability depends on configuration.

    Returns the names registered, so startup can report exactly what a given
    deployment exposes.
    """
    settings = settings or get_settings()
    registered: list[str] = []
    existing = {tool.name for tool in mcp._tool_manager.list_tools()}

    def _add(fn: Callable[..., Any], name: str, title: str, annotations: ToolAnnotations) -> None:
        """Register a tool unless it is already there.

        A host may build the server more than once, and `main()` runs this
        after `--check-config` has already done so; re-registering a tool would
        either warn or replace it.
        """
        if name in existing:
            return
        mcp.add_tool(_reporting_errors(fn), name=name, title=title, annotations=annotations)
        existing.add(name)
        registered.append(name)

    if settings.xray.is_configured:
        for fn, title in (
            (xray_verify_connection, "Xray Bağlantısını Doğrula"),
            (xray_get_test, "Xray Testini Getir"),
            (xray_search_tests, "Xray Testlerini Ara"),
        ):
            _add(fn, fn.__name__, title, REMOTE_READ)

        if settings.enable_write_tools:
            _add(xray_create_test, "xray_create_test", "Xray Testi Oluştur", REMOTE_WRITE)
            _add(xray_import_results, "xray_import_results", "Xray'e Sonuç Aktar", REMOTE_WRITE)

    if settings.sonar.is_configured:
        sonar_tools: tuple[tuple[Callable[..., Any], str], ...] = (
            (sonar_verify_connection, "SonarQube Bağlantısını Doğrula"),
            (sonar_quality_gate, "Quality Gate Durumu"),
            (sonar_search_issues, "SonarQube Bulgularını Ara"),
            (sonar_coverage_gaps, "Kapsam Boşlukları"),
        )
        for sonar_tool, title in sonar_tools:
            _add(sonar_tool, sonar_tool.__name__, title, REMOTE_READ)

    if settings.browserstack.is_configured:
        _add(browserstack_list_builds, "browserstack_list_builds", "Build Listesi", REMOTE_READ)
        _add(browserstack_analyze_build, "browserstack_analyze_build", "Build Analizi", REMOTE_READ)

    if settings.legacy_tool_aliases:
        analysis_tools: dict[str, Callable[..., Any]] = {
            "testcase_generate": testcase_generate,
            "testcase_lint": testcase_lint,
            "testcase_lint_batch": testcase_lint_batch,
            "testcase_normalize": testcase_normalize,
            "testcase_to_xray": testcase_to_xray,
            "testcase_to_xray_batch": testcase_to_xray_batch,
            "suite_compose": suite_compose,
            "suite_coverage_report": suite_coverage_report,
            "xray_get_mapping_template": xray_get_mapping_template,
        }
        for alias, canonical in TOOL_NAME_ALIASES.items():
            _add(
                analysis_tools[canonical],
                alias,
                f"{canonical} (deprecated alias)",
                READ_ONLY,
            )

    return registered


# ==============================================================================
# Resources
# ==============================================================================


def _as_json(payload: Any) -> str:
    """Serialize a resource, keeping non-ASCII text readable."""
    return json.dumps(payload, ensure_ascii=False, indent=2)


@mcp.resource(
    "qa://standards/testcase/v1",
    name="Test Case Standard v1",
    title="Test Case Standardı",
    description="Kurumsal test case yazım standardı",
    mime_type="application/json",
)
def standard_resource() -> str:
    return _as_json(get_testcase_standard())


@mcp.resource(
    "qa://checklists/lint-rules/v1",
    name="Lint Rules v1",
    title="Lint Kuralları",
    description="Test case kalite kontrol kuralları ve puanlama",
    mime_type="application/json",
)
def lint_rules_resource() -> str:
    return _as_json(get_lint_rules())


@mcp.resource(
    "qa://mappings/xray/v1",
    name="Xray Field Mapping v1",
    title="Xray Alan Eşlemesi",
    description="QA-MCP to Xray alan eşlemeleri",
    mime_type="application/json",
)
def xray_mapping_resource() -> str:
    return _as_json(get_xray_mapping())


@mcp.resource(
    "qa://examples/{quality}",
    name="Test Case Examples",
    title="Test Case Örnekleri",
    description="Kalite seviyesine göre örnek test case'ler (good, bad)",
    mime_type="application/json",
)
def examples_resource(quality: str) -> str:
    """Serve the good or bad example collection.

    In mcp 1.x these were two fixed resources plus a hand-written template and
    a URI dispatch table; the runtime now matches the pattern.
    """
    if quality == "good":
        return _as_json(get_good_examples())
    if quality == "bad":
        return _as_json(get_bad_examples())
    raise ValueError(f"Bilinmeyen örnek türü: {quality!r}. Geçerli: {', '.join(EXAMPLE_QUALITIES)}")


# ==============================================================================
# Prompts
# ==============================================================================


def _parse_list_argument(value: str | list[str] | None) -> list[str] | None:
    """Coerce a prompt argument that should be a list.

    The MCP wire format carries prompt arguments as strings, and mcp 2.x does
    not parse them: a ``list[str]`` parameter raises on the JSON string a client
    actually sends. So the parameters stay ``str`` and are decoded here, falling
    back to a single-item list for a plain string.
    """
    if value is None or isinstance(value, list):
        return value
    text = value.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return [text]
    if isinstance(parsed, list):
        return [str(item) for item in parsed]
    return [str(parsed)]


def _parse_object_list_argument(value: str | list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Coerce a prompt argument that should be a list of test cases."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return []
    return parsed if isinstance(parsed, list) else []


@mcp.prompt(name="create-manual-test", title="Manuel Test Oluştur")
def create_manual_test(feature: str | None = None, acceptance_criteria: str | None = None) -> str:
    """Feature ve kabul kriterlerinden standart manuel test case üretme şablonu."""
    return cast(PromptFactory, PROMPT_REGISTRY["create-manual-test"])(
        feature=feature,
        acceptance_criteria=_parse_list_argument(acceptance_criteria),
    )["prompt"]


@mcp.prompt(name="select-smoke-tests", title="Smoke Test Seç")
def select_smoke_tests(testcases: str | None = None, max_duration: str | None = None) -> str:
    """Test case listesinden smoke suite seçme şablonu."""
    kwargs: dict[str, Any] = {"testcases": _parse_object_list_argument(testcases)}
    if max_duration:
        try:
            kwargs["max_duration"] = int(max_duration)
        except ValueError:
            pass
    return cast(PromptFactory, PROMPT_REGISTRY["select-smoke-tests"])(**kwargs)["prompt"]


@mcp.prompt(name="generate-negative-scenarios", title="Negatif Senaryo Üret")
def generate_negative_scenarios(
    feature: str | None = None, positive_testcases: str | None = None
) -> str:
    """Mevcut pozitif test case'lerden negatif senaryo üretme şablonu."""
    return cast(PromptFactory, PROMPT_REGISTRY["generate-negative-scenarios"])(
        feature=feature,
        positive_testcases=_parse_object_list_argument(positive_testcases),
    )["prompt"]


@mcp.prompt(name="review-test-coverage", title="Kapsamı İncele")
def review_test_coverage(testcases: str | None = None, requirements: str | None = None) -> str:
    """Test kapsamını gereksinimlere karşı inceleme şablonu."""
    return cast(PromptFactory, PROMPT_REGISTRY["review-test-coverage"])(
        testcases=_parse_object_list_argument(testcases),
        requirements=_parse_list_argument(requirements),
    )["prompt"]


@mcp.prompt(name="triage-test-failures", title="Test Hatalarını Sınıflandır")
def triage_test_failures(runs: str | None = None) -> str:
    """Kalan testleri regresyon, flaky ve ortam sorunu olarak ayırma şablonu."""
    return cast(PromptFactory, PROMPT_REGISTRY["triage-test-failures"])(
        runs=_parse_list_argument(runs)
    )["prompt"]


@mcp.prompt(name="design-api-tests", title="API Testi Tasarla")
def design_api_tests(spec: str | None = None) -> str:
    """OpenAPI dokümanından iş kurallarını da kapsayan API testi tasarlama şablonu."""
    return cast(PromptFactory, PROMPT_REGISTRY["design-api-tests"])(spec=spec)["prompt"]


# ==============================================================================
# Completion
# ==============================================================================


@mcp.completion()
async def complete_argument(
    ref: PromptReference | ResourceTemplateReference,
    argument: CompletionArgument,
    context: CompletionContext | None = None,
) -> Completion | None:
    """Complete resource-template and prompt arguments."""
    prefix = (argument.value or "").lower()

    if isinstance(ref, ResourceTemplateReference) and argument.name == "quality":
        values = [q for q in EXAMPLE_QUALITIES if q.startswith(prefix)]
        return Completion(values=values, total=len(values), hasMore=False)

    if isinstance(ref, PromptReference):
        values = [
            v for v in PROMPT_ARGUMENT_SUGGESTIONS.get(argument.name, []) if v.startswith(prefix)
        ]
        if values:
            return Completion(values=values, total=len(values), hasMore=False)

    return None


# ==============================================================================
# Entry point
# ==============================================================================


def configure_logging(settings: Settings) -> None:
    """Send logs to stderr; stdout carries the MCP protocol."""
    logging.basicConfig(
        level=getattr(logging, settings.log_level),
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        # Building MCPServer already installed a root handler, which would make
        # this call a no-op and QA_MCP_LOG_LEVEL ineffective.
        force=True,
    )
    # httpx logs full URLs at INFO, which would put argument values in the log.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # The SDK logs tool error messages at INFO, and those can quote an argument.
    # Crashes are logged at ERROR and still appear.
    logging.getLogger("mcp.server.mcpserver.server").setLevel(logging.WARNING)


def main() -> None:
    """Main entry point for the QA-MCP server."""
    parser = argparse.ArgumentParser(
        prog="qa-mcp",
        description="QA-MCP server (Model Context Protocol) for test case generation and QA tooling.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Validate the configuration, report what would be exposed, and exit.",
    )
    args = parser.parse_args()

    try:
        # The process entry point defines the configuration, so read the
        # environment now rather than trusting whatever an earlier import may
        # already have cached.
        settings = reload_settings()
    except Exception as exc:  # configuration errors must be readable, not a traceback
        parser.exit(2, f"Yapılandırma hatası:\n{exc}\n")

    configure_logging(settings)

    if args.check_config:
        optional = register_optional_tools(settings)
        report = {
            "version": __version__,
            "configuration": settings.describe(),
            "optional_tools": optional,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    logger.info(f"Starting QA-MCP Server v{__version__}")
    logger.info(f"Configuration: {json.dumps(settings.describe(), ensure_ascii=False)}")
    optional = register_optional_tools(settings)
    if optional:
        logger.info(f"Optional tools registered: {', '.join(optional)}")

    asyncio.run(mcp.run_stdio_async())


if __name__ == "__main__":
    main()
