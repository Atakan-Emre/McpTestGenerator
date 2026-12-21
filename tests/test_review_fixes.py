"""Regressions for defects found in the 2.2.0 review."""

import httpx
import pytest

from qa_mcp import server
from qa_mcp.config import Settings
from qa_mcp.core.workspace import WorkspaceError, read_file
from qa_mcp.integrations.browserstack import _analyze
from qa_mcp.integrations.transport import build_transport
from qa_mcp.integrations.xray import XrayClient, XrayError
from qa_mcp.tools.mobile import mobile_testcases
from qa_mcp.tools.openapi import generate_from_openapi
from qa_mcp.tools.testrun import analyze_runs

FAIL = '<failure message="x"/>'


def _suite(*bodies: str, time: str = "") -> str:
    cases = "".join(f'<testcase name="t"{time}>{body}</testcase>' for body in bodies)
    return f"<testsuite>{cases}</testsuite>"


class TestRuns:
    def test_a_repeated_name_does_not_hide_a_failure(self):
        result = analyze_runs([_suite(FAIL, "", "")])
        assert (result["runs"][0]["total"], result["runs"][0]["failed"]) == (3, 1)
        assert result["failure_clusters"][0]["tests"] == ["t"]
        assert any("aynı adı" in r for r in result["recommendations"])

    def test_neither_does_one_in_another_file(self, tmp_path):
        (tmp_path / "chromium.xml").write_text(_suite(FAIL))
        (tmp_path / "firefox.xml").write_text(_suite(""))
        assert analyze_runs(["."], workspace=tmp_path)["runs"][0]["failed"] == 1

    def test_a_summary_file_does_not_double_the_results(self, tmp_path):
        for name in ("TEST-a", "TESTS-all"):
            (tmp_path / f"{name}.xml").write_text(_suite(FAIL, "", time=' time="1.5"'))
        assert analyze_runs(["."], workspace=tmp_path)["runs"][0]["total"] == 2

    def test_other_xml_in_the_directory_is_skipped(self, tmp_path):
        (tmp_path / "TEST-a.xml").write_text(_suite(""))
        (tmp_path / "testng-results.xml").write_text("<testng-results/>")
        (tmp_path / "testng-failed.xml").write_text('<!DOCTYPE suite SYSTEM "x"><suite/>')
        result = analyze_runs(["."], workspace=tmp_path)
        assert result["runs"][0]["total"] == 1
        assert any("2 XML dosyası" in r for r in result["recommendations"])

    def test_an_old_retry_does_not_hide_a_regression(self):
        flaky = _suite('<flakyFailure message="x"/>')
        result = analyze_runs([flaky, _suite(""), _suite(FAIL), _suite(FAIL)])
        assert [t["test"] for t in result["regressions"]] == ["t"]
        assert result["flaky"] == []


def _cases(body: dict, required: bool | None = True) -> dict:
    request = {"content": {"application/json": {"schema": body}}}
    if required is not None:
        request["required"] = required
    operation = {"requestBody": request, "responses": {"201": {}, "400": {}}}
    return generate_from_openapi({"openapi": "3.0.0", "paths": {"/o": {"post": operation}}})


def _data(result: dict) -> dict:
    return {d["name"]: d["value"] for d in result["testcases"][0]["test_data"]}


class TestOpenApi:
    def test_required_fields_survive_an_unmarked_body(self):
        body = {"required": ["qty"], "properties": {"qty": {"type": "integer"}}}
        result = _cases(body, required=None)
        assert _data(result) == {"qty": 1}
        assert any("zorunlu alan eksik" in c["title"] for c in result["testcases"])
        assert any("requestBody.required" in gap for gap in result["spec_gaps"])
        assert not any("requestBody.required" in gap for gap in _cases(body)["spec_gaps"])

    @pytest.mark.parametrize("extra", [{}, {"type": "object"}])
    def test_a_choice_keeps_the_fields_of_both_sides(self, extra):
        text = {"type": "string"}
        option = {"required": ["card"], "properties": {"card": text}}
        base = {"required": ["id"], "properties": {"id": text}}
        assert set(_data(_cases({**base, **extra, "oneOf": [option]}))) == {"id", "card"}
        assert set(_data(_cases({"allOf": [base], "oneOf": [option]}))) == {"id", "card"}

    def test_the_valid_request_respects_the_schema(self):
        properties = {
            "items": {"type": "array", "minItems": 1},
            "attrs": {"type": "object", "minProperties": 1},
            "step": {"type": "integer", "multipleOf": 100},
            "long": {"type": "string", "minLength": 300},
        }
        data = _data(_cases({"required": list(properties), "properties": properties}))
        assert data["step"] == 100
        assert all(str(data[name]).startswith("<") for name in ("items", "attrs", "long"))

    @pytest.mark.parametrize(
        ("schema", "accepted"),
        [
            ({"type": "integer", "minimum": 1, "maximum": 100, "multipleOf": 5}, [5, 10, 95, 100]),
            (
                {"type": "number", "minimum": 0.25, "maximum": 0.5, "multipleOf": 0.1},
                [0.3, 0.4, 0.5],
            ),
            (
                {"type": "integer", "exclusiveMinimum": 5, "maximum": 20, "multipleOf": 5},
                [10, 15, 20],
            ),
        ],
    )
    def test_limits_are_multiples(self, schema, accepted):
        case = next(
            c
            for c in _cases({"properties": {"n": schema}})["testcases"]
            if "sınır değerler" in c["title"]
        )
        shown = [float(s["action"].split(" = ")[1].split(" ")[0]) for s in case["steps"]]
        assert sorted(shown) == accepted

    def test_an_impossible_date_is_only_text(self):
        spec = (
            "openapi: 3.0.0\npaths:\n  /d:\n    get:\n      parameters:\n"
            "        - {name: d, in: query, required: true, example: 2025-02-30,"
            " schema: {type: string, example: 2025-02-30}}\n"
            "      responses: {200: {description: ok}}\n"
        )
        assert _data(generate_from_openapi(spec)) == {"d": "2025-02-30"}


def test_mobile_cases_have_distinct_ids():
    ids = [c["id"] for c in mobile_testcases("Giriş")["testcases"]]
    assert all(ids) and len(set(ids)) == len(ids)


def test_unnamed_sessions_are_not_one_test():
    sessions = [
        {"hashed_id": n, "status": status, "device": "Pixel 8", "os": "android"}
        for n, status in (("a", "failed"), ("b", "passed"), ("c", "failed"))
    ]
    result = _analyze(sessions, 20)
    assert result["total_failures"] == 2
    assert {f["scope"] for f in result["failures"]} != {"unstable"}
    assert any("adı yok" in r for r in result["recommendations"])


def test_an_unreadable_path_says_why(tmp_path, monkeypatch):
    with pytest.raises(WorkspaceError, match="Okunamadı"):
        read_file("x" * 5000, tmp_path)
    (tmp_path / "a.xml").write_text("<a/>")

    def denied(self):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("pathlib.Path.read_bytes", denied)
    with pytest.raises(WorkspaceError, match="Permission denied"):
        read_file("a.xml", tmp_path)


class TestXray:
    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch):
        for key, value in {
            "ENABLED": "true",
            "DEPLOYMENT": "server",
            "BASE_URL": "https://jira.example.com",
            "AUTH_MODE": "token",
            "API_TOKEN": "t",
            "PROJECT_KEYS": "QA",
        }.items():
            monkeypatch.setenv(f"QA_MCP_XRAY_{key}", value)
        monkeypatch.setenv("QA_MCP_ENABLE_WRITE_TOOLS", "true")

    def test_a_timed_out_import_may_have_happened(self):
        def handler(request):
            raise httpx.ReadTimeout("slow", request=request)

        with (
            XrayClient(Settings(), transport=httpx.MockTransport(handler)) as client,
            pytest.raises(XrayError, match="tamamlanmış olabilir"),
        ):
            client.import_results(_suite("").encode(), project_key="QA")

    @pytest.mark.parametrize("start", ["", "\ufeff"])
    def test_declared_encoding_does_not_garble_text(self, monkeypatch, start):
        sent = []

        class Client:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def import_results(self, content, **_):
                sent.append(content)
                raise XrayError("stop")

        monkeypatch.setattr(server, "_xray_client", Client)
        text = f'{start}<?xml version="1.0" encoding="ISO-8859-9"?><testsuite name="şğı"/>'
        with pytest.raises(Exception, match="stop"):
            server.xray_import_results(text)
        assert sent == ['<testsuite name="şğı"/>'.encode()]


def test_the_environment_proxy_is_used(monkeypatch):
    for name in ("ALL_PROXY", "all_proxy", "https_proxy", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("NO_PROXY", "jira.internal")

    def pool(url):
        return type(build_transport(url, retries=2, verify=True)._pool).__name__

    assert pool("https://sonarcloud.io") == "HTTPProxy"
    assert pool("https://jira.internal/jira") == "ConnectionPool"
    assert pool("http://sonar.example") == "ConnectionPool"
