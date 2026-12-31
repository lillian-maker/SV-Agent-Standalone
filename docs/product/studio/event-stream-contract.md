# 实时进度事件流契约（SSE）

> 会话：`W0-2` · 实施归属：`B3` · 前端消费：`F1`（通用重连钩子）、`F2b`（项目工作区）
> 关联决策：[ADR 0021](../../adr/0021-studio-api-sse-events-cancel-and-direct-upload.md) · 接口定义：[api-contract.openapi.yaml](api-contract.openapi.yaml)

---

## 1. 端点与协议

| 项 | 约定 |
| --- | --- |
| 方法与路径 | `GET /api/v1/video-projects/{project_id}/events/stream` |
| 协议 | HTTP Server-Sent Events（`Content-Type: text/event-stream; charset=utf-8`） |
| 鉴权 | 同源 `__Host-` `HttpOnly` 网页会话 Cookie（严禁通过 URL query 传令牌）；校验当前租户拥有该 `project_id`，否则返 `404` / `403` |
| 必备响应头 | `Cache-Control: no-cache, no-transform`、`Connection: keep-alive`、`X-Accel-Buffering: no`、`X-Request-Id: <uuid>` |
| 事实来源 | **PostgreSQL 项目事件表为唯一事实源**。Redis Pub/Sub 仅可作为可选唤醒通知；Redis 丢失消息或宕机时，服务端通过 PG 游标轮询（建议 1s 退避）兜底，不得丢事件 |
| 并发与连接上限 | 租户级并发 SSE 连接上限（超限返 `429 RATE_LIMITED` + `Retry-After`）；单连接最长存活 **300 秒**，到期由服务端发 `retry: 3000` 并优雅关闭，客户端自动续连 |
| 心跳 | 每 **15 秒** 发送一次 SSE 注释帧 `: keep-alive\n\n`（不递增 `sequence`） |

## 2. 事件编号、顺序保证与断线续传

1. **严格单调连续编号**：每个项目的事件 `sequence` 从 `1` 开始，在持有 `video_projects` 行锁的数据库事务内分配 `next_sequence`（避免并发事务提交导致的“高序号先可见、低序号后提交”空洞）。
2. **SSE 帧格式**：
   ```text
   id: 12
   event: shot.succeeded
   retry: 3000
   data: {"sequence":12,"event_type":"shot.succeeded","project_id":"11111111-1111-4111-8111-111111111101","occurred_at":"2026-12-27T08:02:10Z","payload":{"shot_id":"shot-demo-03","version":2,"duration_seconds":3,"credits_settled":90,"provisional":true}}

   ```
3. **断点续传规则**：
   - 浏览器自动重连携带请求头 `Last-Event-ID: <last_seq>`；
   - 首次连接与详情快照对齐时可传查询参数 `?after_sequence=<snapshot_seq>`（两者同时存在时取较大值，缺省为 `0`）；
   - 服务端严格按 `WHERE project_id = :pid AND sequence > :after ORDER BY sequence ASC` 回放补齐历史增量，再持续推送新事件；
   - 客户端对已处理的 `sequence <= last_seen_sequence` 自动幂等去重；若发现 `sequence > last_seen_sequence + 1`（异常跳号），立即重新拉取 `GET /api/v1/studio/video-projects/{project_id}` 与 `GET /api/v1/video-projects/{project_id}/shots` 快照校准。
4. **脱敏红线**：事件 `payload` 严禁包含供应商名称、内部模型标识、成本价、内部堆栈、对象存储私有 URL 或任何其他租户信息。

## 3. 事件类型与载荷定义

所有事件信封包含 5 个必填顶层字段：

| 字段 | 类型 | 必填 | 含义 |
| --- | --- | :---: | --- |
| `sequence` | `integer` (`>= 1`) | 是 | 项目内严格单调递增序号，等于 SSE `id` |
| `event_type` | `string` | 是 | 稳定事件类型（见下表） |
| `project_id` | `string` (`uuid`) | 是 | 所属视频项目 ID |
| `occurred_at` | `string` (`date-time` UTC) | 是 | 服务端事件落库时间（`Z` 结尾） |
| `payload` | `object` | 是 | 类型化事件载荷（不含供应商/成本/私有地址） |

### 全部稳定事件类型

| `event_type` | 触发时机 | 关键 `payload` 字段 |
| --- | --- | --- |
| `project.created` | 项目创建完成（含分镜绑定与初始镜头展开） | `title`, `status`, `target_duration_seconds`, `aspect_ratio`, `shot_count`, `storyboard_id?` |
| `gate.awaiting_decision` | 到达人工闸门等待卖家确认 | `gate_key` (`script`/`keyframes`/`clips`/`final`), `status` |
| `gate.decided` | 卖家批准或退回人工闸门 | `gate_key`, `decision` (`approved`/`revise`/`rejected`), `rationale?` |
| `shot.updated` | 镜头文案、时长、顺序或绑定卖点变更 | `shot_id`, `position`, `invalidated_downstream` (`boolean`) |
| `shot.queued` | “生成全部”超出单项目并发上限，镜头进入待续派队列（未预扣） | `shot_id`, `position`, `queue_position` (`integer >= 1`) |
| `shot.generation_started` | 镜头首次生成任务开始执行 | `shot_id`, `version`, `credits_reserved`, `provisional` |
| `shot.progress` | 镜头生成进度推进（可选中间态） | `shot_id`, `version`, `stage`, `progress_percent` (`0..100`) |
| `shot.succeeded` | 单镜头片段生成成功并完成结算 | `shot_id`, `version`, `duration_seconds`, `thumbnail_url`, `credits_settled`, `provisional` |
| `shot.failed` | 单镜头生成明确失败并释放预扣 | `shot_id`, `version`, `error_code`, `user_message`, `credits_released`, `retryable` |
| `shot.regenerating` | 单独触发某镜头新版本重生成 | `shot_id`, `version`, `previous_version`, `credits_reserved`, `provisional` |
| `shot.reconcile_required` | 付费调用结果未知，进入人工对账 | `shot_id`, `version`, `credits_frozen`, `reason_code` |
| `shot.cancelled` | 单镜头取消完成 | `shot_id`, `version`, `credits_released` |
| `assembly.started` | 多镜头成片合成开始 | `shot_count`, `target_duration_seconds`, `transition_type` |
| `assembly.succeeded` | 多镜头合成完成，进入技术评审 | `duration_seconds`, `aspect_ratio`, `has_audio`, `has_subtitles`, `has_music` |
| `assembly.failed` | 合成失败 | `error_code`, `user_message`, `credits_released` |
| `review.completed` | 13 项技术评审完成 | `verdict` (`pass`/`warn`/`fail`), `passed_checks`, `total_checks`, `credits_released` |
| `project.completed` | 成片验收通过，交付信封就绪 | `status`, `duration_seconds`, `envelope_id`, `credits_settled_total`, `provisional` |
| `project.cancelled` | 项目级取消完成（含三类镜头统计） | `completed_shot_count`, `cancelled_shot_count`, `reconciling_shot_count`, `credits_released_total` |

## 4. 完整合成事件序列样例

仓内唯一样例文件：`docs/product/studio/mocks/events/project-lifecycle-events.json`（由 `tools.ci.check_studio_contracts` 自动校验单调序号、UTC 格式、脱敏与阶段完整性）。完整演示：创建 5 镜头 15 秒项目 → 脚本闸门批准 → 逐镜生成（1、2、4、5 成功）→ 镜头 3 明确失败（释放预扣）→ 镜头 3 单独重生成 v2 成功 → 合成 → 13 项评审通过 → 项目完成。

## 5. 客户端（`F1` / `F2b`）合并与重连建议

1. 打开项目工作区先拉取项目详情与镜头清单快照，记录 `latest_event_sequence`；随即以 `?after_sequence=<latest_event_sequence>` 建立 SSE。
2. 收到事件后只更新对应查询缓存，不自行推演后续步骤状态；当页面切到后台再切回时，允许断开重连或带 `Last-Event-ID` 补齐。
3. 连续重连失败（如网关不支持 SSE 或 429 冷却期）时遵循 `Retry-After` 指数退避，并可优雅回退至可见性感知的定时快照轮询。
4. 遇到 `401` 停止重连并触发登录回跳；遇到 `404`/`403` 停止重连并展示无权限/不存在状态。

## 6. 批次级实时进度事件流（B8 / AD-11）

| 项 | 约定 |
| --- | --- |
| 方法与路径 | `GET /api/v1/studio/batches/{batch_id}/events/stream` |
| 事实来源 | PostgreSQL `video_batch_stream_events`（主键 `(batch_id, sequence)`，只追加，单调递增） |
| 租约占用 | 整批无论包含多少个变体，**仅占 1 个** `tenant_sse_connections` 连接租约（`project_id IS NULL AND batch_id = :bid`） |
| 续传与心跳 | 与项目事件流一致：支持 `Last-Event-ID` 与 `?after_sequence=`；15s 心跳校验会话活性与租户绑定；300s 优雅重连 |
| 事件类型 | `batch.created`、`batch.variant_status_changed`、`batch.paused_insufficient_credits`、`batch.resumed`、`batch.cancelling`、`batch.cancelled`、`batch.completed`、`batch.partial_completed`、`batch.failed` |
| 脱敏红线 | 与项目事件流一致，严禁包含供应商名、模型名、成本价或私有存储路径 |

## 7. 数字人与多语言可选载荷字段（B9 / AD-12）

- 保持既有 18 种封闭事件类型不变，不新增事件类型。
- `shot.updated`、`shot.generation_started`、`shot.regenerating` 与 `assembly.*` 事件 `payload` 允许可选携带：
  - `shot_kind`（`standard_gen` / `avatar_talking_head` / `product_holding_live`）
  - `locale`（BCP-47，如 `zh-CN`、`en-US`）
- 脱敏红线新增禁用键：`provider_catalog_ref`（严禁泄露内部供应商形象/音色目录引用）。
