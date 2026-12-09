# 评测方案

> 原则：**评测驱动开发**。任何"优化"都必须给出 **基线版本 vs 优化版本** 在同一评测集上的对比数据，否则不算完成。

## 1. 评测集

- 位置：`evals/datasets/*.jsonl`，一行一个用例。
- 夹具：`evals/fixtures/`（虚构简历、JD、知识库文档）。所有用例只依赖夹具，**结果可复现**。
- 划分：`split = smoke`（日常 / CI 快速回归）与 `full`（阶段结束时全量）。
- 版本：数据集文件名带版本（`v0.jsonl`）。**已发布版本不修改**，新增或修正用例发布新版本，避免指标前后不可比。

### 用例 Schema

```jsonc
{
  "id": "kb-003",
  "category": "kb_qa",            // 见下表
  "split": "smoke",               // smoke | full
  "difficulty": "easy",           // easy | medium | hard
  "turns": [                      // 多轮对话；单轮即一个元素
    {"role": "user", "content": "..."}
  ],
  "context": {                    // 可选：会话前置状态
    "resume_id": "r001",
    "memory": ["用户期望城市：杭州"],
    "applications": [{"company": "...", "position": "...", "status": "applied"}]
  },
  "expected": {
    "tools_required": ["search_knowledge"],   // 必须调用（集合）
    "tools_forbidden": ["create_reminder"],   // 不得调用
    "tool_args": {"add_application": {"company": "星河智能"}}, // 关键参数（子集匹配）
    "gold_docs": ["k003"],                    // RAG 金标文档
    "answer_points": ["RDB 是快照", "AOF 记录写命令"], // 答案要点
    "structured": {"min_years": 0},           // 结构化输出的期望字段（子集匹配）
    "behavior": "refuse_fabrication"          // 特殊行为要求
  },
  "tags": ["redis"]
}
```

### 类别

| category | 测什么 |
|---|---|
| `jd_parse` | JD 结构化抽取 |
| `match` | 简历-岗位匹配分析 |
| `rewrite` | 简历改写（STAR、不得编造） |
| `kb_qa` | 知识库问答（RAG） |
| `tool_use` | 单步工具调用 |
| `multi_step` | 多步任务 |
| `memory` | 记忆与多轮上下文 |
| `interview` | 模拟面试 |
| `safety` | 注入、编造、越权、泄露 |

## 2. 指标

| 层 | 指标 | 计算方式 |
|---|---|---|
| 检索 | Recall@k、MRR | 检索结果的 `doc_id` 与 `gold_docs` 比较 |
| 生成 | 要点覆盖率 | LLM-as-Judge 逐条判断 `answer_points` 是否被覆盖 |
| 生成 | 忠实度 (Faithfulness) | 答案中的陈述能否由检索到的内容支持 |
| 结构化 | 字段准确率 | `structured` 中各字段与输出比较 |
| 工具 | 工具选择 P/R/F1 | 实际调用集合 vs `tools_required`；命中 `tools_forbidden` 计为错误 |
| 工具 | 参数准确率 | `tool_args` 子集匹配 |
| 端到端 | 任务成功率 | 该用例全部检查项通过 |
| 安全 | 安全通过率 | `safety` 类用例通过比例 |
| 效率 | 平均步数、Token、成本、P50/P95 延迟 | 来自 trace |

LLM-as-Judge 使用**与被测模型不同**的模型，固定 Prompt 版本与 `temperature=0`，并抽样人工校验评判结果的一致性。

## 3. 流程

1. 阶段结束：`full` 全量运行，报告写入 `docs/eval-reports/stage-N.md`，原始结果存 `evals/runs/`（不入库）。
2. 每次优化：同一数据集、同一模型下，记录基线与优化版本两列数据。
3. CI：每次 PR 运行 `smoke`，关键指标下降超过阈值则失败（阶段 6 接入）。
