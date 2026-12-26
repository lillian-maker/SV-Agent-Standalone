# ADR 0016：自建点数账本、版本化合成价卡、成本熔断与预算归因

- 状态：已接受并实施（M3-1，`TODO-P1-02` / `PROD-013` / `TECH-010`）
- 日期：2026-12-26
- 关联决策：[ADR 0008](0008-video-generation-runtime.md)、[ADR 0009](0009-paid-submit-fencing-and-reconciliation.md)、[ADR 0012](0012-multi-tenant-data-foundation.md)
- 宪法参照：`Sage-Native-soul@04204b9a`（`D-75` / `UD-29` `purchase-2026-12`、`D08-05`、`D-87.3`、`RT-04`）

## 背景

在 M1-3 与 M2 完成后，资金防线与多租户隔离已经就绪，但仍存在以下缺口：

1. `usage_from_events` 仍将 `status="failed"` 的 `provider_completed` 计入输出单位硬顶（`images`/`video_seconds`/`tts_characters`）。
2. 视频项目的 `_text` LLM 调用与同步 `image_provider` 分支绕过原子预占与 `paid_submits` 计数；独立 `script_generation` Worker LLM 调用无点数归因。
3. 所有外部调用回执仍为 `unpriced`，缺乏版本化价卡与 `D-75` `¥0.025/点` 成本熔断。
4. 前端触顶提示未逐项高亮超限维度，且未禁用“运行下一步”和停止 `autoAdvance`。

## 决策

1. **自建 PostgreSQL 权威账本 + 可插拔上报适配器（`DEC-M3-02`）**：新增 `tenant_points_accounts` 与仅追加 `points_ledger_entries`（`BEFORE UPDATE OR DELETE` 不可变触发器 + `uq_ple_reserve_once` / `uq_ple_terminal_once` / `uq_ple_idempotency_entry` 部分唯一索引），均纳入 `DIRECT_TENANT_BUSINESS_TABLES`。默认使用 `LocalNoopPointsReporter`（零外部网络调用）。
2. **固定锁序与单事务联动**：`reserve_{video,image,tts,text}_submit` 统一按 `tenant_points_accounts FOR UPDATE` → `video_projects FOR UPDATE` 顺序持锁，在同一事务内写入 `video_project_submit_attempts`、事件与 `points_ledger_entries(reserve)`。
3. **三类结局与协调人附加约束**：
   - 仅服务商受理前明确拒绝（`not_accepted`）及人工核实未扣费（`confirm_not_charged`）退还 `paid_submits` / `text_calls` 计数并释放点数；
   - 服务商已受理、之后终态失败（含任务 `FAILED`/`CANCELLED`/`ABORTED`）只退点数（`release`）、不退 `paid_submits`；`TTS_AUDIO_TOO_LONG`（Q2=A）账本实扣（`settle`）反映真实费用，但 `status="failed"` 不计入输出单位硬顶；
   - 安全熔断触发（`COST_CAP_EXCEEDED`、`BUDGET_*_LIMIT`、`PRICE_CARD_MODEL_UNPRICED`、`LIVE_CHARGE_LOCKED`）一律不退 `paid_submits`；
   - 结果不明（`unknown`）保持预留悬空，冻结步骤等待人工对账（新增 `confirm_charged`，Q4=A）。
4. **版本化合成价卡与 `¥0.025/点` 成本熔断**：仓内仅放 Schema、校验与合成价卡（`is_synthetic: true`，`fx_usd_cny=7.30`、`max_variable_cost_per_credit_cny=0.025`、`ceil_to_integer_credit`）；真实价格不由代码编造。未知模型 fail-closed 拒发 `PRICE_CARD_MODEL_UNPRICED`（Q3=A，`deterministic-v1` 豁免为 0 点）。升版后旧回执按其 `price_card_version` 可精确复算。
5. **独立 `_text` 与点数硬顶（Q1=A）**：保留 `max_paid_submits=6` 给媒体提交，新增 `max_text_calls=20` 与 `max_credits=500`；`0` 严格表示禁止。
6. **历史数据、日对账与 Wave-4 锁**：账本启用前无分录的历史项目标 `is_legacy_unpriced=true` / `pricing_mode="legacy_unpriced"`，不补造金额。`GET /budget` 与执行层共用无 `limit` 查询。新增日对账服务与 CLI。`REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED` 默认 `false`（与 M3-5 `REM_PAID_CALLS_ENABLED` 分离），误开时 fail-closed 拒绝启动。
7. **给 M3-3 的接口**：新增 `GET /api/v1/video-projects/{project_id}/ledger`、`GET /api/v1/billing/projects-usage`、`GET /api/v1/billing/ledger/reconciliation`，并扩展 `GET /api/v1/video-projects/{project_id}/budget`。

## 后果

- 新增迁移 `0030_points_ledger_and_pricing`（expand-only，`alembic check` 保持 25 条既有漂移、零新增）。
- `VideoProjectPage.tsx` 逐项高亮 `exceeded_dimensions`，修正 `0` 上限显示为“已禁止”，触顶时禁用运行并停止 `autoAdvance`。
- 所有付费测试仅使用 fake Provider 与合成价卡，真实价卡数值与 Wave-4 实扣解锁仍需财务、产品与独立签认。
