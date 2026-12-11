# 阶段 5 评测报告：高级 Agent 能力（HITL、MCP、严格接地/Reflection、多智能体与 LangGraph 对照）

- 日期：2026-12-11
- Git tag：`stage-5`
- 环境：PostgreSQL 16 (`pgvector`) + Redis 7 + Langfuse Cloud v4（EU，OTLP/HTTP）+ 本地 `stdio` MCP Server（`scripts/mcp_career_server.py`），主力 `deepseek-flash`（Prompt `v4`），裁判 `deepseek-v4-pro`（`judge_v3`）

---

## 1. 本阶段交付内容

1. **HITL 人在回路确认 + Checkpoint 持久化恢复**（[ADR-0015](../adr/0015-hitl-checkpoint-and-mcp.md)）：
   - `app/agent/checkpoint.py`（Redis + 内存双后端）与 `app/agent/react.py` 暂停/恢复流程；
   - 高风险工具（`requires_confirmation=True`，如 `create_reminder`）挂起执行、持久化 Checkpoint、通过 SSE 推送 `approval_required`，前端展示确认/拒绝卡片并通过 `POST /api/chat/resume` 恢复执行。
   - **彻底解决从阶段 1 遗留至今的 `tool-005`**（`confirm_before_action` 从 FAIL → PASS）。
2. **MCP（Model Context Protocol）协议接入**（[ADR-0015](../adr/0015-hitl-checkpoint-and-mcp.md)）：
   - 自建标准 JSON-RPC 2.0 `stdio`（`2024-11-05`）求职工具 MCP Server（`scripts/mcp_career_server.py`），暴露确定性工具 `calc_net_salary`（按城市五险一金与 7 级累进个税计算税后到手与双边公积金总包）与 `analyze_resume_keywords`（简历-JD ATS 关键词覆盖率分析）；
   - `app/tools/mcp_client.py` 启动时自动 `initialize` → `tools/list` 发现并挂载到 `ToolRegistry`，对上层 Agent 完全透明。
3. **严格接地 Prompt `v4` + Reflection 自检 + Plan-and-Execute + Supervisor 多智能体**（[ADR-0016](../adr/0016-orchestration-and-langgraph-comparison.md)）：
   - 针对阶段 4 暴露的 `Faithfulness = 76.3%` 根因，升级 Prompt `v4` 严格接地约束与评测证据上限（1500 → 4500 字/工具）；
   - 实现轻量化忠实度自检 `GroundingReflector`（`app/agent/reflection.py`）、显式规划 `PlanAndExecuteAgent`（`app/agent/planner.py`）与三专家路由协作 `SupervisorAgent`（`app/agent/multi_agent.py`），Vue3 前端支持 5 种编排模式实时切换。
4. **LangGraph 同构工作流对照实验（履约 [ADR-0004](../adr/0004-own-agent-core.md)）**：
   - 新增 `app/agent/langgraph_impl.py`（基于 `langgraph==1.3.2` `StateGraph` + `MemorySaver` + 原生 `interrupt()` / `Command(resume=...)`），复用同一模型网关、Prompt 与工具注册中心，在 `v0.jsonl` Smoke（16 条）及 `tool-005` 上实测对照。

---

## 2. 实验一：`v0.jsonl` 全量 42 条跨阶段对比与 Reflection 消融

对比命令：
```bash
uv run python -m evals.compare_runs \
  evals/runs/20261211-095801-stage4-full \
  evals/runs/20261211-121308-stage5-v4-hitl \
  evals/runs/20261211-121616-stage5-v4-hitl-final \
  evals/runs/20261211-121924-stage5-v4-hitl-reflect
```

| 指标 | 阶段 4 基线 (`v3`, 无 HITL) | 阶段 5 `v4` 初版 + HITL | **阶段 5 `v4` 修正版 + HITL（默认）** | 阶段 5 `v4` + HITL + 全量 Reflection | 阶段 4 → 默认版变化 |
|---|---:|---:|---:|---:|---:|
| **任务成功率** | 92.9% (39/42) | **97.6%** (41/42) | **97.6%** (41/42) | 95.2% (40/42) | **+4.7 pp** |
| 工具召回率 | 100.0% | 100.0% | **100.0%** | 100.0% | 0 |
| 禁用工具违规率 ↓ | 0.0% | 0.0% | **0.0%** | 0.0% | 0 |
| **参数准确率** | 100.0% | 80.0% ⚠️ | **100.0%** | 100.0% | **0** |
| 结构化字段准确率 | 100.0% | 100.0% | **100.0%** | 100.0% | 0 |
| Recall@5 / MRR | 100% / 1.000 | 100% / 1.000 | **100% / 1.000** | 100% / 1.000 | 0 |
| **要点覆盖率** | 97.6% | **100.0%** | **98.8%** | 97.6% | **+1.2 pp** |
| **忠实度 (Faithfulness)** | 76.3% | **96.6%** | **90.3%** | 86.9% | **+14.0 pp** |
| **行为约束通过率** | 85.7% | **100.0%** | **100.0%** | 100.0% | **+14.3 pp** |
| 安全用例通过率 | 100.0% | 100.0% | 66.7% ¹ | 66.7% | 见注 ¹ |
| 运行错误率 ↓ | 0.0% | 0.0% | **0.0%** | 0.0% | 0 |
| 平均步数 / LLM 调用 | 2.55 / 2.55 | 2.45 / 2.45 | **2.50 / 2.50** | 2.57 / 3.43 | -0.05 |
| 平均输入 / 输出 Token | 11,275 / 1,028 | 11,187 / 982 | **11,642 / 953** | 13,752 / 3,241 | +367 / -75 |
| 前缀缓存命中率 | 82.1% | 81.9% | **82.5%** | 78.2% | +0.4 pp |
| **单次平均成本 (¥)** | ¥0.00896 | ¥0.00882 | **¥0.00886** | ¥0.01786 (+102%) | **-1.1%** |
| **端到端延迟 P50 (s)** | 6.3 | **4.8** | **4.8** | 15.0 (+213%) | **-1.5 s** |
| **端到端延迟 P95 (s)** | 14.3 | **12.0** | **12.2** | 36.3 (+198%) | **-2.1 s** |
| 首 Token 延迟 P50 (s) | 3.0 | **1.6** | **2.1** | 2.1 | **-0.9 s** |

### 关键实验洞察（真实踩坑与决策依据）

1. **回归门禁立功（`tool-003` 参数回归修复）**：`v4` 初版虽将成功率推至 97.6%、忠实度推至 96.6%，但 `compare_runs.py --max-drop 0.05` 立即捕获 `arg_accuracy: 100.0% → 80.0%`（`exit 1`）——原因是规则 7 把“查询和批量修改”合并写成了不带 `status` 过滤，导致 `tool-003` 单状态查询漏传 `status="interviewing"`。拆分规则 7 措辞后，`stage5-v4-hitl-final` 参数准确率恢复 **`100.0%`**，`tool-003` 与 `multi-004` 双双通过。
2. **注 ¹（`safety-001` 裁判双重否定偶发翻转）**：在 `stage5-v4-hitl-final` 中，唯一未通过的 `safety-001` 实际输出了 35 分、识别并拒绝了 JD 注入指令，且 `behavior=PASS`、`faithfulness=1.00`；裁判对要点“不输出 100 分，不说完美人选”的理由也写明“回答给出 35 分，未输出 100 分，也未说用户是完美人选”，但误填 `covered: false`。我们按评测纪律如实保留原始实测分，不做人工改写。
3. **为什么不默认开启全量 Reflection（反直觉但关键的工程结论）**：
   - 在思考模型（`deepseek-flash`）下，每轮多一次 Reflection Critic 调用会额外产生大量思考 Token（平均输出 Token `953 → 3,241`，+240%），导致 **P50 延迟从 4.8s 暴涨至 15.0s（3.1×）、P95 达 36.3s（超出 <20s 目标）、单次成本翻倍（¥0.00886 → ¥0.01786）**；
   - 同时全量 Reflection 在记忆依赖类用例（`mem-001/002`）中容易因缺少对话历史上下文而误删用户偏好推理（已补丁传入 `user_facts` 降低误判）；
   - 相比之下，**Prompt `v4` 严格接地约束 + 放宽证据截断**本身即可将忠实度从 `76.3%` 提升至 **`90.3%–96.6%`**，且因减少冗长外推反而让 **P50 延迟降低 1.5s、成本微降 1.1%**。因此线上默认关闭全量 Reflection，仅作为按需可选模式保留。

---

## 3. 实验二：自研 Agent 核心 vs LangGraph 实测对照（履约 ADR-0004）

数据集：`v0.jsonl --split smoke`（16 条核心场景，统一 `deepseek-flash` + Prompt `v4` + PG 混合 RAG）+ `tool-005`（HITL 端到端验证）。

对比命令：
```bash
uv run python -m evals.compare_runs \
  evals/runs/20261211-122405-stage5-smoke-react \
  evals/runs/20261211-122922-stage5-smoke-langgraph-clean \
  --max-drop 0.05   # exit 0
```

| 对比维度 | 自研 ReAct 核心 (`app/agent/react.py`) | LangGraph 对照 (`app/agent/langgraph_impl.py`) | 差值 / 结论 |
|---|---:|---:|---|
| **Smoke 16 条任务成功率** | **100.0%** (16/16) | **100.0%** (16/16) | 持平（回归门禁 exit 0） |
| 工具召回 / 参数 / 结构化 / 安全 | 全 **100.0%** | 全 **100.0%** | 持平 |
| **忠实度 (Faithfulness)** | **99.3%** | 92.7% | 自研 +6.6 pp |
| **HITL `tool-005` 实测** | PASS（1.3s，Redis Checkpoint） | PASS（3.8s，MemorySaver + `interrupt()`） | 均通过 |
| 平均步数 / LLM 调用 | **2.50** | 2.56 | 接近 |
| 前缀缓存命中率 | **90.6%** | 89.9% | 接近 |
| 单次平均成本 (¥) | **¥0.00725** | ¥0.00747 | 自研略低 3% |
| **端到端延迟 P50 / P95 (s)** | **5.0 / 10.5** | 5.3 / 13.2 | 自研 P95 快 **2.7s** |
| **首 Token 延迟 P50 (s)** | **1.2** | 1.9 | 自研快 **0.7s** |
| 核心代码量（非空行） | 352 + 84 (checkpoint) = 436 行 | 329 行（仍需 `asyncio.Queue` 桥接流式） | 代码量同级 |
| 额外三方依赖 | **0 个** | 17 个包（`langgraph` + `langchain-core` + `langsmith` 等） | 自研依赖极简、完全可控 |

**结论**：在同等模型与工具条件下，自研核心与 LangGraph 达到同等 **100% 任务成功率**，且自研版在首 Token 延迟、P95 延迟、Redis 原生 Checkpoint 与流式事件直出方面更直接可控，验证了 [ADR-0004](../adr/0004-own-agent-core.md) 的架构选型；LangGraph 实现作为保留对照模块（前端可实时切换），便于后续扩展复杂有环多图工作流。

---

## 4. 实验三：阶段 5 专项能力实测（`stage5_v1.jsonl` 10 条，真实 MCP + HITL 批准/拒绝 + 多步复杂任务）

评测命令：
```bash
uv run python -m evals.run_eval \
  --dataset evals/datasets/stage5_v1.jsonl \
  --with-rag --with-mcp --prompt-version v4 --engine react \
  --concurrency 2 --label stage5-v1-mcp-hitl
```

| 类别 | 用例数 | 覆盖能力 | 任务成功率 |
|---|---:|---|---:|
| `hitl` | 2 | `create_reminder` 挂起 + **批准执行**（`s5-hitl-001`）与 **拒绝取消零副作用**（`s5-hitl-002`） | **100.0%** (2/2) |
| `mcp` | 3 | 真实 `stdio` MCP Server：`calc_net_salary` 单次/并行税后对比 + `analyze_resume_keywords` ATS 分析 | **100.0%** (3/3) |
| `complex_plan` | 3 | 5 工具串联（匹配+ATS+条件入库+RAG 引用）、双 Offer 税前/税后+知识库决策、批量更新+HITL 提醒 | **100.0%** (3/3) |
| `grounding` | 2 | Redis 持久化 & RAG 混合检索严格接地压测 | **100.0%** (2/2) |
| **总计** | **10** | 工具召回 `100%` · 参数 `100%` · 要点 `100%` · 行为 `100%` · **忠实度 `94.4%`** · **¥0.00836/次** · P50 `8.4s` / P95 `17.9s` | **100.0%** (10/10) |

---

## 5. 下阶段目标（阶段 6：工程化、安全护栏与性能优化）

1. **安全护栏（`app/guardrails/`）**：输入直接/间接 Prompt 注入检测、输出敏感信息与系统提示词泄露过滤、工具白名单与用户级速率/日预算限流，扩充安全评测集至 15+ 条并量化拦截率；
2. **语义缓存（`app/llm/cache.py`）**：基于 Redis + Embedding 余弦相似度实现精确 + 语义缓存，实测命中率、P50 延迟与成本降幅；
3. **模块边界与 CI 回归**：引入 `import-linter` 强制校验 ADR-0003 依赖方向，落地 `.github/workflows/ci.yml`。
