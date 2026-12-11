"""ReAct agent loop on top of native function calling (ADR-0004).

    loop:  LLM(messages, tools) -> text | tool_calls
           tool_calls -> execute (parallel) -> append results -> continue
    stop:  model answers without tool calls, or max_steps reached (then force a final answer).
"""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app import prompts
from app.agent.events import Event
from app.context import ContextManager, ContextState, ContextStats
from app.llm import LLM, ChatResult, Delta, Usage
from app.observability import TraceContext
from app.tools import ToolContext, ToolRegistry


@dataclass
class AgentConfig:
    max_steps: int = 8
    tool_timeout_s: float = 15.0
    tool_result_max_chars: int = 4000
    prompt_version: str = "v1"


@dataclass
class RunStats:
    steps: int = 0
    usage: Usage = field(default_factory=Usage)
    latency_ms: float = 0.0
    first_token_ms: float | None = None
    hit_max_steps: bool = False
    context: ContextStats = field(default_factory=ContextStats)


class Agent:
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

    def system_prompt(self, ctx: ToolContext) -> str:
        return prompts.render("system", self.cfg.prompt_version, today=date.today().isoformat(),
                              resume_id=ctx.resume_id, user_facts=ctx.user_facts)

    async def run(
        self,
        history: list[dict[str, Any]],
        user_message: str,
        ctx: ToolContext,
        stats: RunStats | None = None,
        context_state: ContextState | None = None,
        trace: TraceContext | None = None,
    ) -> AsyncIterator[Event]:
        """Run one user turn. ``history`` (user/assistant/tool messages, no system) is extended in place."""
        stats = stats or RunStats()
        start = time.perf_counter()
        history.append({"role": "user", "content": user_message})
        tools = self.registry.schemas()

        for step in range(1, self.cfg.max_steps + 1):
            stats.steps = step
            yield Event("step", {"step": step})
            force_final = step == self.cfg.max_steps
            sys_prompt = self.system_prompt(ctx)
            if self.context_manager is not None:
                if trace is not None:
                    with trace.span(f"context.build#s{step}", "context") as sp:
                        messages, ctx_stats = await self.context_manager.build(sys_prompt, history, context_state)
                        sp.meta.update({
                            "raw_tokens": ctx_stats.raw_tokens,
                            "managed_tokens": ctx_stats.managed_tokens,
                            "saved_tokens": ctx_stats.saved_tokens,
                            "folded_tools": ctx_stats.folded_tool_msgs,
                            "summarized_turns": ctx_stats.summarized_turns,
                        })
                else:
                    messages, ctx_stats = await self.context_manager.build(sys_prompt, history, context_state)
                stats.context = ctx_stats
            else:
                messages = [{"role": "system", "content": sys_prompt}, *history]

            result: ChatResult | None = None
            t_llm = time.perf_counter()
            llm_off = (t_llm - trace._t0) * 1000 if trace is not None else 0.0
            try:
                async for item in self.llm.stream(messages, tools, **({"tool_choice": "none"} if force_final else {})):
                    if isinstance(item, Delta):
                        if stats.first_token_ms is None:
                            stats.first_token_ms = (time.perf_counter() - start) * 1000
                        yield Event("token", {"text": item.text})
                    else:
                        result = item
            except Exception as e:  # noqa: BLE001
                if trace is not None:
                    trace.add_span(f"llm.generate#s{step}", "llm", duration_ms=(time.perf_counter() - t_llm) * 1000,
                                   offset_ms=llm_off, status="error", error=str(e))
                yield Event("error", {"message": f"LLM 调用失败：{e}"})
                return
            assert result is not None
            stats.usage.add(result.usage)
            if trace is not None:
                if result.model and not trace.model:
                    trace.model = result.model
                trace.add_span(
                    f"llm.generate#s{step}", "llm",
                    duration_ms=(time.perf_counter() - t_llm) * 1000,
                    offset_ms=llm_off,
                    output_data=result.content or f"tool_calls={[c.name for c in result.tool_calls]}",
                    meta={
                        "model": result.model,
                        "prompt_tokens": result.usage.prompt_tokens,
                        "completion_tokens": result.usage.completion_tokens,
                        "reasoning_tokens": result.usage.reasoning_tokens,
                        "cache_hit_tokens": result.usage.cache_hit_tokens,
                        "tool_calls": [c.name for c in result.tool_calls],
                    },
                )
            history.append(result.to_message())

            if not result.tool_calls:
                stats.hit_max_steps = force_final
                stats.latency_ms = (time.perf_counter() - start) * 1000
                yield Event("final", {"content": result.content, "steps": step})
                return

            for c in result.tool_calls:
                yield Event("tool_call", {"id": c.id, "name": c.name, "arguments": _safe_json(c.arguments)})
            n_outputs = len(ctx.outputs)
            t_tools_off = (time.perf_counter() - trace._t0) * 1000 if trace is not None else 0.0
            results = await asyncio.gather(*[
                self.registry.call(c.name, c.arguments, ctx, self.cfg.tool_timeout_s) for c in result.tool_calls
            ])
            for c, r in zip(result.tool_calls, results, strict=True):
                content = r.to_message_content(self.cfg.tool_result_max_chars)
                history.append({"role": "tool", "tool_call_id": c.id, "content": content})
                if trace is not None:
                    kind = "rag" if c.name in {"search_knowledge", "search_jobs"} else "tool"
                    trace.add_span(
                        f"tool.{c.name}", kind,
                        duration_ms=r.duration_ms,
                        offset_ms=t_tools_off,
                        status="ok" if r.ok else "error",
                        error=r.error,
                        input_data=c.arguments,
                        output_data=content[:300],
                    )
                yield Event("tool_result", {"id": c.id, "name": c.name, "ok": r.ok, "error": r.error,
                                            "duration_ms": round(r.duration_ms, 1), "result": r.content})
            for out in ctx.outputs[n_outputs:]:
                yield Event("output", out)

        stats.latency_ms = (time.perf_counter() - start) * 1000  # unreachable in practice (forced final)


def _safe_json(s: str) -> Any:
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return s
