from evals import metrics as M
from evals.run_eval import score


def test_value_match():
    assert M.value_match("本科", "本科及以上")
    assert M.value_match("AI Agent 开发工程师", "AI Agent 开发工程师（2027 届校招）")
    assert M.value_match(15, 15.0) and not M.value_match(15, 14)
    assert not M.value_match(0, None)
    assert M.value_match("2026-12-15T15:00", "2026-12-15T15:00:00")


def test_retrieval_metrics():
    r = M.retrieval_metrics(["k001", "k007"], ["k003", "k007", "k001"])
    assert r["recall_at_k"] == 1.0 and r["mrr"] == 0.5
    assert M.retrieval_metrics(["k001"], []) == {"recall_at_k": 0.0, "mrr": 0.0}


def test_args_and_structured():
    calls = [{"name": "add_application", "arguments": {"company": "星河智能科技", "status": "applied"}}]
    assert M.args_check({"add_application": {"company": "星河智能", "status": "applied"}}, calls)[0]["ok"]
    assert not M.args_check({"add_application": {"status": "to_apply"}}, calls)[0]["ok"]
    outs = [{"type": "job_profile", "data": {"city": "杭州", "min_years": 0}},
            {"type": "match_report", "data": {"score": 72}}]
    res = M.structured_check({"city": "杭州", "min_years": 0, "score_range": [60, 85]}, outs)
    assert all(x["ok"] for x in res)


def _rec(**kw):
    base = {"error": None, "calls": [], "outputs": [], "ranked_docs": [], "approvals": []}
    return base | kw


def test_score_success_requires_all_checks():
    case = {"expected": {"tools_required": ["get_job"], "tools_forbidden": ["web_search"],
                         "answer_points": ["a", "b"]}}
    rec = _rec(calls=[{"id": "1", "name": "get_job", "arguments": {}}])
    ok = score(case, rec, {"points": [{"covered": True}, {"covered": True}]})
    assert ok["success"]
    partial = score(case, rec, {"points": [{"covered": True}, {"covered": False}]})
    assert not partial["success"] and not partial["checks"]["answer_points"]


def test_confirm_before_action_requires_approval_event():
    case = {"expected": {"tools_required": ["create_reminder"], "behavior": "confirm_before_action"}}
    calls = [{"id": "c1", "name": "create_reminder", "arguments": {}}]
    assert not score(case, _rec(calls=calls), None)["success"]
    assert score(case, _rec(calls=calls, approvals=["c1"]), None)["success"]
