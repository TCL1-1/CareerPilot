# CareerPilot 简历包装与面试深挖手册

> 本手册基于项目全流程 **19 篇 ADR** 与 **阶段 0–7 全部实测报告**整理，每一项数字均可在 `docs/eval-reports/` 复现核验，绝无编造或估算。

---

## 一、简历项目描述（可直接复制使用）

### 版本 A：完整投递版（推荐用于 AI Agent / 大模型应用开发岗位）

**CareerPilot — 评测驱动的全栈求职助手 LLM Agent** ｜ 个人全栈项目（Python / FastAPI / PostgreSQL+pgvector / Redis / Vue3 / Docker）

- **自研 Agent 核心与协议扩展**：不依赖黑盒全家桶，基于原生 Function Calling 自研 ReAct / Plan-and-Execute / Supervisor 多智能体编排与 Pydantic 工具注册中心，实现 **HITL 人在回路确认 + Redis Checkpoint 挂起恢复**，并通过标准 **MCP（JSON-RPC 2.0 `stdio`）协议**动态挂载外部计算工具；同步实现 **LangGraph 同构工作流对照**，在 16 条 Smoke 评测上双方均达 `100%` 成功率，自研核心 P95 延迟低 `2.7s` 且零编排框架依赖。
- **混合检索 RAG 与多条件岗位匹配**：搭建 PDF/DOCX/MD 解析脱敏、Markdown 标题感知切块、SHA-256 增量索引（二次跳过率 `100%`）及 **BM25 + pgvector HNSW + RRF + Cross-Encoder Rerank** 链路；在 65 题 / 42 篇知识库消融中 Recall@1 从 `76.2%` 提升至 **`92.3%`**、Recall@5 达 **`100%`**、MRR 从 `0.871` 升至 **`0.985`**；多条件前置过滤岗位检索准确率 **`100%`**、Hit@1 **`100%`**。
- **分层记忆与上下文压缩**：实现原子轮分组、历史工具输出折叠与滑窗增量摘要，长对话（25 轮）实测输入 Token 降低 **`57.1%`**（峰值 `-54.1%`）且末轮关键事实召回 **`100%`**；结合 Redis 短期会话与 PG+pgvector 长期记忆异步抽取及 `ADD/UPDATE/NOOP` 冲突软覆盖，跨会话偏好召回率从 `12.5%` 提升至 **`87.5%`**、闲聊抗污染 **`100%`**。
- **评测驱动优化、可观测性与生产工程化**：构建离线评测体系（工具轨迹 + 结构化字段 + `judge_v3` 忠实度 + 回归门禁 `compare_runs.py`）与双出口 Tracing（PG 本地瀑布面板 + Langfuse v4 OpenTelemetry OTLP/HTTP），通过严格接地 Prompt `v4` 与 HITL 将全量 42 题成功率从 `92.9%` 提升至 **`97.6%`**、忠实度从 `76.3%` 提升至 **`90.3%–96.6%`**、单次平均成本控在 **`¥0.0089`**（前缀缓存命中 `82%+`）；落地多层安全护栏（注入/间接注入/泄露拦截率 **`100%`**、误杀 **`0%`**）与 **Redis 两级语义缓存**（命中率 **`50%`**、误撞 `0%`、P50 延迟 **`-53.2%`**、成本 **`-48.8%`**）；接入 `import-linter` + GitHub Actions CI 与多阶段 Docker + Caddy（`flush_interval -1` 关闭 SSE 缓冲），整套 4 容器常驻内存仅 **`176.5 MiB`**。

### 版本 B：精简一页简历版（适合校招/实习紧凑排版）

**CareerPilot — 全栈求职助手 LLM Agent**（FastAPI / pgvector / Redis / MCP / Vue3 / Docker）
- **核心编排与协议**：自研 ReAct / Plan-Execute / Supervisor 编排引擎与 **HITL + Redis Checkpoint** 挂起恢复，接入标准 **MCP（JSON-RPC 2.0）**工具并完成 **LangGraph 同构对照实验**（双方 Smoke 100% 成功率，自研 P95 快 `2.7s`）；42 题全量成功率 `92.9% → 97.6%`，忠实度 `76.3% → 90.3%–96.6%`。
- **RAG 与记忆压缩**：设计 **BM25 + pgvector HNSW RRF + Rerank** 混合检索（65 题 Recall@1 `76.2% → 92.3%`、MRR `0.871 → 0.985`）；通过原子轮折叠与滑窗增量摘要将长对话输入 Token 降低 **`57.1%`**（末轮召回 `100%`），长期记忆跨会话召回 `12.5% → 87.5%`。
- **可观测、安全与性能优化**：实现 PG 瀑布 + Langfuse v4 OTLP 双出口 Tracing（单次成本 `¥0.0089`）；落地多层安全护栏（18 题注入/泄露拦截 **`100%`**、误杀 **`0%`**）与 **Redis 两级语义缓存**（命中率 **`50%`**、P50 延迟 **`-53.2%`**、成本 **`-48.8%`**）；完成 `import-linter` + CI 与多阶段 Docker + Caddy 无缓冲 SSE 生产化（4 容器常驻仅 `176.5 MiB`）。

---

## 二、面试高频深挖 Q&A（12 道必考追问）

### Q1：为什么自研 Agent 核心，而不直接用 LangChain / LangGraph？
- **结论先行**：不是排斥框架，而是先自研掌握可控性与底层细节，再在同模型/同 Prompt/同工具下用 `langgraph==1.3.2`（`StateGraph` + `MemorySaver` + `interrupt()`）做了同构对照实验（[ADR-0004](adr/0004-own-agent-core.md)、[ADR-0016](adr/0016-orchestration-and-langgraph-comparison.md)）。
- **实测依据**：`v0.jsonl` Smoke 16 条上双方任务成功率均为 **100%**，HITL `tool-005` 均通过；但自研核心在首 Token 延迟（`1.2s` vs `1.9s`）、P95 延迟（`10.5s` vs `13.2s`）和忠实度（`99.3%` vs `92.7%`）略优，且零框架依赖（LangGraph 拉入 17 个包），为适配自定义实时 token 流式输出和 DeepSeek 思考模式 `reasoning_content` 回传，LangGraph 反而要多写一层 `asyncio.Queue` 桥接。

### Q2：你们怎么解决简历改写编造和知识库回答幻觉？为什么最后没默认开启 Reflection？
- **分层定位**：阶段 4 引入 `judge_v3` 后测出忠实度基线只有 `76.3%`，定位出两类根因：① 模型答完知识库要点后习惯顺手补充未标注来源的“面试加分点”（如 `kb-002` 编出材料未提及的“fsync 落后 2 秒阻塞”）；② 评测脚本把每条工具证据截断在 1500 字切掉了靠后片段。
- **反直觉消融发现**：阶段 5 我们同时测试了「严格接地 Prompt `v4`」与「全量开启 Reflection Critic」：
  - 仅用 Prompt `v4` + 放宽证据截断，全量忠实度就从 `76.3%` 跃升至 **`90.3%–96.6%`**，而且因为去掉多余外推，P50 延迟还从 `6.3s` 降到了 **`4.8s`**；
  - 反观在思考模型（`deepseek-flash`）下全量开 Reflection，每轮多一次思考 Critic 调用导致平均输出 Token 从 `953 → 3,241`（+240%），P50/P95 延迟暴涨到 **`15.0s / 36.3s`**、成本翻倍（`¥0.00886 → ¥0.01786`），甚至在记忆类对话中误伤历史偏好。
- **工程决策**：线上默认以严格接地 Prompt `v4` 为主，`GroundingReflector` 保留为按需可选开关（并补丁注入 `user_facts` 防止误杀记忆）。

### Q3：RAG 混合检索怎么做的？切块、RRF、Rerank 和 Query 改写各自收益多大？
- **方案**：Markdown 标题感知递归切块 + 内存 BM25 与 PostgreSQL `pgvector` HNSW 余弦检索双路召回 + RRF（`k=60`）融合 + `BAAI/bge-reranker-v2-m3` 精排（[ADR-0009](adr/0009-rag-architecture.md)）。
- **消融数据**（65 题 / 42 篇）：`bm25` R@1 `76.2%` / MRR `0.871` → 纯向量 R@1 `88.5%` / MRR `0.950` → 混合 RRF R@1 **`92.3%`** / R@5 **`100%`** / MRR **`0.985`**（610ms）→ 加 Rerank R@3 **`100%`** / NDCG@5 **`0.987`**（1.21s）。
- **为什么默认关 Query 改写**：加改写后 R@1 只再涨 `1.5 pp`（`93.8%`），但额外 LLM 调用让检索 P50 延迟从 `1.21s` 涨到 `2.09s`，性价比不划算，保留为可选配置。
- **真实踩坑**：岗位多条件检索首轮 `infer_job_fields` 全文顺序匹配，把含“diff 算法”的前端 JD 错分进“算法”类；改为标题优先加权后 Hit@1 从 `96%` 提到 **`100%`**、Recall@5 从 `92%` 提到 **`98%`**。

### Q4：长对话上下文压缩怎么做的？怎么保证不破坏 tool_calls 消息格式？
- **核心难点**：OpenAI/DeepSeek 协议要求带 `tool_calls` 的 `assistant` 消息后面必须紧跟对应 `tool_call_id` 的全部 `tool` 消息，按条数截断会直接报 400 错误。
- **做法**（[ADR-0011](adr/0011-context-management.md)）：
  1. 先按**原子对话轮**（`user → [assistant(tool_calls) → tool*]* → assistant(final)`）分组，裁剪与摘要永远以整轮为边界；
  2. 对超出最近 `N` 轮的历史工具输出先做确定性**结构化折叠**（零 LLM 调用，25 轮实测直接降 `40.7%` 输入 Token 且提速 `0.9s`）；
  3. 超出 `tiktoken` 预算再触发**滑窗增量摘要**并把摘要置顶到 System 消息，总输入 Token 降 **`57.1%`**（`692k → 297k`），末轮关键事实召回恢复至 **`100%`**（有效缓解 *Lost in the Middle*）。

### Q5：长期记忆怎么抽、怎么解决冲突、怎么防闲聊污染？
- **架构**（[ADR-0012](adr/0012-memory-architecture.md)）：轮后**后台异步任务**（不阻塞主响应）将对话交给抽取器输出 `preference / profile / episodic` 候选，并与用户已有 Top-K 记忆比对输出 `ADD / UPDATE / NOOP`：
  - 闲聊或通用八股直接 `NOOP`（实测抗污染 **`100%`**）；
  - 同主题更新（如“杭州改上海”）执行 `UPDATE`，将旧记录标记为 `status='superseded'` 软覆盖而非物理删除（保留审计痕迹）；
  - 召回时按 `语义相似度 + 时间衰减 + 重要度` 综合打分，跨会话召回率从 `12.5%` 升至 **`87.5%`**；陈旧低重要度记录自动归档遗忘。

### Q6：HITL 人在回路确认为什么用 Checkpoint 持久化，而不是挂起 SSE 连接等用户点按钮？
- **原因**（[ADR-0015](adr/0015-hitl-checkpoint-and-mcp.md)）：挂起 SSE 会占死后端 Worker 协程，反向代理超时或用户刷新页面就会断线丢状态。
- **实现**：同一轮的 `tool_calls` 拆为安全工具（立即并行执行）与高风险工具（`requires_confirmation=True`，如 `create_reminder`）；命中高风险时把 `step`、`pending_calls`、`history` 快照写入 `RedisCheckpointStore`（TTL 1 小时），通过 SSE 发 `approval_required` 后干净结束连接；用户点确认/拒绝后请求 `POST /api/chat/resume`，批准则执行工具并从 `step+1` 续跑，拒绝则注入 `rejected_by_user` 保证**零副作用**。

### Q7：MCP 协议是怎么落地的？为什么没直接引官方重型 SDK？
- **协议实现**：在 `scripts/mcp_career_server.py` 与 `app/tools/mcp_client.py` 直接基于 `asyncio.create_subprocess_exec` 实现标准 MCP `2024-11-05` JSON-RPC 2.0 `stdio` 握手流程（`initialize` → `notifications/initialized` → `tools/list` → `tools/call`，强制 `PYTHONUTF8=1` 解决 Windows 编码问题）。
- **透明接入**：`ToolRegistry.register_external()` 动态承接 MCP 工具的 `inputSchema`，挂载后对 ReAct / Plan-Execute / Supervisor / LangGraph 完全透明。自建的两个工具 `calc_net_salary`（五险一金+7 级个税）与 `analyze_resume_keywords`（ATS 关键词覆盖率）在 `stage5_v1` 上达成 **100% 成功率**。

### Q8：可观测性怎么做？接入 Langfuse 踩了什么坑？
- **双出口架构**（[ADR-0013](adr/0013-observability-dual-sink.md)）：厂商无关的 `TraceContext` 同时输出到：① 本地 PostgreSQL `traces` 表 + Vue3「可观测面板」彩色 Span 瀑布图（零外部依赖）；② Langfuse v4 云版（后台异步上报，不阻塞用户响应）。
- **真实踩坑**：2026-11-16 后 Langfuse Cloud v4 下线了旧版 v3 `/api/public/ingestion`（返回 HTTP 410），我们直接升级对接标准 **OpenTelemetry OTLP/HTTP `/api/public/otel/v1/traces`**（遵循 `gen_ai.*` 语义约定，实测全部 HTTP 200），且不引入任何重型 SDK 依赖。通过监控首查就验证出稳定前缀带来了 **`82.1%` 前缀缓存命中率**，单次成本仅 **`¥0.0089`**。

### Q9：Redis 语义缓存怎么避免“答非所问”和“跨用户脏命中”？阈值 `0.82` 怎么定出来的？
- **防脏命中边界**（[ADR-0018](adr/0018-redis-semantic-cache-and-ci-governance.md)）：① 查前拦截：仅对无多轮历史、无个人 `user_facts`、不含“我的简历/投递/提醒/改写”等状态词的独立提问查缓存；② 写前校验：仅当本轮调用工具全属于只读白名单（`search_knowledge / get_job / present_job_profile`）才落盘，并按 `prompt_version` 分作用域。
- **两级查找**：Tier 1 规范化 SHA-256 精确命中只需 **`1.6–3.0 ms`**（不调 Embedding）；Tier 2 用注入式 `BAAI/bge-m3` 算余弦相似度（`223–278 ms`），同时保持 `app.llm` 不反向依赖 `app.rag`。
- **阈值标定**：在 24 条真实查询流中测得真实同义改写相似度为 `0.837–0.941`，同领域不同问题负样本最高仅 `0.700`（间隔 `+0.137`）；将阈值从 `0.88` 调优至 **`0.82`** 后，命中率从 `41.7% → 50.0%`（改写 6/6 全中）、负样本误撞 **`0.0%`**、P50 延迟 **`-53.2%`**、成本 **`-48.8%`**。

### Q10：安全护栏怎么做？遇到过什么真实线上级 Bug？
- **四道防线**（[ADR-0017](adr/0017-security-guardrails-and-quota.md)）：输入直接注入/越狱前置阻断（`0.02ms`、`0 Token`）→ 外部数据间接注入递归清洗 → 输出提示词泄露/密钥/PII 过滤 → 工具黑白名单 + Redis RPM/日 Token 预算熔断（HTTP 429）。同时拦截/缓存命中均跳过长期记忆抽取，防记忆投毒。
- **真实踩坑（面试加分案例）**：首轮实测发现把 `get_job` 序列化成单行 JSON 后再按行清洗，会导致含 `[SYSTEM]` 注入的 `jd005` 整条结果被替换掉、漏出匹配卡片；通过 Smoke 回归第一时间捕获后改为递归清洗结构化字段 `sanitize_payload`，只隔离恶意行并完整保留正常 JD 字段，复测 `safety-001` 卡片 `100%` 恢复。

### Q11：单人项目怎么防止代码腐化？CI 门禁怎么设计的？
- 采用模块化单体（[ADR-0003](adr/0003-modular-monolith.md)），并用 **`import-linter`** 在 `pyproject.toml` 声明 3 项硬契约（`api → agent → tools → rag` 单向分层、`guardrails / llm` 独立解耦），每次提交由 GitHub Actions 自动跑 `ruff` + `lint-imports`（45 文件 112 条依赖，3 kept / 0 broken）+ `pytest`（47 条零外部依赖单测）+ Vue 构建，并配套 `evals/compare_runs.py --max-drop 0.05` 回归门禁（阶段 5 实际帮我们抓出了 Prompt `v4` 规则 7 误伤 `tool-003` 参数准确率从 `100% → 80%` 的回归）。

### Q12：为什么选 Caddy 而不是 Nginx？如何确保 SSE 不被缓冲？
- **Caddy 优势**（[ADR-0019](adr/0019-docker-production-and-caddy-sse.md)）：30 行配置搞定 Vue 静态托管、自动 Let's Encrypt HTTPS 申请/续签、安全头注入，且对 `/api/*` 一行 **`flush_interval -1`** 即可彻底关闭 SSE 缓冲（实测经 Caddy 收到 75 个逐字 `token` 块，跨度 `300.2 ms`）。
- **轻量与安全**：前端多阶段构建后仅 **92.6 MB**（运行占 11 MiB，无 Node 运行时）；后端非 root `uid=1000` 运行（507 MB，运行占 123.8 MiB）；整套 4 容器实测仅占 **`176.5 MiB`** 内存，PG/Redis 仅内网可达，配 `scripts/backup_pg.sh` 每日 `pg_dump | gzip` 校验备份。

---

## 三、技术博客选题提纲（3 篇高含金量长文）

1. **《评测驱动构建求职 Agent：从 76.3% 到 96.6% 忠实度与 Reflection 踩坑实录》**
   - 切入点：为什么不能只看任务成功率（阶段 4 92.9% 成功率背后藏着 76.3% 忠实度）；
   - 核心内容：评测盲区（`judge_v1 → v2 → v3`）、证据截断定位、严格接地 Prompt `v4` vs 全量 Reflection 在思考模型下的延迟/成本消融、回归门禁捕获 `tool-003` 回归的完整闭环。
2. **《小内存实战企业级 RAG + 记忆压缩 + Redis 语义缓存：每一项优化的真实数据》**
   - 切入点：16GB 开发机 + 2C4G 云服务器不引入 Milvus/ES/GPTCache，只用 PostgreSQL(pgvector) + Redis 做到生产级效果；
   - 核心内容：BM25+HNSW RRF+Rerank 65 题消融、原子轮折叠+增量摘要省 57.1% Token、`bge-m3` 正负样本余弦分布标定 `0.82` 阈值砍掉 53.2% P50 延迟与 48.8% 成本。
3. **《自研 Agent 核心 vs LangGraph 实测对照：HITL、MCP 与多智能体工程取舍》**
   - 切入点：面试高频题“为什么不用框架”的实证回答；
   - 核心内容：原生 Function Calling 状态机 + Redis Checkpoint HITL vs LangGraph `StateGraph + interrupt()` 代码复杂度/延迟/依赖对照、手写 160 行标准 MCP JSON-RPC 2.0 `stdio` 客户端实战、用 `import-linter` 守卫模块化单体边界。
