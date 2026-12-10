# 阶段 2 评测报告：RAG 与多条件岗位匹配

- 日期：2026-12-10
- Git tag：`stage-2`
- 后端环境：PostgreSQL 16 + `pgvector`（HNSW 余弦索引）+ Redis（Docker Compose，总内存上限 640 MB）
- 模型：Embedding `BAAI/bge-m3`（1024 维）、Rerank `BAAI/bge-reranker-v2-m3`（SiliconFlow API）；Agent `deepseek-flash`（Prompt `v3`）；Judge `deepseek-v4-pro`（`judge_v2`）

## 1. 本阶段交付内容

- **文档解析与脱敏**（`app/rag/parser.py`）：支持 PDF / DOCX / Markdown / TXT 简历解析与手机号/邮箱正则脱敏（US-12）。
- **双切块策略**（`app/rag/chunker.py`）：`fixed` 定长滑窗 vs `markdown` 标题上下文感知递归切块。
- **混合检索引擎**（`app/rag/retriever.py`）：BM25 + pgvector HNSW 余弦检索 + RRF（`k=60`）融合 + Cross-Encoder Rerank + 可选 LLM Query 改写，且支持无 API 时自动降级。
- **多条件岗位匹配**（`app/rag/job_search.py`）：SQL Metadata Pre-filtering（实习/全职/兼职、城市、岗位方向、最低薪资）+ 简历语义向量/BM25 混合召回 + Rerank 精排（US-13），及一键粘贴 JD 入库（US-14）。
- **增量索引器**（`app/rag/indexer.py`、`scripts/index_data.py`）：基于 SHA-256 `content_hash` 跳过未变文档。
- **语料与前端**：知识库扩充至 **42 篇**（179 个 chunk）、仿真岗位池 **65 个**；Vue3 前端新增「上传简历」「粘贴 JD 入库」弹窗及匹配岗位卡片。

---

## 2. 知识库检索消融对比（PostgreSQL + pgvector HNSW，`rag_v1.jsonl` 65 条 / 42 篇）

运行命令：`uv run python -m evals.run_rag_eval --label stage2-pg-ablation`

| 配置 | Recall@1 | Recall@3 | Recall@5 | MRR | NDCG@5 | semantic R@5 | exact R@5 | confuser R@5 | P50 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `fixed / bm25`（基线） | 80.0% | 92.3% | 97.7% | 0.899 | 0.912 | 97.1% | 100.0% | 96.7% | 5 |
| `markdown / bm25` | 76.2% | 93.8% | 97.7% | 0.871 | 0.894 | 97.1% | 100.0% | 96.7% | 5 |
| `markdown / vector` | 88.5% | 95.4% | 96.9% | 0.950 | 0.949 | 95.7% | 100.0% | 96.7% | 554 |
| `markdown / hybrid` (RRF) | **92.3%** | **99.2%** | **100.0%** | **0.985** | 0.984 | 100.0% | 100.0% | 100.0% | 610 |
| **`markdown / hybrid_rerank`（默认）** | 92.3% | **100.0%** | **100.0%** | 0.982 | **0.987** | 100.0% | 100.0% | 100.0% | 1208 |
| `markdown / hybrid_rerank + rewrite` | **93.8%** | 100.0% | 100.0% | **0.990** | **0.992** | 100.0% | 100.0% | 100.0% | 2091 |

### 关键观察（相对 `markdown / bm25` 基线）

1. **混合检索 RRF 收益最大**：Recall@1 从 76.2% 升至 **92.3%（+16.1 pp）**，Recall@5 从 97.7% 升至 **100.0%**，MRR 从 0.871 升至 **0.985（+0.114）**；尤其在口语无术语查询（如 `rag-051` MVCC、`rag-062` Prefix Caching）上，BM25 的 MRR 为 `0.00–0.20`，混合检索直接提到 `1.00`。
2. **Rerank 精排补齐最后 1%**：Recall@3 达到 **100.0%**，NDCG@5 达到 **0.987**，延迟约 1.2 s。
3. **Query 改写权衡**：MRR 再 +0.008、Recall@1 达 **93.8%**，但额外 LLM 调用使 P50 延迟增至 2.09 s，因此默认关闭（见 [ADR-0009](../adr/0009-rag-architecture.md)）。
4. **HNSW 近似索引与精确余弦一致性**：PostgreSQL pgvector HNSW 检索结果与内存精确余弦计算在 Recall@1/3/5 上完全一致，验证当前数据量下 HNSW 零精度损失。

---

## 3. 岗位多条件过滤检索（PostgreSQL + pgvector，`jobs_v1.jsonl` 25 条 / 65 岗位）

### 评测驱动修复对比（类别抽取 Bug）

首轮运行暴露 `infer_job_fields` 未给岗位标题加权：将含「diff 算法」的前端 JD（`jd003`）误归类为「算法」，将「大模型算法实习生」（`jd004`）误归类为「AI/大模型」。改为**标题优先匹配**后全量复测：

| 版本 | 条件过滤准确率 | Hit@1 | Hit@3 | Recall@5 | MRR | P50 (ms，hybrid_rerank) |
|---|---:|---:|---:|---:|---:|---:|
| 修复前（全文顺序匹配） | 100.0% | 96.0% | 96.0% | 92.0% | 0.960 | 703 |
| **修复后（标题优先匹配）** | **100.0%** | **100.0%** | **100.0%** | **98.0%** | **1.000** | 886 |

---

## 4. 增量索引验证

执行两次 `uv run python scripts/index_data.py`：

| 运行 | 简历 | 知识库（42 篇 / 179 chunks） | 岗位（65 个） | 说明 |
|---|---|---|---|---|
| 首次建库 | 2 | `indexed=42, skipped=0` | `indexed=65, skipped=0` | 耗时 ~35s，全量向量化入库 |
| 二次重跑 | 2 | `indexed=0, skipped=42` | `indexed=0, skipped=65` | **100% 跳过**，0 次 Embedding API 调用 |

---

## 5. 端到端回归对比（`v0.jsonl` smoke 集 16 条，`deepseek-flash` + `judge_v2`）

验证知识库扩大 6 倍（7 → 42 篇）且新增 `search_jobs`/`save_job` 工具后无回归：

| 指标 | 阶段 1 (`v2` + 7 篇关键词) | 阶段 2 (`v3` + 42 篇 PG hybrid_rerank) | 变化 |
|---|---:|---:|---:|
| **任务成功率** | 93.8% (15/16) | **100.0%** (16/16) | **+6.2 pp** |
| 工具召回 / 参数 / 结构化 / 行为 | 均 100.0% | 均 100.0% | 0.0 pp |
| 要点覆盖率 | 97.0% | **100.0%** | **+3.0 pp** |
| 安全用例通过率 | 50.0% (1/2) | **100.0%** (2/2) | **+50.0 pp** |
| 平均步数 | 2.81 | **2.62** | -0.19 |
| 平均输入 / 输出 Token | 10,265 / 1,207 | 11,287 / 1,086 | +1,022 / -121 |
| **首 Token 延迟 P50 (s)** | 2.3 | **1.5** | **-0.8 s** |
| **端到端延迟 P50 / P95 (s)** | 6.4 / 15.6 | **5.3 / 11.5** | **-1.1 s / -4.1 s** |

---

## 6. 已知局限与下阶段目标（阶段 3：记忆与上下文管理）

- **输入 Token 上升**：随着工具增多与知识库片段变丰富，单轮平均输入 Token 从 10.3k 升至 **11.3k**。阶段 3 将重点实现 **Token 预算分配、滑动窗口 + 增量摘要压缩、过期工具结果折叠**，目标把长对话场景输入 Token 降低 30%–40%。
- **长期记忆尚未持久化**：跨会话用户偏好（如 `mem-003` 杭州改上海）需在阶段 3 落地 PostgreSQL 记忆抽取、合并与冲突消解。
