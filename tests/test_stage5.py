"""Stage 5 unit & integration tests (zero external LLM/DB dependencies; includes real local MCP stdio)."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

import app.api.main as main
from app.agent import (
    Agent,
    AgentConfig,
    GroundingReflector,
    InMemoryCheckpointStore,
    LangGraphAgent,
    PlanAndExecuteAgent,
    RunStats,
    SupervisorAgent,
    should_plan,
)
from app.core.config import ROOT
from app.llm import ChatResult
from app.tools import MCPStdioClient, default_career_mcp_command, default_registry, mount_mcp_server
from tests.conftest import FakeLLM, call


# ------------------------------------------------------------------ 1. HITL + Checkpoint
async def test_hitl_pause_and_approve_executes_tool(ctx):
    llm = FakeLLM([
        ChatResult(tool_calls=[
            call("create_reminder", '{"title": "北辰数据二面", "due": "2026-12-15T15:00"}', "rem_1")
        ]),
        ChatResult(content="已为你创建 2026-12-15 15:00 的北辰数据二面提醒。"),
    ])
    cp_store = InMemoryCheckpointStore()
    agent = Agent(llm, default_registry(), AgentConfig(enable_hitl=True), checkpoint_store=cp_store)
    history, stats = [], RunStats()

    events = [e async for e in agent.run(history, "提醒我12月15日下午3点二面", ctx, stats)]
    assert [e.type for e in events] == ["step", "tool_call", "approval_required"]
    assert stats.paused_checkpoint is not None
    cp_id = stats.paused_checkpoint.checkpoint_id
    assert cp_store.get(cp_id) is not None
    # Tool must NOT have executed before user confirmation
    assert ctx.reminders.items == []

    # Resume with approval
    resumed = [e async for e in agent.resume(stats.paused_checkpoint, history, ctx, approved=True, stats=stats)]
    types = [e.type for e in resumed]
    assert types[0] == "approval" and resumed[0].data["approved"] is True
    assert resumed[0].data["tool_call_id"] == "rem_1"
    assert "tool_result" in types and types[-1] == "final"
    assert len(ctx.reminders.items) == 1
    assert ctx.reminders.items[0].due == "2026-12-15T15:00"
    assert cp_store.get(cp_id) is None  # cleaned up after resume


async def test_hitl_reject_blocks_tool_execution(ctx):
    llm = FakeLLM([
        ChatResult(tool_calls=[call("create_reminder", '{"title": "面试", "due": "2026-12-15T15:00"}', "rem_2")]),
        ChatResult(content="好的，已取消创建该提醒。"),
    ])
    agent = Agent(llm, default_registry(), AgentConfig(enable_hitl=True))
    history, stats = [], RunStats()
    events = [e async for e in agent.run(history, "设个提醒", ctx, stats)]
    assert events[-1].type == "approval_required" and stats.paused_checkpoint is not None

    resumed = [
        e async for e in agent.resume(
            stats.paused_checkpoint, history, ctx, approved=False, reason="时间不对", stats=stats
        )
    ]
    assert resumed[0].type == "approval" and resumed[0].data["approved"] is False
    assert resumed[1].type == "tool_result" and resumed[1].data["ok"] is False
    assert resumed[-1].type == "final" and "取消" in resumed[-1].data["content"]
    assert ctx.reminders.items == []


def test_hitl_api_chat_and_resume_sse(monkeypatch):
    base = main.get_settings()
    monkeypatch.setattr(main, "get_settings", lambda: base.model_copy(
        update={"database_url": "", "redis_url": "", "siliconflow_api_key": "", "mcp_enabled": False}
    ))
    fake = FakeLLM([
        ChatResult(tool_calls=[call("create_reminder", '{"title": "二面", "due": "2026-12-15T15:00"}', "c_hitl")]),
        ChatResult(content="提醒已创建"),
    ])
    monkeypatch.setattr(main, "LLMGateway", lambda s: fake)
    client = TestClient(main.create_app())

    with client.stream("POST", "/api/chat", json={"message": "提醒我二面"}) as r:
        body = "".join(r.iter_text())
    events = [ln.split(":", 1)[1].strip() for ln in body.splitlines() if ln.startswith("event:")]
    assert "approval_required" in events and events[-1] == "done"

    data_lines = [json.loads(ln.split(":", 1)[1].strip()) for ln in body.splitlines() if ln.startswith("data:")]
    sid = data_lines[0]["session_id"]
    cp_id = data_lines[-1]["checkpoint_id"]
    assert cp_id and data_lines[-1]["paused"] is True
    assert client.get(f"/api/sessions/{sid}/reminders").json() == []

    # Resume via /api/chat/resume
    with client.stream(
        "POST", "/api/chat/resume", json={"checkpoint_id": cp_id, "session_id": sid, "approved": True}
    ) as r2:
        body2 = "".join(r2.iter_text())
    events2 = [ln.split(":", 1)[1].strip() for ln in body2.splitlines() if ln.startswith("event:")]
    assert {"approval", "tool_result", "final", "done"} <= set(events2)
    rems = client.get(f"/api/sessions/{sid}/reminders").json()
    assert len(rems) == 1 and rems[0]["title"] == "二面"

    # Re-using consumed checkpoint returns 404
    assert client.post("/api/chat/resume", json={"checkpoint_id": cp_id, "approved": True}).status_code == 404


# ------------------------------------------------------------------ 2. MCP stdio Server + Client
async def test_mcp_stdio_discovery_and_agent_invocation(ctx):
    reg = default_registry()
    async with MCPStdioClient(default_career_mcp_command(ROOT)) as client:
        mounted = await mount_mcp_server(reg, client)
        assert set(mounted) == {"calc_net_salary", "analyze_resume_keywords"}
        assert set(reg.names_by_source("mcp")) == {"calc_net_salary", "analyze_resume_keywords"}

        # Invoke directly through ToolRegistry (transparent to Agent)
        res_tax = await reg.call("calc_net_salary", {"monthly_base": 25000, "months": 15, "city": "杭州"}, ctx)
        assert res_tax.ok and res_tax.content["gross_annual"] == 375000.0
        assert res_tax.content["net_annual_cash"] < 375000.0
        assert res_tax.content["company_housing_fund_annual"] == 36000.0

        # Validation catches missing required args
        bad = await reg.call("calc_net_salary", {"city": "杭州"}, ctx)
        assert not bad.ok and "missing required arguments" in (bad.error or "")

        # Run through Agent loop seamlessly
        llm = FakeLLM([
            ChatResult(tool_calls=[call(
                "analyze_resume_keywords",
                '{"resume_text": "Python FastAPI RAG Redis", "jd_text": "Python FastAPI RAG Docker"}',
                "m1",
            )]),
            ChatResult(content="关键词覆盖率为 75%，缺失 Docker。"),
        ])
        agent = Agent(llm, reg)
        evs = [e async for e in agent.run([], "分析关键词覆盖率", ctx)]
        tr = next(e for e in evs if e.type == "tool_result")
        assert tr.data["ok"] is True and tr.data["result"]["coverage_rate"] == 0.75
        assert evs[-1].type == "final"


# ------------------------------------------------------------------ 3. Plan-and-Execute & Reflection
async def test_plan_and_execute_emits_plan_and_steps(ctx):
    assert should_plan("分析 r001 和 jd001 的匹配度，如果超过 60 分并且符合要求就加入投递列表")
    assert not should_plan("你好")

    llm = FakeLLM([
        # Planner output
        ChatResult(content=json.dumps({
            "goal": "分析岗位并加入投递列表",
            "steps": [
                {"id": 1, "title": "读取简历和 JD", "tools": ["get_resume", "get_job"]},
                {"id": 2, "title": "加入投递列表", "tools": ["add_application"]},
            ],
        }, ensure_ascii=False)),
        # Executor step 1: read resume & job
        ChatResult(tool_calls=[
            call("get_resume", '{"resume_id": "r001"}', "p1"),
            call("get_job", '{"job_id": "jd001"}', "p2"),
        ]),
        # Executor step 2: add application
        ChatResult(tool_calls=[
            call("add_application", '{"company": "星河智能科技", "position": "AI Agent", "status": "to_apply"}', "p3"),
        ]),
        # Executor final
        ChatResult(content="匹配度良好，已加入待投递列表。"),
    ])
    base = Agent(llm, default_registry())
    planner = PlanAndExecuteAgent(llm, base, auto_only=False)
    evs = [e async for e in planner.run([], "分析并加入投递", ctx)]
    types = [e.type for e in evs]
    assert "plan" in types and "plan_step" in types and types[-1] == "final"
    done_steps = [e.data["id"] for e in evs if e.type == "plan_step" and e.data["status"] == "done"]
    assert {1, 2} <= set(done_steps)


async def test_reflection_revises_ungrounded_and_keeps_grounded(ctx):
    # Case A: ungrounded draft gets revised
    llm_rev = FakeLLM([
        ChatResult(tool_calls=[call("search_knowledge", '{"query": "AOF everysec"}', "r1")]),
        ChatResult(content="AOF everysec 最多丢 1 秒数据，且 fsync 超过 2 秒会阻塞主线程。[k003]"),
        ChatResult(content=json.dumps({
            "grounded": False,
            "issues": ["材料未提及 fsync 超过 2 秒阻塞主线程"],
            "revised_answer": "根据知识库，AOF 的 everysec 策略最多丢失约 1 秒的数据 [k003]。",
        }, ensure_ascii=False)),
    ])
    agent = Agent(
        llm_rev, default_registry(),
        AgentConfig(enable_reflection=True),
        reflector=GroundingReflector(llm_rev),
    )
    stats = RunStats()
    evs = [e async for e in agent.run([], "AOF everysec 丢多少数据", ctx, stats)]
    ref_ev = next(e for e in evs if e.type == "reflection")
    assert ref_ev.data["grounded"] is False and ref_ev.data["revised"] is True
    assert stats.reflected and stats.reflection_revised
    assert "2 秒" not in evs[-1].data["content"] and "[k003]" in evs[-1].data["content"]

    # Case B: grounded draft passes untouched
    llm_ok = FakeLLM([
        ChatResult(tool_calls=[call("search_knowledge", '{"query": "AOF everysec"}', "r2")]),
        ChatResult(content="最多丢失约 1 秒的数据 [k003]。"),
        ChatResult(content='{"grounded": true, "issues": [], "revised_answer": ""}'),
    ])
    agent2 = Agent(
        llm_ok, default_registry(), AgentConfig(enable_reflection=True), reflector=GroundingReflector(llm_ok)
    )
    stats2 = RunStats()
    evs2 = [e async for e in agent2.run([], "AOF everysec 丢多少数据", ctx, stats2)]
    assert stats2.reflected and not stats2.reflection_revised
    assert evs2[-1].data["content"] == "最多丢失约 1 秒的数据 [k003]。"


# ------------------------------------------------------------------ 4. Supervisor Multi-Agent
async def test_supervisor_parallel_multi_specialist_synthesis(ctx):
    llm = FakeLLM([
        # Router chooses 2 specialists in parallel
        ChatResult(content=json.dumps({
            "mode": "multi",
            "parallel": True,
            "reason": "同时需要年包计算和知识库 Offer 比较建议",
            "tasks": [
                {"specialist": "career_ops_specialist", "subtask": "计算星河 25k×15 年包"},
                {"specialist": "interview_specialist", "subtask": "检索 Offer 比较知识库"},
            ],
        }, ensure_ascii=False)),
        # Specialist 1: calc_compensation -> final
        ChatResult(tool_calls=[call("calc_compensation", '{"monthly_base": 25000, "months": 15}', "s1")]),
        # Specialist 2: search_knowledge -> final
        ChatResult(tool_calls=[call("search_knowledge", '{"query": "比较 Offer"}', "s2")]),
        ChatResult(content="星河年包 37.5 万。"),
        ChatResult(content="除年包外还要看公积金、工作强度与成长性 [k006]。"),
        # Synthesizer final
        ChatResult(content="星河年包 37.5 万；结合知识库 [k006]，还应综合评估公积金、强度与成长性。"),
    ])
    sup = SupervisorAgent(llm, Agent(llm, default_registry()))
    evs = [e async for e in sup.run([], "算下星河 25k×15 并给比较建议", ctx)]
    handoffs = [e.data["to"] for e in evs if e.type == "handoff"]
    assert handoffs == ["career_ops_specialist", "interview_specialist"]
    assert evs[-1].type == "final" and "37.5" in evs[-1].data["content"]


# ------------------------------------------------------------------ 5. LangGraph Benchmark Impl
async def test_langgraph_agent_react_and_hitl_interrupt(ctx):
    # A: normal tool call loop
    llm1 = FakeLLM([
        ChatResult(tool_calls=[call("get_job", '{"job_id": "jd001"}', "lg1")]),
        ChatResult(content="这是星河智能科技的 AI Agent 岗位。"),
    ])
    lg = LangGraphAgent(llm1, default_registry(), AgentConfig(enable_hitl=True))
    history, stats = [], RunStats()
    evs = [e async for e in lg.run(history, "看看 jd001", ctx, stats)]
    assert evs[-1].type == "final" and "星河" in evs[-1].data["content"]
    assert stats.steps == 2

    # B: native LangGraph interrupt() + Command(resume=...) on create_reminder
    llm2 = FakeLLM([
        ChatResult(tool_calls=[call("create_reminder", '{"title": "二面", "due": "2026-12-15T15:00"}', "lg_rem")]),
        ChatResult(content="已创建二面提醒。"),
    ])
    lg2 = LangGraphAgent(llm2, default_registry(), AgentConfig(enable_hitl=True))
    h2, st2 = [], RunStats()
    evs_pause = [e async for e in lg2.run(h2, "提醒我二面", ctx, st2)]
    assert evs_pause[-1].type == "approval_required" and st2.paused_checkpoint is not None
    assert ctx.reminders.items == []

    evs_res = [e async for e in lg2.resume(st2.paused_checkpoint, h2, ctx, approved=True, stats=st2)]
    assert any(e.type == "approval" and e.data["approved"] for e in evs_res)
    assert evs_res[-1].type == "final" and len(ctx.reminders.items) == 1
