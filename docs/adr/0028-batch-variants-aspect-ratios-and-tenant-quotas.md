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

1. **批量多版本与共享产物单 Owner 记账**：一次批量请求创建 N 个独立子项目归属同一 `video_batches`。变体支持显式清单或确定性矩阵组合（零额外 LLM 成本），全部卖点强制为同商品 `confirmed`/`locked` 非促销事实。相同全量生成输入指纹（`input_digest` 覆盖提示词、模型、分辨率、画幅、时长、种子、配音文本、音色、语速等）的 `tts`、`video_clip`、`keyframe` 经 `batch_shared_artifacts` 去重共享：**单 Owner 预扣与结算**，Consumer 0 点复用；Owner 成功前失败/取消可原子交接给活跃 Consumer，成功结算后取消不退该笔；Owner 成片被免扣/冻结时 Consumer 也不可交付。
2. **多尺寸派生与输出尺寸修复**：统一 `resolve_output_dimensions(brief, ...)` 修复新旧执行器缺省尺寸。一键多尺寸采用**独立子项目**（`parent_project_id` + `derivation_kind='aspect_ratio'`），保持 B5 交付信封 `(project_id, version)` 覆盖语义不变；`crop_reframe`（默认）**必须从原始镜头片段裁切重排并重烧新尺寸字幕**，严禁直接裁切已烧字幕的 `final.mp4`；`regenerate` 按秒价重生成视频片段、复用原配音 0 点。出片判断沿 `parent_project_id` 和 `batch_shared_artifacts.owner_project_id` 向上追溯（防环深度 ≤ 16），叠加 W2-FIX 同租户 `sha256` 兜底。
3. **售价卡追加 `sell-provisional-v2`**：保留 `sell-provisional-v1` 全部条目原值不动及默认兼容，追加 `sell-provisional-v2`（`provisional: true`）新增 `aspect_reframe_credits_per_export: 20`（¥2.0）；批量按去重唯一产物原价计费，不打折、不加收。
4. **统一租户配额引擎（预扣层执行）**：抽 `TenantQuotaPolicyPort`（默认 `DbTenantQuotaPolicyAdapter`，只追加 `tenant_quota_policies` + 审计表 `tenant_quota_audit_events`）。在 `PointsLedgerService.reserve_sell` 与 `reserve` 持租户行锁后统一检查：D-75 成本红线 → 项目硬顶/单次运行上限 → 单批次上限 → UTC/配置时区（默认 `Asia/Shanghai`）日点数上限 → 月点数上限（补齐 MCP `principal.monthly_credit_budget` 取更严值）→ 并发项目/镜头上限 → 有效可用余额。已用量 = 已结算 + 有效预扣（已释放不计），并发镜头在终态（成功/失败/取消/对账）立即释放。
5. **跨租户公平调度**：仅视频项目 Outbox 启用 `claim_due_fair`（Job Outbox 语义不变），结合双队列 `video_interactive`（优先）与 `video_batch`（单租户批在途软上限 1），生产 worker 同时消费 `video_interactive,celery,video_batch`。因公平让位推迟的条目豁免 `OUTBOX_MAX_DELIVERY_AGE` 死信误判。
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

- 业务回滚：将 `studio.py` 元数据开关 `batch_variants` / `multi_aspect_ratio` 置回 `false`，将 worker 命令回切默认队列（兼容消费遗留消息），保留历史账本与配额记录。
- 结构回滚：迁移 `0039_batch_aspect_quotas` 仅在一次性数据库验证完整 `upgrade -> downgrade -> upgrade`；生产环境遵循只向前迁移策略。
