# 架构设计（v0）

## 1. 总体架构

模块化单体（Modular Monolith）：一个 FastAPI 进程，内部按职责分包，包之间只通过显式接口调用。理由见 [ADR-0003](adr/0003-modular-monolith.md)。

```mermaid
flowchart TD
    UI["Vue3 + TypeScript"] -->|"HTTP + SSE"| API["API 层 (FastAPI)"]
    API --> Guard["guardrails: 输入检查"]
    Guard --> Orch["agent: 编排器"]
    Orch --> Ctx["context: Token 预算 / 压缩"]
    Orch --> Prompt["prompts: 模板 / 版本"]
    Orch --> Mem["memory: 短期 / 长期"]
    Orch --> Tools["tools: 注册中心 + MCP"]
    Tools --> RAG["rag: 混合检索 + Rerank"]
    Orch --> GW["llm: 模型网关"]
    GW --> LLM["DeepSeek API (OpenAI 兼容)"]
    RAG --> PG[("PostgreSQL + pgvector")]
    Mem --> PG
    Tools --> PG
    Mem --> Redis[("Redis")]
    GW --> Redis
    Orch -.->|"trace"| Obs["observability: Langfuse"]
```

## 2. 一次请求的生命周期

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as API
    participant O as 编排器
    participant C as 上下文管理
    participant L as 模型网关
    participant T as 工具
    U->>A: POST /chat (SSE)
    A->>O: run(session_id, message)
    O->>C: 组装上下文 (system + 记忆 + 历史 + 消息)
    loop 直到产出最终答案或达到 max_steps
        O->>L: chat(messages, tools)
        L-->>O: 文本 或 tool_calls
        O->>T: 执行 tool_calls (校验参数、超时、重试)
        T-->>O: 结果 (截断后写回上下文)
        O-->>A: 事件流: step / tool_call / tool_result
    end
    O-->>A: final_answer
    A-->>U: SSE: token ... done
    O->>O: 异步: 记忆抽取、trace 上报
```

## 3. 模块职责与接口

| 模块 | 职责 | 对外接口（草案） |
|---|---|---|
| `llm` | 统一多家模型、重试、降级、缓存、计费 | `chat(messages, tools?, stream?) -> ChatResult` |
| `tools` | 装饰器注册、Schema 生成、参数校验、执行 | `@tool`、`registry.schemas()`、`registry.call(name, args)` |
| `agent` | ReAct 循环、终止条件、事件流 | `Agent.run(...) -> AsyncIterator[Event]` |
| `prompts` | 模板加载、版本号、渲染 | `render(name, version, **vars)` |
| `context` | Token 计数、预算分配、压缩 | `build(session, budget) -> list[Message]` |
| `memory` | 会话历史、长期记忆抽取与检索 | `recall(user, query)`、`extract(turns)` |
| `rag` | 解析、切块、索引、检索、重排 | `search(query, top_k) -> list[Chunk]` |
| `guardrails` | 注入检测、脱敏、输出审核 | `check_input()`、`check_output()` |
| `observability` | trace、指标 | `span(...)` 上下文管理器 |

## 4. 核心数据模型（草案）

```mermaid
erDiagram
    USER ||--o{ SESSION : has
    USER ||--o{ RESUME : owns
    USER ||--o{ JOB : saves
    USER ||--o{ APPLICATION : tracks
    USER ||--o{ MEMORY : has
    SESSION ||--o{ MESSAGE : contains
    APPLICATION }o--o| JOB : refers
    KB_DOC ||--o{ KB_CHUNK : split_into
    MEMORY {
        uuid id
        text content
        string type
        vector embedding
        float importance
        timestamp last_accessed
    }
    KB_CHUNK {
        uuid id
        text content
        vector embedding
        tsvector tsv
    }
```

## 5. 部署拓扑（目标）

单台云服务器（2C4G 起），Docker Compose：`caddy`（HTTPS + 托管 Vue 静态文件 + 反代 `/api`）、`api`、`postgres`、`redis`。Langfuse 开发期使用云版。
