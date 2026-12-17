<p align="center">
  <img src="web/public/cloudpilot-logo.svg" width="84" height="84" alt="CloudPilot Logo" />
</p>

<h1 align="center">CloudPilot</h1>

<p align="center">
  网盘原生媒体中心：<strong>探索发现 → 聚合搜源 → AI 分集优选 → 云端转存 → 媒体整理</strong>，全程不落本地磁盘。
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3B63F6?style=flat-square" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/Vue-3%20%2B%20Naive%20UI-3B63F6?style=flat-square" alt="Vue 3" />
  <img src="https://img.shields.io/badge/Docker-Single%20Container-2546D4?style=flat-square" alt="Docker" />
  <img src="https://img.shields.io/badge/License-MIT-16a34a?style=flat-square" alt="MIT License" />
</p>

---

## 核心特性

- **原生多网盘直连**：内置夸克网盘、百度网盘、阿里云盘驱动，无需额外部署 OpenList/Alist，支持多网盘挂载、主盘切换与容量监控。
- **开箱即用聚合搜索**：单镜像内嵌 [PanSou](https://github.com/fish2018/pansou) 二进制服务（仅监听容器内网 `127.0.0.1:8888`），支持按网盘类型筛选并一键云端转存。
- **AI 智能分集订阅**：支持 OpenAI / Anthropic / Gemini / DeepSeek / 通义千问 / 豆包 / 智谱 / Ollama 等多家模型服务商及主备故障切换；后台自动寻源、跨分享逐集补齐、优先无水印 4K 版本，并在确认新版入库后自动清理带水印旧版。
- **TMDB 探索与订阅日历**：内置本周趋势、分类筛选、影视详情、分集入库进度追踪与追剧排期日历。
- **云端媒体整理与文件管理**：支持云端文件浏览、新建/改名/移动/删除，以及 AI 辅助批量扫描、规范重命名与空目录清理。
- **多用户与权限管理**：支持管理员与普通用户角色分离、密码修改、管理员重置密码与强制下线会话。

## 快速开始（Docker Compose）

```bash
git clone https://github.com/holdsonbutwannaten/CloudPilot.git
cd CloudPilot

# 1. 可选：复制环境变量模板并按需修改默认账号密码
cp .env.example .env

# 2. 一键构建并启动（镜像内自动构建前端并内嵌 PanSou）
docker compose up -d --build
```

启动后访问：`http://127.0.0.1:3002`

- 默认初始化账号：`admin` / `cloudpilot`（可通过 `.env` 中的 `CP_USER` / `CP_PASS` 自定义，**强烈建议首次登录后立即在「设定 → 用户管理」修改密码**）。
- 所有运行数据（SQLite 数据库等）均持久化在 `./data` 目录。

## 首次配置建议

1. **添加网盘**：进入 **设定 → 连接**，添加夸克 / 百度 / 阿里云盘挂载并测试连通性。
2. **填写 TMDB API Key**：在 **设定 → 连接** 底部填写 TMDB API Key，即可启用「发现 / 推荐 / 详情 / 分集元数据」。
3. **配置 AI 服务（可选，启用 AI 订阅优选与整理）**：进入 **设定 → AI 服务**，选择预设服务商或自定义接口，测试连接后保存主模型与备用模型顺序。
4. **修改默认密码**：进入 **设定 → 用户管理** 修改管理员密码，按需为家人或成员创建普通用户账号。

## 环境变量

| 变量名 | 默认值 | 说明 |
|---|---|---|
| `APP_PORT` | `3002` | 宿主机映射端口 |
| `TZ` | `Asia/Shanghai` | 容器时区 |
| `CP_USER` | `admin` | 首次启动初始化的管理员用户名 |
| `CP_PASS` | `cloudpilot` | 首次启动初始化的管理员密码 |
| `CP_SECRET` | 自动生成 | 令牌签名密钥（留空会自动生成随机密钥并持久化） |
| `TMDB_API_KEY` | 空 | TMDB API Key（也可在 Web 设置页配置） |

## 技术栈与目录结构

| 模块 | 技术选型 |
|---|---|
| 后端 | FastAPI + SQLite + httpx（全异步，无外部数据库依赖） |
| 前端 | Vue 3 + TypeScript + Vite + Naive UI |
| 聚合搜源 | 内嵌 PanSou 单二进制（仅监听容器内网 `127.0.0.1:8888`） |

```text
app/                FastAPI 后端（core.py、main.py、ai.py、storage/ 多网盘驱动等）
web/                Vue 3 前端源码
docker/             容器启动入口脚本（拉起内嵌 PanSou 与 uvicorn）
tests/              后端单元测试套件
Dockerfile          三阶段多架构构建（Node 前端构建 + PanSou + Python 运行时）
docker-compose.yml  一键部署编排
```

## 本地开发

```bash
# 1. 安装后端依赖并启动（端口 3002）
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
./.venv/bin/python -m uvicorn app.main:app --reload --port 3002

# 2. 启动前端开发服务器（端口 5273，自动代理 /api 到 3002）
cd web
pnpm install
pnpm dev

# 3. 运行单元测试
./.venv/bin/python -m unittest discover -s tests -v
```

## 致谢与技术参考

CloudPilot 的诞生离不开以下优秀开源项目的启发与技术支持，特此诚挚致谢：

- **[MoviePilot](https://github.com/jxxghp/MoviePilot)**：借鉴了其自动化媒体中心的产品交互结构、影视发现 / 订阅 / 日历的组织思路以及媒体库整理理念。CloudPilot 在此基础上聚焦于纯云端网盘场景，移除了下载器、工作流、插件与站点管理体系，并重新设计了独立视觉、Logo 与前端实现。
- **[OpenList](https://github.com/OpenListTeam/OpenList)**：借鉴了其多网盘统一挂载、虚拟文件系统与驱动配置表单的架构设计。CloudPilot 基于此思路内置了轻量级原生多网盘驱动层（夸克 / 百度网盘 / 阿里云盘直连），无需额外部署独立挂载服务即可开箱使用。
- **[PanSou](https://github.com/fish2018/pansou)**：直接内嵌其开源网盘聚合搜索服务二进制，为全网网盘搜源与 AI 自动分集优选提供搜索能力。
- 同时感谢 [FastAPI](https://github.com/fastapi/fastapi)、[Vue 3](https://github.com/vuejs/core)、[Naive UI](https://github.com/tusen-ai/naive-ui) 及 [TMDB](https://www.themoviedb.org/) 提供的优秀框架与元数据支持。

## License

本项目基于 [MIT License](LICENSE) 开源。
