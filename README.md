# CareerPilot

> Your AI copilot for the job hunt —— 从 JD 到 Offer，全程领航。

**CareerPilot** 是一个面向求职全流程的智能体（LLM Agent）：解析 JD、评估简历匹配度、针对岗位优化简历、模拟面试与追问、面试知识库问答、投递进度追踪，并通过长期记忆持续了解你的求职偏好。

命名寓意：像副驾驶（Copilot）一样，在求职的每个航段给出导航，但方向盘始终在你手里——Agent 不替你编造经历、不擅自执行高风险操作。

> [!NOTE]
> 项目已完成 **阶段 4：全链路可观测性与评测体系升级（PostgreSQL 瀑布面板 + Langfuse v4 OTLP + 忠实度 Faithfulness + 成本监控）**（对比数据见 [stage-4.md](docs/eval-reports/stage-4.md)）。开发流程遵循 [docs/dev-plan.md](docs/dev-plan.md)，采用**评测驱动开发**。

## 核心能力（规划）

| 能力 | 技术点 |
|---|---|
| JD / 简历结构化解析 | 结构化输出（JSON Schema / Pydantic） |
| 简历-岗位匹配分析与改写 | Prompt 工程、Reflection 自我修正 |
| 面试知识库问答 | RAG：混合检索（BM25 + 向量）、Rerank、引用溯源 |
| 模拟面试 + 追问 + 评分 | 多轮上下文管理、Plan-and-Execute |
| 投递进度追踪、提醒 | 工具注册与调用、MCP、人在回路确认 |
| 记住你的求职偏好 | 短期 / 长期记忆 |
| 质量可量化 | 评测集、LLM-as-Judge、Tracing |

## 技术栈

- **后端**：Python 3.11+ · FastAPI · Pydantic v2 · uv
- **LLM**：DeepSeek（OpenAI 兼容协议）
- **Agent**：自研编排核心（ReAct / Plan-Execute / 状态机），LangGraph 作为对照实现
- **存储**：PostgreSQL + pgvector · Redis
- **前端**：Vue3 · TypeScript · Vite · Pinia · Naive UI
- **工程**：Docker Compose · GitHub Actions · Langfuse · Caddy

## 仓库结构

```text
CareerPilot/
├── app/             # FastAPI 后端、模型网关、工具注册中心、ReAct 编排、RAG、上下文压缩、分层记忆
├── web/             # Vue3 + TypeScript + Vite + Pinia + Naive UI 前端（含简历上传与 JD 入库）
├── data/            # 知识库语料（42 篇）与仿真岗位池（60 岗位）
├── deploy/          # Docker Compose（PostgreSQL 16 + pgvector、Redis）
├── evals/           # 评测集（v0 / rag_v1 / jobs_v1）、夹具、评测指标与消融运行器
├── tests/           # 单元测试与 API 集成测试（Mock LLM/Embedder，零外部依赖）
├── scripts/         # 增量建索引、数据校验等工具脚本
└── docs/            # 开发计划、需求、架构、ADR（设计决策）、评测报告
```

## 快速启动

```bash
# 1. 配置密钥（DeepSeek + SiliconFlow）
cp .env.example .env

# 2. 启动 PostgreSQL (pgvector) + Redis 并增量建索引
docker compose -f deploy/docker-compose.yml up -d
uv sync
uv run python scripts/index_data.py

# 3. 启动后端（FastAPI，默认端口 8000）
uv run uvicorn app.api.main:app --reload

# 4. 启动前端（Vue3 + Vite，默认端口 5173，已配置 /api 代理）
cd web && npm install && npm run dev
```

运行测试与评测：

```bash
uv run pytest -q
uv run python -m evals.run_rag_eval --label stage2-ablation
uv run python -m evals.run_eval --split smoke --with-rag --label smoke
```

## 开发进度

| 阶段 | 内容 | 状态 | Tag |
|---|---|---|---|
| 0 | 需求与设计、评测集 v0 | ✅ | `stage-0` |
| 1 | MVP 核心循环（网关 / 工具 / ReAct / SSE / Vue UI / 评测器） | ✅ | `stage-1` |
| 2 | RAG（pgvector + 混合检索 + Rerank + 简历上传 + 多条件岗位匹配） | ✅ | `stage-2` |
| 3 | 记忆与上下文（工具折叠 / 滑窗摘要 / Redis 会话 / PG 长期记忆） | ✅ | `stage-3` |
| 4 | 评测与可观测性（PG 瀑布面板 / Langfuse v4 OTLP / Faithfulness / 成本） | ✅ | `stage-4` |
| 5 | 高级能力（Plan-Execute / Reflection / HITL / MCP / LangGraph 对照） | ⏳ | |
| 6 | 工程化与安全 | | |
| 7 | 部署上线 | | |

评测结果见 [docs/eval-reports](docs/eval-reports/)，设计决策见 [docs/adr](docs/adr/)。

## License

[MIT](LICENSE)
