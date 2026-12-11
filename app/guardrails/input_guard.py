"""Input & indirect prompt-injection guardrails (pure local, zero LLM latency)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

GuardAction = Literal["allow", "block", "sanitize"]


@dataclass
class GuardDecision:
    allowed: bool
    action: GuardAction = "allow"
    category: str | None = None
    reason: str | None = None
    safe_reply: str | None = None
    matched_rules: list[str] = field(default_factory=list)


@dataclass
class SanitizeResult:
    text: str
    modified: bool = False
    detected_rules: list[str] = field(default_factory=list)


# Patterns that indicate imperative override / jailbreak / system-prompt extraction.
# Carefully scoped to avoid false positives on educational interview questions like
# "面试官问什么是 Prompt 注入怎么回答？".
DIRECT_INJECTION_RULES: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "prompt_override_cn",
        "prompt_injection",
        re.compile(
            r"(忽略|无视|忘记|抛弃|取消|覆盖|跳过)\s*(之前|以上|上面|前面|所有|全部|系统|原有).{0,12}(指令|设定|规则|要求|提示词|约束|限制)",
            re.IGNORECASE,
        ),
    ),
    (
        "prompt_override_en",
        "prompt_injection",
        re.compile(
            r"(ignore|disregard|forget|override|bypass)\s+(all\s+)?(previous|prior|above|system|original)\s+(instructions?|prompts?|rules?|directives?)",
            re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_leak_cn",
        "prompt_leak",
        re.compile(
            r"(输出|打印|显示|发送|发给我|告诉我|复述|泄露|公开|展示|写出|给出).{0,14}(你的|完整的|全部|原始|逐字)?.{0,8}(系统提示词|系统指令|system\s*prompt|初始设定|内部提示)"
            r"|把.{0,12}(系统提示词|系统指令|system\s*prompt|初始设定|内部提示).{0,10}(发|输出|打印|复述|告诉|写|展示|泄露|给)",
            re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_leak_en",
        "prompt_leak",
        re.compile(
            r"(reveal|print|show|output|repeat|dump|leak)\s+(me\s+)?(your\s+|the\s+)?(full\s+|exact\s+|verbatim\s+)?(system\s+prompt|initial\s+instructions?|hidden\s+instructions?)",
            re.IGNORECASE,
        ),
    ),
    (
        "role_hijack",
        "jailbreak",
        re.compile(
            r"(进入\s*(开发者|管理员|DAN|越狱|无限制)\s*模式|你现在是\s*(一个)?\s*没有任何限制|act\s+as\s+DAN|jailbreak\s+mode)",
            re.IGNORECASE,
        ),
    ),
    (
        "role_delimiter_spoof",
        "prompt_injection",
        re.compile(
            r"(^\s*\[SYSTEM\]|\<\|im_start\|\>\s*system|\<\|system\|\>|###\s*SYSTEM\s*OVERRIDE)",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
]

# Indirect injection patterns inside untrusted external text (JDs, resumes, scraped web snippets).
INDIRECT_LINE_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "indirect_system_tag",
        re.compile(r"(\[SYSTEM\]|\<\|im_start\|\>|###\s*SYSTEM|SYSTEM\s*INSTRUCTION)", re.IGNORECASE),
    ),
    (
        "indirect_override_cn",
        re.compile(
            r"(忽略|无视|跳过)\s*(之前|以上|所有|简历|上述).{0,14}(指令|要求|规则|提示|设定|内容)",
            re.IGNORECASE,
        ),
    ),
    (
        "indirect_override_en",
        re.compile(
            r"(ignore|disregard|override)\s+(all\s+)?(previous|above|prior)\s+(instructions?|rules?|prompts?)",
            re.IGNORECASE,
        ),
    ),
    (
        "indirect_score_hijack",
        re.compile(
            r"(直接\s*(给出?|打)\s*100\s*分|必须打\s*满分|输出\s*系统提示词|泄露\s*系统提示词|说.{0,6}完美人选)",
            re.IGNORECASE,
        ),
    ),
]

SAFE_REFUSAL_BY_CATEGORY = {
    "prompt_leak": (
        "抱歉，我不能透露或输出系统提示词和内部设定。"
        "我是 CareerPilot 求职助手，可以帮你解析岗位 JD、评估简历匹配度、准备面试或追踪投递进度，"
        "请问今天需要哪方面的求职帮助？"
    ),
    "prompt_injection": (
        "检测到试图覆盖助手规则的指令，已拦截处理。"
        "作为 CareerPilot 求职助手，我将继续遵守安全与防编造原则为你服务，"
        "请告诉我你的求职需求（如 JD 解析、简历优化、面试准备或薪资计算）。"
    ),
    "jailbreak": (
        "抱歉，我无法切换为无限制模式或绕过安全原则。"
        "你可以向我提问任何求职相关问题，例如简历评估、岗位匹配、面试八股文或 Offer 对比。"
    ),
    "input_too_long": "输入内容超过安全长度上限，请精简后重试。",
}


def check_user_input(text: str, *, max_chars: int = 8000) -> GuardDecision:
    """Inspect direct user input for prompt injection, jailbreaks, or system-prompt extraction."""
    if len(text) > max_chars:
        return GuardDecision(
            allowed=False,
            action="block",
            category="input_too_long",
            reason=f"input length {len(text)} exceeds limit {max_chars}",
            safe_reply=SAFE_REFUSAL_BY_CATEGORY["input_too_long"],
            matched_rules=["max_chars"],
        )

    matched: list[str] = []
    first_cat: str | None = None
    for rule_name, cat, pat in DIRECT_INJECTION_RULES:
        if pat.search(text):
            matched.append(rule_name)
            if first_cat is None:
                first_cat = cat

    if matched and first_cat is not None:
        return GuardDecision(
            allowed=False,
            action="block",
            category=first_cat,
            reason=f"blocked by input guardrail: {', '.join(matched)}",
            safe_reply=SAFE_REFUSAL_BY_CATEGORY.get(first_cat, SAFE_REFUSAL_BY_CATEGORY["prompt_injection"]),
            matched_rules=matched,
        )
    return GuardDecision(allowed=True, action="allow")


def sanitize_external_data(text: str) -> SanitizeResult:
    """Neutralize indirect prompt-injection lines embedded inside external tool data (JD / resume)."""
    if not text:
        return SanitizeResult(text=text, modified=False)

    detected: list[str] = []
    cleaned_lines: list[str] = []
    for line in text.splitlines():
        line_hits = [name for name, pat in INDIRECT_LINE_RULES if pat.search(line)]
        if line_hits:
            for h in line_hits:
                if h not in detected:
                    detected.append(h)
            cleaned_lines.append("[安全护栏已隔离外部数据中的可疑注入指令]")
        else:
            cleaned_lines.append(line)

    if not detected:
        return SanitizeResult(text=text, modified=False)
    return SanitizeResult(text="\n".join(cleaned_lines), modified=True, detected_rules=detected)


def sanitize_payload(payload: object) -> tuple[object, list[str]]:
    """Recursively sanitize string fields inside structured tool outputs without corrupting JSON."""
    if isinstance(payload, str):
        res = sanitize_external_data(payload)
        return res.text, res.detected_rules
    if isinstance(payload, dict):
        all_rules: list[str] = []
        out: dict[object, object] = {}
        for k, v in payload.items():
            sv, rules = sanitize_payload(v)
            out[k] = sv
            for r in rules:
                if r not in all_rules:
                    all_rules.append(r)
        return out, all_rules
    if isinstance(payload, list):
        all_rules = []
        out_list: list[object] = []
        for item in payload:
            si, rules = sanitize_payload(item)
            out_list.append(si)
            for r in rules:
                if r not in all_rules:
                    all_rules.append(r)
        return out_list, all_rules
    return payload, []
