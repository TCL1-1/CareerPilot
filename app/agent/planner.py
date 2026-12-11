"""Plan-and-Execute orchestrator layered cleanly on top of the ReAct Agent.

Flow:
    1. Planner generates a structured JSON plan (goal + 2-5 ordered sub-steps with tool hints).
    2. Emits ``Event("plan", ...)`` so the UI / tracer can visualize the execution roadmap.
    3. Executor runs the ReAct loop with the plan pinned in context, tracking step transitions
       via ``Event("plan_step", ...)`` while preserving parallel tool calls, HITL checkpoints,
       and optional Reflection.
"""
from __future__ import annotations

import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.agent.events import Event
from app.agent.react import Agent, RunStats
from app.context import ContextState
from app.llm import LLM, parse_json_object
from app.observability import TraceContext
from app.tools import ToolContext

log = logging.getLogger(__name__)

PLANNER_PROMPT = """你是 CareerPilot 的任务规划器（Planner）。
请将用户的求职请求拆解为 2–5 个清晰、可执行的子步骤，并标注每一步建议调用的工具（如无需工具则为 []）。

可用工具列表：
{tool_list}

当前上下文：
- 默认简历 ID：{resume_id}
- 已知用户偏好：{user_facts}

用户请求：
{user_message}

只输出一个 JSON 对象，不要输出其他内容：
{{
  "goal": "一句话概括最终目标",
  "steps": [
    {{"id": 1, "title": "简短步骤描述", "tools": ["tool_name"]}}
  ]
}}"""

COMPLEX_PATTERNS = re.compile(
    r"(如果|并且|同时|顺便|然后|分别|排序|比较|对比|综合|结合.*给|制定.*计划|梳理.*并|多个|两个|三个)"
)


def should_plan(user_message: str) -> bool:
    """Lightweight heuristic for ``mode='auto'``: plan only when the query looks multi-step."""
    text = user_message.strip()
    if len(text) >= 60 and COMPLEX_PATTERNS.search(text):
        return True
    return len(COMPLEX_PATTERNS.findall(text)) >= 2


@dataclass
class PlanStep:
    id: int
    title: str
    tools: list[str] = field(default_factory=list)
    status: str = "pending"


@dataclass
class ExecutionPlan:
    goal: str
    steps: list[PlanStep] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "steps": [{"id": s.id, "title": s.title, "tools": s.tools, "status": s.status} for s in self.steps],
        }

    def format_guidance(self) -> str:
        lines = [
            "## 执行计划（请严格按步骤完成，能并行的读取类工具尽量在同一步并行调用）",
            f"- 最终目标：{self.goal}",
        ]
        for s in self.steps:
            hint = f"（建议工具：{', '.join(s.tools)}）" if s.tools else "（综合分析/直接回复）"
            lines.append(f"{s.id}. {s.title} {hint}")
        return "\n".join(lines)


class PlanAndExecuteAgent:
    """Explicit Planner + ReAct Executor orchestrator."""

    def __init__(self, llm: LLM, executor: Agent, *, auto_only: bool = False):
        self.llm = llm
        self.executor = executor
        self.auto_only = auto_only

    async def make_plan(
        self,
        user_message: str,
        ctx: ToolContext,
        stats: RunStats,
        trace: TraceContext | None = None,
    ) -> ExecutionPlan | None:
        tool_lines = [
            f"- {name}: {spec.description.splitlines()[0][:80]}"
            for name, spec in self.executor.registry.tools.items()
        ]
        prompt = PLANNER_PROMPT.format(
            tool_list="\n".join(tool_lines),
            resume_id=ctx.resume_id or "无",
            user_facts="；".join(ctx.user_facts) if ctx.user_facts else "无",
            user_message=user_message,
        )
        t0 = time.perf_counter()
        off = (t0 - trace._t0) * 1000 if trace is not None else 0.0
        try:
            res = await self.llm.chat([{"role": "user", "content": prompt}], temperature=0)
            stats.usage.add(res.usage)
            data = parse_json_object(res.content)
            raw_steps = data.get("steps") or []
            steps = [
                PlanStep(
                    id=int(s.get("id", idx + 1)),
                    title=str(s.get("title") or f"步骤 {idx + 1}"),
                    tools=[str(t) for t in (s.get("tools") or [])],
                )
                for idx, s in enumerate(raw_steps[:6])
            ]
            if not steps:
                return None
            plan = ExecutionPlan(goal=str(data.get("goal") or user_message[:40]), steps=steps)
            if trace is not None:
                trace.add_span(
                    "agent.plan", "agent",
                    duration_ms=(time.perf_counter() - t0) * 1000,
                    offset_ms=off,
                    input_data=user_message[:200],
                    output_data=f"{len(steps)} steps: {[s.title for s in steps]}",
                    meta={"goal": plan.goal, "step_count": len(steps)},
                )
            return plan
        except Exception as e:  # noqa: BLE001 - fall back to direct ReAct cleanly
            log.warning("Planner failed (%s); falling back to ReAct", e)
            return None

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
        if self.auto_only and not should_plan(user_message):
            async for ev in self.executor.run(
                history, user_message, ctx, stats, context_state=context_state, trace=trace
            ):
                yield ev
            return

        plan = await self.make_plan(user_message, ctx, stats, trace)
        if plan is None:
            async for ev in self.executor.run(
                history, user_message, ctx, stats, context_state=context_state, trace=trace
            ):
                yield ev
            return

        yield Event("plan", plan.to_dict())
        active_idx = 0
        if plan.steps:
            plan.steps[0].status = "running"
            yield Event("plan_step", {"id": plan.steps[0].id, "title": plan.steps[0].title, "status": "running"})

        completed_tools: set[str] = set()
        async for ev in self.executor.run(
            history, user_message, ctx, stats,
            context_state=context_state, trace=trace, extra_system=plan.format_guidance(),
        ):
            yield ev
            if ev.type == "tool_result" and ev.data.get("ok"):
                completed_tools.add(ev.data["name"])
                # Advance plan steps whose hinted tools have been satisfied
                while active_idx < len(plan.steps):
                    st = plan.steps[active_idx]
                    if st.tools and any(t in completed_tools for t in st.tools):
                        st.status = "done"
                        yield Event("plan_step", {"id": st.id, "title": st.title, "status": "done"})
                        active_idx += 1
                        if active_idx < len(plan.steps):
                            nxt = plan.steps[active_idx]
                            nxt.status = "running"
                            yield Event("plan_step", {"id": nxt.id, "title": nxt.title, "status": "running"})
                    else:
                        break
            elif ev.type == "final":
                for st in plan.steps[active_idx:]:
                    if st.status != "done":
                        st.status = "done"
                        yield Event("plan_step", {"id": st.id, "title": st.title, "status": "done"})

    async def resume(self, *args: Any, **kwargs: Any) -> AsyncIterator[Event]:
        async for ev in self.executor.resume(*args, **kwargs):
            yield ev
