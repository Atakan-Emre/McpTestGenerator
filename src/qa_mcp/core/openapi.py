"""
OpenAPI document reading.

Reduces OpenAPI 3.x and Swagger 2.0 to one flat description per operation:
which inputs it takes, what constrains them, and which responses it promises.
Only references inside the document are followed; nothing is fetched.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import yaml

from qa_mcp.core.errors import InvalidInputError

METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
MAX_DEPTH = 4
MAX_FIELDS = 200
MAX_NODES = 2_000_000


class OpenApiError(InvalidInputError):
    """The input is not an OpenAPI document this can read."""


@dataclass
class Field:
    """One input of an operation."""

    name: str  # dotted for nested body properties
    location: str  # path, query, header, cookie, body, formData
    required: bool
    schema: dict[str, Any]


@dataclass
class Operation:
    method: str
    path: str
    summary: str
    tags: list[str]
    fields: list[Field]
    responses: list[str]
    secured: bool
    # Has required fields in a body the document does not itself require.
    body_optional: bool = False

    @property
    def label(self) -> str:
        return f"{self.method} {self.path}"

    def documented(self, *codes: str) -> str | None:
        """The first of ``codes`` the operation documents."""
        return next((code for code in codes if code in self.responses), None)


@dataclass
class ApiDocument:
    title: str
    operations: list[Operation]
    warnings: list[str] = field(default_factory=list)


def load(content: str | bytes | dict[str, Any]) -> dict[str, Any]:
    """Parse a document given as JSON, YAML or an already decoded object."""
    if isinstance(content, dict):
        document: Any = content
    else:
        try:
            text = content.decode("utf-8-sig") if isinstance(content, bytes) else content
            # JSON first: it is far faster, and YAML rejects tabs JSON allows.
            if text.lstrip().startswith("{"):
                document = json.loads(text)
            else:
                document = _Loader(text).get_single_data()
                _reject_alias_bomb(document)
        except (ValueError, yaml.YAMLError, RecursionError) as exc:
            raise OpenApiError(f"Doküman okunamadı: {str(exc).splitlines()[0]}") from exc

    if not isinstance(document, dict) or not ("openapi" in document or "swagger" in document):
        raise OpenApiError("OpenAPI/Swagger dokümanı değil: 'openapi' veya 'swagger' alanı yok.")
    if not isinstance(document.get("paths"), dict):
        raise OpenApiError("Dokümanda 'paths' yok.")
    return document


def parse(document: dict[str, Any]) -> ApiDocument:
    """Describe every operation that is not deprecated."""
    reader = _Reader(document)
    operations = []
    for path, item in document["paths"].items():
        item = reader.resolve(item)
        for method in METHODS:
            raw = item.get(method)
            if isinstance(raw, dict) and not raw.get("deprecated"):
                operations.append(reader.operation(str(path), method, item, raw))
    info = document.get("info")
    title = str(info.get("title") or "API") if isinstance(info, dict) else "API"
    return ApiDocument(title=title, operations=operations, warnings=list(reader.warnings))


def _reject_alias_bomb(document: Any) -> None:
    """Bound the document's expanded size.

    A few nested YAML aliases can describe billions of nodes. They stay shared
    in memory but would be written out in full when a result is serialized.
    """
    pending = [document]
    seen = 0
    while pending:
        node = pending.pop()
        seen += 1
        if seen > MAX_NODES:
            raise OpenApiError("Doküman çok büyük veya iç içe YAML alias içeriyor.")
        if isinstance(node, dict):
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)


class _Loader(yaml.SafeLoader):
    """Keeps dates as the text they were written as.

    An example such as 2025-02-30 is a deliberate invalid value, and the default
    loader fails on it.
    """


_Loader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if not tag.endswith(":timestamp")]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


class _Reader:
    def __init__(self, document: dict[str, Any]) -> None:
        self.document = document
        # Used as an ordered set: one warning per cause, not per occurrence.
        self.warnings: dict[str, None] = {}

    def resolve(self, node: Any) -> dict[str, Any]:
        """Follow local references; anything unusable becomes an empty object."""
        for _ in range(20):  # a chain this long is a cycle
            if not isinstance(node, dict):
                return {}
            ref = node.get("$ref")
            if not isinstance(ref, str):
                return node
            if not ref.startswith("#/"):
                self.warnings[f"Harici $ref izlenmedi: {ref}"] = None
                return {}
            target: Any = self.document
            for part in ref[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                target = target.get(part) if isinstance(target, dict) else None
            if target is None:
                self.warnings[f"Çözülemeyen $ref: {ref}"] = None
            node = target
        return {}

    def schema(self, node: Any, depth: int = 0) -> dict[str, Any]:
        """Resolve a schema and fold ``allOf`` into it."""
        schema = dict(self.resolve(node))
        parts = schema.pop("allOf", None)
        if isinstance(parts, list) and depth < MAX_DEPTH:
            merged: dict[str, Any] = {}
            for part in [*parts, schema]:
                merged = _merge(merged, self.schema(part, depth + 1))
            schema = merged
        for choice in ("oneOf", "anyOf"):
            options = schema.get(choice)
            if isinstance(options, list) and options and schema.get("type") in (None, "object"):
                self.warnings[f"{choice} şemalarında yalnızca ilk seçenek kullanıldı."] = None
                if depth < MAX_DEPTH:
                    schema = _merge(self.schema(options[0], depth + 1), schema)
        # OpenAPI 3.1 spells nullable as a list of types.
        kind = schema.get("type")
        if isinstance(kind, list):
            schema["type"] = next((k for k in kind if k != "null"), None)
        return schema

    def operation(
        self, path: str, method: str, item: dict[str, Any], raw: dict[str, Any]
    ) -> Operation:
        # An operation's parameter replaces the path-level one of the same name.
        parameters: dict[tuple[str, str], dict[str, Any]] = {}
        for node in [*_list(item.get("parameters")), *_list(raw.get("parameters"))]:
            parameter = self.resolve(node)
            if parameter.get("name"):
                key = (str(parameter["name"]), str(parameter.get("in", "query")))
                parameters[key] = parameter

        fields: list[Field] = []
        body_required = True
        for (name, location), parameter in parameters.items():
            if location == "body":  # Swagger 2.0
                body_required = parameter.get("required") is True
                fields += self.body(parameter.get("schema"), body_required)
                continue
            # Swagger 2.0 puts the constraints on the parameter itself.
            schema = self.schema(parameter.get("schema") or parameter)
            required = location == "path" or parameter.get("required") is True
            fields.append(Field(name, location, required, schema))

        body = self.resolve(raw.get("requestBody"))
        content = body.get("content")
        if isinstance(content, dict) and content:
            media = next((v for k, v in content.items() if "json" in str(k)), None)
            media = media if media is not None else next(iter(content.values()))
            body_required = body.get("required") is True
            fields += self.body(self.resolve(media).get("schema"), body_required)

        if len(fields) > MAX_FIELDS:
            self.warnings[f"{method.upper()} {path}: yalnızca ilk {MAX_FIELDS} alan işlendi."] = (
                None
            )
        responses = raw.get("responses")
        security = raw.get("security", self.document.get("security"))
        return Operation(
            method=method.upper(),
            path=path,
            summary=str(raw.get("summary") or raw.get("operationId") or ""),
            tags=[str(tag) for tag in _list(raw.get("tags"))],
            fields=fields[:MAX_FIELDS],
            # YAML reads an unquoted 200 as a number.
            responses=[str(code) for code in responses] if isinstance(responses, dict) else [],
            # An empty requirement ({}) makes authentication optional.
            secured=bool(security) and {} not in _list(security),
            body_optional=not body_required
            and any(f.required and f.location == "body" for f in fields),
        )

    def body(self, node: Any, required: bool) -> list[Field]:
        """Fields of a body. ``required`` is the body's own; it is off by default
        in OpenAPI and often forgotten, so it does not relax the fields inside.
        """
        schema = self.schema(node)
        if schema.get("properties"):
            fields = []
            for entry in self.properties(schema, "", True, _refs(node)):
                fields.append(entry)
                if len(fields) > MAX_FIELDS:
                    break
            return fields
        return [Field("body", "body", required, schema)] if schema else []

    def properties(
        self, schema: dict[str, Any], prefix: str, required: bool, path: frozenset[str]
    ) -> Iterator[Field]:
        """Flatten an object. A child is required only if every parent is.

        ``path`` holds the references being expanded: a schema that contains
        itself is described once, not again at every level.
        """
        names = {str(n) for n in _list(schema.get("required"))}
        for name, node in _dict(schema.get("properties")).items():
            refs = _refs(node)
            if refs & path:
                continue
            child = self.schema(node)
            if child.get("readOnly"):
                continue
            needed = required and str(name) in names
            if child.get("properties") and prefix.count(".") < MAX_DEPTH:
                yield from self.properties(child, f"{prefix}{name}.", needed, path | refs)
            else:
                yield Field(f"{prefix}{name}", "body", needed, child)


def _merge(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    """Both schemas at once: ``second`` wins, but neither loses its fields."""
    merged = {**first, **second}
    properties = {**_dict(first.get("properties")), **_dict(second.get("properties"))}
    required = [*_list(first.get("required")), *_list(second.get("required"))]
    if properties:
        merged["properties"] = properties
    if required:
        merged["required"] = required
    return merged


def _refs(node: Any) -> frozenset[str]:
    """The reference a schema node is, if it is one."""
    ref = node.get("$ref") if isinstance(node, dict) else None
    return frozenset([ref]) if isinstance(ref, str) else frozenset()


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []
