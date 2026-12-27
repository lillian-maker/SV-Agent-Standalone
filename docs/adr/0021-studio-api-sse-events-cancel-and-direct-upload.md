# ADR 0021：创作接口、PostgreSQL SSE 事件流、取消与直传（AD-4）

- 状态：`Proposed`（W0-2 草案，待 B3 实施后更新为 `Accepted`）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B3（实施）
- 关联决策：[ADR 0009](0009-paid-submit-fencing-and-reconciliation.md)、[ADR 0010](0010-default-deny-access-guard-and-resource-tickets.md)、[ADR 0019](0019-dual-surface-routing-and-mcp-origin-isolation.md)、[ADR 0020](0020-unified-storyboard-shots-and-multiclip-assembly.md)

## 背景

现状核实（W0-1 `verification-ledger.md` G7）表明：仓库内没有项目或镜头级取消接口、没有实时进度推送（旧前端依赖轮询）、没有直传通道、没有“一句话开工”意图入口，也没有租户级并发项目与请求频次限流。此外，现有部分列表端点返回裸数组且暴露内部供应商、模型名与成本价字段，不符合卖家面契约规范。

## 决定

1. **卖家面游标分页与脱敏接口**：在 `/api/v1/studio/*` 与 `/api/v1/credits/*` 下新增面向网页卖家的创作接口，全部采用不透明游标分页（`cursor` + `limit` → `items` + `next_cursor` + `has_more`），严禁 `offset`/`page_number`。载荷中严禁出现供应商名称、内部模型标识与成本价。既有 `/api/v1/video-projects` 与 `/api/v1/products` 响应保持不变，确保冻结的 `apps/web` 与桌面端不受影响。
2. **PostgreSQL 权威 SSE 事件流**：提供 `GET /api/v1/video-projects/{project_id}/events/stream`（`text/event-stream`），使用网页会话 Cookie 鉴权，响应头设 `Cache-Control: no-cache, no-transform` 与 `X-Accel-Buffering: no`。
   - **唯一事实源**：PostgreSQL 项目事件表（严禁 Redis 作为事件事实源；Redis 仅可作可选唤醒通知，丢通知后由 PG 轮询兜底）。
   - **单调编号与续传**：事件 `id` 为项目行锁事务内分配的严格连续正整数 `sequence`（`1..N`）。支持 `Last-Event-ID` 头与 `after_sequence` 查询参数，按 `sequence > last_id ORDER BY sequence ASC` 不丢不重续传；心跳间隔 15 秒、单连接最长存活 300 秒由服务端优雅关闭触发重连。
3. **幂等取消语义**：新增项目级 `POST /api/v1/video-projects/{project_id}/cancel` 与镜头级 `POST /api/v1/video-projects/{project_id}/shots/{shot_id}/cancel`。在 B2 预留钩子处拦截新的付费提交；已经提交且结果未知（`unknown`）的调用严禁重发、保持预扣并显式标为“等待对账”，响应中明确区分已完成、已取消、等待对账三类镜头。
4. **短时限定直传**：新增 `POST /api/v1/uploads`（申请短时限定对象键、MIME 与大小上限的上传地址）、`PUT /api/v1/uploads/{upload_id}/content`（本地对象存储模式签名直传接收端）与 `POST /api/v1/uploads/{upload_id}/complete`（服务端重新校验实际对象存在、字节数、魔数内容嗅探及媒体探针）。
5. **一句话开工（意图入口）**：新增 `POST /api/v1/studio/intents`，支持 `product_url`（复用公开 Schema.org 导入与 SSRF 防护）、`product_media`（图文直传）、`idea_text`（一句想法）；`reference_video` 枚举在契约中预留，B3 阶段返回稳定错误码 `422 INTENT_KIND_NOT_ENABLED`（待 B7 实装）。新提取的卖点一律落为 `proposed`（待确认），严禁将用户输入直接当作已确认卖点。
6. **预估接口字段锁定**：`POST /api/v1/credits/estimate` 由 B3 先期实现（读现有成本价卡换算整数点，`provisional: true`，`available_credits: null`，`sufficient_balance: null`），B4 切换为售价卡与真实余额后字段名与类型保持零变化。
7. **租户级并发与频次保护**：基于 PostgreSQL（具明确过期清理策略，支持多实例一致计数）限制每租户同时运行项目数、同时打开 SSE 连接数与关键写接口频率，超限返回 `429` 与 `Retry-After`。

## 比较过的方案

- **方案 A：WebSocket 双向长连接**：本场景仅需服务端单向进度推送，WebSocket 会带来额外的连接状态、鉴权升级与代理复杂度，否决。
- **方案 B：Redis Streams 作为事件真源**：违反仓内“PostgreSQL 是唯一业务事实源”红线，Redis 丢数据会导致续传断裂，否决。
- **方案 C（采用）：HTTP SSE + PostgreSQL 单调 `sequence` 游标续传 + 可选 Redis 唤醒**。

## 后果

- 新增 `/api/v1/studio/metadata` 统一向前端下发可用时长、尺寸、画质档位（产品语言）、转场类型、音色、上传限制与功能开关。
- B3 与 B2 边界清晰：B3 只调用 B2 暴露的应用层接口与取消/事件钩子，不重写执行器。
- B3 完成后，前端 `F2a`、`F2b`、`F3` 的核心创作接口可由假数据切换为真实后端。

## 回滚方式

停用新增创作路由或关闭对应功能开关；SSE 失败时前端可回退至既有可见性感知轮询。既有桌面接口零改动，回滚零数据破坏。
