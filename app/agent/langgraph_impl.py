"""LangGraph reference implementation of CareerPilot's ReAct + HITL workflow (ADR-0004).

Uses the exact same ``LLMGateway``, ``ToolRegistry``, ``ContextManager``, and System Prompt
as the hand-written ``Agent`` so benchmark comparisons isolate orchestration overhead,
code ergonomics, and HITL checkpointing differences without confounding factors.

Graph topology:
    START -> llm_node -> (route_after_llm)
                           ├─ "end"       -> END
                           ├─ "hitl_gate" -> hitl_node [LangGraph interrupt()] -> tools_node -> llm_node
                           └─ "tools"     -> tools_node -> llm_node
"""
from __future__ import annotations

import asyncio
import copy
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any, Literal, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app import prompts
from app.agent.checkpoint import Checkpoint
from app.agent.events import Event
from app.agent.react import AgentConfig, RunStats
from app.context import ContextManager, ContextState
from app.llm import LLM, ChatResult, Delta, ToolCall
from app.observability import TraceContext
from app.tools import ToolContext, ToolRegistry


class GraphState(TypedDict):
    messages: list[dict[str, Any]]
    step: int
    pending_calls: list[dict[str, Any]]
    approved_calls: list[dict[str, Any]]
    final_content: str
    hit_max_steps: bool


class LangGraphAgent:
    """CareerPilot workflow built on LangGraph StateGraph + MemorySaver + interrupt()."""

    def __init__(
        self,
        llm: LLM,
        registry: ToolRegistry,
        config: AgentConfig | None = None,
        context_manager: ContextManager | None = None,
    ):
        self.llm = llm
        self.registry = registry
        self.cfg = config or AgentConfig()
        self.context_manager = context_manager
        self._saver = MemorySaver()
        self._threads: dict[str, str] = {}  # checkpoint_id -> langgraph thread_id

    def system_prompt(self, ctx: ToolContext) -> str:
        return prompts.render(
            "system", self.cfg.prompt_version, today=date.today().isoformat(),
            resume_id=ctx.resume_id, user_facts=ctx.user_facts,
        )

    def _compile_graph(
        self,
        ctx: ToolContext,
        stats: RunStats,
        start: float,
        queue: asyncio.Queue[Event | None],
        context_state: ContextState | None,
        trace: TraceContext | None,
    ):
        tools = self.registry.schemas()

        async def llm_node(state: GraphState) -> dict[str, Any]:
            step = state["step"] + 1
            stats.steps = step
            await queue.put(Event("step", {"step": step}))
            force_final = step >= self.cfg.max_steps
            sys_prompt = self.system_prompt(ctx)
            msgs = state["messages"]
            if self.context_manager is not None:
                built, ctx_stats = await self.context_manager.build(sys_prompt, msgs, context_state)
                stats.context = ctx_stats
            else:
                built = [{"role": "system", "content": sys_prompt}, *msgs]

            result: ChatResult | None = None
            t_llm = time.perf_counter()
            llm_off = (t_llm - trace._t0) * 1000 if trace is not None else 0.0
            async for item in self.llm.stream(built, tools, **({"tool_choice": "none"} if force_final else {})):
                if isinstance(item, Delta):
                    if stats.first_token_ms is None:
                        stats.first_token_ms = (time.perf_counter() - start) * 1000
                    await queue.put(Event("token", {"text": item.text}))
                else:
                    result = item
            assert result is not None
            stats.usage.add(result.usage)
            if trace is not None:
                if result.model and not trace.model:
                    trace.model = result.model
                trace.add_span(
                    f"lg.llm#s{step}", "llm",
                    duration_ms=(time.perf_counter() - t_llm) * 1000,
                    offset_ms=llm_off,
                    output_data=result.content or f"tool_calls={[c.name for c in result.tool_calls]}",
                    meta={
                        "engine": "langgraph",
                        "prompt_tokens": result.usage.prompt_tokens,
                        "completion_tokens": result.usage.completion_tokens,
                        "cache_hit_tokens": result.usage.cache_hit_tokens,
                    },
                )

            new_msgs = [*msgs, result.to_message()]
            if not result.tool_calls:
                return {
                    "messages": new_msgs,
                    "step": step,
                    "pending_calls": [],
                    "approved_calls": [],
                    "final_content": result.content,
                    "hit_max_steps": force_final,
                }

            pending = [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in result.tool_calls]
            for c in result.tool_calls:
                await queue.put(Event("tool_call", {"id": c.id, "name": c.name, "arguments": _safe_json(c.arguments)}))
            return {
                "messages": new_msgs,
                "step": step,
                "pending_calls": pending,
                "approved_calls": pending,
                "final_content": "",
                "hit_max_steps": False,
            }

        def route_after_llm(state: GraphState) -> Literal["end", "hitl_gate", "tools"]:
            pending = state.get("pending_calls") or []
            if not pending:
                return "end"
            if self.cfg.enable_hitl:
                for pc in pending:
                    spec = self.registry.get(pc["name"])
                    if spec is not None and spec.requires_confirmation:
                        return "hitl_gate"
            return "tools"

        async def hitl_node(state: GraphState) -> dict[str, Any]:
            pending = state["pending_calls"]
            gated = [
                pc for pc in pending
                if (spec := self.registry.get(pc["name"])) is not None and spec.requires_confirmation
            ]
            # Native LangGraph interrupt suspends graph execution and checkpoints state in MemorySaver
            decision = interrupt({
                "step": state["step"],
                "pending_calls": gated,
            })
            approved = bool(decision.get("approved", True)) if isinstance(decision, dict) else bool(decision)
            reason = decision.get("reason") if isinstance(decision, dict) else None
            msgs = list(state["messages"])
            to_run: list[dict[str, Any]] = []
            for pc in pending:
                spec = self.registry.get(pc["name"])
                is_gated = spec is not None and spec.requires_confirmation
                if not is_gated:
                    to_run.append(pc)
                    continue
                await queue.put(Event("approval", {
                    "checkpoint_id": decision.get("checkpoint_id", "") if isinstance(decision, dict) else "",
                    "tool_call_id": pc["id"],
                    "name": pc["name"],
                    "approved": approved,
                    "reason": reason,
                }))
                if approved:
                    to_run.append(pc)
                else:
                    msgs.append({
                        "role": "tool",
                        "tool_call_id": pc["id"],
                        "content": json.dumps({"rejected_by_user": True, "message": reason or "用户已拒绝执行"},
                                              ensure_ascii=False),
                    })
                    await queue.put(Event("tool_result", {
                        "id": pc["id"], "name": pc["name"], "ok": False,
                        "error": reason or "用户已拒绝执行", "duration_ms": 0.0, "result": None,
                    }))
            return {"messages": msgs, "approved_calls": to_run}

        async def tools_node(state: GraphState) -> dict[str, Any]:
            calls = [ToolCall(c["id"], c["name"], c["arguments"]) for c in state.get("approved_calls") or []]
            if not calls:
                return {"pending_calls": [], "approved_calls": []}
            msgs = list(state["messages"])
            n_outputs = len(ctx.outputs)
            results = await asyncio.gather(*[
                self.registry.call(c.name, c.arguments, ctx, self.cfg.tool_timeout_s) for c in calls
            ])
            for c, r in zip(calls, results, strict=True):
                content = r.to_message_content(self.cfg.tool_result_max_chars)
                msgs.append({"role": "tool", "tool_call_id": c.id, "content": content})
                if trace is not None:
                    kind = "rag" if c.name in {"search_knowledge", "search_jobs"} else "tool"
                    trace.add_span(f"lg.tool.{c.name}", kind, duration_ms=r.duration_ms,
                                   status="ok" if r.ok else "error", error=r.error)
                await queue.put(Event("tool_result", {
                    "id": c.id, "name": c.name, "ok": r.ok, "error": r.error,
                    "duration_ms": round(r.duration_ms, 1), "result": r.content,
                }))
            for out in ctx.outputs[n_outputs:]:
                await queue.put(Event("output", out))
            return {"messages": msgs, "pending_calls": [], "approved_calls": []}

        builder = StateGraph(GraphState)
        builder.add_node("llm", llm_node)
        builder.add_node("hitl", hitl_node)
        builder.add_node("tools", tools_node)
        builder.add_edge(START, "llm")
        builder.add_conditional_edges("llm", route_after_llm, {"end": END, "hitl_gate": "hitl", "tools": "tools"})
        builder.add_edge("hitl", "tools")
        builder.add_edge("tools", "llm")
        return builder.compile(checkpointer=self._saver)

    async def _stream_graph(
        self,
        graph: Any,
        graph_input: Any,
        thread_id: str,
        history: list[dict[str, Any]],
        ctx: ToolContext,
        user_message: str,
        stats: RunStats,
        start: float,
        queue: asyncio.Queue[Event | None],
    ) -> AsyncIterator[Event]:
        result_holder: dict[str, Any] = {}
        err_holder: list[Exception] = []

        async def _runner() -> None:
            try:
                res = await graph.ainvoke(graph_input, config={"configurable": {"thread_id": thread_id}})
                result_holder["res"] = res
            except Exception as e:  # noqa: BLE001
                err_holder.append(e)
            finally:
                await queue.put(None)

        task = asyncio.create_task(_runner())
        while True:
            ev = await queue.get()
            if ev is None:
                break
            yield ev
        await task

        if err_holder:
            yield Event("error", {"message": f"LangGraph 调用失败：{err_holder[0]}"})
            return

        res = result_holder["res"]
        if isinstance(res, dict) and res.get("messages"):
            history[:] = list(res["messages"])

        if isinstance(res, dict) and res.get("__interrupt__"):
            intr = res["__interrupt__"][0]
            payload = intr.value if hasattr(intr, "value") else intr
            gated = payload.get("pending_calls") or []
            cp = Checkpoint.create(
                session_id=ctx.session_id,
                step=int(payload.get("step", stats.steps)),
                pending_calls=gated,
                history=copy.deepcopy(history),
                resume_id=ctx.resume_id,
                user_message=user_message,
            )
            self._threads[cp.checkpoint_id] = thread_id
            stats.paused_checkpoint = cp
            stats.latency_ms = (time.perf_counter() - start) * 1000
            yield Event("approval_required", {
                "checkpoint_id": cp.checkpoint_id,
                "step": cp.step,
                "tool_call_id": gated[0]["id"] if gated else "",
                "name": gated[0]["name"] if gated else "",
                "arguments": _safe_json(gated[0]["arguments"]) if gated else {},
                "pending_calls": [
                    {"id": c["id"], "name": c["name"], "arguments": _safe_json(c["arguments"])} for c in gated
                ],
            })
            return

        stats.hit_max_steps = bool(res.get("hit_max_steps"))
        stats.latency_ms = (time.perf_counter() - start) * 1000
        yield Event("final", {"content": res.get("final_content", ""), "steps": stats.steps})

    async def run(
        self,
        history: list[dict[str, Any]],
        user_message: str,
        ctx: ToolContext,
        stats: RunStats | None = None,
        context_state: ContextState | None = None,
        trace: TraceContext | None = None,
    ) -> AsyncIterator[Event]:
        stats = stats or RunStats()
        start = time.perf_counter()
        history.append({"role": "user", "content": user_message})
        queue: asyncio.Queue[Event | None] = asyncio.Queue()
        graph = self._compile_graph(ctx, stats, start, queue, context_state, trace)
        thread_id = f"{ctx.session_id}_{uuid.uuid4().hex[:8]}"
        init_state: GraphState = {
            "messages": copy.deepcopy(history),
            "step": 0,
            "pending_calls": [],
            "approved_calls": [],
            "final_content": "",
            "hit_max_steps": False,
        }
        async for ev in self._stream_graph(
            graph, init_state, thread_id, history, ctx, user_message, stats, start, queue
        ):
            yield ev

    async def resume(
        self,
        checkpoint: Checkpoint,
        history: list[dict[str, Any]],
        ctx: ToolContext,
        *,
        approved: bool = True,
        reason: str | None = None,
        stats: RunStats | None = None,
        context_state: ContextState | None = None,
        trace: TraceContext | None = None,
    ) -> AsyncIterator[Event]:
        stats = stats or RunStats()
        stats.paused_checkpoint = None
        start = time.perf_counter()
        thread_id = self._threads.pop(checkpoint.checkpoint_id, ctx.session_id)
        queue: asyncio.Queue[Event | None] = asyncio.Queue()
        graph = self._compile_graph(ctx, stats, start, queue, context_state, trace)
        cmd = Command(resume={"approved": approved, "reason": reason, "checkpoint_id": checkpoint.checkpoint_id})
        async for ev in self._stream_graph(
            graph, cmd, thread_id, history, ctx, checkpoint.user_message, stats, start, queue
        ):
            yield ev


def _safe_json(s: str) -> Any:
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return s
