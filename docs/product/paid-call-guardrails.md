# 付费调用护栏

> 更新日期：2026-12-26  
> 状态：项目级用量上限、单事务原子预占、`0` 严格禁止语义、明确拒绝/未扣费对账返还、预算查询 API、前端用量面板、点数账本与版本化合成价卡（[ADR 0016](../adr/0016-points-ledger-versioned-pricing-and-budget-attribution.md)）及全局付费急停开关 **`REM_PAID_CALLS_ENABLED`**（M3-5）已实现。Wave-4 真实扣费开关 `REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED` 保持默认 **`false`**。

## 1. 目标

在真实 provider 调用前限制单个视频项目的付费用量，避免重试、误配置或重复运行把额度跑飞：

- 限制图像张数、视频秒数、TTS 字符数和付费提交次数。
- 预算按用量单位计算，不编造货币金额。`estimated_cost` 仍为 `null`。
- 预算事实来自 PostgreSQL 的 append-only `video_project_events`，不读 Redis 或 Celery 结果。
- 已提交或已恢复的任务不重复计数。
- 只做项目级上限，不做项目级金额分摊。

## 2. 默认上限

| 配置 | 默认值 | 0 的含义 |
| --- | --- | --- |
| `REM_VIDEO_PROJECT_BUDGET_MAX_IMAGES` | 4 张 | 严格禁止图像付费调用 |
| `REM_VIDEO_PROJECT_BUDGET_MAX_VIDEO_SECONDS` | 30 秒 | 严格禁止视频付费调用 |
| `REM_VIDEO_PROJECT_BUDGET_MAX_TTS_CHARACTERS` | 2000 字符 | 严格禁止 TTS 付费调用 |
| `REM_VIDEO_PROJECT_BUDGET_MAX_PAID_SUBMITS` | 6 次 | 严格禁止任何付费提交 |

未设置或空字符串时使用默认值；显式设置 `0` 会被保留并严格阻断对应调用。上限在 `Settings` 中校验为非负数。Docker Compose 和 `.env.example` 已暴露同名 `REM_*` 变量。

## 3. 检查点与错误码

预算检查与 attempt 预占通过 `reserve_{video,image,tts}_submit` 在**同一数据库事务**（`FOR UPDATE` 行锁 + 部分唯一索引）内完成：

- 图像任务：先查 `image_submitted`（resume），再查未对账 attempt/legacy 事件，再全量计算 `usage_from_events` 并校验预算，最后原子写入 attempt 与 `video.project.image_submit_attempted`。
- 视频任务：先查 `video_submitted`（resume），再查未对账 attempt/legacy 事件，再全量计算 `usage_from_events` 并校验预算，最后原子写入 attempt 与 `video.project.video_submit_attempted`。
- TTS：先查 `tts_completed`（cache），再按 `input_digest` 查未对账 attempt/legacy 事件，再全量计算 `usage_from_events` 并校验预算，最后原子写入 attempt 与 `video.project.tts_submit_attempted`。
- 同步图像 provider：调用 `generate` 之前校验预算。

稳定错误码：

```text
BUDGET_IMAGE_LIMIT
BUDGET_VIDEO_SECONDS_LIMIT
BUDGET_TTS_CHARACTERS_LIMIT
BUDGET_PAID_SUBMIT_LIMIT
```

命中上限时返回 `StepBlocked`，不会调用 provider。已提交任务仍可恢复和轮询，因为恢复路径不经过新的预算提交检查。

## 4. 用量来源

`usage_from_events` 从 provider 事件汇总：

- `provider_completed` 的 `units.images`、`units.seconds`、`units.characters`。
- `*_submit_attempted` 事件计数为付费提交次数。
- `video.project.submit_rejected`（`charged: false`，明确未受理的 4xx/业务拒绝）以及 `video.project.submit_reconciled`（`resolution: "confirm_not_charged"`，人工确认未扣费）各自返还 1 次 `paid_submits`（下限为 0）。
- 恢复执行的图像回执 `resumed=true` 且 `units` 为空，不重复计图像张数。
- `image_submitted`、`video_submitted` 和 `tts_completed` 不作为用量来源，避免与 `provider_completed` 双计。

## 5. API 与前端

```text
GET /api/v1/video-projects/{id}/budget
```

返回：

```json
{
  "usage": {"images": 1, "video_seconds": 6.03, "tts_characters": 40, "paid_submits": 3},
  "limits": {"images": 4, "video_seconds": 30, "tts_characters": 2000, "paid_submits": 6},
  "remaining": {"images": 3, "video_seconds": 23.97, "tts_characters": 1960, "paid_submits": 3},
  "exhausted": false
}
```

`remaining` 中 `0.0` 表示额度已用尽或配置上限为 `0`（严格禁止）。`exhausted=true` 表示至少一项剩余为 0。项目页显示四项用量和上限，并在耗尽时提示新付费调用会被拒绝。

## 6. 验证

单元测试覆盖：

- 事件汇总、恢复执行不重复计数、未受理/人工确认未扣费返还 `paid_submits`（下限 0）。
- 图像、视频、TTS 和付费提交上限。
- `0` 值严格禁止对应付费调用；未设置或空字符串回落默认值。
- 恢复图像任务不因预算被阻塞。

PostgreSQL 集成与并发测试覆盖 `/budget` 对真实事件的汇总、`reserve_*` 原子互斥与 10 并发 worker 防双提。

## 7. 全局付费急停开关（M3-5）

与项目级硬顶（本页 §2）及商业扣费锁 `REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED`（默认 `false`）物理独立：

- **环境变量基线**：`REM_PAID_CALLS_ENABLED`（默认 `true`）。置为 `false` 时所有新出站付费提交一律被拦截。
- **运行期 Redis 覆盖键**：`REM_PAID_CALLS_REDIS_KEY`（默认 `rem:ops:paid_calls_enabled`）。可通过 `python -m app.application.paid_calls_guard disable|enable|clear|status` 秒级切换，无需重启容器。
- **阻断行为**：触发时 `ensure_paid_calls_enabled()` 抛出 `StepBlocked`，稳定错误码为 `PAID_CALLS_DISABLED`（HTTP 映射为 `503`），并在 Redis 不可达时按 `0.2s` 超时回退至环境变量基线。
- **告警规则**：`SvAgentPaidCallsKillSwitchActive`（`sv_agent_paid_calls_enabled == 0` 持续 `30s`）。
  > 已知观测缺口（W5-V2 `V2-OBS-01`）：`apps/api/app/api/metrics.py` 当前在 `/metrics` 抓取时只同步环境变量 `settings.paid_calls_enabled`，未读取 Redis 覆盖键；仅运行期改写 Redis 键而无 `provider_settings` 查询时，该告警不会自动触发，运维需结合 `paid_calls_guard status` 复核。

护栏只限制用量，不证明 provider 实际扣费；费用仍以腾讯云账单为准。账单是月度产品汇总，不是项目级归因。
