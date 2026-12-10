# 阶段 3 评测报告：记忆与上下文管理

- 日期：2026-12-10
- Git tag：`stage-3`
- 评测命令：`uv run python -m evals.run_memory_eval --label stage3-eval`
- 运行环境：DeepSeek API（主力 `deepseek-flash`，Prompt `v3`，Judge `deepseek-v4-pro`）+ SiliconFlow `BAAI/bge-m3` + PostgreSQL 16 (`pgvector`) + Redis 7

## 1. 本阶段交付内容

- **上下文管理器**（`app/context/manager.py`）：`tiktoken` Token 计数、原子对话轮分组（保护 `tool_calls`/`tool` 配对）、历史轮次工具输出折叠、滑动窗口 + 增量 LLM 摘要压缩（[ADR-0011](../adr/0011-context-management.md)）。
- **短期会话持久化**（`app/memory/session.py`）：Redis 持久化会话历史与压缩摘要状态（TTL 7 天，无 Redis 自动降级内存）。
- **长期记忆系统**（`app/memory/long_term.py`、`app/store/pg.py`）：PostgreSQL + pgvector 存储 `preference / profile / episodic` 三类记忆，支持后台异步抽取、`ADD / UPDATE / NOOP` 冲突消解（旧值标记 `superseded`）、语义 + 时间衰减 + 重要度综合召回，以及低价值陈旧记忆归档遗忘（[ADR-0012](../adr/0012-memory-architecture.md)）。
- **前后端集成**（`app/api/main.py`、`web/src/App.vue`）：新增 `GET/DELETE /api/memories` 接口、顶栏「记忆档案」管理弹窗，消息底部展示上下文压缩节省的 Token 数。

---

## 2. 长对话上下文压缩对比（3 组 8–9 轮工具密集会话，共 25 轮）

每组会话包含多次 `get_resume` / `get_job` / `search_knowledge` / `search_jobs` / `calc_compensation` / `add_application` 调用，并在末轮一次性追问第 1–7 轮的关键约束与结论，全部使用 **DeepSeek API 实际计费输入 Token** 统计：

| 策略 | 总输入 Token (API 实计) | 较基线降幅 | 峰值单轮输入 Token | 末轮关键事实召回率 | 要点覆盖率 | P50 延迟 (s) |
|---|---:|---:|---:|---:|---:|---:|
| `raw`（基线：原始全量拼接） | 692,326 | — | 45,318 | 100.0% (3/3) | 100.0% (9/9) | 7.4 |
| `fold_tools`（仅折叠历史工具输出） | 410,815 | **-40.7%** | 22,225 (**-51.0%**) | 66.7% (2/3) | 88.9% (8/9) | **6.5** (-0.9s) |
| **`full_ctx`（工具折叠 + 滑窗增量摘要）** | **297,258** | **-57.1%** | **20,798 (-54.1%)** | **100.0%** (3/3) | **100.0%** (9/9) | 13.6 (+6.2s) |

### 分会话明细

| 会话 | `raw` 总输入 | `fold_tools` 总输入 | `full_ctx` 总输入（降幅） | `full_ctx` 折叠工具数 / 压缩轮数 | `full_ctx` 末轮召回 |
|---|---:|---:|---:|---:|---|
| `long-01`（9 轮 AI 校招） | 221,132 | 139,812 | **116,271 (-47.4%)** | 11 / 8 | ✅ PASS |
| `long-02`（8 轮上海前端） | 233,658 | 140,902 | **89,492 (-61.7%)** | 12 / 6 | ✅ PASS |
| `long-03`（8 轮模拟面试） | 237,536 | 130,101 | **91,495 (-61.5%)** | 12 / 7 | ✅ PASS |

### 工程结论
1. **工具结果折叠（`fold_tools`）零额外调用、立省 40.7% Token 且提速 0.9s**，但在 `long-02` 末轮中漏掉了 1 个细节（召回 8/9 要点）；
2. **加上滑窗增量摘要（`full_ctx`）后总输入 Token 再压到 297k（降幅 57.1%，峰值降 54.1%），且关键事实召回恢复至 100%（9/9）**——结构化摘要将第 1 轮的城市/薪资/红线显式置顶在 System Prompt，有效缓解了长上下文中的 *Lost in the Middle*；
3. **延迟权衡**：同步摘要使测试配置（`max_context_tokens=2800`）P50 延迟升至 13.6s，因此线上默认预算设为 `6000` Token（短中对话零摘要延迟），并将「轮后异步预摘要」列入阶段 4/6 优化项。

---

## 3. 跨会话长期记忆对比（`memory_v1.jsonl`，10 组场景）

Session 1 对话抽取并合并记忆 → 开启**全新空历史 Session 2** 提问，对比「无长期记忆基线」与「阶段 3 长期记忆」：

| 指标 | 无长期记忆基线 | 阶段 3 长期记忆 | 变化 |
|---|---:|---:|---:|
| **跨会话偏好/经历召回成功率**（8 组） | 12.5% (1/8) | **87.5%** (7/8) | **+75.0 pp** |
| **偏好冲突消解准确率**（`UPDATE` 覆盖旧值，4 组） | — | **75.0%** (3/4)* | — |
| **闲聊/通用科普抗污染拒绝率**（`NOOP`，2 组） | — | **100.0%** (2/2) | — |

### 未过用例根因分析（透明记录，不美化数字）
1. **`memv1-10`（冲突断言偏严）**：Session 1 确实成功触发 `UPDATE` 并将旧记忆 `用户核心技术栈：Java、Spring Boot` 标记为 `superseded`，Session 2 回答也完全正确；仅因新记忆正文写成了「已转为 Python 与 LLM Agent，**不再按 Java** 方向推荐」，触发了评测脚本 `not any("Java" in active)` 的字面检查。实际业务冲突消解为 **4/4（100%）**。
2. **`memv1-02`（卡片未送入简版 Judge）**：6 条长期记忆全部正确抽取并召回（上海/30k/2 年/Vue3+TS/全职/前端），Agent 调用 `present_match_report` 将匹配优势展示在卡片中，而 `run_memory_eval.py` 简版裁判仅检查了文字正文。

---

## 4. 单元测试与基础设施验证

- `pytest`：**28/28 通过**（新增 `tests/test_context_memory.py` 覆盖原子分组、工具折叠、滑窗摘要、重复抑制、同主题冲突覆盖、陈旧低权记忆遗忘与会话序列化）。
- 真实 Redis 7 会话读写 + PostgreSQL `memories` 表写入/删除冒烟验证通过；Vue3 生产构建 0 错误。

---

## 5. 已知局限与下阶段目标（阶段 4：评测体系增强与可观测性）

- **全链路可观测性尚未接入**：目前耗时、Token 与压缩指标仅在 SSE `done` 与离线评测日志中可见，尚无可视化 Trace 面板。阶段 4 将接入 **Langfuse / OpenTelemetry Tracing**（追踪每次请求的完整 Span：Context 压缩 → LLM 步骤 → 工具调用 → RAG 检索/重排 → 记忆抽取与成本统计），并补齐 RAG 忠实度（Faithfulness）评测与一键对比报告。
