# ADR-0007: 阶段 1 使用内存/文件存储，通过仓储接口隔离

- 状态：Accepted
- 日期：2026-12-10
- 阶段：1

## 背景

阶段 1 的核心目标是跑通 ReAct 编排循环、工具注册调用、SSE 流式接口、前端展示以及第一份完整评测基线。如果一上来就接入 PostgreSQL + pgvector + Redis + 数据库迁移（Alembic），会把「跑通 Agent 核心」与「搭存储基础设施」耦合在一起，拖慢第一份基线产出的节奏。

## 决策

在阶段 1 中，在 `app/store/` 定义轻量仓储（`DocumentStore`、`ApplicationStore`、`ReminderStore`），用内存 + 读取 `evals/fixtures/` Markdown 文件实现，所有工具只依赖 `ToolContext` 中注入的仓储实例：
- `search_knowledge` 在阶段 1 使用基于中英文分词的整文档 TF-IDF 关键词匹配作为 **RAG 基线**；
- 阶段 2 引入 Docker Compose（PostgreSQL + pgvector + Redis）时，只需替换仓储和检索实现，不改动 `app/agent/` 和 `app/tools/` 的对外契约。

## 备选方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| **先接口 + 内存实现，阶段 2 换 PG（本方案）** | 阶段 1 零外部容器依赖，`pytest` 毫秒级运行；同时得到一份干净的关键词检索基线，方便阶段 2 对比混合检索 + Rerank 的增益 | 重启后端进程后会话与投递记录会清空 |
| 阶段 1 直接上 PostgreSQL + Redis | 一步到位支持持久化 | 拖慢 MVP 交付，单测需要测试数据库或大量 Mock |

## 后果

- 正面：阶段 1 快速交付且单测零外部依赖；留出了清晰的「基线检索（关键词）」vs「阶段 2 混合检索 + Rerank」对比数据。
- 负面 / 风险：阶段 1 不适合直接用于生产持久存储 → 明确规划在阶段 2 迁移至 PostgreSQL + pgvector。
- 验证方式：阶段 1 的单元测试全通过且不依赖 Docker；阶段 2 替换存储时 `app/agent/` 无需修改。
