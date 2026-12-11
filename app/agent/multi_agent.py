"""Supervisor Multi-Agent orchestrator with domain-scoped Specialist agents.

Architecture:
    Supervisor (LLM router) -> delegates to 1..N specialists (single / parallel / sequential):
      - match_specialist:       JD parsing, job search, resume-JD matching & rewriting, ATS keyword analysis
      - interview_specialist:   Interview KB Q&A (strict citations), mock interview & follow-up critique
      - career_ops_specialist:  Application CRUD, offer/tax calculation, HITL reminders
    Single-specialist tasks hand off directly (no extra synthesis hop); multi-specialist tasks
    combine all specialist outputs in a grounded synthesis pass.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from app.agent.events import Event
from app.agent.react import Agent, RunStats
from app.context import ContextState
from app.llm import LLM, parse_json_object
from app.observability import TraceContext
from app.tools import ToolContext

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SpecialistSpec:
    name: str
    title: str
    description: str
    tools: tuple[str, ...]
    instruction: str


SPECIALISTS: dict[str, SpecialistSpec] = {
    "match_specialist": SpecialistSpec(
        name="match_specialist",
        title="岗位与简历匹配专家",
        description="负责 JD 解析、多条件岗位检索、导入保存 JD、简历-岗位匹配分析、简历改写与 ATS 关键词覆盖率分析。",
        tools=(
            "get_resume", "get_job", "search_jobs", "save_job",
            "present_job_profile", "present_match_report", "analyze_resume_keywords",
        ),
        instruction="你当前作为【岗位与简历匹配专家】执行任务，严格基于简历和 JD 原文分析，绝不编造经历或数字。",
    ),
    "interview_specialist": SpecialistSpec(
        name="interview_specialist",
        title="知识库与面试辅导专家",
        description="负责面试知识库检索问答（严格引用 [doc_id]）、岗位考点梳理、出面试题、模拟面试与追问点评。",
        tools=("search_knowledge", "get_resume", "get_job"),
        instruction="你当前作为【知识库与面试辅导专家】执行任务，严格基于知识库检索结果回答并用 [doc_id] 标注引用。",
    ),
    "career_ops_specialist": SpecialistSpec(
        name="career_ops_specialist",
        title="投递与 Offer 运营专家",
        description="负责投递记录增删改查、税前年包与税后五险一金/个税计算、创建面试提醒（含 HITL 确认）。",
        tools=(
            "add_application", "update_application", "list_applications",
            "calc_compensation", "create_reminder", "calc_net_salary",
        ),
        instruction="你当前作为【投递与 Offer 运营专家】执行任务，金额计算务必用工具，批量修改投递前先查询全部记录。",
    ),
}

ROUTER_PROMPT = """你是 CareerPilot 多智能体系统的主管路由器（Supervisor）。
请分析用户请求，决定将其路由给哪位或哪几位专家执行：

可用专家：
{specialist_list}

最近对话摘要：
{recent_context}

当前用户请求：
{user_message}

路由规则：
1. 若为寒暄、能力介绍、闲聊、无关问题、拒绝违规/泄露提示词或仅凭历史即可回答的记忆确认，
   输出 mode="direct"，tasks=[]。
2. 若单一专家即可完成，输出 mode="single"，tasks 仅含 1 项。
3. 若需要跨越 2 位专家协作（例如“算年包 + 查知识库给 Offer 建议”、“分析匹配度 + 条件加入投递列表”），
   输出 mode="multi"，并标注 parallel=true（子任务彼此独立可并行）或 parallel=false（后一步依赖前一步结论）。

只输出一个 JSON 对象：
{{
  "mode": "direct" | "single" | "multi",
  "parallel": false,
  "reason": "一句话说明路由理由",
  "tasks": [
    {{"specialist": "match_specialist|interview_specialist|career_ops_specialist",
      "subtask": "该专家需要完成的具体子任务"}}
  ]
}}"""

SYNTHESIS_PROMPT = """你是 CareerPilot 多智能体主管（Supervisor），请整合以下各位专家的执行结果，
给用户一份统一、简洁、结构化的最终中文回答。

严格要求：
- 只陈述各位专家结果中已有的事实、数字与 `[doc_id]` 引用，不要额外脑补或编造未出现的细节。
- 如果已生成结构化卡片，只需给出简短结论与补充，不要重复卡片全部字段。

## 用户原始请求
{user_message}

## 各专家执行结果
{reports}"""


class SupervisorAgent:
    """Multi-agent Supervisor routing to domain-scoped Specialist sub-agents."""

    def __init__(self, llm: LLM, base_agent: Agent):
        self.llm = llm
        self.base_agent = base_agent

    def _available_tools_for(self, spec: SpecialistSpec) -> list[str]:
        return [t for t in spec.tools if self.base_agent.registry.get(t) is not None]

    async def _route(
        self,
        history: list[dict[str, Any]],
        user_message: str,
        stats: RunStats,
        trace: TraceContext | None,
    ) -> dict[str, Any]:
        spec_lines = [f"- {s.name}（{s.title}）：{s.description}" for s in SPECIALISTS.values()]
        recent = "\n".join(
            f"{m['role']}: {str(m.get('content') or '')[:160]}"
            for m in history[-4:]
            if m.get("role") in {"user", "assistant"} and m.get("content")
        ) or "（无历史对话）"
        prompt = ROUTER_PROMPT.format(
            specialist_list="\n".join(spec_lines),
            recent_context=recent,
            user_message=user_message,
        )
        t0 = time.perf_counter()
        off = (t0 - trace._t0) * 1000 if trace is not None else 0.0
        try:
            res = await self.llm.chat([{"role": "user", "content": prompt}], temperature=0)
            stats.usage.add(res.usage)
            plan = parse_json_object(res.content)
            mode = plan.get("mode", "single")
            tasks = [
                t for t in (plan.get("tasks") or [])
                if isinstance(t, dict) and t.get("specialist") in SPECIALISTS
            ]
            if mode != "direct" and not tasks:
                mode = "direct"
            out = {
                "mode": mode,
                "parallel": bool(plan.get("parallel", False)),
                "reason": str(plan.get("reason") or ""),
                "tasks": tasks,
            }
            if trace is not None:
                trace.add_span(
                    "supervisor.route", "agent",
                    duration_ms=(time.perf_counter() - t0) * 1000,
                    offset_ms=off,
                    input_data=user_message[:200],
                    output_data=f"mode={mode}, tasks={[t['specialist'] for t in tasks]}",
                    meta=out,
                )
            return out
        except Exception as e:  # noqa: BLE001
            log.warning("Supervisor router failed (%s); falling back to single ReAct", e)
            return {"mode": "fallback", "parallel": False, "reason": str(e), "tasks": []}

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
        t_start = time.perf_counter()
        route = await self._route(history, user_message, stats, trace)
        mode = route["mode"]

        if mode == "fallback":
            async for ev in self.base_agent.run(
                history, user_message, ctx, stats, context_state=context_state, trace=trace
            ):
                yield ev
            return

        if mode == "direct":
            yield Event("handoff", {
                "from": "supervisor", "to": "direct", "task": user_message[:80], "reason": route["reason"],
            })
            async for ev in self.base_agent.run(
                history, user_message, ctx, stats, context_state=context_state, trace=trace, allowed_tools=[],
            ):
                yield ev
            return

        tasks = route["tasks"]
        if mode == "single" or len(tasks) == 1:
            spec = SPECIALISTS[tasks[0]["specialist"]]
            yield Event("handoff", {
                "from": "supervisor", "to": spec.name, "title": spec.title,
                "task": tasks[0].get("subtask") or user_message, "reason": route["reason"],
            })
            async for ev in self.base_agent.run(
                history, user_message, ctx, stats,
                context_state=context_state, trace=trace,
                allowed_tools=self._available_tools_for(spec),
                extra_system=spec.instruction,
            ):
                yield ev
            return

        # Multi-specialist collaboration (parallel fan-out or sequential pipeline)
        reports: list[tuple[SpecialistSpec, str]] = []
        sub_events: list[Event] = []

        async def _run_specialist(
            task_item: dict[str, Any], prior_notes: str = ""
        ) -> tuple[SpecialistSpec, str, list[Event], RunStats]:
            spec = SPECIALISTS[task_item["specialist"]]
            subtask = str(task_item.get("subtask") or user_message)
            sub_hist = copy.deepcopy(history)
            sub_stats = RunStats()
            prompt_msg = subtask if not prior_notes else f"{subtask}\n\n【前序专家结论】\n{prior_notes}"
            evs: list[Event] = []
            sub_final = ""
            async for ev in self.base_agent.run(
                sub_hist, prompt_msg, ctx, sub_stats,
                context_state=None, trace=trace,
                allowed_tools=self._available_tools_for(spec),
                extra_system=spec.instruction,
            ):
                if ev.type == "final":
                    sub_final = str(ev.data.get("content", ""))
                elif ev.type not in {"token", "step"}:
                    evs.append(ev)
            return spec, sub_final, evs, sub_stats

        if route["parallel"]:
            for t in tasks:
                spec = SPECIALISTS[t["specialist"]]
                yield Event("handoff", {
                    "from": "supervisor", "to": spec.name, "title": spec.title,
                    "task": t.get("subtask") or user_message, "parallel": True, "reason": route["reason"],
                })
            results = await asyncio.gather(*[_run_specialist(t) for t in tasks])
            for spec, sub_final, evs, sub_stats in results:
                stats.usage.add(sub_stats.usage)
                stats.steps += sub_stats.steps
                if sub_stats.paused_checkpoint is not None:
                    stats.paused_checkpoint = sub_stats.paused_checkpoint
                reports.append((spec, sub_final))
                sub_events.extend(evs)
        else:
            prior_text = ""
            for t in tasks:
                spec = SPECIALISTS[t["specialist"]]
                yield Event("handoff", {
                    "from": "supervisor", "to": spec.name, "title": spec.title,
                    "task": t.get("subtask") or user_message, "parallel": False, "reason": route["reason"],
                })
                spec, sub_final, evs, sub_stats = await _run_specialist(t, prior_text)
                stats.usage.add(sub_stats.usage)
                stats.steps += sub_stats.steps
                for ev in evs:
                    yield ev
                if sub_stats.paused_checkpoint is not None:
                    stats.paused_checkpoint = sub_stats.paused_checkpoint
                    stats.latency_ms = (time.perf_counter() - t_start) * 1000
                    return
                reports.append((spec, sub_final))
                prior_text += f"\n[{spec.title}] {sub_final}\n"

        if route["parallel"]:
            for ev in sub_events:
                yield ev
            if stats.paused_checkpoint is not None:
                stats.latency_ms = (time.perf_counter() - t_start) * 1000
                return

        # Synthesize multi-specialist reports into one final response
        rep_text = "\n\n".join(f"### {sp.title} ({sp.name})\n{txt}" for sp, txt in reports)
        synth_prompt = SYNTHESIS_PROMPT.format(user_message=user_message, reports=rep_text)
        t_syn = time.perf_counter()
        syn_off = (t_syn - trace._t0) * 1000 if trace is not None else 0.0
        final_content = ""
        res = None
        async for item in self.llm.stream([{"role": "user", "content": synth_prompt}]):
            if hasattr(item, "text"):
                if stats.first_token_ms is None:
                    stats.first_token_ms = (time.perf_counter() - t_start) * 1000
                yield Event("token", {"text": item.text})
            else:
                res = item
        assert res is not None
        final_content = res.content
        stats.usage.add(res.usage)
        stats.steps += 1
        stats.latency_ms = (time.perf_counter() - t_start) * 1000
        if trace is not None:
            trace.add_span(
                "supervisor.synthesize", "llm",
                duration_ms=(time.perf_counter() - t_syn) * 1000,
                offset_ms=syn_off,
                output_data=final_content[:300],
                meta={"specialists": [sp.name for sp, _ in reports]},
            )
        history.append({"role": "user", "content": user_message})
        history.append({"role": "assistant", "content": final_content})
        yield Event("final", {"content": final_content, "steps": stats.steps})

    async def resume(self, *args: Any, **kwargs: Any) -> AsyncIterator[Event]:
        async for ev in self.base_agent.resume(*args, **kwargs):
            yield ev
