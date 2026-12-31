# 页面规格 12｜租户配额卡片与全局超限提示

> 入口位置：`/billing` 页面新增「并发与额度上限」卡片（`features/billing/components/QuotaLimitsCard.tsx`） · 全局组件：`features/shared/quotaErrors.ts` 与 `features/shared/QuotaExceededAlert.tsx`
> 开关门控：配额卡片受 `feature_flags.batch_variants` 控制；**配额超限提示不受任何功能开关限制**（任何接口返回超限代码时均生效）
> 依据：[ADR 0028](../../../../adr/0028-batch-variants-aspect-ratios-and-tenant-quotas.md)、[OpenAPI 契约 §13](../../api-contract.openapi.yaml)、后端 `tenant_quotas.py` 与 `error_codes.py`

## 1. 配额卡片区块与数据来源（`/billing`）

| 指标项 | 字段（`GET /api/v1/studio/quotas`） | 展示形式与恢复规则 |
| --- | --- | --- |
| 今日点数用量 | `daily_credits_used` / `daily_credit_limit` | `ProgressBar` + 千分位数值 + 按 `quota_timezone` 提示「次日 00:00 重置」 |
| 本月点数用量 | `monthly_credits_used` / `monthly_credit_limit` | `ProgressBar` + 千分位数值 + 按 `quota_timezone` 提示「下月 1 日 00:00 重置」 |
| 单次运行上限 | `single_run_credit_limit` | 单项指标卡（千分位点数；值为 0 时以风险态提示「已停用」） |
| 单批次点数上限 | `batch_credit_limit` | 单项指标卡（千分位点数） |
| 单批次最大变体数 | `max_variants_per_batch` | 单项指标卡（整数） |
| 并发项目数 | `active_concurrent_projects` / `max_concurrent_projects` | `ProgressBar` + 当前值/上限 |
| 并发镜头数 | `active_concurrent_shots` / `max_concurrent_shots` | `ProgressBar` + 当前值/上限 |
| 时区与策略来源 | `quota_timezone`、`policy_source` | 展示时区说明与中性徽章（「默认配额」或「团队定制配额」，不显示内部枚举值） |

> 视觉配额红线：`ProgressBar` 正常态使用钢蓝（`#628BB8`），仅当用量达到或超过上限（或 `limit === 0`）时切换珊瑚风险态（`#E88373` / `#C24838`），面积严格控制在 `< 3%`。

## 2. 后端核实的全部配额错误码矩阵（7 个新码 + 2 个旧码映射）

> 以下 HTTP 状态与触发接口均在基线 `f901d6209d9647d9b40549e7606fb63778d68b71` 的 `apps/api/app/application/tenant_quotas.py`、`apps/api/app/domain/sage_contracts/error_codes.py`、`studio_batches.py`、`viral_replication.py`、`studio_storyboards.py`、`studio.py`、`studio_limits.py` 与 `video_projects.py` 中逐行核实。

| 错误码 | 映射目标 | HTTP | 出现接口 / 调用点 | 恢复时间（按 `quota_timezone`） | 提示内容（哪一项 + 何时恢复 + 能做什么） |
| --- | --- | --- | --- | --- | --- |
| `QUOTA_DAILY_CREDITS_EXCEEDED` | — | **429**（带 `Retry-After`） | `POST /studio/batches/estimate`、`POST /studio/batches`、`POST /studio/batches/{id}/resume`、`POST /studio/video-projects/{id}/derive-aspect-ratios`、`POST /viral-replications/{id}/decompose`、`POST /viral-replications/{id}/adapt`、`POST /studio/storyboard-generations`、`POST /video-projects/{id}/run-next`、`video_shot_executor`（异步退回 `pending`） | 次日 `00:00`（`quota_timezone`） | **哪一项**：今日点数上限；**何时恢复**：按 `quota_timezone` 计算的次日零点（有 `Retry-After` 时同步展示参考倒计时）；**能做什么**：明日再试、调低规格或联系管理员调整配额 |
| `QUOTA_MONTHLY_CREDITS_EXCEEDED` | — | **429**（带 `Retry-After`） | 同上全链路预扣与执行入口 | 下月 `1 日 00:00`（`quota_timezone`） | **哪一项**：本月点数上限；**何时恢复**：按 `quota_timezone` 计算的下月 1 日零点；**能做什么**：下月再试或联系管理员调整月度配额 |
| `QUOTA_SINGLE_RUN_CREDITS_EXCEEDED` | — | **429** | `tenant_quotas.enforce_credit_quotas`（非批量预扣）、`enforce_included_operation_quota`、`POST /studio/storyboard-generations`、`POST /viral-replications/{id}/decompose\|adapt`、`POST /studio/video-projects/{id}/derive-aspect-ratios`（单尺寸） | 无自动时间重置 | **哪一项**：单次运行点数上限；**何时恢复**：调整规格或管理员提高上限后立即恢复；**能做什么**：缩短时长/减少镜头数，或联系管理员调整单次上限 |
| `QUOTA_BATCH_CREDITS_EXCEEDED` | — | **429** | `POST /studio/batches/estimate`、`POST /studio/batches`、`POST /studio/video-projects/{id}/derive-aspect-ratios`（多尺寸） | 无自动时间重置 | **哪一项**：单批次点数上限；**何时恢复**：拆分批次或管理员提高上限后立即恢复；**能做什么**：减少变体数量、拆分为多个批次，或联系管理员调整 |
| `QUOTA_BATCH_VARIANTS_EXCEEDED` | — | **422** | `POST /studio/batches/estimate`、`POST /studio/batches` | 无自动时间重置 | **哪一项**：单批次最大变体数；**何时恢复**：调整变体数量后立即提交；**能做什么**：删减维度组合或拆成多个批次提交 |
| `QUOTA_CONCURRENT_SHOTS_EXCEEDED` | — | **429**（`Retry-After: 5`） | `video_shot_executor.py`（镜头进入 `generating` 前持锁检查，超限退回 `pending` 排队重排） | 约 5 秒后自动重试（部分镜头完成后释放槽位） | **哪一项**：并发生成镜头数上限；**何时恢复**：部分生成中镜头完成后自动释放；**能做什么**：无需重复提交，稍候系统自动续派 |
| `CONCURRENT_PROJECT_LIMIT_REACHED` | — | **429**（`Retry-After: 10`） | `POST /studio/video-projects/{id}/shots/generate-all`、`POST /studio/video-projects/{id}/shots/{shotId}/generate\|regenerate`、`POST /studio/video-projects/{id}/derive-aspect-ratios`、`POST /video-projects/{id}/run-next` | 现有项目完成后自动释放（`Retry-After` 约 10 秒可重试） | **哪一项**：并发运行项目数上限；**何时恢复**：至少一个进行中项目完成或取消后；**能做什么**：等待当前项目完成、取消不需要的项目或稍后重试 |
| `TENANT_MONTHLY_CREDIT_QUOTA_EXCEEDED`（旧码） | `QUOTA_MONTHLY_CREDITS_EXCEEDED` | **409** | `tenant_quotas.enforce_mcp_monthly_budget`（MCP 月预算历史码） | 下月 `1 日 00:00`（`quota_timezone`） | 映射到新项「本月点数上限」，提示下月 1 日零点恢复及联系管理员调整 |
| `SINGLE_RUN_CAP_EXCEEDED`（旧码） | `QUOTA_SINGLE_RUN_CREDITS_EXCEEDED` | **409** | `adapters/mcp/service.py`（单 Key 单次上限历史码） | 无自动时间重置 | 映射到新项「单次运行点数上限」，提示调整规格或在网页端发起/联系管理员调整 |

## 3. 恢复时间计算规则

- 给定 `quota_timezone`（缺省取 `GET /api/v1/studio/quotas` 返回值，若不可用则回退用户本地时区并标注）：
  - 日额度恢复时间：使用 `Intl.DateTimeFormat` 按 `quota_timezone` 取当前日期的次日 `00:00`（格式化为 `YYYY-MM-DD 00:00 (时区名)`）。
  - 月额度恢复时间：使用 `Intl.DateTimeFormat` 按 `quota_timezone` 取下月 `1 日 00:00`（格式化为 `YYYY-MM-DD 00:00 (时区名)`）。
  - 若响应含 `Retry-After` 且为正整数，可补充展示参考等待时间，不替代精确日历重置点。

## 4. 全部状态矩阵

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 卡片显示骨架占位（不显示假 0） |
| 空 | 新团队零用量时正常展示 `0 / 上限` 与重置说明 |
| 错误 | 配额接口失败时块内显示风险提示「暂时无法获取配额信息，请重试」+ 重试按钮，不显示假 0 |
| 部分失败 | 若 `/billing` 中余额或明细正常而配额接口失败，仅配额卡片局部提示重试，不影响余额三卡 |
| 达上限（超限） | 对应进度条切珊瑚风险色，并显示「已达上限」风险徽章与恢复时间说明 |
| 无权限 | `403` 时显示无权查看配额说明 |
| 功能关闭 | `batch_variants` 为 `false` 时隐藏 `/billing` 的配额卡片；但 `QuotaExceededAlert` 在任何页面遇上述 9 个错误码时仍正常渲染 |

## 5. 中英文文案表（零省略号、零内部 ID）

| 位置 | 中文 | English |
| --- | --- | --- |
| 卡片标题 | 并发与额度上限 | Concurrency & Quota Limits |
| 策略徽章 | 默认配额 / 团队定制配额 | Default policy / Workspace override |
| 指标名 | 今日点数 / 本月点数 / 单次上限 / 单批次上限 / 单批最大变体 / 并发项目 / 并发镜头 | Daily credits / Monthly credits / Single-run limit / Batch credit limit / Max batch variants / Concurrent projects / Concurrent shots |
| 重置说明（日） | 次日 00:00 重置 | Resets tomorrow at 00:00 |
| 重置说明（月） | 下月 1 日 00:00 重置 | Resets on the 1st of next month at 00:00 |
| 超限提示标题 | 已达到配额上限，本次未扣点 | Quota limit reached, no credits charged |
| 前往配额查看 | 查看用量与配额上限 | View usage and quota limits |
| 接口错误 | 暂时无法获取配额信息，请重试 | Unable to load quota limits right now. Please retry |

## 6. 键盘、读屏与组件复用

- `QuotaExceededAlert` 使用 `role="alert"` 保证读屏立即播报哪一项上限、何时恢复与可采取的操作。
- `ProgressBar` 必须带 `role="progressbar"`、`aria-valuenow`、`aria-valuemin="0"`、`aria-valuemax` 及可读 `aria-label`。
- **组件复用**：复用 `Card`、`CardHeader`、`CardTitle`、`CardContent`、`ProgressBar`、`StatusBadge`、`NeutralBadge`、`RiskBadge`、`SurfaceWell`、`SecondaryButton`、`SkeletonCard`，**零新增共享 UI 组件**。
