# 商品短视频工作台（Product Video Workbench）

> 说明：本仓历史上曾使用旧代号 `SV-Agent` / `FactFrame`，卖家面与对外产品身份已于 M2-5（[ADR 0014](docs/adr/0014-seller-surface-debranding-and-tenant-motion-presets.md)）统一收敛至单一配置源 [`config/product-identity.json`](config/product-identity.json)。

录入一个商品，系统自动产出脚本、分镜、配音、成片；系统质检后交人工评审留档，每个版本、每笔消耗与审批都可追溯。本仓为私有活跃版本库（旧仓 `Lute_AI_Video`、`reverse_engineer_mode` 均已归档）。

> 私有仓 · 生产域名占位：`<PUBLIC_DOMAIN>`（由运维负责人持有，严禁写入真实域名、桶名或服务器路径）

## 1. 解决什么问题

| 业务痛点 | 系统给什么 |
| --- | --- |
| 出片慢、贵、质量看人 | **S1–S5 + FAST** 六场景流水线（`/s6` 为 `/fast` 前端兼容别名）：脚本 → 商品图 → 视频 → 配音 → 合成自动执行，每步有门禁与商品事实绑定 |
| 爆款方法论在人脑里，人走能力就走 | 复刻 SOP、工具链与脱敏净室台账沉淀在仓库；重体积商业媒体按 [ADR 0006](docs/adr/0006-separate-public-synthetic-ci-from-private-asset-validation.md) 修订迁移至版本化私有对象存储 |
| 质量与合规靠自觉 | 13 项自动质检 + 禁止性声明校验 + 人工评审留档，机器不自说自话，结论有据可查 |

## 2. 能做什么（按使用旅程）

**① 录入商品** — 手动填写，或粘贴公开商品页链接自动导入（仅限公开结构化数据，内置 IP Pinning SSRF 防护与受控重定向）。系统为商品建立事实账本（提议 / 确认 / 驳回 / 锁定），只有确认或锁定的事实才允许进入产品声明与视频出片。

**② 生成内容** — 选 `S1–S5 + FAST` 场景一键出片：文本脚本 → 腾讯云 VOD AIGC 商品图 → 首帧视频生成（多模型路由）→ 腾讯云 MPS TTS 配音 → ffmpeg 合成加字幕。执行期采用租约/CAS、Outbox 可靠投递与单事务幂等预占；失败重试不产生重复扣费。

**③ 审核把关** — 自动质检 13 项（静音、黑屏、音量、字幕等），不合格不放行；成片连同字幕、脱敏回执与质检报告打包成评审包，供人工过目并留档结论。已通过成片进入多租户成片资产库（`/assets`）。

**④ 费用与点数控制** — 每项目默认硬顶（4 张图、30 秒视频、2000 字配音、6 次付费提交）并辅以全局急停开关 `REM_PAID_CALLS_ENABLED`；M3-1（[ADR 0016](docs/adr/0016-points-ledger-versioned-pricing-and-budget-attribution.md)）已落地可审计点数账本与版本化合成价卡（真实扣费保护锁 `REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED` 默认关闭）；`/billing` 页展示腾讯云月度产品账单（受 CAM 只读权限 `403 BILLING_PERMISSION_REQUIRED` 边界约束）与项目级消耗明细。

**⑤ 复盘追溯** — 脚本、分镜、成片全版本只增不改地保存，支持字段级对比与导出；每个项目的时间线、预算用量、评审结论与诊断包随时可查。

## 3. 生产与退役过渡状态

- **当前镜像形态（B5 / F-ACC）**：`apps/web/Dockerfile` 已内置 `studio-build` 阶段，将 `apps/studio/dist` 挂载在根路径 `/`，静态资源位于 `/_studio/`，内部旧调试台位于 `/ops/`（真实 IP 白名单隔离），MCP 协议由独立源 `mcp-gateway`（端口 `8081`）承载。
- **历史过渡形态与四阶段零停机切流退役**：早期生产曾同域并存旧版粉台（根路径 `/`）与本仓控制台（`/console/`）；仓内仍保留根路径切流模板（`infra/nginx-root-cutover.conf`）、退役说明页（`infra/legacy-retired-archive.html`）、原子切流/快速回滚脚本（`infra/ops/{cutover,rollback}_root_nginx.sh`）及完整手册 [`docs/operations/legacy-pink-console-retirement.md`](docs/operations/legacy-pink-console-retirement.md)。真实生产切流与停机为人工操作，需 14 天观察期与 `D-77` `release_signer` 签认。
- 只读探活（切流前默认 `console` 模式；切流后使用 `--mode root`）：

```bash
export REM_BEARER_TOKEN="<oidc-bearer-jwt>"
export REM_BILLING_ACCOUNT_ID="<billing-account-uuid>"
uv run --project apps/api python tools/production_smoke.py --base-url https://<PUBLIC_DOMAIN>/console
uv run --project apps/api python tools/production_smoke.py --base-url https://<PUBLIC_DOMAIN> --mode root
```

## 4. 快速开始（本地）

前置：Docker Desktop/Engine + Compose；宿主机开发另需 Python 3.12、uv 0.11.14、Node 22.12–22.x。

```bash
cp .env.example .env
docker compose -f infra/docker-compose.yml up -d --build
```

- Web: <http://localhost:5173> · OpenAPI: <http://localhost:8000/docs>（生产环境关闭）· 健康: `/health/live`、`/health/ready`
- 默认 provider 为确定性实现，不发外部模型请求，零成本试用

宿主机开发：

```bash
docker compose -f infra/docker-compose.yml up -d postgres redis
uv sync --project apps/api --python 3.12 --all-extras --frozen
uv run --project apps/api python -m alembic -c apps/api/alembic.ini upgrade head
uv run --project apps/api uvicorn app.main:app --app-dir apps/api --reload
npm --prefix apps/web ci && npm --prefix apps/web run dev
uv run --project apps/api celery -A app.worker.celery_app:celery_app worker --loglevel=INFO -Q video_interactive,celery,video_batch
```

**Provider 密钥**：在 <http://localhost:5173/settings/providers> 配置（共 11 个 Provider，全部支持免费只读探活与最小可用配置向导）。密钥经 Fernet 加密入库，接口只返回末四位掩码；详见 [`docs/product/provider-settings.md`](docs/product/provider-settings.md)。

## 5. 测试与验证

| 门禁 | 内容 | 口径（`99a738b` / M3-6 基线） |
| --- | --- | --- |
| 后端 | `ruff` + `mypy` + 全量 `pytest`（`pr-quick` / `main-full` 分流，双 PG 库 + `alembic check` 0 漂移） | CI `pr-quick` `1538/0/0`、`main-full` `1809/0/0`（宿主机无 `ffmpeg` 为 `1802/0/7`） |
| 前端 | `eslint` + `typecheck:app/test` + `vitest` + `build` + `check:bundle` + D04-05 扫描 | `364/0/0`，`npm audit --audit-level=high` `0` 漏洞，`hard_block=0` |
| 契约 | `Sage-Native-soul` Epoch `1.4`（44 份锁定契约，fail-closed） | 后端 `93/0/0`、前端 `22/0/0`、infra `10/0/0` |
| 文档与瘦身 | `check_doc_consistency`（敏感元数据/链接；`main-full` 附加 `--check-ua`）+ `tools/repo_slimming` 合成单测 | CI 阻塞 |
| 端到端 | Playwright E2E（硬化生产 Compose overlay，原生 Chromium，3 连跑） | `20/0/0` × 3（0 跳过、0 重试） |
| 切流演练 | `infra/docker-compose.cutover-drill.yml` + `production_smoke --mode root` | 切流 `1s`、回滚 `<1s`（11/11 全绿） |

完整命令与故障排查见 [`docs/development/testing.md`](docs/development/testing.md)。口径纪律：CI 绿 ≠ 真实素材库验收 ≠ 生产验收 ≠ 发布/商业授权。

## 6. 仓库导览与文档

| 目录 | 职责 |
| --- | --- |
| `apps/api` · `apps/studio` · `apps/web` | FastAPI 后端 + 卖家端 Studio 前端（根路径 `/`）+ 冻结内部运维台（`/ops/`） |
| `tools/` | `ci/`、`load/`（本地压测与浸泡）、`repo_slimming/`、`ops/`、`production_smoke.py`、`video_smoke/`、`viral_replication(+oracle)/`、`momcozy_assets/`、`oumomo_experiments/` |
| `infra/` · `migrations/` | Docker Compose（开发/生产/边缘/演练）、双源 Nginx 模板（`web:8080` + `mcp-gateway:8081`）、运维脚本与 Alembic 迁移链（唯一 head `0042_project_cancelled_status`） |
| `docs/` | 活文档：架构、产品、运维、研究、决策、ADR (`0001`–`0029`，其中 `0026` 预留给 F5) |
| `sites/` · `.agents/` | 公开静态体验（`dist/` 过渡归档）· Agent skills 与 workflows |
| `outputs/` | 净室文本台账（商业媒体与补丁快照按 `ADR 0006` 修订解除跟踪迁至私有冷备） |
| `.ua/` | 能力图谱（仅导航，不是事实源） |

Agent 从 [`AGENTS.md`](AGENTS.md) 进入；人类读者从 [`docs/index.md`](docs/index.md) 开始；关键运维手册见：
- [`docs/operations/production-deployment.md`](docs/operations/production-deployment.md)（部署与验收）
- [`docs/operations/legacy-pink-console-retirement.md`](docs/operations/legacy-pink-console-retirement.md)（旧粉台四阶段退役）
- [`docs/operations/media-archive-upload-runbook.md`](docs/operations/media-archive-upload-runbook.md)（商业媒体冷备上传与校验）
- [`docs/operations/git-history-rewrite-runbook.md`](docs/operations/git-history-rewrite-runbook.md)（历史重写瘦身预案，仅文档）
- [`docs/operations/slo-oncall-runbook.md`](docs/operations/slo-oncall-runbook.md)（SLO / 值班速查模板）
- [`docs/operations/leak-detection.md`](docs/operations/leak-detection.md)（资源泄漏探测与 24h 浸泡）

## 7. 安全与边界

- **鉴权与多租户**：默认拒绝 ASGI 鉴权护栏 + Desktop Bearer v1.2（RS/ES 非对称 JWT + `X-Billing-Account` + 注销永久墓碑 + `v3` 资源绑定 HttpOnly 票据）；详见 [ADR 0012](docs/adr/0012-multi-tenant-data-foundation.md)、[ADR 0013](docs/adr/0013-desktop-bearer-identity-and-revocation.md)。
- **平行入口退役**：`POST /api/v1/video-generations` 已于 [ADR 0011](docs/adr/0011-video-outbox-bounded-worker-and-parallel-api-retirement.md) 退役（返回 `410 Gone`），统一收敛至 `POST /api/v1/video-projects`。
- **钱怎么控**：每项目硬顶 + 单事务预占 + 人工对账闭环 + `REM_PAID_CALLS_ENABLED` 急停 + `REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED=false` Wave-4 锁。
- **事实从哪来**：PostgreSQL 是唯一业务事实源；Redis/Celery 结果、研究文件、生成资产与图谱都不能替代它。
- **内容怎么合规**：违规声明系统拒绝；发布永远人工把关——`provider succeeded` ≠ 内容、权利、商业或发布验收，系统不自动发布任何内容。
- **托管 CI**：严格只使用已提交的合成 fixtures；商业媒体按 [ADR 0006](docs/adr/0006-separate-public-synthetic-ci-from-private-asset-validation.md) 修订迁移至版本化私有对象存储。

## 8. 当前状态

- **M1–M2 已封版**：安全兜底、防超扣租约/对账、Outbox 可靠投递、`video-generations` 退役、Epoch `1.4` 契约锁、多租户底座、Desktop Bearer、去代号化与 FactFrame 强绑定、受控嵌入与主题 Token 均已合入。
- **M3 已合入核心能力**：点数账本与合成价卡（`0030`）、成片资产库（`0031`）、配置向导与 11-Provider 探活、数据层对齐与 MCP 幂等落库（`0032`，`alembic check` 0 漂移）、JSON 日志/`/metrics`/告警/`infra/ops/`、文档漂移清零与退役/瘦身方案准备。
- **W1–W4 网页端产品化已合入基线（标签 `web-w4`，head `0042_project_cancelled_status`）**：网页会话与 CSRF（`0033`）、统一分镜与多镜头合成（`0034`）、Studio API/SSE/直传/限流（`0035`）、交付信封与 `.sagepack`（`0036`）、售价卡与账本端口（`0037`）、MCP 持久化与 D-72 鉴权（`0038`）、爆款复刻运行时（`0039`）、批量多版本/多尺寸/租户配额（`0040`）、数字人授权与多语言配音（`0041`，生产硬锁关闭）、取消状态（`0042`）及 `apps/studio` 卖家端工作台。真实扣费 `REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED` 与数字人 `REM_STUDIO_FEATURE_AVATAR_DUBBING` / `REM_AVATAR_TENANT_UPLOAD_ENABLED` 在生产保持关闭。
- **待人工与后续窗口**：真实 `outputs/` 清单生成与私有 COS 上传校验 → 合并解除跟踪草稿 PR → 批准窗口历史重写 → 生产上线前人工检查清单与真实供应商/法务验收；Decision Brief 已按 `ADR-REC-04` 延后至 M3+。
