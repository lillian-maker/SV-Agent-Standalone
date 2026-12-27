# ADR 0021：创作接口、PostgreSQL SSE 事件流、取消与直传（AD-4）

- 状态：`Accepted`（2026-12-27 经协调人批复 Q1–Q5 全采纳方案 A 及 7 条追加要求；B3 实施）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B3（实施）
- 关联决策：[ADR 0009](0009-paid-submit-fencing-and-reconciliation.md)、[ADR 0010](0010-default-deny-access-guard-and-resource-tickets.md)、[ADR 0019](0019-dual-surface-routing-and-mcp-origin-isolation.md)、[ADR 0020](0020-unified-storyboard-shots-and-multiclip-assembly.md)

## 背景

现状核实（W0-1 `verification-ledger.md` G7）表明：仓库内没有项目或镜头级取消接口、没有实时进度推送（旧前端依赖轮询）、没有直传通道、没有“一句话开工”意图入口，也没有租户级并发项目与请求频次限流。此外，现有部分列表端点返回裸数组且暴露内部供应商、模型名与成本价字段，不符合卖家面契约规范。

## 决定

1. **卖家面游标分页与脱敏接口（Q1-A）**：在 `/api/v1/studio/*` 与 `/api/v1/credits/*` 下新增面向网页卖家的创作接口，全部采用不透明游标分页（`cursor` + `limit` → `items` + `next_cursor` + `has_more`），严禁 `offset`/`page_number`。载荷中严禁出现供应商名称、内部模型标识与成本价。Studio 扁平化商品创建/详情路径统一迁至 `POST /api/v1/studio/products` 与 `GET /api/v1/studio/products/{product_id}`；既有 `/api/v1/video-projects` 与 `/api/v1/products` 响应保持不变（仅向后兼容为 `GET /artifact` 增加 `disposition` 参数、为 `FactInput.value` 增加默认 `{}`），确保冻结的 `apps/web` 与桌面端不受影响。
2. **PostgreSQL 权威 SSE 事件流**：提供 `GET /api/v1/video-projects/{project_id}/events/stream`（`text/event-stream`），使用网页会话 Cookie 鉴权，响应头设 `Cache-Control: no-cache, no-transform`、`Connection: keep-alive` 与 `X-Accel-Buffering: no`。
   - **唯一事实源**：PostgreSQL `video_project_stream_events` 表（严禁 Redis 作为事件事实源；Redis Pub/Sub 仅作可选唤醒通知，丢通知后由 PG 轮询兜底）。
   - **单调编号与续传**：事件 `id` 为项目行锁事务内分配的严格连续正整数 `sequence`（`1..N`）。支持 `Last-Event-ID` 头与 `after_sequence` 查询参数，按 `sequence > max(last_id, after_sequence) ORDER BY sequence ASC` 不丢不重续传。
   - **心跳、会话活性与存活上限**：心跳间隔默认 15 秒，每次心跳同步核查 `tenant_sse_connections.session_id` 对应的网页会话是否仍然有效且 `current_tenant_id` 未变（登出、轮换、切租户后最迟在下一次心跳关闭连接）；单连接最长存活 300 秒由服务端优雅关闭触发重连。
3. **幂等取消与真实账本金额**：新增项目级 `POST /api/v1/video-projects/{project_id}/cancel` 与镜头级 `POST /api/v1/video-projects/{project_id}/shots/{shot_id}/cancel`，全程调用 B2 `VideoShotService`。取消只拦新付费提交；已经提交且结果未知（`unknown`）的调用严禁重发、保持预扣并显式标为“等待对账”。取消与派发响应中金额字段一律取自真实账本，无账本记录时返回 `null`（流事件省略字段），禁止写死 `0`。
4. **短时限定直传与商品绑定（Q5-A + 首轮返工补强）**：新增 `POST /api/v1/uploads`（申请短时限定对象键、MIME 与大小上限的上传地址）、`PUT /api/v1/uploads/{upload_id}/content`（本地对象存储模式请求头 HMAC 签名自守卫端点，在 `/api/desktop/v1/*` 别名下返回 `403 CHANNEL_NOT_ALLOWED`，计入 `uploads` 高成本限流桶；仅允许 `initiated`/`uploaded` 状态写入，对 `verified`/`rejected`/`expired` 终态返回 `409 UPLOAD_ALREADY_FINALIZED` 防止覆盖已校验文件）、`POST /api/v1/uploads/{upload_id}/complete`（服务端重新校验实际对象存在、字节数、魔数内容嗅探及媒体探针）与 `GET /api/v1/uploads/{upload_id}/file`（仅服务本租户 `status='verified'` 对象，支持网页会话 Cookie 与 v3 资源票据，跨租户返回 404）。只有 `status='verified'` 的直传文件才允许被 `intents(product_media)` 与 `POST /api/v1/studio/products` 引用；引用时写入既有 `product_snapshots.images`（相对授权路径 `/api/v1/uploads/{upload_id}/file`，不滥用要求 `source_project_id NOT NULL` 的 `media_assets` 表，后者仍专用于已立项的产线资产），并同步透出到商品列表 `thumbnail_url` 与新建项目 `brief.product_images`。
5. **一句话开工（意图入口）**：新增 `POST /api/v1/studio/intents`，支持 `product_url`（复用公开 Schema.org 导入与 SSRF 防护）、`product_media`（已校验图文直传）、`idea_text`（确定性结构化拆分）；`reference_video` 枚举在契约中预留，B3 阶段返回稳定错误码 `422 INTENT_KIND_NOT_ENABLED`（待 B7 实装）。新提取的卖点一律落为 `proposed`（待确认），严禁将用户输入直接当作已确认卖点。
6. **预估接口口径对齐与字段锁定（Q4-A）**：`POST /api/v1/credits/estimate` 由 B3 先期实现，按向供应商实际请求的取整秒数（如 `minimax-video-h3` 上 3 秒镜头按 4 秒计）调用现有价卡计算整数点，与 B2 实际预扣口径一致；支持可选 `shot_durations` 数组（逐镜 `1..15`、长度等于 `shot_count`、总和等于 `target_duration_seconds`）；返回体严禁出现成本价、单价、供应商、模型名，标 `provisional: true`、`available_credits: null`、`sufficient_balance: null`。
7. **超上限后卖家确认继续（Q2-A）**：新增只追加审计表 `video_project_budget_overrides`（挂不可变触发器）与 `POST /api/v1/video-projects/{project_id}/budget-override`（需 CSRF + `Idempotency-Key` + `confirmed: true`）。仅允许单调放宽、不允许收紧；不得覆盖运营 `0 = 禁止` 全局开关；新上限封顶为 B2 派生多镜头硬顶的 **2 倍安全上限**。`VideoShotService` 预检与 `worker/tasks.py` 执行器均读取最新 override 合入 `base_limits`。
8. **创作闸门普通成员权限（Q3-A）**：在 `RouteAuthPolicy` 增加 `web_require_governance_role: bool | None = None`；新路由 `POST /api/v1/video-projects/{project_id}/gates/{gate_key}` 设为普通成员可操作，分镜审批 `POST /api/v1/storyboards/{storyboard_id}/approval-events` 在网页通道设为 `web_require_governance_role=False`，桌面 Bearer 通道维持 `require_governance_role=True` 不变。
9. **租户级并发与频次保护**：基于 PostgreSQL（`tenant_rate_limit_windows` 与 `tenant_sse_connections`，多实例强一致计数且自动清理过期记录）限制每租户同时运行项目数、同时打开 SSE 连接数与写接口频率（`PUT /uploads/{id}/content` 计入 `uploads` 高成本限流桶），超限返回 `429` 与 `Retry-After`。限流计数必须在业务事务**之前**通过独立事务提交（`enforce_tenant_rate_limit_committed`），确保 404/409/422 等业务失败不会回滚计数；幂等记录仍保留在业务事务内以保障原子性。

## 比较过的方案

- **方案 A：WebSocket 双向长连接**：本场景仅需服务端单向进度推送，WebSocket 会带来额外的连接状态、鉴权升级与代理复杂度，否决。
- **方案 B：Redis Streams 作为事件真源**：违反仓内“PostgreSQL 是唯一业务事实源”红线，Redis 丢数据会导致续传断裂，否决。
- **方案 C：原地改造 `/api/v1/products` 与 `/api/v1/products/{id}` 返回扁平结构**：会破坏冻结 `apps/web` 与桌面契约测试，否决。
- **方案 D（采用）：`/api/v1/studio/*` 隔离卖家视图 + HTTP SSE（PostgreSQL 单调 `sequence` + 心跳会话活性核查 + 可选 Redis 唤醒）+ 只追加 `budget-override` 闭环**。

## 后果

- 新增迁移 `0035_studio_uploads_limits_cap`（挂 `0034_shots_and_multiclip` 之后，扩展 `video_projects` 2 列并新增 5 张表与 1 个不可变触发器）。
- 多镜头合成复用既有 `video_project.step.dispatch.v1` Outbox（携带 `multishot_assemble: true`），不改动 `ck_vpoe_type` 约束。
- B3 完成后，前端 `F2a`、`F2b`、`F3` 的核心创作接口可由假数据切换为真实后端。

## 回滚方式

停用新增创作路由或关闭对应功能开关；SSE 失败时前端可回退至既有可见性感知轮询。既有桌面接口零破坏，数据库迁移可干净 `downgrade 0034_shots_and_multiclip`。
