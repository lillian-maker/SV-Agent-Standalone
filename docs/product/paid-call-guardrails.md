# 付费调用护栏

> 更新日期：2026-11-08  
> 状态：项目级用量上限、提交前 fail closed、预算查询 API 和前端用量面板已实现。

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
| `REM_VIDEO_PROJECT_BUDGET_MAX_IMAGES` | 4 张 | 关闭图像上限 |
| `REM_VIDEO_PROJECT_BUDGET_MAX_VIDEO_SECONDS` | 30 秒 | 关闭视频秒数上限 |
| `REM_VIDEO_PROJECT_BUDGET_MAX_TTS_CHARACTERS` | 2000 字符 | 关闭 TTS 字符上限 |
| `REM_VIDEO_PROJECT_BUDGET_MAX_PAID_SUBMITS` | 6 次 | 关闭付费提交次数上限 |

上限在 `Settings` 中校验为非负数。Docker Compose 和 `.env.example` 已暴露同名 `REM_*` 变量。

## 3. 检查点与错误码

预算检查发生在付费调用之前：

- 图像任务：`image_submit_attempted` 检查之后、`record_image_submit_attempted` 之前。
- 视频任务：`video_submit_attempted` 检查之后、`record_submit_attempted` 之前。
- TTS：`tts_attempted` 检查之后、`record_tts_attempted` 之前。
- 同步图像 provider：调用 `generate` 之前；该路径没有任务 id，不新增提交次数。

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

`remaining=null` 表示该上限关闭。`exhausted=true` 表示至少一项剩余为 0。项目页显示四项用量和上限，并在耗尽时提示新付费调用会被拒绝。

## 6. 验证

单元测试覆盖：

- 事件汇总、恢复执行不重复计数。
- 图像、视频、TTS 和付费提交上限。
- 0 值关闭上限。
- 恢复图像任务不因预算被阻塞。

PostgreSQL 集成测试覆盖 `/budget` 对真实事件的汇总、limits 和 exhausted。

护栏只限制用量，不证明 provider 实际扣费；费用仍以腾讯云账单为准。账单是月度产品汇总，不是项目级归因。
