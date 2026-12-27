# ADR 0019：双通道路由复用与 MCP 源隔离（AD-2）

- 状态：`Proposed`（W0-2 草案，待 B1/B5 实施后更新为 `Accepted`）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B1（通道策略与版本头豁免）、B5（反向代理与源隔离拓扑）
- 关联决策：[ADR 0010](0010-default-deny-access-guard-and-resource-tickets.md)、[ADR 0013](0013-desktop-bearer-identity-and-revocation.md)、[ADR 0018](0018-web-session-auth-and-csrf.md)

## 背景

现状核实（W0-1 `verification-ledger.md`）确认：仓库内全部 **88 条** `ROUTE_AUTH_POLICIES` 已定义在规范路径 `/api/v1/*` 下；`/api/desktop/v1/*` 由 `DesktopPathAliasMiddleware` 重写至此并记录 `scope["state"]["original_path_prefix"] = "/api/desktop"`；生产 Nginx 在 `/api/v1/*` 剥离 `Authorization` 头，仅在 `/api/desktop/`、`/mcp/v1` 保留 Bearer。同时存在两项架构风险：① 当前 `AccessGuardMiddleware` 对所有非豁免路由统一执行 `validate_client_version_headers`，未区分网页会话与桌面端；② 当前 `apps/web/nginx.conf` 把 `/mcp/v1` 挂在与网页相同的源上且未拒绝浏览器 `Origin` 预检，违反生态两条红线。

## 决定

1. **单套规范路由 + 显式双通道策略（`DEC-W0-03`）**：不重复挂载 `/api/v1` 与 `/api/desktop/v1` 两套 FastAPI 处理函数。在 `RouteAuthPolicy` 中新增必填、无默认通配的 `allowed_channels: frozenset[Literal["web_session", "desktop_bearer"]]`。
2. **入口前缀与鉴权通道强绑定**：
   - 直接访问 `/api/v1/*`（`original_path_prefix != "/api/desktop"`）：仅接受 `web_session` Cookie（并执行 ADR 0018 CSRF 防护），**显式豁免** `X-Sage-Desktop-Version` / `X-Sage-Contract-Epoch` 版本头校验，错误体默认返回 RFC 9457 `application/problem+json`。
   - 通过 `/api/desktop/v1/*` 访问（`original_path_prefix == "/api/desktop"`）：仅接受 `desktop_bearer` OIDC 令牌（不接受 Cookie），继续执行版本头校验，错误体返回 Soul `ErrorEnvelope`。
3. **默认拒绝与全量枚举防漏**：保持未登记路由一律 `403`。新增全路由矩阵测试枚举 `app.routes`，断言每一条注册路由都在策略表中显式声明 `allowed_channels`。BYOK 模型密钥配置（`/settings/providers*`）、账本对账（`/billing/ledger/reconciliation`）、诊断包（`/diagnostics/bundle`）、人工对账与治理签认、宿主嵌入票据签发（`POST /embed/claims`）及已退役写接口（`POST /video-generations`）锁为 `desktop_bearer` / 内部运营专用，不对网页会话开放。
4. **面向卖家的契约隔离**：冻结的 `apps/web`（将迁 `/ops/`）与既有桌面测试依赖 `GET /api/v1/products`、`GET /api/v1/video-projects`（裸数组）以及 `/api/v1/billing/projects-usage`、`/api/v1/video-projects/{id}/ledger`（含供应商/模型/成本字段）。单对象且无敏感字段的接口原路径复用；列表游标分页与彻底脱敏的卖家视图统一落在 `/api/v1/studio/*` 与 `/api/v1/credits/*`，底层复用同一应用服务，不改变现有桌面端响应结构。
5. **同域路径分工与 MCP 独立源隔离（B5）**：
   - `video.sagegogo.com/` 托管新前端 `apps/studio` 静态产物（未就绪前指向静态占位页）；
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

## 回滚方式

回退反向代理配置及 `RouteAuthPolicy.allowed_channels` 检查（保留 `DesktopPathAliasMiddleware` 原有重写逻辑），恢复原有 `/api/desktop/v1` 单通路运行。
