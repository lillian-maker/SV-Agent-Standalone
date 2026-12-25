# ADR 0009：付费提交执行租约、原子预占与人工对账

- 状态：已接受并实施（M1-3，`TODO-P0-02` / `TODO-P1-12`）
- 日期：2026-12-25
- 关联决策：[ADR 0008](0008-video-generation-runtime.md)

## 背景

在 M1-3 之前，`video_projects` 付费步骤存在以下资金安全缺口：

1. 预算校验与 `*_submit_attempted` 事件写入不在同一事务中，无行锁或部分唯一索引约束，并发 worker 可穿透防线导致重复付费。
2. 缺乏执行租约（lease/fencing token），worker 超时或重入可能覆盖新状态。
3. 供应商提交报错未区分“明确未受理（`not_accepted`）”与“结果未知（`unknown`）”，`FallbackVideoProvider` 在 `unknown`（超时/5xx）或参数不兼容时会盲目切换备选模型造成双扣费。
4. 预算上限设置为 `0` 时原语义为“禁用上限”，存在误配置放大风险。
5. `IMAGE_SUBMIT_UNRECONCILED`、`TTS_SUBMIT_UNRECONCILED` 未在 `retry-failed` 中被统一拦截，且缺少不可变人工对账闭环。
6. `tokenhub_video` 缺少 `task_id` 字符集校验与 URL 编码、全家族 `Idempotency-Key` 请求头；`tokenhub_text` 未透传路由候选的 `json_mode` / `max_tokens` / `temperature`。

## 决策

1. **执行租约与围栏（Migration 0020）**：在 `video_projects` 新增 `execution_lease_token`、`execution_lease_expires_at`、`execution_attempt_no`，worker 通过 `acquire_execution_lease` / `save_with_lease` / `release_execution_lease` 围栏写入。
2. **尝试账本与 DB 级去重（Migration 0020）**：新增 `video_project_submit_attempts` 表及部分唯一索引（`uq_vpsa_active_video_image`、`uq_vpsa_active_tts`），并对 `video_project_events` 增加 `uq_vpe_video_image_submit_attempted` 与 `uq_vpe_tts_submit_attempted`。迁移前执行无损 `DO $$` 检查，若发现历史重复记录则直接中止且不删改任何数据。
3. **单事务原子预占**：`DbVideoProjectStepJournal.reserve_{video,image,tts}_submit` 在同一事务中完成 `FOR UPDATE` 行锁 → lease 校验 → resume/cache 检查 → 未对账检查（新表 + legacy 事件）→ 全量 `usage_from_events` 预算校验 → 插入 attempt 并写入 `*_submit_attempted` 事件。
4. **严格三桶错误分类与备选模型门控**：
   - `429 Rate Limited`：`submit_outcome="not_accepted"`，`allow_fallback=True`（仅在参数兼容的已知模型间切换）。
   - 明确未受理拒绝（`400/401/402/403/422`、PixVerse `ErrCode!=0`）：`submit_outcome="not_accepted"`，`allow_fallback=False`，记录 `video.project.submit_rejected`（`charged: false`）并返还 1 次 `paid_submits`（下限为 0），不扣除用量单位。
   - 结果未知（超时、网络错误、`408/409/499`、5xx、2xx 解析失败、非法 `task_id`、TTS 200 后下载 `AudioUrl` 失败）：`submit_outcome="unknown"`，`allow_fallback=False`，标记 `unreconciled` 并抛 `*_SUBMIT_UNRECONCILED` 冻结重试。
5. **预算 `0` 严格禁止**：`max_*=0` 表示严格禁止对应付费调用（未设置或空字符串回落默认值）；`budget_snapshot` 剩余返回 `0.0` 而非 `None`。
6. **不可变人工对账闭环**：新增 append-only `video_project_reconciliations` 表（带 `BEFORE UPDATE OR DELETE` 拒绝触发器）及 `GET/POST /api/v1/video-projects/{project_id}/reconciliations`，支持 `attach_task_id`（仅 video/image，恢复轮询、对外脱敏仅暴露 `has_external_task_id`）与 `confirm_not_charged`（返还 1 次 `paid_submits`，解冻重试）。
7. **幂等键与路由参数加固**：图像/视频/TTS 统一生成 48 位小写 hex `sha256[:48]` 幂等键（兼容腾讯云 VOD `SessionId <= 50` 限制）；`TTS` 按 `input_digest` 隔离未对账状态；全视频模型家族发送 `Idempotency-Key` HTTP 请求头；`task_id` 经 `validate_task_id` 校验并 `quote(..., safe="")`；`worker/tasks.py` 透传文本路由候选的 `json_mode` / `max_tokens` / `temperature`。

## 取舍与边界

- TokenHub MiniMax V2 与 PixVerse 文档未提供请求体级幂等字段，HTTP `Idempotency-Key` 头为尽力而为，数据库租约与部分唯一索引是主去重防线。
- 人工对账接口和 UI 暂不接入多租户 RBAC/登录系统（与项目现有开放边界一致，操作人字段必填且留痕）。
- Outbox 持久化派发与 Celery 重试语义留待 M1-4 处理。
