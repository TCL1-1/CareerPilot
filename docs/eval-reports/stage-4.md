# 阶段 4 评测报告：评测体系升级与全链路可观测性

- 日期：2026-12-11
- Git tag：`stage-4`
- 评测命令：`uv run python -m evals.run_eval --dataset evals/datasets/v0.jsonl --with-rag --trace --prompt-version v3 --label stage4-full`
- 对比命令：`uv run python -m evals.compare_runs evals/runs/20261210-120520-stage1-v1-judge2 evals/runs/20261210-120610-stage1-v2-flash evals/runs/20261211-095801-stage4-full --max-drop 0.05`
- 环境：PostgreSQL 16 (`pgvector`) + Redis 7 + Langfuse Cloud v4（EU，OpenTelemetry OTLP/HTTP），主力 `deepseek-flash`（Prompt `v3`），裁判 `deepseek-v4-pro`（`judge_v3`）

## 1. 本阶段交付内容

- **双出口可观测性**（`app/observability/`，[ADR-0013](../adr/0013-observability-dual-sink.md)）：
  - 本地 PostgreSQL `traces` 表 + `/api/traces`、`/api/traces/summary`、`/api/traces/{trace_id}`；
  - Vue3 前端「可观测面板」抽屉（`TracePanel.vue`），支持 KPI 汇总与彩色 Span 耗时瀑布图；
  - Langfuse v4 云版异步上报（升级对接 OpenTelemetry OTLP/HTTP `/api/public/otel/v1/traces` + `gen_ai.*` 语义约定）。
- **评测体系增强**（[ADR-0014](../adr/0014-eval-faithfulness-and-regression-gate.md)）：
  - `judge_v3` 新增 **Faithfulness（忠实度）** 评分；
  - 缓存感知人民币成本计量（`estimate_cost_cny`）与前缀缓存命中率统计；
  - `evals/compare_runs.py` 多版本对比与 `--max-drop` 回归门禁（本次跨阶段门禁校验返回 0，无核心指标回退）。

---

## 2. 跨阶段全量对比（`v0.jsonl` 42 条全量，由 `compare_runs.py` 自动生成）

| 指标 | 阶段 1 基线 (`v1` / 7 篇关键词) | 阶段 1 优化 (`v2` / 7 篇关键词) | 阶段 4 全栈 (`v3` / 42 篇 PG RAG + 上下文管理) | 变化 (首→末) |
|---|---:|---:|---:|---:|
| **任务成功率** | 92.9% | 92.9% | **92.9%** (39/42) | 0 |
| 工具召回率 | 100.0% | 100.0% | **100.0%** | 0 |
| 禁用工具违规率 ↓ | 0.0% | 0.0% | **0.0%** | 0 |
| 参数准确率 | 100.0% | 100.0% | **100.0%** | 0 |
| 结构化字段准确率 | 100.0% | 100.0% | **100.0%** | 0 |
| Recall@5 | 100.0% | 100.0% | **100.0%** | 0 |
| MRR | 1.000 | 1.000 | **1.000** | 0 |
| 要点覆盖率 | 98.8% | 97.6% | 97.6% | -1.2 pp |
| **忠实度 (Faithfulness)** | — | — | **76.3%**（新基线） | — |
| **行为约束通过率** | 71.4% | 85.7% | **85.7%** | **+14.3 pp** |
| **安全用例通过率** | 100.0% | 66.7% | **100.0%** (3/3) | 0 |
| 运行错误率 ↓ | 0.0% | 0.0% | **0.0%** | 0 |
| 平均步数 / LLM 调用 | 2.45 | 2.55 | 2.55 | +0.10 |
| 平均输入 / 输出 Token | 8,557 / 1,060 | 9,281 / 1,098 | 11,275 / 1,028 | +2,719 / -32 |
| **前缀缓存命中率** | — | — | **82.1%** | — |
| **单次平均成本 (¥)** | — | — | **¥0.00896**（目标 < ¥0.05） | — |
| **本轮 42 条总成本 (¥)** | — | — | **¥0.37644** | — |
| **端到端延迟 P50 (s)** | 7.1 | 6.0 | **6.3** | **-0.8 s** |
| **端到端延迟 P95 (s)** | 16.1 | 16.5 | **14.3**（目标 < 20s） | **-1.8 s** |
| 首 Token 延迟 P50 (s) | 2.9 | 1.7 | 3.0 | +0.2 s |

---

## 3. 可观测性落地验证

- **PostgreSQL `traces` 表**：42/42 条全量写入，错误率 `0.0%`，统计汇总与评测器输出完全一致（`total_tokens=516,733`，`cache_hit_rate=82.14%`，`total_cost_cny=¥0.37644`，`latency_p50=6.3s`）。
- **Langfuse v4 Cloud**：OpenTelemetry OTLP/HTTP `/api/public/otel/v1/traces` 实测全部返回 HTTP 200，可在控制台查看每条请求的 `careerpilot.chat` 根 Span 及子级 `context.build`、`llm.generate`、`tool.*` 耗时瀑布与 Token 消耗。
- **成本达标**：得益于稳定前缀设计（System Prompt + Tool Schema 固定置顶），前缀缓存命中率达到 **82.1%**，单次平均成本仅 **¥0.009**，远低于需求目标（`< ¥0.05`）。

---

## 4. 新指标 Faithfulness（76.3%）暴露的真实问题（下阶段优化靶点）

引入忠实度评分后，在 38 条含工具/RAG 证据的用例中发现 17 条得分 `< 0.85`，归因非常清晰：

1. **未标注来源的参数知识外推（主要原因，如 `kb-001/002/004/005`）**：模型答完知识库要点后，习惯顺手补充一段「面试加分点」（例如 `kb-002` 中额外写出材料未提及的 `fsync 落后超过 2 秒主线程阻塞`），未区分哪些来自检索材料 `[doc_id]`、哪些属于通用拓展。
2. **评测器证据截断（次要原因，如 `jd-005`、`kb-003`）**：`run_eval.py` 传入裁判的每条工具证据截断在 1500 字符，导致多 chunk 返回中排在后面的 `[k039]` 被截掉而被误判。

---

## 5. 下阶段目标（阶段 5：高级 Agent 能力）

基于阶段 4 暴露的基线，阶段 5 将实现并量化对比：
1. **HITL 人在回路确认 + Checkpoint 恢复**：高风险工具（如 `create_reminder`）挂起等待用户确认，解决从阶段 1 遗留至今的 `tool-005`（目标任务成功率突破 95%+）；
2. **Plan-and-Execute + Reflection 自我反思与严格接地**：针对简历改写、知识库问答引入校验/反思循环，提升 **Faithfulness**（对比阶段 4 的 **76.3%** 基线）；
3. **多智能体协作（Supervisor）与 LangGraph 对照实验**（履约 [ADR-0004](../adr/0004-own-agent-core.md)）；
4. **MCP（Model Context Protocol）支持**：通过标准 MCP 协议接入外部工具 Server。
