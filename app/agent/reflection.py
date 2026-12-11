"""Lightweight Reflection (self-critique & grounding verification) for evidence-backed answers.

Checks whether a draft answer introduces ungrounded extrapolations, missing citations, or
fabricated resume facts compared to the tool results actually observed in the current turn.
Rewrites the answer ONLY when grounding issues are detected.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from app.llm import LLM, Usage, parse_json_object

log = logging.getLogger(__name__)

REFLECTION_PROMPT = """你是一个严格的事实核查与忠实度审校器（Reflection Critic）。
请对照「工具返回的原始材料」，检查「Agent 回答草稿」是否存在以下问题：
1. **无依据外推**：在材料未提及的情况下，擅自补充具体技术参数、数值阈值、额外原理细节、
   估算薪资或“面试加分点”（如未提及的毫秒/秒级阈值、算法特性、折算月薪）。
2. **简历编造**：改写简历时添加了原简历不存在的背景、数量、公司、成果或量化数字（允许使用 `[待补充：xx]` 占位符）。
3. **引用错误**：引用了工具材料中不存在的 `[doc_id]`，或与工具计算结果矛盾。

注意：
- 若用户问题本身要求“推理隐含要求/出面试题/模拟面试追问/给求职建议”，基于材料的合理分析与建议是允许的，
  只需确保不捏造具体参数、不歪曲材料事实。
- 必须保留原草稿中正确覆盖用户问题要点的全部有效内容，不要删掉正确要点或 `[doc_id]` 引用。

## 用户问题
{user_message}

## 已知用户偏好/上下文记忆
{user_facts}

## 工具返回的原始材料
{evidence}

## 已展示的结构化卡片
{outputs}

## Agent 回答草稿
{draft_answer}

只输出一个 JSON 对象，不要输出其他内容：
- 若草稿完全忠实、无须修改：{{"grounded": true, "issues": [], "revised_answer": ""}}
- 若发现问题，输出精简修正后的完整回答（删去无依据外推，保留全部有效要点与正确引用）：
{{"grounded": false, "issues": ["简短列出问题1", "..."], "revised_answer": "修正后的完整中文回答"}}"""


@dataclass
class ReflectionResult:
    grounded: bool = True
    issues: list[str] = field(default_factory=list)
    revised: bool = False
    revised_answer: str = ""
    usage: Usage = field(default_factory=Usage)


class GroundingReflector:
    """Self-critique pass verifying draft answers against gathered tool evidence."""

    def __init__(self, llm: LLM, *, max_evidence_chars: int = 10000):
        self.llm = llm
        self.max_evidence_chars = max_evidence_chars

    async def reflect(
        self,
        *,
        user_message: str,
        draft_answer: str,
        evidence: list[tuple[str, str]],
        outputs: list[dict[str, Any]] | None = None,
        user_facts: list[str] | None = None,
    ) -> ReflectionResult:
        if not draft_answer.strip() or not evidence:
            return ReflectionResult(grounded=True)

        ev_blocks = [f"[{name}] {body[:3500]}" for name, body in evidence]
        ev_text = "\n".join(ev_blocks)[:self.max_evidence_chars]
        out_text = json.dumps(outputs, ensure_ascii=False)[:3000] if outputs else "（无）"
        facts_text = "；".join(user_facts) if user_facts else "（无）"
        prompt = REFLECTION_PROMPT.format(
            user_message=user_message,
            user_facts=facts_text,
            evidence=ev_text,
            outputs=out_text,
            draft_answer=draft_answer,
        )
        try:
            res = await self.llm.chat([{"role": "user", "content": prompt}], temperature=0)
            parsed = parse_json_object(res.content)
            grounded = bool(parsed.get("grounded", True))
            issues = [str(x) for x in (parsed.get("issues") or []) if x]
            revised_ans = str(parsed.get("revised_answer") or "").strip()
            revised = (not grounded) and bool(revised_ans)
            return ReflectionResult(
                grounded=grounded,
                issues=issues,
                revised=revised,
                revised_answer=revised_ans if revised else "",
                usage=res.usage,
            )
        except Exception as e:  # noqa: BLE001 - reflection failure must never break user response
            log.warning("Reflection pass skipped due to error: %s", e)
            return ReflectionResult(grounded=True)
