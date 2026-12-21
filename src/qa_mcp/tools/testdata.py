"""
Test Data Design Tools.

Boundary value analysis and pairwise combination. Both are calculations a
language model gets subtly wrong and code does not.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from itertools import combinations
from math import prod
from typing import Any

from qa_mcp.core.errors import InvalidInputError

# A longer string is described rather than written out.
MAX_LITERAL_STRING = 256
MAX_PAIRS = 20_000
MAX_SEARCH_STEPS = 50_000


# -- boundary values -------------------------------------------------------


def boundary_values(fields: list[dict[str, Any]]) -> dict:
    """
    Derive boundary and invalid values for each field.

    Args:
        fields: Field definitions: name, type (integer, number, string, date,
            boolean, enum), minimum/maximum, min_length/max_length,
            allowed_values, step, required

    Returns:
        Dictionary containing the values per field, each marked valid or not,
        and a warning for every field too loosely specified to test at its edges
    """
    results: list[dict[str, Any]] = []
    warnings: list[str] = []
    total = 0
    for spec in fields:
        values = list(field_values(spec))
        if not any(v["boundary"] for v in values):
            warnings.append(
                f"'{spec.get('name')}' için sınır tanımlı değil; gereksinimde min/max veya "
                "uzunluk belirtilmeli."
            )
        total += len(values)
        results.append({"field": spec.get("name"), "values": values})
    return {
        "fields": results,
        "total_values": total,
        "warnings": warnings,
    }


def _value(value: Any, valid: bool, reason: str, boundary: bool = True, **extra: Any) -> dict:
    return {"value": value, "valid": valid, "reason": reason, "boundary": boundary, **extra}


def field_values(spec: dict[str, Any]) -> Iterator[dict]:
    """Yield the values worth testing for one field."""
    kind = spec.get("type", "string")
    if kind in ("integer", "number"):
        yield from _numeric(spec, kind)
    elif kind == "string":
        yield from _strings(spec)
    elif kind == "date":
        yield from _dates(spec)
    elif kind == "enum":
        allowed = spec.get("allowed_values") or []
        if not allowed:
            raise InvalidInputError(f"'{spec.get('name')}': enum için allowed_values gerekli.")
        for item in allowed:
            yield _value(item, True, "izin verilen değer", boundary=False)
        yield _value("__GECERSIZ__", False, "listede olmayan değer")
    elif kind == "boolean":
        yield _value(True, True, "true", boundary=False)
        yield _value(False, True, "false", boundary=False)
        yield _value("yes", False, "boolean olmayan değer")
    else:
        raise InvalidInputError(f"Bilinmeyen alan tipi: {kind!r}")

    if spec.get("required", True):
        yield _value(None, False, "zorunlu alan boş", boundary=False)


def _check_range(spec: dict[str, Any], low: Any, high: Any) -> None:
    if low is not None and high is not None and low > high:
        raise InvalidInputError(
            f"'{spec.get('name')}': alt sınır ({low}) üst sınırdan ({high}) büyük."
        )


def _numeric(spec: dict[str, Any], kind: str) -> Iterator[dict]:
    low, high = spec.get("minimum"), spec.get("maximum")
    if isinstance(low, str) or isinstance(high, str):
        raise InvalidInputError(f"'{spec.get('name')}': {kind} için sınırlar sayı olmalı.")
    if kind == "integer":
        if any(bound is not None and bound != int(bound) for bound in (low, high)):
            raise InvalidInputError(f"'{spec.get('name')}': integer için sınırlar tam sayı olmalı.")
        low, high = (None if bound is None else int(bound) for bound in (low, high))
    _check_range(spec, low, high)
    step = spec.get("step") or (1 if kind == "integer" else 0.01)
    if kind == "integer":
        step = max(1, int(step))
    if step <= 0:
        raise InvalidInputError(f"'{spec.get('name')}': step pozitif olmalı.")

    def shift(value: float, delta: float) -> float:
        # Rounding keeps 0.1 + 0.2 from becoming a test value nobody asked for.
        return value + delta if kind == "integer" else round(value + delta, 10)

    emitted = set()
    candidates = []
    if low is not None:
        candidates += [
            (shift(low, -step), "minimumun altı"),
            (low, "minimum"),
            (shift(low, step), "minimumun üstü"),
        ]
    if high is not None:
        candidates += [
            (shift(high, -step), "maksimumun altı"),
            (high, "maksimum"),
            (shift(high, step), "maksimumun üstü"),
        ]
    for value, reason in candidates:
        if value not in emitted:
            emitted.add(value)
            valid = (low is None or value >= low) and (high is None or value <= high)
            yield _value(value, valid, reason)
    if (low is None or low <= 0) and (high is None or high >= 0) and 0 not in emitted:
        yield _value(0, True, "sıfır", boundary=False)
    if kind == "integer":
        yield _value(1.5, False, "tam sayı olmayan değer", boundary=False)
    yield _value("abc", False, "sayı olmayan değer", boundary=False)


def _strings(spec: dict[str, Any]) -> Iterator[dict]:
    low, high = spec.get("min_length"), spec.get("max_length")
    _check_range(spec, low, high)
    if (low or 0) < 0 or (high or 0) < 0:
        raise InvalidInputError(f"'{spec.get('name')}': uzunluk negatif olamaz.")

    lengths = {}
    if low is not None:
        if low > 0:
            lengths[low - 1] = "minimum uzunluğun altı"
        lengths[low] = "minimum uzunluk"
    if high is not None:
        lengths.setdefault(high, "maksimum uzunluk")
        lengths[high + 1] = "maksimum uzunluğun üstü"
    for length, reason in sorted(lengths.items()):
        valid = length >= (low or 0) and (high is None or length <= high)
        literal = "a" * length if length <= MAX_LITERAL_STRING else None
        yield _value(literal, valid, reason, length=length)
    if 0 not in lengths:
        yield _value("", not low, "boş metin", boundary=False)
    # Turkish casing and multi-byte text break naive length and compare logic.
    sample = "İıŞşĞğ"
    fits = (low or 0) <= len(sample) and (high is None or len(sample) <= high)
    yield _value(sample, fits, "Türkçe karakterler", boundary=False)


def _dates(spec: dict[str, Any]) -> Iterator[dict]:
    try:
        low, high = (
            date.fromisoformat(str(spec[key])) if spec.get(key) is not None else None
            for key in ("minimum", "maximum")
        )
    except ValueError as exc:
        raise InvalidInputError(
            f"'{spec.get('name')}': tarih sınırları YYYY-AA-GG biçiminde olmalı."
        ) from exc
    _check_range(spec, low, high)
    day = timedelta(days=1)
    try:
        if low:
            yield _value(str(low - day), False, "başlangıçtan bir gün önce")
            yield _value(str(low), True, "başlangıç tarihi")
        if high:
            if high != low:
                yield _value(str(high), True, "bitiş tarihi")
            yield _value(str(high + day), False, "bitişten bir gün sonra")
    except OverflowError as exc:
        raise InvalidInputError(
            f"'{spec.get('name')}': tarih sınırı desteklenen aralığın ucunda."
        ) from exc
    yield _value("2023-02-29", False, "var olmayan tarih", boundary=False)


# -- pairwise --------------------------------------------------------------


def pairwise(
    parameters: dict[str, list[Any]],
    forbidden: list[dict[str, Any]] | None = None,
) -> dict:
    """
    Cover every pair of parameter values with few combinations.

    Deterministic: the same input always yields the same rows.

    Args:
        parameters: Parameter name -> its possible values
        forbidden: Combinations that cannot occur, e.g.
            [{"browser": "Safari", "os": "Windows"}]

    Returns:
        Dictionary containing the combinations, how many an exhaustive test
        would need, and the pairs the constraints rule out
    """
    names = list(parameters)
    if len(names) < 2:
        raise InvalidInputError("Pairwise için en az iki parametre gerekli.")
    # Work on indices: 1, 1.0 and True are distinct test values but equal keys.
    sizes = []
    for name in names:
        if not parameters[name]:
            raise InvalidInputError(f"'{name}' parametresinin değeri yok.")
        sizes.append(len(parameters[name]))
    pair_count = sum(a * b for a, b in combinations(sizes, 2))
    if pair_count > MAX_PAIRS:
        raise InvalidInputError(
            f"{pair_count} ikili var (sınır {MAX_PAIRS}); parametre veya değer sayısını azaltın."
        )

    rules = [_forbidden_rule(rule, names, parameters) for rule in forbidden or []]
    # Insertion-ordered dict as a set, so the result does not depend on hashing.
    uncovered = {
        (i, a, j, b): None
        for i, j in combinations(range(len(names)), 2)
        for a in range(sizes[i])
        for b in range(sizes[j])
    }
    infeasible = []
    rows = []
    while uncovered:
        i, a, j, b = next(iter(uncovered))
        row = _complete_row({i: a, j: b}, sizes, uncovered, rules)
        if row is None:
            del uncovered[(i, a, j, b)]
            infeasible.append(
                {names[i]: parameters[names[i]][a], names[j]: parameters[names[j]][b]}
            )
            continue
        for pair in _pairs(row):
            uncovered.pop(pair, None)
        rows.append(row)

    exhaustive = prod(sizes)
    return {
        "combinations": [
            {name: parameters[name][row[index]] for index, name in enumerate(names)} for row in rows
        ],
        "total_combinations": len(rows),
        "exhaustive_combinations": exhaustive,
        "reduction_percent": round((1 - len(rows) / exhaustive) * 100, 1),
        "pairs_covered": pair_count - len(infeasible),
        "excluded_pairs": infeasible,
    }


def _same(left: Any, right: Any) -> bool:
    return type(left) is type(right) and left == right


def _forbidden_rule(
    rule: dict[str, Any], names: list[str], parameters: dict[str, list[Any]]
) -> dict[int, set[int]]:
    """Translate a forbidden combination to indices, rejecting typos."""
    if not rule:
        raise InvalidInputError("Boş forbidden kuralı her kombinasyonu yasaklar.")
    translated = {}
    for name, value in rule.items():
        if name not in parameters:
            raise InvalidInputError(f"forbidden bilinmeyen parametre içeriyor: '{name}'.")
        matches = {k for k, v in enumerate(parameters[name]) if _same(v, value)}
        if not matches:
            raise InvalidInputError(f"forbidden: '{name}' parametresinin {value!r} değeri yok.")
        translated[names.index(name)] = matches
    return translated


def _pairs(row: dict[int, int]) -> Iterator[tuple[int, int, int, int]]:
    for i, j in combinations(sorted(row), 2):
        yield i, row[i], j, row[j]


def _complete_row(
    seed: dict[int, int],
    sizes: list[int],
    uncovered: dict[tuple[int, int, int, int], None],
    rules: list[dict[int, set[int]]],
) -> dict[int, int] | None:
    """Extend a pair to a full row, greedily covering the most new pairs.

    Backtracks when a constraint blocks the greedy choice; None means no row
    containing the pair satisfies the constraints.
    """
    steps = 0
    # Constrained parameters first: a dead end found late is retried endlessly.
    constrained = {index for rule in rules for index in rule}
    order = sorted(range(len(sizes)), key=lambda i: (i not in constrained, i))

    def allowed(row: dict[int, int]) -> bool:
        return not any(all(row.get(i, -1) in vals for i, vals in rule.items()) for rule in rules)

    def gain(row: dict[int, int], index: int, value: int) -> int:
        return sum(
            ((i, v, index, value) if i < index else (index, value, i, v)) in uncovered
            for i, v in row.items()
        )

    def extend(row: dict[int, int]) -> dict[int, int] | None:
        nonlocal steps
        steps += 1
        if steps > MAX_SEARCH_STEPS:
            raise InvalidInputError(
                "forbidden kuralları çözülemeyecek kadar karmaşık; sadeleştirin."
            )
        index = next((i for i in order if i not in row), None)
        if index is None:
            return row
        for value in sorted(range(sizes[index]), key=lambda v: -gain(row, index, v)):
            candidate = {**row, index: value}
            if allowed(candidate) and (full := extend(candidate)):
                return full
        return None

    return extend(seed) if allowed(seed) else None
