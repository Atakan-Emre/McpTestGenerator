"""
SonarQube client.

The opt-in path for an organisation that wants its code-quality results next to
its test cases. Nothing here runs unless ``QA_MCP_SONAR_ENABLED`` is set and the
credentials validate at startup.

This is deliberately not a general SonarQube client; SonarSource publishes an
MCP server of its own for that. It answers the three questions a QA engineer
asks before writing or selecting tests: did the gate pass, what is broken, and
which files are not covered.

Every request is a GET. As in the Xray client, credentials never appear in
output: errors quote the status, method and path, never the token.
"""

from __future__ import annotations

from types import TracebackType
from typing import Any

import httpx

from qa_mcp.config import Settings, get_settings
from qa_mcp.core.errors import QAError
from qa_mcp.integrations.transport import build_transport

# SonarQube rejects a larger page with a 400.
MAX_PAGE_SIZE = 500

COVERAGE_METRICS = ("coverage", "lines_to_cover", "uncovered_lines", "uncovered_conditions")

_STATUS_HINTS = {
    401: "Kimlik doğrulama başarısız. QA_MCP_SONAR_TOKEN değerini kontrol edin; token'ın "
    "süresi dolmuş olabilir.",
    403: "Kimlik doğrulandı ancak yetki yok. Token sahibinin projede 'Browse' izni olduğundan "
    "emin olun; analiz token'ı değil, kullanıcı token'ı kullanın.",
    404: "Kaynak bulunamadı. Proje anahtarını, branch/pull request adını ve "
    "QA_MCP_SONAR_BASE_URL değerini kontrol edin.",
    429: "SonarQube hız sınırı uygulandı. Daha sonra tekrar deneyin.",
}


class SonarError(QAError, RuntimeError):
    """A SonarQube request failed. Carries no credential."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        path: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.path = path


class SonarClient:
    """Thin, synchronous, read-only SonarQube Web API client."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """Build a client for the configured instance.

        Args:
            settings: Runtime configuration; the process settings if omitted.
            transport: Injected transport, used by the tests.
        """
        self.settings = settings or get_settings()
        sonar = self.settings.sonar

        if not (sonar.is_configured and sonar.token):
            raise SonarError(
                "SonarQube yapılandırılmamış. QA_MCP_SONAR_ENABLED=true ile birlikte "
                "QA_MCP_SONAR_BASE_URL ve QA_MCP_SONAR_TOKEN değerlerini ayarlayın."
            )

        self._client = httpx.Client(
            base_url=f"{sonar.base_url}/api",
            headers={
                "Authorization": f"Bearer {sonar.token.get_secret_value()}",
                "Accept": "application/json",
            },
            timeout=sonar.timeout_seconds,
            verify=sonar.verify_tls,
            transport=transport
            or build_transport(
                str(sonar.base_url), retries=sonar.max_retries, verify=sonar.verify_tls
            ),
        )

    # -- lifecycle ---------------------------------------------------------

    def __enter__(self) -> SonarClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # -- internals ---------------------------------------------------------

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Issue a GET and turn any failure into an actionable SonarError."""
        # httpx sends None as an empty value, which SonarQube reads as a filter.
        query = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            response = self._client.get(path, params=query)
        except httpx.TimeoutException as exc:
            raise SonarError(
                f"SonarQube isteği {self.settings.sonar.timeout_seconds}s içinde yanıt vermedi. "
                "QA_MCP_SONAR_TIMEOUT_SECONDS değerini artırmayı deneyin.",
                path=path,
            ) from exc
        except httpx.HTTPError as exc:
            raise SonarError(f"SonarQube'a bağlanılamadı: {exc}", path=path) from exc

        try:
            payload = response.json()
        except ValueError:
            payload = None

        if not response.is_success:
            detail = _error_messages(payload)
            hint = _STATUS_HINTS.get(response.status_code, "")
            raise SonarError(
                " ".join(
                    part
                    for part in (
                        f"SonarQube GET {path} -> HTTP {response.status_code}.",
                        detail,
                        hint,
                    )
                    if part
                ),
                status_code=response.status_code,
                path=path,
            )

        if not isinstance(payload, dict):
            raise SonarError(
                "SonarQube JSON olmayan bir yanıt döndü. QA_MCP_SONAR_BASE_URL bir SonarQube "
                "örneğini gösteriyor mu kontrol edin.",
                status_code=response.status_code,
                path=path,
            )
        return payload

    def _project(self, project_key: str | None) -> str:
        key = project_key or self.settings.sonar.project_key
        if not key:
            raise SonarError(
                "project_key gerekli. Argüman olarak verin veya QA_MCP_SONAR_PROJECT_KEY ayarlayın."
            )
        return key

    @staticmethod
    def _scope(branch: str | None, pull_request: str | None) -> dict[str, str | None]:
        if branch and pull_request:
            raise SonarError("branch ve pull_request birlikte kullanılamaz; birini seçin.")
        return {"branch": branch, "pullRequest": pull_request}

    # -- operations --------------------------------------------------------

    def verify_connection(self) -> dict[str, Any]:
        """Confirm the token works and, if one is configured, reaches the project."""
        sonar = self.settings.sonar

        # Answers 200 with valid=false for a rejected token, so the status code
        # alone proves nothing.
        if self._get("/authentication/validate").get("valid") is not True:
            raise SonarError(
                f"SonarQube token'ı reddetti. {_STATUS_HINTS[401]}", path="/authentication/validate"
            )

        result: dict[str, Any] = {
            "connected": True,
            "base_url": sonar.base_url,
            "deployment": sonar.deployment,
            "project_key": sonar.project_key,
        }
        if sonar.project_key:
            # An instance that allows anonymous access can call any request
            # valid, so reading the project is the check that counts.
            try:
                self._get("/qualitygates/project_status", {"projectKey": sonar.project_key})
                result["project_accessible"] = True
            except SonarError as exc:
                result["project_accessible"] = False
                result["detail"] = str(exc)
        return result

    def quality_gate(
        self,
        project_key: str | None = None,
        branch: str | None = None,
        pull_request: str | None = None,
    ) -> dict[str, Any]:
        """Quality gate status, with the conditions that failed called out."""
        key = self._project(project_key)
        payload = self._get(
            "/qualitygates/project_status",
            {"projectKey": key, **self._scope(branch, pull_request)},
        )
        gate = payload.get("projectStatus") or {}
        conditions = [
            {
                "metric": condition.get("metricKey"),
                "status": condition.get("status"),
                "comparator": condition.get("comparator"),
                "threshold": condition.get("errorThreshold"),
                "actual": condition.get("actualValue"),
            }
            for condition in gate.get("conditions") or []
        ]
        status = gate.get("status") or "NONE"
        return {
            "project_key": key,
            "status": status,
            # NONE means no gate was evaluated, which is not a pass.
            "passed": status == "OK",
            "failed_conditions": [c for c in conditions if c["status"] == "ERROR"],
            "conditions": conditions,
        }

    def search_issues(
        self,
        project_key: str | None = None,
        severities: list[str] | None = None,
        software_qualities: list[str] | None = None,
        branch: str | None = None,
        pull_request: str | None = None,
        max_results: int = 50,
    ) -> dict[str, Any]:
        """Open issues of a project."""
        key = self._project(project_key)
        # Renamed on the server in 10.2; SonarQube Cloud keeps the old name.
        filter_name = "componentKeys" if self.settings.sonar.is_cloud else "components"
        payload = self._get(
            "/issues/search",
            {
                filter_name: key,
                "resolved": "false",
                "impactSeverities": ",".join(severities) if severities else None,
                "impactSoftwareQualities": ",".join(software_qualities)
                if software_qualities
                else None,
                "ps": _page_size(max_results),
                **self._scope(branch, pull_request),
            },
        )
        issues = payload.get("issues") or []

        # SonarQube ignores parameters it does not know, so a version that
        # spells the filter differently answers with every project's issues.
        if any(issue.get("project", key) != key for issue in issues):
            raise SonarError(
                f"SonarQube '{filter_name}' filtresini uygulamadı ve başka projelerin "
                "kayıtlarını döndü. QA_MCP_SONAR_DEPLOYMENT değerini kontrol edin; "
                "SonarQube Server 10.2 veya üzeri gerekir.",
                path="/issues/search",
            )

        total = (payload.get("paging") or {}).get("total", payload.get("total", len(issues)))
        return {
            "project_key": key,
            "total": total,
            "returned": len(issues),
            "issues": [_summarize_issue(issue) for issue in issues],
        }

    def coverage_gaps(
        self,
        project_key: str | None = None,
        branch: str | None = None,
        max_results: int = 20,
    ) -> dict[str, Any]:
        """Files with the most uncovered lines, worst first."""
        key = self._project(project_key)
        payload = self._get(
            "/measures/component_tree",
            {
                "component": key,
                "branch": branch,
                "metricKeys": ",".join(COVERAGE_METRICS),
                # FIL is source files only; test files are UTS.
                "qualifiers": "FIL",
                "s": "metric",
                "metricSort": "uncovered_lines",
                "metricSortFilter": "withMeasuresOnly",
                "asc": "false",
                "ps": _page_size(max_results),
            },
        )
        overall = _measures(payload.get("baseComponent") or {})
        files = [
            {"path": component.get("path") or component.get("key"), **_measures(component)}
            for component in payload.get("components") or []
        ]
        reported = bool(files) or overall["coverage"] is not None
        return {
            "project_key": key,
            "coverage_reported": reported,
            "overall_coverage": overall["coverage"],
            "files": [f for f in files if f["uncovered_lines"] or f["uncovered_conditions"]],
            # An empty list would otherwise read as "everything is covered".
            "detail": None
            if reported
            else "Bu proje için kapsam verisi yok; analiz bir kapsam raporu içe aktarmamış.",
        }


def _page_size(requested: int) -> int:
    return max(1, min(requested, MAX_PAGE_SIZE))


def _error_messages(payload: Any) -> str:
    """SonarQube explains failures as ``{"errors": [{"msg": ...}]}``."""
    if not isinstance(payload, dict):
        return ""
    errors = payload.get("errors") or []
    return "; ".join(str(e["msg"]) for e in errors if isinstance(e, dict) and e.get("msg"))[:300]


def _summarize_issue(issue: dict[str, Any]) -> dict[str, Any]:
    """Keep what a tester acts on.

    ``author`` is left out on purpose: it is the committer's email address.
    """
    component = str(issue.get("component") or "")
    return {
        "key": issue.get("key"),
        "rule": issue.get("rule"),
        "message": issue.get("message"),
        "file": component.partition(":")[2] or component or None,
        "line": issue.get("line"),
        "status": issue.get("issueStatus") or issue.get("status"),
        "impacts": [
            {
                "software_quality": impact.get("softwareQuality"),
                "severity": impact.get("severity"),
            }
            for impact in issue.get("impacts") or []
        ],
    }


def _measures(component: dict[str, Any]) -> dict[str, Any]:
    """Flatten a component's measures; SonarQube sends every value as text."""
    values = {m.get("metric"): m.get("value") for m in component.get("measures") or []}
    coverage = values.get("coverage")
    return {
        "coverage": float(coverage) if coverage is not None else None,
        **{name: int(float(values.get(name) or 0)) for name in COVERAGE_METRICS[1:]},
    }
