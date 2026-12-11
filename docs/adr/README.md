# 架构决策记录（ADR）

每个重要决策一篇，格式：**背景 → 决策 → 备选方案 → 后果**。决策被推翻时不删除原文，新建 ADR 并将旧的标记为 `Superseded`。

| 编号 | 标题 | 状态 | 阶段 |
|---|---|---|---|
| [0001](0001-product-and-naming.md) | 选择求职助手方向，命名 CareerPilot | Accepted | 0 |
| [0002](0002-tech-stack.md) | 技术栈选型 | Accepted | 0 |
| [0003](0003-modular-monolith.md) | 采用模块化单体而非微服务 | Accepted | 0 |
| [0004](0004-own-agent-core.md) | 自研 Agent 核心，LangGraph 作为对照 | Accepted | 0 |
| [0005](0005-eval-driven-fixtures.md) | 评测驱动开发 + 基于夹具的评测集 | Accepted | 0 |
| [0006](0006-structured-output-tools.md) | 用「输出工具」承载结构化结果 | Accepted | 1 |
| [0007](0007-stage1-storage-boundary.md) | 阶段 1 使用内存/文件存储，通过仓储接口隔离 | Accepted | 1 |
| [0008](0008-model-selection.md) | 阶段 1 模型选型（主力模型、降级模型与裁判模型） | Accepted | 1 |
| [0009](0009-rag-architecture.md) | RAG 链路选型（切块、混合检索、Rerank、Query 改写与增量索引） | Accepted | 2 |
| [0010](0010-resume-upload-and-job-search.md) | 合规岗位数据方案与多条件前置过滤混合检索 | Accepted | 2 |
| [0011](0011-context-management.md) | 上下文管理策略（原子轮分组、工具结果折叠与滑窗增量摘要） | Accepted | 3 |
| [0012](0012-memory-architecture.md) | 短期（Redis）与长期（PostgreSQL + pgvector）分层记忆架构 | Accepted | 3 |
| [0013](0013-observability-dual-sink.md) | 双出口可观测性架构（本地 PostgreSQL 瀑布 + Langfuse v4 OTLP/HTTP） | Accepted | 4 |
| [0014](0014-eval-faithfulness-and-regression-gate.md) | 评测体系升级（忠实度 Faithfulness、成本计量与回归对比 CLI） | Accepted | 4 |
| [0015](0015-hitl-checkpoint-and-mcp.md) | HITL 人在回路 Checkpoint 持久化与标准 MCP 协议接入 | Accepted | 5 |
| [0016](0016-orchestration-and-langgraph-comparison.md) | 高级编排策略（严格接地 vs Reflection、Plan-Execute、Supervisor）与 LangGraph 对照结论 | Accepted | 5 |
| [0017](0017-security-guardrails-and-quota.md) | 多层安全护栏（输入/间接注入、输出过滤）与配额熔断设计 | Accepted | 6 |
| [0018](0018-redis-semantic-cache-and-ci-governance.md) | Redis 两级精确/语义缓存、import-linter 架构门禁与 CI 流水线 | Accepted | 6 |
| [0019](0019-docker-production-and-caddy-sse.md) | 多阶段 Docker 生产化、Caddy 反向代理（关闭 SSE 缓冲）与 2C4G 资源配额 | Accepted | 7 |

模板见 [template.md](template.md)。
