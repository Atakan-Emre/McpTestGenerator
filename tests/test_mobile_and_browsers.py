"""Tests for Playwright reports, mobile test design and the BrowserStack client.

The report shapes were taken from a real two-project Playwright 1.56 run; the
BrowserStack ones follow its REST API. No test reaches a network.
"""

import contextlib
import json

import httpx
import pytest

from qa_mcp import server
from qa_mcp.config import BrowserStackSettings, Settings
from qa_mcp.core.playwright_report import PlaywrightReportError
from qa_mcp.integrations.browserstack import BrowserStackClient, BrowserStackError
from qa_mcp.integrations.xray import XrayClient
from qa_mcp.tools.export import export_testcases
from qa_mcp.tools.lint import lint_testcase
from qa_mcp.tools.mobile import FEATURES, device_matrix, mobile_testcases
from qa_mcp.tools.testrun import analyze_runs


def _test(project, status, *messages):
    return {
        "projectName": project,
        "status": status,
        "results": [{"duration": 10, "error": {"message": m}} for m in messages]
        or [{"duration": 10}],
    }


def _report(specs, errors=()):
    """A report whose specs sit in a describe block, as Playwright nests them."""
    return json.dumps(
        {
            "suites": [
                {
                    "title": "a.spec.ts",
                    "suites": [
                        {
                            "title": "Login",
                            "specs": [{"title": t, "tests": tests} for t, tests in specs.items()],
                        }
                    ],
                }
            ],
            "errors": list(errors),
        }
    )


JUNIT = """<testsuites>
<testsuite name="a.spec.ts" hostname="chromium"><testcase name="t" classname="a.spec.ts"/></testsuite>
<testsuite name="a.spec.ts" hostname="webkit"><testcase name="t" classname="a.spec.ts">
<failure message="a.spec.ts:4:7 t" type="FAILURE"><![CDATA[  [webkit] > a.spec.ts:4:7 > t ----

    Error: button not found
]]></failure></testcase></testsuite></testsuites>"""


class TestPlaywrightReport:
    def test_statuses(self):
        report = _report(
            {
                "ok": [_test("chromium", "expected")],
                "retried": [_test("chromium", "flaky", "boom")],
                "broken": [_test("chromium", "unexpected", "\x1b[31mTimeout 100ms\x1b[39m")],
                "off": [_test("chromium", "skipped")],
            }
        )
        result = analyze_runs([report])
        run = result["runs"][0]
        assert (run["passed"], run["failed"], run["skipped"]) == (2, 1, 1)
        assert [f["test"] for f in result["flaky"]] == ["[chromium] a.spec.ts::Login › retried"]
        assert result["failure_clusters"][0]["signature"] == "Timeout <n>ms"

    def test_a_browser_specific_failure_is_not_flaky(self):
        report = _report({"t": [_test("chromium", "expected"), _test("webkit", "unexpected", "x")]})
        result = analyze_runs([report])
        assert result["flaky"] == []
        assert result["environment_specific"] == [
            {"test": "a.spec.ts::Login › t", "failing_in": ["webkit"], "passing_in": ["chromium"]}
        ]
        assert result["environments"][0] == {"environment": "webkit", "total": 1, "failed": 1}

    def test_the_junit_form_agrees(self):
        """Playwright's JUnit names the project only as the suite's hostname."""
        result = analyze_runs([JUNIT])
        assert result["flaky"] == []
        assert result["environment_specific"][0]["failing_in"] == ["webkit"]
        assert "button not found" in result["failure_clusters"][0]["signature"]

    def test_a_build_machine_is_not_a_browser(self):
        """Elsewhere hostname differs per run and must not split a test's history."""
        runs = [
            f'<testsuite hostname="{host}"><testcase name="t"/></testsuite>' for host in ("a", "b")
        ]
        result = analyze_runs(runs)
        assert result["environments"] == []
        assert result["slowest"] == []

    def test_a_file_that_failed_to_load_is_an_error(self):
        result = analyze_runs([_report({}, errors=[{"message": "SyntaxError: x"}])])
        assert result["runs"][0]["errors"] == 1

    def test_a_workspace_file(self, tmp_path):
        (tmp_path / "r.json").write_text(_report({"t": [_test("", "expected")]}))
        result = analyze_runs(["r.json"], workspace=tmp_path)
        assert result["runs"][0]["passed"] == 1
        assert result["environments"] == []

    @pytest.mark.parametrize(
        "report", ["{", "{}", '{"suites": 1}', '{"suites":' + "[" * 100_000, '{"a": 1}']
    )
    def test_other_input_is_rejected(self, report):
        with pytest.raises(PlaywrightReportError):
            analyze_runs([report])

    def test_malformed_parts_do_not_crash(self):
        report = {"suites": [None, {"specs": [1, {"tests": [None, {"results": "x"}]}]}]}
        assert analyze_runs([json.dumps(report)])["runs"][0]["errors"] == 1

    def test_xray_import_still_accepts_only_junit(self, monkeypatch):
        for key, value in {
            "QA_MCP_XRAY_ENABLED": "true",
            "QA_MCP_XRAY_BASE_URL": "https://jira.example",
            "QA_MCP_XRAY_API_TOKEN": "t",
            "QA_MCP_XRAY_DEPLOYMENT": "server",
            "QA_MCP_ENABLE_WRITE_TOOLS": "true",
        }.items():
            monkeypatch.setenv(key, value)
        with pytest.raises(ValueError, match="XML"):
            XrayClient(Settings()).import_results(_report({}).encode(), project_key="A")


class TestExport:
    @pytest.mark.parametrize(
        ("target", "signature"),
        [("appium", "(driver):"), ("playwright-python", "(page: Page):")],
    )
    def test_python_skeletons(self, sample_testcase_dict, target, signature):
        code = export_testcases([sample_testcase_dict], target)["content"]
        compile(code, target, "exec")
        assert signature in code
        assert code.count("@pytest.mark.skip") == 1


class TestMobileCases:
    def test_everything_passes_our_own_lint(self):
        result = mobile_testcases("Shop", list(FEATURES))
        assert result["features_not_covered"] == []
        assert all(lint_testcase(case)["passed"] for case in result["testcases"])

    def test_only_requested_features_and_platforms(self):
        result = mobile_testcases("Shop", ["camera"], ["ios"])
        features = {case["feature"] for case in result["testcases"]}
        assert features == {"platform", "camera"}
        assert "payments" in result["features_not_covered"]
        assert all("android" not in case["tags"] for case in result["testcases"])
        assert not any("Geri hareketi" in case["title"] for case in result["testcases"])

    @pytest.mark.parametrize(
        "arguments", [("  ",), ("Shop", ["teleport"]), ("Shop", None, ["symbian"])]
    )
    def test_bad_input(self, arguments):
        with pytest.raises(ValueError):
            mobile_testcases(*arguments)

    def test_the_published_features_match(self):
        assert set(server.MobileFeature.__args__) == set(FEATURES)


def _device(name, platform, version, usage):
    return {"name": name, "platform": platform, "os_version": version, "usage": usage}


class TestDeviceMatrix:
    DEVICES = [
        _device("S24", "android", "14", 30),
        _device("A15", "android", "14", 20),
        _device("A12", "android", "12.1", 10),
        _device("Old", "android", "9", 2),
        _device("iPhone 15", "ios", "17.2", 28),
        _device("iPhone 11", "ios", "16.1", 10),
    ]

    def test_platforms_then_versions_then_usage(self):
        result = device_matrix(self.DEVICES, target_coverage=90)
        assert [d["name"] for d in result["selected"]] == [
            "S24",
            "iPhone 15",
            "A12",
            "iPhone 11",
            "A15",
        ]
        assert (result["coverage_percent"], result["target_reached"]) == (98.0, True)
        assert result["omitted_devices"] == 1

    def test_the_limit_wins_and_says_what_it_cost(self):
        result = device_matrix(self.DEVICES, max_devices=1)
        assert [d["name"] for d in result["selected"]] == ["S24"]
        assert result["target_reached"] is False
        assert result["not_represented"] == ["ios", "ios 17", "android 12", "ios 16"]

    def test_user_counts_work_as_well_as_percentages(self):
        scaled = [{**d, "usage": d["usage"] * 1234} for d in self.DEVICES]
        assert (
            device_matrix(scaled)["coverage_percent"]
            == device_matrix(self.DEVICES)["coverage_percent"]
        )

    def test_no_usage_is_rejected(self):
        with pytest.raises(ValueError):
            device_matrix([_device("a", "ios", "17", 0)])


ACCOUNT = {
    "QA_MCP_BROWSERSTACK_ENABLED": "true",
    "QA_MCP_BROWSERSTACK_USERNAME": "acme",
    "QA_MCP_BROWSERSTACK_ACCESS_KEY": "SECRET-KEY",
}


def _session(name, status, device, reason=None):
    return {
        "automation_session": {
            "name": name,
            "status": status,
            "device": device,
            "os": "android",
            "os_version": "14.0",
            "reason": reason,
            "public_url": "https://automate.browserstack.com/x?auth_token=LEAK",
        }
    }


@pytest.fixture
def account(monkeypatch):
    for key, value in ACCOUNT.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def serve(account):
    def _serve(*pages, status=200):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(status, json=pages[min(len(seen), len(pages)) - 1])

        return BrowserStackClient(Settings(), transport=httpx.MockTransport(handler)), seen

    return _serve


class TestBrowserStack:
    def test_off_by_default(self):
        assert Settings().browserstack.is_configured is False
        with pytest.raises(BrowserStackError, match="QA_MCP_BROWSERSTACK_ENABLED"):
            BrowserStackClient(Settings())

    @pytest.mark.parametrize("missing", list(ACCOUNT)[1:])
    def test_incomplete_configuration_is_rejected(self, account, monkeypatch, missing):
        monkeypatch.delenv(missing)
        with pytest.raises(ValueError, match=missing):
            BrowserStackSettings()

    def test_the_key_is_redacted(self, account):
        settings = Settings()
        assert settings.describe()["browserstack"]["credentials"] == "set"
        assert "SECRET-KEY" not in json.dumps(settings.describe()) + repr(settings)

    @pytest.mark.parametrize(
        ("product", "region", "expected"),
        [
            ("automate", "us", "https://api.browserstack.com/automate/builds.json"),
            ("app_automate", "us", "https://api-cloud.browserstack.com/app-automate/builds.json"),
            ("app_automate", "eu", "https://api-eu-only.browserstack.com/app-automate/builds.json"),
        ],
    )
    def test_hosts(self, serve, monkeypatch, product, region, expected):
        monkeypatch.setenv("QA_MCP_BROWSERSTACK_REGION", region)
        client, seen = serve([{"automation_build": {"hashed_id": "b1", "name": "n"}}])
        assert client.list_builds(product)["builds"][0]["build_id"] == "b1"
        assert str(seen[0].url).partition("?")[0] == expected
        assert seen[0].headers["Authorization"].startswith("Basic ")

    def test_failures_are_split_by_scope(self, serve):
        client, _ = serve(
            [
                _session("login", "failed", "Pixel 8", "no element"),
                _session("login", "passed", "S24"),
                _session("cart", "error", "Pixel 8"),
                _session("cart", "timeout", "S24"),
                _session("search", "failed", "S24"),
                _session("search", "passed", "S24"),
                _session("home", "done", "S24"),
            ]
        )
        result = client.analyze_build("b1")
        scopes = {f["test"]: f["scope"] for f in result["failures"]}
        assert scopes == {
            "login": "environment_specific",
            "cart": "everywhere",
            "search": "unstable",
        }
        assert result["failures"][1]["reason"] == "no element"
        assert (result["passed"], result["failed"], result["unmarked"]) == (2, 4, 1)
        assert "LEAK" not in json.dumps(result)

    def test_every_page_is_read(self, serve):
        page = [_session(f"t{i}", "passed", "S24") for i in range(100)]
        client, seen = serve(page, page[:5])
        assert client.analyze_build("b1")["sessions"] == 105
        assert seen[1].url.params["offset"] == "100"

    @pytest.mark.parametrize("build_id", ["../plan", "a/b", "", "a?b"])
    def test_a_build_id_cannot_change_the_path(self, serve, build_id):
        client, seen = serve([])
        with pytest.raises(BrowserStackError):
            client.analyze_build(build_id)
        assert not seen

    def test_errors_explain_without_leaking(self, serve):
        client, _ = serve({}, status=401)
        with pytest.raises(BrowserStackError, match="QA_MCP_BROWSERSTACK_USERNAME") as caught:
            client.list_builds()
        assert "SECRET-KEY" not in str(caught.value)

    def test_an_unexpected_answer_is_reported(self, serve):
        with pytest.raises(BrowserStackError):
            serve({"message": "x"})[0].list_builds()

    async def test_tools_appear_read_only(self, account, monkeypatch):
        names = {"browserstack_list_builds", "browserstack_analyze_build"}
        assert set(server.register_optional_tools(Settings())) == names
        tools = {tool.name: tool for tool in await server.mcp.list_tools()}
        assert all(tools[n].annotations.read_only_hint is True for n in names)

        @contextlib.contextmanager
        def _client():
            answers = {
                "/automate/builds.json": [{"automation_build": {"hashed_id": "b1"}}],
                "/automate/builds/b1/sessions.json": [_session("t", "failed", "S24")],
            }
            transport = httpx.MockTransport(
                lambda request: httpx.Response(200, json=answers[request.url.path])
            )
            with BrowserStackClient(Settings(), transport=transport) as client:
                yield client

        monkeypatch.setattr(server, "_browserstack_client", _client)
        assert server.browserstack_list_builds().builds[0].build_id == "b1"
        analysis = server.browserstack_analyze_build("b1")
        assert analysis.failures[0].scope == "single_environment"
