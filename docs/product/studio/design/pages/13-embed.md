# 页面规格 13｜受控嵌入模式与交回宿主视图

> 路由：建议 `/embed-studio`（备选 `/embed/studio`，以协调人对 `execution/questions/F5.md` Q3 的批复为准） · 架构决定：AD-9 · 会话：F5
> 画布：`#F8F9FB`（`bg-surface-canvas`） · 视觉规范：严格遵守 `SV-Studio-网页端设计规范.md`（零绿色 G-14、禁用 `#64748B` on `#F3F4F6` / `#EEF4FB` G-15、零原生 `<select>` / `<input type="checkbox">` / `<input type="radio">`、零省略号 `...` / `…`、零内部 UUID 直出）
> 安全边界：令牌仅存闭包或 React 内存，读取 URL 参数后立即 `history.replaceState` 清洗，不写入 `localStorage` / `sessionStorage` / `IndexedDB` / Cookie（前端） / 日志；`postMessage` 仅发往白名单确切来源（禁止 `*`）；不发起任何修改工单状态的请求。

## 1. 壳层与导航隐藏规则

嵌入模式（`useEmbed().isEmbedded === true`）下，主壳层 `ShellLayout` 只做条件渲染隐藏，不改动常规模式逻辑：

| 壳层元素 | 常规模式 | 受控嵌入模式 | 理由 |
| --- | --- | --- | --- |
| `SidebarRail`（`68px` 固定窄侧栏） | 显示（`≥1200px`） | **隐藏** | 防止从宿主工单上下文跳出到其他团队功能页 |
| `TopbarNarrow`（`56px` 顶栏） | 显示（`<1200px`） | **隐藏** | 同上 |
| 账户菜单（切租户 / 登出 / 账户页） | 显示 | **隐藏** | 嵌入会话严格绑定宿主签发的租户与工单上下文，不允许切租户或跳去 `/account` |
| 受控嵌入顶条（新增，吸顶 `50px`） | 不显示 | **显示** | 沿用设计规范 `50px` 吸顶工具栏高度，纯白表面 `bg-surface` + 底边框 `border-border` |

### 受控嵌入顶条布局

- **左侧**：
  - `common.embedModeLabel`（“受控嵌入模式” / `Controlled Embed Mode`）中性徽章（`NeutralBadge`）；
  - 来源工单只读上下文摘要：按顺序展示非空的 `matter_id`、`case_id`、`scope_id`、`metric_version`，多项之间使用 `common.listSeparator`（`、` / `, `）拼接；**不展示**内部 `tenant_id` UUID 或数据库主键；
  - “查看来源上下文”按钮（`SecondaryButton` 轻量触发），点击打开只读上下文详情面板（展示四个业务指针的键名与只读值，以及当前租户对齐状态文案，无任何编辑控件，无工单状态修改按钮）。
- **右侧**：
  - 语言切换按钮（中/英）；
  - “交回宿主”主按钮（`PrimaryButton`）：仅当当前绑定项目已完成成片且 `delivery_envelope_ready === true` 时可点击；其余状态禁用并通过 `aria-describedby` 提供简洁原因说明。

## 2. 进入路径与生命周期

入口路由 `/embed-studio` 在 `src/app/router.tsx` 独立懒加载注册，嵌入代码与文案不进入首屏入口 bundle（单 chunk ≤ 40 kB gzip）：

1. **启动与 URL 清洗**：立即解析 `location.search` 与 `location.hash` 中的非敏感参数，并立刻执行 `window.history.replaceState(null, "", location.pathname)` 清空历史记录。禁止的凭据参数清单采用**精确参数名匹配**（大小写不敏感、trim 后比对，移除通用词 `key` 以避免误伤 `key` / `sort_key` / `keyword` 等普通参数）：`token`、`access_token`、`authorization`、`bearer`、`ticket`、`id_token`、`refresh_token`、`secret`、`jwt`、`session_token`、`api_key`、`auth_token`、`client_secret`、`session_id`、`csrf_token`。若命中则立即进入阻断错误态，不建立会话、不发业务请求。
2. **分层来源校验**：
   - 第一道防线：服务端响应头 CSP `frame-ancestors`（由 `REM_WEB_FRAME_ANCESTORS` 控制）；
   - 第二道防线：`postMessage` 消息监听严格校验 `event.origin` 在 `GET /embed-config.json` 返回的 `allowed_frame_ancestors` 白名单内（拒绝空值、通配符 `*`、含路径或查询串的非法来源）；
   - 辅助校验：`document.referrer` 与 `location.ancestorOrigins` 可能被 `Referrer-Policy` 清空，**仅作辅助判断**——仅当解析出非空来源且不在白名单内时才判定为拦截，为空时不判定为拦截。仅在 `window.parent === window`（独立窗口直接访问）时直接进入阻断态。
3. **握手与一次性核销**：
   - 发送 `sage.embed.ready`（`protocol: "sage-embed-v1"`，`entry: "embed-studio"`）时，优先只发给 `location.ancestorOrigins[0]`（若存在且在白名单内）；不可用时再按白名单逐个发送，禁止 `*`；
   - 监听 `message` 事件，严格校验 `event.origin` 在白名单内且 `event.data` 符合结构契约，非法消息静默忽略；
   - 接收宿主下发的一次性票据与五个只读上下文指针（`tenant_id`、`scope_id`、`matter_id`、`case_id`、`metric_version`），票据仅保留在调用栈内存并立即发起核销（按风险 B 批复方案：`POST /api/v1/auth/exchange` 换取会话 Cookie），核销完成后清空内存变量；
   - 收到重复票据、过期票据或核销失败时进入“凭证已失效”状态，提示用户从宿主重新唤起，**不跳转到 `/login`**。
4. **业务工作流（按风险 A 批复）**：
   - **已有绑定项目（宿主带入 `project_id`）**：直接进入该项目嵌入工作区视图，只读展示项目已持久化的 `context_pointers`（并与宿主传入指针比对一致，若不一致进入只读阻断态）。
   - **新工单唤起（未带 `project_id`）**：在嵌入引导卡片内提供最小直建表单（仅使用 `StudioProjectCreateInput` 现有字段），调用 `POST /api/v1/studio/video-projects`（携带五个只读 `context_pointers`）创建项目，使指针随创建一次性落库并受不可变触发器保护；创建成功后切入嵌入项目视图继续审校与生成。
5. **不可变交付物交回**：
   - 当 `delivery_envelope_ready === true` 时，“交回宿主”按钮可用；
   - 点击后调用 `GET /api/v1/video-projects/{projectId}/delivery-envelope` 校验不可变信封与五个 `context_pointers` 原样回显；
   - 通过 `postMessage` 仅向已完成握手的白名单宿主确切来源发送 `type: "sage.embed.deliverable"`；
   - **载荷不含会话 URL 或令牌**：由于工作台 `/api/v1/video-projects/{id}/delivery-envelope` 与 `/delivery-bundle` 需要工作台会话 Cookie，宿主直接拿到无法使用，因此载荷**不传** `delivery_envelope_url` / `delivery_bundle_url`，**不含**任何令牌或会话标识；仅回传不可变交付物引用字段：`artifact_id`、`source_project_id`、`case_id`、`stage_id`、`producer_role_label`、`schema_ver`、`version`、`supersedes_artifact_id`、`content_hash`、`evidence_refs`、`known_unknowns`、`acceptance_status`、`context_pointers`、`created_at`。宿主应凭自身认证通道取件（Desktop OIDC Bearer 调 `/api/desktop/v1/video-projects/{source_project_id}/delivery-bundle`，或通过 MCP 独立源下载令牌 `/mcp/v1/deliverables/{download_token}`）；
   - 整个过程**不发起任何修改工单状态的请求**；交回成功后顶条显示钢蓝中性态确认信息（无绿色）。

## 3. 区块划分与数据来源

| 区块 | 内容 | 接口 / Schema / 字段 |
| --- | --- | --- |
| 嵌入顶条 | 受控模式徽章、只读来源工单摘要、详情触发、语言切换、“交回宿主”按钮 | 宿主 `postMessage`（`context_pointers`）与 `GET /api/v1/studio/video-projects/{id}`（`context_pointers`, `delivery_envelope_ready`） |
| 白名单配置 | 解析允许嵌入的宿主来源列表 | `GET /embed-config.json`（`allowed_frame_ancestors`） |
| 一次性会话建立 | 核销宿主下发的一次性票据（不经 URL、不写存储） | `POST /api/v1/auth/exchange`（以风险 B 批复为准）→ `GET /api/v1/auth/session`、`GET /api/v1/auth/csrf` |
| 新工单引导表单 | 标题、时长（15s / 30s）、画幅（9:16 / 16:9 / 1:1）及只读上下文预览 | `POST /api/v1/studio/video-projects`（`title`, `target_duration_seconds`, `aspect_ratio`, `context_pointers`） |
| 项目嵌入工作区 | 项目状态、分镜/成片预览、等待信封就绪提示 | `GET /api/v1/studio/video-projects/{id}` |
| 不可变交付信封交回 | 拉取并向宿主回传不可变交付物引用 | `GET /api/v1/video-projects/{id}/delivery-envelope`（`artifact_id`, `content_hash`, `version`, `context_pointers` 等） |
| 阻断 / 过期卡片 | 非白名单来源、URL 含禁传凭据、票据重放/过期、租户不匹配 | 纯前端错误态展示（`#FFF4F2` + `#C24838`） |

## 4. 八种状态表

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 握手与核销期间显示居中骨架卡片与“正在验证宿主连接”状态文本（`role="status"`、`aria-busy="true"`）；禁用交回按钮 |
| 空 | 已完成握手但宿主未绑定 `project_id` 时，展示居中引导卡片（含只读来源工单摘要 + 直建表单），不跳转 `/create` 或 `/projects` |
| 错误 | 非白名单来源、独立窗口直接访问、URL 携带凭据参数、非法上下文指针或直建失败时，显示 `#FFF4F2` 风险框（`#C24838` 文字，`role="alert"`）并说明原因；安全阻断态不提供绕过按钮 |
| 无权限 | 宿主上下文 `tenant_id` 与当前会话租户不匹配，或项目无权访问（403/404）时，显示“当前工作空间无权访问此工单”提示，不提供切租户入口，提示回到宿主重试 |
| 部分失败 | 成片已生成但 `delivery_envelope_ready === false`（或拉取 `delivery-envelope` 返回 404/409）时，保持“交回宿主”禁用并在提示区展示原因与“重新检查交付状态”按钮 |
| 生成中 | 项目正在生成或评审时，嵌入工作区展示当前阶段与进度，顶条“交回宿主”保持禁用并提示“成片并完成评审后可交回” |
| 已取消 | 项目已取消或宿主发来取消通知时，停止轮询/订阅，展示“已取消，未交回交付物”中性提示，不向宿主发送伪造交付信封 |
| 等待对账 / 凭证过期 | 票据过期或被重放（401 / 410）时，显示珊瑚微徽章“嵌入凭证已失效，请从宿主重新打开”，**不跳转 `/login`**；项目处于等待对账态时禁用交回按钮并等待对账完成 |

## 5. 中英文文案表

| 位置 | 中文 | English |
| --- | --- | --- |
| 模式徽章 | 受控嵌入模式 | Controlled Embed Mode |
| 来源工单前缀 | 来源工单 | Source Matter |
| 只读详情触发 | 查看上下文 | View context |
| 只读详情标题 | 只读来源上下文 | Read-only source context |
| 只读说明 | 当前信息由宿主系统传入，嵌入模式仅支持只读查看，不修改工单状态。 | Passed by the host app. Read-only in embed mode; ticket status is never modified. |
| 交回主按钮 | 交回宿主 | Return to host |
| 交回成功提示 | 已将不可变交付物引用交回宿主 | Immutable deliverable reference returned to host |
| 交回禁用说明 | 成片并完成交付信封校验后可交回 | Available after final video and delivery envelope are ready |
| 握手加载中 | 正在验证宿主连接 | Verifying host connection |
| 新工单引导标题 | 为当前工单创建视频项目 | Create video project for this matter |
| 直建按钮 | 创建项目 | Create project |
| 来源阻断标题 | 当前宿主来源未获授权 | Host origin not authorized |
| 凭据参数阻断 | 检测到地址包含禁止参数，已中止加载 | Forbidden credential parameter detected in URL; loading blocked |
| 凭证过期标题 | 嵌入凭证已失效，请从宿主重新打开 | Embed session expired. Reopen from the host app |
| 租户不匹配 | 当前账号无权访问此工单所属团队 | Current workspace cannot access this matter |
| 重新检查交付 | 重新检查交付状态 | Recheck delivery status |

## 6. 键盘操作与焦点顺序

1. 进入阻断或过期态时，`role="alert"` 区域自动播报；初始焦点落在错误卡片标题或重试按钮（仅非安全阻断态提供）。
2. 受控嵌入顶条 Tab 顺序：`查看上下文` → 语言切换 → `交回宿主`（可用时）→ 下方内容区。
3. 打开“只读来源上下文”详情弹层时，焦点进入弹层标题/关闭按钮，按 `Escape` 关闭并将焦点归还给“查看上下文”按钮。
4. 表单与选择控件（如时长、画幅）使用 `SegmentedControl` 或 `CustomSelect`，严禁原生 `<select>` / `<input type="checkbox">` / `<input type="radio">`。
