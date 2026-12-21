"""Tests for run analysis, OpenAPI generation, test data, duplicates and export."""

import ast
import csv
import io
import json
from itertools import combinations, product

import pytest

from qa_mcp.config import Settings
from qa_mcp.core.junit import JUnitError
from qa_mcp.core.openapi import OpenApiError
from qa_mcp.core.workspace import WorkspaceError, read_file, read_tree
from qa_mcp.tools.duplicates import find_duplicates
from qa_mcp.tools.export import export_testcases
from qa_mcp.tools.generate import generate_testcase
from qa_mcp.tools.lint import lint_batch
from qa_mcp.tools.normalize import normalize_testcase
from qa_mcp.tools.openapi import generate_from_openapi
from qa_mcp.tools.testdata import boundary_values, pairwise
from qa_mcp.tools.testrun import analyze_runs


def _run(**outcomes: str) -> str:
    """A JUnit report: P passes, S is skipped, anything else is a failure message."""
    cases = []
    for name, outcome in outcomes.items():
        body = {"P": "", "S": "<skipped/>"}.get(outcome, f'<failure message="{outcome}"/>')
        cases.append(f'<testcase classname="s" name="{name}" time="1.5">{body}</testcase>')
    return f"<testsuites><testsuite>{''.join(cases)}</testsuite></testsuites>"


class TestWorkspace:
    @pytest.fixture
    def workspace(self, tmp_path):
        (tmp_path / "secret.txt").write_text("secret")
        root = tmp_path / "ws"
        root.mkdir()
        (root / "ok.xml").write_text("<a/>")
        (root / "link.xml").symlink_to(tmp_path / "secret.txt")
        return root

    def test_reading_is_off_by_default(self):
        with pytest.raises(WorkspaceError, match="QA_MCP_WORKSPACE_DIR"):
            read_file("/etc/passwd", None)

    def test_a_file_inside_is_readable(self, workspace):
        assert read_file("ok.xml", workspace) == b"<a/>"
        assert read_file(str(workspace / "ok.xml"), workspace) == b"<a/>"

    @pytest.mark.parametrize("path", ["../secret.txt", "/etc/passwd", "link.xml", "a/../../x"])
    def test_nothing_outside_is(self, workspace, path):
        with pytest.raises(WorkspaceError, match="dışında"):
            read_file(path, workspace)

    def test_a_symlink_in_a_tree_does_not_lead_out(self, workspace):
        with pytest.raises(WorkspaceError, match="dışında"):
            read_tree(".", "*.xml", workspace)

    def test_a_missing_directory_fails_at_startup(self, monkeypatch):
        monkeypatch.setenv("QA_MCP_WORKSPACE_DIR", "/no/such/dir")
        with pytest.raises(ValueError, match="QA_MCP_WORKSPACE_DIR"):
            Settings()

    def test_an_empty_value_is_not_the_current_directory(self, monkeypatch):
        monkeypatch.setenv("QA_MCP_WORKSPACE_DIR", "")
        assert Settings().workspace_dir is None


class TestRunAnalysis:
    @pytest.mark.parametrize(
        ("history", "expected"),
        [
            ("PFPF", "flaky"),
            ("PFP", "flaky"),
            ("PPF", "regressions"),
            ("PFF", "regressions"),
            ("FFP", "recovered"),
            ("FFF", "consistently_failing"),
            ("PSF", "regressions"),
            ("PPP", None),
            ("SSS", None),
        ],
    )
    def test_history_is_classified(self, history, expected):
        result = analyze_runs([_run(t="boom" if h == "F" else h) for h in history])
        groups = ("flaky", "regressions", "recovered", "consistently_failing")
        assert [g for g in groups if result[g]] == ([expected] if expected else [])
        if expected:
            assert result[expected][0]["history"] == history

    def test_failures_with_one_cause_are_grouped(self):
        result = analyze_runs(
            [
                _run(
                    a="Timeout after 3012 ms on https://a.test/x?id=1",
                    b="Timeout after 45 ms on https://b.test/y",
                    c="expected &apos;Ali&apos; got &apos;Veli&apos;",
                )
            ]
        )
        assert [c["count"] for c in result["failure_clusters"]] == [2, 1]
        assert result["failure_clusters"][0]["tests"] == ["s::a", "s::b"]

    def test_a_retry_within_a_run_is_flaky(self):
        retried = (
            '<testsuite><testcase name="t"><failure message="x"/></testcase>'
            '<testcase name="t"/></testsuite>'
        )
        surefire = (
            '<testsuite><testcase name="t"><flakyFailure message="x"/></testcase></testsuite>'
        )
        for report in (retried, surefire):
            result = analyze_runs([report])
            assert result["runs"][0]["passed"] == 1
            assert [t["test"] for t in result["flaky"]] == ["t"]

    def test_a_directory_is_one_run(self, tmp_path):
        for name in ("a", "b"):
            (tmp_path / f"TEST-{name}.xml").write_text(_run(**{name: "P"}))
        result = analyze_runs(["."], workspace=tmp_path)
        assert result["runs"][0]["total"] == 2

    def test_a_declared_legacy_encoding_is_honoured(self, tmp_path):
        text = '<?xml version="1.0" encoding="ISO-8859-9"?><testsuite><testcase name="şğı"/></testsuite>'
        (tmp_path / "r.xml").write_bytes(text.encode("iso-8859-9"))
        slow = analyze_runs(["r.xml", text], workspace=tmp_path)
        assert [r["total"] for r in slow["runs"]] == [1, 1]
        assert not slow["recovered"] and not slow["regressions"]

    def test_entity_expansion_is_refused(self):
        bomb = '<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><testsuite name="&b;"/>'
        with pytest.raises(JUnitError, match="DTD"):
            analyze_runs([bomb])

    @pytest.mark.parametrize("report", ["<html/>", "<testsuite>"])
    def test_other_input_is_rejected(self, report):
        with pytest.raises(JUnitError):
            analyze_runs([report])

    def test_all_skipped_has_no_pass_rate(self):
        assert analyze_runs([_run(a="S")])["runs"][0]["pass_rate"] is None

    def test_long_lists_are_cut_and_say_so(self):
        result = analyze_runs(
            [_run(**{f"t{i}": f"error {c}" for i, c in enumerate("abcde")})], max_items=2
        )
        assert len(result["failure_clusters"]) == 2
        assert result["truncated"] is True


SPEC = """
openapi: 3.0.3
info: {title: Shop, version: "1"}
security: [{bearer: []}]
paths:
  /orders:
    post:
      tags: [orders]
      requestBody:
        required: true
        content: {application/json: {schema: {$ref: '#/components/schemas/Order'}}}
      responses: {201: {description: ok}, 400: {description: bad}, 403: {description: no}}
  /orders/{id}:
    parameters: [{name: id, in: path, required: true, schema: {type: integer, minimum: 1}}]
    get:
      security: []
      responses: {200: {description: ok}, 404: {description: none}}
    delete: {deprecated: true, responses: {204: {description: x}}}
components:
  schemas:
    Order:
      allOf:
        - {type: object, required: [qty], properties: {qty: {type: integer, minimum: 1, maximum: 99}}}
        - type: object
          required: [customer]
          properties:
            id: {type: integer, readOnly: true}
            customer:
              type: object
              required: [email]
              properties:
                email: {type: string, format: email}
                lastOrder: {$ref: '#/components/schemas/Order'}
            note: {type: string, maxLength: 500}
            state: {type: string, enum: [new, paid]}
"""


def _steps(result, title):
    return [
        (step["action"], step["expected_result"])
        for case in result["testcases"]
        if title in case["title"]
        for step in case["steps"]
    ]


class TestOpenApi:
    @pytest.fixture
    def result(self):
        return generate_from_openapi(SPEC)

    def test_operations_and_concerns(self, result):
        assert [case["title"] for case in result["testcases"]] == [
            "POST /orders - geçerli istek",
            "POST /orders - zorunlu alan eksik",
            "POST /orders - sınır değerler kabul",
            "POST /orders - geçersiz değerler",
            "POST /orders - yetkisiz erişim",
            "GET /orders/{id} - geçerli istek",
            "GET /orders/{id} - sınır değerler kabul",
            "GET /orders/{id} - geçersiz değerler",
            "GET /orders/{id} - kayıt bulunamadı",
        ]

    def test_required_fields_include_nested_ones_but_not_the_path(self, result):
        missing = [action for action, _ in _steps(result, "zorunlu alan eksik")]
        assert [m.split("'")[1] for m in missing] == ["qty", "customer.email"]

    def test_invalid_values_come_from_the_constraints(self, result):
        steps = _steps(result, "POST /orders - geçersiz")
        text = " ".join(action for action, _ in steps)
        assert "'qty' = 0 " in text and "'qty' = 100 " in text
        assert "501 karakterlik" in text and "'state' =" in text
        assert all("400" in expected for _, expected in steps)

    def test_gaps_in_the_document_are_reported(self, result):
        assert any("GET /orders/{id}" in g and "400/422" in g for g in result["spec_gaps"])

    def test_the_generated_cases_pass_our_own_lint(self, result):
        aggregate = lint_batch(result["testcases"])["aggregate"]
        assert aggregate["pass_rate"] == 100, aggregate
        assert not find_duplicates(result["testcases"])["duplicate_pairs"]

    def test_the_limit_never_splits_an_operation(self):
        result = generate_from_openapi(SPEC, max_testcases=6)
        assert result["operations_covered"] == 1
        assert result["remaining_operations"] == ["GET /orders/{id}"]

    def test_filters(self):
        assert generate_from_openapi(SPEC, methods=["GET"])["operations_matched"] == 1
        assert generate_from_openapi(SPEC, tags=["orders"])["operations_matched"] == 1
        assert generate_from_openapi(SPEC, path_prefix="/x")["total_generated"] == 0
        positive = generate_from_openapi(SPEC, include_negative=False)
        assert {c["scenario_type"] for c in positive["testcases"]} == {"positive"}

    def test_a_workspace_path(self, tmp_path):
        (tmp_path / "api.yaml").write_text(SPEC, encoding="utf-8")
        assert generate_from_openapi("api.yaml", workspace=tmp_path)["api_title"] == "Shop"

    def test_swagger_2(self):
        result = generate_from_openapi(
            {
                "swagger": "2.0",
                "paths": {
                    "/p": {
                        "post": {
                            "parameters": [
                                {"name": "n", "in": "query", "type": "integer", "maximum": 5},
                                {
                                    "name": "b",
                                    "in": "body",
                                    "required": True,
                                    "schema": {
                                        "required": ["x"],
                                        "properties": {"x": {"type": "string"}},
                                    },
                                },
                            ],
                            "responses": {"200": {}, "400": {}},
                        }
                    }
                },
            }
        )
        assert "'n' = 6 " in " ".join(a for a, _ in _steps(result, "geçersiz"))
        assert "'x' (body)" in _steps(result, "eksik")[0][0]

    @pytest.mark.parametrize(
        "schema",
        [
            {"type": "integer", "minimum": 0, "exclusiveMinimum": True},  # 3.0
            {"type": ["integer", "null"], "exclusiveMinimum": 0},  # 3.1
        ],
    )
    def test_exclusive_bounds(self, schema):
        parameter = {"name": "n", "in": "query", "schema": schema}
        result = generate_from_openapi(
            {"openapi": "3.1.0", "paths": {"/a": {"get": {"parameters": [parameter]}}}}
        )
        assert "'n' = 1 " in _steps(result, "kabul")[0][0]
        assert "'n' = 0 " in _steps(result, "geçersiz")[0][0]

    def test_external_references_are_reported_not_fetched(self):
        parameter = {"$ref": "https://evil.example/p.json"}
        result = generate_from_openapi(
            {"openapi": "3.0.0", "paths": {"/a": {"get": {"parameters": [parameter]}}}}
        )
        assert any("evil.example" in w for w in result["warnings"])

    def test_malformed_parts_do_not_crash(self):
        odd = {"parameters": "x", "requestBody": {"content": {"a": None}}, "responses": []}
        loop = {"$ref": "#/paths/~1b"}
        result = generate_from_openapi(
            {"openapi": "3.0.0", "info": None, "paths": {"/a": {"get": odd}, "/b": loop}}
        )
        assert result["operations_covered"] == 1

    def test_a_yaml_alias_bomb_is_refused(self):
        lines = ["openapi: 3.0.0", "a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
        lines += [f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 10)}]" for i in range(1, 10)]
        with pytest.raises(OpenApiError, match="alias"):
            generate_from_openapi("\n".join([*lines, "paths: {}"]))

    @pytest.mark.parametrize("spec", ["{not json", "a: 1\nb: 2", {"openapi": "3.0.0"}])
    def test_other_input_is_rejected(self, spec):
        with pytest.raises(OpenApiError):
            generate_from_openapi(spec)


class TestBoundary:
    @staticmethod
    def _values(**spec):
        values = boundary_values([{"name": "f", "required": False, **spec}])["fields"][0]["values"]
        return {v["value"]: v["valid"] for v in values if v["boundary"]}

    def test_integer(self):
        assert self._values(type="integer", minimum=18, maximum=65) == {
            17: False,
            18: True,
            19: True,
            64: True,
            65: True,
            66: False,
        }

    def test_integers_stay_integers(self):
        """The MCP boundary model hands every bound over as a float."""
        values = self._values(type="integer", minimum=1.0)
        assert all(isinstance(v, int) for v in values)

    def test_a_range_narrower_than_the_step(self):
        assert self._values(type="integer", minimum=5, maximum=5) == {4: False, 5: True, 6: False}

    def test_decimals_do_not_drift(self):
        assert 0.3 in self._values(type="number", minimum=0.2, step=0.1)

    def test_string_lengths(self):
        values = self._values(type="string", min_length=2, max_length=4)
        assert values == {"a": False, "aa": True, "aaaa": True, "aaaaa": False}

    def test_a_long_string_is_described_not_written(self):
        result = boundary_values([{"name": "f", "type": "string", "max_length": 100_000}])
        assert len(json.dumps(result)) < 2000
        assert {100_000, 100_001} <= {v.get("length") for v in result["fields"][0]["values"]}

    def test_dates(self):
        values = self._values(type="date", minimum="2024-03-01", maximum="2024-12-31")
        assert values["2024-02-29"] is False and values["2025-01-01"] is False

    @pytest.mark.parametrize(
        "spec",
        [
            {"type": "integer", "minimum": 5, "maximum": 1},
            {"type": "integer", "minimum": 1.5},
            {"type": "integer", "minimum": "a"},
            {"type": "date", "minimum": "01.02.2024"},
            {"type": "date", "maximum": "9999-12-31"},
            {"type": "enum"},
        ],
    )
    def test_contradictions_are_rejected(self, spec):
        with pytest.raises(ValueError, match="f"):
            self._values(**spec)

    def test_an_unconstrained_field_is_flagged(self):
        assert boundary_values([{"name": "f", "type": "string"}])["warnings"]


class TestPairwise:
    PARAMETERS = {
        "browser": ["Chrome", "Firefox", "Safari"],
        "os": ["Windows", "macOS", "Linux"],
        "lang": ["tr", "en"],
        "role": ["admin", "user", "guest"],
    }

    @staticmethod
    def _pairs(rows):
        return {
            (a, row[a], b, row[b])
            for row in rows
            for a, b in combinations(TestPairwise.PARAMETERS, 2)
        }

    @pytest.mark.parametrize(
        "forbidden",
        [
            [],
            [{"browser": "Safari", "os": "Windows"}, {"browser": "Safari", "os": "Linux"}],
            [{"browser": "Safari", "os": "macOS", "lang": "tr"}, {"role": "guest", "lang": "en"}],
        ],
    )
    def test_every_possible_pair_is_covered(self, forbidden):
        possible = [
            row
            for values in product(*self.PARAMETERS.values())
            for row in [dict(zip(self.PARAMETERS, values, strict=True))]
            if not any(rule.items() <= row.items() for rule in forbidden)
        ]
        result = pairwise(self.PARAMETERS, forbidden)
        rows = result["combinations"]

        assert all(row in possible for row in rows)
        assert self._pairs(rows) == self._pairs(possible)
        assert len(rows) < len(possible) / 2
        assert pairwise(self.PARAMETERS, forbidden) == result, "not deterministic"

    def test_an_impossible_pair_is_reported(self):
        parameters = {f"p{i}": [1, 2, 3] for i in range(14)}
        result = pairwise(parameters, [{"p0": 1, "p13": v} for v in (1, 2, 3)])
        assert {"p0": 1, "p13": 2} in result["excluded_pairs"]
        assert all(row["p0"] != 1 for row in result["combinations"])

    def test_equal_but_distinct_values_are_kept_apart(self):
        rows = pairwise({"a": [1, True, 1.0], "b": [0]})["combinations"]
        assert [type(row["a"]) for row in rows] == [int, bool, float]

    @pytest.mark.parametrize(
        ("parameters", "forbidden"),
        [
            ({"a": [1]}, None),
            ({"a": [1], "b": []}, None),
            ({"a": [1], "b": [2]}, [{"c": 1}]),
            ({"a": [1], "b": [2]}, [{"a": 9}]),
            ({"a": [1], "b": [2]}, [{}]),
            ({"a": list(range(200)), "b": list(range(200))}, None),
        ],
    )
    def test_bad_input_is_rejected(self, parameters, forbidden):
        with pytest.raises(ValueError):
            pairwise(parameters, forbidden)


class TestDuplicates:
    @pytest.fixture
    def pool(self):
        criteria = [
            "Kullanıcı geçerli şifre ile giriş yapar",
            "Kullanıcı hatalı şifre girince hata görür",
            "Oturum 15 dakika sonra kapanır",
        ]
        return generate_testcase("Login formu", criteria)["testcases"]

    def test_a_shared_template_is_not_a_duplicate(self, pool):
        assert find_duplicates(pool)["duplicate_pairs"] == []

    def test_a_reworded_copy_is(self, pool):
        copy = {**pool[0], "title": pool[0]["title"].upper().replace("KULLANICI", "ÜYE")}
        result = find_duplicates([*pool, copy])
        assert len(result["duplicate_pairs"]) == 1
        pair = result["duplicate_pairs"][0]
        assert (pair["first"]["index"], pair["second"]["index"]) == (0, len(pool))
        assert result["removable_count"] == 1

    def test_different_data_is_not_a_duplicate(self, pool):
        data = [{"name": "tutar", "value": v} for v in ("yüz lira", "sıfır lira")]
        cases = [{**pool[0], "test_data": [d]} for d in data]
        assert find_duplicates(cases, threshold=1)["duplicate_pairs"] == []

    def test_unreadable_cases_are_reported(self, pool):
        assert find_duplicates([pool[0], {"steps": 3}])["skipped_testcases"][0]["index"] == "1"


class TestExport:
    @pytest.fixture
    def hostile(self, sample_testcase_dict):
        """Text chosen to break out of whatever it is written into."""
        return {
            **sample_testcase_dict,
            "id": "=cmd|'/c calc'!A1",
            "title": 'Kötü "başlık"\nimport os; os.system("x") # */ ${1}',
            "preconditions": ["bir\u2028process.exit()", "iki\r\n@evil"],
        }

    def test_pytest_skeleton_is_valid_and_contained(self, hostile):
        code = export_testcases([hostile, hostile], "pytest")["content"]
        tree = ast.parse(code)
        assert [type(node).__name__ for node in tree.body] == [
            "Expr",
            "Import",
            "FunctionDef",
            "FunctionDef",
        ]
        assert len({n.name for n in tree.body if isinstance(n, ast.FunctionDef)}) == 2
        assert "pytest.mark.skip" in code

    def test_playwright_skeleton_keeps_text_on_its_line(self, hostile):
        code = export_testcases([hostile], "playwright")["content"]
        assert "\u2028" not in code
        for line in code.splitlines():
            assert (
                line.strip().startswith(("//", "import {", "test.fixme(", "await ", "}"))
                or not line
            )
        assert "test.fixme(" in code

    def test_csv_cannot_run_formulas(self, hostile):
        content = export_testcases([hostile], "csv")["content"]
        rows = list(csv.reader(io.StringIO(content)))
        assert rows[1][0].startswith("'=")
        assert len(rows) == 1 + len(hostile["steps"])

    def test_gherkin_round_trips(self, sample_testcase_dict):
        content = export_testcases([sample_testcase_dict], "gherkin")["content"]
        assert content.count("Feature:") == 1
        back = normalize_testcase(content)
        assert back["source_format_detected"] == "gherkin"
        assert sample_testcase_dict["title"] in back["testcase"]["title"]

    def test_markdown(self, sample_testcase_dict):
        content = export_testcases([sample_testcase_dict], "markdown")["content"]
        assert "| 1 | Perform the first sample action |" in content

    def test_nonconforming_cases_are_reported(self, sample_testcase_dict):
        result = export_testcases([sample_testcase_dict, {"title": "x"}], "csv")
        assert result["exported_count"] == 1
        assert result["skipped_testcases"][0]["index"] == "1"
