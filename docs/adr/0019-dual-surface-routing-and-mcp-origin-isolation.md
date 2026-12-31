# ADR 0019：双通道路由复用与 MCP 源隔离（AD-2）

- 状态：`Accepted`（B1 双通道策略与版本头豁免已实施；B5 反向代理、`/ops/` 隔离与 MCP 独立源隔离已实施，2026-12-28）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B1（通道策略与版本头豁免）、B5（反向代理与源隔离拓扑）
- 关联决策：[ADR 0010](0010-default-deny-access-guard-and-resource-tickets.md)、[ADR 0013](0013-desktop-bearer-identity-and-revocation.md)、[ADR 0018](0018-web-session-auth-and-csrf.md)

## 背景

现状核实（W0-1 `verification-ledger.md`）确认：仓库内全部 **88 条** `ROUTE_AUTH_POLICIES` 已定义在规范路径 `/api/v1/*` 下；`/api/desktop/v1/*` 由 `DesktopPathAliasMiddleware` 重写至此并记录 `scope["state"]["original_path_prefix"] = "/api/desktop"`；生产 Nginx 在 `/api/v1/*` 剥离 `Authorization` 头，仅在 `/api/desktop/`、`/mcp/v1` 保留 Bearer。同时存在两项架构风险：① 当前 `AccessGuardMiddleware` 对所有非豁免路由统一执行 `validate_client_version_headers`，未区分网页会话与桌面端；② 当前 `apps/web/nginx.conf` 把 `/mcp/v1` 挂在与网页相同的源上且未拒绝浏览器 `Origin` 预检，违反生态两条红线。

## 决定

1. **单套规范路由 + 显式双通道策略（`DEC-W0-03`）**：不重复挂载 `/api/v1` 与 `/api/desktop/v1` 两套 FastAPI 处理函数。在 `RouteAuthPolicy` 中新增必填、无默认通配的 `allowed_channels: frozenset[Literal["web_session", "desktop_bearer"]]`。
2. **双层入口边界与鉴权通道强绑定**：
   - **生产边缘硬约束（提醒 B5）**：**生产边缘反向代理（Nginx）必须继续剥离 `/api/v1/*` 的 `Authorization` 头**，仅在 `/api/desktop/`、`/mcp/v1`、`/mcp/v1/` 保留 Bearer 并剥离 Cookie；B5 修改部署拓扑时不得丢失该约束。
   - **应用层 `/api/desktop/v1/*`（`original_path_prefix == "/api/desktop"`）**：仅凭 `desktop_bearer` OIDC 令牌鉴权（并继续执行版本头校验、返回 Soul `ErrorEnvelope`）；对 `__Host-sv_session` 网页会话 Cookie **不认、忽略而非拒绝**（避免同源部署下旧控制台 `credentials: "same-origin"` 自动带上 Cookie 被打挂；带 Cookie 且无 Bearer 仍返回 `401`）。
   - **应用层直接 `/api/v1/*`（`original_path_prefix != "/api/desktop"`）**：仅在 `__Host-sv_session` 与 `Authorization` 同时出现时返回 `400 AMBIGUOUS_AUTH_CREDENTIALS` 防混淆；既有 `sv_rt_*` 媒体票据 Cookie 不算网页会话凭据，不得触发拒绝。单独携带 `__Host-sv_session` 走 `web_session` 通道（含 ADR 0018 CSRF 防护、**显式豁免**桌面版本头校验、返回 RFC 9457）；在既有桌面集成兼容路径上，单独携带 Bearer 且路由允许 `desktop_bearer` 时继续走桌面校验。
   - **媒体 GET 优先级**：当媒体 GET 同时携带该路径匹配的 `sv_rt_*` 票据 Cookie 与 `__Host-sv_session` 时，优先校验 `sv_rt_*`；若无匹配票据则回落校验 `__Host-sv_session`。
3. **默认拒绝与最小网页开放**：保持未登记路由一律 `403`。新增全路由通道矩阵测试枚举 `app.routes`，断言每一条注册路由都在策略表中显式声明 `allowed_channels`，且**B1 网页可达集合严格等于契约中已实现会话的 18 个操作**（7 个新增 `/api/v1/auth/*` 网页路由 + `POST /api/v1/auth/resource-tickets` + B1 归属的 10 个 `existing_reusable` 接口）。其余 77 个既有路由一律保持仅 `desktop_bearer`，由 B3/B4/B5 在各自 PR 按契约逐条开放。
4. **面向卖家的契约隔离**：冻结的 `apps/web`（将迁 `/ops/`）与既有桌面测试依赖 `GET /api/v1/products`、`GET /api/v1/video-projects`（裸数组）以及 `/api/v1/billing/projects-usage`、`/api/v1/video-projects/{id}/ledger`（含供应商/模型/成本字段）。单对象且无敏感字段的接口原路径复用；列表游标分页与彻底脱敏的卖家视图统一落在 `/api/v1/studio/*` 与 `/api/v1/credits/*`，底层复用同一应用服务，不改变现有桌面端响应结构。
5. **同域路径分工与 MCP 独立源隔离（B5）**：
   - `video.sagegogo.com/` 托管新前端 `apps/studio` 静态产物（`VITE_USE_MOCKS=false`，静态资源目录 `/_studio/`）；
   - `video.sagegogo.com/api/v1/` 转发网页会话 API，`/api/desktop/v1/` 转发桌面 Bearer API；
   - `video.sagegogo.com/ops/` 托管冻结的旧调试台 `apps/web` 并限制仅内部访问；
   - `/mcp/v1` 从网页源彻底移除，部署于独立源（如独立子域名），并在反向代理层拒绝任何带浏览器 `Origin` 的 CORS 预检请求与非白名单来源访问。
6. **安全响应头与 SSE 无缓冲**：反向代理统一设置 CSP、HSTS、防非白名单 `frame-ancestors`（复用 `REM_WEB_FRAME_ANCESTORS`），不得在 `location` 级裸加 `add_header` 覆盖 `server` 级安全头；对 `/api/v1/video-projects/*/events/stream` 显式关闭代理缓冲。

## 比较过的方案

- **方案 A：把网页端路由独立挂载为一套新前缀并复制控制器**：造成两套路由策略、重复维护与漂移风险，否决。
- **方案 B：原地修改 `/api/v1/video-projects` 等既有列表接口为游标分页对象并删除成本字段**：直接破坏冻结的 `apps/web` 与 M1–M3 桌面契约测试，违反兼容性要求，否决。
- **方案 C（采用）：单套规范路由 + `allowed_channels` 策略 + 敏感/分页卖家视图走 `/api/v1/studio/*` & `/api/v1/credits/*` + MCP 物理独立源**。

## 后果

- 无需触碰 `apps/web` 业务逻辑（仅 B5 按授权调整基础路径至 `/ops/` 与 Nginx 配置）。
- 遵循 `sage-ingress-routing-contract-v1.schema.json` 的 `authorization_boundary`、`log_redaction`（日志剥离 query 与 Authorization）与缓存策略要求。

## 实施说明（B5，2026-12-28）

- **网页源（`apps/web/nginx.conf`、`infra/reverse-proxy.example.conf`）**：
  - `/` 打包并托管 `apps/studio/dist`（`VITE_USE_MOCKS=false` 构建，不再包含 `infra/studio-placeholder/index.html`）；静态哈希资源位于 `/_studio/`（长缓存 `immutable`，缺失文件返回 `404`），`/index.html` 设置 `no-store`，SPA 根路由使用 `try_files $uri /index.html;` 避免与 `/assets` 等前端路由撞名产生 `301 → 403`；
  - `/ops/` 托管冻结旧调试台 `apps/web`（`VITE_BASE_PATH=/ops/`），启用 `set_real_ip_from` / `real_ip_header X-Forwarded-For` / `real_ip_recursive on` 真实客户端 IP 内网白名单（由 `apps/web/25-ops-acl.sh` 渲染，未配置可信代理与白名单时 fail-closed `deny all`）；
  - `/embed/(review|timeline-diff|media-upload|assets)` 严格白名单同源相对 `302` 重定向至 `/ops/embed/$1$is_args$args`（`absolute_redirect off;`），`/ops/embed/`、`/ops/assets/`、`/embed-config.json` 豁免 `/ops/` 内网拦截；其余 `/embed/*` 返回 `404`；
  - `/api/` 与 `server` 级继续强制剥离 `Authorization` 头并透传网页会话 Cookie 与 `sv_rt_*` 资源票据 Cookie；`/api/desktop/` 恢复 `Authorization` 并剥离 `Cookie`；
  - 仅 `location ~ ^/api/v1/uploads/[^/]+/content$` 设置 `client_max_body_size 250m;`、`proxy_request_buffering off;` 与放宽读写超时；`server` 级默认保持 `client_max_body_size 16m;`；
  - SSE 路径 `location ~ ^/api/v1/video-projects/[^/]+/events/stream$` 关闭 `proxy_buffering` 与 `proxy_cache`，**不**在 `location` 内写 `add_header`（由后端直接下发 `X-Accel-Buffering: no` 与 `Cache-Control: no-cache, no-transform`），以保留 `server` 级安全响应头；
  - 网页源上全部 `/mcp/*` 一律返回 `404`。
- **MCP 独立源（`infra/nginx-mcp.conf`、`infra/mcp-gateway.Dockerfile`、`infra/25-mcp-origins.sh`、`infra/reverse-proxy.example.conf` 第二 `server` 块）**：
  - 独立容器 `mcp-gateway` 监听 `8081`；
  - 带任意 `Origin` 头的请求（含 `OPTIONS` 预检）默认一律 `403` 且不返回任何 `Access-Control-Allow-*` 响应头（白名单由 `REM_MCP_ALLOWED_ORIGINS` 配置，默认空）；
  - 仅 `= /mcp/v1`、`^~ /mcp/v1/`（透传 `Authorization`、剥离 `Cookie`）、`/.well-known/oauth-protected-resource*` 与 `/health/live` 可达；其余 `/api/*`、`/ops/`、网页静态资源一律 `404`。
- **多跳代理口径**：`REM_TRUSTED_PROXY_HOPS` 默认 `1`，每增加一层反向代理必须同步 `+1` 并对齐 `REM_WEB_TRUSTED_PROXY_CIDRS`。

## 回滚方式

回退反向代理配置及 `RouteAuthPolicy.allowed_channels` 检查（保留 `DesktopPathAliasMiddleware` 原有重写逻辑），恢复原有 `/api/desktop/v1` 单通路运行。
