"""Tests for the enterprise configuration path.

An organisation hands QA-MCP its own tokens and thresholds; these assert that
doing so changes what the server exposes and how it behaves, that a wrong
configuration fails at startup rather than at first use, and that credentials
never reach a log or a tool result.
"""

import base64
import json
import logging

import httpx
import pytest

from qa_mcp.config import LintSettings, Settings, XraySettings
from qa_mcp.integrations.xray import XrayClient, XrayError

TENANT = {
    "QA_MCP_XRAY_ENABLED": "true",
    "QA_MCP_XRAY_BASE_URL": "https://acme.atlassian.net/",
    "QA_MCP_XRAY_AUTH_MODE": "basic",
    "QA_MCP_XRAY_EMAIL": "qa@acme.com",
    "QA_MCP_XRAY_API_TOKEN": "SECRET-TOKEN-VALUE",
    "QA_MCP_XRAY_PROJECT_KEY": "QA",
}


@pytest.fixture(autouse=True)
def fresh_token_cache():
    """The Xray Cloud token cache is process-wide; do not inherit it."""
    from qa_mcp.integrations.xray import reset_token_cache

    reset_token_cache()
    yield
    reset_token_cache()


@pytest.fixture
def tenant_env(monkeypatch):
    """A fully configured tenant."""
    for key, value in TENANT.items():
        monkeypatch.setenv(key, value)
    return TENANT


def _mock_transport(handler):
    return httpx.MockTransport(handler)


def _ok_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/myself"):
        return httpx.Response(
            200,
            json={
                "displayName": "QA Bot",
                "emailAddress": "qa@acme.com",
                "accountId": "abc",
                "active": True,
            },
        )
    if request.url.path.endswith("/rest/api/3/search/jql"):
        return httpx.Response(
            200,
            json={
                "isLast": True,
                "issues": [
                    {
                        "key": "QA-1",
                        "id": "1",
                        "fields": {
                            "summary": "Login",
                            "status": {"name": "To Do"},
                            "issuetype": {"name": "Test"},
                            "labels": ["smoke"],
                            "components": [{"name": "auth"}],
                        },
                    }
                ],
            },
        )
    if request.url.path.endswith("/issue") and request.method == "POST":
        return httpx.Response(201, json={"key": "QA-42", "id": "42"})
    return httpx.Response(404, json={"errorMessages": ["not found"]})


class TestConfigurationValidation:
    """A wrong configuration must fail loudly at startup."""

    def test_offline_is_the_default(self, monkeypatch):
        for key in TENANT:
            monkeypatch.delenv(key, raising=False)
        monkeypatch.delenv("QA_MCP_ENABLE_WRITE_TOOLS", raising=False)

        settings = Settings()
        assert settings.xray.enabled is False
        assert settings.xray.is_configured is False
        assert settings.enable_write_tools is False

    def test_enabled_without_a_token_is_rejected(self, monkeypatch):
        monkeypatch.setenv("QA_MCP_XRAY_ENABLED", "true")
        monkeypatch.setenv("QA_MCP_XRAY_BASE_URL", "https://acme.atlassian.net")
        monkeypatch.delenv("QA_MCP_XRAY_API_TOKEN", raising=False)

        with pytest.raises(ValueError, match="QA_MCP_XRAY_API_TOKEN"):
            XraySettings()

    def test_basic_auth_without_an_email_is_rejected(self, monkeypatch):
        monkeypatch.setenv("QA_MCP_XRAY_ENABLED", "true")
        monkeypatch.setenv("QA_MCP_XRAY_BASE_URL", "https://acme.atlassian.net")
        monkeypatch.setenv("QA_MCP_XRAY_API_TOKEN", "t")
        monkeypatch.setenv("QA_MCP_XRAY_AUTH_MODE", "basic")
        monkeypatch.delenv("QA_MCP_XRAY_EMAIL", raising=False)

        with pytest.raises(ValueError, match="QA_MCP_XRAY_EMAIL"):
            XraySettings()

    def test_write_tools_without_a_tenant_are_rejected(self, monkeypatch):
        """Promising writes with nowhere to write them is a misconfiguration."""
        for key in TENANT:
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")

        with pytest.raises(ValueError, match="no Xray tenant is configured"):
            Settings()

    def test_base_url_trailing_slash_is_normalized(self, tenant_env):
        assert Settings().xray.base_url == "https://acme.atlassian.net"

    def test_raising_the_base_threshold_carries_strict_along(self, monkeypatch):
        """Only the base gate is usually set; strict must not end up looser."""
        monkeypatch.setenv("QA_MCP_LINT_MINIMUM_SCORE", "90")
        monkeypatch.delenv("QA_MCP_LINT_STRICT_MINIMUM_SCORE", raising=False)

        settings = LintSettings()
        assert settings.minimum_score == 90
        assert settings.strict_minimum_score == 90

    def test_two_contradictory_thresholds_are_rejected(self, monkeypatch):
        monkeypatch.setenv("QA_MCP_LINT_MINIMUM_SCORE", "90")
        monkeypatch.setenv("QA_MCP_LINT_STRICT_MINIMUM_SCORE", "50")

        with pytest.raises(ValueError, match="cannot be looser"):
            LintSettings()


class TestLogging:
    @pytest.fixture(autouse=True)
    def restore_logging(self):
        root, client = logging.getLogger(), logging.getLogger("httpx")
        before = (root.level, root.handlers[:], client.level)
        # configure_logging closes the handlers it replaces; keep pytest's out of reach.
        root.handlers = [logging.NullHandler()]
        yield
        root.level, root.handlers, client.level = before
        logging.getLogger().manager._clear_cache()

    def test_the_configured_level_applies_over_the_sdk_handler(self, monkeypatch):
        """Regression: the SDK's own root handler turned basicConfig into a no-op."""
        from qa_mcp.server import configure_logging

        monkeypatch.setenv("QA_MCP_LOG_LEVEL", "ERROR")
        configure_logging(Settings())
        assert logging.getLogger().level == logging.ERROR

    def test_request_urls_are_not_logged(self):
        """They carry argument values, which the audit log promises to omit."""
        from qa_mcp.server import configure_logging

        configure_logging(Settings())
        assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)


class TestCredentialHandling:
    """Tokens must not reach a log, a repr or a result."""

    def test_describe_redacts_the_token(self, tenant_env):
        described = json.dumps(Settings().describe())
        assert "SECRET-TOKEN-VALUE" not in described
        assert '"credentials": "set"' in described

    def test_repr_redacts_the_token(self, tenant_env):
        assert "SECRET-TOKEN-VALUE" not in repr(Settings())

    def test_the_token_is_still_usable(self, tenant_env):
        token = Settings().xray.api_token
        assert token is not None
        assert token.get_secret_value() == "SECRET-TOKEN-VALUE"

    def test_error_details_do_not_carry_the_token(self, tenant_env):
        settings = Settings()
        with (
            XrayClient(settings, transport=_mock_transport(_ok_handler)) as client,
            pytest.raises(XrayError) as excinfo,
        ):
            client.get_test("QA-404")

        assert "SECRET-TOKEN-VALUE" not in json.dumps(excinfo.value.to_dict())


class TestXrayClient:
    def test_basic_auth_header(self, tenant_env):
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["authorization"] = request.headers["authorization"]
            return _ok_handler(request)

        with XrayClient(Settings(), transport=_mock_transport(handler)) as client:
            client.verify_connection()

        expected = base64.b64encode(b"qa@acme.com:SECRET-TOKEN-VALUE").decode()
        assert seen["authorization"] == f"Basic {expected}"

    def test_bearer_auth_header(self, tenant_env, monkeypatch):
        monkeypatch.setenv("QA_MCP_XRAY_AUTH_MODE", "token")
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["authorization"] = request.headers["authorization"]
            return _ok_handler(request)

        with XrayClient(Settings(), transport=_mock_transport(handler)) as client:
            client.verify_connection()

        assert seen["authorization"] == "Bearer SECRET-TOKEN-VALUE"

    def test_verify_connection_reports_the_account(self, tenant_env):
        with XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client:
            status = client.verify_connection()

        assert status["connected"] is True
        assert status["account"]["display_name"] == "QA Bot"
        assert status["write_tools_enabled"] is False

    def test_search_defaults_to_the_configured_project(self, tenant_env):
        with XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client:
            result = client.search_tests()

        assert 'project = "QA"' in result["jql"]
        assert result["tests"][0]["issue_key"] == "QA-1"

    def test_issue_summaries_drop_unrelated_tenant_detail(self, tenant_env):
        """Jira issues are large; only the reported fields should come back."""
        with XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client:
            test = client.search_tests()["tests"][0]

        assert set(test) == {
            "issue_key",
            "issue_id",
            "summary",
            "status",
            "priority",
            "issue_type",
            "labels",
            "components",
        }

    def test_unconfigured_client_refuses_to_build(self, monkeypatch):
        for key in TENANT:
            monkeypatch.delenv(key, raising=False)
        with pytest.raises(XrayError, match="yapılandırılmamış"):
            XrayClient(Settings())

    def test_http_error_carries_an_actionable_hint(self, tenant_env):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, json={"errorMessages": ["Unauthorized"]})

        with (
            XrayClient(Settings(), transport=_mock_transport(handler)) as client,
            pytest.raises(XrayError) as excinfo,
        ):
            client.verify_connection()

        assert excinfo.value.status_code == 401
        assert "QA_MCP_XRAY_AUTH_MODE" in str(excinfo.value)


class TestSearchEndpoint:
    """Jira Cloud answers the old /search with 410 Gone; Server has only that one."""

    def _search(self, monkeypatch, deployment, payload):
        monkeypatch.setenv("QA_MCP_XRAY_DEPLOYMENT", deployment)
        paths = []

        def handler(request):
            paths.append(request.url.path)
            return httpx.Response(200, json=payload)

        with XrayClient(Settings(), transport=_mock_transport(handler)) as client:
            return client.search_tests(), paths

    def test_cloud_uses_the_replacement(self, tenant_env, monkeypatch):
        payload = {"issues": [{"key": "QA-1"}], "nextPageToken": "more"}
        result, paths = self._search(monkeypatch, "cloud", payload)
        assert paths == ["/rest/api/3/search/jql"]
        assert result["total"] is None, "a partial page must not pass for the total"

    def test_server_keeps_the_original(self, tenant_env, monkeypatch):
        result, paths = self._search(monkeypatch, "server", {"issues": [], "total": 7})
        assert paths == ["/rest/api/3/search"]
        assert result["total"] == 7


class TestResultImport:
    REPORT = b'<testsuite><testcase classname="a" name="b"/></testsuite>'

    def _import(self, handler, report=REPORT, **kwargs):
        with XrayClient(Settings(), transport=_mock_transport(handler)) as client:
            return client.import_results(report, **kwargs)

    def test_it_is_refused_while_writes_are_off(self, tenant_env):
        with pytest.raises(XrayError, match="QA_MCP_ENABLE_WRITE_TOOLS"):
            self._import(_ok_handler)

    def test_cloud_import(self, tenant_env, monkeypatch):
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")
        monkeypatch.setenv("QA_MCP_XRAY_CLIENT_ID", "id")
        monkeypatch.setenv("QA_MCP_XRAY_CLIENT_SECRET", "secret")
        seen = []

        def handler(request):
            if request.url.path.endswith("/authenticate"):
                return httpx.Response(200, json="cloud-token")
            seen.append(request)
            return httpx.Response(200, json={"id": "1", "key": "QA-9"})

        result = self._import(handler, test_plan_key="QA-5")

        assert result["test_execution_key"] == "QA-9"
        assert result["tests_in_report"] == 1
        assert seen[0].url.host == "xray.cloud.getxray.app"
        assert seen[0].url.path == "/api/v2/import/execution/junit"
        assert dict(seen[0].url.params) == {"projectKey": "QA", "testPlanKey": "QA-5"}
        assert seen[0].headers["Content-Type"] == "text/xml"
        assert seen[0].headers["Authorization"] == "Bearer cloud-token"
        assert seen[0].content == self.REPORT

    def test_server_import_is_multipart(self, tenant_env, monkeypatch):
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")
        monkeypatch.setenv("QA_MCP_XRAY_DEPLOYMENT", "server")
        monkeypatch.setenv("QA_MCP_XRAY_API_VERSION", "2")
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json={"testExecIssue": {"key": "QA-9"}})

        result = self._import(handler, test_execution_key="QA-9")

        assert result["test_execution_key"] == "QA-9"
        assert seen[0].url.path == "/rest/raven/2.0/import/execution/junit"
        assert seen[0].headers["Content-Type"].startswith("multipart/form-data; boundary=")
        assert b'name="file"' in seen[0].content

    @pytest.mark.parametrize("report", [b"<testsuite/>", b"<html/>", b"not xml"])
    def test_an_unusable_report_never_reaches_xray(self, tenant_env, monkeypatch, report):
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")

        def handler(request):  # pragma: no cover - must not be called
            raise AssertionError("request sent")

        with pytest.raises((XrayError, ValueError)):
            self._import(handler, report=report)


class TestWriteGating:
    """Nothing may be created in someone's Jira by accident."""

    def test_create_is_refused_when_writes_are_off(self, tenant_env):
        with (
            XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client,
            pytest.raises(XrayError, match="QA_MCP_ENABLE_WRITE_TOOLS"),
        ):
            client.create_test({"fields": {"summary": "x"}})

    def test_create_succeeds_when_writes_are_on(self, tenant_env, monkeypatch):
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")

        with XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client:
            created = client.create_test({"fields": {"summary": "Login test"}})

        assert created["issue_key"] == "QA-42"
        assert created["url"] == "https://acme.atlassian.net/browse/QA-42"

    def test_create_falls_back_to_the_configured_project(self, tenant_env, monkeypatch):
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path.endswith("/issue"):
                seen.update(json.loads(request.content))
            return _ok_handler(request)

        with XrayClient(Settings(), transport=_mock_transport(handler)) as client:
            client.create_test({"fields": {"summary": "Login test"}})

        assert seen["fields"]["project"] == {"key": "QA"}

    def test_payload_without_fields_is_rejected(self, tenant_env, monkeypatch):
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")

        with (
            XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client,
            pytest.raises(XrayError, match="testcase_to_xray"),
        ):
            client.create_test({"not_fields": {}})


class TestConditionalToolRegistration:
    """What the server exposes follows the configuration."""

    def test_no_xray_tools_without_a_tenant(self, monkeypatch):
        from qa_mcp.server import register_optional_tools

        for key in TENANT:
            monkeypatch.delenv(key, raising=False)
        assert register_optional_tools(Settings()) == []

    def test_read_tools_appear_with_a_tenant(self, tenant_env):
        from qa_mcp.server import register_optional_tools

        registered = register_optional_tools(Settings())
        assert "xray_verify_connection" in registered
        assert "xray_search_tests" in registered
        assert "xray_create_test" not in registered

    def test_the_write_tool_needs_writes_enabled(self, tenant_env, monkeypatch):
        from qa_mcp.server import register_optional_tools

        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")
        assert "xray_create_test" in register_optional_tools(Settings())

    def test_legacy_aliases_are_opt_in(self, monkeypatch):
        from qa_mcp.server import register_optional_tools

        for key in TENANT:
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("QA_MCP_LEGACY_TOOL_ALIASES", "true")

        registered = register_optional_tools(Settings())
        assert "testcase.lint" in registered


class TestLegacyEnvironmentNames:
    """QA-MCP 1.x used unprefixed variable names."""

    @pytest.mark.parametrize(
        ("legacy", "value", "attribute", "expected"),
        [
            ("LOG_LEVEL", "debug", "log_level", "DEBUG"),
            ("AUDIT_LOG_ENABLED", "false", "audit_log_enabled", False),
        ],
    )
    def test_legacy_name_is_still_honoured(self, monkeypatch, legacy, value, attribute, expected):
        """Silently ignoring an existing docker-compose would be a nasty upgrade."""
        monkeypatch.delenv(f"QA_MCP_{legacy}", raising=False)
        monkeypatch.setenv(legacy, value)

        assert getattr(Settings(), attribute) == expected

    def test_the_prefixed_name_wins(self, monkeypatch):
        monkeypatch.setenv("LOG_LEVEL", "debug")
        monkeypatch.setenv("QA_MCP_LOG_LEVEL", "error")

        assert Settings().log_level == "ERROR"


class TestXrayToolWrappers:
    """The MCP-facing wrappers around the Jira client.

    Between the client and tool registration sits a thin layer that validates
    each response into its result model. It was the one part of the Jira path no
    test executed, and it is the first thing an enterprise user touches.
    """

    @pytest.fixture
    def wired(self, tenant_env, monkeypatch):
        """Point the wrappers at a client backed by the mock transport."""
        import contextlib

        from qa_mcp import server

        @contextlib.contextmanager
        def _client():
            with XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client:
                yield client

        monkeypatch.setattr(server, "_xray_client", _client)
        return server

    def test_verify_connection_returns_a_typed_status(self, wired):
        status = wired.xray_verify_connection()

        assert status.connected is True
        assert status.account.display_name == "QA Bot"
        assert status.write_tools_enabled is False

    def test_search_returns_typed_summaries(self, wired):
        result = wired.xray_search_tests()

        assert result.total == 1
        assert result.tests[0].issue_key == "QA-1"
        assert result.tests[0].labels == ["smoke"]

    def test_search_forwards_its_arguments(self, wired):
        result = wired.xray_search_tests(jql='project = "OTHER"', max_results=5)
        assert result.jql == 'project = "OTHER"'

    def test_get_test_returns_a_typed_summary(self, wired, monkeypatch):
        def handler(request):
            return httpx.Response(
                200,
                json={"key": "QA-7", "id": "7", "fields": {"summary": "Checkout"}},
            )

        import contextlib

        @contextlib.contextmanager
        def _client():
            with XrayClient(Settings(), transport=_mock_transport(handler)) as client:
                yield client

        monkeypatch.setattr(wired, "_xray_client", _client)
        assert wired.xray_get_test("QA-7").issue_key == "QA-7"

    def test_create_is_refused_while_writes_are_off(self, wired):
        """The wrapper must not be a way around the write gate."""
        with pytest.raises(XrayError, match="QA_MCP_ENABLE_WRITE_TOOLS"):
            wired.xray_create_test({"fields": {"summary": "x"}})

    def test_create_returns_a_typed_result_when_enabled(self, wired, monkeypatch):
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")

        created = wired.xray_create_test({"fields": {"summary": "Login test"}})

        assert created.created is True
        assert created.issue_key == "QA-42"

    def test_an_unconfigured_tenant_surfaces_a_clear_error(self, monkeypatch):
        """Called without a tenant, the wrapper must explain rather than crash."""
        from qa_mcp import server

        for key in TENANT:
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setattr(server, "get_settings", Settings)

        with pytest.raises(XrayError, match="yapılandırılmamış"):
            server.xray_verify_connection()


class TestCheckConfigCommand:
    """`qa-mcp --check-config` is the documented first step; it must work."""

    def test_it_reports_the_offline_configuration(self, monkeypatch, capsys):
        from qa_mcp.server import main

        for key in TENANT:
            monkeypatch.delenv(key, raising=False)
        monkeypatch.delenv("QA_MCP_ENABLE_WRITE_TOOLS", raising=False)
        monkeypatch.setattr("sys.argv", ["qa-mcp", "--check-config"])

        main()

        report = json.loads(capsys.readouterr().out)
        assert report["configuration"]["xray"]["configured"] is False
        assert report["optional_tools"] == []

    def test_it_lists_the_tools_a_tenant_would_add(self, tenant_env, monkeypatch, capsys):
        from qa_mcp.server import main

        monkeypatch.setattr("sys.argv", ["qa-mcp", "--check-config"])

        main()

        report = json.loads(capsys.readouterr().out)
        assert "xray_verify_connection" in report["optional_tools"]
        assert "xray_create_test" not in report["optional_tools"]

    def test_it_never_prints_the_token(self, tenant_env, monkeypatch, capsys):
        from qa_mcp.server import main

        monkeypatch.setattr("sys.argv", ["qa-mcp", "--check-config"])

        main()

        assert "SECRET-TOKEN-VALUE" not in capsys.readouterr().out

    def test_a_bad_configuration_exits_non_zero(self, monkeypatch):
        """Exit code 2, not a traceback: this runs in deployment scripts."""
        from qa_mcp.server import main

        for key in TENANT:
            monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")
        monkeypatch.setattr("sys.argv", ["qa-mcp", "--check-config"])

        with pytest.raises(SystemExit) as excinfo:
            main()

        assert excinfo.value.code == 2


CLOUD_TENANT = {
    **TENANT,
    "QA_MCP_XRAY_DEPLOYMENT": "cloud",
    "QA_MCP_XRAY_CLIENT_ID": "XRAY-CLIENT-ID",
    "QA_MCP_XRAY_CLIENT_SECRET": "XRAY-CLIENT-SECRET",
}

SERVER_TENANT = {
    **TENANT,
    "QA_MCP_XRAY_DEPLOYMENT": "server",
    "QA_MCP_XRAY_AUTH_MODE": "token",
    "QA_MCP_XRAY_API_VERSION": "2",
}

PAYLOAD_WITH_STEPS = {
    "testtype": "Manual",
    "fields": {"summary": "Login test", "project": {"key": "QA"}},
    "steps": [
        {"action": "Go to /login", "result": "Form is shown"},
        {"action": "Submit credentials", "data": "user=test", "result": "Dashboard opens"},
    ],
}


class TestXrayCloudApi:
    """Xray Cloud keeps test steps outside Jira, behind its own API."""

    @pytest.fixture
    def cloud_env(self, monkeypatch):
        for key, value in CLOUD_TENANT.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")

    def _handler(self, seen: dict):
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/api/v2/authenticate"):
                seen["auth_body"] = json.loads(request.content)
                return httpx.Response(200, json="JWT-TOKEN")
            if path.endswith("/api/v2/graphql"):
                seen["graphql"] = json.loads(request.content)
                seen["graphql_auth"] = request.headers.get("authorization")
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "createTest": {
                                "test": {"issueId": "10001", "jira": {"key": "QA-99"}},
                                "warnings": [],
                            }
                        }
                    },
                )
            return _ok_handler(request)

        return handler

    def test_create_uses_graphql_and_carries_the_steps(self, cloud_env):
        """Regression: steps were sent to the Jira issue API, which drops them."""
        seen: dict = {}
        with XrayClient(Settings(), transport=_mock_transport(self._handler(seen))) as client:
            result = client.create_test(PAYLOAD_WITH_STEPS)

        assert result["api_used"] == "xray-cloud-graphql"
        assert result["issue_key"] == "QA-99"
        assert result["steps_imported"] == 2

        variables = seen["graphql"]["variables"]
        assert variables["steps"][0]["action"] == "Go to /login"
        assert variables["steps"][1]["data"] == "user=test"
        assert variables["jira"]["fields"]["summary"] == "Login test"

    def test_values_travel_as_graphql_variables(self, cloud_env):
        """A summary with quotes or braces must not be able to corrupt the query."""
        seen: dict = {}
        payload = {
            **PAYLOAD_WITH_STEPS,
            "fields": {"summary": 'He said "hi" } { ', "project": {"key": "QA"}},
        }
        with XrayClient(Settings(), transport=_mock_transport(self._handler(seen))) as client:
            client.create_test(payload)

        assert 'He said "hi"' not in seen["graphql"]["query"]
        assert seen["graphql"]["variables"]["jira"]["fields"]["summary"] == 'He said "hi" } { '

    def test_the_api_key_is_exchanged_for_a_bearer_token(self, cloud_env):
        seen: dict = {}
        with XrayClient(Settings(), transport=_mock_transport(self._handler(seen))) as client:
            client.create_test(PAYLOAD_WITH_STEPS)

        assert seen["auth_body"] == {
            "client_id": "XRAY-CLIENT-ID",
            "client_secret": "XRAY-CLIENT-SECRET",
        }
        assert seen["graphql_auth"] == "Bearer JWT-TOKEN"

    def test_the_token_is_reused_across_separate_clients(self, cloud_env):
        """Regression: every tool call builds its own client.

        Caching the token on the instance meant re-authenticating on each call.
        A live run against a contract simulator showed two /authenticate hits
        for one create; the unit test missed it by reusing a single client.
        """
        calls = {"auth": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/api/v2/authenticate"):
                calls["auth"] += 1
                return httpx.Response(200, json="JWT-TOKEN")
            if request.url.path.endswith("/api/v2/graphql"):
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "createTest": {
                                "test": {"issueId": "1", "jira": {"key": "QA-1"}},
                                "warnings": [],
                            }
                        }
                    },
                )
            return _ok_handler(request)

        for _ in range(3):
            with XrayClient(Settings(), transport=_mock_transport(handler)) as client:
                client.create_test(PAYLOAD_WITH_STEPS)

        assert calls["auth"] == 1

    def test_a_graphql_error_is_surfaced(self, cloud_env):
        """GraphQL reports failures inside a 200 response."""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/api/v2/authenticate"):
                return httpx.Response(200, json="JWT-TOKEN")
            if request.url.path.endswith("/api/v2/graphql"):
                return httpx.Response(200, json={"errors": [{"message": "Project not found"}]})
            return _ok_handler(request)

        with (
            XrayClient(Settings(), transport=_mock_transport(handler)) as client,
            pytest.raises(XrayError, match="Project not found"),
        ):
            client.create_test(PAYLOAD_WITH_STEPS)

    def test_bad_api_key_names_the_variables(self, cloud_env):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/api/v2/authenticate"):
                return httpx.Response(401, text="Unauthorized")
            return _ok_handler(request)

        with (
            XrayClient(Settings(), transport=_mock_transport(handler)) as client,
            pytest.raises(XrayError, match="QA_MCP_XRAY_CLIENT_ID"),
        ):
            client.create_test(PAYLOAD_WITH_STEPS)


class TestStepsAreNeverSilentlyDropped:
    """The whole point of routing by deployment."""

    def test_cloud_without_an_api_key_refuses_a_test_with_steps(self, tenant_env, monkeypatch):
        """Creating it through Jira alone would look like success and lose the steps."""
        monkeypatch.setenv("QA_MCP_XRAY_DEPLOYMENT", "cloud")
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")
        monkeypatch.delenv("QA_MCP_XRAY_CLIENT_ID", raising=False)
        monkeypatch.delenv("QA_MCP_XRAY_CLIENT_SECRET", raising=False)

        with (
            XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client,
            pytest.raises(XrayError, match="QA_MCP_XRAY_CLIENT_ID"),
        ):
            client.create_test(PAYLOAD_WITH_STEPS)

    def test_a_test_without_steps_is_still_allowed(self, tenant_env, monkeypatch):
        monkeypatch.setenv("QA_MCP_XRAY_DEPLOYMENT", "cloud")
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")

        with XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client:
            result = client.create_test({"fields": {"summary": "No steps"}})

        assert result["created"] is True
        assert result["steps_imported"] == 0


class TestXrayServerApi:
    """Server/Data Center serves Xray from the Jira host under /rest/raven."""

    @pytest.fixture
    def server_env(self, monkeypatch):
        for key, value in SERVER_TENANT.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")

    def test_steps_are_posted_to_the_raven_endpoint(self, server_env):
        paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            if "/rest/raven/" in request.url.path:
                return httpx.Response(200, json={})
            return _ok_handler(request)

        with XrayClient(Settings(), transport=_mock_transport(handler)) as client:
            result = client.create_test(PAYLOAD_WITH_STEPS)

        assert result["steps_imported"] == 2
        assert result["api_used"].startswith("jira-rest+xray-raven/")
        # The base follows the configured API version; the collection spelling
        # is discovered (see TestStepEndpointDiscovery).
        raven = [p for p in paths if "/rest/raven/" in p]
        assert raven and all(p.startswith("/rest/raven/2.0/api/test/QA-42/step") for p in raven)

    def test_a_failed_step_upload_is_reported_not_hidden(self, server_env):
        """The issue exists but is incomplete; saying nothing would be worse."""

        def handler(request: httpx.Request) -> httpx.Response:
            if "/rest/raven/" in request.url.path:
                return httpx.Response(500, text="boom")
            return _ok_handler(request)

        with XrayClient(Settings(), transport=_mock_transport(handler)) as client:
            result = client.create_test(PAYLOAD_WITH_STEPS)

        assert result["created"] is True
        assert result["steps_imported"] == 0
        assert any("adımdan 0 tanesi" in w for w in result["warnings"])

    def test_server_needs_no_xray_api_key(self, server_env):
        assert Settings().xray.has_xray_api is True
        assert Settings().xray.missing_xray_api_settings == []


class TestConnectionReportsXrayReachability:
    def test_cloud_without_an_api_key_says_so(self, tenant_env, monkeypatch):
        monkeypatch.setenv("QA_MCP_XRAY_DEPLOYMENT", "cloud")
        monkeypatch.delenv("QA_MCP_XRAY_CLIENT_ID", raising=False)

        with XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client:
            status = client.verify_connection()

        assert status["connected"] is True
        assert status["xray_api"]["reachable"] is False
        assert "QA_MCP_XRAY_CLIENT_ID" in status["xray_api"]["missing_settings"]

    def test_cloud_with_an_api_key_verifies_it(self, monkeypatch):
        for key, value in CLOUD_TENANT.items():
            monkeypatch.setenv(key, value)

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/api/v2/authenticate"):
                return httpx.Response(200, json="JWT-TOKEN")
            return _ok_handler(request)

        with XrayClient(Settings(), transport=_mock_transport(handler)) as client:
            status = client.verify_connection()

        assert status["xray_api"]["reachable"] is True
        assert status["deployment"] == "cloud"

    def test_server_reaches_xray_with_the_jira_credentials(self, monkeypatch):
        for key, value in SERVER_TENANT.items():
            monkeypatch.setenv(key, value)

        with XrayClient(Settings(), transport=_mock_transport(_ok_handler)) as client:
            status = client.verify_connection()

        assert status["xray_api"]["reachable"] is True
        assert status["deployment"] == "server"


class TestStepEndpointDiscovery:
    """Xray Server/DC serves the step collection under two different spellings.

    Its own OpenAPI spec for REST 2.0 documents `/steps`; its reference pages
    show `/step`. Picking one is wrong on half the instances, so the client
    probes and remembers. A live run against a simulator serving `/steps`
    imported zero steps before this existed.
    """

    @pytest.fixture
    def server_env(self, monkeypatch):
        for key, value in SERVER_TENANT.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")

    def _handler(self, served: str, paths: list[str]):
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if "/rest/raven/" in path:
                paths.append(path)
                return httpx.Response(200 if path.endswith(f"/{served}") else 404, json={})
            return _ok_handler(request)

        return handler

    def test_it_finds_the_plural_spelling(self, server_env):
        paths: list[str] = []
        with XrayClient(Settings(), transport=_mock_transport(self._handler("steps", paths))) as c:
            result = c.create_test(PAYLOAD_WITH_STEPS)

        assert result["steps_imported"] == 2
        assert result["api_used"].endswith("/steps")

    def test_it_falls_back_to_the_singular_spelling(self, server_env):
        paths: list[str] = []
        with XrayClient(Settings(), transport=_mock_transport(self._handler("step", paths))) as c:
            result = c.create_test(PAYLOAD_WITH_STEPS)

        assert result["steps_imported"] == 2
        assert result["api_used"].endswith("/step")

    def test_the_discovered_spelling_is_reused(self, server_env):
        """Probe once, not once per step."""
        paths: list[str] = []
        with XrayClient(Settings(), transport=_mock_transport(self._handler("step", paths))) as c:
            c.create_test(PAYLOAD_WITH_STEPS)

        assert sum(p.endswith("/steps") for p in paths) == 1

    def test_a_non_404_failure_is_not_retried_as_a_spelling_problem(self, server_env):
        """A 500 means the endpoint exists and broke; trying the other spelling hides that."""
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if "/rest/raven/" in request.url.path:
                seen.append(request.url.path)
                return httpx.Response(500, text="boom")
            return _ok_handler(request)

        with XrayClient(Settings(), transport=_mock_transport(handler)) as c:
            result = c.create_test(PAYLOAD_WITH_STEPS)

        assert result["steps_imported"] == 0
        assert len(seen) == 1

    def test_the_raven_base_follows_the_configured_api_version(self, server_env):
        paths: list[str] = []
        with XrayClient(Settings(), transport=_mock_transport(self._handler("steps", paths))) as c:
            c.create_test(PAYLOAD_WITH_STEPS)

        assert all(p.startswith("/rest/raven/2.0/api/") for p in paths)
