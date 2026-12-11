# ADR-0018: Redis 两级精确/语义缓存、import-linter 架构门禁与 CI 流水线

- 状态：Accepted
- 日期：2026-12-11
- 阶段：6

## 背景

1. 求职助手的高频流量高度集中在经典技术八股文与求职方法论（如 Redis 持久化、RAG 混合检索、TCP 握手、Offer 比较维度），不同用户或同一用户常以略有差异的口语重复提问，每次都走 RAG + LLM 既慢（3–6s）又花钱。
2. [ADR-0003](0003-modular-monolith.md) 定义了模块化单体的严格单向依赖边界，需要自动化工具在 CI 中强制守护，而非依赖人工 Code Review。

## 决策

### 1. Redis 两级精确 + 语义缓存（`app/llm/cache.py`）
- **依赖解耦**：将 `SemanticCache` 放在 `app/llm/`，通过依赖注入接收异步 `embed_fn` 回调（由 `app/api` 注入 `SiliconFlowClient.embed`），使 `app.llm` 保持零 `app.rag` 依赖，满足 ADR-0003。
- **两级查找**：
  - **Tier 1（精确缓存）**：规范化查询（去空白/大小写/末尾标点）后做 SHA-256，Redis `GET` 命中仅 **1.6–3.0 ms**，不触发 Embedding API；
  - **Tier 2（语义缓存）**：仅当精确未命中时计算 `BAAI/bge-m3` 向量并与 Redis Hash 中同 `prompt_version` 作用域条目计算余弦相似度，**默认阈值 `0.82`**（由实测分布决定：正样本 `0.837–0.941` vs 负样本最高 `0.700`）。
- **严格可缓存边界（防止脏命中）**：仅对无历史上下文、无个人 `user_facts`、且不含个人/变更关键词的独立问答查缓存；仅当本轮调用工具属于只读白名单 `{"search_knowledge", "get_job", "present_job_profile"}`（或无工具）时才写入缓存，杜绝跨用户数据串扰或跳过写操作。

### 2. 自动化架构边界与 CI 门禁
- 在 `pyproject.toml` 引入 `import-linter`，声明 3 项契约检查 `api → agent → tools → rag` 分层以及 `guardrails / llm / prompts / core` 独立性；
- 新增 `.github/workflows/ci.yml`：每次 push/PR 自动运行 `ruff` + `lint-imports` + `pytest` + Vue `vue-tsc & vite build`，并提供手动/定时触发的 Smoke 回归门禁。

## 备选方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| **Redis 精确 Hash + 注入式 bge-m3 语义缓存（本方案）** | 复用已有 Redis 与 SiliconFlow Embedding，零新组件、命中延迟 2–270ms、可缓存边界清晰 | 作用域内条目数过大时线性扫描余弦相似度会变慢（当前设 300 条上限 + FIFO 淘汰，足够个人/中小规模部署） |
| 引入 GPTCache / Redis Stack RediSearch 向量索引 | 百万级条目检索更快 | 需替换轻量 `redis:7-alpine`（128MB）为重型 Redis Stack 镜像，超出小内存服务器约束 |
| 仅做精确缓存 | 实现更简单 | 无法命中口语同义改写，命中率仅 25%（对比两级缓存 50%） |

## 后果

- 正面：在 24 条真实工作负载实测中（`threshold=0.82`），缓存命中率达到 **`50.0%`**（精确 6/6 + 语义改写 6/6）、负样本误撞率 **`0.0%`**，P50 延迟下降 **`53.2%`**（`3.79s → 1.77s`），Token 消耗下降 **`49.7%`**，API 成本下降 **`48.8%`**；`import-linter` 在 45 文件 112 条依赖上 **3 kept, 0 broken**。
- 负面 / 风险：知识库更新后需调用 `/api/cache/clear` 或等待 TTL（默认 24h）过期以刷新旧答案。
- 验证方式：`tests/test_stage6.py`、`uv run lint-imports` 与 [阶段 6 评测报告](../eval-reports/stage-6.md)。
