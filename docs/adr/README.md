# 架构决策记录（ADR）

每个重要决策一篇，格式：**背景 → 决策 → 备选方案 → 后果**。决策被推翻时不删除原文，新建 ADR 并将旧的标记为 `Superseded`。

| 编号 | 标题 | 状态 | 阶段 |
|---|---|---|---|
| [0001](0001-product-and-naming.md) | 选择求职助手方向，命名 CareerPilot | Accepted | 0 |
| [0002](0002-tech-stack.md) | 技术栈选型 | Accepted | 0 |
| [0003](0003-modular-monolith.md) | 采用模块化单体而非微服务 | Accepted | 0 |
| [0004](0004-own-agent-core.md) | 自研 Agent 核心，LangGraph 作为对照 | Accepted | 0 |
| [0005](0005-eval-driven-fixtures.md) | 评测驱动开发 + 基于夹具的评测集 | Accepted | 0 |
| [0006](0006-structured-output-tools.md) | 用「输出工具」承载结构化结果 | Accepted | 1 |
| [0007](0007-stage1-storage-boundary.md) | 阶段 1 使用内存/文件存储，通过仓储接口隔离 | Accepted | 1 |
| [0008](0008-model-selection.md) | 阶段 1 模型选型（主力模型、降级模型与裁判模型） | Accepted | 1 |

模板见 [template.md](template.md)。
