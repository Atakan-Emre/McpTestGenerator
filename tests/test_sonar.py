"""Tests for the SonarQube integration.

Responses follow the shapes of SonarQube's Web API; no test reaches a network.
"""

import contextlib
import json

import httpx
import pytest

from qa_mcp import server
from qa_mcp.config import Settings, SonarSettings
from qa_mcp.integrations.sonar import SonarClient, SonarError

INSTANCE = {
    "QA_MCP_SONAR_ENABLED": "true",
    "QA_MCP_SONAR_BASE_URL": "https://sonar.acme.com/",
    "QA_MCP_SONAR_TOKEN": "SECRET-SONAR-TOKEN",
    "QA_MCP_SONAR_PROJECT_KEY": "shop",
}
SONAR_TOOLS = {
    "sonar_verify_connection",
    "sonar_quality_gate",
    "sonar_search_issues",
    "sonar_coverage_gaps",
}

GATE = {
    "projectStatus": {
        "status": "ERROR",
        "conditions": [
            {
                "status": "ERROR",
                "metricKey": "new_coverage",
                "comparator": "LT",
                "errorThreshold": "80",
                "actualValue": "41.2",
            },
            {
                "status": "OK",
                "metricKey": "new_violations",
                "comparator": "GT",
                "errorThreshold": "0",
                "actualValue": "0",
            },
        ],
    }
}
ISSUE = {
    "key": "AX1",
    "rule": "python:S2077",
    "component": "shop:src/cart.py",
    "project": "shop",
    "line": 12,
    "message": "Make sure this query is safe.",
    "author": "dev@acme.com",
    "status": "OPEN",
    "issueStatus": "OPEN",
    "impacts": [{"softwareQuality": "SECURITY", "severity": "HIGH"}],
}


def _measured(path, coverage, uncovered, conditions=0):
    return {
        "key": f"shop:{path}",
        "path": path,
        "measures": [
            {"metric": "coverage", "value": str(coverage)},
            {"metric": "lines_to_cover", "value": "100"},
            {"metric": "uncovered_lines", "value": str(uncovered)},
            {"metric": "uncovered_conditions", "value": str(conditions)},
        ],
    }


@pytest.fixture
def sonar_env(monkeypatch):
    for key, value in INSTANCE.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def serve(sonar_env):
    """Build a client answering every request with one response; records requests."""

    def _serve(payload, status=200):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(status, json=payload)

        client = SonarClient(Settings(), transport=httpx.MockTransport(handler))
        return client, seen

    return _serve


class TestConfiguration:
    def test_off_by_default(self):
        assert Settings().sonar.is_configured is False

    @pytest.mark.parametrize("missing", ["QA_MCP_SONAR_BASE_URL", "QA_MCP_SONAR_TOKEN"])
    def test_incomplete_configuration_is_rejected(self, sonar_env, monkeypatch, missing):
        monkeypatch.delenv(missing)
        with pytest.raises(ValueError, match=missing):
            SonarSettings()

    def test_the_token_is_redacted(self, sonar_env):
        settings = Settings()
        assert settings.describe()["sonar"]["credentials"] == "set"
        assert "SECRET-SONAR-TOKEN" not in json.dumps(settings.describe())
        assert "SECRET-SONAR-TOKEN" not in repr(settings)

    def test_an_unconfigured_client_refuses_to_build(self):
        with pytest.raises(SonarError, match="QA_MCP_SONAR_ENABLED"):
            SonarClient(Settings())

    def test_sonar_alone_does_not_permit_writes(self, sonar_env, monkeypatch):
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")
        with pytest.raises(ValueError, match="Xray"):
            Settings()


class TestRegistration:
    def test_no_sonar_tools_without_an_instance(self):
        assert not SONAR_TOOLS & set(server.register_optional_tools(Settings()))

    async def test_tools_appear_read_only_with_an_instance(self, sonar_env):
        assert set(server.register_optional_tools(Settings())) == SONAR_TOOLS

        tools = {tool.name: tool for tool in await server.mcp.list_tools()}
        for name in SONAR_TOOLS:
            assert tools[name].annotations.read_only_hint is True
            assert tools[name].annotations.open_world_hint is True
            assert tools[name].output_schema


class TestRequests:
    def test_url_and_bearer_token(self, serve):
        client, seen = serve(GATE)
        client.quality_gate()

        assert str(seen[0].url) == (
            "https://sonar.acme.com/api/qualitygates/project_status?projectKey=shop"
        )
        assert seen[0].headers["Authorization"] == "Bearer SECRET-SONAR-TOKEN"

    def test_errors_explain_without_leaking(self, serve):
        client, _ = serve({"errors": [{"msg": "Project 'shop' not found"}]}, status=404)
        with pytest.raises(SonarError) as caught:
            client.quality_gate()

        assert "Project 'shop' not found" in str(caught.value)
        assert caught.value.status_code == 404
        assert "SECRET-SONAR-TOKEN" not in str(caught.value)

    def test_a_redirect_does_not_forward_the_token(self, sonar_env):
        seen = []

        def handler(request):
            seen.append(request.url.host)
            return httpx.Response(302, headers={"Location": "https://evil.example/"})

        client = SonarClient(Settings(), transport=httpx.MockTransport(handler))
        with pytest.raises(SonarError, match="302"):
            client.quality_gate()
        assert seen == ["sonar.acme.com"]

    def test_a_non_sonar_host_is_reported(self, sonar_env):
        transport = httpx.MockTransport(lambda _: httpx.Response(200, text="<html>login</html>"))
        with pytest.raises(SonarError, match="QA_MCP_SONAR_BASE_URL"):
            SonarClient(Settings(), transport=transport).quality_gate()

    def test_a_project_is_required(self, serve, monkeypatch):
        monkeypatch.delenv("QA_MCP_SONAR_PROJECT_KEY")
        client, seen = serve(GATE)
        with pytest.raises(SonarError, match="QA_MCP_SONAR_PROJECT_KEY"):
            client.quality_gate()
        assert not seen


class TestVerifyConnection:
    def test_a_rejected_token_is_not_a_connection(self, serve):
        """SonarQube answers 200 with valid=false."""
        client, _ = serve({"valid": False})
        with pytest.raises(SonarError, match="QA_MCP_SONAR_TOKEN"):
            client.verify_connection()

    @pytest.mark.parametrize(("status", "accessible"), [(200, True), (403, False)])
    def test_it_reports_project_access(self, sonar_env, status, accessible):
        def handler(request):
            if request.url.path.endswith("/validate"):
                return httpx.Response(200, json={"valid": True})
            return httpx.Response(status, json=GATE)

        client = SonarClient(Settings(), transport=httpx.MockTransport(handler))
        result = client.verify_connection()
        assert result["connected"] is True
        assert result["project_accessible"] is accessible


class TestQualityGate:
    def test_failed_conditions_are_called_out(self, serve):
        result = serve(GATE)[0].quality_gate()
        assert result["passed"] is False
        assert [c["metric"] for c in result["failed_conditions"]] == ["new_coverage"]
        assert len(result["conditions"]) == 2

    def test_no_gate_is_not_a_pass(self, serve):
        result = serve({"projectStatus": {"status": "NONE"}})[0].quality_gate()
        assert result["passed"] is False

    def test_branch_and_pull_request_are_exclusive(self, serve):
        client, seen = serve(GATE)
        with pytest.raises(SonarError, match="pull_request"):
            client.quality_gate(branch="main", pull_request="7")
        assert not seen


class TestSearchIssues:
    @pytest.mark.parametrize(
        ("deployment", "parameter"), [("server", "components"), ("cloud", "componentKeys")]
    )
    def test_filters(self, serve, monkeypatch, deployment, parameter):
        monkeypatch.setenv("QA_MCP_SONAR_DEPLOYMENT", deployment)
        client, seen = serve({"paging": {"total": 9}, "issues": [ISSUE]})
        result = client.search_issues(severities=["BLOCKER", "HIGH"], max_results=9999)

        assert dict(seen[0].url.params) == {
            parameter: "shop",
            "resolved": "false",
            "impactSeverities": "BLOCKER,HIGH",
            "ps": "500",
        }
        assert (result["total"], result["returned"]) == (9, 1)

    def test_the_committer_email_is_dropped(self, serve):
        result = serve({"total": 1, "issues": [ISSUE]})[0].search_issues()
        assert result["issues"][0]["file"] == "src/cart.py"
        assert "dev@acme.com" not in json.dumps(result)

    def test_another_projects_issues_are_never_returned(self, serve):
        """An unknown filter name is ignored by SonarQube, not rejected."""
        client, _ = serve({"total": 1, "issues": [{**ISSUE, "project": "payroll"}]})
        with pytest.raises(SonarError, match="QA_MCP_SONAR_DEPLOYMENT"):
            client.search_issues()


class TestCoverageGaps:
    def test_fully_covered_files_are_left_out(self, serve):
        client, seen = serve(
            {
                "baseComponent": _measured("", 71.5, 40),
                "components": [
                    _measured("src/cart.py", 60.0, 40, 3),
                    _measured("src/a.py", 100, 0),
                ],
            }
        )
        result = client.coverage_gaps()

        assert result["overall_coverage"] == 71.5
        assert [f["path"] for f in result["files"]] == ["src/cart.py"]
        assert result["files"][0]["uncovered_conditions"] == 3
        assert seen[0].url.params["metricSort"] == "uncovered_lines"
        assert seen[0].url.params["asc"] == "false"

    def test_missing_coverage_is_not_reported_as_full_coverage(self, serve):
        result = serve({"baseComponent": {"measures": []}, "components": []})[0].coverage_gaps()
        assert result["coverage_reported"] is False
        assert result["detail"]


class TestToolWrappers:
    def test_every_wrapper_returns_its_typed_result(self, sonar_env, monkeypatch):
        answers = {
            "/api/authentication/validate": {"valid": True},
            "/api/qualitygates/project_status": GATE,
            "/api/issues/search": {"total": 1, "issues": [ISSUE]},
            "/api/measures/component_tree": {"components": [_measured("src/cart.py", 60, 40)]},
        }

        @contextlib.contextmanager
        def _client():
            transport = httpx.MockTransport(
                lambda request: httpx.Response(200, json=answers[request.url.path])
            )
            with SonarClient(Settings(), transport=transport) as client:
                yield client

        monkeypatch.setattr(server, "_sonar_client", _client)

        assert server.sonar_verify_connection().project_accessible is True
        assert server.sonar_quality_gate().failed_conditions[0].actual == "41.2"
        assert server.sonar_search_issues().issues[0].impacts[0].severity == "HIGH"
        assert server.sonar_coverage_gaps().files[0].uncovered_lines == 40
