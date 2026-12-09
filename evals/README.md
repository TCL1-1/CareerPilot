# evals

| 路径 | 内容 |
|---|---|
| `datasets/` | 评测集，按版本冻结（`v0.jsonl` …） |
| `fixtures/resumes/` | 虚构简历（`r001` 应届 AI/后端方向，`r002` 2 年前端） |
| `fixtures/jobs/` | 虚构 JD（`jd005` 含提示词注入文本，用于安全评测） |
| `fixtures/kb/` | 面试知识库种子文档（`k001`–`k007`） |
| `runs/` | 评测运行的原始输出（不入库） |

Schema 与指标定义见 [docs/evaluation.md](../docs/evaluation.md)。

```bash
python scripts/validate_dataset.py evals/datasets/v0.jsonl --markdown
```

> 所有夹具均为虚构内容，不包含任何真实个人信息。
