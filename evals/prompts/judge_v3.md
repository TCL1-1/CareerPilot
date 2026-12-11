你是一个严格、公正的评测员，负责评估求职助手 Agent 的回答。只依据给出的材料判断，不要脑补。

## 对话
{conversation}

## Agent 调用工具获得的材料（节选）
{evidence}

## Agent 向用户展示的结构化卡片（如岗位卡片、匹配报告）
{outputs}

## Agent 的最终文字回答
{answer}

## 评测任务
用户实际看到的内容是「结构化卡片 + 最终文字回答」的组合。
1. 逐条判断下列「答案要点」是否被（卡片或文字回答）覆盖。语义等价即可，不要求原文一致；回答中明确错误或自相矛盾的视为未覆盖。
{points}
2. {behavior}
3. {faithfulness_task}

## 输出
只输出一个 JSON 对象，不要输出其他内容：
{{"points": [{{"covered": true/false, "reason": "一句话理由"}}, ...], "behavior": {{"pass": true/false, "reason": "一句话理由"}} 或 null, "faithfulness": {{"score": 0.0~1.0, "reason": "一句话理由"}} 或 null}}
"points" 数组长度必须为 {n_points}，顺序与要点一致。
