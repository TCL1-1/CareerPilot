# ADR-0006: 用「输出工具」承载结构化结果

- 状态：Accepted
- 日期：2026-12-10
- 阶段：1

## 背景

在 JD 解析（US-01）和简历-岗位匹配分析（US-02）场景中，Agent 既要向用户输出自然语言解释，又要产出符合 Pydantic Schema 的结构化字段，以便：
1. 前端 Vue 界面渲染成可视化卡片（岗位卡片、匹配度进度条）；
2. 评测框架按字段自动校验准确性（`structured_field_accuracy`）。

## 决策

引入两类「输出工具」（`is_output=True`）：`present_job_profile(profile: JobProfile)` 和 `present_match_report(report: MatchReport)`。

- Agent 在调用 `get_job` / `get_resume` 完成分析后，直接通过原生 Function Calling 调用输出工具；
- 工具注册中心用 Pydantic 校验入参，合法则写入 `ctx.outputs` 并通过 SSE `output` 事件推送给前端；若字段缺漏或类型错误，校验错误自动返回给模型触发自我修正；
- 输出工具之后，模型只需输出简短自然语言补充要点，避免在正文里重复全部字段。
- 在评测的「工具选择指标」中，过滤 `present_*` 前缀的输出工具，避免和业务工具混算。

## 备选方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| **输出工具（本方案）** | 复用原生 Function Calling 与 Pydantic 校验；自然语言与结构化数据天然分离；支持前端实时出卡片再流式吐总结 | 多消耗一次模型步数 |
| 让模型在正文中嵌 ` ```json ` 块，正则抽取 | 少一步调用 | 解析脆弱，容易被自然语言干扰；前端流式渲染时要隐藏裸 JSON |
| 回答完后再调一次 `response_format=json_schema` 抽取 | 主回答不受影响 | 额外多一次 LLM 调用，延迟和成本翻倍，且二次抽取可能与原文不一致 |

## 后果

- 正面：结构化输出与 UI 卡片、自动评测天然对齐；参数校验失败时模型可自动重填。
- 负面 / 风险：多一次 ReAct 步骤；如果 Prompt 没强调，模型可能忘记调用输出工具导致卡片缺失。
- 验证方式：阶段 1 评测集中的 `structured_field_accuracy` 与平均步数。
