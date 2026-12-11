# CareerPilot 生产化部署指南（Docker + Caddy 自动 HTTPS）

> 适用场景：**本地全栈生产验证** 与 **2C4G / 4C8G 云服务器公网部署**。整套 4 容器（Caddy + FastAPI/MCP + PostgreSQL/pgvector + Redis）内存上限合计仅 **1.2 GB**（实测空闲常驻内存 **176.5 MiB**）。

---

## 一、生产拓扑

```mermaid
flowchart LR
    User["浏览器"] -->|"HTTPS 443 / HTTP 80"| Caddy["web (Caddy 2 Alpine, 64M)"]
    Caddy -->|"静态 Vue dist"| Static["/srv/web"]
    Caddy -->|"/api/* (flush_interval -1)"| API["api (FastAPI + MCP, 512M)"]
    API --> PG[("postgres (pgvector:pg16, 512M)")]
    API --> Redis[("redis (7-alpine, 128M)")]
```

- **网络隔离**：`postgres`（5432）与 `redis`（6379）仅挂载于内部桥接网络 `careerpilot-net`，不向宿主机公网暴露端口；
- **非 root 运行**：`api` 容器以 `uid=1000 (appuser)` 运行，内置 `HEALTHCHECK`；
- **SSE 防缓冲**：`deploy/Caddyfile` 对 `/api/*` 显式配置 `flush_interval -1` 与 `120s` 读写超时，确保流式 token 实时逐字推送。

---

## 二、本地全栈生产验证（无需云服务器）

```bash
# 1. 确保根目录已配置 .env（可从 .env.example 复制并填入 API Key）
#    本地验证保持默认：SITE_ADDRESS=:80、HTTP_PORT=8080

# 2. 构建多阶段镜像并启动全部 4 个生产容器
docker compose -f deploy/docker-compose.prod.yml up -d --build

# 3. 首次运行导入 42 篇知识库 + 65 个岗位 + 2 份示例简历到生产 PG
docker compose -f deploy/docker-compose.prod.yml exec api python scripts/index_data.py

# 4. 检查健康状态与内存
docker ps --filter name=careerpilot-prod
curl http://localhost:8080/api/health
# 浏览器打开 http://localhost:8080 即可体验完整生产版

# 5. 停止（保留数据卷）
docker compose -f deploy/docker-compose.prod.yml down
```

---

## 三、云服务器公网部署步骤（2C4G+ Ubuntu / Debian）

### 1. 服务器基础加固
```bash
# 安装 Docker Engine & Compose 插件
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER

# 防火墙仅开放 SSH / HTTP / HTTPS
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

### 2. 拉取代码并配置 `.env`
```bash
git clone https://github.com/TCL1-1/CareerPilot.git /opt/CareerPilot
cd /opt/CareerPilot
cp .env.example .env
vim .env
```

公网部署重点检查 `.env` 中的以下变量：
```dotenv
# 必填密钥
DEEPSEEK_API_KEY=sk-...
SILICONFLOW_API_KEY=sk-...

# 修改默认数据库密码（勿沿用弱口令）
POSTGRES_PASSWORD=<强随机密码>

# 绑定已解析到本机公网 IP 的域名，Caddy 自动申请并续签 Let's Encrypt HTTPS 证书
SITE_ADDRESS=careerpilot.yourdomain.com
HTTP_PORT=80
HTTPS_PORT=443

# 公网防刷保护（阶段 6 安全护栏与熔断）
GUARDRAILS_ENABLED=true
RATE_LIMIT_RPM=15
DAILY_TOKEN_BUDGET=150000
SEMANTIC_CACHE_ENABLED=true
SEMANTIC_CACHE_THRESHOLD=0.82
```

> 若暂未购买域名/未完成 ICP 备案，可暂时保持 `SITE_ADDRESS=:80`、`HTTP_PORT=80`，直接用 `http://<公网IP>` 演示。

### 3. 启动与初始化索引
```bash
docker compose -f deploy/docker-compose.prod.yml up -d --build
docker compose -f deploy/docker-compose.prod.yml exec api python scripts/index_data.py
```

### 4. 配置每日 PostgreSQL 自动备份
```bash
chmod +x /opt/CareerPilot/scripts/backup_pg.sh
# 手动演练一次
/opt/CareerPilot/scripts/backup_pg.sh

# 写入 crontab（每天凌晨 03:30 备份并保留 14 天）
(crontab -l 2>/dev/null; echo "30 3 * * * /opt/CareerPilot/scripts/backup_pg.sh >> /var/log/careerpilot-backup.log 2>&1") | crontab -
```

### 5. 日常更新与回滚
```bash
cd /opt/CareerPilot
git pull origin main
docker compose -f deploy/docker-compose.prod.yml up -d --build
```
镜像自动构建与推送至 GHCR 已配置在 `.github/workflows/docker-publish.yml`（推送 `stage-*` / `v*` 标签或手动触发即可）。
