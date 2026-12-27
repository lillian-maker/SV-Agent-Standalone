# ADR 0018：网页端服务端会话登录与 CSRF 防护（AD-1）

- 状态：`Accepted`（B1 已实施，2026-12-27；协调人批复 Q1–Q5 方案 A 及 6 条收紧要求）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B1（实施）
- 关联决策：[ADR 0010](0010-default-deny-access-guard-and-resource-tickets.md)、[ADR 0012](0012-multi-tenant-data-foundation.md)、[ADR 0013](0013-desktop-bearer-identity-and-revocation.md)、[ADR 0019](0019-dual-surface-routing-and-mcp-origin-isolation.md)

## 背景

当前仓内 `/api/v1/auth/*` 仅提供桌面端 Bearer OIDC 的 5 个路由（`me`、`accounts`、`sessions/revoke`、`account/delete`、`resource-tickets`），没有浏览器登录、回调、登出或防跨站能力。现有调试台（`apps/web`）要求用户在 401 时手工粘贴令牌并保存在内存中，无法面向普通跨境卖家上线。直接将 OIDC 访问令牌存入 `localStorage` 或 `sessionStorage` 会在任意 XSS 场景下导致长时凭据外泄。

## 决定

1. **主登录流程（OIDC 授权码 + PKCE）**：新增 `GET /api/v1/auth/login` 与 `GET /api/v1/auth/callback`。默认机密客户端（Authorization Code + PKCE `S256` + `client_secret` / `client_secret_basic`），并预留显式开关 `REM_SAGE_WEB_OIDC_PUBLIC_CLIENT=false` 兼容无密钥公开客户端。发行方、客户端 ID、受众与回调地址全部独立配置化（`REM_SAGE_WEB_OIDC_*`，不复用 `sage_desktop_oidc_*`），默认关闭且安全。回调严格校验 `state`、`nonce`、ID 令牌签名、发行方、受众、有效期并复用现有首次登录自动开通（`application/identity.py`）；`return_to` 仅允许同源相对路径，阻断开放重定向。ID 令牌与访问令牌校验完毕即丢弃，不落库、不进日志。
2. **PostgreSQL 服务端会话**：新增 `web_sessions` 与 `web_launch_ticket_redemptions` 两张治理表（迁移 `0033_web_sessions_and_tickets`，29 字符 ≤ 32），仅保存随机会话标识的 HMAC-SHA256 哈希、用户 ID、当前 `tenant_id`、CSRF 派生盐、空闲过期时间（默认 **8h / 28800s**，滑动封顶至绝对超时）、绝对过期时间（默认 **24h / 86400s**，固定）、并发上限（默认 **5 个**活跃会话，超限淘汰最旧）与撤销标记。登录成功与切换租户时强制轮换会话标识，防会话固定攻击。
3. **浏览器 Cookie 边界**：使用 `__Host-sv_session` 与预登录事务 `__Host-sv_oidc_tx` Cookie，强制 `HttpOnly`、`Secure`、`SameSite=Lax`、`Path=/`（不设 `Domain`）。非 HTTPS 请求访问 `login`/`callback`/`exchange` 直接拒绝 `400 HTTPS_REQUIRED`（沿用 `auth.py` 既有 HTTPS 判定，绝不降级 Cookie 属性）；本地开发见 [web-auth-local-https.md](../development/web-auth-local-https.md)。浏览器代码不接触任何令牌，不得向 `localStorage`、`sessionStorage`、`IndexedDB` 或 URL 写入会话凭据。
4. **CSRF 与跨站防护**：所有通过网页会话发起的写操作（`POST`/`PUT`/`PATCH`/`DELETE`，含登出）同时校验：① `Origin` 精确匹配 `REM_WEB_ALLOWED_ORIGINS`（缺失时 `Sec-Fetch-Site` 必须为 `same-origin`）；生产开启网页登录或票据交换时 `REM_WEB_ALLOWED_ORIGINS` **必须显式配置为 `https://` 源，启动校验拒绝留空回落到请求源**；② 绑定当前会话的服务端同步防伪令牌 `X-CSRF-Token`（通过 `GET /api/v1/auth/csrf` 获取，库内不存明文令牌）。
5. **当前租户来源**：网页会话下租户取自会话记录中的 `current_tenant_id`，忽略客户端 `X-Billing-Account` 请求头；通过 `POST /api/v1/auth/tenants/switch` 显式校验成员关系后切换并轮换会话标识，保持 `account_context.py`“不回落默认租户”的不变量。
6. **一次性票据换会话适配器（默认关闭）**：兼容 VOC 工作台 `D13_Sage登录对接.md` 的 HMAC-SHA256 一次性票据格式（有效期 ≤ 120 秒、必填 `iss`/`aud`/`sub`/`acct`/`role`/`jti`、原子一次性落库防重放），**默认关闭**（未开启返回 `503 TICKET_AUTH_DISABLED`）；视频工作台 `aud` 必须独立配置，禁止复用 `customer-voice-workbench`。按 `acct` 查找租户时**已有就复用，不重复建**；用户在该租户已有成员关系时**以本地角色为准，票据不得提升权限，角色差异记审计事件**；跨账号冲突返回 `403 ACCOUNT_FORBIDDEN`，`guest` 角色返回 `403 TICKET_ROLE_FORBIDDEN`；换票后同样下发服务端 `__Host-sv_session` Cookie。
7. **登出与撤销**：`POST /api/v1/auth/logout`（需通过 CSRF 校验，支持可选请求体 `{"all_devices": true}` 退出所有设备）幂等撤销本地会话并清除 Cookie；可选返回登录服务登出地址 `redirect_url`。
8. **媒体下载票据衔接**：网页会话可直接用 `__Host-sv_session` 同源读取媒体 GET 路由，也可调 `POST /api/v1/auth/resource-tickets` 签发绑定 `jti=f"ws:{session.id}"` 的 `v3` 票据（登出或轮换后立即失效）。媒体 GET 同时携带 `sv_rt_*` 票据 Cookie 与 `__Host-sv_session` 时，优先校验该路径匹配的 `sv_rt_*` 票据，无匹配票据时回落校验 `__Host-sv_session`。
9. **错误码与通道语义**：网页通道错误响应一律遵循 RFC 9457 `application/problem+json` 与稳定错误码（全部登记于 `apps/api/app/domain/sage_contracts/error_codes.py`）；桌面通道 ErrorEnvelope 保持不变。**未登录 401 错误码决策（保留现状）**：仅网页路由（`/api/v1/auth/session`、`/api/v1/auth/csrf`、`/api/v1/auth/tenants/switch`、`/api/v1/auth/logout`）返回 `401 WEB_SESSION_REQUIRED`，双通道路由（`desktop_bearer` + `web_session`）完全未带凭据时保持返回 `401 desktop-bearer-required`——原因：直连 `/api/v1/*` 的 3 份既有桌面 Bearer 守卫测试（`apps/api/tests/unit/test_auth_guard.py::test_m1_2_endpoints_require_access_token_under_m1_1_guard`、`apps/api/tests/integration/api/test_bearer_route_matrix.py`、`apps/api/tests/integration/api/test_products.py:318`）直接断言 `desktop-bearer-required`，按 B1 约束不得改弱。前端须将**任意 `401` 响应**统一视为需要登录（不可只匹配单一错误码），具体涉及 `WEB_SESSION_REQUIRED`、`desktop-bearer-required`、`WEB_SESSION_EXPIRED`、`WEB_SESSION_REVOKED`。
10. **可信代理 IP 解析与限流降级**：统一由 `extract_client_ip()` 按 `REM_TRUSTED_PROXY_HOPS`（默认 `1`，对应单层 Nginx `$proxy_add_x_forwarded_for`）从右往左读取 `X-Forwarded-For`，登录限流与审计 `ip_hash` 共用同一函数，防止伪造最左值绕过限流。Redis 限流器采用先原子自增（`MULTI/EXEC` `INCR` + `EXPIRE`）再比较阈值，避免并发超限；限流器故障时 `login`/`callback`/`exchange` 统一降级返回 `503 AUTH_RATE_LIMITER_UNAVAILABLE`（带 `Retry-After`，不泄露内部异常与连接信息，仅记脱敏告警日志）。

## 比较过的方案

- **方案 A：浏览器端 SPA + PKCE 直持 Bearer 令牌（存 `localStorage`/`sessionStorage`）**：改动小但违反生态“浏览器不存令牌”红线，XSS 影响面大，否决。
- **方案 B：仅实现 D13 一次性票据交换（无 OIDC 主路）**：强依赖 `Sage-2.0` 签发端排期，且无法支持独立域名直达登录与静默单点续登，否决。
- **方案 C（采用）：BFF 服务端会话（OIDC+PKCE 主路）+ 可开关 D13 票据适配器**：兼顾安全边界、独立可用性与官网无缝衔接。

## 后果

- 新增 PostgreSQL 会话表与一次性票据防重放记录，B1 需完成 `auth.py` 通道接入与 `test_auth_guard.py` 等守卫测试同步。
- 现有桌面 Bearer 鉴权与资源票据 Cookie 保持完全兼容，不被修改。
- 真实 Logto 登录服务与 `Sage-2.0` 票据签发端配置为上线前人工事项，不阻塞 B1 使用进程内假 OIDC 发行方完成全部自动化测试。
- **D13 身份对齐风险**：D13 票据中的 `sub` 为官网侧 `public_id`，并非 OIDC 登录服务的 `sub`，同一用户分别走 OIDC 与票据会落成两条身份。生产启用 `REM_WEB_TICKET_AUTH_ENABLED=true` 之前，必须先联调确认 `sub`/`acct` 与 OIDC 身份落到同一租户。

## 回滚方式

关闭网页登录与票据交换配置开关（默认即关闭），停止暴露网页会话路由；若已执行 B1 迁移，按 `migrations/AGENTS.md` 在核实无活跃依赖后通过 Alembic 回滚对应单表迁移，桌面 Bearer 链路不受任何影响。
