# 页面规格 16｜外语配音派生

> 路由：`/projects/:projectId/locales`（在 `src/app/router.tsx` 第 24 行预留注释处懒加载挂载）
> 工作区入口：项目工作区成片区 / 顶栏操作区「外语配音派生」按钮
> 开关门控：`feature_flags.avatar_dubbing`（为 `false` 或元数据加载失败时，**隐藏入口**，直接访问 `/projects/:projectId/locales` 显示 **404**）
> 依据：[ADR 0029](../../../../adr/0029-avatar-licensing-and-multilingual-dubbing.md)、[OpenAPI 契约](../../api-contract.openapi.yaml)、W4-FIX2 接口补齐单、`apps/api/app/api/routes/studio_avatar_dubbing.py`、`apps/api/app/application/multilingual_dubbing.py`

## 1. 区块划分与数据来源

| 区块 | 内容与规则 | 接口 / 字段 / 请求头 |
| --- | --- | --- |
| 顶部导航与源项目摘要 | 返回 `/projects/:projectId`；显示源项目标题、源语言（如 `zh-CN`）、当前状态与关联商品链接 | `GET /api/v1/studio/video-projects/{project_id}` |
| 派生表单卡 | ① **目标语言**（`CustomSelect`，**只有 `zh-CN` 与 `en-US`**，排除源项目语言；`DERIVE_LOCALE_SAME_AS_SOURCE`）；② **目标地区**（`CustomSelect`，ISO 两位代码如 `CN`/`US` 或 `GLOBAL`，必填）；③ **派生模式**（`SegmentedControl`：`dub_only` 仅配音 / `dub_and_lipsync` 配音+口型同步）；④ **授权音色（必填，`voice_asset_id`）**（`CustomSelect`，读 `talent-assets?subject_type=voice`，按目标语言、地区与模式过滤，未选不可提交）；⑤ **授权形象（`avatar_asset_id`）**（`CustomSelect`，`dub_and_lipsync` 时**必填**，`dub_only` 时可选，同样按目标语言与地区过滤）；⑥ **目标地区 AI 生成标识规则**（单一 `CustomCheckbox` 控件，详见 [17-ai-disclosure.md](17-ai-disclosure.md)：CN 强制显示且禁用；非 CN 默认显示，关闭时弹同一个 `ConfirmDialog` 确认责任后传 `visible_badge=false` 和 `acknowledge_disclosure_responsibility=true`） | `GET /api/v1/studio/talent-assets` |
| 提交前预估条（`dry_run`） | 表单参数就绪后自动或点击「预估点数」调用 `POST .../derive-locales` 且 **`dry_run: true`**（**不带 `Idempotency-Key`**，不建子项目、不扣点、不调供应商）。复用 `CreditEstimateBar` 展示 `estimated_credits`（千分位、`provisional` 为真必显「暂定」、**不显示 `price_card_version`**）与可用余额。未完成预估或命中校验错误时禁用正式提交按钮 | `POST /api/v1/studio/video-projects/{project_id}/derive-locales`（`dry_run: true`，`X-CSRF-Token`） |
| 译文未确认引导横幅 | 预估或提交返回 `FACT_TRANSLATION_UNCONFIRMED` 时，展示醒目风险/提示条，附带直链前往 `/products/:productId?tab=translations&fromProjectId=:projectId` | 错误 `code === "FACT_TRANSLATION_UNCONFIRMED"` |
| 正式提交操作 | 点击「创建外语配音版」调用 `POST .../derive-locales`（`dry_run: false`，**必须带 `X-CSRF-Token` 和 `Idempotency-Key`**，同一次提交重试复用同一个键，成功后清空）。成功后刷新下方派生子项目列表 | `POST /api/v1/studio/video-projects/{project_id}/derive-locales` |
| 派生子项目列表 | 通过 W4-FIX2 扩展的 `GET /api/v1/studio/video-projects?parent_project_id={projectId}` 拉取子项目，筛选 **`derivation_kind === "multilingual_dub"`**（沿用后端 B9 现有值，不改用 `"locale"`）。每张子项目卡展示：语言/地区标签、状态徽章、进度提示、预计/消耗点数（暂定标记）、进入工作区链接；状态为 `completed` 时提供内联预览（`VideoPlayer`，**原生 `<video>` 零浏览器自带控制条**）与授权下载按钮（复用资源票据机制）；**状态为 `failed` 时按错误码展示具体失败原因与下一步操作（重试、前往翻译页确认、更换音色/形象或进入项目查看），不能只有进度条** | `GET /api/v1/studio/video-projects?parent_project_id={projectId}`；`GET /api/v1/video-projects/{childId}/artifact`（通过资源票据授权） |

## 2. 派生子项目进度策略（SSE 连接预算保护）

租户并发 SSE 连接上限默认 **5**。严禁为派生子项目列表里的每个子项目各开一条 `/events/stream` 连接：
- **列表页方案（推荐，见 Q2）**：采用**可见性感知轮询**（`document.visibilityState === "visible"` 且列表中存在非终态子项目 `draft` / `running` / `awaiting_approval` 时，每 `4,000ms` 轮询一次 `GET /api/v1/studio/video-projects?parent_project_id={projectId}`）；全部子项目进入终态（`completed` / `failed` / `cancelled`）、页面隐藏或组件卸载时立即停止轮询。
- **单项目详情**：用户点击某子项目进入 `/projects/:childId` 后，沿用工作区既有的单项目 SSE 流（1 条连接）。

## 3. 后端核实子项目状态映射（`VideoProjectStatus`）

| 后端值 | 中文标签 | English label | 徽章语义 | 终态 |
| --- | --- | --- | --- | :---: |
| `draft` | 准备中 | Draft | `neutral` | 否 |
| `running` | 派生中 | Processing | `steel` | 否 |
| `awaiting_approval` | 待确认 | Awaiting review | `steel` | 否 |
| `completed` | 已完成 | Completed | `steel`（对勾图标） | 是 |
| `failed` | 失败 | Failed | `risk`（珊瑚） | 是 |
| `cancelled` | 已取消 | Cancelled | `neutral` | 是 |
| 未知值 | 处理中 | Processing | `neutral`（记录 `console.warn`，不崩溃） | 否 |

> **部分失败**：若多个派生子项目中部分 `completed`、部分 `failed`，顶部汇总条可点击跳转并聚焦到首个失败子项目卡片（「已完成 X 个，失败 Y 个 · 查看失败项」）；每个失败卡片独立展示珊瑚徽章、按错误码映射的失败原因以及下一步操作（重试、去翻译页确认、更换音色/形象、进入项目），不影响其他已完成子项目的预览与下载。

## 4. 全部状态矩阵

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 源项目摘要与子项目列表渲染 `SkeletonCard` |
| 空（尚无派生子项目） | 子项目区用 `EmptyStateBlock` 展示「还没有外语配音派生版本」 |
| 预估中（`dry_run`） | `CreditEstimateBar` 显示加载态，提交按钮暂时禁用 |
| 提交派生中 | 提交按钮禁用防重复点击（复用同一 `Idempotency-Key`） |
| 派生中（列表含 `running` / `draft`） | 子项目卡显示 `ProgressBar` 不确定态或阶段文案，每 4s 自动轮询更新（不新开 SSE） |
| 部分失败 | 汇总条提示成功与失败数量，失败卡保留可行动原因，成功卡可正常预览与下载 |
| 译文未确认 | `FACT_TRANSLATION_UNCONFIRMED` 风险提示条 + 直达 `/products/:productId?tab=translations&fromProjectId=:projectId` 按钮 |
| 授权失效 | 提交报 `TALENT_LICENSE_*` 时按码提示原因并刷新授权列表 |
| AI 标识拦截 | `AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION` / `AI_DISCLOSURE_ACK_REQUIRED` 聚焦 AI 标识区块并说明原因 |
| 开关关闭 | 隐藏入口；直访 `/projects/:projectId/locales` 返回 404 |

## 5. 错误码映射（一律按 `code` 映射，禁止显示英文 `detail`）

完整复用规格 14 第 4 节全部 `TALENT_LICENSE_*`、`AVATAR_DUBBING_NOT_ENABLED` 与通用码，并补充：
- `DERIVE_LOCALE_SAME_AS_SOURCE`（422）：目标语言必须与源项目语言不同 / Target locale must differ from source project locale.
- `LOCALE_NOT_SUPPORTED`（422）：当前目标语言暂未开放，仅支持中文（zh-CN）和英文（en-US） / Only zh-CN and en-US are supported.
- `FACT_TRANSLATION_UNCONFIRMED`（422）：目标语言卖点译文尚未经过人工确认，请先前往卖点翻译页确认后再派生 / Human confirmation is required for target-locale selling-point translations before deriving.
- `AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION`（422）：目标地区 CN 强制显示 AI 生成角标，不可关闭 / Visible AI badge is mandatory for region CN and cannot be turned off.
- `AI_DISCLOSURE_ACK_REQUIRED`（422）：关闭非 CN 地区的 AI 生成角标前，必须确认自行承担披露责任 / Acknowledge disclosure responsibility before disabling the visible AI badge.
- `VIDEO_PROJECT_NOT_FOUND`（404）：未找到源视频项目 / Source video project not found.

## 6. 中英文文案表（零省略号、零内部 ID、零供应商名）

| 位置 | 中文 | English |
| --- | --- | --- |
| 页面标题 | 外语配音派生 | Locale derivation |
| 返回链接 | 返回项目工作区 | Back to workspace |
| 派生模式 | 仅配音 / 配音与口型同步 | Dub only / Dub with lip sync |
| 预估按钮 | 预估点数 | Estimate credits |
| 提交按钮 | 创建外语配音版 | Derive locale version |
| 去确认译文 | 前往确认卖点译文 | Review translations |
| 子项目列表标题 | 已派生的语言版本 | Derived locale versions |
| 部分失败汇总 | 已完成 {done} 个，失败 {failed} 个 | {done} completed, {failed} failed |
| 预览 / 下载 | 预览成片 / 下载成片 | Preview / Download |
| 空状态标题 | 还没有外语配音版本 | No derived locale versions yet |
| 轮询提示 | 派生状态每 4 秒自动刷新 | Status refreshes automatically every 4 seconds |

## 7. 键盘、读屏与组件复用

- **键盘操作**：目标语言（`CustomSelect`）→ 目标地区（`CustomSelect`）→ 派生模式（`SegmentedControl` 方向键）→ 授权音色/形象（`CustomSelect`）→ AI 标识控制（详见规格 17）→ 预估 / 创建按钮 → 子项目预览（`VideoPlayer` 键盘操作）与下载按钮。
- **读屏要求**：状态汇总与轮询结果使用 `aria-live="polite"`（避免过度打断）；错误横幅使用 `role="alert"`；子项目状态变化播报清晰文案；下载与预览按钮含目标语言标签（如「下载 en-US 成片」）。
- **组件复用**：复用 `Card`、`SurfaceWell`、`SegmentedControl`、`CustomSelect`、`CreditEstimateBar`、`ProgressBar`、`VideoPlayer`、`ConfirmDialog`、`StatusBadge`、`NeutralBadge`、`RiskBadge`、`SkeletonCard`、`EmptyStateBlock`、`PrimaryButton`、`SecondaryButton`，**零新增共享 UI 组件**。模块置于 `src/features/locales/`。
