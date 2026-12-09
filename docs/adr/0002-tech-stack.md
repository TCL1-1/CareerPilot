# ADR-0002: 技术栈选型

- 状态：Accepted
- 日期：2026-12-09
- 阶段：0

## 背景

约束：本地开发机为 Windows、16GB 内存；最终部署到 2C4G~4C8G 的云服务器；个人项目，需要控制成本和运维复杂度。

## 决策

| 层 | 选择 |
|---|---|
| 语言 / 依赖管理 | Python 3.11+，uv |
| Web | FastAPI + Pydantic v2（异步、原生支持 SSE、自动生成 OpenAPI） |
| LLM | **DeepSeek API**（OpenAI 兼容协议）。对话 / 工具调用用通用对话模型，深度推理环节评估推理模型；具体型号与参数在阶段 1 用评测数据确定 |
| Embedding / Rerank | API 优先（bge-m3 / bge-reranker 系列），保留本地 CPU 小模型的切换能力 |
| 存储 | PostgreSQL 16 + pgvector（业务数据 + 向量 + 全文检索放在一个库里）；Redis |
| 前端 | Vue3 + TypeScript + Vite + Pinia + Naive UI |
| 可观测 | Langfuse（开发期用云版） |
| 部署 | Docker Compose + Caddy，GitHub Actions |

## 备选方案

| 决策点 | 备选 | 未选原因 |
|---|---|---|
| 同时接入多家模型供应商 | 可做降级与对比 | 前期增加配置与调试成本；模型网关仍按"供应商无关"的接口设计，以后需要时再加，不改上层代码 |
| 本地部署 LLM（Ollama） | 不花 API 费用 | 16GB 内存只能跑 7B 量化模型，效果差、速度慢；API 开发期成本只有几十元 |
| Milvus / Qdrant | 专业向量库 | 多一个服务、更占内存；数据量在十万级以下时 pgvector 足够 |
| Elasticsearch 做 BM25 | 功能强 | 很占内存（JVM），PG 全文检索 / rank_bm25 已够用 |
| Next.js / React | AI 组件生态丰富 | 后端已用 FastAPI，用不上 SSR；Vue 构建产物是静态文件，部署更轻；作者更熟悉 Vue，国内岗位需求也大 |
| Flask / Django | 成熟 | 异步与流式支持不如 FastAPI 自然 |

## 后果

- 正面：本地常驻服务只有 PG + Redis（< 1GB 内存）；开发环境与生产环境一致。
- 负面 / 风险：依赖第三方 API 的稳定性 → 通过模型网关的超时、重试，以及在 DeepSeek 不同模型之间降级来缓解（阶段 1/6）。
- 验证方式：阶段 7 在 2C4G 机器上的内存占用与 P50 延迟。
