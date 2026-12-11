# 阶段 7 验收报告：Docker 多阶段生产化与本地全栈实测

- 日期：2026-12-11
- Git tag：`stage-7`
- 验证环境：Windows Docker Desktop（模拟 2C4G 云服务器内存上限编排），`deploy/docker-compose.prod.yml`

---

## 1. 本阶段交付内容

1. **多阶段生产镜像**：
   - [deploy/Dockerfile.api](../../deploy/Dockerfile.api)：`python:3.12-slim` + `uv 0.6` 两阶段构建（仅安装生产依赖 `--no-dev`）、非 root 用户 `uid=1000(appuser)`、内置 MCP Server 与原生 Python `HEALTHCHECK`；
   - [deploy/Dockerfile.web](../../deploy/Dockerfile.web)：`node:22-alpine` 构建 Vue3 SPA → `caddy:2-alpine` 静态托管（生产镜像零 Node.js 运行时）；
   - [.dockerignore](../../.dockerignore)：排除 `.env`、`.venv`、`node_modules`、`tests/`、`evals/runs/`，防止密钥进入镜像层。
2. **Caddy 反向代理与 SSE 防缓冲**：
   - [deploy/Caddyfile](../../deploy/Caddyfile)：通过 `{$SITE_ADDRESS::80}` 一键切换本地 HTTP 与云端自动 HTTPS；`/api/*` 显式配置 **`flush_interval -1`** 关闭代理响应缓冲；静态资源开启 `zstd/gzip` 与 `immutable` 缓存；统一注入 `X-Content-Type-Options` / `X-Frame-Options` / `Referrer-Policy` 并移除 `Server` 指纹头；独立 `:8081/healthz` 兼容 HTTP 与 HTTPS 两种模式健康检查。
3. **生产编排、备份与发布流水线**：
   - [deploy/docker-compose.prod.yml](../../deploy/docker-compose.prod.yml)：4 容器完整生产编排，PG/Redis 仅内网可达，总内存限制 `1,216 MiB`；
   - [scripts/backup_pg.sh](../../scripts/backup_pg.sh)：`pg_dump | gzip -9` + `gzip -t` 完整性校验 + 14 天自动轮转；
   - [.github/workflows/docker-publish.yml](../../.github/workflows/docker-publish.yml)：标签触发自动构建推送 GHCR 镜像；
   - [docs/deployment.md](../deployment.md)：本地验收与云服务器 5 分钟上线操作手册。

---

## 2. 本地全栈生产实测数据

### 2.1 镜像体积与容器资源占用（实测 `docker images` / `docker stats --no-stream`）

| 容器 / 镜像 | 镜像体积 | 运行状态 | 实测内存占用 | 内存上限 | 暴露端口 |
|---|---:|---|---:|---:|---|
| `careerpilot-prod-web` (`careerpilot-web:latest`) | **92.6 MB** | `Up (healthy)` | **11.09 MiB** | 64 MiB | `8080→80`, `8443→443` |
| `careerpilot-prod-api` (`careerpilot-api:latest`) | **507 MB** | `Up (healthy)` | **123.8 MiB** | 512 MiB | 仅内网 `8000` |
| `careerpilot-prod-pg` (`pgvector/pgvector:pg16`) | — | `Up (healthy)` | **36.78 MiB** | 512 MiB | 仅内网 `5432` |
| `careerpilot-prod-redis` (`redis:7-alpine`) | — | `Up (healthy)` | **4.82 MiB** | 128 MiB | 仅内网 `6379` |
| **合计（整套 4 容器栈）** | — | **4/4 Healthy** | **176.5 MiB** | **1,216 MiB** | 适配 2C4G 云主机 |

### 2.2 全链路功能与安全实测

| 检查项 | 验证方式 | 实测结果 |
|---|---|---|
| **非 root 运行** | `docker exec careerpilot-prod-api id` | `uid=1000(appuser) gid=1000(appgroup)` ✅ |
| **Vue SPA + 安全响应头** | `GET http://localhost:8080/` | `200 OK`，`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Server` 头已隐藏 ✅ |
| **后端全组件联通** | `GET http://localhost:8080/api/health` | `storage=postgres`、`session_store=redis`、`semantic_cache_backend=redis`、`quota_backend=redis`、`guardrails_enabled=true`、`mcp_tools=["calc_net_salary", "analyze_resume_keywords"]`、`langfuse_enabled=true` ✅ |
| **经由 Caddy 的安全护栏拦截** | `POST /api/chat`（直接注入） | `200 OK`，`guardrail_blocked=true`（0 LLM Token） ✅ |
| **经由 Caddy 的真实 SSE 逐字流式** | `POST /api/chat` 统计 `event: token` 到达时间 | 收到 **75 个独立 `token` 块**，首末块跨度 **`300.2 ms`**（证明 `flush_interval -1` 生效，未发生代理整块缓冲） ✅ |
| **PostgreSQL 备份与完整性** | `pg_dump` + `gzip -9` + 解压一致性校验 | 原始 SQL `16,262 B` → 压缩 `3,797 B`，含完整业务/向量/Trace 表结构 ✅ |

---

## 3. 下阶段目标（阶段 8：简历包装与面试材料）

1. 精修根目录 `README.md`（完整架构图、阶段 0–7 真实量化对比总表、一键启动与 Docker 部署指引）；
2. 整理面试高频深挖问答手册（基于 19 篇 ADR 与全阶段实测数据提炼“为什么这样设计 / 踩坑与复盘 / 替代方案”）；
3. 输出可直接使用的简历项目描述精修版与技术博客提纲；后续购入云服务器后按 [deployment.md](../deployment.md) 5 分钟上线并回填公网 Demo 链接。
