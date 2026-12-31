# 页面规格 07｜用量与点数

> 路由：`/billing` · 计费单位口径：`1 点 = ¥0.1`（整数点；正式价格未定稿前显式标注“暂定”）
> 预留扩展标注：B8 租户配额卡片（`GET /api/v1/studio/quotas`）由 F4 实现，在开关开启前不显示。

## 1. 区块划分与数据来源

| 区块 | 内容 | 接口 / Schema / 字段 |
| --- | --- | --- |
| 顶部余额三卡（等高 `surface-well` / `card`） | ① 可用点数（`kpi-xl` 曜石黑 `tabular-nums`）；② 进行中预扣点数；③ 等待对账冻结点数（非 0 时用珊瑚徽章强调）。右上方提供外链“套餐与充值管理”（若 `manage_url` 非空） | `GET /api/v1/credits/balance`（`available_credits`, `reserved_credits`, `reconciling_credits`, `unit_note`, `manage_url`, `updated_at`） |
| 用量分布条与按项目汇总 | 简洁冷色三明度横向占比条（`#628BB8` 镜头生成 / `#96B5D6` 合成配音 / `#CBD5E1` 其他，**严禁珊瑚色用于类别**）+ 月份自定义下拉 + 按项目消耗表（项目名、已结算、当前预扣、已退回、价卡标记“暂定”、最近更新时间） | `GET /api/v1/credits/projects-usage`（参数：`cursor`, `limit`, `month` YYYY-MM；字段：`project_id`, `project_title`, `credits_reserved`, `credits_settled`, `credits_released`, `price_card_version`, `provisional`, `is_legacy_unpriced`, `last_entry_at`） |
| 账目明细表 | 类型筛选（全部 / 预扣 / 结算 / 退回）、关联项目筛选；列：时间（ISO `YYYY-MM-DD`）、项目、类型徽章、点数、说明（如“镜头生成未成功，已退回（未扣点）”）、暂定标记 | `GET /api/v1/credits/ledger`（参数：`cursor`, `limit`, `project_id`, `entry_type`；字段：`id`, `sequence`, `project_id`, `project_title`, `entry_type`, `status_label`, `credits`, `price_card_version`, `provisional`, `reason_code`, `created_at`） |

> 严禁出现成本价（如 `¥0.025/点`）、毛利、供应商名称或内部账本表名。

## 2. 八种状态表

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 余额三卡显示数字骨架，两张表格显示 5 行骨架占位 |
| 空 | 新团队尚无消耗时，余额照常显示，表格显示“暂无点数记录，开始创作后将在这里展示每笔预扣与结算” |
| 错误 | 账本或余额服务暂不可用（`503`）时，余额数字显示 `—`（**绝不显示假 0**），块内提示“暂无法读取最新余额，请稍后重试” |
| 无权限 | `403` 时说明当前成员角色无权查看团队点数明细，提供“返回创作” |
| 部分失败 | 若余额成功但项目明细失败，余额三卡正常渲染，仅失败表格区显示块内重试 |
| 生成中 | 当 `reserved_credits > 0` 时，预扣卡注明“正在生成的任务结束后多退少不补，失败自动退回” |
| 已取消 | 被取消项目的未结算预扣在明细中以 `release`（“已退回（未扣点）”）清晰列示 |
| 等待对账 | 当 `reconciling_credits > 0` 时，第三张卡显示珊瑚微徽章与解释：“有付费调用结果待核实，核实前冻结对应点数，不会重复扣费” |

## 3. 中英文文案表

| 位置 | 中文 | English |
| --- | --- | --- |
| 标题 | 用量与点数 | Credits & Usage |
| 单位说明 | 1 点 = ¥0.1，所有金额按整数点记录；标“暂定”表示正式价格尚未定稿 | 1 credit = ¥0.1, integer credits only. Provisional indicates placeholder pricing |
| 三张 KPI | 可用点数 / 预扣中 / 等待对账冻结 | Available credits / Reserved / Held for verification |
| 外链按钮 | 套餐与充值管理 | Manage plan & credits |
| 明细类型 | 预扣 / 已结算 / 已退回（未扣点） | Reserved / Settled / Released (no charge) |
| 旧未定价标注 | 历史项目（未计价） | Legacy project (unpriced) |
| 服务错误 | 暂无法读取最新点数，请重试 | Unable to load credit balance right now. Please retry |

## 4. 键盘操作与焦点顺序

1. Tab 顺序：“套餐与充值管理”外链 → 月份自定义下拉 → 项目用量表内项目链接 → 明细类型分段切换 → 账目明细表与“加载更多”。
2. 所有表格数字统一右对齐并开启 `tabular-nums`，确保上下列逐位对齐。
