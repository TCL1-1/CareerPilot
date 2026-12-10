from app.agent import Agent, AgentConfig, RunStats
from app.llm import ChatResult
from app.tools import default_registry
from tests.conftest import FakeLLM, call


async def collect(agent, history, msg, ctx, stats=None):
    return [e async for e in agent.run(history, msg, ctx, stats)]


async def test_react_loop_calls_tool_then_answers(ctx):
    llm = FakeLLM([
        ChatResult(tool_calls=[call("get_job", '{"job_id": "jd001"}')], reasoning="think"),
        ChatResult(content="这是 AI Agent 岗位"),
    ])
    history, stats = [], RunStats()
    events = await collect(Agent(llm, default_registry()), history, "看看 jd001", ctx, stats)

    types = [e.type for e in events]
    assert types[:4] == ["step", "tool_call", "tool_result", "step"]
    assert types[-1] == "final" and events[-1].data["content"] == "这是 AI Agent 岗位"
    assert "token" in types
    assert stats.steps == 2 and stats.usage.calls == 2
    # history: user, assistant(tool_calls + reasoning passed back), tool, assistant
    assert [m["role"] for m in history] == ["user", "assistant", "tool", "assistant"]
    assert history[1]["reasoning_content"] == "think"
    assert "星河智能科技" in history[2]["content"]
    # system prompt is rebuilt each step and includes the resume id
    assert "r001" in llm.calls[0]["messages"][0]["content"]


async def test_parallel_tool_calls_and_errors_are_fed_back(ctx):
    llm = FakeLLM([
        ChatResult(tool_calls=[call("get_resume", '{"resume_id": "r001"}', "a"),
                               call("get_job", '{"job_id": "nope"}', "b")]),
        ChatResult(content="done"),
    ])
    history = []
    events = await collect(Agent(llm, default_registry()), history, "x", ctx)
    results = [e for e in events if e.type == "tool_result"]
    assert [r.data["ok"] for r in results] == [True, False]
    assert "不存在" in history[3]["content"]


async def test_max_steps_forces_final_answer(ctx):
    looping = [ChatResult(tool_calls=[call("list_applications", "{}", f"c{i}")]) for i in range(2)]
    llm = FakeLLM([*looping, ChatResult(content="总结")])
    stats = RunStats()
    events = await collect(Agent(llm, default_registry(), AgentConfig(max_steps=3)), [], "x", ctx, stats)
    assert events[-1].type == "final" and stats.hit_max_steps
    assert llm.calls[-1]["tool_choice"] == "none"


async def test_output_tool_emits_output_event(ctx):
    llm = FakeLLM([
        ChatResult(tool_calls=[call("present_match_report", '{"report": {"score": 70}}')]),
        ChatResult(content="匹配度 70"),
    ])
    events = await collect(Agent(llm, default_registry()), [], "x", ctx)
    out = [e for e in events if e.type == "output"]
    assert out and out[0].data["data"]["score"] == 70
