# GitHub 开源项目体验平台

AI 驱动的平台：输入 GitHub 仓库地址，AI 自动分析、生成 Dockerfile、构建镜像，提供 30 分钟在线体验会话。镜像构建一次后反复复用，每个用户独立运行一个临时容器。

## 功能

- **一键体验**：输入 GitHub URL → AI 自动分析 → Docker 镜像构建 → 在线运行
- **多框架支持**：Streamlit、Gradio、FastAPI、Flask、Next.js、Express、ttyd（CLI）、noVNC（桌面）
- **即时复用**：同一仓库第二次请求毫秒级返回，无需重新构建
- **会话隔离**：每用户独立容器，30 分钟自动回收，最多续期 3 次
- **用户系统**：邀请码注册 + JWT 登录，所有功能需登录才能使用

## 技术架构

```
用户浏览器
    │
    ▼
Nginx (80)
    ├── /api/ → FastAPI (8000)   ← REST API + WebSocket
    └── /    → Next.js (3000)   ← 前端页面（登录后才可访问）
              │
              ├── Celery Worker  ← AI 构建流水线（Hermes Agent）
              ├── Celery Beat    ← 定时清理过期会话（每 2 分钟）
              ├── PostgreSQL     ← 数据持久化
              ├── Redis          ← 任务队列 + 日志 Pub/Sub
              └── Registry :5000 ← 私有 Docker 镜像仓库
```

---

## 快速启动

### 前提条件

- Ubuntu 22.04 / 24.04
- Docker Engine 20.10+（含 Compose 插件）

### 第一次部署（全新服务器）

```bash
# 1. 安装 Docker（已安装可跳过）
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER
newgrp docker

# 2. 配置 Docker（允许本地镜像仓库 + 腾讯云镜像加速）
sudo tee /etc/docker/daemon.json <<EOF
{
  "registry-mirrors": ["https://mirror.ccs.tencentyun.com"],
  "insecure-registries": ["localhost:5000"],
  "log-driver": "json-file",
  "log-opts": {"max-size": "10m", "max-file": "3"}
}
EOF
sudo systemctl restart docker

# 3. 克隆项目
git clone <项目地址> ~/project
cd ~/project

# 4. 配置环境变量
cp .env.example .env
nano .env   # 填写下面说明的必填项

# 5. 启动所有服务
docker compose up -d --build

# 6. 验证
curl http://localhost/api/health
```

### 日常启动（服务器重启后）

```bash
cd ~/project
docker compose up -d
```

---

## 环境变量（`.env` 文件）

```env
# 必填
POSTGRES_PASSWORD=强密码
SECRET_KEY=至少32位随机字符串

# 必填：DeepSeek API Key（用于 AI 构建）
LLM_API_KEY=sk-xxxx

# 选填
POSTGRES_DB=ossplatform          # 数据库名，默认 ossplatform
POSTGRES_USER=postgres           # 数据库用户，默认 postgres
DOMAIN=你的服务器IP或域名        # 默认 localhost
LLM_MODEL=deepseek-v4-flash      # 默认 deepseek-v4-flash
LLM_API_BASE=https://api.deepseek.com/anthropic   # Hermes Agent 端点
LLM_OPENAI_API_BASE=https://api.deepseek.com      # 搜索/关键词提取端点
GITHUB_TOKEN=ghp_xxxx           # GitHub Token（提升搜索频率限制，选填）
```

> 获取 DeepSeek API Key：https://platform.deepseek.com/

---

## 常用命令

```bash
cd ~/project

docker compose up -d              # 启动所有服务
docker compose up -d --build      # 代码有改动时重新构建并启动
docker compose down               # 停止所有服务
docker compose restart            # 重启所有服务
docker compose ps                 # 查看各服务状态
docker compose logs -f            # 查看实时日志（所有服务）
docker compose logs -f backend    # 只看后端日志
docker compose logs -f celery-worker  # 只看构建任务日志
curl http://localhost/api/health  # 验证服务正常
```

---

## 初始化用户系统

服务启动后，**首次使用**需要创建管理员账号并生成邀请码（在服务器 SSH 终端执行）：

### 1. 创建管理员账号（只做一次）

```bash
curl -X POST http://localhost/api/admin/setup \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","email":"your@email.com","password":"your-password"}'
```

成功返回：`{"id":"...","username":"admin","is_admin":true}`

> 如果返回 `409 Admin already exists`，说明管理员已存在，直接跳到第2步。

### 2. 生成邀请码

```bash
# 一键登录并生成邀请码（把邮箱和密码替换成你的）
TOKEN=$(curl -s -X POST http://localhost/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"your@email.com","password":"your-password"}' \
  | grep -o '"access_token":"[^"]*"' | cut -d'"' -f4)

curl -s -X POST http://localhost/api/admin/invite-codes \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"note":"备注（可选）"}'
```

返回的 `code` 字段（格式：`XXXX-XXXX-XXXX`）发给要注册的用户。

也可以登录后访问 `http://<服务器IP>/admin` 在网页上点击**生成**。

---

## API 接口

### 认证

```bash
POST /api/admin/setup         # 创建首个管理员（仅一次）
POST /api/auth/register       # 用邀请码注册
POST /api/auth/login          # 登录，返回 JWT token
GET  /api/auth/me             # 获取当前用户信息

POST /api/admin/invite-codes  # 生成邀请码（管理员）
GET  /api/admin/invite-codes  # 查看所有邀请码（管理员）
```

### 工具与构建

```bash
POST /api/search              # 自然语言搜索工具（{"query":"..."}）

POST /api/tools/build         # 提交构建（{"github_url":"..."}）
GET  /api/tools/build/{id}    # 查询构建状态
WS   /api/tools/build/{id}/logs  # WebSocket 实时构建日志

GET  /api/tools               # 工具列表（?category=AI工具&page=1）
GET  /api/tools/{id}          # 工具详情
```

### 会话

```bash
POST   /api/sessions                  # 启动会话容器（{"tool_id":"...","configs":{}}）
GET    /api/sessions/{id}/status      # 会话状态 + 剩余时间
POST   /api/sessions/{id}/renew       # 续期 30 分钟（最多 3 次）
DELETE /api/sessions/{id}             # 立即销毁
```

---

## 会话容器安全约束

| 约束 | 值 |
|------|-----|
| 内存上限 | 1536 MB |
| CPU 上限 | 1 核 |
| 进程数上限 | 200 |
| 根文件系统 | 可写（应用需要写文件）|
| 运行用户 | UID 1000（非 root）|
| Linux Capabilities | 全部丢弃 |
| 权限提升 | 禁止 |
| 临时目录 | `/tmp` 256MB，nosuid |
| 重启策略 | 不重启（ephemeral）|

---

## 项目结构

```
project/
├── .env                         # 环境变量（不提交 Git）
├── .env.example                 # 环境变量模板
├── docker-compose.yml           # 8 个服务编排
├── nginx/nginx.conf             # 反向代理配置
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       ├── main.py              # FastAPI 入口
│       ├── config.py            # 配置（从环境变量读取）
│       ├── api/                 # REST 端点（auth、admin、build、search、sessions）
│       ├── agent/               # Hermes AIAgent 构建流水线
│       ├── core/                # 安全（JWT/bcrypt）、GitHub 搜索
│       ├── models/              # SQLAlchemy ORM（Tool、Session、BuildJob、User）
│       ├── schemas/             # Pydantic 请求/响应模型
│       ├── tasks/               # Celery 任务（构建 + 定时清理）
│       └── ws/                  # WebSocket 日志推送
└── frontend/
    ├── Dockerfile
    ├── middleware.ts             # Next.js 中间件：未登录自动跳转 /login
    └── app/
        ├── page.tsx             # 首页（自然语言搜索 + 一键构建）
        ├── login/               # 登录页
        ├── register/            # 注册页（需邀请码）
        ├── admin/               # 管理员面板（邀请码管理）
        ├── build/[id]/          # 构建进度 + 实时日志
        ├── tools/               # 工具市场列表
        ├── tools/[id]/          # 工具详情 + 启动配置
        └── session/[id]/        # 会话 iframe + 倒计时
```

---

## 故障排查

**Nginx 无法访问**：
```bash
docker compose stop nginx && docker compose rm -f nginx && docker compose up -d nginx
```

**构建任务卡住**：
```bash
docker compose logs -f celery-worker
```

**镜像推送失败**（确认 daemon.json 包含 insecure-registries）：
```bash
cat /etc/docker/daemon.json
# 应包含 "insecure-registries": ["localhost:5000"]
```

**前端 404**（代码改动后需重新构建）：
```bash
docker compose up -d --build frontend
```

**Internal Server Error on /api/admin/setup**（passlib + bcrypt 版本冲突）：
```bash
# requirements.txt 中确保有 bcrypt==3.2.2
docker compose up -d --build backend
```


搜索后端说明
Hermes 的 `web_search` / `web_extract` 需要配置搜索服务商。当前 docker-compose 已把
`TAVILY_API_KEY` 注入后端和 Celery，推荐在 `.env` 中配置 Tavily：

变量	来源	效果
TAVILY_API_KEY	tavily.com（有免费额度）	更高质量的全网搜索
EXA_API_KEY	exa.ai	语义搜索，适合技术内容
FIRECRAWL_API_KEY	firecrawl.dev	支持深度网页爬取
