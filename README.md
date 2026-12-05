# SV-Agent — 证据优先的爆款复刻与视频生产系统

从 [`Lute_AI_Video`](https://github.com/zjgulai/Lute_AI_Video)（已归档）提炼能力重写的第二代多 Agent 短视频生产系统：把一条爆款视频需求变成可评审的证据链、计划、脚本、分镜与决策。基于 FactFrame 运行时——商品事实、不可变版本与执行状态全程可追溯；Momcozy 是主品牌工作区，Oumomo 洁净室实验、本地素材档案与外部表现报告构成独立证据面，不与 PostgreSQL 业务事实混存。

> 私有仓 · [![CI](https://github.com/zjgulai/SV-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/zjgulai/SV-Agent/actions/workflows/ci.yml) · 生产：<https://video.luteos.com/console/> · 旧仓 `Lute_AI_Video`、`reverse_engineer_mode` 均已归档，本仓为唯一活跃版本库

## 1. 这是什么

- **S1-S6 视频生产台**——六个创作场景的完整流水线：文本脚本 → VOD AIGC 图像 → 首帧视频生成 → MPS TTS 配音 → ffmpeg 合成，全程带预算护栏与质量评审门。
- **SV-Agent 审计工作台**（`/console/`）——五个只读屏：Task Inbox、New Task、Mission Control、Evidence & Artifact、Approval & Replay；领域内核已落地（Run 状态机、Task CAS、不可变 journal、事实回放），持久化执行与公开写入保持关闭。
- **证据工具链**——Momcozy Aggregate Index（244 bundle 对账）与 Private Gate、Oumomo 洁净室实验台账、KleanPal 复刻案例（`outputs/`）。

## 2. 核心能力

**输入与事实**：手动商品输入 + 公开 Schema.org Product 导入（多地址 DNS-pinned SSRF 防护）；`proposed / confirmed / rejected / locked` 四态事实账本，仅 confirmed/locked 可支撑产品声明。

**创作与版本**：7 个版本化创作模式、15/30/45 秒脚本契约；数据库强制 append-only 快照/版本、字段级对比、JSON/Markdown 导出；不可变分镜评审与零成本动态预览。

**视频生产**：S1-S6 场景编排（真实文本、腾讯云 VOD AIGC 图像、首帧视频、腾讯云 MPS TTS、ffmpeg 合成、门禁决策）；TokenHub 异步视频生成（五模型路由、append-only 事件账本、SHA-256 媒体接收、ffprobe 回执）；每项目预算护栏（图像张数/视频秒数/TTS 字符/付费提交次数）；13 项技术质量检查 + 评审包 ZIP + 人工结论记录；腾讯云账单对账页。

**SV-Agent 审计工作台**：领域内核 + 本地 Task CAS、事实回放、封闭只读工具注册表、纯类型化计划评估与独立审查；可见数据全部来自 PostgreSQL 有界投影。

**资产与证据**：确定性 Momcozy Aggregate Index（含缺失证据覆盖）；公开 CI 只跑合成 fixtures，真实素材库（已随本私有仓跟踪）经本地 Private Gate 物理隔离验收。

**平台工程**：React Web、FastAPI OpenAPI、Docker Compose、GitHub Actions CI、Playwright E2E。

## 3. 快速开始

前置：Docker Desktop/Engine + Compose；宿主机开发另需 Python 3.12、uv 0.11.14、Node 22.12–22.x。

```bash
cp .env.example .env
docker compose -f infra/docker-compose.yml up -d --build
```

- Web: <http://localhost:5173> · OpenAPI: <http://localhost:8000/docs>
- 健康: `/health/live`、`/health/ready`；默认 provider 为确定性实现，不发外部模型请求

宿主机开发：

```bash
docker compose -f infra/docker-compose.yml up -d postgres redis
uv sync --project apps/api --python 3.12 --all-extras --frozen
uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade head
uv run --project apps/api uvicorn app.main:app --app-dir apps/api --reload
npm --prefix apps/web ci && npm --prefix apps/web run dev
uv run --project apps/api celery -A app.worker.celery_app:celery_app worker --loglevel=INFO
```

**Provider 密钥**：在 <http://localhost:5173/settings/providers> 配置（TokenHub、腾讯云 VOD 中转、DeepSeek、OpenAI、Anthropic、poyo.ai、Seedance、SiliconFlow、ElevenLabs 等）。密钥经 `REM_CREDENTIAL_ENCRYPTION_KEY` Fernet 加密入库，API 只返回掩码；UI 凭据优先于环境变量。详见 [`docs/product/provider-settings.md`](docs/product/provider-settings.md)。

## 4. 生产部署

生产为同一域名双工作区：`https://video.luteos.com/console/` 提供本仓的 SV-Agent 与 S1-S6 审计工作台；根路径为旧版粉台 Short Video Factory（独立部署，源码快照在 `outputs/pink-console-server-patches/`）。部署、验收、备份与回滚的完整 runbook 见 [`docs/operations/production-deployment.md`](docs/operations/production-deployment.md)；只读探活：

```bash
uv run --project apps/api python tools/production_smoke.py --base-url https://video.luteos.com/console
```

## 5. 测试与验证

| 门禁 | 内容 | 基线（2026-12-05） |
| --- | --- | --- |
| 后端 | ruff + mypy + 全量 pytest（一次性库） | 989 过 / 8 跳过，全绿 |
| 前端 | eslint + tsc + vitest + build | 191 测试全过，全绿 |
| 契约 | viral_replication 契约/oracle、momcozy 合成、oumomo | 全绿 |
| 线上 | production_smoke `/console` | 5/5（根路径 404 为已知存量） |

完整命令与测试架构见 [`docs/development/testing.md`](docs/development/testing.md)。注意口径：CI 绿 ≠ 真实素材库验收 ≠ 生产验收 ≠ 发布/商业授权。

## 6. 仓库导览

| 目录 | 职责 |
| --- | --- |
| `apps/api` | FastAPI 后端（domain / application / adapters / ports 分层） |
| `apps/web` | React 工作台（Vite；MSW 只替换 HTTP，不 mock 业务） |
| `tools/` | video_smoke、viral_replication(+oracle)、momcozy_assets、oumomo_experiments 等确定性工具 |
| `infra/` | docker compose（开发栈 + 生产栈 + 边缘网络） |
| `migrations/` | Alembic 迁移链（单线至 `0019_video_project_assets`） |
| `docs/` | 活文档：架构、产品、运维、研究、决策、ADR |
| `sites/` | 公开静态体验（viral-replication-workbench 等） |
| `.agents/` | Agent skills 与 workflows |
| `outputs/` | 证据资产：Momcozy 素材库、kleanpal 案例、生成图归档、粉台快照（2026-12-05 起随仓跟踪；p0/p1 回执仍本地） |
| `.ua/` | 能力图谱（仅导航，不是事实源） |

## 7. 文档地图

Agent 从 [`AGENTS.md`](AGENTS.md) 进入（安全规则 + 任务路由）；人类读者从 [`docs/index.md`](docs/index.md) 开始。架构看 `docs/architecture/`，产品看 `docs/product/`（[roadmap](docs/product/roadmap.md)、[实施台账](docs/product/sv-agent-implementation-tickets.md)、[Native Agent 规格](docs/product/sv-agent-native-agent-spec.md)），运维看 `docs/operations/`，决策看 `docs/adr/`（[0006 公开 CI/私有资产隔离](docs/adr/0006-separate-public-synthetic-ci-from-private-asset-validation.md)、[0007 Task 运行时与授权](docs/adr/0007-sv-agent-task-runtime-and-authorization.md)、[0008 视频生成运行时](docs/adr/0008-video-generation-runtime.md)）。

## 8. 安全与边界

- 应用无登录、账号、计费与社交发布层；`REM_SETTINGS_WRITE_TOKEN` 保护 provider 设置写入；公开部署必须配 nginx 限流与安全组（只放行 22/80/443）。
- URL 导入仅接受公开结构化商品数据，拒绝凭据、query、fragment 与非标端口；阻断或残缺页面回退手动录入。
- Provider 密钥 Fernet 加密存储，接口只回掩码；回执脱敏 provider task id 与输入摘要。
- 付费护栏默认每项目 4 张图、30 秒视频、2000 TTS 字符、6 次付费提交；超限 fail closed。
- `provider succeeded` ≠ 内容、权利、商业或发布验收；Storyboard Approval 只是未来报价门，不是渲染/发布授权。
- PostgreSQL 是唯一业务事实源；Redis/Celery 结果、研究文件、生成资产与图谱都不能替代它。
- 公开 CI 只使用已提交的合成 fixtures；真实素材验收只发生在本地 Private Gate。
- **⚠️ 本仓现为私有。若将来转公开，必须先清理：生产地址、`outputs/` 商业素材与快照（见 ADR 0006）、历史提交中的敏感物（需重写历史）。**

## 9. 当前状态与路线图

**已完成并验收**：S1-S6 六场景生产技术门 + 人工 pass（2026-11-08/09 生产运行记录）；SV-101~SV-205 只读工作台五屏；双工作台生产部署与只读 smoke；CI 连红修复后持续全绿。

**进行中 / 待决策**：`video-generations` API 去留（全项目体检 115 条的最后一条）；Decision Brief（Insight & Performance）实施（设计已选定）；根路径接管与粉台下线路径；`.ua` 能力图谱重扫。

路线图详情见 [`docs/product/roadmap.md`](docs/product/roadmap.md)，交付台账见 [`docs/product/sv-agent-implementation-tickets.md`](docs/product/sv-agent-implementation-tickets.md)。
