# ADR 0028 — Batch variants, multi-aspect-ratio derivation, fair scheduling, and tenant quotas

- Status: Accepted
- Date: 2026-12-28
- Owners: B8 (`AD-11`)
- Related: ADR 0020 (shots), ADR 0021 (Studio API & SSE), ADR 0022 (MCP durable runs), ADR 0023 (sell price card & waivers), ADR 0024 (delivery envelopes)

## 背景

卖家需要为一个商品一次性生成多个测试变体（不同开头、已确认卖点组合、风格），并把已完成成片一键派生为 `9:16` / `16:9` / `1:1` 多种画幅。同时生产环境 Celery worker 并发仅 2，缺乏租户级日/月/单次/单批次/并发镜头配额及跨租户公平调度，单一租户的大批次可能挤占资源和预算。另外：
1. 合成输出尺寸原本固定默认 `720×1280`，未按 `brief.aspect_ratio` 推导；
2. MCP 租户月度预算 `principal.monthly_credit_budget` 在 W2 遗留未执行；
3. Studio 建项（`studio.py:1286`）与一句话开工（`studio_intents.py:201,236`）未过滤卖点状态，会将 `proposed`/`rejected` 卖点写入 `brief.selling_points`。

## 决定

1. **批量多版本与共享产物单 Owner 记账**：一次批量请求创建 N 个独立子项目归属同一 `video_batches`（初始均为 `draft` 排队态，按租户有效 `max_concurrent_projects` 逐个推进为 `running`；排队变体不占并发名额）。15s 变体生成 3×5s 镜头、30s 变体生成 6×5s 镜头，均走 `video_route(...)` 配置的主模型及合法分辨率档位。相同全量生成输入指纹（`input_digest` 覆盖提示词、模型、分辨率、画幅、时长、种子、配音文本、音色、语速等）的 `tts` 与 `video_clip` 均在估价与**执行期**通过 `batch_shared_artifacts` 去重共享：**单 Owner 预扣与结算**，Consumer 0 点复用，保证 `SUM(settled) == estimate`；产物成功时自动唤醒/重入队等待中的 Consumer；Owner 镜头在供应商未接受前失败或取消时，原子交接给活跃 Consumer 并重新入队；若拥有方供应商任务已被接受/待对账则不交接，待完成后复用结果防止重复扣费；成功结算后取消不退该笔；Owner 成片被免扣/冻结时 Consumer 也不可交付。全部变体完成后自动合成（含交付信封铸造）并将批次推进至 `completed` / `partial_completed` / `failed` / `cancelled`。
2. **多尺寸派生与输出尺寸修复**：统一 `resolve_output_dimensions(brief, ...)` 修复新旧执行器缺省尺寸。一键多尺寸采用**独立子项目**（`parent_project_id` + `derivation_kind='aspect_ratio'`），保持 B5 交付信封 `(project_id, version)` 覆盖语义不变。`crop_reframe`（默认）在 HTTP 请求事务内仅做校验、配额检查、20 点预扣（`operation='aspect_reframe'`）并入队 outbox（绝不在持有租户行锁期间运行 FFmpeg），由 worker `execute_aspect_reframe_project` **从原始镜头片段裁切重排并重烧新尺寸字幕**，落盘至租户规范路径 `tenants/{tenant_id}/{child_id}/final.mp4` 后结算并铸造交付信封；`regenerate` 复制镜头并按配置的模型路由重生成目标画幅视频、复用原配音 0 点，真实入队且创建时不虚报 `credits_charged`。出片判断沿 `parent_project_id` 和 `batch_shared_artifacts.owner_project_id` 向上追溯（防环深度 ≤ 16），叠加 W2-FIX 同租户 `sha256` 兜底。
3. **售价卡追加 `sell-provisional-v2`**：保留 `sell-provisional-v1` 全部条目原值不动及默认兼容，追加 `sell-provisional-v2`（`provisional: true`）新增 `aspect_reframe_credits_per_export: 20`（¥2.0）；批量按去重唯一产物原价计费，不打折、不加收。
4. **统一租户配额引擎（预扣层无条件执行）**：抽 `TenantQuotaPolicyPort`（默认 `DbTenantQuotaPolicyAdapter`，只追加 `tenant_quota_policies` + 审计表 `tenant_quota_audit_events`）。在 `PointsLedgerService.reserve_sell` 与 `reserve` 中只要 `credits > 0` 均强制执行配额检查（`lock_tenant=False` 仅表示调用方已持租户行锁，绝不跳过检查）；journal 将 `QuotaExceededError` 映射为 `JournalSubmitBlocked` 并保留 `QUOTA_*` 错误码，执行器遇配额或余额不足将镜头退回 `pending`（批次置为暂停，绝不判 `failed`）。并发镜头上限在镜头进入 `generating` 前持锁原子检查，超限延后重排，`pending` 与终态不占名额。网页端与旧入口并发项目上限统一读取有效配额。MCP `principal.monthly_credit_budget` 仅对比租户 MCP 渠道月用量（不混入网页端消费），单 Key 预算仍单独按 `mcp_key_monthly_usage` 检查，租户全渠道日/月上限仍由 `enforce_credit_quotas` 把关。治理 HTTP 写接口仅允许改本租户（跨租户返回 404）且仅允许调严至 ≤ 平台默认值（调高须走运维 CLI `reconciler set-tenant-quota`，HTTP 调高返回 403，网页 Cookie 返回 403）。
5. **跨租户公平调度**：仅视频项目 Outbox 启用 `claim_due_fair`（Job Outbox 语义不变），结合双队列 `video_interactive`（优先）与 `video_batch`（单租户批在途软上限 1；在途计数综合 `leased`、真实 `generating` 镜头与已发布未完成的 `pending` 镜头），开发与生产 worker 及 README 均同步消费 `video_interactive,celery,video_batch`。轮询重排沿用原 `queue_name`。因公平让位推迟的条目豁免 `OUTBOX_MAX_DELIVERY_AGE` 死信误判。
6. **卖点可疑路径修复**：建项与意图仅写已确认非促销卖点；执行器对带 `pending_product_id` 的 `exempt` 项目在执行期动态读取当前已确认卖点快照并强制走 `fact_gate`（0 条确认阻断为 `FACT_NOT_CONFIRMED`，确认后立即可跑而不改写 `0026` 触发器锁定的绑定列）。
7. **批次事件流**：新增 `GET /api/v1/studio/batches/{batch_id}/events/stream` 与只追加表 `video_batch_stream_events`，整批共享 **1 个** `tenant_sse_connections` 租约（扩展为 `project_id XOR batch_id`）。

## 比较过的方案

- **同项目新信封版本 vs 独立子项目（多尺寸）**：同项目新信封会破坏 B5 `supersedes_artifact_id` 语义且无法独立取消与记账，故采纳独立子项目 + 谱系追溯。
- **直接裁切 `final.mp4` vs 从原始镜头重合成**：直接裁切会切掉已烧字幕且模糊变形，故要求从原始镜头重裁切并重烧字幕。
- **单队列轮转 vs 双队列 + 公平轮转**：worker 并发仅 2 时，单队列下大批次仍可占满双槽阻塞小任务；双队列限制单租户批在途软上限为 1 可保交互任务近乎零等待。
- **强改旧入口 `Idempotency-Key` 必填 vs 可选支持**：强制必填破坏既有桌面客户端与 M1–M3 受保护测试，故采纳可选幂等键 + 限流 + 预扣层统一配额。

## 后果

- 租户预算与机器并发受到预扣层和公平调度双层硬保护；网页、旧入口、桌面别名、MCP 无绕过空间。
- 批量与多尺寸不经 MCP 开放，工具注册表保持 11 个锁定不变。
- 新增 5 张表（含 3 张 append-only 触发器）与 9 项配置项；`points_ledger_entries.operation` 约束扩展允许 `'aspect_reframe'`。
- 既有范围外发现（`sell-provisional-v1` 对 `text`/`image` 报 0 点导致 `COST_CAP_EXCEEDED`）不在 B8 修复，留待独立计费任务处理。

## 回滚方式

- 业务回滚：通过环境变量 `REM_STUDIO_FEATURE_BATCH_VARIANTS=false` / `REM_STUDIO_FEATURE_MULTI_ASPECT_RATIO=false` 关闭元数据开关，将 worker 命令回切默认队列（兼容消费遗留消息），保留历史账本与配额记录。
- 结构回滚：迁移 `0040_batch_aspect_quotas`（`down_revision = "0039_viral_replication_runtime"`）仅在一次性数据库验证完整 `upgrade -> downgrade -> upgrade`；若存在不可变 `operation='aspect_reframe'` 资金流水，降级拒绝执行（绝不删除流水）；生产环境遵循只向前迁移策略。
