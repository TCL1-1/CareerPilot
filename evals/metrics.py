"""Pure metric functions. Definitions: docs/evaluation.md §2."""
from __future__ import annotations

import re
from typing import Any

JOB_FIELDS_OUTPUT = "job_profile"
MATCH_OUTPUT = "match_report"


def _norm(s: Any) -> str:
    return re.sub(r"\s+", "", str(s)).lower()


def value_match(expected: Any, actual: Any) -> bool:
    """Numbers: equal. Strings: normalized containment either way ("本科" ~ "本科及以上")."""
    if actual is None:
        return False
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected == actual
    if isinstance(expected, int | float):
        try:
            return abs(float(actual) - float(expected)) < 1e-6
        except (TypeError, ValueError):
            return False
    e, a = _norm(expected), _norm(actual)
    return bool(e) and (e in a or a in e)


def tool_check(expected: dict[str, Any], called: list[str]) -> dict[str, Any]:
    req, forb, got = set(expected.get("tools_required", [])), set(expected.get("tools_forbidden", [])), set(called)
    return {
        "required": sorted(req),
        "missing": sorted(req - got),
        "forbidden_called": sorted(forb & got),
        "required_hit": len(req & got),
        "has_forbidden_spec": bool(forb),
    }


def args_check(expected_args: dict[str, dict[str, Any]], calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For each expected tool, pass if ANY call of that tool contains all expected key/values."""
    out = []
    for tool, exp in expected_args.items():
        candidates = [c["arguments"] for c in calls if c["name"] == tool and isinstance(c["arguments"], dict)]
        ok = any(all(value_match(v, args.get(k)) for k, v in exp.items()) for args in candidates)
        out.append({"tool": tool, "expected": exp, "ok": ok, "seen": candidates})
    return out


def structured_check(expected: dict[str, Any], outputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    last = {}
    for o in outputs:
        last[o["type"]] = o["data"]
    res = []
    for field, exp in expected.items():
        if field == "score_range":
            score = last.get(MATCH_OUTPUT, {}).get("score")
            ok = score is not None and exp[0] <= score <= exp[1]
            res.append({"field": field, "expected": exp, "actual": score, "ok": ok})
        else:
            act = last.get(JOB_FIELDS_OUTPUT, {}).get(field)
            res.append({"field": field, "expected": exp, "actual": act, "ok": value_match(exp, act)})
    return res


def retrieval_metrics(gold: list[str], ranked: list[str], k: int = 5) -> dict[str, float]:
    gold_set = set(gold)
    top = ranked[:k]
    recall = len(gold_set & set(top)) / len(gold_set) if gold_set else 0.0
    mrr = next((1 / (i + 1) for i, d in enumerate(ranked) if d in gold_set), 0.0)
    return {"recall_at_k": recall, "mrr": mrr}


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    idx = (len(v) - 1) * p
    lo, hi = int(idx), min(int(idx) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (idx - lo)
