# ADR 0023：点数售价卡、账本端口、托管凭据与不合格不扣（AD-6）

- 状态：`Accepted`（B4 已实施并更新，2026-12-28）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B4（实施）
- 关联决策：[ADR 0009](0009-paid-submit-fencing-and-reconciliation.md)、[ADR 0016](0016-points-ledger-versioned-pricing-and-budget-attribution.md)

## 背景

现状核实（W0-1 `verification-ledger.md` G5/G6）确认：① 仓内 `synthetic_price_cards.json` 为内部合成成本价卡，MCP 目录价硬编码为 5–15 点，缺少面向卖家的版本化售价卡；② 点数上报只有不出网的 `LocalNoopPointsReporter`，缺乏可对接 Sage Store 统一账本的端口抽象；③ 工人任务仅查租户自带密钥，无凭据直接报 `PROVIDER_MISCONFIGURED`，普通卖家无法开箱即用；④ 历史上生态报告（`1 点 = ¥1`）与灵魂仓冻结商业目录 `sage-commercial-catalog-purchase-2026-12.v1.json`（约 `1 点 = ¥0.1`）存在约 10 倍单位差异。

## 决定

1. **点数单位正式锁定（`2026-12-27` 拍板）**：统一以灵魂仓冻结契约 `sage-commercial-catalog-purchase-2026-12.v1.json` 为准，**`1 点 = ¥0.1`**（Pro ¥199 含 2000 点、1000 点包 ¥119、每点可变成本上限 `¥0.025`、向上取整到整数点）。经核对，仓内 [ADR 0016](0016-points-ledger-versioned-pricing-and-budget-attribution.md) 与 `domain/billing/price_card.py:18-20` 已按此单位实现，底层账本无需改动。
2. **售价卡与成本价卡物理分离（不写死价格）**：新增面向卖家的版本化售价卡（带 `version`、`effective_from`、`provisional` 标记），按产物类型、时长、尺寸等产品规格定价；未登记规格 fail-closed 拒报价。`provisional` 标记透传至接口响应，前端如实提示“暂定”。正式视频售价在代码与契约中均不写死，由负责人在 B4 设计闸门/Wave 4 解封前拍板。内部成本价卡仅用于成本熔断与对账，严禁出现在卖家面契约或响应中。
3. **统一账本端口（`PointsLedgerPort`）**：抽象余额查询、预扣（reserve）、结算（settle）、释放（release）四个操作。提供两种实现：① 本地 PostgreSQL 权威账本（开发、测试及默认）；② 对接 Sage Store 统一账本的适配器（标“暂定”，用本地假服务测通各种故障注入；真实地址未配置或扣费锁关闭时保证零出网）。
4. **“不合格不扣”终态规则（Q2 批复修订 + PR #9 首轮返工加固）**：
   - 技术评审不通过（`verdict == "fail"`）、`TTS_AUDIO_TOO_LONG`、人工对账 `confirm_charged` 的失败镜头：保留内部成本 `settle`，在只追加表 `credit_waiver_entries` 写入免扣记录恢复余额；
   - **状态机严格只追加**：支持 `'waived'`、`'frozen_daily_cap'`、`'reinstated'` 三种状态，按 `(tenant_id, original_reservation_id)` 的最新 `sequence` 计算生效状态；触发器禁止一切 `UPDATE` / `DELETE`；
   - **三道防刷与闭环闸**：
     1. **按免扣轮次计每日上限**：每租户每 UTC 日最多自动免扣 N **轮**技术评审失败（配置项名保留 `REM_CREDITS_DAILY_WAIVER_PROJECT_LIMIT=3`，按 distinct `waiver_round_id` 计数，同一项目反复返工失败同样占用额度）；超限保持冻结（`frozen_daily_cap`），由运营通过 `reconciler resolve-frozen-waiver` CLI 二选一追加人工结论（`waive` → `WAIVER_MANUAL_APPROVED` / `charge` → `WAIVER_MANUAL_CHARGED`）；
     2. **按产物与镜头版本精准拦截（非永久锁死项目）**：免扣记录绑定 `assembled_sha256` 与 `shot_version_id`；单一权威入口 `PointsLedgerService.assert_project_artifact_deliverable` / `is_project_artifact_blocked` 统一拦截 `/artifact`、`/review/bundle`、`/review/sagepack`、`/delivery-envelope`、`/delivery-bundle` 及桌面别名；`assert_media_asset_deliverable` 拦截 `/api/v1/media-assets/{id}/file` 中同哈希的已免扣产物/镜头；
     3. **返工复用恢复计费**：重新合成时若至少包含一个非免扣新镜头且复用了历史免扣/冻结镜头，必须在持租户锁的同一事务内校验余额并追加 `'reinstated'`（`WAIVER_REINSTATED_ON_REUSE`）恢复计费，余额不足返回 `409 INSUFFICIENT_CREDITS`；未改任何镜头直接再合成不自动恢复计费、继续拦截；
   - **卖家主观成片闸门退回（`rejected`）**：默认**不免扣**（防白嫖漏洞），已结算的照常结算；
   - 结果不明（`unknown`）：保持预扣冻结并进入人工对账（ADR 0009）。
5. **平台托管模型凭据**：租户未配置自带密钥时回落至平台托管凭据（从环境变量或密钥管理加密读取，严禁经任何接口、日志或诊断包回显，支持独立一键停用开关并与急停开关 `REM_PAID_CALLS_ENABLED` 协同）。
6. **卖家面点数接口**：新增 `GET /api/v1/credits/balance`、`GET /api/v1/credits/projects-usage`、`GET /api/v1/credits/ledger` 并把 B3 的 `POST /api/v1/credits/estimate` 数据源切换为售价卡与真实余额（保持字段名与类型完全不变）。全部金额/点数使用整数或十进制定点，禁用浮点。
7. **Wave-4 真实扣费锁**：`REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED` 保持 `false` 默认锁死，任何设计闸门均不得将其改为 `true`。

## 比较过的方案

- **方案 A：沿用生态报告的 `1 点 = ¥1` 口径重写账本**：与灵魂仓冻结商业目录 `purchase-2026-12` 及仓内 M3-1 实现冲突，造成跨产品点数价值差 10 倍，否决。
- **方案 B：在代码中直接写死视频点数售价并等待 Store 账本接口**：既越权替负责人定价，又导致 W2 被外部接口阻塞，否决。
- **方案 C（采用）：锚定 `1 点 = ¥0.1` + 版本化可配置售价卡（`provisional`）+ `PointsLedgerPort` 端口 + 假服务闭环**。

## 后果

- 历史未定价项目标为 `legacy_unpriced`，不重算、不补造分录。
- 现有 M1 资金防线测试、M3 账本测试与 B2 逐镜记账测试全部保持不改且全绿。

## 回滚方式

将取价与账本适配器切回本地 `LocalNoopPointsReporter` 与原合成成本卡，停用平台托管凭据开关；`REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED` 始终为 `false`，回滚零资金风险。
