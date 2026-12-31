# 页面规格 14｜形象音色选择与数字人镜头

> 入口：项目工作区（`/projects/:projectId`）新增镜头与镜头详情抽屉、镜头卡片
> 开关门控：`feature_flags.avatar_dubbing`（为 `false` 或元数据加载失败时，**零入口渲染**；镜头卡片与抽屉均不展示镜头类型选择、形象音色选择及口型开关）
> 依据：[ADR 0029](../../../../adr/0029-avatar-licensing-and-multilingual-dubbing.md)、[OpenAPI 契约](../../api-contract.openapi.yaml)、`apps/api/app/api/routes/studio_avatar_dubbing.py`、`apps/api/app/api/routes/studio.py`、`apps/api/app/application/talent_rights.py`、`apps/api/app/domain/video/avatar_rights.py`
> 编号说明：因 `pages/13-embed.md` 已由 F5 占用，本组 F6 页面规格依次编号为 `14`–`17`。

## 1. 区块划分与数据来源

| 区块 | 位置 | 内容与规则 | 接口 / 字段 / 请求头 |
| --- | --- | --- | --- |
| 镜头类型标签 | 镜头卡片（`StoryboardCard`）& 抽屉头部 | `standard_gen` 不占额外强调色（中性徽章「普通生成」）；`avatar_talking_head`（钢蓝徽章「数字人口播」）；`product_holding_live`（钢蓝徽章「手持商品直播」）。仅在 `avatar_dubbing` 开启时渲染 | W4-FIX2 补齐 `ShotOutput` 回显的 `shot_kind`、`avatar_asset_id`、`avatar_owner_scope`、`voice_asset_id`、`voice_owner_scope`、`locale`、`target_region`、`lip_sync_enabled` |
| 镜头类型与语言地区设置 | 镜头详情抽屉（`ShotDetailDrawer`）及新增镜头表单 | `CustomSelect` 选择 `shot_kind`（`standard_gen` / `avatar_talking_head` / `product_holding_live`）、`locale`（**仅** `zh-CN` / `en-US`）、`target_region`（ISO-3166-1 alpha-2 代码或 `GLOBAL`，选用形象或授权音色时必填）；`CustomCheckbox` 控制 `lip_sync_enabled`（口型同步）。零原生 `<select>` / `<input type="checkbox">` | `POST /api/v1/video-projects/{project_id}/shots`、`PATCH /api/v1/video-projects/{project_id}/shots/{shot_id}`（均带 `X-CSRF-Token`） |
| 已授权形象选择器 | 镜头详情抽屉内（仅当 `shot_kind !== "standard_gen"` 时显示） | 调用 `GET /api/v1/studio/talent-assets?subject_type=avatar_likeness&locale=...&region=...&shot_kind=...`。前端二次过滤确保**只列出可用项**：`review_status === "approved"`、`rights_status === "authorized"`、未过期（`rights_expires_at` 为空或大于当前时间）、`allowed_regions` 含 `GLOBAL` 或当前 `target_region`、`allowed_shot_kinds` 含当前 `shot_kind`、`supported_locales` 含当前 `locale`。每项显示：`display_label`、授权地区、到期时间（ISO `YYYY-MM-DD`，无期限显示「长期有效」）。**不可用项直接不出现在列表中，不显示灰置占位项** | `GET /api/v1/studio/talent-assets`（返回 `items[]`、`supported_locales`、`tenant_upload_enabled`） |
| 已授权音色选择器 | 镜头详情抽屉内（当 `shot_kind !== "standard_gen"` 或 `lip_sync_enabled === true` 时显示） | 同上过滤逻辑，`subject_type=voice`。`tenant_upload_enabled` 恒为 `false`：**不做任何上传肖像或声音克隆入口**。本期后端无预览地址：**不做试看/试听按钮**（在交接单列为后续项） | 同上 |
| 授权提示边界 | 形象/音色选择器下方 | **不展示 `avatar-rights-v1` 法律承诺草稿正文，也不自编承诺文案**；只展示所选资产的授权地区与到期时间（如「授权地区：CN、US · 到期：2027-12-31」） | `allowed_regions`、`rights_expires_at` |
| 单镜点数预估条 | 抽屉底部操作栏（保存/生成前） | 复用 `CreditEstimateBar`。调用 W4-FIX2 扩展的 `POST /api/v1/credits/estimate` 传 `shot_specs: [{ duration_seconds, shot_kind, lip_sync_enabled }]`。千分位显示，`provisional` 为真必显「暂定」，**不显示 `price_card_version`**，前端不写死任何价格 | `POST /api/v1/credits/estimate`（`X-CSRF-Token`） |
| 生成 / 重生成 / 生成全部 / 合成 | 沿用工作区现有操作流程 | 写请求全部带 `X-CSRF-Token` 和 `Idempotency-Key`；同一次提交重试复用同一个键，成功后清空 | `POST .../shots/{shot_id}/generate`、`.../regenerate`、`.../shots/generate-all`、`.../assemble` |

## 2. 后端核实枚举与约束

### 2.1 `shot_kind`（`apps/api/app/api/routes/studio.py:547-549`）

| 后端值 | 中文标签 | English label | 徽章语义 |
| --- | --- | --- | --- |
| `standard_gen` | 普通生成 | Standard generation | `neutral` |
| `avatar_talking_head` | 数字人口播 | Avatar talking head | `steel`（`primary-soft` + `primary`） |
| `product_holding_live` | 手持商品直播 | Product holding live | `steel` |
| 未知值 | 处理中 | Processing | `neutral`（记录 `console.warn`，不崩溃） |

### 2.2 前端二次资格过滤条件（双重 fail-closed）

虽然服务端 `list_authorized_platform_assets` 已按 `review_status='approved'` 与 `rights_status='authorized'` 过滤，前端展示列表仍再次核验：
1. `review_status === "approved"`
2. `rights_status === "authorized"`
3. `rights_expires_at === null || new Date(rights_expires_at).getTime() > Date.now()`
4. `allowed_regions` 含 `"GLOBAL"` 或当前 `target_region`（大小写归一）
5. `allowed_shot_kinds.length === 0 || allowed_shot_kinds.includes(shot_kind)`
6. `supported_locales.length === 0 || supported_locales.includes(locale)`

### 2.3 `tenant_upload_enabled` 与授权文案边界

- `tenant_upload_enabled` 后端固定返回 `false`；界面零上传按钮、零声音克隆入口。
- `avatar-rights-v1` 在后端标为 `pending_owner_approval`；界面**禁止**渲染其法律正文。

## 3. 全部状态矩阵

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 形象/音色选择器展示骨架行（`SkeletonCard` 轻量行占位），提交按钮暂不可点 |
| 空（无可用形象/音色） | 下拉触发器禁用或展开区展示明确原因：`target_region` 未填时提示「请先选择目标地区以筛选可用形象/音色」；已填但无匹配项时提示「该地区与语言暂无可用形象」或「该地区与语言暂无可用音色」，并附「更换地区或语言」操作提示 |
| 错误（接口失败） | 珊瑚风险提示条（`role="alert"`），保留当前抽屉编辑草稿，提供重试按钮；**不直接显示后端英文 `detail`** |
| 无权限（403） | 显示无权限说明，引导联系管理员或切换团队 |
| 功能关闭 | `feature_flags.avatar_dubbing !== true` 时不渲染镜头类型徽章、选择器、口型开关，也不发起 `talent-assets` 请求 |
| 已选形象授权失效（提交报 `TALENT_LICENSE_*`） | 若已保存的镜头引用资产在后续过期、被吊销或地区不符，提交/生成时在抽屉顶部显示珊瑚风险条，按精确错误码说明原因并引导「重新选择可用形象/音色」或「调整目标地区」 |
| 目标地区缺失或非法 | `TALENT_LICENSE_REGION_REQUIRED` 聚焦地区选择器；`TALENT_LICENSE_REGION_INVALID` 提示仅支持 ISO 两位代码（如 `CN`、`US`）或 `GLOBAL` |
| 翻译未确认 / 服务商故障 / 限流 / 余额不足 / 配额超限 | 按第 4 节错误码表逐一映射为可行动中英文提示；配额码复用 `QuotaExceededAlert` |

## 4. 错误码映射（本模块及通用码，一律按 `code` 映射，禁止显示英文 `detail`）

| 错误码 | 核实 HTTP 状态 | 中文提示 | English message |
| --- | --- | --- | --- |
| `AVATAR_DUBBING_NOT_ENABLED` | 404（`error_codes.py` 默认 422） | 数字人与多语言配音功能当前未开启。 | Avatar and multilingual dubbing is currently disabled. |
| `TALENT_LICENSE_NOT_FOUND` | 404 | 未找到对应的已授权形象或音色，请刷新列表后重新选择。 | The selected avatar or voice could not be found. Refresh the list and select another option. |
| `TALENT_LICENSE_NOT_AUTHORIZED` | 422 | 所选形象或音色尚未通过合规审核或当前未获授权，请更换其他可用资产。 | The selected avatar or voice is not approved or authorized. Choose another eligible asset. |
| `TALENT_LICENSE_EXPIRED` | 422 | 所选形象或音色的授权已过期或尚未生效，请重新选择有效资产。 | Authorization for the selected avatar or voice has expired or is not yet active. Select another asset. |
| `TALENT_LICENSE_REGION_REQUIRED` | 422 | 使用数字人形象或授权音色时必须先选择目标地区。 | Target region is required when using a licensed avatar or voice. |
| `TALENT_LICENSE_REGION_INVALID` | 422 | 目标地区格式无效，请使用两位国家代码（如 CN、US）或 GLOBAL。 | Target region must be an ISO two-letter code (such as CN or US) or GLOBAL. |
| `TALENT_LICENSE_REGION_RESTRICTED` | 422 | 所选形象或音色未获当前目标地区授权，请更换资产或调整地区。 | The selected avatar or voice is not licensed for this target region. Choose another asset or region. |
| `TALENT_LICENSE_SUBJECT_MISMATCH` | 422 | 所选资产类型不匹配（形象与音色不可混用），请重新选择。 | Asset type mismatch: avatars and voices cannot be used interchangeably. Select again. |
| `TALENT_LICENSE_SCOPE_MISMATCH` | 422 | 所选形象或音色未授权用于当前镜头类型或语言，请更换资产或调整配置。 | The selected avatar or voice is not licensed for this shot type or locale. Adjust your selection. |
| `TENANT_TALENT_UPLOAD_DISABLED` | 422 | 当前不支持上传自定义肖像或声音，请选用平台已授权资产。 | Custom avatar and voice uploads are disabled. Select a platform-licensed asset. |
| `AVATAR_PROVIDER_ERROR` | 502 | 数字人或口型服务暂时不可用，请稍后重试。 | The avatar or lip-sync service is temporarily unavailable. Try again later. |
| `RATE_LIMITED` | 429 | 请求过于频繁，请稍候再试。 | Too many requests. Please wait a moment and try again. |
| `IDEMPOTENCY_CONFLICT` | 409 | 该操作正在处理中或请求参数已变化，请勿重复提交，稍后刷新查看。 | This request is already in progress or its parameters changed. Avoid duplicate submits and refresh. |
| `INSUFFICIENT_CREDITS` | 409 | 当前点数余额不足，本次未扣除点数，请充值后重试。 | Insufficient credits. No credits were charged; top up and try again. |
| `QUOTA_*` / `CONCURRENT_PROJECT_LIMIT_REACHED` | 429 / 422 / 409 | 统一复用 `QuotaExceededAlert` / `quotaErrors.ts` 映射（含恢复时间） | Reuse `QuotaExceededAlert` / `quotaErrors.ts` mapping |

## 5. 中英文文案表（零省略号、零内部 ID、零供应商名、零价格字面量）

| 位置 | 中文 | English |
| --- | --- | --- |
| 镜头类型标签 | 镜头类型 | Shot type |
| 口型开关 | 启用口型同步 | Enable lip sync |
| 语言 / 地区 | 语言 / 目标地区 | Locale / Target region |
| 选择形象 / 音色 | 授权形象 / 授权音色 | Licensed avatar / Licensed voice |
| 授权元信息 | 授权地区：{regions} · 到期：{date} | Regions: {regions} · Expires: {date} |
| 长期有效 | 长期有效 | No expiration |
| 地区未填提示 | 请先选择目标地区，以筛选可用资产 | Select a target region to filter eligible assets |
| 空列表（形象） | 该地区与语言暂无可用形象 | No eligible avatars for this region and locale |
| 空列表（音色） | 该地区与语言暂无可用音色 | No eligible voices for this region and locale |
| 无预览说明 | 当前暂不提供形象与音色试看试听 | Asset preview is not available in this release |
| 暂定标签 | 暂定 | Provisional |
| 错误重试 | 重试 | Retry |

## 6. 键盘、读屏与组件复用

- **键盘操作**：抽屉内焦点顺序为 标题关闭按钮 → 镜头类型（`CustomSelect` 上下键/`Enter`/`Escape`）→ 语言/地区（`CustomSelect`）→ 形象/音色选择器（`CustomSelect`）→ 口型同步（`CustomCheckbox` `Space` 切换）→ 原有分镜编辑字段 → 底部保存/生成按钮。抽屉 `Escape` 关闭并归还焦点至触发镜头卡。
- **读屏要求**：错误条使用 `role="alert"`；空列表原因使用 `role="status"` 与 `aria-live="polite"`；`CustomCheckbox` 关联口型说明；到期时间以 ISO `YYYY-MM-DD` 读出；授权元信息不得出现 `provider_catalog_ref` 或内部 UUID。
- **组件复用**：全部复用 `src/components/ui/` 既有组件（`CustomSelect`、`CustomCheckbox`、`StatusBadge`、`NeutralBadge`、`RiskBadge`、`SurfaceWell`、`CreditEstimateBar`、`SkeletonCard`、`PrimaryButton`、`SecondaryButton`），**零新增共享 UI 组件**。数字人相关组件置于 `src/features/talent/components/`。
