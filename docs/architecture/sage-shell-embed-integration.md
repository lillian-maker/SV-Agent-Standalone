# Sage 桌面壳受控嵌入接入说明（DEC-M2-08 / DEC-M2-09）

本文描述视频工作台向 Sage 桌面壳提供的受控 HTTPS 嵌入协议、三个允许嵌入的重交互媒体子工作台、主题 token 切换边界，以及本地联调与验证方式。

## 1. 适用范围与 `sage://` 边界

依据 `DEC-M2-08`：

- `sage://` 自定义协议**仅**用于 AccessPlan 外部唤起，不承载子工作台页面、会话令牌或业务路由。
- 受控嵌入仅允许以下 **3 个**重交互媒体子工作台：
  1. `review`（`/embed/review?matter_ref=mr_...`）：成片审片、字幕轨与质检定位。
  2. `timeline-diff`（`/embed/timeline-diff?matter_ref=mr_...`）：分镜时间轴与版本对比。
  3. `media-upload`（`/embed/media-upload?matter_ref=mr_...`）：大文件素材上传与裁剪范围设置。
- 任何其它路径（例如 `/embed/billing`、`/embed/tasks`、`/embed/settings`）都会被 `EmbedWorkbenchPage` 明确拒绝并渲染拒绝卡片。

## 2. 安全默认与 `REM_WEB_FRAME_ANCESTORS`

- `apps/web/Dockerfile`、`.env.example`、`infra/docker-compose.yml`、`infra/docker-compose.prod.yml` 与 `infra/reverse-proxy.example.conf` 均默认：
  ```
  REM_WEB_FRAME_ANCESTORS='none'
  ```
- `apps/web/nginx.conf` 在 server 层输出：
  ```nginx
  Content-Security-Policy "frame-ancestors ${REM_WEB_FRAME_ANCESTORS};" always;
  X-Frame-Options DENY always;
  ```
  所有安全响应头保持在 server 级，禁止在 `location` 块中出现 `add_header`。
- 容器启动时 `apps/web/30-embed-config.sh` 从 `REM_WEB_FRAME_ANCESTORS` 解析显式 `http(s)://` 来源（过滤通配符 `*`、查询串与 fragment），生成 `/usr/share/nginx/html/embed-config.json`：
  ```json
  {"allowed_frame_ancestors":["https://shell.example.com"]}
  ```
- 前端嵌入页启动时会拉取 `/embed-config.json`；拉取失败、格式无效或白名单为空时一律 fail-closed（`[]`），拒绝进入会话等待态。

> [!IMPORTANT]
> 现代 Chromium 与 WebView 会优先执行 CSP `frame-ancestors`；在启用受控嵌入且需兼容旧内核 WebView 时，应在反向代理层按白名单来源同时校验。默认部署保持 `frame-ancestors 'none'`，杜绝任意站点嵌套。

## 3. 零凭据 `matter_ref` 一次性票据握手（`sage-embed-v1`）

严禁在嵌入 URL 的 query 或 hash 中携带 `token`、`access_token`、`authorization`、`bearer`、`ticket`、`id_token`、`refresh_token`、`key`、`secret`、`jwt`、`session_token`、`api_key` 等任何凭据参数；前端检测到即直接拒绝。

完整流程如下：

1. **宿主签发一次性引用**
   ```http
   POST /api/desktop/v1/embed/claims
   Authorization: Bearer <desktop-oidc-access-token>
   X-Billing-Account: <billing-account-uuid>
   Content-Type: application/json

   {
     "subworkbench": "review",
     "project_id": "<video-project-uuid>",
     "ttl_seconds": 120
   }
   ```
   - `review`、`media-upload` 必填 `project_id`。
   - `timeline-diff` 必填 `script_id`、`control_version_id`、`variant_version_id`。
   - `ttl_seconds` 范围 `30..300`，默认 `120`。
   - 返回：
     ```json
     {
       "matter_ref": "mr_<opaque>",
       "subworkbench": "review",
       "embed_path": "/embed/review?matter_ref=mr_<opaque>",
       "expires_at": "2026-12-26T00:02:00Z"
     }
     ```
   - Redis 仅存储 `sha256(matter_ref)` 摘要作为键，避免明文引用落入键空间。

2. **宿主创建受控 iframe**
   宿主打开 `<web-origin>/embed/<subworkbench>?matter_ref=mr_<opaque>`。

3. **嵌入页就绪通知**
   嵌入页校验 URL 无凭据、`matter_ref` 格式合法且 `/embed-config.json` 白名单非空后，向白名单内的每个显式来源发送（绝不使用 `"*"`）：
   ```json
   {
     "protocol": "sage-embed-v1",
     "type": "sage.embed.ready",
     "subworkbench": "review",
     "matter_ref": "mr_<opaque>"
   }
   ```

4. **宿主下发仅内存会话与可选主题**
   宿主校验来源后向 iframe 发送：
   ```json
   {
     "protocol": "sage-embed-v1",
     "type": "sage.embed.session",
     "access_token": "<desktop-oidc-access-token>",
     "billing_account_id": "<billing-account-uuid>",
     "theme": "dark"
   }
   ```
   主题也可单独更新：
   ```json
   {
     "protocol": "sage-embed-v1",
     "type": "sage.embed.theme",
     "theme": "light"
   }
   ```
   嵌入页严格校验 `event.origin` 是否命中 `allowed_frame_ancestors` 与 `event.data.protocol === "sage-embed-v1"`，其余消息全部忽略。

5. **原子一次性核销**
   嵌入页将 Bearer 凭据仅保存在 JS 闭包内存中（注册 `AuthTokenProvider` `mode: "sage_shell"`），随后调用：
   ```http
   POST /api/desktop/v1/embed/claims/{matter_ref}/resolve
   Authorization: Bearer <desktop-oidc-access-token>
   X-Billing-Account: <billing-account-uuid>
   Content-Type: application/json

   { "subworkbench": "review" }
   ```
   - 成功返回 `200` 及绑定资源引用（`project_id` 或 `script_id/control_version_id/variant_version_id`）。
   - 重复核销或过期返回 `410 EMBED_CLAIM_EXPIRED`（映射至 `CLAIM_TICKET_EXPIRED`）。
   - 跨租户或跨用户访问返回 `404 EMBED_CLAIM_NOT_FOUND`（映射至 `NOT_FOUND`），且**不消耗**原租户凭证。
   - 子台不匹配返回 `403 EMBED_SUBWORKBENCH_MISMATCH`（映射至 `FORBIDDEN`），且不消耗凭证。
   - 非法子台类型返回 `422 EMBED_SUBWORKBENCH_INVALID`（映射至 `INVALID_REQUEST`）。

## 4. 禁存储沙箱与无白屏保证

- 嵌入路由（`/embed/*`）使用独立精简外壳，不挂载 `AccessTokenGate` 或 `StorageDegradedBanner`。
- `resolveInitialTheme({ readStorage: false })` 与 `applyTheme(theme, { persist: false })` 在嵌入模式下完全不访问 `sessionStorage` 或 `localStorage`。
- `embedBridge.ts` 仅将宿主下发的会话保存在内存闭包中，组件卸载时调用 `dispose()` 清空并恢复默认提供方。

## 5. 临时中性基准主题（DEC-M2-09）

- 全部页面样式消费 `apps/web/src/styles/platform-tokens.css` 中的语义化 `--sage-*` CSS 变量，支持 `data-theme="light"` 与 `data-theme="dark"` 双主题并通过 WCAG AA 对比度校验。
- 当前色板为**临时中性基准**；后续拿到 Sage 官方品牌 token 后，仅需替换 `platform-tokens.css` 中的语义变量值即可完成全局换肤，无需修改业务组件。

## 6. 联调与回归

- 本地模拟宿主页：`apps/web/tests/e2e/fixtures/mock-sage-host.html`。
- 自动化端到端测试：`apps/web/tests/e2e/m2-9-embed-and-theme.spec.ts`（覆盖白名单宿主 15179 正常加载三类子台、非白名单宿主 15180 被 CSP `frame-ancestors` 拦截、禁存储沙箱无白屏无控制台报错）。
- 启动示例：
  ```bash
  REM_WEB_FRAME_ANCESTORS="http://127.0.0.1:15179" docker compose -f infra/docker-compose.yml up -d web
  ```
- 真实 Sage 桌面壳联调状态：代码与自动化测试已就绪，真实桌面壳环境待人工验证。
