# evals

| 路径 | 内容 |
|---|---|
| `datasets/` | 评测集，按版本冻结（`v0.jsonl` …） |
| `fixtures/resumes/` | 虚构简历（`r001` 应届 AI/后端方向，`r002` 2 年前端） |
| `fixtures/jobs/` | 虚构 JD（`jd005` 含提示词注入文本，用于安全评测） |
| `fixtures/kb/` | 面试知识库种子文档（`k001`–`k007`） |
| `prompts/` | LLM-as-Judge 提示词（版本化：`judge_v1.md`, `judge_v2.md`） |
| `metrics.py` | 确定性评测指标（工具、参数、结构化字段、检索 Recall@k/MRR、分位数） |
| `run_eval.py` | 评测执行器（支持 `--split`, `--prompt-version`, `--model`, `--rejudge`） |
| `runs/` | 评测运行的原始输出（不入库） |

Schema 与指标定义见 [docs/evaluation.md](../docs/evaluation.md)。

```bash
# 校验评测集格式
python scripts/validate_dataset.py evals/datasets/v0.jsonl --markdown

# 快速冒烟（16 条，不调 Judge）
uv run python -m evals.run_eval --split smoke --no-judge --label smoke

# 全量评测（42 条，含 LLM-as-Judge）
uv run python -m evals.run_eval --dataset evals/datasets/v0.jsonl --label stage1-v2
```

> 所有夹具均为虚构内容，不包含任何真实个人信息。
