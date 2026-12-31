# 页面规格 11｜一键多尺寸派生抽屉

> 入口位置：`/projects/:projectId` 成片交付区（`FinalDeliverySection.tsx`）新增单一入口按钮「生成多尺寸」 · 抽屉实现：`features/projects/workspace/components/MultiAspectDrawer.tsx`（独立新文件，不改镜头卡片与状态映射，避让并行会话 `FACC-FIX-R2`）
> 开关门控：`feature_flags.multi_aspect_ratio`（为 `false` 时不渲染入口按钮）
> 依据：[ADR 0028](../../../../adr/0028-batch-variants-aspect-ratios-and-tenant-quotas.md)、[OpenAPI 契约 §13](../../api-contract.openapi.yaml)

## 1. 区块划分与数据来源

| 区块 | 内容与规则 | 接口 / 字段 / 请求头 |
| --- | --- | --- |
| 入口按钮 | 在成片区工具栏插入「生成多尺寸」次级按钮；当成片未就绪或被拦截（`isDeliveryBlocked`）时禁用并说明原因；当 `feature_flags.multi_aspect_ratio !== true` 时不渲染 | 读取 `GET /api/v1/studio/metadata` 的 `feature_flags.multi_aspect_ratio` |
| 目标尺寸选择区 | 仅展示与源项目不同的 2 种尺寸（源为 `9:16` 则可选 `16:9` / `1:1`），用 `CustomCheckbox` 多选 1～2 个 | `DeriveAspectRatiosInput.target_aspect_ratios`（1～2 项） |
| 派生模式与裁切锚点 | `SegmentedControl` 选择 `crop_reframe`（智能裁切重排，默认）或 `regenerate`（按目标画幅重生成）；仅 `crop_reframe` 模式显示裁切锚点选择（`center` 居中 / `top` 靠上 / `bottom` 靠下） | `mode`: `"crop_reframe" \| "regenerate"`；`crop_anchor`: `"center" \| "top" \| "bottom"` |
| 提交前预估区 | **`regenerate` 模式**：调用 `POST /api/v1/credits/estimate`（`include_voiceover: false`，带 `X-CSRF-Token`）展示总点数与当前余额（千分位 + 暂定标记）；**`crop_reframe` 模式**：契约暂未提供提交前单独估价接口，显示「按服务端暂定价计费，提交后显示精确预估」+ 当前可用余额（来自 `GET /api/v1/credits/balance`），**前端不写死任何价格数字** | `POST /api/v1/credits/estimate`；`GET /api/v1/credits/balance` |
| 提交与结果跟踪区 | `crop_reframe` 提交前弹出二次确认层，明确写明「提交后立即开始派生，按服务端价格扣点，提交后显示精确点数」并展示当前可用余额，用户确认后才 POST；提交调用 `POST /api/v1/studio/video-projects/{project_id}/derive-aspect-ratios`（**必须带 `X-CSRF-Token` + `Idempotency-Key`**，重试复用同一键）；提交后显示 API 返回的 `total_estimated_credits` 与每个子项目 `estimated_credits`；将派生子项目 UUID 列表按父项目 ID 存入 `sessionStorage`（仅非敏感 UUID，**绝不存任何令牌**），读取时逐个校验接口，返回 404/403 自动剔除 | 轮询 `GET /api/v1/studio/video-projects/{childProjectId}` 至终态 |
| 子项目预览与下载区 | 子项目完成后，内嵌 `AuthorizedWorkspacePlayer` 预览成片（通过资源票据授权，零对象存储直链），提供「下载成片」与「打开子项目」链接；遇 `409 ARTIFACT_WAIVED_NOT_DELIVERABLE` 阻止下载并提示原因 | 复用工作区授权下载与播放器能力（`workspaceApi.authorizeResourcePath` + `probeAuthorizedResource`） |

## 2. 全部状态矩阵

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 余额或预估请求期间显示轻骨架；派生进行中每个子项目卡显示进度徽章与「同步中」说明 |
| 空 | 尚未生成多尺寸子项目时显示表单引导「选择 1 到 2 个目标尺寸即可生成适配不同画幅的新版本」 |
| 错误 | 覆盖 `ASPECT_SOURCE_NOT_READY`（源成片未完成）、`SOURCE_CLIPS_UNAVAILABLE`（缺少原始无字幕镜头）、`ARTIFACT_WAIVED_NOT_DELIVERABLE`（源成片已豁免/冻结不可派生）、`ASPECT_DERIVATION_FAILED`（派生失败，预扣已释放）；配额超限统一显示 `QuotaExceededAlert` |
| 部分失败 | 当一次请求派生 2 个尺寸而其中 1 个失败时，成功子项目正常保留预览与下载，失败子项目单独标红并说明原因 |
| 暂停 / 等待对账 | 子项目若处于 `reconciling`，显示「等待对账，冻结点数不会重复扣费」 |
| 已取消 | 子项目若被取消，显示中性「已取消」徽章并禁用下载 |
| 无权限 | `403` 时显示无权派生说明，禁用提交 |
| 功能关闭 | `multi_aspect_ratio` 为 `false` 时不渲染入口按钮，抽屉不挂载 |
| 未知状态 | 子项目遇未知状态显示中性「处理中」并记录 `console.warn` |

## 3. 中英文文案表（零省略号、零价格硬编码）

| 位置 | 中文 | English |
| --- | --- | --- |
| 入口按钮 | 生成多尺寸 | Generate aspect ratios |
| 抽屉标题 | 生成多尺寸版本 | Derive aspect ratios |
| 模式标签 | 智能裁切重排 / 按目标画幅重生成 | Smart reframe / Regenerate |
| 裁切锚点 | 居中 / 靠上 / 靠下 | Center / Top / Bottom |
| 裁切预估说明 | 当前模式按服务端暂定价计费，提交后显示精确预估 | Charged at server provisional rate; exact estimate shown after submitting |
| 余额不足提示 | 当前可用余额不足以完成本次派生 | Insufficient balance for this derivation |
| 提交按钮 | 开始派生 | Start derivation |
| 派生结果区标题 | 已派生的尺寸版本 | Derived versions |
| 下载 / 打开子项目 | 下载成片 / 打开子项目 | Download video / Open child project |
| 源成片不可派生 | 源成片尚未就绪或已被冻结，暂时无法派生 | Source video is not ready or is frozen and cannot be derived |

## 4. 键盘、读屏与组件复用

- **抽屉形态**：右侧 `400px`（`max-w-full` 适配 `1024px` 视口）抽屉，`role="dialog"`、`aria-modal="true"`、`aria-labelledby`。
- **焦点管理**：打开抽屉时焦点移至首个可选尺寸复选框；`Tab` 焦点陷阱在抽屉内循环；按 `Escape` 或点击关闭按钮关闭抽屉，焦点归还「生成多尺寸」触发按钮。
- **组件复用**：复用 `CustomCheckbox`、`SegmentedControl`、`PrimaryButton`、`SecondaryButton`、`StatusBadge`、`NeutralBadge`、`RiskBadge`、`SurfaceWell`、`CreditEstimateBar`、`AuthorizedWorkspacePlayer`，**零新增共享 UI 组件**。
