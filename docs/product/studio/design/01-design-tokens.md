# 01｜设计令牌清单

> 机器可读唯一源：[tokens.json](tokens.json)（供 F1 生成 `apps/studio/src/styles/tokens.css` 与静态扫描守卫）。
> 本清单**仅取自** `SV-Studio-网页端设计规范.md` 判定为“采用”的 `source/DESIGN.md` 章节；VOC 专用规则已全部排除。

## 1. 色彩令牌（27 项，严禁新增成功绿）

| 令牌名 | 色值 | 出处 | 在 SV 网页端的用途 |
| --- | --- | --- | --- |
| `primary` | `#396397` | `source/DESIGN.md §2 · colors.primary` | 主行动按钮、小字号强调链接与正差值文本 |
| `primary-hover` | `#2E5280` | `source/DESIGN.md §2 · colors.primary-hover` | 主按钮悬停态 |
| `primary-active` | `#284A74` | `source/DESIGN.md §2 · colors.primary-active` | 主按钮按下态 |
| `primary-soft` | `#EEF4FB` | `source/DESIGN.md §2 · colors.primary-soft` | 弱底色：选中/聚焦行、成功/已完成/暂定徽章底、下拉选中项底 |
| `on-primary` | `#FFFFFF` | `source/DESIGN.md §2 · colors.on-primary` | 主按钮文字、自定义复选框勾选号 |
| `chart-steel-primary` | `#628BB8` | `source/DESIGN.md §2 · colors.chart-steel-primary` | 数据填充、进度条已填充段、四道闸门已完成段（**禁作文字色**） |
| `chart-steel-stroke` | `#4E79A8` | `source/DESIGN.md §2 · colors.chart-steel-stroke` | 折线描边、白芯焦点圈 |
| `chart-steel-secondary` | `#96B5D6` | `source/DESIGN.md §2 · colors.chart-steel-secondary` | 次级序列与辅助条 |
| `chart-steel-tertiary` | `#C5D7EA` | `source/DESIGN.md §2 · colors.chart-steel-tertiary` | 长尾序列、弱填充 |
| `comp-neutral-mid` | `#C6D1DD` | `source/DESIGN.md §2 · colors.comp-neutral-mid` | 占位与禁用图形边框 |
| `comp-neutral-soft` | `#E2E8F0` | `source/DESIGN.md §2 · colors.comp-neutral-soft` | 中性进度轨底色 |
| `ch-review` | `#628BB8` | `source/DESIGN.md §2 · colors.ch-review` | 语义映射：点数用量第 1 类（镜头生成） |
| `ch-social` | `#96B5D6` | `source/DESIGN.md §2 · colors.ch-social` | 语义映射：点数用量第 2 类（合成与配音字幕） |
| `ch-ticket` | `#CBD5E1` | `source/DESIGN.md §2 · colors.ch-ticket` | 语义映射：点数用量第 3 类（其他/待对账调整） |
| `risk-fill` | `#E88373` | `source/DESIGN.md §2 · colors.risk-fill` | **仅图形**：失败圆点、拦截图形标记（**禁作文字色**，面积 `< 3%`） |
| `risk` | `#C24838` | `source/DESIGN.md §2 · colors.risk` | 失败、拦截、余额不足、会话过期、删除确认文字与徽章 |
| `risk-soft` | `#FFF4F2` | `source/DESIGN.md §2 · colors.risk-soft` | 风险徽章与提示底色 |
| `risk-line` | `#FCDFD9` | `source/DESIGN.md §2 · colors.risk-line` | 风险徽章与提示边框 |
| `nps-det` | `#F3BEB5` | `source/DESIGN.md §2 · colors.nps-det` | 柔和风险次级图形填充（**禁作文字色**） |
| `light.surface` | `#FFFFFF` | `source/DESIGN.md §2 · colors.light.surface` | 纯白主卡、侧栏、顶栏、抽屉、弹窗、下拉菜单 |
| `light.surface-canvas` | `#F8F9FB` | `source/DESIGN.md §2 · colors.light.surface-canvas` | 冷雪白画布、浅底槽（`surface-well`） |
| `light.surface-soft` | `#F3F4F6` | `source/DESIGN.md §2 · colors.light.surface-soft` | 分段轨、选中行、中性徽章底 |
| `light.on-surface` | `#0F172A` | `source/DESIGN.md §2 · colors.light.on-surface` | 曜石黑标题、KPI 数字、次按钮文字 |
| `light.on-surface-body` | `#334155` | `source/DESIGN.md §2 · colors.light.on-surface-body` | 正文、表单标签；在 `#F3F4F6` 底上满足 WCAG AA（`9.41:1`） |
| `light.on-surface-muted` | `#64748B` | `source/DESIGN.md §2 · colors.light.on-surface-muted` | 次级标签（**仅限 `#FFFFFF` 与 `#F8F9FB` 底色**） |
| `light.border` | `#ECEEF2` | `source/DESIGN.md §2 · colors.light.border` | 主卡片极细边框与内部分割线 |
| `light.border-strong` | `#E2E8F0` | `source/DESIGN.md §2 · colors.light.border-strong` | 控件描边、按钮/输入框/下拉边框 |

> 注：`source/DESIGN.md §2` 正文表另提及 `#94A3B8`，但未收入 `yaml` 令牌块；本产品严格收敛至 `yaml` 集合，不启用 `#94A3B8`。

### 对比度实测与红线修正

| 前景色 | 背景色 | 对比度 | 结论 |
| --- | --- | ---: | --- |
| `#0F172A` | `#FFFFFF` / `#F8F9FB` / `#F3F4F6` | `17.85` / `16.95` / `16.22` | 通过 |
| `#334155` | `#FFFFFF` / `#F8F9FB` / `#F3F4F6` | `10.35` / `9.83` / `9.41` | 通过 |
| `#64748B` | `#FFFFFF` / `#F8F9FB` | `4.76` / `4.52` | 通过 |
| `#64748B` | **`#F3F4F6`** | **`4.32`** | **不通过（低于 4.5:1）**：`badge-neutral` 与 `segment-inactive` 改用 `#334155`（见缺口 `#G-15`） |
| `#396397` | `#FFFFFF` / `#EEF4FB` / `#F8F9FB` | `6.17` / `5.57` / `5.85` | 通过 |
| `#FFFFFF` | `#396397` / `#2E5280` / `#284A74` | `6.17` / `7.97` / `9.04` | 通过 |
| `#C24838` | `#FFFFFF` / `#FFF4F2` / `#F8F9FB` | `4.91` / `4.55` / `4.66` | 通过 |

## 2. 字体、字阶与等宽数字

- 字体栈（`source/DESIGN.md §3 · 正文`）：`'Inter Variable', 'Inter', 'PingFang SC', 'Noto Sans SC', 'Microsoft YaHei', system-ui`
- 等宽数字（`source/DESIGN.md §3 · 正文`）：全局强制 `font-variant-numeric: tabular-nums`
- 字重约束（`source/DESIGN.md §3 · 正文`）：中文标题上限 `600`；`700` 仅用于 KPI 大号数字读数
- 原文保真（`SV-Studio-网页端设计规范.md §1` 映射）：卖点原文、用户输入的文案标 `data-verbatim`，保留原始标点

| 令牌 | 字号 | 字重 | 行高 | 字距 | 出处 |
| --- | ---: | :---: | ---: | ---: | --- |
| `kpi-xl` | `28px` | `700` | `34px` | `-0.02em` | `source/DESIGN.md §3 · typography.kpi-xl` |
| `kpi-lg` | `24px` | `700` | `29px` | `-0.015em` | `source/DESIGN.md §3 · typography.kpi-lg` |
| `kpi-md` | `20px` | `700` | `26px` | `-0.01em` | `source/DESIGN.md §3 · typography.kpi-md` |
| `page-title` | `18px` | `600` | `25px` | `0` | `source/DESIGN.md §3 · typography.page-title` |
| `card-title` | `15px` | `600` | `21px` | `0` | `source/DESIGN.md §3 · typography.card-title` |
| `section-title` | `14px` | `600` | `20px` | `0` | `source/DESIGN.md §3 · typography.section-title` |
| `body` | `13.5px` | `400` | `21px` | `0` | `source/DESIGN.md §3 · typography.body` |
| `body-sm` | `12.5px` | `400` | `19px` | `0` | `source/DESIGN.md §3 · typography.body-sm` |
| `label` | `13px` | `500` | `19px` | `0` | `source/DESIGN.md §3 · typography.label` |
| `label-sm` | `12px` | `500` | `17px` | `0` | `source/DESIGN.md §3 · typography.label-sm` |
| `caption` | `11px` | `500` | `15px` | `0` | `source/DESIGN.md §3 · typography.caption` |
| `badge` | `11px` | `600` | `14px` | `0` | `source/DESIGN.md §3 · typography.badge` |
| `micro` | `10px` | `500` | `13px` | `0` | `source/DESIGN.md §3 · typography.micro` |

## 3. 圆角、间距、阴影与动效

### 圆角（`source/DESIGN.md §4 · rounded.*`）

| 令牌 | 数值 | 用途 |
| --- | ---: | --- |
| `xs` | `6px` | 自定义复选框、微徽章 |
| `sm` | `8px` | 按钮、输入框、下拉触发器、分段选中项 |
| `md` | `10px` | 分段轨、悬浮提示气泡 |
| `lg` | `12px` | 浅底槽、下拉浮层、分镜卡 |
| `xl` | `16px` | 主卡片、弹窗、侧边抽屉 |
| `full` | `9999px` | 胶囊徽章、头像、圆点 |

### 间距与布局（`source/DESIGN.md §5 · spacing.*`）

| 令牌 | 数值 | 出处 |
| --- | ---: | --- |
| `xs` / `sm` / `md` / `lg` / `xl` / `2xl` | `4px` / `8px` / `14px` / `16px` / `20px` / `24px` | `source/DESIGN.md §5 · spacing.*` |
| `unit` | `4px` | `source/DESIGN.md §5 · spacing.unit` |
| `rail-width` | `68px` | `source/DESIGN.md §5 · spacing.rail-width`（`≥1200px` 固定窄侧栏） |
| `topbar-height-narrow` | `56px` | `source/DESIGN.md §5 · 响应式顶栏正文`（`<1200px` 单行顶栏） |
| `filter-bar-height` | `50px` | `source/DESIGN.md §5 · spacing.filter-bar-height` |
| `page-padding` / `card-padding` / `card-gap` | `20px` / `20px` / `16px` | `source/DESIGN.md §5 · spacing.*` |
| `top-card-height` | `214px` | `source/DESIGN.md §5 · spacing.top-card-height` |
| `bar-height` | `5px` | `source/DESIGN.md §5 · spacing.bar-height` |
| `touch-target` | `36px` | `source/DESIGN.md §5 · spacing.touch-target` |

### 阴影与动效

- **主卡片阴影**（`source/DESIGN.md §4 · 表面层级表`）：`0 1px 2px rgba(15, 23, 42, 0.025), 0 10px 26px -14px rgba(15, 23, 42, 0.08)`（浅底槽与控件底严禁阴影）。
- **统一阻尼曲线**（`source/DESIGN.md §7 · 正文`）：`--ease-spring: cubic-bezier(0.22, 1, 0.36, 1)`，兼容 `prefers-reduced-motion: reduce`。
- **层级 `z-index` 与动效毫秒时长**：原文未提供数值，**不在本清单杜撰**，见 [02-spec-gaps.md](02-spec-gaps.md) `#G-16`。

## 4. 组件令牌（15 项，`source/DESIGN.md §4 · components.*`）

| 组件令牌 | 核心绑定 | 备注 |
| --- | --- | --- |
| `button-primary` | `primary` 底 / `on-primary` 字 / `label` / `rounded.sm` / 高 `36px` / `0 14px` | 主操作 |
| `button-secondary` | `surface` 底 / `on-surface` 字 / `border-strong` 描边 / `rounded.sm` / 高 `36px` | 次操作 |
| `segment-track` | `surface-soft` 底 / `rounded.md` / `3px` 内距 | 分段切换轨道 |
| `segment-active` | `surface` 底 / `on-surface` 字 / `label-sm` / `rounded.sm` / 高 `28px` | 分段选中项 |
| `segment-inactive` | 原文 `on-surface-muted`，**实施改 `on-surface-body`（`#334155`）** | WCAG AA 修正（`#G-15`） |
| `card` | `surface` 底 / `border` 描边 / `rounded.xl` / `20px` 内距 / 主卡阴影 | 严禁盒中盒 |
| `surface-well` | `surface-canvas` 底 / `on-surface-body` 字 / `rounded.lg` / `12px 14px` | 无硬边框、无阴影 |
| `select-trigger` | `surface` 底 / `on-surface` 字 / `label-sm` / `rounded.sm` / 高 `32px` | 零原生 `<select>` |
| `select-popover` | `surface` 底 / `on-surface-body` 字 / `rounded.lg` / `6px` 内距 / 限高 `256px` | 近底上翻、`≥8` 项带搜索 |
| `checkbox-custom` | `primary` 底 / `on-primary` 勾 / `rounded.xs` / `16×16px` | `role="checkbox"` |
| `badge-p0` | `risk-soft` 底 / `risk` 字 / `risk-line` 边 / `badge` / `rounded.full` / 高 `20px` | 风险态徽章 |
| `badge-neutral` | `surface-soft` 底 / **实施改 `on-surface-body` 字** / `badge` / `rounded.full` / 高 `20px` | WCAG AA 修正（`#G-15`） |
| `sidebar-rail` | `surface` 底 / 宽 `68px` / `border` 右边 | `≥1200px` 固定不展开 |
| `filter-bar` | `surface` 底 / 高 `50px` / `border` 下边 | 吸顶工具栏形态 |
| `tooltip-glass` | `surface` 底 / `on-surface` 字 / `caption` / `rounded.md` / `8px 10px` | 悬浮全称与说明 |
