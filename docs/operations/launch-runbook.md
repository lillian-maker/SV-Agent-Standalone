# 上线运行手册（Launch Runbook）

> 基线提交：`a214c6c2c4e01ef0bba1af372f5642692ed3d1f1`（`web-w4`）· 已合并 PR #39（`a249682c` / `W5-FIX1`）· Alembic head `0042_project_cancelled_status`
> 本手册是上线与值班的总入口，汇总关键配置、开关、监控告警、故障处置、急停、回滚与备份恢复操作。详细背景与历史演练请点击各节链接，不重复复制。
> **口径说明**：本文引用的演练数字均来自本地隔离环境演练，不代表生产容量或生产可恢复性已验证。

## 1. 部署入口与拓扑

- **双源拓扑**：网页源 `web:8080`（`/` 挂载 `apps/studio/dist`、`/_studio/` 哈希资源长缓存、`/ops/` 隔离旧调试台）；MCP 独立源 `mcp-gateway:8081`（`/mcp/v1`，默认拒绝一切浏览器 `Origin`）。
- **生产编排**：`infra/docker-compose.prod.yml`（严格 **pull-only**，不含 `build:` 段）+ `infra/docker-compose.prod.edge.yml`（接入外部边缘网络）。本地演练构建叠加 `infra/docker-compose.prod.build.yml`。
- **详细文档**：
  - [生产部署与验收](production-deployment.md)
  - [生产架构规划](production-architecture.md)
  - [上线前人工事项清单](pre-launch-manual-checklist.md)
  - [旧粉台四阶段零停机退役](legacy-pink-console-retirement.md)

## 2. 必填配置与机密清单

| 变量名 | 用途 | 默认值 / 要求 |
| --- | --- | --- |
| `REM_DATABASE_URL` | PostgreSQL 异步连接串 | 外部库必填，不含开发默认密码。**`--profile local-db` 注意**：内置 `postgres` 服务的 `POSTGRES_USER` 与 `POSTGRES_DB` 均固定为 `reverse_engineer_mode`；启用 `local-db` 时建议省略本项（复用内置模板），或确保显式值中的用户名、库名均为 `reverse_engineer_mode`、主机为 `postgres:5432` 且密码与 `REM_POSTGRES_PASSWORD` 一致（否则 `migrate` 鉴权失败） |
| `REM_POSTGRES_PASSWORD` | `local-db` profile 或模板连接串密码 | 使用模板或 `local-db` 时必填；若复用内置 `REM_DATABASE_URL` 模板，避免使用含 `/`、`+`、`@`、`:`、`#` 等 URL 保留字符（推荐 `token_hex` 或 `token_urlsafe`） |
| `REM_REDIS_PASSWORD` | Redis `requirepass` 密码 | 必填，强随机 |
| `REM_CREDENTIAL_ENCRYPTION_KEY` | Provider 密钥 Fernet 加密键 | 必填；轮换配合 `*_PREVIOUS` |
| `REM_IDENTITY_HASH_KEY` | 邮箱/手机/IP/UA/Store API Key HMAC-SHA256 密钥 | 必填，强随机 |
| `REM_RESOURCE_TICKET_SECRET` | `v3` 资源票据签名键 | 必填；轮换配合 `*_PREVIOUS` |
| `REM_METRICS_SCRAPE_TOKEN` | 内部 Prometheus 抓取 `/metrics` 令牌 | 必填（公网 Nginx 返回 `404`） |
| `REM_API_IMAGE` / `REM_WEB_IMAGE` / `REM_MCP_IMAGE` / `REM_IMAGE_TAG` | 私有镜像仓库与不可变 `sha-<commit>` 标签 | 生产只拉取不可变 SHA 标签 |
| `REM_SAGE_DESKTOP_OIDC_ISSUER` / `JWKS_URI` / `AUDIENCE` | 桌面 Bearer OIDC 验签参数 | `JWKS_URI` 必须为 `https://` 且非 `dev-oidc` |
| `REM_WEB_SESSION_SECRET` / `REM_WEB_ALLOWED_ORIGINS` | 网页会话 Cookie 与 CSRF 来源白名单 | 启用网页登录或 D13 票据时必填 |
| `REM_TRUSTED_PROXY_HOPS` | 可信反向代理跳数 | 默认 `1`（每增加一层代理 `+1`） |
| `REM_WEB_TRUSTED_PROXY_CIDRS` / `REM_WEB_OPS_ALLOWED_CIDRS` | `/ops/` 真实 IP 信任代理与允许网段 | `/ops/` 默认仅放行回环 `127.0.0.1/32`、`::1/128`（`<PRIVATE_PROXY_CIDR>` 按实际配置） |
| `REM_SAGEPACK_SIGNING_KEY_ID` / `PRIVATE_KEY_FILE` / `PUBLIC_KEY_RING_FILE` | `.sagepack` Ed25519 签名密钥与公钥环 | 只读挂载，严禁入仓 |
| `REM_COS_BUCKET` / `REGION` / `SECRET_ID` / `SECRET_KEY` / `PREFIX` | 私有腾讯云 COS 对象存储 | 使用最小权限 CAM 子账号；**注意**：客户端采用 COS v5 SHA-1 签名，不兼容 S3 SigV4（MinIO） |

部署前核验前端镜像：`apps/web/scripts/verify-web-image.sh <web-image-tag> <host-port>`。

> **本地从零部署（`--profile local-db`）踩坑提示（W5-FIX2 实测）**：
> - `infra/docker-compose.prod.yml` 为严格 pull-only，本地构建演练**必须**叠加 `-f infra/docker-compose.prod.build.yml` 并使用 `up -d --build`，同时将 `REM_API_IMAGE` / `REM_WEB_IMAGE` / `REM_MCP_IMAGE` / `REM_IMAGE_TAG` 设为本地标签（否则默认 `sv-agent-*:prod` 会在无仓库时拉取失败）。
> - `REM_POSTGRES_PASSWORD`、`REM_REDIS_PASSWORD`、`REM_CREDENTIAL_ENCRYPTION_KEY`、`REM_IDENTITY_HASH_KEY`、`REM_RESOURCE_TICKET_SECRET`、`REM_METRICS_SCRAPE_TOKEN` 缺任一项会在 `docker compose config` 阶段即被 `:?` 阻断；而 `REM_SAGE_DESKTOP_OIDC_{ISSUER,JWKS_URI,AUDIENCE}` 在 compose 中默认空串，会在 **`api` 容器启动校验阶段** fail-closed（`REM_BREAK_GLASS_ACCESS_ENABLED=false` 时必填）。
> - `REM_WEB_BIND_PORT` / `REM_MCP_BIND_PORT` 默认绑定回环 `8080` / `8081`；本机若已有其他服务占用，请在 `.env` 中改用未占用端口（如隔离演练 `16xxx`）。
> - 在 `REM_SAGE_WEB_AUTH_ENABLED=false` 且 `REM_WEB_TICKET_AUTH_ENABLED=false` 的最小配置下，可不填 `REM_WEB_SESSION_SECRET` 启动至 `/health/ready=200`（启用网页登录或 D13 票据时必填）；宿主机若开启代理，执行本地 compose 与 `curl` 前须去掉代理环境变量（见 §9）。

## 3. 功能开关与硬锁清单

| 开关 / 配置项 | 代码默认 (`settings.py`) | 生产编排 (`docker-compose.prod.yml`) | 谁能改 | 怎么改 |
| --- | :---: | :---: | --- | --- |
| `REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED` | `false` | `false`（默认锁死） | 项目负责人书面解封 | 改 `.env` + 滚动重启 `api`/`worker` |
| `REM_STUDIO_FEATURE_AVATAR_DUBBING` | `false` | **`"false"`（写死）** | 项目负责人 + 法务 + 再次验收 | 改 compose + 接真实供应商后发版 |
| `REM_AVATAR_TENANT_UPLOAD_ENABLED` | `false` | **`"false"`（写死）** | 项目负责人 + 法务 | 同上 |
| `REM_AVATAR_DUBBING_ENABLED_TARGET_REGIONS` | `"CN,US"` | `"CN,US"`（写死） | 项目负责人 + 法务 | 同上 |
| `REM_PAID_CALLS_ENABLED` | `true` | `true`（可运行期急停） | 值班 SRE / DRI | 运行期 Redis 覆盖键 `rem:ops:paid_calls_enabled`（见 §6）或改 `.env` |
| `REM_VIRAL_REPLICATION_ENABLED` | `false` | `false` | 项目负责人 / DRI | 改 `.env` + 滚动重启 `api`/`worker` |
| `REM_STUDIO_FEATURE_BATCH_VARIANTS` | `true` | `true` | DRI | 改 `.env` + 滚动重启 |
| `REM_STUDIO_FEATURE_MULTI_ASPECT_RATIO` | `true` | `true` | DRI | 改 `.env` + 滚动重启 |
| `REM_BREAK_GLASS_ACCESS_ENABLED` | `false` | `false` | 项目负责人 / 安全 | 仅应急过渡期开启并审计，用后立即改回 `false` |
| `REM_SAGE_WEB_AUTH_ENABLED` | `false` | `false` | 身份负责人 / DRI | Logto 正式应用就绪后改 `.env` |
| `REM_WEB_TICKET_AUTH_ENABLED` | `false` | `false` | 身份负责人 / DRI | 完成 D13 `sub`/`public_id` 联调前保持关闭 |
| `REM_HEALTH_READY_REQUIRE_WORKER` | `false` | **`true`** | 值班 SRE | 应急排障时临时置 `false` |
| `REM_HEALTH_READY_REQUIRE_REDIS` | `true` | `true` | 值班 SRE | 仅排障时评估调整 |
| `REM_STUDIO_HIGH_COST_RATE_LIMIT_PER_MINUTE` | `20` | `20` | DRI | 改 `.env` + 滚动重启 `api` |
| `REM_STUDIO_MAX_CONCURRENT_SSE_PER_TENANT` | `5` | `5` | DRI | 改 `.env` + 滚动重启 `api` |
| `REM_QUOTA_DEFAULT_DAILY_CREDITS` / `MONTHLY_CREDITS` | `5000` / `50000` | `5000` / `50000` | 财务 / DRI | 全局改 `.env`；单租户走配额 API（审计表 `tenant_quota_policies`） |
| `REM_SCHEDULER_MAX_BATCH_IN_FLIGHT_PER_TENANT` | `1` | `1` | DRI | 改 `.env` + 滚动重启 `reconciler`/`worker` |

## 4. 监控与告警（`infra/observability/alerts.yml`）

- 抓取配置示例：`infra/observability/prometheus.example.yml`（内网抓取 `sv-agent-api:8000/metrics`，Bearer Token 校验）。
- 路由示例：`infra/observability/alertmanager.example.yml`；值班模板与 SLO 见 [SLO 与值班应急 Runbook](slo-oncall-runbook.md)。
- 规则单测：`infra/observability/alerts_test.yml`（通过 `promtool test rules` 验证）。

| 告警名 | 级别 | 表达式摘要 | `for` | 含义与处置 |
| --- | :---: | --- | :---: | --- |
| `SvAgentReadinessDown` | critical | `sv_agent_readiness_status == 0` | `30s` | `/health/ready` 返回 `503`，立即查失败依赖项 |
| `SvAgentPostgresDown` | critical | `dependency_up{dependency="postgres"} == 0` | `30s` | 检查托管 PG 健康、连接数与 `REM_DATABASE_URL` |
| `SvAgentAlembicSchemaBehind` | critical | `dependency_up{dependency="alembic_head"} == 0` | `30s` | 数据库版本落后于应用代码 head，执行 `migrate` |
| `SvAgentRedisDown` | critical | `dependency_up{dependency="redis"} == 0` | `30s` | 检查 Redis 进程、密码与 `maxmemory` |
| `SvAgentCeleryWorkerDown` | critical | `dependency_up{dependency="celery_worker"} == 0` | `30s` | 检查 `worker` 容器与 Celery broker 连通性 |
| `SvAgentEncryptionKeyInvalid` | critical | `dependency_up{dependency="encryption_key"} == 0` | `30s` | 检查 `REM_CREDENTIAL_ENCRYPTION_KEY` |
| `SvAgentDiskNotWritable` | critical | `dependency_up{dependency="disk_writable"} == 0` | `30s` | 检查输出卷挂载权限与磁盘空间 |
| `SvAgentObjectStoreDown` | critical | `dependency_up{dependency="object_store"} == 0` | `30s` | 检查 COS 凭据、网络与桶健康 |
| `SvAgentPaidCallsKillSwitchActive` | warning | `sv_agent_paid_calls_enabled == 0` | `30s` | 全局付费急停已激活（`V2-OBS-01` 已由 PR #39 修复：`a249682c`） |
| `SvAgentHighHttp5xxRate` | critical | 1m 5xx 比例 `> 0.05` | `45s` | 查 API JSON 日志 `request_id`/`error_code` |
| `SvAgentOutboxDeadLettersIncreasing` | warning | `delta(sv_agent_outbox_dead_letters_current[5m]) > 0` | `30s` | Outbox 死信增长（`V2-OBS-02` 已由 PR #39 修复：`a249682c`） |
| `SvAgentReconcilerStale` | warning | `sv_agent_reconciler_last_heartbeat_age_seconds > 60 or < 0` | `30s` | Reconciler 心跳超时或缺失，见 [SLO 与值班应急 Runbook](slo-oncall-runbook.md) |
| `SvAgentWorkerTaskFailures` | warning | `increase(sv_agent_worker_tasks_total{outcome="failure"}[5m]) > 0` | `30s` | Worker 任务失败（Celery Redis 计数 + PG `worker_dead_letters`，仅看趋势增长） |

> **W5-V2 演练发现与修复状态**：
> - `V2-OBS-01`（**已由 PR #39 修复，`a249682c`**）：原 `a214c6c2` 上 `apps/api/app/api/metrics.py` 抓取时仅读 `settings.paid_calls_enabled`，未读 Redis 覆盖键 `rem:ops:paid_calls_enabled`；现已修复为跨进程读取有效状态。
> - `V2-OBS-02`（**已由 PR #39 修复，`a249682c`**）：原 `a214c6c2` 上 `reconciler` 死信计数未同步至 API `/metrics`；现已改用 `sv_agent_outbox_dead_letters_current` 并通过 `delta(...[5m]) > 0` 触发 `SvAgentOutboxDeadLettersIncreasing`。
> - `V2-OBS-03`（**已由 PR #39 修复，`a249682c`**）：`/health/ready` 仍不含 `reconciler`，但已新增 `sv_agent_reconciler_last_heartbeat_age_seconds` 与 `SvAgentReconcilerStale` 告警覆盖。

## 5. 常见故障处理

| 现象 | 首查命令 / 线索 | 处置 |
| --- | --- | --- |
| `503 DEPENDENCY_UNAVAILABLE` | `curl -sS http://127.0.0.1:8080/health/ready` | 查看 `checks` 中为 `failed` 的依赖并对应排查 PG/Redis/Worker/COS/磁盘 |
| `429 STUDIO_RATE_LIMITED` | 响应头 `Retry-After` | 确认是否单租户高频调用 `studio_high_cost`（默认 `20/min`）或 `studio_write`（`60/min`） |
| `429 QUOTA_*_EXCEEDED` | 错误码与 `tenant_quota_policies` | 核实租户当日/当月/批量点数限额与在途项目数 |
| `429 AUTH_RATE_LIMITED` | `X-Forwarded-Proto` 与 `REM_TRUSTED_PROXY_HOPS` | 确认多层代理未折叠真实客户端 IP 为同一代理 IP |
| `503 PAID_CALLS_DISABLED` | `python -m app.application.paid_calls_guard status` | 确认是否为人工急停或误设 Redis 覆盖键 |
| 任务长期停留 `queued` | 查 `video_project_outbox_events` 与 `worker` 日志 | 若为死信，核实无未对账付费提交后执行人工重放：`python -m app.worker.reconciler retry-dead-letter --project-id <uuid> --tenant-id <uuid> --confirm DEAD_LETTER_RETRY` |
| 列表接口延迟随子项目线性劣化 | `GET /api/v1/studio/video-projects` | 原 `a214c6c2` 存在 N+1 问题（`FU-W4-03`：50 个子项目约 `226ms` / `c10` 约 `3.2 RPS`），**已由 PR #39（`a249682c`）批处理修复** |
| 过期直传垃圾堆积 | `reconciler` 日志 | 手动执行单批清理：`python -m app.worker.reconciler cleanup-expired-uploads --batch-size 100` |

## 6. 全局付费急停步骤

```bash
# 秒级阻断全部新出站付费调用（无需重启容器）
docker compose -p sv-agent-prod -f infra/docker-compose.prod.yml \
  exec api python -m app.application.paid_calls_guard disable

# 确认状态
docker compose -p sv-agent-prod -f infra/docker-compose.prod.yml \
  exec api python -m app.application.paid_calls_guard status

# 恢复（enable 显式开启，clear 回退至环境变量 REM_PAID_CALLS_ENABLED 基线）
docker compose -p sv-agent-prod -f infra/docker-compose.prod.yml \
  exec api python -m app.application.paid_calls_guard clear
```

详情与边界见 [付费调用护栏](../product/paid-call-guardrails.md)。

## 7. 回滚步骤

**推荐原则：只回滚镜像，不做数据库降级（expand-only / forward-only）**。

```bash
./infra/ops/rollback_release.sh --to-tag sha-<上一提交哈希> --env-file .env
```

- 当编排包含 `mcp-gateway` 且未传 `--mcp-health-url` 时，脚本默认从 `--env-file` 读取 `REM_MCP_BIND_PORT`（缺失或为空时回退 `8081`）并校验 `http://127.0.0.1:${REM_MCP_BIND_PORT:-8081}/health/live`；显式传入 `--mcp-health-url` 时以参数为准。
- 脚本已覆盖 `api`、`worker`、`reconciler`、`web` 与（若编排存在）`mcp-gateway`（W5-V2 修复了原脚本遗漏 `mcp-gateway` / `REM_MCP_IMAGE` 的缺陷，W5-FIX2 补齐默认检查 `mcp-gateway` 健康探针与 `--help` 说明，并修复未传 `--profile` 时 Bash 3.2 空数组展开报错；本地仓库回滚演练 `infra/ops/drill_registry_rollback.sh` 实测 `api` 与 `mcp-gateway` 均切回 `sha-drill-v1`）。
- `/health/ready` 的 `alembic_head` 探针允许数据库版本**等于或新于**旧镜像代码 head。
- **跨 `0042` 回滚的重要限制（W5-V2 B.3 实测）**：将 `a214c6c2` 镜像无降级回滚至 `be4399b` 时，容器启动与 `/health/ready` 虽为 `200`（`20.9s`），但 `be4399b` 的 `VideoProjectRepository.get()` / `list_recent()` 读取 `0042` 写入的 `status='cancelled'` 行会抛出 `ValueError: 'cancelled' is not a valid VideoProjectStatus`。若线上已存在 `cancelled` 项目，应**向前修复**或仅回滚至支持 `0042` 的镜像版本。
- **严禁盲目执行 `alembic downgrade`**：迁移 `0041_avatar_licensing_dubbing` 在存在任意 B9 数据（账本/提交/对账 B9 操作或 4 张 B9 表非空）时**按设计拒绝降级**（实测报错 `Refusing downgrade 0041->0040: platform_licensed_talent_assets contains 1 rows...`，事务回滚后停留在 `0042`）；即使无 B9 数据，降级 `0042→0032`（实测 `1.914s`）也会将 `cancelled` 改写为 `failed` 并**删除 33 张表**。

## 8. 备份与恢复步骤

- 逻辑备份（PostgreSQL `-Fc` + `pg_restore --list` 校验 + SHA-256 manifest）：`infra/ops/backup_databases_to_cos.py`。
- 对象存储对账与补传：`infra/ops/reconcile_storage.py`（默认 `--dry-run`，确认后 `--apply`）。
- 注意：上述两个脚本直连腾讯云 COS 域名（`https://<bucket>.cos.<region>.myqcloud.com`），**未读取** `REM_COS_ENDPOINT_URL`；逻辑备份依赖宿主机或容器内安装 `pg_dump`。
- 本地隔离备份恢复演练脚本：`infra/ops/drill_backup_restore.sh`。
- 目标指标：**RPO ≤ 5 分钟**（托管库 PITR）/ **≤ 24 小时**（每日逻辑备份）；**RTO ≤ 60 分钟**。
- 演练步骤与 `CF-04` 预检 SQL 详见 [生产部署与验收 §7、§17.4、§18](production-deployment.md) 与 [资源泄漏检测](leak-detection.md)。
- **W5-V2 本地演练实测（不代表生产容量或生产可恢复性）**：
  - 升级演练（`be4399b` `0032` → `a214c6c2` `0042`）：`CF-04` 两条预检均为 `0` 行；10 个迁移耗时 `3.43s`，总升级至 `/health/ready=200` 耗时 `21.83s`，`invalid_indexes=0`，41 行夹具与在途项目/Outbox/预扣完整存活（注：`be4399b` 生产启动校验要求设置 `REM_SAGE_DESKTOP_OIDC_{ISSUER,JWKS_URI,AUDIENCE}`；`api` 根文件系统只读，临时脚本须写入 `/tmp` tmpfs）。
  - 备份恢复演练：`drill_backup_restore.sh` 通过（`toc_lines=711`、`backup_s=1`、`restore_s=2`、`total_s=9`）；`v2-backup` 金丝雀演练（`T0` 备份 `406492` 字节 / `711` TOC → `T1` 写入金丝雀 → 销毁 → 恢复）实测 **`RTO=0.984s`**、金丝雀 **`RPO=2.502s`**，`T0` 数据完整、`T1` 不存在、`reconcile_storage.py` 返回 `RECONCILE_CLEAN`。

## 9. 本地演练注意事项

- **代理环境变量隔离**：本机若开启代理，运行本地服务、Docker、压测脚本与测试时必须去掉代理环境变量（`env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY`）；仅在访问 GitHub 时显式指定代理。
- **TUN 假 IP 已知假阳性**：宿主机后端全量 `pytest` 中，`test_tenant_isolation::test_two_tenant_full_resource_isolation_and_no_existence_oracle` 在本机假 IP DNS 环境下可能误报失败（CI 环境正常通过），不得为此修改或跳过测试。
- **压测会话准备**：本地压测对下游接口压测时可在**一次性压测库**中预建 `web_sessions` 行以避开单 IP `/api/v1/auth/exchange` 防爆破限流；该做法严禁用于非一次性环境，且 `/api/v1/auth/exchange` 限流拐点须单独报告。
