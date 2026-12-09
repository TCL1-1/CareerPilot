# CareerPilot

> Your AI copilot for the job hunt —— 从 JD 到 Offer，全程领航。

**CareerPilot** 是一个面向求职全流程的智能体（LLM Agent）：解析 JD、评估简历匹配度、针对岗位优化简历、模拟面试与追问、面试知识库问答、投递进度追踪，并通过长期记忆持续了解你的求职偏好。

命名寓意：像副驾驶（Copilot）一样，在求职的每个航段给出导航，但方向盘始终在你手里——Agent 不替你编造经历、不擅自执行高风险操作。

> [!NOTE]
> 项目处于 **阶段 0：需求与设计**。开发流程遵循 [docs/dev-plan.md](docs/dev-plan.md)，采用**评测驱动开发**。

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
├── docs/            # 开发计划、需求、架构、ADR（设计决策）、评测报告
├── evals/           # 评测集、评测夹具（fixtures）、评测脚本
├── scripts/         # 工具脚本
└── (app/ web/ deploy/ tests/ 在后续阶段加入)
```

## 开发进度

| 阶段 | 内容 | 状态 | Tag |
|---|---|---|---|
| 0 | 需求与设计、评测集 v0 | ✅ | `stage-0` |
| 1 | MVP 核心循环 | ⏳ | |
| 2 | RAG | | |
| 3 | 记忆与上下文 | | |
| 4 | 评测与可观测性 | | |
| 5 | 高级能力 | | |
| 6 | 工程化与安全 | | |
| 7 | 部署上线 | | |

评测结果见 [docs/eval-reports](docs/eval-reports/)，设计决策见 [docs/adr](docs/adr/)。

## License

[MIT](LICENSE)
