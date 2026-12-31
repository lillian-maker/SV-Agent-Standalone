# 页面规格 10｜批量多版本

> 路由：`/batches`、`/batches/:batchId` · 创作入口：`/create` 批量开关 · 二级入口：`/projects` 二级标签
> 开关门控：`feature_flags.batch_variants`（为 `false` 或元数据加载失败时，**零入口渲染**，直接访问 `/batches` 或 `/batches/:batchId` 返回 **404**，不暴露「即将推出」）
> 依据：[ADR 0028](../../../../adr/0028-batch-variants-aspect-ratios-and-tenant-quotas.md)、[OpenAPI 契约 §13](../../api-contract.openapi.yaml)

## 1. 区块划分与数据来源

| 区块 | 所在页面 | 内容与规则 | 接口 / 字段 / 请求头 |
| --- | --- | --- | --- |
| 批量开关与矩阵配置区 | `/create`（仅在非「参考视频」标签时显示） | 使用 `CustomCheckbox` 开启「批量生成多版本」；选择已有商品（`CustomSelect`）并加载已确认/锁定卖点；设置变化维度：`hooks`（开头文案列表）、`fact_subsets`（卖点组合勾选）、`styles`（风格标签）、`aspect_ratios`（画幅多选）；显示展开后的变体数量（最多 100 个，超过提示调整） | 复用商品列表与详情接口；`POST /api/v1/studio/batches/estimate`（**必须带 `X-CSRF-Token`**）；提交 `POST /api/v1/studio/batches`（**必须带 `X-CSRF-Token` + `Idempotency-Key`**，重试复用同一键） |
| 批次级预估条 | `/create` 批量模式 | 显示总点数 `estimated_credits`、每变体平均点数（`Math.round(estimated_credits / variant_count)`，标注「均摊参考」）、未共享原价 `gross_credits_without_sharing`、共享节省 `shared_savings_credits`；`provisional` 为真标「暂定」；**不显示 `price_card_version`**；`sufficient_balance === false` 提前提示「余额不够跑完整批」；`sufficient_balance === null` 显示「暂时无法获取余额」，**绝不当成 0** | `BatchEstimateOutput` |
| 批次列表 | `/batches` | `/projects` 二级标签切入；游标分页卡片（批次标题、状态徽章、变体数、已结算/预估点数、共享产物数、更新时间）；点击进入 `/batches/:batchId` | `GET /api/v1/studio/batches?cursor=...&limit=20` |
| 批次顶部摘要与操作条 | `/batches/:batchId` | 批次状态徽章、单连接 SSE 实时状态指示（已连接 / 重连中 / 已结束）；预估与已结算点数、共享节省提示；「取消整批」按钮（带 `ConfirmDialog` 二次确认）；当状态为 `paused_insufficient_credits` 时突出显示「继续生成」按钮 | `GET /api/v1/studio/batches/{batch_id}`；`POST .../cancel`（`X-CSRF-Token`）；`POST .../resume`（`X-CSRF-Token`）；**仅订阅 1 条** `GET /api/v1/studio/batches/{batch_id}/events/stream?after_sequence=N`（断线按服务端详情自愈） |
| 变体进度卡片区 | `/batches/:batchId` | 每个变体一张卡（标签、状态、画幅、已结算/预扣点数、成片就绪标记、进入工作区链接、对比勾选框）；**针对 100 个变体采用窗口化/分批渲染**，保证流畅滚动，不在列表页预加载视频流 | `BatchDetailOutput.variants[]` |
| 变体对比面板 | `/batches/:batchId` | 勾选 2～4 个变体打开对比面板（标签、状态、画幅、已结算点数、预扣点数、交付包就绪状态、快速打开 `/projects/:projectId`） | 客户端基于批次详情数据对比，零额外 SSE 连接 |

## 2. 后端核实枚举与事件流规则

### 2.1 批次状态（`BatchDetailOutput.status`）

| 后端值 | 中文标签 | English label | 徽章语义 | 说明 |
| --- | --- | --- | --- | --- |
| `pending` | 排队中 | Queued | `neutral` | 等待调度启动 |
| `running` | 生成中 | Running | `steel`（进行中） | 实时进度中 |
| `generating` | 生成中 | Running | `steel`（进行中） | 兼容别名映射 |
| `paused_insufficient_credits` | 余额不足已暂停 | Paused (insufficient credits) | `risk`（珊瑚） | 保留已完成产物，充值后点击继续 |
| `reconciling` | 等待对账 | Pending verification | `risk`（珊瑚） | 核实完成前冻结对应点数 |
| `cancelling` | 取消中 | Cancelling | `neutral` | 正在取消未开始任务 |
| `completed` | 已完成 | Completed | `success`（钢蓝） | 全部变体完成 |
| `partial_completed` | 部分完成 | Partially completed | `neutral` | 部分变体成功、部分失败或取消 |
| `failed` | 失败 | Failed | `risk`（珊瑚） | 全部失败 |
| `cancelled` | 已取消 | Cancelled | `neutral` | 已停止未执行任务 |
| 未知值 | 处理中 | Processing | `neutral` | 记录 `console.warn`，不崩溃 |

### 2.2 变体状态（`BatchVariantOutput.status`）

| 后端值 | 中文标签 | English label | 徽章语义 |
| --- | --- | --- | --- |
| `draft` | 排队中 | Queued | `neutral` |
| `running` | 生成中 | Running | `steel` |
| `awaiting_approval` / `awaiting_gate` | 待确认 | Awaiting review | `neutral` |
| `completed` | 已完成 | Completed | `success`（钢蓝） |
| `failed` | 失败 | Failed | `risk`（珊瑚） |
| `cancelled` | 已取消 | Cancelled | `neutral` |
| `reconciling` / `pending_reconciliation` | 等待对账 | Pending verification | `risk`（珊瑚） |
| `blocked` | 已受阻 | Blocked | `risk`（珊瑚） |
| 未知值 | 处理中 | Processing | `neutral`（并记 `console.warn`） |

### 2.3 单连接批次事件流规则（严格禁止按变体开流）

- 每打开一个批次详情页，**最多建立 1 条** `/api/v1/studio/batches/{batch_id}/events/stream?after_sequence=N` 连接（使用独立钩子 `src/features/batch/hooks/useBatchEventStream.ts`，不改动现有 `useProjectEventStream.ts`）。
- 绝不为单个变体打开 `/video-projects/{id}/events/stream`（租户并发 SSE 上限默认 5，批次最多 100 个变体）。
- 收到事件（`batch.created`、`batch.paused`、`batch.resumed`、`batch.cancelled`、`batch.completed`、`batch.partial_completed`、`batch.failed`）时记录最新 `sequence` 并刷新批次详情；断线后带 `after_sequence` 自动重连，重连期间及恢复时主动 `GET /api/v1/studio/batches/{batch_id}` 以服务端状态为准自愈。

## 3. 全部状态矩阵

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 列表与详情显示骨架卡；预估计算期间显示轻骨架并禁用提交 |
| 空 | 无批次时显示 `EmptyStateBlock`（「还没有批量任务」+「新建批量任务」）；无可用已确认卖点的商品提示前往 `/products` 确认卖点 |
| 错误 | 预估或创建失败显示风险条（`role="alert"`），保留维度配置不清空；配额超限交给 `QuotaExceededAlert` |
| 部分失败 | `partial_completed` 时顶部明确显示「部分完成（成功 X / 失败 Y / 已取消 Z）」，失败变体标红并可点击进入对应工作区排查 |
| 暂停 | `paused_insufficient_credits` 时顶部风险横幅说明「余额不足，已暂停剩余变体，已完成变体保留」，提供「继续生成」与「查看用量与点数」入口；恢复仍不足时给出明确错误 |
| 等待对账 | `reconciling` 时提示核实中且不重复扣费 |
| 已取消 | `cancelled` 时禁用取消与继续按钮，已结算与已退回状态按服务端字段展示 |
| 无权限 | `403` 时显示无权访问提示 |
| 功能关闭 | `batch_variants` 为 `false` 时不渲染 `/create` 批量开关和 `/projects` 二级标签；直接访问 `/batches*` 显示 404 |
| 余额未知 | `sufficient_balance === null` 时显示「暂时无法获取余额」，不显示为 0，也不阻止查看预估 |
| 未知状态 | 批次或变体遇未知状态显示中性「处理中」并记录 `console.warn` |

## 4. 中英文文案表（零省略号、零内部 ID、零价格硬编码）

| 位置 | 中文 | English |
| --- | --- | --- |
| 创作批量开关 | 批量生成多版本 | Generate batch variants |
| 列表标题 | 批量任务 | Batch runs |
| 变化维度 | 开头文案 / 卖点组合 / 风格 / 画面尺寸 | Hooks / Selling point sets / Styles / Aspect ratios |
| 预估项 | 预计总点数 / 每变体均摊 / 共享节省 | Estimated total / Avg per variant / Shared savings |
| 余额不足提示 | 余额不够跑完整批 | Insufficient balance to run the entire batch |
| 余额未知提示 | 暂时无法获取余额 | Unable to load balance right now |
| 暂停横幅 | 余额不足，批次已暂停，充值后可从断点继续 | Insufficient credits; batch paused and ready to resume after top-up |
| 操作按钮 | 提交批量任务 / 取消整批 / 继续生成 / 对比已选 | Start batch / Cancel batch / Resume batch / Compare selected |
| 取消确认标题 | 确认取消整个批次 | Cancel this entire batch |
| 取消确认说明 | 尚未开始执行的变体将取消并退回预扣点数，已在途任务将继续完成核对 | Pending variants will be cancelled and holds released; in-flight work finishes verification |
| 变体对比标题 | 变体对比 | Variant comparison |
| 实时流提示 | 实时进度（单连接） / 正在重新同步 | Live updates (single stream) / Resyncing status |

## 5. 键盘、读屏与组件复用

- **键盘顺序**：维度配置 → `CustomCheckbox`（`Space`）→ 预估条 → 提交按钮 → 批次操作按钮 → 变体卡勾选框（`Space`）→ 打开变体对比（`Escape` 关闭对比面板并归还焦点）。
- **读屏要求**：`batch.paused` / `batch.completed` / `batch.partial_completed` / `batch.failed` 经 `aria-live="polite"` 播报；金额均用 `Intl.NumberFormat(locale)` 格式化；100 个变体列表具备稳定区域标签 `aria-label` 与当前可见范围提示。
- **组件复用**：复用 `Card`、`SurfaceWell`、`SegmentedControl`、`CustomCheckbox`、`CustomSelect`、`PrimaryButton`、`SecondaryButton`、`StatusBadge`、`NeutralBadge`、`RiskBadge`、`ProgressBar`、`ConfirmDialog`、`EmptyStateBlock`、`SkeletonCard`、`StickyBar`、`DataTable`，**零新增共享 UI 组件**。批量专属组件位于 `src/features/batch/components/`。
