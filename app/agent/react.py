"""ReAct agent loop on top of native function calling (ADR-0004).

    guard:  input guardrail -> exact/semantic cache -> ReAct loop
    loop:   LLM(messages, tools) -> text | tool_calls
            safe tool_calls -> execute (parallel) -> sanitize indirect injections -> append results
            gated tool_calls (requires_confirmation=True) -> persist Checkpoint -> pause (HITL)
    resume: apply user approve/reject decisions -> execute approved tools -> continue loop
    stop:   output guardrail -> optional cache store -> final answer.
"""
from __future__ import annotations

import asyncio
import copy
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app import prompts
from app.agent.checkpoint import Checkpoint, CheckpointStore
from app.agent.events import Event
from app.context import ContextManager, ContextState, ContextStats
from app.guardrails import ToolPolicy, check_user_input, filter_output, sanitize_external_data
from app.llm import (
    LLM,
    ChatResult,
    Delta,
    SemanticCache,
    ToolCall,
    Usage,
    are_tools_cacheable,
    is_query_cacheable,
)
from app.observability import TraceContext, estimate_cost_cny
from app.tools import ToolContext, ToolRegistry

EXTERNAL_DATA_TOOLS = frozenset({"get_job", "get_resume", "search_knowledge", "save_job"})


@dataclass
class AgentConfig:
    max_steps: int = 8
    tool_timeout_s: float = 15.0
    tool_result_max_chars: int = 4000
    prompt_version: str = "v1"
    enable_hitl: bool = True
    enable_reflection: bool = False
    enable_guardrails: bool = True
    mask_output_pii: bool = True


@dataclass
class RunStats:
    steps: int = 0
    usage: Usage = field(default_factory=Usage)
    latency_ms: float = 0.0
    first_token_ms: float | None = None
    hit_max_steps: bool = False
    context: ContextStats = field(default_factory=ContextStats)
    paused_checkpoint: Checkpoint | None = None
    reflected: bool = False
    reflection_revised: bool = False
    guardrail_blocked: bool = False
    guardrail_flags: list[str] = field(default_factory=list)
    cache_hit: str | None = None
    cache_similarity: float | None = None


class Agent:
    def __init__(
        self,
        llm: LLM,
        registry: ToolRegistry,
        config: AgentConfig | None = None,
        context_manager: ContextManager | None = None,
        checkpoint_store: CheckpointStore | None = None,
        reflector: Any = None,
        tool_policy: ToolPolicy | None = None,
        semantic_cache: SemanticCache | None = None,
    ):
        self.llm = llm
        self.registry = registry
        self.cfg = config or AgentConfig()
        self.context_manager = context_manager
        self.checkpoint_store = checkpoint_store
        self.reflector = reflector
        self.tool_policy = tool_policy
        self.semantic_cache = semantic_cache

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
        *,
        allowed_tools: list[str] | None = None,
        extra_system: str | None = None,
    ) -> AsyncIterator[Event]:
        """Run one user turn. ``history`` (user/assistant/tool messages, no system) is extended in place."""
        stats = stats or RunStats()
        start = time.perf_counter()

        # 1. Input guardrail (direct prompt injection / jailbreak / prompt extraction)
        if self.cfg.enable_guardrails:
            dec = check_user_input(user_message)
            if not dec.allowed:
                reply = dec.safe_reply or "请求触发安全护栏，已拦截。"
                stats.guardrail_blocked = True
                stats.guardrail_flags.extend(dec.matched_rules)
                stats.latency_ms = (time.perf_counter() - start) * 1000
                stats.first_token_ms = stats.latency_ms
                history.append({"role": "user", "content": user_message})
                history.append({"role": "assistant", "content": reply})
                if trace is not None:
                    trace.add_span(
                        "guard.input", "agent",
                        duration_ms=stats.latency_ms,
                        status="blocked",
                        input_data=user_message[:200],
                        output_data=dec.reason or "",
                        meta={"category": dec.category, "rules": dec.matched_rules},
                    )
                yield Event("token", {"text": reply})
                yield Event("final", {"content": reply, "steps": 0, "blocked": True, "category": dec.category})
                return

        # 2. Two-tier Exact + Semantic cache lookup (stateless single-turn queries only)
        cacheable_turn = (
            self.semantic_cache is not None
            and allowed_tools is None
            and extra_system is None
            and is_query_cacheable(user_message, history_len=len(history), has_user_facts=bool(ctx.user_facts))
        )
        cache_scope = f"{self.cfg.prompt_version}"
        if cacheable_turn and self.semantic_cache is not None:
            hit = await self.semantic_cache.lookup(user_message, scope=cache_scope)
            if hit is not None:
                stats.cache_hit = hit.kind
                stats.cache_similarity = hit.similarity
                stats.latency_ms = (time.perf_counter() - start) * 1000
                stats.first_token_ms = stats.latency_ms
                history.append({"role": "user", "content": user_message})
                history.append({"role": "assistant", "content": hit.entry.answer})
                if trace is not None:
                    trace.add_span(
                        f"cache.{hit.kind}", "agent",
                        duration_ms=hit.lookup_ms,
                        input_data=user_message[:200],
                        output_data=f"similarity={hit.similarity}",
                        meta={"kind": hit.kind, "similarity": hit.similarity, "cached_query": hit.entry.query[:120]},
                    )
                for out in hit.entry.outputs:
                    ctx.outputs.append(out)
                    yield Event("output", out)
                yield Event("token", {"text": hit.entry.answer})
                yield Event("final", {
                    "content": hit.entry.answer,
                    "steps": 0,
                    "cache_hit": hit.kind,
                    "cache_similarity": hit.similarity,
                })
                return

        history.append({"role": "user", "content": user_message})
        async for ev in self._run_loop(
            history, ctx, stats, start=start, start_step=1, user_message=user_message,
            context_state=context_state, trace=trace, allowed_tools=allowed_tools, extra_system=extra_system,
            cacheable_turn=cacheable_turn, cache_scope=cache_scope,
        ):
            yield ev

    async def resume(
        self,
        checkpoint: Checkpoint,
        history: list[dict[str, Any]],
        ctx: ToolContext,
        *,
        approved: bool = True,
        decisions: dict[str, bool] | None = None,
        edited_arguments: dict[str, Any] | None = None,
        reason: str | None = None,
        stats: RunStats | None = None,
        context_state: ContextState | None = None,
        trace: TraceContext | None = None,
        allowed_tools: list[str] | None = None,
    ) -> AsyncIterator[Event]:
        """Resume a paused run after the user approves or rejects gated tool calls."""
        stats = stats or RunStats()
        stats.paused_checkpoint = None
        start = time.perf_counter()
        if not history:
            history.extend(copy.deepcopy(checkpoint.history))

        approved_calls: list[ToolCall] = []
        for pc in checkpoint.pending_calls:
            cid = pc["id"]
            cname = pc["name"]
            is_ok = decisions.get(cid, approved) if decisions is not None else approved
            yield Event("approval", {
                "checkpoint_id": checkpoint.checkpoint_id,
                "tool_call_id": cid,
                "name": cname,
                "approved": is_ok,
                "reason": reason,
            })
            if is_ok:
                raw_args = pc["arguments"]
                if edited_arguments is not None:
                    if cid in edited_arguments and isinstance(edited_arguments[cid], dict):
                        raw_args = json.dumps(edited_arguments[cid], ensure_ascii=False)
                    elif len(checkpoint.pending_calls) == 1:
                        raw_args = json.dumps(edited_arguments, ensure_ascii=False)
                approved_calls.append(ToolCall(cid, cname, raw_args))
            else:
                msg = reason or "用户拒绝执行此操作，请尊重用户决定并告知已取消，不要再次尝试调用该工具。"
                history.append({
                    "role": "tool",
                    "tool_call_id": cid,
                    "content": json.dumps({"rejected_by_user": True, "message": msg}, ensure_ascii=False),
                })
                if trace is not None:
                    trace.add_span(
                        f"tool.{cname}", "tool",
                        duration_ms=0.0,
                        status="rejected",
                        error=reason or "rejected_by_user",
                        input_data=pc["arguments"],
                    )
                yield Event("tool_result", {
                    "id": cid, "name": cname, "ok": False,
                    "error": reason or "用户已拒绝执行", "duration_ms": 0.0, "result": None,
                })

        if approved_calls:
            async for ev in self._execute_tools(approved_calls, history, ctx, stats, trace):
                yield ev

        if self.checkpoint_store is not None:
            self.checkpoint_store.delete(checkpoint.checkpoint_id)

        next_step = min(checkpoint.step + 1, self.cfg.max_steps)
        async for ev in self._run_loop(
            history, ctx, stats, start=start, start_step=next_step, user_message=checkpoint.user_message,
            context_state=context_state, trace=trace, allowed_tools=allowed_tools,
        ):
            yield ev

    async def _execute_tools(
        self,
        calls: list[ToolCall],
        history: list[dict[str, Any]],
        ctx: ToolContext,
        stats: RunStats,
        trace: TraceContext | None,
    ) -> AsyncIterator[Event]:
        n_outputs = len(ctx.outputs)
        t_tools_off = (time.perf_counter() - trace._t0) * 1000 if trace is not None else 0.0

        async def _run_one(c: ToolCall):
            if self.tool_policy is not None and not self.tool_policy.is_allowed(c.name):
                from app.tools import ToolResult

                stats.guardrail_flags.append(f"tool_denied:{c.name}")
                return ToolResult(c.name, False, None, 0.0, error=f"安全策略禁止调用工具 {c.name!r}")
            return await self.registry.call(c.name, c.arguments, ctx, self.cfg.tool_timeout_s)

        results = await asyncio.gather(*[_run_one(c) for c in calls])
        for c, r in zip(calls, results, strict=True):
            content = r.to_message_content(self.cfg.tool_result_max_chars)
            if self.cfg.enable_guardrails and r.ok and c.name in EXTERNAL_DATA_TOOLS:
                san = sanitize_external_data(content)
                if san.modified:
                    content = san.text
                    stats.guardrail_flags.extend(f"indirect:{rule}" for rule in san.detected_rules)
                    if trace is not None:
                        trace.add_span(
                            f"guard.indirect.{c.name}", "agent",
                            duration_ms=0.0,
                            status="sanitized",
                            meta={"tool": c.name, "rules": san.detected_rules},
                        )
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
            yield Event("tool_result", {
                "id": c.id, "name": c.name, "ok": r.ok, "error": r.error,
                "duration_ms": round(r.duration_ms, 1), "result": r.content,
            })
        for out in ctx.outputs[n_outputs:]:
            yield Event("output", out)

    def _effective_tool_names(self, allowed_tools: list[str] | None) -> list[str] | None:
        if self.tool_policy is None:
            return allowed_tools
        base = allowed_tools if allowed_tools is not None else list(self.registry.tools.keys())
        return self.tool_policy.filter_names(base)

    async def _run_loop(
        self,
        history: list[dict[str, Any]],
        ctx: ToolContext,
        stats: RunStats,
        *,
        start: float,
        start_step: int,
        user_message: str,
        context_state: ContextState | None = None,
        trace: TraceContext | None = None,
        allowed_tools: list[str] | None = None,
        extra_system: str | None = None,
        cacheable_turn: bool = False,
        cache_scope: str = "default",
    ) -> AsyncIterator[Event]:
        tools = self.registry.schemas(self._effective_tool_names(allowed_tools))
        turn_evidence: list[tuple[str, str]] = []
        turn_tools_used: list[str] = []
        start_outputs_len = len(ctx.outputs)
        last_model = ""

        for step in range(start_step, self.cfg.max_steps + 1):
            stats.steps = step
            yield Event("step", {"step": step})
            force_final = step == self.cfg.max_steps
            sys_prompt = self.system_prompt(ctx)
            if extra_system:
                sys_prompt = f"{sys_prompt}\n\n{extra_system}"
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
            if result.model:
                last_model = result.model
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
                final_content = result.content
                if self.cfg.enable_reflection and self.reflector is not None and turn_evidence:
                    t_ref = time.perf_counter()
                    ref_off = (t_ref - trace._t0) * 1000 if trace is not None else 0.0
                    ref_res = await self.reflector.reflect(
                        user_message=user_message,
                        draft_answer=final_content,
                        evidence=turn_evidence,
                        outputs=ctx.outputs,
                        user_facts=ctx.user_facts,
                    )
                    stats.usage.add(ref_res.usage)
                    stats.reflected = True
                    stats.reflection_revised = ref_res.revised
                    if trace is not None:
                        trace.add_span(
                            "agent.reflection", "agent",
                            duration_ms=(time.perf_counter() - t_ref) * 1000,
                            offset_ms=ref_off,
                            output_data=f"grounded={ref_res.grounded}, revised={ref_res.revised}",
                            meta={"grounded": ref_res.grounded, "issues": ref_res.issues, "revised": ref_res.revised},
                        )
                    yield Event("reflection", {
                        "grounded": ref_res.grounded,
                        "issues": ref_res.issues,
                        "revised": ref_res.revised,
                    })
                    if ref_res.revised and ref_res.revised_answer:
                        final_content = ref_res.revised_answer
                        history[-1] = {"role": "assistant", "content": final_content}

                # Output guardrail (system prompt leak / secret redaction / PII masking)
                if self.cfg.enable_guardrails and final_content:
                    og = filter_output(final_content, mask_pii=self.cfg.mask_output_pii)
                    if og.modified:
                        final_content = og.text
                        history[-1] = {"role": "assistant", "content": final_content}
                        stats.guardrail_flags.extend(og.flags)
                        if trace is not None:
                            trace.add_span(
                                "guard.output", "agent",
                                duration_ms=0.0,
                                status="filtered",
                                meta={"flags": og.flags, "leaked": og.leaked_system_prompt},
                            )

                # Populate semantic cache if turn is stateless and read-only
                if (
                    cacheable_turn
                    and self.semantic_cache is not None
                    and not force_final
                    and final_content.strip()
                    and are_tools_cacheable(turn_tools_used)
                ):
                    cost = estimate_cost_cny(
                        last_model or "deepseek-flash",
                        stats.usage.prompt_tokens,
                        stats.usage.completion_tokens,
                        stats.usage.cache_hit_tokens,
                    )
                    await self.semantic_cache.store(
                        user_message,
                        final_content,
                        scope=cache_scope,
                        outputs=ctx.outputs[start_outputs_len:],
                        tools_used=turn_tools_used,
                        prompt_tokens=stats.usage.prompt_tokens,
                        completion_tokens=stats.usage.completion_tokens,
                        cost_cny=cost,
                    )

                stats.hit_max_steps = force_final
                stats.latency_ms = (time.perf_counter() - start) * 1000
                yield Event("final", {"content": final_content, "steps": step})
                return

            for c in result.tool_calls:
                turn_tools_used.append(c.name)
                yield Event("tool_call", {"id": c.id, "name": c.name, "arguments": _safe_json(c.arguments)})

            safe_calls: list[ToolCall] = []
            gated_calls: list[ToolCall] = []
            for c in result.tool_calls:
                spec = self.registry.get(c.name)
                if self.cfg.enable_hitl and spec is not None and spec.requires_confirmation:
                    gated_calls.append(c)
                else:
                    safe_calls.append(c)

            if safe_calls:
                async for ev in self._execute_tools(safe_calls, history, ctx, stats, trace):
                    if ev.type == "tool_result" and ev.data.get("ok"):
                        tname = ev.data["name"]
                        if not tname.startswith("present_"):
                            turn_evidence.append((tname, json.dumps(ev.data["result"], ensure_ascii=False)))
                    yield ev

            if gated_calls:
                cp = Checkpoint.create(
                    session_id=ctx.session_id,
                    step=step,
                    pending_calls=[{"id": c.id, "name": c.name, "arguments": c.arguments} for c in gated_calls],
                    history=copy.deepcopy(history),
                    resume_id=ctx.resume_id,
                    user_message=user_message,
                    context_summary=context_state.summary if context_state else "",
                    context_summary_upto_turn=context_state.summary_upto_turn if context_state else 0,
                )
                if self.checkpoint_store is not None:
                    self.checkpoint_store.save(cp)
                stats.paused_checkpoint = cp
                stats.latency_ms = (time.perf_counter() - start) * 1000
                if trace is not None:
                    trace.add_span(
                        "hitl.pause", "agent",
                        duration_ms=0.0,
                        input_data=[c.name for c in gated_calls],
                        output_data=cp.checkpoint_id,
                        meta={"checkpoint_id": cp.checkpoint_id, "tools": [c.name for c in gated_calls]},
                    )
                yield Event("approval_required", {
                    "checkpoint_id": cp.checkpoint_id,
                    "step": step,
                    "tool_call_id": gated_calls[0].id,
                    "name": gated_calls[0].name,
                    "arguments": _safe_json(gated_calls[0].arguments),
                    "pending_calls": [
                        {"id": c.id, "name": c.name, "arguments": _safe_json(c.arguments)} for c in gated_calls
                    ],
                })
                return

        stats.latency_ms = (time.perf_counter() - start) * 1000  # unreachable in practice (forced final)


def _safe_json(s: str) -> Any:
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return s
