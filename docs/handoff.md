# CareerPilot 跨对话交接文档（Stage 0 – Stage 8 全阶段竣工）

> 用途：项目已按 `docs/dev-plan.md` 完成全部 **阶段 0 → 阶段 8**（最新里程碑 Tag：`stage-8`）。完整能力与全阶段实测总表见根目录 `README.md`，面试与简历材料见 `docs/interview-prep.md`，后续购入云服务器时直接按 `docs/deployment.md` 5 分钟上线即可。
> 更新日期：2026-12-11 ｜ 里程碑 Tag：`stage-0` → `stage-8`（共 19 篇 ADR、8 份评测/验收报告、47 条单元测试、`import-linter` 3/3 架构契约全绿）

---

## 一、项目定位与不可违背的约束

- **项目名**：`CareerPilot`（Python 包/标识符统一小写 `careerpilot`）
- **本地路径**：`D:\Project\CareerPilot`（Windows 原生开发，16GB 内存，不拆微服务，模块化单体）
- **GitHub 仓库**：`https://github.com/TCL1-1/CareerPilot.git`（分支 `main`，作者 `TCL1_1`）
- **方向**：求职助手 LLM Agent（简历项目，目标可公网部署、经得起面试深挖）
- **严格遵守的 4 条纪律**：
  1. **评测驱动开发**：每个优化必须保留**「基线版本 vs 优化版本」**同一数据集的实测对比数据，绝不造假或估数；
  2. **每阶段收尾三件套**：① 跑实测评测并将报告写入 `docs/eval-reports/stage-N.md`；② 在 `docs/adr/` 新增设计决策记录（已写至 `ADR-0014`）；③ 清理测试/lint 并打 annotated git tag `stage-N`；
  3. **每次修改按功能原子 commit**，保持工作区干净，且绝不把 `.env` 或任何 API Key 提交到 Git；
  4. **合规与防编造红线**：不直接爬取 BOSS 直聘 / 智联招聘（采用内置仿真岗位池 + 一键粘贴 JD 入库 + 合规搜索）；改写简历绝不编造不存在的经历或数字。
- **需要用户介入的时机**：凡涉及填新 API Key、修改宿主机 Docker/网络设置、建云资源或 `git push`，明确告知用户具体步骤。

---

## 二、当前环境与基础设施状态

| 组件 | 状态 / 配置 | 备注 |
|---|---|---|
| Python / 依赖 | Python 3.12 + `uv`（`uv run pytest -q` / `uv run ruff check .`） | 32 条单测全绿（零外部依赖，Mock LLM/Embedder），`ruff` 0 错误 |
| 前端 | Node v24 + Vue3 + TypeScript + Vite + Pinia + Naive UI（`web/`） | `npm run build`（`vue-tsc -b && vite build`）0 错误 |
| Docker 容器 | `deploy/docker-compose.yml`：`careerpilot-pg`（`pgvector/pgvector:pg16`，限 512MB）、`careerpilot-redis`（`redis:7-alpine`，限 128MB） | 均已启动且 `healthy`；Docker Desktop 已配代理并清除旧镜像源 |
| `.env` 密钥 | 已配置 `DEEPSEEK_API_KEY`、`SILICONFLOW_API_KEY`、`DATABASE_URL`、`REDIS_URL`、`LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY`、`LANGFUSE_HOST=https://cloud.langfuse.com` | `.env` 已在 `.gitignore` 中，不要读取/打印密钥原文 |
| LLM 选型 | 主力 `deepseek-flash`，降级与离线 Judge `deepseek-v4-pro`（[ADR-0008](adr/0008-model-selection.md)） | 两者均启用思考模式，工具调用轮需回传 `reasoning_content` |
| Embedding / Rerank | SiliconFlow：`BAAI/bge-m3`（1024 维）+ `BAAI/bge-reranker-v2-m3`（[ADR-0009](adr/0009-rag-architecture.md)） | 已增量索引 42 篇 KB（179 chunks）+ 65 岗位 + 2 简历到 PG |
| Langfuse v4 | 欧洲区 `https://cloud.langfuse.com` | **重要**：旧版 v3 `/api/public/ingestion` 已于 2026-11-16 下线（HTTP 410），项目已对接标准 **OpenTelemetry OTLP/HTTP `/api/public/otel/v1/traces`**（实测 HTTP 200） |

---

## 三、已完成进度总览（Stage 0 – Stage 4）

### 里程碑与关键产出

| 阶段 | Tag | 核心模块与代码路径 | 设计决策 (ADR) | 评测报告 |
|---|---|---|---|---|
| **0 需求与设计** | `stage-0` | `docs/requirements.md`（后升 v1）、`docs/architecture.md`、`docs/evaluation.md`、`evals/datasets/v0.jsonl`（42 条）+ `evals/fixtures/` + `scripts/validate_dataset.py` | 0001–0005 | [stage-0.md](eval-reports/stage-0.md) |
| **1 MVP 核心循环** | `stage-1` | `app/llm/gateway.py`（流式/重试/降级/思考回传）、`app/tools/`（注册中心 + 8 业务工具 + 2 输出卡片工具）、`app/agent/react.py`、`app/prompts/`（`v1/v2/v3`）、`app/api/main.py`（SSE）、`web/`（Vue3 UI）、`evals/run_eval.py` | 0006–0008 | [stage-1.md](eval-reports/stage-1.md) |
| **2 RAG 与多条件岗位匹配** | `stage-2` | `deploy/docker-compose.yml`、`app/store/schema.sql` & `pg.py`、`app/rag/`（PDF/DOCX/MD 解析与 PII 脱敏、`fixed/markdown` 双切块、SiliconFlow 客户端、BM25+pgvector RRF+Rerank+Query 改写、多条件前置过滤 `search_jobs`/`save_job`、SHA-256 增量索引 `scripts/index_data.py`）、42 篇 KB（`data/kb/`）+ 60 岗位（`data/seed_jobs.json`）、`rag_v1.jsonl`（65 条）+ `jobs_v1.jsonl`（25 条）+ `evals/run_rag_eval.py`、Vue3 上传简历 & 粘贴 JD 弹窗 | 0009–0010 | [stage-2.md](eval-reports/stage-2.md) |
| **3 记忆与上下文管理** | `stage-3` | `app/context/manager.py`（`tiktoken` 计数、原子轮分组、历史工具折叠、滑窗增量摘要）、`app/memory/session.py`（Redis 会话持久化）、`app/memory/long_term.py`（PG+pgvector 异步抽取、`ADD/UPDATE/NOOP` 冲突消解与 `superseded` 软覆盖、语义+时间衰减+重要度召回、遗忘归档）、`/api/memories` + Vue3「记忆档案」弹窗、`memory_v1.jsonl` + `evals/run_memory_eval.py` | 0011–0012 | [stage-3.md](eval-reports/stage-3.md) |
| **4 评测增强与可观测性** | `stage-4` | `app/observability/`（缓存感知成本 `pricing.py`、厂商无关 `TraceContext`、`PGStore` `traces` 表、Langfuse v4 OTLP/HTTP `langfuse.py`）、`/api/traces*` + Vue3「可观测面板」彩色 Span 瀑布抽屉、`evals/prompts/judge_v3.md`（新增 Faithfulness 忠实度）、`evals/compare_runs.py`（多版本对比 + `--max-drop` 回归门禁） | 0013–0014 | [stage-4.md](eval-reports/stage-4.md) |

### 已沉淀的核心基线与优化数据（供后续阶段对比与简历使用）

1. **阶段 1（`v0.jsonl` 42 条）**：
   - `judge_v1` 盲区修复（`judge_v2` 纳入结构化卡片）：任务成功率 `85.7% → 92.9%`；
   - Prompt `v1 → v2`（禁隐性编造）：行为约束通过率 `71.4% → 85.7%`，`rewrite` 类 `66.7% → 100%`；
   - 模型选型（smoke 16 条）：`deepseek-flash` 与 `deepseek-v4-pro` 质量持平（93.8%），但 Flash 首 Token 快 2.8×（2.3s vs 6.5s）、P95 快 2.1×（15.6s vs 32.7s）。
2. **阶段 2（真实 PostgreSQL + pgvector HNSW 消融）**：
   - 知识库 `rag_v1.jsonl`（65 条 / 42 篇）：`markdown/bm25`（R@1 `76.2%`, R@3 `93.8%`, R@5 `97.7%`, MRR `0.871`）→ `vector`（R@1 `88.5%`, MRR `0.950`）→ `hybrid RRF`（R@1 **`92.3%`**, R@5 **`100%`**, MRR **`0.985`**）→ **`hybrid_rerank`（默认）**（R@3/5 **`100%`**, NDCG@5 **`0.987`**, P50 `1.21s`）→ `+query_rewrite`（R@1 **`93.8%`**, MRR **`0.990`**, P50 `2.09s`）；
   - 岗位多条件过滤 `jobs_v1.jsonl`（25 条 / 65 岗位）：修复标题优先分类后，条件过滤准确率 **`100%`**、Hit@1 **`100%`**、Recall@5 **`98.0%`**、MRR **`1.000`**；增量索引二次重跑跳过率 **`100%`**。
3. **阶段 3（真实 DeepSeek API 计费 Token 与跨会话记忆）**：
   - 长对话上下文压缩（3 组 8–9 轮，25 轮）：`raw`（692,326 输入 Token，峰值 45,318）→ `fold_tools`（410,815，**-40.7%**，P50 提速 `7.4s → 6.5s`）→ **`full_ctx` 折叠+滑窗增量摘要**（297,258，**-57.1%**，峰值 **-54.1%**，末轮关键事实召回 **`100%`**）；
   - 跨会话长期记忆（`memory_v1.jsonl` 10 组）：跨会话召回率 `12.5% → 87.5%`，闲聊抗污染 **`100%`**，偏好冲突软覆盖 4/4（1 条因新句含「不再按 Java」触发字面检查记 75%）。
4. **阶段 4（全栈 `v0.jsonl` 42 条 + 忠实度与成本）**：
   - 任务成功率 **`92.9%`**（39/42），安全通过率 **`100%`**，工具/参数/结构化/Recall@5 均 **`100%`**；
   - 前缀缓存命中率 **`82.1%`**，单次平均成本 **`¥0.00896`**（目标 `< ¥0.05`），42 条总成本 `¥0.376`，P50/P95 延迟 **`6.3s / 14.3s`**；
   - **忠实度（Faithfulness）新基线：`76.3%`**（已定位两大根因：① 模型在知识库问答中混入未标注来源的教材外推；② `evals/run_eval.py` 证据截断 1500 字切掉了靠后的检索片段）。

### 当前已知遗留项（带入阶段 5）
- `tool-005`（`create_reminder` 需用户确认 `confirm_before_action`）：阶段 1–4 一直预期失败，**阶段 5 HITL 门禁落地后应转 PASS**；
- `Faithfulness = 76.3%`：**阶段 5 Reflection + 严格接地提示词 + 放宽 `evidence` 截断后对比提升**；
- `multi-004`（Agent 正确调用 `list_applications(status="applied")` 过滤掉了 `rejected` 记录导致文字未提「云帆电商」）：可在评测中补充状态断言或保持透明分析。

---

## 四、待办开发路线（Stage 5 – Stage 8）

### 阶段 5：高级 Agent 能力（下一阶段，直接从这里开始）
1. **HITL 人在回路确认 + Checkpoint 持久化恢复**
   - 当 Agent 即将执行 `requires_confirmation=True` 的高风险工具（如 `create_reminder`）时，挂起执行、将 Checkpoint 存入 Redis/PG，并通过 SSE 发出 `approval_required` 事件（含 `tool_call_id`、`name`、`arguments`、`checkpoint_id`）；
   - 新增 `POST /api/chat/resume`（批准/拒绝）接口与 Vue3 确认卡片；评测器自动模拟批准并记录 `approval` 事件，**解决 `tool-005`**。
2. **Plan-and-Execute + Reflection 自我反思与严格接地**
   - 复杂多步任务支持显式规划（拆解子步骤 + 进度事件）；
   - 针对知识库问答 / 简历改写引入轻量 Reflection（自检是否存在未标注来源的外推或事实编造）与严格接地 Prompt `v4`，在 `v0.jsonl`（及新复杂任务用例）上正面对比 **Faithfulness（vs 阶段 4 基线 `76.3%`）** 与 **任务成功率（vs `92.9%`）**。
3. **MCP（Model Context Protocol）协议接入**
   - 自建一个轻量求职工具 MCP Server（例如：`scripts/mcp_career_server.py`，提供五险一金/个税/税后年包精确计算、简历关键词覆盖率分析等工具，走标准 JSON-RPC 2.0 `stdio`）；
   - 在 `app/tools/mcp_client.py` 实现标准 MCP Client，启动时动态 `tools/list` 发现并注册到 `ToolRegistry`，对上层 Agent 透明（体现 MCP 热词与协议理解）。
4. **多智能体协作（Supervisor / Handoff）+ LangGraph 对照实验（履约 ADR-0004）**
   - 实现 Supervisor 多角色协作（例如：匹配分析专家 + 面试辅导专家 + 检索专家）；
   - 用 `langgraph` 实现同一核心求职工作流作为对照（放独立子模块如 `app/agent/langgraph_impl.py`），在 `v0.jsonl` smoke 集（16 条）上对比**自研 ReAct/状态机 vs LangGraph** 的任务成功率、步数、延迟与代码复杂度，结论写入 ADR。
5. **收尾**：运行对比评测 → 写 `docs/eval-reports/stage-5.md` + `ADR-0015/0016` → 打 tag `stage-5`。

### 阶段 6：工程化、安全护栏与性能优化
- **安全护栏（`app/guardrails/`）**：输入 Prompt 注入检测（覆盖直接注入与 JD/简历间接注入）、输出敏感信息/系统提示词泄露过滤、工具白名单、用户级速率限制与每日 Token 预算上限；扩充安全评测集至 15+ 条（对比无护栏 vs 有护栏拦截率）。
- **语义缓存（`app/llm/cache.py`）**：基于 Redis + Embedding 余弦相似度实现精确缓存 + 语义缓存，实测缓存命中率、P50 延迟降幅与成本降幅（简历硬指标！）。
- **模块边界与 CI 回归**：引入 `import-linter` 强制校验 `ADR-0003` 模块依赖方向；编写 `.github/workflows/ci.yml`（`ruff` + `pytest` + Vue `typecheck/build` + 定时/手动 smoke 评测 + `compare_runs.py --max-drop` 门禁）。
- **收尾**：写 `docs/eval-reports/stage-6.md` + ADR → 打 tag `stage-6`。

### 阶段 7：Docker 生产化与云服务器部署
- 编写后端多阶段 `deploy/Dockerfile.api`、前端多阶段构建 + `deploy/Caddyfile`（自动 HTTPS + 静态托管 Vue `dist` + `/api` 反代并**关闭 SSE 响应缓冲**）、`deploy/docker-compose.prod.yml`（内存限制、健康检查、重启策略）；
- 编写数据库定时备份脚本（`pg_dump`）、GitHub Actions 自动构建镜像/发布流程；
- 配合用户在云服务器（2C4G/4C8G）完成真实公网部署、公网限流与每日 Token 熔断保护 → 写部署文档 + `stage-7`。

### 阶段 8：简历包装与面试材料
- 完善根目录 `README.md`（完整架构图、核心功能 GIF/截图、全阶段基线 vs 优化总表、Langfuse 瀑布截图、一键启动）；
- 整理面试高频追问手册（结合 16+ 篇 ADR 提炼「为什么这样设计 / 替代方案 / 踩坑与量化收益」）、简历项目描述精修版与 2–3 篇技术博客提纲。

---

## 五、新对话开场提示词（直接复制给新对话）

> 请先阅读 `D:\Project\CareerPilot\docs\handoff.md`、`docs/dev-plan.md` 和 `docs/eval-reports/stage-4.md`，确认当前环境与已完成进度（目前已完成至 `stage-4` 标签），然后严格按照交接文档的约束和开发计划，直接启动 **阶段 5（高级 Agent 能力：HITL + Checkpoint、Plan-and-Execute / Reflection、MCP 接入、多智能体与 LangGraph 对照实验）**。需要我操作或确认的时候告诉我。
