# 腾讯云账单对账

> 更新日期：2026-12-26
>
> 状态：账单 API adapter、查询接口和前端 `/billing` 页面已实现；腾讯云月度产品账单仍受 CAM 财务只读权限（`403 BILLING_PERMISSION_REQUIRED`）约束。**补充（M3-1 / M3-3）**：本仓已另行落地可审计点数账本与版本化合成价卡（见 [ADR 0016](../adr/0016-points-ledger-versioned-pricing-and-budget-attribution.md)，`REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED` 默认 `false`），`/billing` 页已支持默认最近账期预填、空态指引与项目级点数/用量明细展示。

## 1. 目标

把腾讯云月度产品账单接入 SV-Agent，和项目级 Provider 用量回执分开展示：

- **账单**：腾讯云按产品/月汇总的真实费用，来源是腾讯云账单中心。
- **用量回执**：SV-Agent 在 `video_project_events` 里记录的 provider 用量（图片张数、视频秒数、TTS 字符/秒数）。
- **不做项目级金额分摊**：没有资源标签时，不能把整月产品账单可靠地分摊到单个项目；不要把分摊值写成事实。

## 2. 数据来源

- 域名：`billing.tencentcloudapi.com`
- Action：`DescribeBillSummaryByProduct`
- Version：`2018-07-09`
- 鉴权：腾讯云 API 3.0 TC3-HMAC-SHA256
- 查询：`BeginTime=YYYY-MM`、`EndTime=YYYY-MM`、`PayType=consume`
- 返回：`Ready`、`SummaryTotal`、`SummaryOverview[]`
  - 产品编码与名称
  - 折后总费用 `RealTotalCost`
  - 现金支出 `CashPayAmount`
  - 赠送金、优惠券、分成金支出
  - 账单月份

## 3. 权限

账单 API 使用 `tencent_vod_aigc` 已保存的 SecretId/SecretKey，不新增 provider 行。

该 key 需要 CAM 权限：

```text
finance:DescribeBillSummaryByProduct
```

推荐授予预设策略：

```text
QcloudFinanceReadOnlyAccess
```

或在自定义策略中只允许上述 action。当前本地 key 返回：

```text
AuthFailure.UnauthorizedOperation
you are not authorized to perform operation
(finance:DescribeBillSummaryByProduct)
```

接口会把它映射为：

```json
{
  "status": 403,
  "code": "BILLING_PERMISSION_REQUIRED",
  "detail": "The Tencent Cloud key cannot read billing data. Grant finance:DescribeBillSummaryByProduct (QcloudFinanceReadOnlyAccess) to the key used by Tencent VOD AIGC."
}
```

不会把腾讯云返回的 UIN、资源 ARN 或其他 provider 原始错误信息暴露给前端；非权限类错误统一返回通用不可用提示。

## 4. API

```text
GET /api/v1/billing/summary?month=YYYY-MM
```

返回：

```json
{
  "month": "2026-11",
  "ready": 1,
  "currency": "CNY",
  "total": {
    "real_total_cost": "12.34",
    "cash_pay_amount": "10.00"
  },
  "products": [
    {
      "business_code": "vod",
      "business_code_name": "云点播",
      "real_total_cost": "8.00",
      "cash_pay_amount": "8.00",
      "bill_month": "2026-11"
    }
  ],
  "source": "tencent_billing",
  "attention": "Monthly product totals. This is not project-level attribution; provider receipts remain usage-only until resources are tagged."
}
```

`Ready=0` 表示腾讯云账单仍在初始化，稍后重试。

## 5. 前端

路由：`/billing`

- 月份选择
- 折后总费用、现金支出、产品明细
- 权限不足时显示 CAM 指引和策略控制台链接
- 明确提示“月度产品汇总，不是项目级归因”

## 6. 当前状态与下一步

- 已完成：adapter、API、路由集成测试、前端页面、mock 测试。
- 真实调用：`billing.tencentcloudapi.com` 返回 403，因为 key 没有 `finance:DescribeBillSummaryByProduct`。
- 2026-11-09 决策：费用对账暂缓；不申请 `QcloudFinanceReadOnlyAccess`，不把 403 作为当前场景验收的阻塞。
- 费用估算：`provider_completed` 仍为 `estimated_cost=null`、`cost_basis=unpriced`。没有官方费率表前不编造金额。
- 项目级归因：后续需要给 VOD/MPS/TokenHub 资源打标签，或引入经过批准的成本分摊规则。
