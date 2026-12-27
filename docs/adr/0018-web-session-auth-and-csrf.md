# ADR 0018：网页端服务端会话登录与 CSRF 防护（AD-1）

- 状态：`Proposed`（W0-2 草案，待 B1 设计闸门实施后更新为 `Accepted`）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B1（实施）
- 关联决策：[ADR 0010](0010-default-deny-access-guard-and-resource-tickets.md)、[ADR 0012](0012-multi-tenant-data-foundation.md)、[ADR 0013](0013-desktop-bearer-identity-and-revocation.md)、[ADR 0019](0019-dual-surface-routing-and-mcp-origin-isolation.md)

## 背景

当前仓内 `/api/v1/auth/*` 仅提供桌面端 Bearer OIDC 的 5 个路由（`me`、`accounts`、`sessions/revoke`、`account/delete`、`resource-tickets`），没有浏览器登录、回调、登出或防跨站能力。现有调试台（`apps/web`）要求用户在 401 时手工粘贴令牌并保存在内存中，无法面向普通跨境卖家上线。直接将 OIDC 访问令牌存入 `localStorage` 或 `sessionStorage` 会在任意 XSS 场景下导致长时凭据外泄。

## 决定

1. **主登录流程（OIDC 授权码 + PKCE）**：新增 `GET /api/v1/auth/login` 与 `GET /api/v1/auth/callback`。发行方、客户端 ID、受众与回调地址全部配置化，默认关闭且安全。回调严格校验 `state`、`nonce`、ID 令牌签名、发行方、受众、有效期并复用现有首次登录自动开通（`application/identity.py`）；`return_to` 仅允许同源相对路径，阻断开放重定向。ID 令牌与访问令牌校验完毕即丢弃，不落库、不进日志。
2. **PostgreSQL 服务端会话**：新增会话表（DDL 由 B1 迁移定义，revision ID ≤ 32 字符），仅保存随机会话标识的 HMAC-SHA256 哈希、用户 ID、当前 `tenant_id`、空闲过期时间、绝对过期时间与撤销标记。登录成功与切换租户时强制轮换会话标识，防会话固定攻击。
3. **浏览器 Cookie 边界**：使用 `__Host-` 前缀、`HttpOnly`、`Secure`、`SameSite=Lax`、`Path=/` Cookie。浏览器代码不接触任何令牌，不得向 `localStorage`、`sessionStorage`、`IndexedDB` 或 URL 写入会话凭据。
4. **CSRF 与跨站防护**：所有通过网页会话发起的写操作（`POST`/`PUT`/`PATCH`/`DELETE`）同时校验：① `Origin` 同源（缺失时检查 `Sec-Fetch-Site` 不得为 `cross-site`）；② 绑定当前会话的服务端同步防伪令牌 `X-CSRF-Token`（通过 `GET /api/v1/auth/csrf` 获取）。
5. **当前租户来源**：网页会话下租户取自会话记录中的 `current_tenant_id`，不接受客户端伪造请求头覆盖；通过 `POST /api/v1/auth/tenants/switch` 显式校验成员关系后切换并轮换会话标识，保持 `account_context.py`“不回落默认租户”的不变量。
6. **一次性票据换会话适配器（默认关闭）**：兼容 VOC 工作台 `D13_Sage登录对接.md` 的 HMAC-SHA256 一次性票据格式（有效期 ≤ 120 秒、必填 `iss`/`aud`/`sub`/`acct`/`role`/`jti`、一次性落库防重放），**默认关闭**（未开启返回 `503 TICKET_AUTH_DISABLED`）； videos 工作台 `aud` 必须独立配置，不得复用其他工作台的值；换票后**同样下发服务端 HttpOnly 会话 Cookie**，不把令牌返给浏览器存储。
7. **登出与撤销**：`POST /api/v1/auth/logout` 幂等撤销本地会话并清除 Cookie；可选跳转登录服务登出地址。

## 比较过的方案

- **方案 A：浏览器端 SPA + PKCE 直持 Bearer 令牌（存 `localStorage`/`sessionStorage`）**：改动小但违反生态“浏览器不存令牌”红线，XSS 影响面大，否决。
- **方案 B：仅实现 D13 一次性票据交换（无 OIDC 主路）**：强依赖 `Sage-2.0` 签发端排期，且无法支持独立域名直达登录与静默单点续登，否决。
- **方案 C（采用）：BFF 服务端会话（OIDC+PKCE 主路）+ 可开关 D13 票据适配器**：兼顾安全边界、独立可用性与官网无缝衔接。

## 后果

- 新增 PostgreSQL 会话表与一次性票据防重放记录，B1 需完成 `auth.py` 通道接入与 `test_auth_guard.py` 等守卫测试同步。
- 现有桌面 Bearer 鉴权与资源票据 Cookie 保持完全兼容，不被修改。
- 真实 Logto 登录服务与 `Sage-2.0` 票据签发端配置为上线前人工事项，不阻塞 B1 使用进程内假 OIDC 发行方完成全部自动化测试。

## 回滚方式

关闭网页登录与票据交换配置开关（默认即关闭），停止暴露网页会话路由；若已执行 B1 迁移，按 `migrations/AGENTS.md` 在核实无活跃依赖后通过 Alembic 回滚对应单表迁移，桌面 Bearer 链路不受任何影响。
