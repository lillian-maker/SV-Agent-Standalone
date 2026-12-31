# 上线前人工事项清单（Pre-launch Manual Checklist）

本清单汇总必须由运维或负责人在生产上线前**人工完成与核验**的事项。自动化 CI 不替代以下检查。

## 1. 域名与 DNS

- [ ] 为网页源配置正式域名（例如 `<web-domain>`，对应 `video.sagegogo.com`）。
- [ ] 为 MCP 独立源配置**不同源**的正式域名（例如 `<mcp-domain>`），不得与网页源共用同一 origin 或把 `/mcp/v1` 挂回网页源。
- [ ] 确认两条域名分别解析至对应边缘反向代理入口，且不暴露内部容器端口（`8000`、`8080`、`8081`、PostgreSQL、Redis）。

## 2. TLS 证书与 HTTPS 强制

- [ ] 为网页源与 MCP 独立源签发并挂载受信任 TLS 证书（启用自动续期与到期告警）。
- [ ] 验证 HTTP 访问自动跳转 HTTPS，且响应包含 HSTS 响应头。
- [ ] 验证 `__Host-sv_session` 与 `sv_rt_*` 资源票据 Cookie 均在 HTTPS 下携带 `Secure`、`HttpOnly`、`Path=/` 与 `SameSite` 属性，且任何代理层未剥离或改写这些 Cookie。

## 3. 真实 OIDC / Logto 登录与回调配置

- [ ] 在生产 Logto/OIDC 控制台创建正式网页应用与桌面应用，禁止启用任何 `dev-oidc`、私有 JWKS URL 开关或本地开发密钥。
- [ ] 登记网页登录回调 URI（`/api/v1/auth/callback`）与登出回跳白名单。
- [ ] 配置 `REM_SAGE_WEB_OIDC_*` 与 `REM_SAGE_DESKTOP_OIDC_*`，并确认启动安全校验无告警。

## 4. 【B1 遗留高危项】D13 票据 `sub` 与登录服务租户对齐

- [ ] **必须人工联调确认**：B1 遗留风险中，D13 票据的 `sub` 字段为**官网侧 `public_id`**，并非登录服务（Logto/OIDC）的 `sub`。因此 D13 票据适配器当前**默认关闭**。
- [ ] 生产启用 D13 票据适配器前，必须在联调环境使用同一真实账号分别通过"登录服务 OIDC 回调"与"D13 票据入口"登录，确认两条入口落到**同一个 `tenant_id` 与用户账号**，不会拆分出第二个租户或导致串号。
- [ ] 若未完成上述联调验证，保持 D13 票据适配器关闭状态。

## 5. 多层代理与 `REM_TRUSTED_PROXY_HOPS`

- [ ] 盘点从公网到 API 容器之间的实际代理层数（CDN / WAF / 云 LB / 边缘 Nginx / `web` Nginx）。
- [ ] **每增加一层代理，必须将 `REM_TRUSTED_PROXY_HOPS` 同步加 `1`**（默认 `1`），以确保 B1 限流与审计从 `X-Forwarded-For` 右侧取到真实客户端 IP。
- [ ] 确认边缘代理继续对 `/api/v1/*` 剥离 `Authorization` 头（ADR 0019 硬约束），仅在 `/api/desktop/` 与独立 MCP 源 `/mcp/v1` 保留 Bearer 并剥离 Cookie。
- [ ] 确认直传上限 `client_max_body_size 250m` **仅**位于 `PUT /api/v1/uploads/{id}/content`，其余路径保持小上限（`16m`）。

## 6. Ed25519 签名密钥与官方公钥环

- [ ] 为 `.sagepack` 交付包生成生产环境专用 Ed25519 签名私钥，挂载为只读密钥文件并设置 `REM_SAGEPACK_SIGNING_KEY_ID` 与 `REM_SAGEPACK_SIGNING_PRIVATE_KEY_FILE`（严禁提交进 Git 仓库）。
- [ ] 将对应公钥登记进宿主内置官方公钥环，确认未配置私钥时 `GET /api/v1/video-projects/{id}/delivery-bundle` 按 fail-closed 返回 `503 ACCESS_GUARD_MISCONFIGURED`。
- [ ] 记录密钥轮换计划与旧 `key_id` 退役窗口。

## 7. `/ops/` 内网白名单与 VPN

- [ ] 为旧调试台 `/ops/` 配置 `REM_WEB_TRUSTED_PROXY_CIDRS`（边缘代理实际内网网段，使用 CIDR）与 `REM_WEB_OPS_ALLOWED_CIDRS`（仅运维 VPN 或办公网内网出口网段）。
- [ ] 在生产入口实测三条规则：公网来源访问 `/ops/` 返回 `403`；伪造 `X-Forwarded-For` 内网地址仍返回 `403`；VPN/内网来源返回 `200`。
- [ ] 确认未配置 `REM_WEB_TRUSTED_PROXY_CIDRS` 时不信任任何 `X-Forwarded-For`，且 `REM_WEB_OPS_ALLOWED_CIDRS` 默认仅放行回环 `127.0.0.1/32` 与 `::1/128`（其余全部 `deny all;`）。

## 8. MCP 源 CORS 与 Origin 策略

- [ ] 确认生产环境 `REM_MCP_ALLOWED_ORIGINS` 默认保持为空（拒绝任何浏览器 `Origin` 请求及 `OPTIONS` 预检，返回 `403` 且无 `Access-Control-Allow-*` 头）。
- [ ] 如确有受控浏览器客户端需要跨域调用 MCP 源，仅在评审批准后追加精确 origin（禁止使用通配符 `*`）。

## 9. 新前端镜像打包与上线复核

- [x] `apps/web/Dockerfile` 已在独立 `studio-build` 阶段以 `VITE_USE_MOCKS=false` 构建 `apps/studio/dist` 并打入 `/usr/share/nginx/html/`（不再包含 `infra/studio-placeholder/index.html`）。
- [ ] 部署前运行 `apps/web/scripts/verify-web-image.sh <image-tag>`，确认 `/`、`/assets`、`/assets/`、`/projects/<id>`、`/products/<id>`、`/billing`、`/account` 均返回 `200` 与 `index.html`（`no-store`），`/_studio/*` 返回长缓存，缺失静态文件返回 `404`，镜像内零 `.map` 与零 mock/MSW 标记，且 `/ops/`、`/embed/*`、SSE 行为正常。

## 10. 已知局限与上线前核查

- [ ] 确认生产环境已配置真实供应商凭据或明确标注测试阶段为假供应商模式，交付信封中的 `known_unknowns` 按项目事实动态输出（不得人工覆盖或清空）。
- [ ] 完成 [资源泄漏检测说明](leak-detection.md) 中的 24 小时浸泡验证。
- [ ] 完成 [生产部署 runbook](production-deployment.md) 中的备份恢复演练与监控告警接通。
