# CareerPilot

> **Your AI copilot for the job hunt —— 从 JD 解析、简历匹配、模拟面试到 Offer 决策的评测驱动全栈求职 Agent。**

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)
![Vue 3](https://img.shields.io/badge/Vue-3%20%2B%20TS-4FC08D?logo=vuedotjs&logoColor=white)
![PostgreSQL pgvector](https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-336791?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-JSON--RPC%202.0-111827)
![License: MIT](https://img.shields.io/badge/License-MIT-green)

**CareerPilot** 采用**模块化单体架构**与**评测驱动开发（Eval-Driven Development）**构建，不依赖黑盒全家桶，自研原生 Function Calling Agent 核心并用 LangGraph 做同构对照实验；涵盖混合检索 RAG、长对话上下文压缩、跨会话长期记忆、双出口可观测性（PG 瀑布 + Langfuse v4 OTLP）、HITL 人在回路确认、标准 MCP 协议工具、多层安全护栏、Redis 两级语义缓存及多阶段 Docker + Caddy 生产化部署。

命名寓意：像副驾驶（Copilot）一样在求职全航段辅助导航，但方向盘始终在用户手里——**绝不编造经历与数字、高风险写操作必须经人工确认**。

---

## 系统架构

```mermaid
flowchart TD
    UI["Vue3 + TypeScript + Naive UI<br/>(HITL 确认卡片 / 模式切换 / 可观测瀑布 / 记忆档案)"] -->|"HTTP + SSE (flush_interval -1)"| Caddy["Caddy 2 反向代理<br/>(静态托管 + 自动 HTTPS)"]
    Caddy -->|"/api/*"| API["FastAPI API 层 + QuotaLimiter<br/>(RPM 限流 + 日 Token 熔断)"]
    API --> Guard["多层安全护栏 (app/guardrails)<br/>输入注入拦截 / 结构化间接注入隔离 / 输出脱敏"]
    Guard --> Cache["Redis 两级缓存 (app/llm/cache)<br/>Tier-1 精确 Hash / Tier-2 bge-m3 语义匹配"]
    Cache -->|"Miss"| Orch["Agent 编排器 (app/agent)<br/>自研 ReAct / Plan-Execute / Supervisor / LangGraph 对照<br/>HITL + Redis Checkpoint / 可选 Reflection"]
    Orch --> Ctx["上下文管理 (app/context)<br/>原子轮分组 + 工具折叠 + 滑窗增量摘要"]
    Orch --> Mem["分层记忆 (app/memory)<br/>Redis 短期会话 + PG 长期记忆与冲突消解"]
    Orch --> Tools["工具注册中心 (app/tools)<br/>本地 Pydantic 工具 + 标准 MCP stdio 客户端"]
    Orch --> GW["模型网关 (app/llm)<br/>流式 / 思考回传 / 重试 / 主备降级"]
    Tools --> RAG["RAG 引擎 (app/rag)<br/>BM25 + pgvector HNSW RRF + Cross-Encoder Rerank"]
    Tools --> MCP["MCP Career Server (JSON-RPC 2.0)<br/>税后年包计算 / ATS 关键词覆盖率"]
    RAG --> PG[("PostgreSQL 16 + pgvector")]
    Mem --> PG
    Mem --> Redis[("Redis 7")]
    Cache --> Redis
    Orch -.->|"双出口 Trace"| Obs["可观测性 (app/observability)<br/>PG 本地瀑布 + Langfuse v4 OTLP/HTTP"]
```

---

## 核心功能一览

| 领域 | 已实现能力 | 关键模块 |
|---|---|---|
| **求职核心闭环** | JD 结构化解析卡片、PDF/DOCX/MD 简历上传与 PII 脱敏、按城市/实习全职兼职/薪资多条件岗位筛选推荐、一键粘贴 JD 入库、简历-岗位匹配报告、防编造 STAR 改写、模拟面试追问与评分、投递进度追踪 | `app/tools/builtin.py`、`app/prompts/templates/system/v4.md.j2` |
| **混合检索 RAG** | Markdown 标题感知切块、BM25 + pgvector HNSW 向量混合检索 + RRF 融合 + Cross-Encoder Rerank + 可选 Query 改写 + SHA-256 增量索引 | `app/rag/`、`scripts/index_data.py` |
| **记忆与上下文** | `tiktoken` 预算控制、原子轮分组、历史工具折叠、滑窗增量摘要；Redis 短期会话 + PG/pgvector 长期记忆异步抽取、`ADD/UPDATE/NOOP` 软覆盖冲突消解与遗忘归档 | `app/context/`、`app/memory/` |
| **高级 Agent 能力** | **HITL 人在回路确认 + Redis Checkpoint 挂起恢复**（`/api/chat/resume`）；**标准 MCP `stdio` 协议**（税后五险一金/个税计算 + ATS 关键词分析）；**Plan-and-Execute / Supervisor 多智能体 / 可选 Reflection / LangGraph 对照**（前端支持 5 模式实时切换） | `app/agent/`、`app/tools/mcp_client.py`、`scripts/mcp_career_server.py` |
| **可观测性与评测** | 本地 PostgreSQL `traces` + Vue3 彩色 Span 瀑布抽屉 + Langfuse v4 OpenTelemetry OTLP/HTTP 上报；缓存感知人民币成本计量；`judge_v3` 忠实度与 `compare_runs.py --max-drop` 回归门禁 | `app/observability/`、`evals/`、`web/src/components/TracePanel.vue` |
| **安全护栏与缓存** | 直接注入/越狱 0ms 前置拦截、结构化外部数据间接注入隔离、输出提示词泄露/密钥/PII 过滤、工具黑白名单、RPM + 日 Token 预算熔断；Redis 两级精确 + 语义缓存 | `app/guardrails/`、`app/llm/cache.py` |
| **工程化与生产部署** | `import-linter` 强制守护 ADR-0003 模块单向依赖、GitHub Actions CI + GHCR 自动构建、多阶段非 root Docker 镜像、Caddy 自动 HTTPS + 关闭 SSE 缓冲、PostgreSQL 自动备份脚本 | `deploy/`、`scripts/backup_pg.sh`、`.github/workflows/` |

---

## 全阶段实测指标汇总（基线 vs 优化）

> 所有数据均来自冻结评测集在真实 API + PostgreSQL + Redis 上的可复现运行结果，完整报告见 [docs/eval-reports/](docs/eval-reports/)。

| 阶段 | 优化模块与评测集 | 基线指标 | 优化后实测 | 关键收益 | 报告 |
|---|---|---|---|---|---|
| **1** | Prompt `v1 → v2` + 模型选型（`v0.jsonl` 42 条 / smoke 16 条） | 行为约束 `71.4%`；Pro 首字 `6.5s` / P95 `32.7s` | 行为约束 **`85.7%`**（rewrite `100%`）；Flash 首字 **`2.3s`** / P95 **`15.6s`** | 消除简历隐性编造；首字提速 **2.8×** | [stage-1.md](docs/eval-reports/stage-1.md) |
| **2** | 混合 RAG + Rerank（`rag_v1.jsonl` 65 条 / 42 篇 KB）& 多条件岗位匹配（`jobs_v1.jsonl` 25 条 / 65 岗位） | `markdown/bm25`：R@1 `76.2%`, R@5 `97.7%`, MRR `0.871` | `hybrid_rerank`：R@1 **`92.3%`**, R@3/5 **`100%`**, MRR **`0.985`**, NDCG@5 **`0.987`**；岗位过滤 **`100%`** / Hit@1 **`100%`** | Recall@1 **+16.1 pp**；二次增量索引 **100% 跳过** | [stage-2.md](docs/eval-reports/stage-2.md) |
| **3** | 上下文压缩（3 组 25 轮长对话）& 跨会话长期记忆（`memory_v1.jsonl` 10 组） | 原始拼接 `692,326` 输入 Token（峰值 `45,318`）；无记忆召回 `12.5%` | 折叠+滑窗摘要 **`297,258` Token**（峰值 `20,798`），末轮召回 **`100%`**；跨会话召回 **`87.5%`**、抗污染 **`100%`** | 输入 Token **-57.1%**，峰值 **-54.1%** | [stage-3.md](docs/eval-reports/stage-3.md) |
| **4** | 双出口可观测性 + `judge_v3` 忠实度 & 成本监控（`v0.jsonl` 42 条） | 忠实度首次量化基线 **`76.3%`** | 前缀缓存命中 **`82.1%`**，单次平均成本 **`¥0.00896`**（目标 `< ¥0.05`），Langfuse v4 OTLP **HTTP 200** | 精准定位忠实度外推与截断根因 | [stage-4.md](docs/eval-reports/stage-4.md) |
| **5** | HITL + MCP + 严格接地 `v4` + LangGraph 对照（`v0` 42 条 + smoke 16 条 + `stage5_v1` 10 条） | 任务成功率 `92.9%`、忠实度 `76.3%`、行为约束 `85.7%`、`tool-005` FAIL | 全量成功率 **`97.6%`**、忠实度 **`90.3%–96.6%`**、行为 **`100%`**、P50 **`4.8s`**；`stage5_v1`（MCP+HITL）**`100%`**；自研 vs LangGraph Smoke 均 **`100%`**（自研 P95 快 `2.7s`） | 忠实度 **+14~20 pp**；实证 Reflection 思考延迟权衡 | [stage-5.md](docs/eval-reports/stage-5.md) |
| **6** | 安全护栏（`security_v1` 18 条）+ Redis 语义缓存（`cache_v1` 24 条）+ `import-linter` | 无护栏拦截 `0%`（直达 LLM `1,315ms`）；无缓存 P50 `3,787ms` | 注入/间接/泄露拦截全 **`100%`**（`0.02ms`）、误杀 **`0%`**；缓存命中 **`50.0%`**（误撞 `0%`）、P50 **`1,771ms`**；架构契约 **3 kept / 0 broken** | 缓存 P50 **-53.2%**、Token **-49.7%**、成本 **-48.8%** | [stage-6.md](docs/eval-reports/stage-6.md) |
| **7** | 多阶段 Docker + Caddy SSE 反代本地生产全栈实测 | — | 4 容器全 `healthy`、总常驻内存 **`176.5 MiB`**（`web` 92.6MB / `api` 507MB 非 root）、经 Caddy 实测 **75 个逐字 SSE 块**无缓冲 | 适配 **2C4G** 云服务器一键上线 | [stage-7.md](docs/eval-reports/stage-7.md) |

---

## 快速启动

### 方式 A：Docker 生产全栈一键启动（推荐）

```bash
# 1. 复制配置并填入 DEEPSEEK_API_KEY 与 SILICONFLOW_API_KEY
cp .env.example .env

# 2. 构建多阶段镜像并启动全部 4 个容器（Caddy + FastAPI/MCP + pgvector + Redis）
docker compose -f deploy/docker-compose.prod.yml up -d --build

# 3. 首次启动导入 42 篇知识库 + 65 个岗位 + 2 份示例简历
docker compose -f deploy/docker-compose.prod.yml exec api python scripts/index_data.py

# 4. 浏览器访问 http://localhost:8080 （健康检查：http://localhost:8080/api/health）
```

> 云服务器自动 HTTPS 部署与每日 PostgreSQL 定时备份说明见 [docs/deployment.md](docs/deployment.md)。

### 方式 B：本地开发模式

```bash
# 1. 启动开发期 PostgreSQL (pgvector) + Redis
docker compose -f deploy/docker-compose.yml up -d

# 2. 安装 Python 依赖并建索引
uv sync --dev
uv run python scripts/index_data.py

# 3. 启动后端（http://localhost:8000）
uv run uvicorn app.api.main:app --reload

# 4. 启动前端（http://localhost:5173，自动代理 /api）
cd web && npm install && npm run dev
```

### 质量门禁与评测命令

```bash
# 静态检查 + 架构边界契约 + 47 条零外部依赖单测
uv run ruff check .
uv run lint-imports
uv run pytest -q

# 前端类型检查与构建
cd web && npm run build

# 离线评测与跨版本回归对比
uv run python -m evals.run_eval --split smoke --with-rag --prompt-version v4 --label smoke
uv run python -m evals.run_security_eval --live --label security
uv run python -m evals.run_cache_eval --threshold 0.82 --label cache
uv run python -m evals.compare_runs evals/runs/<base> evals/runs/<cand> --max-drop 0.05
```

---

## 仓库结构

```text
CareerPilot/
├── app/
│   ├── api/              # FastAPI 路由、SSE、HITL resume、配额与缓存运维接口
│   ├── agent/            # 自研 ReAct/Checkpoint、Plan-Execute、Reflection、Supervisor、LangGraph 对照
│   ├── guardrails/       # 输入注入拦截、结构化间接注入清洗、输出脱敏、工具策略与配额熔断
│   ├── llm/              # 模型网关（流式/重试/降级/思考回传）+ Redis 两级精确/语义缓存
│   ├── context/          # tiktoken 预算、原子轮分组、工具折叠、滑窗增量摘要
│   ├── memory/           # Redis 短期会话 + PG/pgvector 长期记忆（抽取/冲突消解/遗忘）
│   ├── rag/              # PDF/DOCX/MD 解析脱敏、双切块、BM25+HNSW RRF+Rerank、多条件岗位匹配
│   ├── tools/            # Pydantic 工具注册中心、10 内置工具 + 标准 MCP JSON-RPC 2.0 stdio 客户端
│   ├── observability/    # 厂商无关 TraceContext、缓存感知成本、PG 落库 + Langfuse v4 OTLP/HTTP
│   ├── prompts/          # 版本化 Jinja2 Prompt 模板（v1 / v2 / v3 / v4）
│   ├── store/            # PostgreSQL schema & 仓储实现
│   └── core/             # 配置管理
├── web/                  # Vue3 + TypeScript + Vite + Pinia + Naive UI 前端
├── scripts/              # MCP Server、增量索引、PG 定时备份、数据集校验
├── deploy/               # 多阶段 Dockerfile (api/web)、Caddyfile、dev/prod Compose
├── evals/                # 冻结评测集（v0 / rag_v1 / jobs_v1 / memory_v1 / stage5_v1 / security_v1 / cache_v1）与运行器
├── tests/                # 47 条单元测试与集成测试（含真实本地 MCP stdio 与 LangGraph 测试）
├── .github/workflows/    # CI（ruff + import-linter + pytest + Vue build）与 Docker GHCR 发布
└── docs/                 # 需求、架构、19 篇 ADR、各阶段评测报告、部署指南、面试与简历手册
```

---

## 开发进度与文档索引

| 阶段 | 内容 | 状态 | Tag | 关键文档 |
|---|---|---|---|---|
| 0 | 需求与设计、架构边界、评测集 `v0`（42 条） | ✅ | `stage-0` | [stage-0.md](docs/eval-reports/stage-0.md) · [ADR 0001–0005](docs/adr/README.md) |
| 1 | MVP 核心循环（网关 / 工具 / ReAct / SSE / Vue UI / 评测器） | ✅ | `stage-1` | [stage-1.md](docs/eval-reports/stage-1.md) · [ADR 0006–0008](docs/adr/README.md) |
| 2 | RAG（pgvector + 混合检索 + Rerank + 简历上传 + 多条件岗位匹配） | ✅ | `stage-2` | [stage-2.md](docs/eval-reports/stage-2.md) · [ADR 0009–0010](docs/adr/README.md) |
| 3 | 记忆与上下文（工具折叠 / 滑窗摘要 / Redis 会话 / PG 长期记忆） | ✅ | `stage-3` | [stage-3.md](docs/eval-reports/stage-3.md) · [ADR 0011–0012](docs/adr/README.md) |
| 4 | 评测与可观测性（PG 瀑布面板 / Langfuse v4 OTLP / Faithfulness / 成本） | ✅ | `stage-4` | [stage-4.md](docs/eval-reports/stage-4.md) · [ADR 0013–0014](docs/adr/README.md) |
| 5 | 高级能力（HITL+Checkpoint / MCP / `v4` 严格接地与 Reflection / 多智能体 / LangGraph 对照） | ✅ | `stage-5` | [stage-5.md](docs/eval-reports/stage-5.md) · [ADR 0015–0016](docs/adr/README.md) |
| 6 | 工程化与安全（多层 Guardrails / 配额熔断 / Redis 语义缓存 / `import-linter` / CI） | ✅ | `stage-6` | [stage-6.md](docs/eval-reports/stage-6.md) · [ADR 0017–0018](docs/adr/README.md) |
| 7 | Docker 生产化（多阶段非 root 镜像 / Caddy 自动 HTTPS + 关闭 SSE 缓冲 / 备份脚本） | ✅ | `stage-7` | [stage-7.md](docs/eval-reports/stage-7.md) · [deployment.md](docs/deployment.md) · [ADR 0019](docs/adr/0019-docker-production-and-caddy-sse.md) |
| 8 | 简历包装、全阶段指标汇总与面试深挖手册 | ✅ | `stage-8` | [interview-prep.md](docs/interview-prep.md) |

## License

[MIT](LICENSE)
