from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from app.context import (
    ContextBudget,
    ContextManager,
    ContextState,
    count_tokens,
    fold_turn,
    split_turns,
)
from app.llm import ChatResult
from app.memory import InMemoryMemoryBackend, InMemorySessionStore, MemoryManager, MemoryRecord, SessionData
from tests.conftest import FakeLLM


def test_split_turns_keeps_tool_pairs_atomic():
    history = [
        {"role": "user", "content": "看 jd001"},
        {"role": "assistant", "content": None, "reasoning_content": "thinking...",
         "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "get_job", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": json.dumps({"job_id": "jd001", "content": "x" * 600})},
        {"role": "assistant", "content": "解析完了"},
        {"role": "user", "content": "下一题"},
    ]
    turns = split_turns(history)
    assert len(turns) == 2
    assert [m["role"] for m in turns[0]] == ["user", "assistant", "tool", "assistant"]
    assert [m["role"] for m in turns[1]] == ["user"]

    folded, n = fold_turn(turns[0], threshold_chars=100)
    assert n == 1
    assert "reasoning_content" not in folded[1]
    assert "已折叠历史工具结果 get_job(job_id=jd001)" in folded[2]["content"]


async def test_context_manager_folds_old_tools_and_summarizes():
    long_doc = json.dumps({"job_id": "jd001", "content": "Python FastAPI RAG " * 120}, ensure_ascii=False)
    history = []
    for i in range(6):
        history.extend([
            {"role": "user", "content": f"第 {i + 1} 轮问题：聊聊岗位 jd001 和杭州期望"},
            {"role": "assistant", "content": None,
             "tool_calls": [{"id": f"c{i}", "type": "function",
                             "function": {"name": "get_job", "arguments": '{"job_id":"jd001"}'}}]},
            {"role": "tool", "tool_call_id": f"c{i}", "content": long_doc},
            {"role": "assistant", "content": f"第 {i + 1} 轮回复：岗位在杭州，要求 Python/FastAPI/RAG。" * 5},
        ])
    history.append({"role": "user", "content": "最后总结一下"})

    fake_llm = FakeLLM([ChatResult(content="用户目标杭州，关注 jd001（Python/FastAPI/RAG）。")])
    mgr = ContextManager(
        llm=fake_llm,
        budget=ContextBudget(max_context_tokens=500, recent_turns=2, fold_old_tools=True, enable_summary=True),
    )
    state = ContextState()
    msgs, stats = await mgr.build("你是 CareerPilot。", history, state)

    assert stats.folded_tool_msgs == 6
    assert stats.summarized_turns >= 4
    assert stats.saved_tokens > 0 and stats.reduction_ratio > 0.5
    assert "较早对话摘要" in msgs[0]["content"]
    assert "杭州" in msgs[0]["content"]
    # Active (last) turn preserved intact
    assert msgs[-1]["content"] == "最后总结一下"
    assert count_tokens("hello") >= 1


async def test_long_term_memory_conflict_resolution_and_forgetting():
    backend = InMemoryMemoryBackend()
    mgr = MemoryManager(backend)

    # Initial add
    res1 = await mgr.apply_actions("u1", [
        {"op": "ADD", "type": "preference", "topic": "期望城市", "content": "用户期望城市：杭州", "importance": 0.9},
        {"op": "ADD", "type": "episodic", "topic": "随口一提", "content": "提到看过某篇文章", "importance": 0.3},
    ])
    assert res1[0]["op"] == "ADD"
    old_id = res1[0]["id"]

    # Duplicate -> NOOP
    res_dup = await mgr.apply_actions("u1", [
        {"op": "ADD", "type": "preference", "topic": "期望城市", "content": "用户期望城市：杭州", "importance": 0.9},
    ])
    assert res_dup[0]["op"] == "NOOP"

    # Conflict on same topic (even if op='ADD') -> supersedes old memory!
    res_upd = await mgr.apply_actions("u1", [
        {"op": "ADD", "type": "preference", "topic": "期望城市", "content": "用户期望城市：上海", "importance": 0.9},
    ])
    assert res_upd[0]["op"] == "UPDATE" and res_upd[0]["superseded_id"] == old_id

    active = backend.list_memories("u1", status="active")
    assert any("上海" in m.content for m in active)
    assert not any("杭州" in m.content for m in active)
    superseded = backend.list_memories("u1", status="superseded")
    assert len(superseded) == 1 and "杭州" in superseded[0].content

    # Recall prioritizes updated Shanghai preference
    recalled = await mgr.recall("u1", "我的期望城市是哪里？", top_k=3)
    assert recalled[0].content == "用户期望城市：上海"

    # Forgetting: stale low-importance memory gets archived; fresh/important survives
    old_ep = next(m for m in active if m.mem_type == "episodic")
    old_ep.last_accessed_at = datetime.now(UTC) - timedelta(days=60)
    archived = mgr.decay_and_prune("u1", max_idle_days=45, min_importance=0.45)
    assert archived == 1
    assert len(backend.list_memories("u1", status="archived")) == 1
    assert len(backend.list_memories("u1", status="active")) == 1


async def test_memory_extract_and_consolidate_with_fake_llm():
    backend = InMemoryMemoryBackend([
        MemoryRecord(id=1, user_id="u1", mem_type="preference", key_topic="期望城市",
                     content="用户期望城市：杭州", importance=0.9),
    ])
    llm = FakeLLM([ChatResult(content=json.dumps({
        "actions": [{"op": "UPDATE", "target_id": 1, "type": "preference", "topic": "期望城市",
                     "content": "用户期望城市：上海", "importance": 0.9}]
    }, ensure_ascii=False))])
    mgr = MemoryManager(backend, llm=llm)
    actions = await mgr.extract_and_consolidate("u1", "我改主意了，想去上海工作", "好的，已更新为上海。")
    assert actions[0]["op"] == "UPDATE" and actions[0]["superseded_id"] == 1
    assert [m.content for m in backend.list_memories("u1", "active")] == ["用户期望城市：上海"]


def test_session_data_roundtrip():
    store = InMemorySessionStore()
    s = SessionData(session_id="s1", user_id="u1", resume_id="r001",
                    history=[{"role": "user", "content": "hi"}],
                    context_state=ContextState(summary="摘要", summary_upto_turn=3))
    raw = s.to_json()
    restored = SessionData.from_json(raw)
    store.save(restored)
    got = store.get("s1")
    assert got is not None and got.context_state.summary == "摘要" and got.context_state.summary_upto_turn == 3
