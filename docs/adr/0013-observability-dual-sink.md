# ADR-0013: 双出口可观测性架构（本地 PostgreSQL 瀑布 + Langfuse v4 OTLP/HTTP）

- 状态：Accepted
- 日期：2026-12-11
- 阶段：4

## 背景

Agent 单次请求跨越记忆召回、上下文压缩、多步 LLM 生成、并行工具调用与 RAG 检索/重排。仅有文本日志无法定位延迟瓶颈、Token 消耗与单次成本。同时个人项目受限于本机 16GB / 云服务器 4–8GB 内存，不适合自托管包含 ClickHouse + MinIO 的完整 Langfuse 栈。

## 决策

在 `app/observability/` 采用**厂商无关的 `TraceContext` + 双出口 `Tracer`** 设计：

1. **出口 1（默认必开）：本地 PostgreSQL `traces` 表 + Vue3「可观测面板」**
   - 每次请求持久化 `TraceRecord`（含 JSONB `spans` 瀑布数组、Token、缓存命中数、压缩节省 Token 与缓存感知人民币成本）；
   - 通过 `/api/traces`、`/api/traces/summary`、`/api/traces/{trace_id}` 在前端抽屉直接绘制彩色时间轴瀑布图，零第三方依赖。
2. **出口 2（可选热插拔）：Langfuse v4 云版 via OpenTelemetry OTLP/HTTP JSON**
   - 实测发现 Langfuse Cloud v4 已于 2026-11-16 下线旧版 v3 `/api/public/ingestion` 接口（返回 HTTP 410），因此直接对接标准 **`/api/public/otel/v1/traces`**，按 OpenTelemetry GenAI 语义约定（`gen_ai.request.model`、`gen_ai.usage.*`、`langfuse.observation.type`）构建 `resourceSpans` 异步上报；
   - 仅依赖已有 `httpx`，不引入重型 SDK 或 OpenTelemetry 依赖冲突；未配置密钥时静默关闭。
3. **非阻塞原则**：先同步写本地 PG 保证前端点击 `trace` 链接立即可查，Langfuse OTLP 上报与记忆抽取均放入后台异步任务，对用户体验零额外延迟。

## 备选方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| **本地 PG + Langfuse v4 OTLP 双出口（本方案）** | 零云端单点依赖、本地内存开销接近 0、对接行业标准 OTLP 协议、可直接展示专业瀑布图 | 需自行维护轻量 OTLP JSON 映射 |
| 本地 Docker 自托管 Langfuse 全家桶 | 数据全留本地 | ClickHouse + Redis + MinIO + Worker 常驻内存 > 3GB，2C4G 云服务器跑不动 |
| 仅接入 LangSmith / Langfuse SDK | 接入代码少 | 强绑定外部 SaaS；SDK 大版本升级易与 `openai`/`pydantic` 产生依赖冲突 |

## 后果

- 正面：42 条全量评测 100% 写入本地 PG 与 Langfuse v4 云端（0 失败），首查即发现前缀缓存命中率高达 **82.1%**、单次平均成本仅 **¥0.00896**。
- 负面 / 风险：当前成本表按 DeepSeek 官方参考单价静态配置，若官方调价需更新 `app/observability/pricing.py`。
- 验证方式：`tests/test_observability.py`、Langfuse OTLP 实测 HTTP 200 与 [阶段 4 评测报告](../eval-reports/stage-4.md)。
