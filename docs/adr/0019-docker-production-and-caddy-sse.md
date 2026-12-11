# ADR-0019: 多阶段 Docker 生产化、Caddy 反向代理（关闭 SSE 缓冲）与 2C4G 资源配额

- 状态：Accepted
- 日期：2026-12-11
- 阶段：7

## 背景

CareerPilot 在阶段 1–6 已完成核心 Agent、RAG、记忆、可观测性、MCP/HITL 与安全护栏，目标能直接部署至小规格云服务器（2 核 4GB）供公网演示。生产化需同时解决四个关键工程问题：
1. **SSE 流式输出被反代缓冲**：默认 Nginx/反向代理会缓存响应体导致流式 token 变成最后一次性弹出；
2. **TLS 证书运维**：公网 HTTPS 证书申请与续签应自动化，避免手工配 certbot 踩坑；
3. **小内存稳定运行**：4 个服务（反代 + API/MCP + PostgreSQL/pgvector + Redis）必须可控在 ~1.2GB 上限内，同时保证容器非 root 运行、数据库与 Redis 不暴露公网；
4. **本地与云端配置一致**：同一份 `.env` 与 `docker-compose.prod.yml` 既能本地直接验证，也能上云无缝开启自动 HTTPS。

## 决策

1. **多阶段 Docker 镜像瘦身与安全加固**：
   - `deploy/Dockerfile.api`：使用 `python:3.12-slim` + `uv 0.6` 构建层安装 `--no-dev` 生产依赖，运行层仅拷贝 `.venv` 与业务代码，以非 root 用户 `uid=1000(appuser)` 启动，内置 Python `HEALTHCHECK`（不额外装 `curl`）；
   - `deploy/Dockerfile.web`：`node:22-alpine` 编译 Vue3 `dist` 后拷贝进 `caddy:2-alpine`（最终镜像 92.6 MB，零 Node 运行时）；
   - `.dockerignore` 显式排除 `.env`、`.venv`、`tests/`、`evals/runs/`，避免敏感凭据进入构建上下文。
2. **选用 Caddy 2 替代 Nginx 作为统一入口（`deploy/Caddyfile`）**：
   - `/api/*` 反代配置 **`flush_interval -1`**（强制每块立即刷新，彻底关闭 SSE 缓冲）及 `120s` 读写超时；
   - 站点地址参数化为 `{$SITE_ADDRESS::80}`：本地默认 HTTP `:80`（宿主机 `8080`），上云只需在 `.env` 填入域名即自动申请并续签 Let's Encrypt HTTPS；
   - 单独监听 `:8081/healthz` 供容器健康检查，避免云端 HTTPS 重定向干扰探活。
3. **资源限制与数据备份**：
   - `deploy/docker-compose.prod.yml` 设定内存配额：`postgres 512M` + `api 512M` + `redis 128M` + `web 64M` = `1,216M`；PG 与 Redis 仅挂载在内部桥接网络 `careerpilot-net`；
   - 提供 `scripts/backup_pg.sh`（`pg_dump | gzip -9` + `gzip -t` 校验 + 14 天轮转）和 `.github/workflows/docker-publish.yml`（GHCR 自动构建发布）。

## 备选方案

| 方案 | 优点 | 缺点 |
|---|---|---|
| **Caddy 2 + 多阶段 Dockerfile + Compose（本方案）** | 配置文件仅 30 行、内置自动 HTTPS、一行 `flush_interval -1` 解决 SSE 缓冲、实测仅占 11 MiB 内存 | 极复杂七层定制不如 Nginx/OpenResty |
| Nginx + Certbot | 传统方案知名度高 | 需单独维护 certbot 续签容器/cron，SSE 需同时配 `proxy_buffering off`、`proxy_http_version 1.1`、`X-Accel-Buffering` 等多项 |
| 引入 Kubernetes / k3s | 弹性编排能力强 | 单机 2C4G 仅控制面就吃掉 >1GB 内存，违背 ADR-0003 简洁原则 |

## 后果

- 正面：本机实测 4 容器全部 `(healthy)`，总常驻内存仅 **`176.5 MiB`**（远低于 2C4G 上限）；经由 Caddy 反代实测收到 75 个逐字 SSE `token` 块（跨度 300.2 ms），证明流式无缓冲；PG 备份压缩与完整性校验通过。
- 负面 / 风险：当前 `api` 容器默认单进程 `--workers 1`（利于小内存与单 stdio MCP 子进程稳定），未来若高并发扩容需将 MCP 切换为 Streamable HTTP 服务并调大 worker 数。
- 验证方式：[阶段 7 验收报告](../eval-reports/stage-7.md) 与 [部署指南](../deployment.md)。
