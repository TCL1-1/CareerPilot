# ADR-0014: 评测体系升级（忠实度 Faithfulness、成本计量与回归对比 CLI）

- 状态：Accepted
- 日期：2026-12-11
- 阶段：4

## 背景

阶段 1–3 的端到端评测覆盖了工具召回、参数、结构化字段、要点覆盖与安全行为，但缺少两个企业级 Agent 核心维度：
1. **RAG 忠实度（Faithfulness）**：模型答对要点的同时，是否夹带了知识库/JD/简历中不存在的“自由发挥”数字或结论；
2. **经济性与版本回归门禁**：单次对话真实人民币成本与前缀缓存命中率，以及在 CI 中自动对比基线与新版本防止指标回退。

## 决策

1. **升级裁判模板至 `judge_v3`**（`evals/prompts/judge_v3.md`）：对所有包含工具/RAG 检索证据的用例，额外输出 `faithfulness`（0.0–1.0 分及理由），衡量回答事实陈述对检索材料的忠实程度。
2. **引入成本与缓存指标**：在 `evals/run_eval.py` 中集成 `estimate_cost_cny`，按 `cache_hit_tokens` 与 `cache_miss_tokens` 分别计价，同时新增 `--trace` 参数支持评测过程直接落库 PG 与上报 Langfuse。
3. **新增多版本对比与回归门禁脚本**（`evals/compare_runs.py`）：支持任意多个 `summary.json` 并排输出 Markdown 差异表，并通过 `--max-drop` 在核心指标下跌超过阈值时返回非零退出码（供阶段 6 GitHub Actions CI 使用）。

## 备选方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| **自研 `judge_v3` + `compare_runs.py`（本方案）** | 与 CareerPilot 结构化卡片、工具轨迹深度契合；单次全量裁判仅增加少量输出 Token，可控可复现 | 需自己维护裁判 Prompt 版本 |
| 直接引入 RAGAS 框架 | 社区知名 | 强依赖 LangChain 生态、单条用例触发多次 LLM 拆句调用导致评测慢且贵，不支持 Agent 工具轨迹与卡片检查 |

## 后果

- 正面：首次测得全量 42 条忠实度基线为 **76.3%**，精准定位到两类待优化点：① 模型回答知识库问题时习惯补充未标注来源的教材拓展细节（将作为阶段 5 Reflection 与严格接地优化的直接靶点）；② `evidence` 截断上限（1500 字）可能切掉靠后的检索片段。
- 验证方式：`evals/compare_runs.py` 跨阶段对比输出与 [阶段 4 评测报告](../eval-reports/stage-4.md)。
