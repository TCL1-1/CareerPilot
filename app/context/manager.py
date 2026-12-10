"""Context management: exact token accounting, completed-turn tool folding, and sliding-window summary."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from app.llm import LLM

log = logging.getLogger(__name__)


@lru_cache
def _get_encoding():
    try:
        import tiktoken

        return tiktoken.get_encoding("cl100k_base")
    except Exception:  # noqa: BLE001 - offline fallback if BPE vocab cannot be fetched
        return None


def count_tokens(text: str) -> int:
    if not text:
        return 0
    enc = _get_encoding()
    if enc is not None:
        return len(enc.encode(text, disallowed_special=()))
    # Heuristic fallback (~0.7 tokens/CJK char, ~0.25 tokens/ASCII char)
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    non_ascii = len(text) - ascii_chars
    return max(1, int(non_ascii * 0.75 + ascii_chars / 4))


def count_message_tokens(msg: dict[str, Any]) -> int:
    total = 4  # per-message framing overhead
    if c := msg.get("content"):
        total += count_tokens(str(c))
    if r := msg.get("reasoning_content"):
        total += count_tokens(str(r))
    if tcs := msg.get("tool_calls"):
        total += count_tokens(json.dumps(tcs, ensure_ascii=False))
    return total


def count_messages_tokens(messages: list[dict[str, Any]]) -> int:
    return sum(count_message_tokens(m) for m in messages) + 2


@dataclass
class ContextBudget:
    max_context_tokens: int = 6000
    recent_turns: int = 4
    tool_fold_threshold_chars: int = 220
    fold_old_tools: bool = True
    enable_summary: bool = True


@dataclass
class ContextState:
    """Mutable compression state persisted alongside a session."""
    summary: str = ""
    summary_upto_turn: int = 0


@dataclass
class ContextStats:
    raw_tokens: int = 0
    managed_tokens: int = 0
    folded_tool_msgs: int = 0
    summarized_turns: int = 0

    @property
    def saved_tokens(self) -> int:
        return max(0, self.raw_tokens - self.managed_tokens)

    @property
    def reduction_ratio(self) -> float:
        return self.saved_tokens / self.raw_tokens if self.raw_tokens else 0.0


def split_turns(history: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group messages into atomic user turns so assistant(tool_calls) + tool* stay intact."""
    turns: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for m in history:
        if m.get("role") == "user" and cur:
            turns.append(cur)
            cur = [m]
        else:
            cur.append(m)
    if cur:
        turns.append(cur)
    return turns


def _summarize_tool_payload(tool_name: str, raw: str) -> str:
    """Build a compact 1-line pointer for a completed turn's verbose tool output."""
    hint = ""
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            if "job_id" in obj:
                hint = f"job_id={obj['job_id']}"
            elif "resume_id" in obj:
                hint = f"resume_id={obj['resume_id']}"
            elif "results" in obj and isinstance(obj["results"], list):
                ids = [r.get("doc_id") for r in obj["results"][:5] if isinstance(r, dict)]
                hint = f"doc_ids={ids}"
            elif "jobs" in obj and isinstance(obj["jobs"], list):
                ids = [j.get("job_id") for j in obj["jobs"][:5] if isinstance(j, dict)]
                hint = f"job_ids={ids}"
            elif "applications" in obj and isinstance(obj["applications"], list):
                hint = f"count={len(obj['applications'])}"
            elif "first_year_total" in obj:
                hint = f"first_year={obj['first_year_total']}, recurring={obj.get('recurring_annual_total')}"
            elif "error" in obj:
                hint = f"error={str(obj['error'])[:80]}"
    except Exception:  # noqa: BLE001
        pass
    suffix = f"({hint}) " if hint else ""
    return f"[已折叠历史工具结果 {tool_name}{suffix}：原长 {len(raw)} 字，关键信息已体现在该轮助手回复中]"


def fold_turn(turn: list[dict[str, Any]], threshold_chars: int) -> tuple[list[dict[str, Any]], int]:
    """Fold verbose tool messages and strip historical reasoning_content in a completed turn."""
    call_names: dict[str, str] = {}
    out: list[dict[str, Any]] = []
    folded = 0
    for m in turn:
        nm = dict(m)
        if nm.get("role") == "assistant":
            nm.pop("reasoning_content", None)  # only needed within the active tool-calling turn
            for tc in nm.get("tool_calls") or []:
                fn = tc.get("function") or {}
                if tc.get("id") and fn.get("name"):
                    call_names[tc["id"]] = fn["name"]
        elif nm.get("role") == "tool":
            content = str(nm.get("content") or "")
            if len(content) > threshold_chars:
                tname = call_names.get(nm.get("tool_call_id", ""), "tool")
                nm["content"] = _summarize_tool_payload(tname, content)
                folded += 1
        out.append(nm)
    return out, folded


_SUMMARY_PROMPT = (
    "你是对话上下文压缩助手。请将「已有摘要」与「新增历史对话」合并压缩成简洁的结构化中文摘要（不超过 350 字）。\n\n"
    "必须完整保留以下关键事实，绝对不能遗漏：\n"
    "1. 用户明确提到的求职偏好、目标城市、期望薪资、工作性质（实习/全职/兼职）、简历 ID 或个人背景；\n"
    "2. 讨论过的岗位 ID、公司名、匹配结论、薪资计算结果与投递状态变更；\n"
    "3. 模拟面试中问过的题目、用户回答的薄弱点或评分；\n"
    "4. 用户明确提出的要求或偏好变更（以最新说法为准，标明已更新）。\n\n"
    "不要复述礼貌寒暄或长篇通用科普。只输出压缩后的摘要正文。\n\n"
    "## 已有摘要\n{existing}\n\n"
    "## 新增历史对话\n{dialogue}\n"
)


def _format_turns_for_summary(turns: list[list[dict[str, Any]]]) -> str:
    lines: list[str] = []
    for idx, turn in enumerate(turns, 1):
        for m in turn:
            role = m.get("role")
            content = str(m.get("content") or "").strip()
            if role == "user" and content:
                lines.append(f"[Turn {idx} User] {content[:500]}")
            elif role == "assistant" and content:
                lines.append(f"[Turn {idx} Assistant] {content[:700]}")
    return "\n".join(lines)


def _extractive_fallback_summary(existing: str, turns: list[list[dict[str, Any]]]) -> str:
    """Deterministic fallback when no LLM is provided (e.g. unit tests or API failure)."""
    parts = [existing.strip()] if existing.strip() else []
    for turn in turns:
        u = next((str(m.get("content", ""))[:120] for m in turn if m.get("role") == "user"), "")
        a = ""
        for m in reversed(turn):
            if m.get("role") == "assistant" and m.get("content"):
                a = str(m["content"])[:160]
                break
        if u:
            parts.append(f"- 问：{u} / 答：{a}")
    return "\n".join(parts)[-1400:]


@dataclass
class ContextManager:
    llm: LLM | None = None
    budget: ContextBudget = field(default_factory=ContextBudget)

    async def build(
        self,
        system_prompt: str,
        history: list[dict[str, Any]],
        state: ContextState | None = None,
    ) -> tuple[list[dict[str, Any]], ContextStats]:
        """Build token-budgeted LLM messages from full history without mutating ``history``."""
        state = state if state is not None else ContextState()
        raw_messages = [{"role": "system", "content": system_prompt}, *history]
        raw_tokens = count_messages_tokens(raw_messages)

        turns = split_turns(history)
        if not turns:
            return raw_messages, ContextStats(raw_tokens=raw_tokens, managed_tokens=raw_tokens)

        # Layer 1: Fold verbose tool outputs in all completed turns (keep current/last turn intact)
        processed_turns: list[list[dict[str, Any]]] = []
        folded_count = 0
        for i, t in enumerate(turns):
            is_active_turn = i == len(turns) - 1
            if self.budget.fold_old_tools and not is_active_turn:
                ft, n = fold_turn(t, self.budget.tool_fold_threshold_chars)
                processed_turns.append(ft)
                folded_count += n
            else:
                processed_turns.append(t)

        # Check whether sliding-window summary is needed
        keep_n = max(1, self.budget.recent_turns)
        candidate = self._assemble(system_prompt, state.summary, processed_turns[state.summary_upto_turn:])
        candidate_tokens = count_messages_tokens(candidate)

        if (
            self.budget.enable_summary
            and candidate_tokens > self.budget.max_context_tokens
            and len(processed_turns) > keep_n
        ):
            target_upto = len(processed_turns) - keep_n
            if target_upto > state.summary_upto_turn:
                delta_turns = processed_turns[state.summary_upto_turn:target_upto]
                state.summary = await self._summarize(state.summary, delta_turns)
                state.summary_upto_turn = target_upto

        # Hard budget guard: if still above max_context_tokens, narrow recent window down to >= 1 turn
        start_turn = state.summary_upto_turn
        managed = self._assemble(system_prompt, state.summary, processed_turns[start_turn:])
        while (
            self.budget.enable_summary
            and count_messages_tokens(managed) > self.budget.max_context_tokens
            and start_turn < len(processed_turns) - 1
        ):
            extra = processed_turns[start_turn:start_turn + 1]
            state.summary = await self._summarize(state.summary, extra)
            start_turn += 1
            state.summary_upto_turn = start_turn
            managed = self._assemble(system_prompt, state.summary, processed_turns[start_turn:])

        managed_tokens = count_messages_tokens(managed)
        stats = ContextStats(
            raw_tokens=raw_tokens,
            managed_tokens=managed_tokens,
            folded_tool_msgs=folded_count,
            summarized_turns=state.summary_upto_turn,
        )
        return managed, stats

    @staticmethod
    def _assemble(system_prompt: str, summary: str, recent_turns: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
        sys_text = system_prompt
        if summary.strip():
            sys_text = f"{system_prompt}\n\n## 较早对话摘要（已压缩）\n{summary.strip()}"
        msgs: list[dict[str, Any]] = [{"role": "system", "content": sys_text}]
        for t in recent_turns:
            msgs.extend(t)
        return msgs

    async def _summarize(self, existing: str, delta_turns: list[list[dict[str, Any]]]) -> str:
        if self.llm is None:
            return _extractive_fallback_summary(existing, delta_turns)
        dialogue = _format_turns_for_summary(delta_turns)
        if not dialogue:
            return existing
        prompt = _SUMMARY_PROMPT.format(existing=existing.strip() or "（无）", dialogue=dialogue[:6000])
        try:
            res = await self.llm.chat([{"role": "user", "content": prompt}], temperature=0.0)
            text = res.content.strip()
            return text or _extractive_fallback_summary(existing, delta_turns)
        except Exception as e:  # noqa: BLE001
            log.warning("context summarization failed, falling back to extractive summary: %s", e)
            return _extractive_fallback_summary(existing, delta_turns)
