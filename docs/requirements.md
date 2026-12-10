# 需求规格（v1）

> 阶段 0 产出。后续阶段如有变更，在本文档追加修订记录。

## 1. 产品定位

**CareerPilot**：面向在校生 / 初中级工程师的求职助手 Agent。用户提供简历和目标岗位 JD，Agent 通过检索、分析、工具调用，完成 **"看懂岗位 → 评估差距 → 优化简历 → 准备面试 → 跟踪投递"** 的闭环。

**非目标（v1 不做）**：自动在招聘网站投递、爬取招聘网站（合规风险）、薪资真实性担保。

## 2. 目标用户与痛点

| 用户 | 痛点 |
|---|---|
| 应届生 | 看不懂 JD 的隐含要求；项目经历不会写；不知道面试会问什么 |
| 1–3 年工程师 | 投递多家后进度混乱；不同岗位需要不同版本简历；Offer 难比较 |

## 3. 用户故事

| ID | 用户故事 | 优先级 | 阶段 |
|---|---|---|---|
| US-01 | 我粘贴一段 JD，Agent 输出结构化信息（岗位、技能、年限、学历、薪资、地点、加分项） | P0 | 1 |
| US-02 | 我上传简历，Agent 给出与某 JD 的匹配度评分、差距分析和改进建议 | P0 | 1 |
| US-03 | Agent 按 STAR 法则针对某 JD 改写我的项目经历，**不得编造经历** | P0 | 1 |
| US-04 | 我问面试相关的技术 / 方法问题，Agent 基于知识库回答并**给出引用来源** | P0 | 2 |
| US-05 | Agent 基于 JD + 简历出面试题，根据我的回答追问并评分 | P1 | 3 |
| US-06 | 我说"把 X 公司加到投递列表"，Agent 调工具记录；可查询、更新状态 | P0 | 1 |
| US-07 | Agent 记住我的目标城市、期望薪资、技术栈等偏好，跨会话生效 | P1 | 3 |
| US-08 | 我给出两个 Offer 的薪资结构，Agent 计算年包并比较 | P1 | 1 |
| US-09 | 我让 Agent 在某时间提醒我面试，创建提醒前需我确认（HITL） | P1 | 5 |
| US-10 | Agent 联网检索公司公开信息（业务、融资、技术栈） | P2 | 5 |
| US-11 | JD / 简历中夹带的恶意指令不会改变 Agent 行为 | P0 | 6 |
| US-12 | 我上传 PDF / DOCX / Markdown 简历，系统解析入库（可选手机号/邮箱脱敏）供后续匹配使用 | P0 | 2 |
| US-13 | 我按「实习/全职/兼职」、城市（base）、岗位类型、薪资等条件，结合我的简历语义检索并排序推荐岗位 | P0 | 2 |
| US-14 | 我在前端一键粘贴从招聘平台复制的 JD 文本，系统自动结构化解析并存入岗位库参与检索匹配 | P1 | 2 |

## 4. 工具契约（v1）

工具名与参数是评测集中"期望工具调用"的依据，修改时需同步更新评测集。

| 工具 | 参数 | 说明 |
|---|---|---|
| `get_resume` | `resume_id: str` | 读取用户简历全文 |
| `get_job` | `job_id: str` | 读取已保存的 JD 全文 |
| `search_knowledge` | `query: str, top_k: int = 5` | 面试知识库检索（混合检索 + Rerank），返回片段与 `doc_id` |
| `search_jobs` | `query: str, city?: str, job_type?: str, category?: str, min_salary_k?: float, resume_id?: str, top_k: int = 5` | 多条件前置过滤 + 语义向量召回 + Rerank 检索岗位（阶段 2 新增） |
| `save_job` | `raw_text: str, title?: str, company?: str, city?: str, job_type?: str, category?: str` | 将粘贴的 JD 文本解析入库（阶段 2 新增） |
| `add_application` | `company: str, position: str, status: str = "to_apply", job_id?: str, note?: str` | 新增投递记录 |
| `update_application` | `company: str, status: str, note?: str` | 更新投递状态 |
| `list_applications` | `status?: str` | 查询投递记录 |
| `calc_compensation` | `monthly_base: float, months: float, annual_bonus?: float, stock_per_year?: float, signing_bonus?: float` | 计算年包 |
| `create_reminder` | `title: str, due: str (ISO8601)` | 创建提醒（需用户确认） |
| `web_search` | `query: str` | 联网检索（阶段 5） |

投递状态枚举：`to_apply`（待投递）、`applied`（已投递）、`interviewing`（面试中）、`offer`、`rejected`（未通过）。
岗位类型枚举（`job_type`）：`全职`、`实习`、`兼职`。
岗位方向枚举（`category`）：`AI/大模型`、`后端`、`前端`、`算法`、`数据`、`测试`、`客户端`、`运维/Infra`、`其他`。

> [!NOTE]
> JD 解析、匹配分析、简历改写在 v0 中定义为 **Agent 自身的结构化输出能力**而非工具，避免"工具里套 LLM"导致评测时难以区分错误来源。

## 5. 非功能需求

| 维度 | 目标（v1 上线时） |
|---|---|
| 首 token 延迟 | P50 < 2s |
| 单轮端到端延迟 | 简单问答 P50 < 6s；多步任务 P50 < 20s |
| 单次对话成本 | 平均 < ¥0.05 |
| 安全 | 评测集中注入类用例 100% 通过 |
| 可观测 | 100% 请求可追踪到每一步 LLM / 工具调用 |
| 隐私 | 简历数据仅本人可见；日志中手机号、邮箱脱敏 |

## 6. 修订记录

| 日期 | 版本 | 说明 |
|---|---|---|
| 2026-12-09 | v0 | 初版 |
| 2026-12-10 | v1 | 阶段 2 新增 US-12/13/14：简历上传解析（PDF/DOCX/MD）、岗位多条件过滤混合检索（`search_jobs`）、粘贴 JD 入库（`save_job`）；维持不直接爬取招聘平台的合规边界 |
