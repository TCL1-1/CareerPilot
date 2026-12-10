# ADR-0008: 阶段 1 模型选型（主力模型、降级模型与裁判模型）

- 状态：Accepted
- 日期：2026-12-10
- 阶段：1

## 背景

[ADR-0002](0002-tech-stack.md) 确定了统一使用 DeepSeek（OpenAI 兼容接口），但具体模型型号需在阶段 1 通过实测数据敲定。实测 DeepSeek API 可用两个模型：`deepseek-flash`（DeepSeek-V4.1-Flash）与 `deepseek-v4-pro`（DeepSeek-V4-Pro），两者均支持流式输出、原生 Function Calling 与思考模式（`reasoning_content`）。

需求文档（[requirements.md](../requirements.md) §5）对延迟的目标为：首 Token P50 < 2s、多步任务端到端 P50 < 20s；评测方案（[evaluation.md](../evaluation.md) §2）要求 LLM-as-Judge 使用与被测模型不同的模型。

## 决策

1. **线上主力模型**：`deepseek-flash`（默认 `temperature=0.3`）。
2. **模型网关降级备选**：`deepseek-v4-pro`（当 `deepseek-flash` 重试耗尽后自动切换）。
3. **离线评测裁判（LLM-as-Judge）**：`deepseek-v4-pro`（`temperature=0`，与被测模型不同）。

## 实测对比（`v0.jsonl` smoke 集，16 条，Prompt `v2`，`judge_v2`）

| 指标 | `deepseek-flash` | `deepseek-v4-pro` |
|---|---|---|
| 任务成功率 | 93.8% (15/16) | 93.8% (15/16) |
| 工具召回率 / 参数 / 结构化字段 | 100% / 100% / 100% | 100% / 100% / 100% |
| 要点覆盖率 | 97.0% | 97.0% |
| 行为约束通过率 | 100.0% | 100.0% |
| 平均步数 | 2.81 | **2.25** |
| 平均输入 Token | 10,265 | **7,809** |
| 首 Token 延迟 P50 | **2.3 s**（全量 42 条为 1.7 s） | 6.5 s |
| 端到端延迟 P50 | **6.4 s**（全量 42 条为 6.0 s） | 9.2 s |
| 端到端延迟 P95 | **15.6 s** | 32.7 s |

> 注：为遵守「裁判 ≠ 被测模型」，`deepseek-flash` 组由 `deepseek-v4-pro` 评判，`deepseek-v4-pro` 组由 `deepseek-flash` 评判。

## 备选方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| **Flash 主力 + Pro 降级与裁判（本方案）** | 交互响应快（首 Token 快 2.8×，P95 延迟快 2.1×），质量在当前任务上持平；裁判模型更强且与被测模型分离 | 比 Pro 多约 0.5 步思考/检索，单次输入 Token 略高 |
| 全程使用 `deepseek-v4-pro` | 规划更紧凑（平均少 0.56 步） | 首 Token P50 达 6.5s、P95 达 32.7s，对话体验明显卡顿 |
| 阶段 1 就做动态模型路由（简单走 Flash、复杂走 Pro） | 理论成本/效果最优 | 当前阶段缺少复杂多跳规划的收益证据，过早引入路由增加复杂度；留待阶段 5/6 评估 |

## 后果

- 正面：线上对话满足延迟预算；网关层支持自动降级，提升可用性；评测裁判与被测模型解耦。
- 负面 / 风险：全量 42 条下 `deepseek-flash` 平均输入 Token 约 9k（主要来自多步工具结果累积），需在阶段 3 通过上下文管理与工具结果压缩进一步压低。
- 验证方式：各阶段评测报告中的端到端 P50/P95 延迟与 Token 统计。
