"""
API Test Case Generation Tool.

Derives standard test cases from an OpenAPI document. One case per concern and
operation, with the affected fields as its steps: a case per field and rule
buries the reviewer in near-identical tests.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from qa_mcp.core.models import Priority, RiskLevel, ScenarioType, TestCase, TestData, TestStep
from qa_mcp.core.openapi import Field, Operation, load, parse
from qa_mcp.core.workspace import read_file
from qa_mcp.tools.testdata import MAX_LITERAL_STRING, field_values

# Stays below the lint standard's default limit of 15 steps.
MAX_STEPS = 10

_PRIORITY = {
    RiskLevel.CRITICAL: Priority.P0,
    RiskLevel.HIGH: Priority.P1,
    RiskLevel.MEDIUM: Priority.P2,
    RiskLevel.LOW: Priority.P3,
}
_FORMATS = {
    "email": "qa@example.com",
    "uuid": "123e4567-e89b-12d3-a456-426614174000",
    "date": "2025-01-15",
    "date-time": "2025-01-15T10:00:00Z",
    "uri": "https://example.com",
    "ipv4": "192.0.2.1",
}


def generate_from_openapi(
    spec: str | dict[str, Any],
    workspace: Path | None = None,
    path_prefix: str | None = None,
    methods: list[str] | None = None,
    tags: list[str] | None = None,
    include_negative: bool = True,
    max_testcases: int = 50,
) -> dict:
    """
    Generate test cases from an OpenAPI 3.x or Swagger 2.0 document.

    Args:
        spec: The document as an object or JSON/YAML text, or a workspace path
        workspace: Directory a path is resolved in
        path_prefix: Only operations whose path starts with this
        methods: Only these HTTP methods
        tags: Only operations carrying one of these tags
        include_negative: Whether to derive invalid-input and auth cases
        max_testcases: Upper bound on the cases returned

    Returns:
        Dictionary containing the test cases, how many operations they cover,
        and what the document leaves too vague to test
    """
    if isinstance(spec, str) and "\n" not in spec.strip() and not spec.lstrip().startswith("{"):
        document = parse(load(read_file(spec, workspace)))
    else:
        document = parse(load(spec))

    wanted_methods = {m.upper() for m in methods or []}
    operations = [
        op
        for op in document.operations
        if (not path_prefix or op.path.startswith(path_prefix))
        and (not wanted_methods or op.method in wanted_methods)
        and (not tags or set(tags) & set(op.tags))
    ]

    testcases: list[TestCase] = []
    gaps: list[str] = []
    covered = 0
    max_testcases = max(1, max_testcases)
    for op in operations:
        # Whole operations only: half of one would look covered and not be.
        cases = _operation_cases(op, document.title, include_negative)
        if testcases and len(testcases) + len(cases) > max_testcases:
            break
        testcases += cases
        gaps += _spec_gaps(op)
        covered += 1

    return {
        "api_title": document.title,
        "testcases": [case.model_dump(mode="json") for case in testcases],
        "total_generated": len(testcases),
        "operations_matched": len(operations),
        "operations_covered": covered,
        "remaining_operations": [op.label for op in operations[covered:]],
        "spec_gaps": gaps,
        "warnings": document.warnings,
    }


def _operation_cases(op: Operation, api: str, include_negative: bool) -> list[TestCase]:
    success = next((c for c in op.responses if c.startswith("2")), None)
    invalid = op.documented("400", "422", "4XX") or "4xx"
    valid_data = [
        TestData(name=f.name, value=_sample(f), description=f"{f.location} alanı")
        for f in op.fields
        if f.required
    ]
    risk = RiskLevel.HIGH if op.method == "DELETE" or op.secured else RiskLevel.MEDIUM

    def case(
        suffix: str, purpose: str, steps: list[tuple[str, str]], kind: ScenarioType, **extra: Any
    ) -> TestCase:
        return TestCase(
            id=f"TC-{uuid.uuid4().hex[:8].upper()}",
            title=f"{op.label} - {suffix}"[:200],
            description=f"{op.summary or op.label}: {purpose}",
            module=op.tags[0] if op.tags else api,
            feature=op.label,
            scenario_type=kind,
            risk_level=risk,
            priority=_PRIORITY[risk],
            preconditions=[
                "API test ortamında erişilebilir durumda",
                *(["Geçerli kimlik bilgisi hazır"] if op.secured else []),
            ],
            steps=[
                TestStep(step_number=n, action=action, expected_result=expected)
                for n, (action, expected) in enumerate(steps, 1)
            ],
            expected_result=extra.pop("expected", steps[-1][1]),
            tags=["api"],
            labels=["api", "regression" if kind != ScenarioType.POSITIVE else "smoke"],
            estimated_duration_minutes=5,
            requirements=[op.label],
            **extra,
        )

    status = _status(success or "2xx")
    cases = [
        case(
            "geçerli istek",
            "geçerli verilerle çağrıldığında dokümandaki yanıtı döndüğünü doğrular.",
            [
                (f"{op.label} isteğini test verisindeki zorunlu alanlarla gönderin", status),
                (
                    "Yanıt gövdesini ve Content-Type başlığını inceleyin",
                    "Yanıt OpenAPI dokümanındaki şemayla birebir uyumlu",
                ),
            ],
            ScenarioType.POSITIVE,
            test_data=valid_data,
        )
    ]
    if not include_negative:
        return cases

    # A missing path parameter is a different URL, not a missing field.
    missing = [
        (f"'{f.name}' ({f.location}) olmadan, diğer alanları geçerli gönderin", _status(invalid))
        for f in op.fields
        if f.required and f.location != "path"
    ]
    cases += _chunked(
        case,
        "zorunlu alan eksik",
        "zorunlu alanlar tek tek çıkarıldığında isteği reddettiğini doğrular.",
        missing,
        ScenarioType.NEGATIVE,
    )

    accepted, rejected = [], []
    for f in op.fields:
        for item in _edge_values(f):
            shown = _describe(item)
            if item["valid"]:
                accepted.append((f"'{f.name}' = {shown} gönderin ({item['reason']})", status))
            else:
                rejected.append(
                    (f"'{f.name}' = {shown} gönderin ({item['reason']})", _status(invalid))
                )
    cases += _chunked(
        case,
        "sınır değerler kabul",
        "izin verilen uç değerleri kabul ettiğini doğrular.",
        accepted,
        ScenarioType.BOUNDARY,
    )
    cases += _chunked(
        case,
        "geçersiz değerler",
        "kısıt dışındaki değerleri reddettiğini doğrular.",
        rejected,
        ScenarioType.NEGATIVE,
    )

    if op.secured:
        steps = [
            ("İsteği kimlik bilgisi olmadan gönderin", _status("401")),
            ("İsteği geçersiz veya süresi dolmuş kimlik bilgisiyle gönderin", _status("401")),
        ]
        if "403" in op.responses:
            steps.append(("İsteği yetkisi olmayan bir kullanıcıyla gönderin", _status("403")))
        cases.append(
            case(
                "yetkisiz erişim",
                "kimlik doğrulaması olmadan erişimi engellediğini doğrular.",
                steps,
                ScenarioType.NEGATIVE,
                expected="Yetkisiz isteklerin hiçbiri veri döndürmez veya değiştirmez",
            )
        )
    if "404" in op.responses and any(f.location == "path" for f in op.fields):
        cases.append(
            case(
                "kayıt bulunamadı",
                "var olmayan kayıt için doğru hatayı döndüğünü doğrular.",
                [("Biçimi geçerli ama var olmayan bir kimlikle istek gönderin", _status("404"))],
                ScenarioType.ERROR_HANDLING,
            )
        )
    return cases


def _status(code: str) -> str:
    return f"API {code} durum kodu döner"


def _chunked(
    case: Any, suffix: str, purpose: str, steps: list[tuple[str, str]], kind: ScenarioType
) -> list[TestCase]:
    chunks = [steps[i : i + MAX_STEPS] for i in range(0, len(steps), MAX_STEPS)]
    return [
        case(f"{suffix} ({n}/{len(chunks)})" if len(chunks) > 1 else suffix, purpose, chunk, kind)
        for n, chunk in enumerate(chunks, 1)
    ]


def _constraints(f: Field) -> dict[str, Any] | None:
    """Translate a JSON Schema to a boundary spec; None when it has no edges."""
    schema = f.schema
    kind = schema.get("type")
    # Judged separately as missing fields, so not repeated here.
    base: dict[str, Any] = {"name": f.name, "required": False}

    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return {**base, "type": "enum", "allowed_values": schema["enum"]}
    if kind in ("integer", "number"):
        low, high = _number(schema.get("minimum")), _number(schema.get("maximum"))
        multiple = _multiple(schema)
        step = multiple or (1 if kind == "integer" else 0.01)
        # 3.0 marks exclusivity with a boolean, 3.1 gives the bound itself.
        for key, sign in (("exclusiveMinimum", 1), ("exclusiveMaximum", -1)):
            exclusive = schema.get(key)
            bound = low if sign == 1 else high
            excluded = bound if exclusive is True else _number(exclusive)
            if excluded is not None:
                bound = excluded
            if bound is not None and multiple:
                bound = _nearest_multiple(bound, multiple, sign, excluded is not None)
            elif excluded is not None:
                bound = round(excluded + sign * step, 10)
            if sign == 1:
                low = bound
            else:
                high = bound
        if low is None and high is None:
            return None
        return {**base, "type": kind, "minimum": low, "maximum": high, "step": step}
    if kind == "string":
        low, high = _number(schema.get("minLength")), _number(schema.get("maxLength"))
        # A filler string cannot satisfy a pattern or format, so a "valid"
        # boundary built from one would be wrong.
        if (low is None and high is None) or "pattern" in schema or "format" in schema:
            return None
        return {
            **base,
            "type": "string",
            "min_length": None if low is None else int(low),
            "max_length": None if high is None else int(high),
        }
    return None


def _edge_values(f: Field) -> list[dict[str, Any]]:
    spec = _constraints(f)
    if spec is None:
        return []
    try:
        values = [v for v in field_values(spec) if v["boundary"]]
    except ValueError:
        return []  # a contradictory schema (minimum > maximum) has no edges
    if f.location == "path":
        # An empty path segment addresses a different route.
        values = [v for v in values if v["value"] != ""]
    return values


def _describe(item: dict[str, Any]) -> str:
    if item["value"] is None and "length" in item:
        return f"{item['length']} karakterlik metin"
    text = repr(item["value"])
    return text if len(text) <= 60 else f"{item.get('length', len(text))} karakterlik metin"


def _sample(f: Field) -> Any:
    """A value the schema accepts, preferring the author's own example."""
    schema = f.schema
    for key in ("example", "default"):
        if schema.get(key) is not None:
            return schema[key]
    for key in ("examples", "enum"):
        if isinstance(schema.get(key), list) and schema[key]:
            return schema[key][0]
    kind = schema.get("type")
    if kind in ("integer", "number"):
        spec = _constraints(f) or {}
        low, high = spec.get("minimum"), spec.get("maximum")
        fallback = _multiple(schema) or 1
        return (
            low if low is not None else high if high is not None and high < fallback else fallback
        )
    if kind == "boolean":
        return True
    if kind == "array":
        size = _number(schema.get("minItems"))
        return f"<şemaya uyan en az {size} öğeli dizi>" if size else []
    if kind == "object":
        filled = _number(schema.get("minProperties")) or schema.get("required")
        return "<şemadaki zorunlu alanları içeren nesne>" if filled else {}
    if schema.get("format") in _FORMATS:
        return _FORMATS[schema["format"]]
    if "pattern" in schema:
        return f"<{schema['pattern']} desenine uyan metin>"
    low = _number(schema.get("minLength")) or 0
    high = _number(schema.get("maxLength"))
    if low > MAX_LITERAL_STRING:
        return f"<{int(low)} karakterlik metin>"
    text = "ornek".ljust(int(low), "a")
    return text if high is None else text[: int(high)]


def _multiple(schema: dict[str, Any]) -> Any:
    """``multipleOf``, unless it says nothing about the type."""
    multiple = _number(schema.get("multipleOf"))
    if not multiple or multiple < 0:
        return None
    if schema.get("type") == "integer":
        return int(multiple) if multiple == int(multiple) else None
    return multiple


def _nearest_multiple(bound: Any, multiple: Any, sign: int, excluded: bool) -> Any:
    """The first multiple inside the range, going up from a minimum (sign 1)
    or down from a maximum (-1).
    """
    # Decimal, because 0.3 % 0.1 is not zero in binary floating point.
    value, unit = Decimal(str(bound)), Decimal(str(multiple))
    count = (value / unit).to_integral_value("ROUND_CEILING" if sign == 1 else "ROUND_FLOOR")
    result = count * unit
    if excluded and result == value:
        result += sign * unit
    return int(result) if isinstance(multiple, int) else float(result)


def _number(value: Any) -> Any:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _spec_gaps(op: Operation) -> list[str]:
    """What the document must state before these cases can be exact."""
    gaps = []
    if not any(c.startswith("2") for c in op.responses):
        gaps.append(f"{op.label}: başarılı yanıt kodu tanımlı değil")
    if op.fields and not op.documented("400", "422", "4XX", "default"):
        gaps.append(f"{op.label}: geçersiz istek yanıtı (400/422) tanımlı değil")
    if op.body_optional:
        gaps.append(
            f"{op.label}: gövdede zorunlu alanlar var ama gövdenin kendisi zorunlu işaretlenmemiş "
            "(requestBody.required)"
        )
    if op.secured and not op.documented("401", "4XX", "default"):
        gaps.append(f"{op.label}: 401 yanıtı tanımlı değil")
    loose = [
        f.name
        for f in op.fields
        if f.schema.get("type") in ("string", "integer", "number")
        and not {"enum", "pattern", "format"} & set(f.schema)
        and _constraints(f) is None
    ]
    if loose:
        shown = ", ".join(loose[:5]) + (" ..." if len(loose) > 5 else "")
        gaps.append(f"{op.label}: kısıtı olmayan alanlar: {shown}")
    return gaps
