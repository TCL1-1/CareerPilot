# ADR-0009: RAG 链路选型（切块、混合检索、Rerank、Query 改写与增量索引）

- 状态：Accepted
- 日期：2026-12-10
- 阶段：2

## 背景

阶段 1 评测报告指出：在 7 篇种子知识库上，简单关键词匹配就拿到 `Recall@5 = 100%`，无法区分检索策略优劣。阶段 2 将知识库扩充至 **42 篇**多章节技术与求职文档，并构建了包含精确术语（`exact`）、口语语义（`semantic`）与易混淆主题（`confuser`）的 **65 条评测集**（`evals/datasets/rag_v1.jsonl`），在此基础上对比切块、召回、重排与查询改写策略。

## 决策

1. **向量存储**：PostgreSQL 16 + `pgvector`（`HNSW` 余弦距离索引 `<=>`），与业务表同库存储，省去独立向量库内存与同步开销（[ADR-0002](0002-tech-stack.md)）。
2. **Embedding 与 Rerank 模型**：通过硅基流动 API 调用 `BAAI/bge-m3`（1024 维，中英混合强）与 `BAAI/bge-reranker-v2-m3`，本机与云服务器零显存/低内存开销。
3. **默认切块策略**：`markdown` 标题感知递归切块（为每个 chunk 注入 `【文档标题 > 章节标题】` 前缀，上限 550 字符，重叠 80 字符），保留章节语境。
4. **默认在线检索模式**：**`hybrid_rerank`**（BM25 + pgvector 余弦相似度经 RRF `k=60` 融合取 Top-20 → `bge-reranker-v2-m3` 精排 Top-5），**默认关闭 `query_rewrite`**（通过 `RAG_QUERY_REWRITE=true` 按需开启）。
5. **增量索引**：对每篇文档与岗位计算 SHA-256 `content_hash`，重跑索引时自动跳过未修改内容、仅重嵌变更项并清理已删文档。

## 实测消融数据（PostgreSQL + pgvector HNSW，`rag_v1.jsonl`，65 条 / 42 篇文档）

| 配置 | Recall@1 | Recall@3 | Recall@5 | MRR | NDCG@5 | P50 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `fixed / bm25`（基线） | 80.0% | 92.3% | 97.7% | 0.899 | 0.912 | 5 |
| `markdown / bm25` | 76.2% | 93.8% | 97.7% | 0.871 | 0.894 | 5 |
| `markdown / vector` | 88.5% | 95.4% | 96.9% | 0.950 | 0.949 | 554 |
| `markdown / hybrid` (RRF) | **92.3%** | **99.2%** | **100.0%** | **0.985** | 0.984 | 610 |
| **`markdown / hybrid_rerank`（默认）** | 92.3% | **100.0%** | **100.0%** | 0.982 | **0.987** | 1208 |
| `markdown / hybrid_rerank + rewrite` | **93.8%** | 100.0% | 100.0% | **0.990** | **0.992** | 2091 |

## 备选方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| **混合检索 + Rerank，默认关 Query 改写（本方案）** | Recall@3/5 均达 100%，MRR 0.982，延迟可控在 ~1.05s | 比纯混合检索多 ~600ms 重排耗时 |
| 默认开启 LLM Query 改写 | Recall@1 再 +1.5 pp（93.8%）、MRR +0.010（0.992） | 额外一次 LLM 调用使检索延迟翻倍至 ~2.0s，性价比偏低；改为可配置开关 |
| 纯向量检索（`vector`） | 省去 BM25 索引 | 对缩写/代码标识略弱，Recall@5（96.9%）反不如混合检索（100%） |
| 本地 CPU 跑 `bge-small` + `bge-reranker-base` | 零 API 费用 | 模型效果弱于 `bge-m3`，且在 2C4G 云服务器上内存吃紧、延迟高 |

## 后果

- 正面：知识库检索指标相比纯 BM25 基线大幅跃升（Recall@1 +12.3~16.1 pp，MRR +0.083~0.111），且在线延迟可控。
- 负面 / 风险：依赖硅基流动 API 可用性 → 在 `KnowledgeRetriever` 中实现自动降级（无 Reranker 时退化为 `hybrid`，无 Embedder 时退化为 `bm25`），保证核心功能不宕机。
- 验证方式：阶段 2 评测报告 [stage-2.md](../eval-reports/stage-2.md) 与 `v0.jsonl --with-rag` 端到端回归测试。
