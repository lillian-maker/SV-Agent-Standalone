# SV-Agent — 把带货短视频生产变成一条可审计的自动化流水线

录入一个商品，系统自动产出脚本、分镜、配音、成片；系统质检后交人工评审留档，每个版本、每笔花费都可追溯。本仓是从 [`Lute_AI_Video`](https://github.com/zjgulai/Lute_AI_Video)（已归档）提炼能力重写的第二代系统，基于 FactFrame 运行时——商品事实、内容版本与执行状态全程可追溯，Momcozy 为主品牌工作区。

> 私有仓 · [![CI](https://github.com/zjgulai/SV-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/zjgulai/SV-Agent/actions/workflows/ci.yml) · 生产：<https://video.luteos.com/console/> · 旧仓 `Lute_AI_Video`、`reverse_engineer_mode` 均已归档，本仓为唯一活跃版本库

## 1. 解决什么问题

| 业务痛点 | 系统给什么 |
| --- | --- |
| 出片慢、贵、质量看人 | 六场景流水线（S1-S6）：脚本 → 商品图 → 视频 → 配音 → 合成自动执行，每一步有门禁 |
| 爆款方法论在人脑里，人走能力就走 | 复刻 SOP、工具链与案例库沉淀在仓库：KleanPal 案例 172 条成片与全过程产物可查证 |
| 质量与合规靠自觉 | 13 项自动质检 + 禁止性声明校验 + 人工评审留档，机器不自说自话，结论有据可查 |

## 2. 能做什么（按使用旅程）

**① 录入商品** — 手动填写，或粘贴公开商品页链接自动导入（仅限公开结构化数据，内置 SSRF 防护）。系统为商品建立事实账本（提议 / 确认 / 驳回 / 锁定），只有确认过的事实才允许写进产品声明——从源头挡住「瞎承诺」。

**② 生成内容** — 选场景一键出片：文本脚本 → 腾讯云 VOD AIGC 商品图 → 首帧视频生成（TokenHub 五模型路由）→ 腾讯云 MPS TTS 配音 → ffmpeg 合成加字幕。任务中断重跑不重复扣费；每个成品都能查到用了哪个模型、花了多少额度。

**③ 审核把关** — 自动质检 13 项（静音、黑屏、音量、字幕等），不合格不放行；成片连同字幕、质检报告、脱敏回执打包成评审包，供人工过目并留档结论。

**④ 费用可控** — 每个项目默认硬顶：4 张生成图、30 秒生成视频、2000 字配音、6 次付费提交，超限自动停；腾讯云账单在 `/billing` 页按产品对账，花在哪里一目了然。

**⑤ 复盘追溯** — 脚本、分镜、成片全版本只增不改地保存，支持字段级对比与导出；每个项目的时间线、预算用量、评审结论随时可查。

## 3. 实际业务价值

- **生产提效**：从商品录入到成片全流程自动执行，六个场景均已在生产环境真实出片并完成人工评审留档（2026-11-08/09 生产运行记录），不是概念验证。
- **成本可控**：花钱有硬顶、超限自动停、账单可对账，不会失控扣费。
- **重试不重复计费**：生成任务断点续跑、提交防重，失败重试不产生第二笔费用。
- **合规留痕**：违规声明被系统直接拒绝；每个成片有评审包存档，谁批的、批了什么可查。
- **知识资产化**：244 个商品素材 bundle、复刻案例库、方法论 SOP 全部在仓库内，可检索、可复用、不随人员流动丢失。

## 4. 生产环境

生产为同一域名双工作区：<https://video.luteos.com/console/> 提供本仓的 SV-Agent 审计工作台与 S1-S6 生产台；根路径为旧版粉台 Short Video Factory（独立部署，源码快照在 `outputs/pink-console-server-patches/`）。部署、验收、备份与回滚 runbook 见 [`docs/operations/production-deployment.md`](docs/operations/production-deployment.md)。只读探活：

```bash
uv run --project apps/api python tools/production_smoke.py --base-url https://video.luteos.com/console
```

## 5. 快速开始（本地）

前置：Docker Desktop/Engine + Compose；宿主机开发另需 Python 3.12、uv 0.11.14、Node 22.12–22.x。

```bash
cp .env.example .env
docker compose -f infra/docker-compose.yml up -d --build
```

- Web: <http://localhost:5173> · OpenAPI: <http://localhost:8000/docs> · 健康: `/health/live`、`/health/ready`
- 默认 provider 为确定性实现，不发外部模型请求，零成本试用

宿主机开发：

```bash
docker compose -f infra/docker-compose.yml up -d postgres redis
uv sync --project apps/api --python 3.12 --all-extras --frozen
uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade head
uv run --project apps/api uvicorn app.main:app --app-dir apps/api --reload
npm --prefix apps/web ci && npm --prefix apps/web run dev
uv run --project apps/api celery -A app.worker.celery_app:celery_app worker --loglevel=INFO
```

**Provider 密钥**：在 <http://localhost:5173/settings/providers> 配置（TokenHub、腾讯云 VOD 中转、DeepSeek、OpenAI、Anthropic、poyo.ai、Seedance、SiliconFlow、ElevenLabs 等）。密钥加密入库，接口只返回掩码；详见 [`docs/product/provider-settings.md`](docs/product/provider-settings.md)。

## 6. 测试与验证

| 门禁 | 内容 | 基线（2026-12-05） |
| --- | --- | --- |
| 后端 | ruff + mypy + 全量 pytest（一次性库） | 989 过 / 8 跳过，全绿 |
| 前端 | eslint + tsc + vitest + build | 191 测试全过，全绿 |
| 契约 | viral_replication 契约/oracle、momcozy 合成、oumomo | 全绿 |
| 线上 | production_smoke `/console` | 5/5（根路径 404 为已知存量） |

完整命令见 [`docs/development/testing.md`](docs/development/testing.md)。注意口径：CI 绿 ≠ 真实素材库验收 ≠ 生产验收 ≠ 发布/商业授权。

## 7. 仓库导览与文档

| 目录 | 职责 |
| --- | --- |
| `apps/api` · `apps/web` | FastAPI 后端 + React 工作台 |
| `tools/` | video_smoke、viral_replication(+oracle)、momcozy_assets、oumomo_experiments 等确定性工具 |
| `infra/` · `migrations/` | docker compose（开发/生产/边缘）+ Alembic 迁移链（至 `0019`） |
| `docs/` | 活文档：架构、产品、运维、研究、决策、ADR |
| `sites/` · `.agents/` | 公开静态体验 · Agent skills 与 workflows |
| `outputs/` | 证据资产：Momcozy 素材库、KleanPal 案例、生成图归档、粉台快照（2026-12-05 起随仓跟踪；p0/p1 回执仍本地） |
| `.ua/` | 能力图谱（仅导航，不是事实源） |

Agent 从 [`AGENTS.md`](AGENTS.md) 进入（安全规则 + 任务路由）；人类读者从 [`docs/index.md`](docs/index.md) 开始；路线图见 [`docs/product/roadmap.md`](docs/product/roadmap.md)；关键决策见 [ADR 0006](docs/adr/0006-separate-public-synthetic-ci-from-private-asset-validation.md)（公开 CI / 私有资产隔离）、[ADR 0007](docs/adr/0007-sv-agent-task-runtime-and-authorization.md)（Task 运行时与授权）、[ADR 0008](docs/adr/0008-video-generation-runtime.md)（视频生成运行时）。

## 8. 安全与边界

- **谁能用**：应用当前无登录、账号、计费与社交发布层；公开部署必须配 `REM_SETTINGS_WRITE_TOKEN`（保护 provider 设置写入）、nginx 限流与安全组（只放行 22/80/443）。
- **钱怎么控**：每项目硬顶 + 超限 fail closed + 提交防重；密钥加密存储、接口只回掩码、回执脱敏 provider task id。
- **内容怎么合规**：违规声明系统拒绝；发布永远人工把关——`provider succeeded` ≠ 内容、权利、商业或发布验收，系统不自动发布任何内容。
- **事实从哪来**：PostgreSQL 是唯一业务事实源；Redis/Celery 结果、研究文件、生成资产与图谱都不能替代它。
- **公开 CI**：只使用已提交的合成 fixtures；真实素材验收只发生在本地 Private Gate。
- **⚠️ 本仓现为私有。若将来转公开，必须先清理：生产地址、`outputs/` 商业素材与快照（见 ADR 0006）、历史提交中的敏感物（需重写历史）。**

## 9. 当前状态与路线图

**已完成并验收**：S1-S6 六场景生产技术门 + 人工评审留档（2026-11-08/09 生产运行记录）；SV-Agent 审计工作台只读五屏（任务收件箱、新建任务、任务详情、证据工件、审批回放）；双工作台生产部署与只读探活全过；CI 修复后持续全绿。

**进行中 / 待决策**：`video-generations` API 去留（全项目体检 115 条的最后一条）；Decision Brief（洞察与表现决策简报）实施（设计已选定）；根路径接管与粉台下线路径；`.ua` 能力图谱重扫。

交付台账见 [`docs/product/sv-agent-implementation-tickets.md`](docs/product/sv-agent-implementation-tickets.md)。
