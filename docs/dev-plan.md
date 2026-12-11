# 智能体（Agent）项目开发规划

> 目标：做一个**能写进简历、经得起面试追问、能公网演示**的智能体项目。
> 约束：本地 Windows 开发机（16GB 内存），最终部署到云服务器。

---

## 一、先定方向：选题标准

方向不用“最酷”，要满足下面 4 条，否则 RAG 和评测都做不扎实：

| 标准 | 说明 |
|---|---|
| 有真实、可获取的数据 | RAG 需要语料：文档、论文、代码库、法规、产品手册等 |
| 需要多步推理 + 多种工具 | 单轮问答体现不了 Agent，需要“检索 → 计算/查询 → 汇总”这样的链路 |
| 结果可评测 | 能构造“问题-标准答案-期望工具调用”数据集，才能给出量化指标 |
| 你自己会用 / 面试官秒懂 | 方便讲场景、讲痛点 |

**推荐候选方向（任选其一）：**

1. **求职助手 Agent**（最推荐，贴合自身）：JD 解析、简历-岗位匹配、公司信息检索、模拟面试 + 追问 + 评分、投递进度记忆。
2. **技术文档 / 代码库问答 Agent**：接入某开源项目的文档 + 源码 + Issues，能检索、读代码、执行代码片段并回答。
3. **论文研究助手**：arXiv 检索 → 下载解析 PDF → 多篇对比 → 生成综述，带引用溯源。
4. **企业知识库 + 工单 Agent**：模拟公司内部知识库问答 + 调用工单/数据库工具（偏 ToB，贴近招聘需求）。

---

## 二、能力清单：你已有的 + 建议补充

### 2.1 你已列出的（需深化的点）

| 模块 | 不要只做到 | 建议做到（面试加分点） |
|---|---|---|
| **RAG** | 切块 + 向量检索 | 文档解析（PDF/表格）、多种切块策略对比、**混合检索（BM25 + 向量）**、**Rerank 重排序**、Query 改写/HyDE、引用溯源、增量索引 |
| **上下文管理** | 拼接历史消息 | Token 预算分配、滑动窗口 + 摘要压缩、工具结果截断、按相关性选择上下文 |
| **Prompt** | 写死在代码里 | Prompt 模板化 + **版本管理**、结构化输出（JSON Schema / Pydantic）、Few-shot 动态选择、A/B 对比 |
| **记忆管理** | 存聊天记录 | 短期记忆（会话）+ 长期记忆（用户画像/事实/经验），记忆的**抽取、合并、检索、遗忘**策略 |
| **工具注册调用** | 几个 if-else | 装饰器自动注册 + JSON Schema 生成、参数校验、超时/重试、并行调用、**支持 MCP 协议** |
| **评测集** | 手动问几个问题 | 分层评测：检索指标、生成指标、**工具调用轨迹指标**、端到端任务成功率；接入 CI 做回归测试 |

### 2.2 建议补充的知识点 / 功能

按优先级排序：**P0 必做，P1 强烈建议，P2 有余力再做**。

| 优先级 | 功能 | 说明 / 关键词 |
|---|---|---|
| P0 | **推理与规划模式** | ReAct、Plan-and-Execute、Reflection（自我反思修正）。Agent 的核心，必问 |
| P0 | **状态机 / 工作流编排** | 把 Agent 当图来编排（LangGraph 思想），节点、条件边、循环终止条件 |
| P0 | **流式输出** | SSE 流式返回 token + 中间步骤（“正在检索…”“调用工具 X…”） |
| P0 | **可观测性 (Tracing)** | 每次调用的链路、耗时、Token、成本可视化（Langfuse / LangSmith / OpenTelemetry） |
| P0 | **错误处理与鲁棒性** | LLM 输出解析失败重试、工具异常兜底、最大步数限制、超时 |
| P1 | **MCP（Model Context Protocol）** | 2025 年起的行业标准，工具既能本地注册也能接入 MCP Server。简历热词 |
| P1 | **多智能体协作** | Supervisor 模式 / Handoff 模式，如“规划 Agent + 检索 Agent + 写作 Agent” |
| P1 | **人在回路 (HITL)** | 高风险工具调用前需用户确认；会话中断后从 Checkpoint 恢复 |
| P1 | **安全护栏 (Guardrails)** | Prompt 注入防御、敏感信息脱敏、工具权限白名单、输出内容审核 |
| P1 | **模型网关** | 多模型路由（简单任务用便宜模型）、失败降级、限流（LiteLLM 或自写） |
| P1 | **缓存** | 精确缓存 + 语义缓存，降低成本和延迟（可量化成简历数据） |
| P2 | 代码执行沙箱 | Docker / E2B 隔离执行 Python，用于数据分析类工具 |
| P2 | GraphRAG / 知识图谱 | 实体关系抽取，适合多跳问题 |
| P2 | 多模态 | 图片/表格理解、截图问答 |
| P2 | 模型微调 | LoRA 微调小模型做意图识别/路由（需云 GPU，见第五节） |
| P2 | 多租户 + 鉴权 | 用户注册登录、JWT、数据隔离 |

> [!TIP]
> 面试时最被追问的通常是：**为什么这样设计、对比过哪些方案、指标提升了多少**。所以每个模块都建议保留“基线版本 vs 优化版本”的评测对比数据。

---

## 三、整体架构

```mermaid
flowchart TD
    UI["前端 (Vue3 + TypeScript)"] -->|"HTTP + SSE"| API["API 层 (FastAPI)"]
    API --> Guard["安全护栏 (输入检查)"]
    Guard --> Orch["Agent 编排器 (状态机 / ReAct / Plan)"]
    Orch --> Ctx["上下文管理器 (Token 预算 / 压缩)"]
    Orch --> Prompt["Prompt 管理 (模板 / 版本)"]
    Orch --> Mem["记忆模块 (短期 / 长期)"]
    Orch --> Tools["工具注册中心 (本地工具 + MCP)"]
    Orch --> RAG["RAG 模块 (混合检索 + Rerank)"]
    Orch --> GW["模型网关 (路由 / 降级 / 缓存)"]
    GW --> LLM["DeepSeek API"]
    RAG --> PG[("PostgreSQL + pgvector")]
    Mem --> PG
    Mem --> Redis[("Redis")]
    GW --> Redis
    Orch -.->|"Trace"| Obs["Langfuse (可观测性)"]
    Eval["评测框架 (离线 + CI)"] -.-> Orch
```

**架构原则：模块化单体（Modular Monolith），不要上微服务。**
一个 FastAPI 进程 + 内部分模块，接口清晰即可。微服务会让本地机器吃不消，且对个人项目没有收益。

---

## 四、技术选型（兼顾本机性能与上云）

| 层 | 推荐 | 选择理由 |
|---|---|---|
| 语言 / 包管理 | Python 3.11+、**uv** | 生态最全，uv 依赖管理快 |
| Web 框架 | FastAPI + Pydantic v2 | 异步、原生支持 SSE、自动生成文档 |
| Agent 框架 | **核心循环自己写** + 参考/对比 LangGraph | 自己写能讲清原理（面试重点），再用 LangGraph 实现一版做对比 |
| LLM | **DeepSeek API**（OpenAI 兼容协议） | 本机不跑大模型，成本很低 |
| Embedding / Rerank | API（如 bge-m3、bge-reranker via 硅基流动）或本地 CPU 跑小模型 | bge-small 在 CPU 上就能跑 |
| 数据库 + 向量库 | **PostgreSQL + pgvector**（一个库搞定业务数据 + 向量） | 比 Milvus 轻量太多，少一个服务 |
| 全文检索 (BM25) | PostgreSQL 全文检索 或 内存版 rank_bm25 | 不额外引入 Elasticsearch |
| 缓存 / 会话 | Redis | 轻量 |
| 可观测性 | Langfuse（可自托管或用免费云版） | 自托管较重，开发期建议用其云版 |
| 评测 | RAGAS + 自写评测脚本 + pytest | 指标可复现 |
| 前端 | **Vue3 + TypeScript + Vite + Pinia + Naive UI** | 构建产物为静态文件，由 Caddy 直接托管，无需 Node 进程 |
| 容器化 | Docker + Docker Compose | 本地与云端环境一致 |

---

## 五、本机性能问题的应对策略

你的机器约 16GB 内存，**按下面做完全够用**：

1. **大模型全部走 API，不在本地部署 LLM。** 如需离线调试，最多用 Ollama 跑 3B–7B 的 Q4 量化模型。
2. **精简中间件**：只用 PostgreSQL(pgvector) + Redis 两个容器，内存合计 < 1GB。不上 Milvus、Elasticsearch、Kafka。
3. **使用 WSL2 开发**，并在 `C:\Users\<你>\.wslconfig` 中限制内存（如 `memory=8GB`），避免 Docker 吃光内存；同时开发环境与 Linux 服务器一致。
4. **Docker Compose profiles**：把 Langfuse 等重组件放到可选 profile，需要时才启动。
5. **单元测试用 Mock LLM**：大部分测试不调用真实 API，速度快、不花钱。
6. **评测集分级**：日常跑 20 条的 smoke 集，发版前再跑完整集。
7. **重活上云**：
   - 云服务器买好后，可以用 **VS Code Remote-SSH** 直接在云上开发/跑索引。
   - 需要 GPU（微调、批量 Embedding）时，按小时租 AutoDL / 各大云的 GPU 实例，用完释放。

---

## 六、项目目录结构

```text
CareerPilot/
├── app/
│   ├── api/              # FastAPI 路由、SSE、鉴权
│   ├── core/             # 配置、日志、异常、依赖注入
│   ├── agent/            # 编排器：ReAct / Plan-Execute / 状态机 / 多 Agent
│   ├── llm/              # 模型网关：多模型适配、路由、重试、缓存
│   ├── prompts/          # Prompt 模板（yaml/jinja2）+ 版本管理
│   ├── context/          # 上下文管理：token 计数、压缩、裁剪
│   ├── memory/           # 短期 / 长期记忆、抽取与检索
│   ├── rag/              # 解析、切块、索引、混合检索、rerank
│   ├── tools/            # 工具注册中心、内置工具、MCP 客户端
│   ├── guardrails/       # 输入输出安全检查
│   └── observability/    # tracing、指标埋点
├── evals/
│   ├── datasets/         # 评测集 (jsonl)
│   ├── metrics/          # 检索 / 生成 / 轨迹指标
│   └── run_eval.py       # 评测入口，输出报告
├── tests/                # 单元测试 + 集成测试
├── web/                  # 前端
├── scripts/              # 数据导入、建索引等脚本
├── deploy/               # Dockerfile、compose、nginx/caddy 配置
├── docs/                 # 架构设计、ADR（设计决策记录）、评测报告
├── .github/workflows/    # CI/CD
├── pyproject.toml
└── README.md
```

---

## 七、开发阶段与里程碑

核心方法论：**评测驱动开发（Eval-Driven Development）**——评测集从第 1 周就开始建，每加一个功能都跑评测看指标变化。

```mermaid
flowchart LR
    P0["阶段0 需求与设计 (1周)"] --> P1["阶段1 MVP 核心循环 (1-2周)"]
    P1 --> P2["阶段2 RAG (2周)"]
    P2 --> P3["阶段3 记忆与上下文 (1-2周)"]
    P3 --> P4["阶段4 评测与可观测性 (1周)"]
    P4 --> P5["阶段5 高级能力 (2周)"]
    P5 --> P6["阶段6 工程化与安全 (1周)"]
    P6 --> P7["阶段7 部署上线 (1周)"]
    P7 --> P8["阶段8 简历包装 (持续)"]
```

| 阶段 | 内容 | 交付物 / 验收标准 |
|---|---|---|
| **0 需求与设计** | 确定方向、用户故事、核心场景；画架构图；技术选型；**写 30–50 条初始评测用例** | 设计文档、评测集 v0 |
| **1 MVP 核心循环** | 模型网关（2 个模型）、工具注册中心（3–5 个工具）、ReAct 循环、结构化输出、SSE 流式、简易 UI | 能多步调用工具完成一个任务 |
| **2 RAG** | 文档解析 → 切块 → 向量化 → pgvector；BM25 混合检索；Rerank；Query 改写；引用溯源 | 检索 Recall@5、MRR 的基线 vs 优化对比 |
| **3 记忆与上下文** | 会话短期记忆、摘要压缩、Token 预算；长期记忆抽取/检索/更新 | 长对话不爆上下文；跨会话记住用户信息 |
| **4 评测与可观测性** | 接入 Langfuse；评测框架：检索指标、答案正确性（LLM-as-Judge）、工具调用准确率、任务成功率、延迟、成本 | 一键生成评测报告 |
| **5 高级能力** | Plan-and-Execute / Reflection；多 Agent 协作；MCP 接入；HITL + Checkpoint 恢复 | 复杂任务成功率提升的数据 |
| **6 工程化与安全** | Guardrails、限流、语义缓存、单测覆盖、CI 中跑 smoke 评测、Prompt 版本管理 | CI 绿；缓存命中率、成本下降数据 |
| **7 部署上线** | Docker 化、云服务器部署、HTTPS 域名、CI/CD 自动发布、监控与备份 | 公网可访问的 Demo |
| **8 简历包装** | README、架构图、评测报告、演示视频、技术博客 | 见第九节 |

> [!IMPORTANT]
> 每个阶段结束都要：**① 跑一次评测并记录指标 ② 打 git tag ③ 在 `docs/` 写一段设计决策（为什么这么选）**。这些就是你面试时的素材。

---

## 八、云服务器部署方案

### 8.1 服务器选择

| 场景 | 配置 | 说明 |
|---|---|---|
| 最低可用 | 2 核 4GB | LLM/Embedding 都走 API，只跑 FastAPI + PG + Redis |
| 推荐 | 2 核 8GB 或 4 核 8GB | 可同时跑 Langfuse 自托管、本地小 Embedding 模型 |

> [!WARNING]
> 国内服务器绑定域名需 **ICP 备案**（约 1–3 周）。不想备案可选香港/海外节点，或先用 IP + 端口演示。学生可关注各云厂商的学生优惠。

### 8.2 部署架构

```mermaid
flowchart LR
    Dev["本地 git push"] --> GH["GitHub Actions: 测试 + smoke 评测 + 构建镜像"]
    GH --> Reg["镜像仓库 (GHCR / 阿里云 ACR)"]
    Reg --> Server["云服务器: docker compose pull && up -d"]
    User["用户浏览器"] -->|"HTTPS"| Caddy["Caddy / Nginx 反向代理"]
    Caddy -->|"静态文件"| Web["Vue 构建产物 (dist)"]
    Caddy -->|"/api"| App["FastAPI 容器"]
    App --> DB[("PostgreSQL + pgvector")]
    App --> R[("Redis")]
```

### 8.3 部署清单

- [ ] 多阶段 Dockerfile，镜像尽量小
- [ ] `docker-compose.prod.yml`：设置内存限制、`restart: unless-stopped`、健康检查
- [ ] 密钥用 `.env` / GitHub Secrets 管理，**绝不提交 API Key**
- [ ] Caddy 自动 HTTPS（比 Nginx 配置简单）
- [ ] 对 SSE 关闭代理缓冲，否则流式输出失效
- [ ] 数据库定时备份（cron + pg_dump 到对象存储）
- [ ] 防火墙只开 22/80/443，SSH 用密钥登录
- [ ] 对公网 Demo 加访问限流和每日 Token 上限，防止被刷爆 API 费用

---

## 九、简历包装

### 9.1 写法模板：做了什么 + 怎么做 + 量化结果

> 基于 FastAPI + 自研 ReAct 编排引擎构建 XX 领域智能体，支持工具注册（兼容 MCP 协议）、多智能体协作与人在回路确认；
> 设计 **BM25 + 向量混合检索 + Rerank** 的 RAG 链路，在自建 200 条评测集上 Recall@5 从 0.62 提升至 0.85；
> 实现基于摘要压缩与 Token 预算的上下文管理及长期记忆模块，长对话场景 Token 消耗降低 40%；
> 搭建评测驱动开发体系（检索 / 生成 / 工具轨迹三层指标），接入 CI 回归；语义缓存使 P50 延迟降低 35%。

（以上数字是示例，要用你自己真实测出来的。）

### 9.2 需要准备的材料

- **GitHub README**：项目简介、架构图、功能 GIF、快速启动、评测结果表格
- **在线 Demo 链接** + 2–3 分钟演示视频
- **评测报告**：每次优化前后的指标对比
- **技术博客 2–3 篇**：如《RAG 混合检索优化实践》《Agent 上下文管理设计》
- **面试问答准备**：每个模块准备“为什么这样设计 / 遇到的坑 / 替代方案”

---

## 十、常见坑

1. **一上来就用 LangChain 全家桶**：封装太深，讲不清原理。建议核心自己写，框架用来对比。
2. **没有评测集就开始“优化”**：无法证明效果，简历上没有数字。
3. **功能贪多，每个都浅**：宁可 P0+P1 做深，也不要 P2 全做一遍。
4. **本地跑大模型**：耗性能、效果差，API 成本其实很低（一个项目开发期通常几十元以内）。
5. **只在本地能跑**：从第一周就用 Docker，避免最后部署时环境地狱。
6. **API Key 泄露到 GitHub**：配置 `.gitignore` 并开启 GitHub Secret Scanning。

---

## 十一、下一步

- 方向已确定：求职助手 Agent **CareerPilot**（见 [ADR-0001](adr/0001-product-and-naming.md)）。
- 阶段 0 产出（`stage-0`）：[requirements.md](requirements.md)、[architecture.md](architecture.md)、[evaluation.md](evaluation.md)、[ADR 0001-0005](adr/)、[阶段 0 评测报告](eval-reports/stage-0.md)。
- 阶段 1 产出（`stage-1`）：模型网关、工具注册中心、ReAct 循环、FastAPI + SSE、Vue3 前端、评测执行器、[ADR 0006-0008](adr/)、[阶段 1 评测报告](eval-reports/stage-1.md)。
- 阶段 2 产出（`stage-2`）：PostgreSQL + pgvector、Redis、文档解析与脱敏、混合检索（BM25 + 向量 + RRF）+ Rerank + Query 改写、增量索引、简历上传与多条件岗位匹配（`search_jobs`/`save_job`）、[ADR 0009-0010](adr/)、[阶段 2 评测报告](eval-reports/stage-2.md)。
- 阶段 3 产出（`stage-3`）：Token 预算与原子轮上下文压缩（长对话实测降 57.1% 输入 Token、100% 关键事实召回）、Redis 短期会话、PostgreSQL + pgvector 长期记忆（异步抽取 / 冲突消解 / 遗忘）、记忆档案 UI、[ADR 0011-0012](adr/)、[阶段 3 评测报告](eval-reports/stage-3.md)。
- 阶段 4 产出（`stage-4`）：双出口可观测性（PostgreSQL 瀑布 + Vue3 可观测面板 + Langfuse v4 OpenTelemetry OTLP/HTTP）、缓存感知成本统计（82.1% 缓存命中、¥0.009/次）、`judge_v3` 忠实度指标与 `compare_runs.py` 回归门禁、[ADR 0013-0014](adr/)、[阶段 4 评测报告](eval-reports/stage-4.md)。
- 阶段 5 产出（`stage-5`）：HITL 人在回路确认 + Redis Checkpoint 恢复（`tool-005` 转 PASS）、标准 MCP JSON-RPC 2.0 `stdio` 服务端与客户端（税后年包 & ATS 关键词工具）、严格接地 Prompt `v4`（忠实度 `76.3% → 90.3%–96.6%`、全量成功率 `97.6%`）与 Reflection 消融、Plan-and-Execute / Supervisor 多智能体、LangGraph 对照实测（16 条 Smoke 双方均 `100%`）、[ADR 0015-0016](adr/)、[阶段 5 评测报告](eval-reports/stage-5.md)。
- 阶段 6 产出（`stage-6`）：多层安全护栏（输入/间接注入拦截率 `100%`、输出泄露/PII 过滤 `100%`、误杀率 `0%`、RPM 与日 Token 熔断）、Redis 两级精确 + 语义缓存（实测命中率 `50%`、误撞率 `0%`、P50 延迟降 `53.2%`、成本降 `48.8%`）、`import-linter` 架构契约（3 kept/0 broken）与 GitHub Actions CI、[ADR 0017-0018](adr/)、[阶段 6 评测报告](eval-reports/stage-6.md)。
- 阶段 7 产出（`stage-7`）：多阶段 Docker 生产镜像（`api` 507MB 非 root / `web` Caddy 92.6MB）、`deploy/Caddyfile`（自动 HTTPS + `flush_interval -1` 关闭 SSE 缓冲）、`deploy/docker-compose.prod.yml`（4 容器实测常驻内存仅 176.5 MiB、全部 healthy）、`scripts/backup_pg.sh`、GHCR 镜像发布工作流、[部署指南](deployment.md)、[ADR 0019](adr/0019-docker-production-and-caddy-sse.md)、[阶段 7 验收报告](eval-reports/stage-7.md)。
- 阶段 8 产出（`stage-8`）：完整精修根目录 [README.md](../README.md)（架构图、阶段 0–7 基线 vs 优化实测总表、Docker/开发双模式启动）、[简历包装与面试深挖手册](interview-prep.md)（精修简历项目描述、12 道高频深挖 Q&A 与 3 篇博客提纲）。全 8 阶段圆满竣工，待购入云服务器后按 [deployment.md](deployment.md) 一键公网部署。
