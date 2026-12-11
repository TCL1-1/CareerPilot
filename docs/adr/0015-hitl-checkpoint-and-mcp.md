# ADR-0015: HITL 人在回路 Checkpoint 持久化与标准 MCP 协议接入

- 状态：Accepted
- 日期：2026-12-11
- 阶段：5

## 背景

1. **高风险工具不可静默执行**：阶段 1–4 已在 `ToolRegistry` 预留 `requires_confirmation=True`（例如 `create_reminder`），但 ReAct 循环尚未拦截挂起，导致 `tool-005`（`confirm_before_action`）一直未通过，且真实生产中具有写外部状态/通知副作用的工具必须等待用户确认。
2. **工具扩展需要标准化协议**：业务工具写死在 `app/tools/builtin.py` 中耦合度高，且业界自 2025 年起已形成 **MCP（Model Context Protocol）** 事实标准；我们需要在不破坏本地 `ToolRegistry` 简洁性的前提下接入标准外部 MCP 工具服务端。

## 决策

### 1. HITL 暂停/恢复与 Redis Checkpoint（`app/agent/checkpoint.py`、`app/agent/react.py`）
- 当同一轮 LLM 返回多个 `tool_calls` 时，将其分为 `safe_calls` 与 `gated_calls`（`spec.requires_confirmation == True`）：
  - `safe_calls` 立即并行执行并写回 `history`；
  - 若存在 `gated_calls`，生成 `Checkpoint`（记录 `checkpoint_id`、`session_id`、`step`、`pending_calls`、当前 `history` 快照与上下文摘要状态），持久化至 `RedisCheckpointStore`（TTL 默认 3600s，无 Redis 时回退内存），通过 SSE 推送 `approval_required` 事件后干净退出当前请求。
- 新增 `POST /api/chat/resume` 接口，前端用户点击「确认执行」或「拒绝取消」后：
  - 批准：推送 `approval(approved=True)`，执行工具（支持 `edited_arguments` 微调参数），删除已消费 Checkpoint 并从 `step + 1` 继续 ReAct 循环；
  - 拒绝：推送 `approval(approved=False)`，**不执行工具**，向 `history` 注入 `rejected_by_user` 结果提示模型尊重用户决定并告知已取消。

### 2. 标准 MCP JSON-RPC 2.0 `stdio` 客户端与服务端（`app/tools/mcp_client.py`、`scripts/mcp_career_server.py`）
- 直接基于 Python `asyncio.create_subprocess_exec` 实现标准 MCP `2024-11-05` JSON-RPC 2.0 `stdio` 协议（`initialize` → `notifications/initialized` → `tools/list` → `tools/call`，强制 `PYTHONUTF8=1` 避免 Windows 中文乱码）。
- 在 `ToolRegistry` 新增 `register_external(name, description, parameters_schema, handler, source="mcp")`，启动时动态发现 MCP 工具的 `inputSchema` 并挂载为普通工具，对 ReAct / Plan-Execute / Supervisor / LangGraph 完全透明。
- 配套自建求职领域 MCP Server（`scripts/mcp_career_server.py`），提供两项确定性计算工具：
  - `calc_net_salary`：基于中国 7 级累进个税与主流城市五险一金基数/比例计算税后现金与含双边公积金总包；
  - `analyze_resume_keywords`：基于确定性词表计算简历-JD 的 ATS 关键词覆盖率与缺失词。

## 备选方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| **Redis Checkpoint + SSE `approval_required` + `/api/chat/resume`（本方案）** | HTTP/SSE 无状态友好，不长时间占用后端协程或阻塞连接，支持页面刷新后恢复 | 需要序列化历史与步骤状态 |
| 在单条 SSE 连接内 `asyncio.Event.wait()` 挂起等待 | 实现略短 | 占死 Worker 连接，反向代理超时即断线，重启进程状态丢失 |
| 引入官方 `mcp` Python SDK | 封装全 | 引入额外依赖树（`anyio`/`starlette` 版本约束），隐藏 JSON-RPC 握手细节 |
| **自写轻量标准 MCP JSON-RPC 2.0 `stdio` 客户端（本方案）** | 零额外依赖（~160 行）、跨平台 UTF-8 稳定、面试能讲清协议帧与生命周期 | 暂只实现 `stdio` + `tools` 子集（未覆盖 `SSE` 传输与 `resources/prompts`） |

## 后果

- 正面：`tool-005`（批准）与 `stage5_v1` 中 `s5-hitl-001/002`（批准/拒绝零副作用）、`s5-mcp-001~003`（单次/并行税后计算与 ATS 覆盖率）全部 **100% 通过**；FastAPI 启动时零侵入挂载外部 MCP 工具。
- 负面 / 风险：当前 MCP Server 作为单子进程常驻，通过 `asyncio.Lock` 串行读写 stdio 管道，高并发场景下可升级为连接池或 MCP Streamable HTTP 传输。
- 验证方式：`tests/test_stage5.py`（真实本地 MCP stdio 子进程测试 + HITL 批准/拒绝单测与 API SSE 测试）与 [阶段 5 评测报告](../eval-reports/stage-5.md)。
