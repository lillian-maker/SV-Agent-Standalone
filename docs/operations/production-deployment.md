# 生产部署与验收

> 更新日期：2027-01-01（W5-FIX2 按 `06747958` 校准 `ROUTE_AUTH_POLICIES` 路由计数 `156` 与回滚默认 MCP 健康检查；§9–§13 保留 2026-11 历史实测原文）
>
> 状态：当前 `web` 镜像由 `apps/web/Dockerfile` 内置 `studio-build` 阶段构建，将卖家端 `apps/studio/dist` 挂于根路径 `/`（静态资源 `/_studio/`），旧调试台隔离于 `/ops/`（真实 IP 白名单），MCP 协议由独立源 `mcp-gateway`（端口 `8081`）承载；详见 §19 与 [上线运行手册](launch-runbook.md)。旧版 `<PUBLIC_DOMAIN>/` + `<PUBLIC_DOMAIN>/console/` 过渡形态及四阶段零停机根路径切流退役见 [legacy-pink-console-retirement.md](legacy-pink-console-retirement.md)；目标架构见 [production-architecture.md](production-architecture.md)。

## 1. 入口与控制台

正式形态是同一域名双工作区：

- `https://<PUBLIC_DOMAIN>/` 与 `/s1`~`/s5`、`/fast`、`/works`、`/library`（含 `Materials` / `Brand Kit` / `Influencers` 三标签）、`/toolbox`、`/settings` 保持粉红色 Root Innovation Video Creation Platform（Short Video Factory）；顶栏带 `SV-Agent` 一键切换至 `/console/video-projects`。
- `https://<PUBLIC_DOMAIN>/console/` 提供工作台与 `S1–S5 + FAST` 审计页面（同时支持 `/console/s1`~`/console/s5`、`/console/fast`，`/console/s6` 为 `/console/fast` 前端兼容别名），顶栏在 `VITE_SHOW_LEGACY_FACTORY_LINK=true` 时带“短视频工厂”一键切回 `/`。四阶段切流退役后根路径 `/` 将由本仓工作台承接（见 [legacy-pink-console-retirement.md](legacy-pink-console-retirement.md)）。
- 粉红色控制台的 `/api/media/sign` 签名 URL 已补齐 `&tenant=default&purpose=view|download`，`/api/health` 增加 30 秒内存缓存（缓存命中 < 20ms），`/api/upload` 已接入专用私有 COS 桶 `<COS_BUCKET>/<COS_PREFIX>/pink-uploads/...` 同步双写，`BRAND_PACKAGE_USE_PG=true` 已启用，且已通过人工验收的 `S1–S5 + FAST` 成片与封面海报已同步至粉红色 `My Works`。
- 两套工作台独立发布、独立回滚。

新工作台构建时使用 `VITE_BASE_PATH=/console/`、`VITE_API_BASE_URL=/console/api`，前端 `apiUrl()` 会自动归一化 `/console/api` 与 `/api/v1/...`，避免双 `/api` 前缀。共享反向代理将 `/console/api/` 转发到 `sv-agent-web:8080/api/`，将 `/console/` 转发到 `sv-agent-web:8080/`（Web 容器使用非特权 Nginx，监听 `8080` 且以非 root UID 运行）。

## 2. 访问边界与凭据管理（默认拒绝）

应用层已启用 **Desktop Bearer v1.2 默认拒绝护栏**（M2-3 / ADR 0013，升级自 M1-1 / ADR 0010 与 M2-2 / ADR 0012）：

- 除 `EXEMPT_ROUTES`（4 条：`GET/HEAD /health/live`、`/health/ready`）、`PUBLIC_OAUTH_METADATA_ROUTES`（4 条：`/.well-known/oauth-protected-resource` 与 `{subpath:path}`）、`WEB_PUBLIC_AUTH_ROUTES`（5 条：`GET/HEAD /api/v1/auth/login`、`GET/HEAD /api/v1/auth/callback`、`POST /api/v1/auth/exchange`）外，**全部业务接口（`ROUTE_AUTH_POLICIES` 已声明 156 条策略保护路由：65 `web_session` + 77 `desktop_bearer` + 14 `both`，另有自守卫路由：`MCP_SELF_GUARDED_ROUTES` 5 条、`METRICS_SELF_GUARDED_ROUTES` 2 条、`UPLOAD_SIGNATURE_SELF_GUARDED_ROUTES` 1 条）默认拒绝**；按 `DEC-M2-15`，**经网关的 Desktop Bearer 对外入口路径为 `/api/desktop/v1/*`**（后端 `DesktopPathAliasMiddleware` 在最外层精确改写为内部 `/api/v1/*` 并防穿越；边缘 Nginx 由 M2-4 配置仅在 `/api/desktop/`、`/mcp/v1`、`/mcp/v1/` 恢复 `Authorization`）。客户端通过 `Authorization: Bearer <jwt>` 携带经 Sage OIDC 签发的非对称 JWT（禁止通过 URL 或查询参数传递），并在账务/供给/治理请求中携带 `X-Billing-Account: <uuid>`；直连媒体/导出 Cookie URL 保持 `/api/v1/*`。
- **M1 静态 `X-Access-Token` 已默认关闭**（`REM_BREAK_GLASS_ACCESS_ENABLED=false`）；仅在明确需要兼容无 Sage OIDC 的形态 A 部署时显式开启（见 §2.2）。
- 验签仅允许 `RS256/384/512` 与 `ES256/384/512`（PyJWT + `SsrfGuard` JWKS 缓存），严格拒绝 `jku`/`x5u`/`jwk`/`x5c`、非 raw `r||s` ECDSA 签名及 `alg`/JWK 错配；每条路由按 `desktop.commerce.read`、`desktop.store`、`desktop.governance.write` 三档 scope 与租户角色（治理写要求 `owner`/`billing_admin`）强制校验。
- 浏览器直载资源（成片 `<video>`、评审包 ZIP、素材文件、动作参考、脚本导出）通过受保护的 `POST /api/v1/auth/resource-tickets` 换取短时效（默认 120s）**`v3`** 资源绑定 `HttpOnly; SameSite=Strict` Cookie：
  - 使用独立密钥 `REM_RESOURCE_TICKET_SECRET`（支持 `REM_RESOURCE_TICKET_SECRET_PREVIOUS` 零停机轮换），绑定 `(tenant_id, user_id, jti, path_digest)`，令牌吊销或账号删除时同步失效；
  - 旧 `v1` 与 `v2` 票据直接拒收（`401 RESOURCE_TICKET_INVALID`）。
- `REM_SETTINGS_WRITE_TOKEN` 在 break-glass 模式下仍为 fail-closed（空或空白一律 `403`），所有静态令牌比较均采用 `hmac.compare_digest`。
- `REM_ENVIRONMENT=production` 时关闭 `/docs`、`/redoc`、`/openapi.json`（返回 `404`），且缺失任一必需机密时服务与 compose 均拒绝启动：
  - 公共必填：`REM_DATABASE_URL`（不含开发默认密码）、`REM_CREDENTIAL_ENCRYPTION_KEY`、`REM_IDENTITY_HASH_KEY`（用于 `email_hash`/`phone_e164_hash`/`subject_hash`/`ip_hash`/`device_hash`/`ua_hash` HMAC-SHA256）、`REM_RESOURCE_TICKET_SECRET`、`REM_POSTGRES_PASSWORD`（启用 `local-db` profile 时）。
  - 默认 OIDC 模式必填：`REM_SAGE_DESKTOP_OIDC_ISSUER`、`REM_SAGE_DESKTOP_OIDC_JWKS_URI`（**必须为 `https://` 且主机名不得为 `dev-oidc`**）、`REM_SAGE_DESKTOP_OIDC_AUDIENCE`。
  - 仅在 `REM_BREAK_GLASS_ACCESS_ENABLED=true` 时改为必填：`REM_ACCESS_TOKEN`、`REM_ACCESS_TOKEN_TENANT_ID`（或 `REM_ACCESS_TOKEN_TENANT_MAP`）、`REM_SETTINGS_WRITE_TOKEN`。
- **绝对禁止**在生产 compose 中部署 `dev-oidc` 或暴露 `/dev/token`（由 `test_deployment_hygiene.py` 与启动自检双重阻断）。
- 运维死信重放命令必须显式指定 `--tenant-id`：`python -m app.worker.reconciler retry-dead-letter --job-id <uuid> --tenant-id <uuid> --confirm DEAD_LETTER_RETRY`（视频项目将 `--job-id` 换为 `--project-id`）。
- 外层网关/VPN 层仍应保持：
  - 服务器安全组只放行必要管理端口（限制来源）及 80/443，不直接暴露 8080/5432/6379/8000；
  - 优先叠加 VPN、IP allowlist 或反向代理 Basic Auth，并保留 `limit_req` 限流与 `sage_no_query` 日志格式；
  - 边缘网关遵循 `DEC-M2-15`：`server` 级默认剥离 `Authorization`，仅对 `/api/desktop/`、`/mcp/v1`、`/mcp/v1/` 恢复（并剥离 `Cookie`），`/api/v1/*` 边缘请求默认剥离 `Authorization`；所有安全头与 `Cache-Control` 均在 `server` 级定义，`location` 块禁写 `add_header`。
  - M2-4 边缘适配新增可选配置：`REM_MCP_API_KEY_MAP`、`REM_SAGEPACK_SIGNING_KEY_ID`、`REM_SAGEPACK_SIGNING_PRIVATE_KEY_FILE`、`REM_SAGEPACK_PUBLIC_KEY_RING_FILE`、`REM_OAUTH_PROTECTED_RESOURCE_ISSUER`（私钥仅通过外部只读挂载注入，严禁入仓）。
  - 监控创建/运行频率和付费用量。

### 2.1 生成与轮换凭据

生成新凭据（结果只写入私密 `.env` 或密钥管理服务，严禁提交 Git 或写入日志）：

```bash
# 生成 REM_CREDENTIAL_ENCRYPTION_KEY
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# 生成 REM_IDENTITY_HASH_KEY / REM_RESOURCE_TICKET_SECRET / REM_ACCESS_TOKEN / REM_SETTINGS_WRITE_TOKEN / REM_POSTGRES_PASSWORD（分别执行）
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

零停机四步轮换（适用于 `REM_RESOURCE_TICKET_SECRET`，以及 break-glass 下的 `REM_ACCESS_TOKEN` 与 `REM_SETTINGS_WRITE_TOKEN`）：

1. 生成新密钥填入主槽，把旧密钥移入 `*_PREVIOUS`（如 `REM_RESOURCE_TICKET_SECRET_PREVIOUS`），滚动重启 API/Worker。
2. 等待或下发新凭证（旧签发 `v3` 媒体票据最长存活 `REM_MEDIA_TICKET_TTL_SECONDS`，默认 120s）。
3. 确认旧密钥调用归零。
4. 清空 `*_PREVIOUS` 变量并再次滚动重启。

### 2.2 无 Sage OIDC 场景的形态 A 独立部署（Break-Glass 模式）

M2-3 默认关闭 M1 `X-Access-Token`。对于**尚未接入 Sage OIDC 的独立形态 A 部署**，必须显式启用 break-glass 模式：

```bash
REM_BREAK_GLASS_ACCESS_ENABLED=true
REM_ACCESS_TOKEN="<strong-random-token>"
REM_ACCESS_TOKEN_TENANT_ID="<explicit-tenant-uuid>"   # 或使用 JSON REM_ACCESS_TOKEN_TENANT_MAP
REM_SETTINGS_WRITE_TOKEN="<strong-random-write-token>"
REM_IDENTITY_HASH_KEY="<strong-random-hmac-key>"
REM_RESOURCE_TICKET_SECRET="<strong-random-ticket-secret>"
```

> **审计与安全后果（必读）**：
> - 启用 `REM_BREAK_GLASS_ACCESS_ENABLED=true` 后，每次使用 `X-Access-Token` 的请求都会跳过 OIDC scope/角色检查，并**向不可变表 `identity_audit_events` 写入一条 `auth.break_glass.used` 审计记录**（含 HMAC 哈希后的 IP/设备/UA，不含明文令牌）同时输出 warning 日志。
> - `REM_SETTINGS_WRITE_TOKEN` 仍然强制保护 `/api/v1/settings/providers/*` 写操作；缺失或错误一律 `403 SETTINGS_WRITE_FORBIDDEN`。
> - 长期部署仍需保留外层 VPN / IP allowlist / 反向代理限流，并在接入 Sage OIDC 后立即将 `REM_BREAK_GLASS_ACCESS_ENABLED` 改回 `false`、清理静态令牌。
> - `REM_SAGE_GOVERNANCE_WRITE_TRANSITION_ENABLED` 默认保持 `false`；仅在 Sage 签发端尚未下发 `desktop.governance.write` 的过渡期按需临时开启。

## 3. 前置条件

- 一台安装 Docker Engine 和 Compose v2 的服务器。
- `<PUBLIC_DOMAIN>` 的 DNS 指向服务器。
- TLS 证书和主机反向代理，例如 Caddy、Nginx 或现有网关。
- 托管 PostgreSQL 上已创建独立 `<SV_AGENT_DB>` 数据库和应用账号；若 `<DB_ADMIN_USER>` 账号没有 `CREATEDB`，需要 DBA 创建。
- 服务器 `.env`（权限 `0600`），至少包含：
  - `REM_DATABASE_URL`，指向独立生产数据库（不含开发默认密码）
  - `REM_POSTGRES_PASSWORD`（启用 `local-db` profile 或使用默认连接串模板时必填）
  - `REM_REDIS_PASSWORD`（必填，Redis `requirepass` 强随机密码）
  - `REM_METRICS_SCRAPE_TOKEN`（必填，内部 Prometheus 抓取 `/metrics` 专用随机令牌）
  - `REM_CREDENTIAL_ENCRYPTION_KEY`
  - `REM_IDENTITY_HASH_KEY`（HMAC-SHA256 隐私哈希密钥，必填）
  - `REM_RESOURCE_TICKET_SECRET`（`v3` 媒体票据独立签名密钥，必填；可选 `REM_RESOURCE_TICKET_SECRET_PREVIOUS`）
  - `REM_API_IMAGE`、`REM_WEB_IMAGE`、`REM_MCP_IMAGE`、`REM_IMAGE_TAG`（指向私有镜像仓库与不可变 `sha-<commit>` 标签）
  - 启用网页会话或 D13 票据时必填：`REM_WEB_SESSION_SECRET`、`REM_WEB_ALLOWED_ORIGINS`（以及 `REM_SAGE_WEB_OIDC_*` 或 `REM_WEB_TICKET_*`）
  - 默认 OIDC 模式：`REM_SAGE_DESKTOP_OIDC_ISSUER`、`REM_SAGE_DESKTOP_OIDC_JWKS_URI`（必须 `https://` 且非 `dev-oidc`）、`REM_SAGE_DESKTOP_OIDC_AUDIENCE`
  - 形态 A break-glass 模式（仅 `REM_BREAK_GLASS_ACCESS_ENABLED=true` 时）：`REM_ACCESS_TOKEN`、`REM_ACCESS_TOKEN_TENANT_ID`（或 `REM_ACCESS_TOKEN_TENANT_MAP`）、`REM_SETTINGS_WRITE_TOKEN`
  - `REM_LEGACY_TENANT_ID`（从 M1 升级执行回填时**必须显式设置**，严禁生产环境依赖回填脚本内部兼容默认值）
  - `REM_VIDEO_PROJECT_EXECUTION_LEASE_SECONDS`（默认 `900`，按 `DEC-M2-14` 透传至 API/Worker）
  - `REM_TRUSTED_PROXY_HOPS`（默认 `1`，每增加一层反向代理同步 `+1`）
  - provider key 和云端 `REM_TENCENT_*` 凭据
  - 历史 `/console/` 过渡构建参数：`VITE_BASE_PATH=/ops/`（当前 `apps/web/Dockerfile` 默认把 `apps/studio/dist` 挂 `/`、旧控制台挂 `/ops/`；仅历史过渡部署使用 `/console/`）
- 数据库和输出卷的备份位置。
- 一次受控付费运行窗口。

`.env` 不进入 Git。

## 4. 部署

生产 `infra/docker-compose.prod.yml` 为严格 **pull-only**（不含 `build:` 段）。

```bash
cp .env.example .env
# 填写服务器 .env（权限 0600），不要提交
docker compose -p sv-agent-prod --env-file .env \
  -f infra/docker-compose.prod.yml \
  -f infra/docker-compose.prod.edge.yml pull
docker compose -p sv-agent-prod --env-file .env \
  -f infra/docker-compose.prod.yml \
  -f infra/docker-compose.prod.edge.yml up -d --no-build
docker compose -p sv-agent-prod --env-file .env \
  -f infra/docker-compose.prod.yml \
  -f infra/docker-compose.prod.edge.yml ps
```

> 本地演练需要现场构建镜像时，叠加 `-f infra/docker-compose.prod.build.yml` 并使用 `up -d --build`。

生产 compose 仅把 `web` 绑定到 `127.0.0.1:${REM_WEB_BIND_PORT:-8080}`、`mcp-gateway` 绑定到 `127.0.0.1:${REM_MCP_BIND_PORT:-8081}`；PostgreSQL、Redis 和 API 不发布主机端口。`migrate` 服务在启动时执行 Alembic 到 `head`（当前 `0042_project_cancelled_status`）。使用外部数据库时不启用 `local-db` profile；本地演练可加 `--profile local-db` 和 `REM_POSTGRES_PASSWORD`。

主机反向代理需要加入 `/console/` 路由，确保 `sv-agent-web` 通过 `<EDGE_NETWORK>` 边缘网络暴露给 nginx（非特权端口 `8080`）：

```nginx
location = /console {
    return 301 /console/;
}
location /console/api/ {
    limit_req zone=api_limit burst=20 nodelay;
    client_max_body_size 250m;
    proxy_pass http://sv-agent-web:8080/api/;
    include /etc/nginx/proxy_params.conf;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;
}
location /console/ {
    client_max_body_size 250m;
    proxy_pass http://sv-agent-web:8080/;
    include /etc/nginx/proxy_params.conf;
    proxy_read_timeout 60s;
}
```

把上述片段加入主机 Nginx location 配置，先 `nginx -t`，再 `nginx -s reload`。主站 `location /` 保持不变。

## 5. 只读 smoke

凭证一律从环境变量读取，不要直接写在命令行参数里，避免进入 shell 历史；工具不会在输出、日志或异常信息中打印令牌明文。

- **默认 OIDC Bearer 模式**（推荐，按 `DEC-M2-15` 默认请求 `/api/desktop/v1/*`，可用 `--api-prefix` 覆盖）：设置 `REM_BEARER_TOKEN`（可通过 `--bearer-token-env <VAR>` 改名），并通过 `REM_BILLING_ACCOUNT_ID` 或 `--billing-account-env <VAR>` 传入目标账单账户：
  ```bash
  export REM_BEARER_TOKEN="<your-oidc-bearer-jwt>"
  export REM_BILLING_ACCOUNT_ID="<billing-account-uuid>"
  rtk uv run --project apps/api python tools/production_smoke.py \
    --base-url https://<PUBLIC_DOMAIN>/console
  ```
- **形态 A break-glass 模式**：仅当服务端已启用 `REM_BREAK_GLASS_ACCESS_ENABLED=true` 时使用 `REM_ACCESS_TOKEN`（可通过 `--access-token-env <VAR>` 改名）：
  ```bash
  export REM_ACCESS_TOKEN="<your-access-token>"
  rtk uv run --project apps/api python tools/production_smoke.py \
    --base-url https://<PUBLIC_DOMAIN>/console
  ```

未提供有效凭证且收到 `401` 时，工具会输出提示说明缺少 Bearer/访问令牌以及如何通过环境变量提供。

检查：

- `/health/ready`
- `/api/v1/video-scenes` 的六个场景
- provider 设置只返回脱敏 key
- `/billing` 返回产品汇总或 `403 BILLING_PERMISSION_REQUIRED`
- 视频项目列表可读

带已有项目时追加：

```bash
rtk uv run --project apps/api python tools/production_smoke.py \
  --base-url https://<PUBLIC_DOMAIN>/console \
  --project-id <project-id>
```

这会额外检查项目、预算、评审投影和回执脱敏。

## 6. 付费验收（按 D-77 四方角色执行）

只读 smoke 通过后，经 `release_signer`（发布签认方）书面批准预算上限后，由 `maker`（制作方）或 `sage_integrator`（Sage 接入方）在受信任私有环境中发起一次受控 S2 或 S5 运行（仅限测试租户；托管 CI 严禁调用真实付费 Provider，手册见 `docs/governance/acceptance/private-gate-runbook.md`）：

- 使用已确认商品图作为参考图；
- 记录项目 id 与被测 `subject_sha256`；
- 完成四道 Gate；
- 检查成片、字幕、质量事实和脱敏评审包；
- 确认 `/budget` 显示默认上限并计入用量；
- 确认回执不含 provider task id；
- 由与 `maker` / `sage_integrator` 互异的具名 `independent_verifier`（独立验收方）复核并填写 `docs/governance/acceptance/releases/<WAVE>/acceptance-ledger.json` 与 `signoff-roster.json`，最终由 `release_signer` 签认放行。

这是一次真实付费运行，必须单独批准。预算护栏默认每项目 4 张图、30 秒视频、2000 TTS 字符、6 次付费提交。校验命令与填写说明见 `docs/governance/acceptance/README.md`。

## 7. 备份与回滚

部署前备份远程数据库：

```bash
docker run --rm --env-file .env postgres:17 sh -c \
  'pg_dump "$(printf "%s" "$REM_DATABASE_URL" | sed "s#postgresql+asyncpg://#postgresql://#")"' \
  > backup.sql
```

本地 `local-db` 演练可改用：

```bash
docker compose -p sv-agent-prod --env-file .env \
  -f infra/docker-compose.prod.yml --profile local-db \
  exec -T postgres pg_dump -U reverse_engineer_mode reverse_engineer_mode > backup.sql
```

备份输出卷：

```bash
docker run --rm -v sv-agent-prod_outputs-data:/data -v "$PWD":/backup \
  alpine tar czf /backup/outputs-backup.tar.gz -C /data .
```

保留上一版镜像 tag 和本次 `.env`。回滚时恢复数据库和输出卷，再启动上一版镜像。

不要删除 `outputs-data` 或远程 `sv_agent` 数据库作为“清理”。

### 7.1 存量单租户升级到 M2-2（三步回填 SOP）

1. 完成数据库备份与输出卷备份。
2. 显式设置目标存量租户 UUID（生产环境必须显式指定）：
   ```bash
   export REM_LEGACY_TENANT_ID="<explicit-legacy-tenant-uuid>"
   ```
3. 执行 expand 迁移并做只读演练（dry-run 输出包含各表行数、NULL 数、内容摘要及 `tenant_id_source`，确认值为 `explicit_config` 而非 `fixed_fallback`）：
   ```bash
   uv run --project apps/api alembic -c apps/api/alembic.ini upgrade 0022_tenant_foundation_expand
   uv run --project apps/api python -m tools.ops.backfill_legacy_tenant --dry-run
   ```
4. 执行幂等回填并收敛约束（`0023` 与 CLI 复用同一核心函数；事务内对受保护根表启用/禁用触发器持有 `SHARE ROW EXCLUSIVE` 表锁，中途失败会回滚并保持触发器启用）：
   ```bash
   uv run --project apps/api python -m tools.ops.backfill_legacy_tenant --execute --tenant-id "$REM_LEGACY_TENANT_ID"
   uv run --project apps/api alembic -c apps/api/alembic.ini upgrade head
   ```
5. 核对回填报告前后行计数与非租户摘要一致，且 `tenants` 中存在 `$REM_LEGACY_TENANT_ID`，随后再把 `REM_ACCESS_TOKEN_TENANT_ID` 指向该租户并滚动重启服务。

## 8. 当前阻塞

- 账单对账按 2026-11-09 决策暂缓；不申请 `QcloudFinanceReadOnlyAccess`，不把 403 作为当前场景验收阻塞。
- S1 产品直出已跑生产技术验收，技术 verdict `pass`，无 warning，人工评审已记录 `pass`。S5/S4 技术 verdict 均为 `warn`，仅 `silence_ratio`，人工评审已记录 `pass`。S6 静音门已部署，技术 verdict 重算为 `pass`，人工评审已记录 `pass`。S3 动作迁移已跑，技术 verdict 为 `pass`，人工评审已记录 `pass`，客户接受 3.733 秒成片。
- 生产 web 上传修复已部署，`sv-agent-prod-web-1` 的 nginx 配置包含 `client_max_body_size 250m` 和 600 秒代理超时；原始 1.05 MB S4 素材的 413 限制已解除。
- 生产 SSH 已通过 `<SSH_PORT>` 端口和 `<SSH_KEY_FILE>` 恢复；S6、S3、web 已重新构建并部署。
- 历史公开访问风险已由 M1-1 默认拒绝护栏（`REM_ACCESS_TOKEN`）收口；外层 nginx 限流、VPN/IP allowlist 与 `REM_SETTINGS_WRITE_TOKEN` 必须保留。
- Provider 费用仍为 `estimated_cost=null`、`cost_basis=unpriced`；没有项目级成本归因。
S1-S6 六个场景均已完成技术门和人工验收；技术 warn、人工结论和 provider 行为仍分别保留。

## 9. 2026-11-08 生产验收记录

> **历史角色说明**：§9–§12 保留 2026-11-08/09 历史实测原文，其中的泛称 `operator` / `客户` 在后续新版本验收中一律按 `D-77` 拆分为具名的 `maker`、`sage_integrator`、`independent_verifier`、`release_signer` 四方角色（见 `docs/governance/acceptance/README.md`）。

- `https://<PUBLIC_DOMAIN>/` 旧站返回 200，`/console/` 返回 200，旧站未被替换。
- `sv-agent-prod` 的 API、worker、reconciler、Redis、web 五个服务运行；数据库使用腾讯云 PG 的独立 `sv_agent` 库，迁移到 `0019_video_project_assets`。
- 4 个 provider 凭据从本地加密库复制，沿用同一加密密钥，接口只返回掩码。
- 只读 production smoke 5/5：健康、六个场景、provider 脱敏、账单 403 CAM 指引、项目列表。
- 真实 S2 付费验收一次：6.033 秒、720×1280、h264+aac、3 条字幕、`audio_truncated=false`、质量事实可用；9 条回执不含 provider task id。
- 预算读数：1 张图、6.04 秒视频、65 个 TTS 字符、3 次付费提交，未耗尽。
- 人工评审：`operator` 于 2026-11-08 记录 `pass`，客户确认评审包全部通过；技术 verdict 也是 `pass`。
- 公开访问按决策执行；`/console/api/` 限流和 `REM_SETTINGS_WRITE_TOKEN` 已保留。匿名创建、上传和付费滥用风险仍存在。

## 10. 2026-11-08/09 S5/S4/S6 生产运行记录

- S5 品牌 VLOG：完成，6.033 秒、720×1280、h264+aac、2 条字幕，预算 1 图 / 6.04 秒视频 / 30 个 TTS 字符 / 3 次付费提交；技术 verdict `warn`，仅 `silence_ratio`；客户已记录人工 `pass`。
- S4 实拍素材生成：完成，10.033 秒、720×1280、h264+aac、4 条字幕，预算 0 图 / 0 秒生成视频 / 71 个 TTS 字符 / 1 次付费提交；技术 verdict `warn`，仅 `silence_ratio`；客户已记录人工 `pass`。原始 1.05 MB 实拍素材上传返回 413，本次使用 P1.7b S4 成片重编码到 307 KB 作为内部底片，因此不是新的实拍素材验收。
- S6 快速模式：完成，4.033 秒、720×1280、h264、无音轨，预算 0 图 / 4.04 秒视频 / 0 个 TTS 字符 / 1 次付费提交。客户已选择“快速模式允许静音”。review 代码已按场景跳过 `audio_present`、`subtitles`、`peak_level`、`silence_ratio`，并增加 `fast_mode_silent` 检查；部署后技术 verdict 重算为 `pass`，客户已记录人工 `pass`。
- 三次运行均无 provider task id 泄漏；S5、S4、S6 的评审包均已记录人工 `pass`。

## 11. 2026-11-09 S3 动作迁移运行记录

- 素材：Momcozy 官方 M5 产品页的 single-creator source 和 day-in-the-life motion reference；两条素材均已上传 COS，motion reference 通过签名 URL 交给 provider。
- 前两次尝试未通过：第一次 TTS 音频 21.02 秒，超过 10 秒目标；第二次动作片段实际 3.733 秒，10 秒目标导致 `duration` 和 `audio_not_truncated` 失败。
- 最终运行：目标时长改为 4 秒，使用 40 字符短配音；成片 3.733 秒、720×1280、h264+aac、2 条字幕、`audio_truncated=false`，静音 0.663 秒。
- 技术 verdict `pass`，无 warning；预算 0 图 / 3.73 秒视频 / 40 个 TTS 字符 / 2 次付费提交；6 条回执不含 provider task id。
- 客户已记录人工 `pass`，并接受 3.733 秒成片；技术 pass 不等于内容、权利或发布验收。

## 12. 2026-11-09 S1 产品直出运行记录

- 最终运行：4.467 秒、720×1280、h264+aac、1 条字幕、`audio_truncated=false`，静音 0 秒。
- 技术 verdict `pass`，无 warning；预算 2 图 / 4.46 秒视频 / 46 个 TTS 字符 / 4 次付费提交；12 条回执不含 provider task id。
- 第一次运行因 4.467 秒对 4.0 秒目标超出 0.3 秒容差失败；最终把目标改为 4.5 秒后通过。
- 客户已记录人工 `pass`；技术 pass 不等于内容、权利或发布验收。

## 13. 2026-11-09 粉红控制台逐页验收与双工作台收口

- 全部补丁的服务器快照归档索引在 `outputs/pink-console-server-patches/2026-11-09/`（历史快照，M3-7 解除跟踪迁至私有冷备，见 [media-archive-upload-runbook.md](media-archive-upload-runbook.md)）；`<LEGACY_WEB_ROOT>` 不是 git 检出，服务器侧保留 `.bak-<UTC时间戳>` 原版备份。
- 修复清单：`/api/media/sign` 补齐 `tenant`/`purpose` 参数；`/health` 30 秒缓存（冷 2463ms → 命中 18.5ms）；限流豁免只读路由；portfolio/assets 体积下限 1MiB→64KiB（SV-Agent S1-S6 成片进入 My Works）；`/api/upload` 接入专用 COS 双写 `<LEGACY_COS_PREFIX>/pink-uploads/`（返回 `cos_synced`，失败写 uvicorn warning 日志）；`BRAND_PACKAGE_USE_PG=true` 启用达人库 PostgreSQL 持久化；顶栏新增 `SV-Agent` 一键切换入口。
- 前端已从 `<LEGACY_WEB_ROOT>/web` 源码重建（42 chunks）并切换到 `docker-compose.prod.yml` 管理（与 `deploy.sh` 一致）；SV-Agent 入口由源码产物提供，不再是容器内补丁。
- 验收：Playwright 13 页（`/`、`/s1`~`/s5` expert、`/fast`、`/works`、`/library` 三标签、`/toolbox`、`/settings`）全部无 X-API-Key 弹窗、无 offline 横幅、缩略图正常、SV-Agent 入口可见；`/console/` smoke 9/9；签名四参数、上传 `cos_synced=true`、health 缓存命中复测通过。home 页唯一 401 是 `/api/admin/auth/session` 会话探测的设计行为。

## 14. 2026-11-09 双库定时备份与 COS 对账

> 注：本节记录 2026-11-09 历史服务器脚本路径 `<OPS_SCRIPTS_DIR>/*.py`；M3-5 已新增仓内替代实现 `infra/ops/backup_databases_to_cos.py`、`infra/ops/reconcile_storage.py` 与 `infra/ops/drill_backup_restore.sh`（见 §17）。

- `<OPS_SCRIPTS_DIR>/backup_databases_to_cos.py`（root cron 每日 04:30）备份 `sv_agent`（腾讯云 PG 18.6，postgres:18 客户端）与 pink 库 `ai_video`（`ai_video_pg` 容器内 pg_dump）为 `-Fc` gzip，上传 `<LEGACY_COS_PREFIX>/backups/{sv-agent,pink}/YYYYMMDD/`，30 天按目录日期清理。
- 脚本 COS 签名已覆盖 query 参数（RFC3986 编码、仅 `-_.~` 安全字符、参数行参与 FormatString 并列入 `q-url-param-list`）；list 失败显式报错（fail loud）。
- 已实跑并验证：两库 `pg_restore --list` 通过（sv_agent 227 TOC、ai_video 107 TOC）。
- `<OPS_SCRIPTS_DIR>/reconcile_pink_uploads.py`（root cron 每日 04:45 dry-run，`--apply` 手动回传）对账本地 `uploads/` 与 COS `pink-uploads/`；已 `--apply` 补齐 3 个历史缺失文件，当前 `RECONCILE_CLEAN`。
- 生命周期规则已生效（2026-11-09 客户在主账号补授权后）：`pink-uploads-ia-90d` — 前缀 `<LEGACY_COS_PREFIX>/pink-uploads/`，90 天转 STANDARD_IA；与既有 4 条规则合并后回读验证通过。注意桶级 lifecycle 读写需要 `Content-MD5` 头，备份脚本的 `cos_request` 已支持 `extra_headers` 并保留该能力。

## 15. M2-5 去代号化、COS 前缀切换与 JIT 短效签名 SOP

- **对象存储默认前缀变更**：新写入统一使用中性前缀 `REM_COS_PREFIX=product-video-workbench/media`。
- **存量部署只读兼容（零搬迁、零删除）**：从历史版本升级的存量环境**必须**显式配置：
  ```bash
  REM_COS_LEGACY_READ_PREFIXES=sv-agent/prod/media
  ```
  主前缀读取返回 `404` 时，服务端仅在已通过租户鉴权与数据库属主校验后，按顺序从旧前缀只读回源，不搬迁、不删除任何已有对象。
- **动作参考短效签名（`DEC-M2-02` / `ACC-001`）**：`REM_COS_MOTION_REFERENCE_PRESIGN_TTL_SECONDS` 默认值与上限均已收紧为 `900` 秒（不再签发 24h 长效 URL 存入项目 `brief`）；动作参考改为保存对象键并在执行期 JIT 签发。
- **Provider User-Agent**：`REM_PROVIDER_USER_AGENT` 默认值改为 `product-video-workbench/0.1.0`，可通过环境变量覆盖。
- **数据库迁移**：新增 `0027_motion_reference_presets`（零种子数据，空表起步）；升级后如需给特定租户配置 `storage_scope='raw'` 历史共享预设，仅允许运维通过数据库或管理脚本写入，API 严禁创建 `raw` 作用域预设。

## 16. M2-6 执行范围、规范化版本与三权互斥上线顺序

迁移 `0028_scope_canonical_signoff` **不包含**历史数据回填逻辑，上线时必须严格按以下顺序执行：

1. **备份数据库**（参考第 7 节）并确认当前 Alembic head 为唯一 `0028_scope_canonical_signoff`：
   ```bash
   uv run --project apps/api alembic -c apps/api/alembic.ini heads
   ```
2. **执行结构迁移 `0028`**（新增 `governance_signoff_records`、`scope_backfill_audit_runs`、`canonical_version`、`operating_scope`、`supersedes_run_id`、`created_by_user_id` 及 `failed` 终态触发器；元数据 DDL，不改写存量行摘要）：
   ```bash
   uv run --project apps/api alembic -c apps/api/alembic.ini upgrade 0028_scope_canonical_signoff
   ```
3. **只读演练历史范围回填**（不写入数据库、不写审计行，核对 `mapped_count` 与 `needs_manual_count`）：
   ```bash
   uv run --project apps/api python -m tools.ops.backfill_task_operating_scope --dry-run
   ```
4. **执行幂等范围回填并核查审计记录**（事务内临时禁用/恢复 `trg_sv_task_revisions_immutable`，仅更新新增的三个范围列，不改动原标量列与 `brief_digest`；每次 `--execute` 都会向不可变表 `scope_backfill_audit_runs` 追加一条审计记录，包含 `executed_at`、`processed_count`、`mapped_count`、`needs_manual_count`、`skipped_count`）：
   ```bash
   uv run --project apps/api python -m tools.ops.backfill_task_operating_scope --execute
   ```
   核对 `SELECT id, executed_at, processed_count, mapped_count, needs_manual_count, skipped_count FROM scope_backfill_audit_runs ORDER BY executed_at DESC LIMIT 5;`。
5. **切换新版本 API / Worker 流量**。

### 运行影响说明

- 被标记为 `needs_manual_scope` 的历史任务（如 `platform='other'`、`market` 为 `UK`/`EU`/`GLOBAL` 无法唯一映射或日期跨度超过 732 天）**仅阻断发起新执行（如重试创建新 Run）**，不会中断任何**已在运行中的 Run**，也不影响历史记录与回放查看。
- 存量 `sv_command_receipts`（`canonical_version='legacy_strip_v1'`）在相同命令重放时继续按该行存储版本校验摘要，不会因新写入采用 `strict_v2` 而误判为幂等冲突。
- `failed` 状态的 `sv_runs` 行受 PostgreSQL 触发器 `rem_guard_sv_run_head` 保护，严禁更新任何列（含 `updated_at`）；恢复执行只能通过 `create_retry_run` 创建至多一条新的 `draft` Run（由 `uq_sv_runs_supersedes_run_id` 与咨询锁保证并发唯一）。

## 17. M3-5 生产运维、可观测与急停操作手册

> 以下脚本（`infra/ops/`）均为 M3-5 **新写实现（非从生产服务器迁入）**，遵守 `DEC-M3-04` 与 `DEC-M3-07`。所有真实环境操作必须由运维/负责人手工执行。

### 17.1 首次启用新增必填环境变量与机密

1. 在私有 `.env`（权限 `0600`）中补齐以下新增必填项：
   - `REM_REDIS_PASSWORD`：Redis `requirepass` 强随机密码（缺失时 `docker compose config` 直接失败）。
   - `REM_METRICS_SCRAPE_TOKEN`：内部 Prometheus 抓取 `/metrics` 专用随机令牌（公网 Nginx 强制返回 `404`）。
   - `REM_API_IMAGE` / `REM_WEB_IMAGE` / `REM_IMAGE_TAG`：指向目标镜像仓库及不可变 `sha-<commit>` 标签。
2. 生产 `infra/docker-compose.prod.yml` 已改为严格 pull-only（无 `build:` 段）。本地演练/构建请叠加 `infra/docker-compose.prod.build.yml`：
   ```bash
   docker compose -f infra/docker-compose.prod.yml -f infra/docker-compose.prod.build.yml build
   ```
3. 发布工作流 `.github/workflows/release-images.yml` 所需的仓库配置名称与用途（只列名称，不写入真实值）：
   - Variable `CONTAINER_REGISTRY`：镜像仓库域名（如私有 TCR 或 GHCR）。
   - Variable `CONTAINER_NAMESPACE`：镜像命名空间路径。
   - Secret `CONTAINER_REGISTRY_USERNAME`：具备推送权限的机器人账号名。
   - Secret `CONTAINER_REGISTRY_PASSWORD`：对应推送凭证或访问令牌。

### 17.2 基础镜像 SHA-256 摘要升级步骤

`apps/api/Dockerfile` 与 `apps/web/Dockerfile` 的全部 5 个基础镜像均已按多架构 SHA-256 digest 固定。升级步骤：
1. 使用 `docker buildx imagetools inspect <image>:<tag>` 或 registry HEAD 请求获取新多架构 manifest digest。
2. 更新对应 Dockerfile 中的 `@sha256:<64-hex>`。
3. 连续构建两次并比对基础层 digest 一致，且通过 `unit/media`、前端构建、`nginx -t` 及 E2E 门禁。

### 17.3 全局付费急停、镜像回滚与每项回退办法

- **急停开关 `REM_PAID_CALLS_ENABLED`**：与项目硬顶（M1-3）和商业扣费锁 `REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED`（M3-1）物理独立。
  - 秒级拦停：`docker compose -p sv-agent-prod -f infra/docker-compose.prod.yml exec api python -m app.application.paid_calls_guard disable`
  - 秒级恢复：`... paid_calls_guard enable`（或 `clear` 回退至环境变量基线）。
- **一键镜像回滚**（数据库只前进，不做 `alembic downgrade`；`/health/ready` 的 `alembic_head` 探针允许 DB 版本等于或新于旧镜像代码 head）：
  ```bash
  ./infra/ops/rollback_release.sh --to-tag sha-<上一提交哈希> --env-file .env
  ```
  当 compose 编排包含 `mcp-gateway` 且未传 `--mcp-health-url` 时，脚本默认读取 `--env-file` 中的 `REM_MCP_BIND_PORT`（缺失或为空时回退 `8081`）并校验 `http://127.0.0.1:${REM_MCP_BIND_PORT:-8081}/health/live`；显式传入 `--mcp-health-url` 时以参数为准。
- **单项配置回退**：
  - 容器 `healthcheck` 只检查 `/health/live`，不会因数据库或 COS 短暂抖动重启容器。
  - `REM_HEALTH_READY_REQUIRE_WORKER=false` 可临时关闭 Worker 探针（仅应急排障用）。
  - `REM_LOG_FORMAT=text` 可在紧急情况下回退纯文本日志（默认 `json` stdout）。

### 17.4 真实环境备份恢复演练与 RPO / RTO 人工验证步骤

- 目标：**RPO ≤ 5 分钟**（托管库 PITR）/ **≤ 24 小时**（每日 `04:30` 逻辑备份）；**RTO ≤ 60 分钟**。
- 新写仓内脚本：`infra/ops/backup_databases_to_cos.py`、`infra/ops/reconcile_storage.py`、`infra/ops/drill_backup_restore.sh`。
- 真实环境人工验证步骤（不得对生产库直接 drop）：
  1. 在隔离的预发/临时实例上执行逻辑备份或 PITR 恢复，目标为新库。
  2. 执行 `pg_restore --list` 与 `pg_restore` 导入临时库，核对 `tenants`、`video_projects`、`alembic_version` 等关键表行计数及摘要。
  3. 对抽样媒体对象执行 `reconcile_storage.py`（默认 `--dry-run`），确认 `RECONCILE_CLEAN`。
  4. 记录恢复总耗时（实际 RTO）与最新备份时间戳差值（实际 RPO），填入值班复盘或季度演练台账。

### 17.5 可观测与值班 Runbook

- 随仓 Prometheus 告警规则与测试：`infra/observability/alerts.yml`、`infra/observability/alerts_test.yml`、`infra/observability/prometheus.example.yml`、`infra/observability/alertmanager.example.yml`。
- 一页式 SLO 与值班应急模板：[SLO 与值班应急 Runbook](slo-oncall-runbook.md)。

## 18. M3-4 数据层升级、并发建索引与 `CF-04` 预检检查单

### 18.1 上线前必跑：`CF-04` 两条只读预检 SQL

> **重要**：上线前必须在目标库运行以下两条只读预检 SQL。**任一条返回非 0 行时立即停止上线并找协调人裁决**；严禁在迁移中静默修改历史数据。

```sql
-- CF-04 Read-Only Precheck #1: scan video_projects.steps->output->fact_gate->claims[]
-- for missing/null/invalid required fields of FactGateClaimOutput
SELECT
    vp.id AS project_id,
    vp.tenant_id,
    step_elem->>'key' AS step_key,
    claim_idx - 1 AS claim_index,
    claim_elem
FROM video_projects vp
CROSS JOIN LATERAL jsonb_array_elements(vp.steps) AS step_elem
CROSS JOIN LATERAL jsonb_array_elements(
    CASE
        WHEN jsonb_typeof(step_elem->'output'->'fact_gate'->'claims') = 'array'
        THEN step_elem->'output'->'fact_gate'->'claims'
        ELSE '[]'::jsonb
    END
) WITH ORDINALITY AS c(claim_elem, claim_idx)
WHERE
    jsonb_typeof(claim_elem) <> 'object'
    OR NULLIF(claim_elem->>'stage', '') IS NULL
    OR claim_elem->>'stage' NOT IN ('script', 'storyboard', 'tts', 'subtitle')
    OR claim_elem->>'step_key' IS NULL
    OR claim_elem->>'location' IS NULL
    OR claim_elem->>'claim_text' IS NULL
    OR claim_elem->>'fact_id' IS NULL
    OR claim_elem->>'fact_snapshot_id' IS NULL
    OR claim_elem->>'fact_claim_type' IS NULL
    OR claim_elem->>'fact_status' IS NULL;

-- CF-04 Read-Only Precheck #2: scan human_review events for null required fields
SELECT
    e.sequence,
    e.project_id,
    e.payload
FROM video_project_events e
WHERE e.event_type = 'video.project.human_review_recorded'
  AND (
      NULLIF(e.payload->>'reviewer', '') IS NULL
      OR NULLIF(e.payload->>'decision', '') IS NULL
      OR NULLIF(e.payload->>'technical_verdict', '') IS NULL
  );
```

### 18.2 并发建索引（`0032` `CREATE INDEX CONCURRENTLY`）运维步骤

- 迁移 `0032_data_align_mcp_idempotency`（注：Alembic `version_num` 为 `VARCHAR(32)`，故采用 31 字符 revision ID）在 Alembic `op.get_context().autocommit_block()` 内执行 `CREATE INDEX CONCURRENTLY IF NOT EXISTS`，可直接通过 `docker compose` / `alembic upgrade head` 自动迁移路径运行，避免大表建索引持 `SHARE` 锁阻塞线上写流量。
- 升级前建议设置会话级 `lock_timeout`（如 `5s`），并确认无长时间未提交事务阻塞 `CONCURRENTLY` 等待阶段。
- 升级完成后执行只读校验，确保无 `INVALID` 残留索引：
  ```sql
  SELECT relname, indexrelid::regclass, indisvalid
  FROM pg_index
  JOIN pg_class ON pg_class.oid = pg_index.indrelid
  WHERE NOT indisvalid;
  ```
- 若有中断导致 `indisvalid = false`，执行 `DROP INDEX CONCURRENTLY <index_name>;` 后重新执行对应 `CREATE INDEX CONCURRENTLY IF NOT EXISTS` 语句。

### 18.3 诊断包导出、`CF-06` 切换与 24 小时泄漏浸泡

- **本地脱敏诊断包（`D-83`）**：`POST /api/desktop/v1/diagnostics/bundle` 仅面向工作区治理角色（`owner` / `billing_admin`），零外发、严格白名单投影，仅由用户在设置页主动点击触发下载 ZIP。
- **`CF-06` Redis 键前缀切换**：`embed_claims.py` 键前缀由 `pvw:embed-claim:` / `pvw:embed-claim-consumed:` 统一改为 `rem:embed-claim:` / `rem:embed-claim-consumed:`。已签发未消费的一次性票据最长有效期为 300 秒，切换瞬间正在嵌入打开中的旧票据会在过期后自然失效，可直接切换。
- **24 小时资源泄漏浸泡验证（人工项）**：详见 [资源泄漏检测说明](leak-detection.md)。

### 18.4 网页端 SSE 实时进度流反代不缓冲配置

`GET /api/v1/video-projects/{project_id}/events/stream` 为长连接 `text/event-stream`，反向代理必须关闭响应缓冲并放宽读超时，确保心跳与事件实时下发。**严禁**在该 `location` 内写 `add_header`（Nginx 会因此丢弃全部 `server` 级 CSP/HSTS 等安全头）；`X-Accel-Buffering: no` 与 `Cache-Control: no-cache, no-transform` 已由 FastAPI 后端响应头直接提供：

```nginx
location ~ ^/api/v1/video-projects/[^/]+/events/stream$ {
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 360s;
    proxy_send_timeout 360s;
    chunked_transfer_encoding on;
}
```

- 后端响应已内置 `Cache-Control: no-cache, no-transform`、`X-Accel-Buffering: no` 与 `Connection: keep-alive`；反代不得覆盖缓存指令，也不得对该路径启用 gzip/brotli 压缩缓冲。
- 单条 SSE 流在服务端达到 `REM_STUDIO_SSE_MAX_LIFETIME_SECONDS`（默认 300s）或心跳检测到会话失效/租户切换时主动关闭，客户端携 `Last-Event-ID` 自动重连续传。

### 18.5 过期直传与被拒文件清理（W1-FIX）

- 被 `POST /api/v1/uploads/{upload_id}/complete` 判定为 `rejected` 或 `expired` 的直传对象会在事务刷新状态后立即从本地目录（及启用的远端对象存储）删除，同时清理同目录下残留的 `.tmp-*` 文件。
- 过期未完成（`status IN ('initiated', 'uploaded')` 且 `expires_at <= now()`）的直传记录由 `app.worker.reconciler` 的周期扫描 `run_once()` 自动调用 `reconcile_expired_direct_uploads` 标记为 `expired` 并删除对应对象；严禁触碰 `status = 'verified'` 的记录与对象。
- 运维手动触发单批清理命令：

  ```bash
  python -m app.worker.reconciler cleanup-expired-uploads --batch-size 100
  ```

---

## 19. 双源部署拓扑、上传上限与 `/ops/` 隔离（B5 / ADR 0019）

上线前请逐项核对 [上线前人工事项清单](pre-launch-manual-checklist.md)。

### 19.1 双源分工与端口

| 源 | 容器 / 配置 | 监听端口 | 允许路径 | 拒绝 / 边界 |
| :--- | :--- | :--- | :--- | :--- |
| 网页源 | `web`（`apps/web/nginx.conf`） | `8080` | `/`（`apps/studio/dist`，`VITE_USE_MOCKS=false`）、`/_studio/`（带哈希静态资源长缓存，缺失 `404`）、`/ops/`（旧调试台，真实 IP 白名单）、`/embed/{review,timeline-diff,media-upload,assets}`（相对 `302` 至 `/ops/embed/*`）、`/api/`（剥 `Authorization`、保 Cookie）、`/api/desktop/`（保 `Authorization`、剥 Cookie）、SSE（无缓冲） | 全部 `/mcp/*` 返回 `404`；非白名单 `/embed/*` 返回 `404` |
| MCP 独立源 | `mcp-gateway`（`infra/nginx-mcp.conf`） | `8081` | `= /mcp/v1`、`^~ /mcp/v1/`（保 `Authorization`、剥 Cookie）、`/.well-known/oauth-protected-resource*`、`/health/live` | 任意带 `Origin` 请求（含 `OPTIONS`）默认 `403` 且无 `Access-Control-Allow-*`；`/api/*`、`/ops/`、静态资源返回 `404` |

`infra/reverse-proxy.example.conf` 提供包含两个独立 `server` 块的边缘反向代理参考配置。

### 19.2 请求体上限（`16m` / `250m`）

- `server` 级默认保持 `client_max_body_size 16m;`，避免对所有 API 开放大请求体。
- **仅** `location ~ ^/api/v1/uploads/[^/]+/content$` 设置 `client_max_body_size 250m;`、`proxy_request_buffering off;` 并配足读写超时，以支持图片 20 MiB 与视频 200 MiB 直传。

### 19.3 `/ops/` 真实客户端 IP 白名单与多跳代理（`REM_TRUSTED_PROXY_HOPS`）

- 旧调试台挂于 `/ops/`，`apps/web/25-ops-acl.sh` 根据 `REM_WEB_TRUSTED_PROXY_CIDRS` 与 `REM_WEB_OPS_ALLOWED_CIDRS` 生成 `ops-realip.inc` 与 `ops-allow.inc`：
  - 启用 `real_ip_header X-Forwarded-For;` 与 `real_ip_recursive on;`，仅信任 `REM_WEB_TRUSTED_PROXY_CIDRS` 中列出的边缘代理；
  - 若未配置 `REM_WEB_TRUSTED_PROXY_CIDRS`，不信任任何 `X-Forwarded-For`；`REM_WEB_OPS_ALLOWED_CIDRS` 默认仅允许回环 `127.0.0.1/32` 与 `::1/128`，其余一律 `deny all;`（失败即关闭）。
- **每增加一层反向代理必须将 `REM_TRUSTED_PROXY_HOPS` 加 `1`**（默认 `1`）。B1 的限流与审计从 `X-Forwarded-For` 右侧按可信跳数取真实客户端 IP，漏加会导致限流误伤或客户端 IP 伪造风险。

### 19.4 新前端镜像打包与验证

`apps/web/Dockerfile` 已内置 `studio-build` 阶段，使用 `apps/studio/package-lock.json` 与 `VITE_USE_MOCKS=false` 构建 `apps/studio/dist` 并复制至 `/usr/share/nginx/html/`（不再打入占位页）。`apps/studio` 静态资源目录设为 `/_studio/`，避免与 `/assets` 资产库路由撞名；根路由 `location /` 使用 `try_files $uri /index.html;`（不含 `$uri/`），`location ^~ /_studio/` 缺失文件返回 `404`；`server` 级 `map $uri $sage_cache_control` 为 `/_studio/*` 与 `/ops/assets/*` 设置 `public, max-age=31536000, immutable`，为 `/index.html` 与 `/ops/index.html` 设置 `no-store, no-cache, must-revalidate`。`/ops/` 下旧调试台继续独立运行直至退役。

构建后可执行仓内断言脚本核验：

```bash
docker build -f apps/web/Dockerfile -t sv-agent-web:local .
apps/web/scripts/verify-web-image.sh sv-agent-web:local 27180
```

---

## 20. 公平调度队列与租户配额（B8 / ADR 0028）

- **Worker 多队列消费**：`infra/docker-compose.prod.yml` 的 `worker` 服务启动命令同时消费 `-Q video_interactive,celery,video_batch`（优先级从左到右）：
  - `video_interactive`：单项目/交互式镜头与多尺寸任务（优先响应）；
  - `celery`：默认队列（保留既有 Job 与滚动部署期间旧任务，**不丢任务**）；
  - `video_batch`：批量多版本变体任务（单租户默认批在途软上限 `REM_SCHEDULER_MAX_BATCH_IN_FLIGHT_PER_TENANT=1`）。
- **公平让位免死信**：视频项目 Outbox 启用 `claim_due_fair`（Job Outbox 不受影响）。因公平让位推迟、尚未实际尝试投递（`delivery_attempt_count = 0` 且 `deferred_by_fairness_at IS NOT NULL`）的条目不触发 `OUTBOX_MAX_DELIVERY_AGE` 死信。
- **配额配置项**：`REM_QUOTA_TIMEZONE`（默认 `Asia/Shanghai`）及 `REM_QUOTA_DEFAULT_*` 均通过环境变量提供默认值，按租户覆盖保存在只追加表 `tenant_quota_policies`（含 `tenant_quota_audit_events` 审计）。
