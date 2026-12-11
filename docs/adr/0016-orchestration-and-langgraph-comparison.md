# ADR-0016: 高级编排策略（严格接地 vs Reflection、Plan-Execute、Supervisor）与 LangGraph 对照结论

- 状态：Accepted
- 日期：2026-12-11
- 阶段：5

## 背景

1. 阶段 4 评测暴露出忠实度基线为 **76.3%**，需要验证「严格接地 Prompt `v4`」与「Reflection 自我反思」各自的真实收益与延迟/成本代价；
2. 复杂跨领域求职任务需要探索显式规划（Plan-and-Execute）与多角色分工（Supervisor 多智能体）；
3. 需履约 [ADR-0004](0004-own-agent-core.md)，用 `langgraph` 实现同一核心工作流，在相同模型、Prompt、工具与数据集上产出量化对照结论。

## 决策

1. **忠实度治理以 Prompt `v4` 严格接地为主，Reflection 默认关闭（按需开启）**：
   - 在 `v4.md.j2` 明确“只陈述工具返回材料中出现的事实与数字，禁止擅自补充未提及的参数阈值或面试加分点”，并修复评测器每工具 1500 字截断问题（放宽至 4500 字）；
   - 保留 `GroundingReflector`（`app/agent/reflection.py`，已支持注入 `user_facts` 避免误杀记忆偏好）作为可选配置 `AGENT_ENABLE_REFLECTION=false`，不作为线上默认必经链路。
2. **多编排模式共存、默认以自研 ReAct 为主路径**：
   - 统一 `run() / resume()` 事件流协议，支持 5 种模式切换：`react`（默认高速路径）、`auto`（启发式触发规划）、`plan`（显式 Plan-and-Execute）、`supervisor`（Supervisor 路由 + 匹配/面试/投递运营三专家并行/串行协作）、`langgraph`（对照实现）。
3. **继续以自研编排核心作为 CareerPilot 主架构（确认 ADR-0004）**：
   - 实测证明自研核心与 LangGraph 在 16 条 Smoke 用例上均达到 **100.0% 任务成功率**，且自研核心具备更低的延迟与零编排框架依赖；LangGraph 实现作为独立对照模块保留在 `app/agent/langgraph_impl.py`。

## 实测对比数据摘要

### A. 忠实度治理消融（`v0.jsonl` 全量 42 条，`deepseek-flash`）

| 方案 | 任务成功率 | 忠实度 | 行为约束 | P50 / P95 延迟 | 单次成本 | 结论 |
|---|---:|---:|---:|---:|---:|---|
| 阶段 4 基线 (`v3`) | 92.9% | 76.3% | 85.7% | 6.3s / 14.3s | ¥0.00896 | 外推严重、`tool-005` 失败 |
| **Prompt `v4` + HITL（默认）** | **97.6%** | **90.3%–96.6%** | **100.0%** | **4.8s / 12.2s** | **¥0.00886** | **最优性价比：提质且提速** |
| `v4` + HITL + 全量 Reflection | 95.2% | 86.9% | 100.0% | 15.0s / 36.3s | ¥0.01786 | 思考模型下延迟 3×、成本 2× |

### B. 自研 ReAct vs LangGraph 对照（`v0.jsonl` Smoke 16 条 + `tool-005`）

| 维度 | 自研 ReAct + Checkpoint | LangGraph (`StateGraph` + `MemorySaver` + `interrupt()`) |
|---|---|---|
| 任务成功率（16 条 Smoke） | **100.0%** | **100.0%** |
| 忠实度 | **99.3%** | 92.7% |
| HITL (`tool-005`) | PASS (1.3s) | PASS (3.8s) |
| P50 / P95 / 首 Token 延迟 | **5.0s / 10.5s / 1.2s** | 5.3s / 13.2s / 1.9s |
| 单次平均成本 | **¥0.00725** | ¥0.00747 |
| 核心代码量（非空行） | 436 行（含 Redis Checkpoint） | 329 行（仍需 `asyncio.Queue` 桥接流式输出） |
| 额外依赖 | **0** | 17 个包（`langgraph`/`langchain-core`/`langsmith` 等） |

## 备选方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| **自研为主 + LangGraph 对照 + 可选 Plan/Supervisor（本方案）** | 延迟最低、流式直出、Redis Checkpoint 原生支持、原理清晰又有实测对照 | 需维护统一 `Event` 协议适配多引擎 |
| 全面切换至 LangGraph | 社区生态广、内置 `interrupt()` 与图可视化 | 为兼容自定义 SSE 实时流式输出与思考模式回传反而需额外桥接层，依赖重且延迟略高 |
| 全量开启 Reflection Critic | 部分纯知识库题忠实度可再微升 | 在思考模型上引入 ~10s 额外延迟与 2× 成本，突破 20s P95 目标，且易误伤记忆依赖对话 |

## 后果

- 正面：用真实消融实验推翻了“无脑加 Reflection 必然更好”的直觉假设，并拿到完整的自研 vs LangGraph 量化对照数据，为简历与面试深挖提供硬核论据。
- 负面 / 风险：Prompt 规则增多后容易产生条文互相干扰（本次实测中 `v4` 规则 7 初版即导致 `tool-003` 参数回归，靠 `compare_runs.py --max-drop 0.05` 门禁及时捕获并修复），后续任何 Prompt 变更都必须过回归门禁。
- 验证方式：[阶段 5 评测报告](../eval-reports/stage-5.md) 与 `tests/test_stage5.py`。
