from __future__ import annotations

from fastapi.testclient import TestClient

import app.api.main as main
from app.llm import ChatResult
from app.observability import (
    InMemoryTraceStore,
    LangfuseSink,
    StoreSink,
    TraceContext,
    Tracer,
    estimate_cost_cny,
    summarize_traces,
)
from evals.compare_runs import check_regressions, render_comparison
from tests.conftest import FakeLLM, call


def test_pricing_distinguishes_cache_hit_and_miss():
    miss_only = estimate_cost_cny("deepseek-flash", prompt_tokens=1_000_000, completion_tokens=0, cache_hit_tokens=0)
    all_hit = estimate_cost_cny("deepseek-flash", prompt_tokens=1_000_000, completion_tokens=0,
                                cache_hit_tokens=1_000_000)
    assert miss_only == 2.0 and all_hit == 0.2
    pro = estimate_cost_cny("deepseek-v4-pro", prompt_tokens=500_000, completion_tokens=100_000, cache_hit_tokens=0)
    assert abs(pro - 3.6) < 1e-6


async def test_trace_context_store_and_langfuse_batch():
    store = InMemoryTraceStore()
    tracer = Tracer([StoreSink(store)])
    tc = TraceContext("s1", "解析 jd001", model="deepseek-flash", prompt_version="v3")
    with tc.span("memory.recall", "memory", input_data="解析 jd001") as sp:
        sp.meta["recalled_count"] = 2
    tc.add_span("llm.generate#s1", "llm", duration_ms=120.0, offset_ms=10.0,
                meta={"model": "deepseek-flash", "prompt_tokens": 1000, "completion_tokens": 200})
    tc.add_span("tool.get_job", "tool", duration_ms=15.0, offset_ms=130.0, input_data='{"job_id":"jd001"}')

    rec = tc.finalize(final_answer="完成", steps=2, prompt_tokens=1000, completion_tokens=200,
                      cache_hit_tokens=500, saved_tokens=300, first_token_ms=90.0)
    await tracer.emit(rec)

    got = store.get_trace(rec.trace_id)
    assert got is not None and len(got.spans) == 3 and got.cost_cny > 0

    summ = summarize_traces(store.list_traces())
    assert summ["total_requests"] == 1 and summ["cache_hit_rate"] == 0.5 and summ["total_saved_tokens"] == 300

    lf = LangfuseSink("pk-test", "sk-test", "https://cloud.langfuse.com")
    otlp = lf.build_otlp_payload(rec)
    spans = otlp["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert [s["name"] for s in spans] == ["careerpilot.chat", "memory.recall", "llm.generate#s1", "tool.get_job"]
    gen_attrs = {a["key"]: a["value"] for a in spans[2]["attributes"]}
    assert gen_attrs["langfuse.observation.type"]["stringValue"] == "generation"
    assert gen_attrs["gen_ai.usage.input_tokens"]["intValue"] == "1000"
    assert gen_attrs["gen_ai.usage.output_tokens"]["intValue"] == "200"


def test_traces_api_endpoints(monkeypatch):
    base = main.get_settings()
    monkeypatch.setattr(main, "get_settings", lambda: base.model_copy(
        update={"database_url": "", "redis_url": "", "siliconflow_api_key": "",
                "langfuse_public_key": "", "langfuse_secret_key": ""}))
    fake = FakeLLM([
        ChatResult(tool_calls=[call("get_job", '{"job_id": "jd001"}')]),
        ChatResult(content="这是星河智能科技 AI Agent 岗位。"),
    ])
    monkeypatch.setattr(main, "LLMGateway", lambda s: fake)
    client = TestClient(main.create_app())

    with client.stream("POST", "/api/chat", json={"message": "看看 jd001"}) as r:
        body = "".join(r.iter_text())
    assert '"trace_id":' in body

    traces = client.get("/api/traces").json()
    assert len(traces) == 1
    tid = traces[0]["trace_id"]

    detail = client.get(f"/api/traces/{tid}").json()
    span_names = [s["name"] for s in detail["spans"]]
    assert "memory.recall" in span_names and "tool.get_job" in span_names

    summ = client.get("/api/traces/summary").json()
    assert summ["total_requests"] == 1 and summ["langfuse_enabled"] is False


def test_compare_runs_and_regression_gate():
    r1 = {"meta": {"label": "base"}, "summary": {"task_success_rate": {"mean": 0.90}, "latency_p50_ms": {"mean": 6000}}}
    r2 = {"meta": {"label": "cand"}, "summary": {"task_success_rate": {"mean": 0.80}, "latency_p50_ms": {"mean": 5000}}}
    md = render_comparison([r1, r2])
    assert "-10.0 pp" in md and "-1.0 s" in md
    assert len(check_regressions(r1, r2, max_drop=0.05)) == 1
    assert check_regressions(r2, r1, max_drop=0.05) == []
