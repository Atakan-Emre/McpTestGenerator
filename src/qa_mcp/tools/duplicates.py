"""
Duplicate Detection Tool.

Finds test cases that say the same thing in different words - the clean-up that
generated and long-lived test pools need most.
"""

from __future__ import annotations

import re
from collections import Counter
from itertools import combinations
from math import log
from typing import Any

from qa_mcp.core.errors import InvalidInputError
from qa_mcp.core.models import TestCaseDraft

MAX_TESTCASES = 1000

_WORD = re.compile(r"\w+")


def find_duplicates(testcases: list[dict[str, Any]], threshold: float = 0.85) -> dict:
    """
    Find near-duplicate test cases.

    Args:
        testcases: Test cases in QA-MCP format; they need not conform
        threshold: Similarity from which two cases count as duplicates (0-1)

    Returns:
        Dictionary containing the similar pairs, most similar first, and how
        many cases a merge could remove
    """
    if not 0 < threshold <= 1:
        raise InvalidInputError("threshold 0 ile 1 arasında olmalı.")
    if len(testcases) > MAX_TESTCASES:
        raise InvalidInputError(f"En fazla {MAX_TESTCASES} test case karşılaştırılabilir.")

    drafts = []
    skipped = []
    for index, raw in enumerate(testcases):
        try:
            drafts.append((index, TestCaseDraft(**raw)))
        except (TypeError, ValueError) as exc:
            skipped.append({"index": str(index), "reason": str(exc).splitlines()[0]})

    tokens = [_tokens(draft) for _, draft in drafts]
    # Weight by rarity: template phrases every case shares ("ön koşulların
    # karşılandığından emin olun") must not make unrelated cases look alike.
    frequency = Counter(token for words in tokens for token in words)
    weight = {token: log(1 + len(tokens) / count) for token, count in frequency.items()}

    pairs: list[dict[str, Any]] = []
    for left, right in combinations(range(len(drafts)), 2):
        similarity = _similarity(tokens[left], tokens[right], weight)
        # Opposite scenarios share nearly all their words and are not duplicates.
        if similarity >= threshold and (
            drafts[left][1].scenario_type == drafts[right][1].scenario_type
        ):
            pairs.append(
                {
                    "first": _reference(*drafts[left]),
                    "second": _reference(*drafts[right]),
                    "similarity": round(similarity, 2),
                }
            )
    pairs.sort(key=lambda p: (-p["similarity"], p["first"]["index"], p["second"]["index"]))

    return {
        "total_testcases": len(testcases),
        "duplicate_pairs": pairs,
        # Of each pair one case can go; a case matching several is counted once.
        "removable_count": len({p["second"]["index"] for p in pairs}),
        "skipped_testcases": skipped,
    }


def _tokens(case: TestCaseDraft) -> frozenset[str]:
    parts = [case.title, case.expected_result]
    for step in case.steps:
        parts += [step.action, step.expected_result]
    # Test data separates cases that share their steps.
    parts += [f"{d.name} {d.value}" for d in case.test_data]
    # casefold alone turns "İ" into two characters and splits the word.
    text = " ".join(parts).replace("İ", "i").replace("I", "ı").casefold().replace("ı", "i")
    return frozenset(_WORD.findall(text))


def _similarity(left: frozenset[str], right: frozenset[str], weight: dict[str, float]) -> float:
    union = sum(weight[t] for t in left | right)
    return sum(weight[t] for t in left & right) / union if union else 0.0


def _reference(index: int, case: TestCaseDraft) -> dict[str, Any]:
    return {"index": index, "id": case.id, "title": case.title}
