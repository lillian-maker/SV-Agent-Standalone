# 平台视觉统一方案（粉色控制台 × SV-Agent 工作台）

> 日期：2026-11-10（2026-12-26 标注为 `superseded`）
> 状态：**`superseded`（已被取代）** — 原 Phase A（将旧粉台源码收编入本仓）未实施，旧粉台改为四阶段零停机退役（见 [`docs/operations/legacy-pink-console-retirement.md`](../operations/legacy-pink-console-retirement.md)）；工作台视觉系统已于 M2-9 迁移至 `--sage-*` 语义浅/暗 Token（`apps/web/src/styles/platform-tokens.css`）。以下正文保留作历史方案记录。
> 证据：`<LEGACY_VISUAL_AUDIT_DIR>`（历史本机截图）、`docs/product/sv-agent-ui-ux-taste-audit.md`

## 问题

粉色控制台（Root Innovation Video Creation Platform）与 SV-Agent 工作台已通过顶栏互通（pink Nav 已有 SV-Agent 入口，指向 /console），但视觉上是两个产品：粉调渐变背景、药丸形控件、玫瑰粉强调、圆润卡片 vs 米色平底、方角控件、荧光绿强调、细边框卡片。用户在同一平台内来回切换时感到的是两套产品，不是一套工作台。

## 代码与部署现状（实测确认）

- 粉色控制台：Next.js 前端 + FastAPI 后端，源码在**生产服务器** `<LEGACY_WEB_ROOT>`，不在本仓。路由：`/`（品牌落地）、`/works`、`/library`、`/settings`、`/toolbox`、`/admin/dashboard`。
- SV-Agent 工作台：本仓 `apps/web`（React + Vite），经 nginx 挂在 `/console`。已完成 Framed Sheet 方向收敛（token 地基、0 设计 lint FAIL、扁平低彩度）。
- 两端共享 nginx 边缘与同域，但无共享样式资产、无共享组件、无共同 token 来源。

## 设计语言对比（实测）

| 维度 | 粉色控制台 | SV-Agent 工作台 |
| --- | --- | --- |
| 底色 | 粉米渐变（#fdf2f2 系） | 暖米平底（#f6f6f2） |
| 强调色 | 玫瑰粉（#e85d75 系按钮/chip/激活态） | 暗绿+荧光绿（#1d2a24/#5d7936/#b2f24b） |
| 圆角 | 药丸（999）与 ~16px 卡片 | 6/8px 分层 |
| 顶栏 | 圆形 logo + 图标+文字项 + 粉色激活底 | 方标 + 纯文字链 + 下划线激活 |
| 卡片 | 白面 16px 圆角封面卡（媒体网格） | 白面 1px 边 8px 信息卡 |
| 徽标/chip | 粉字粉底药丸 | 描边小方片 |
| 字体 | 系统栈，品牌字较大 | 系统栈，密度更高 |
| 各自实测 | 根页 4 FAIL / 5 WARN；works 0 FAIL / 4 WARN | 全站 0 FAIL / 20 WARN |

## 统一方向（推荐）

一套平台语言：**粉色是平台品牌强调色；Framed Sheet 的低彩度骨架是共同骨架；SV-Agent 保留更高的信息密度，但用同一套 token、同一套组件几何。**

原则：

1. 一个 token 源。两端 ground/surface/border/text/muted/radius/type 用同一组值；粉玫瑰色作为 `--brand-accent` 取代 SV-Agent 的绿系强调（荧光绿仅保留在状态成功语义，面积收敛）。
2. 组件几何统一。顶栏、主按钮、chip/徽标、卡片、表单控件、空态/错误态在两端同构（同圆角、同填充、同状态色）；布局密度允许不同（媒体库可以疏朗，工作台必须密）。
3. 不引入新字体与网络字体请求；沿用系统栈。
4. 粉色控制台保留品牌落地页的个性（hero 允许存在）；内页（works/library/settings/toolbox）与 SV-Agent 统一组件语法。
5. 不为了统一牺牲已验收的工作台语义：状态系统、non-effects、付费边界、freshness 一个不改。

## 目标 token 层（两端共用值）

```css
:root {
  --ground: #fdf5f3;        /* 粉米，比纯粉浅，承接两端现有底 */
  --surface: #ffffff;
  --surface-tint: #fbf7f5;
  --border: #e8d9d6;        /* 粉灰细边 */
  --text: #24211f;
  --muted: #6f6560;
  --brand-accent: #d94f66;  /* 玫瑰粉，主按钮/激活/品牌 */
  --brand-accent-ink: #ffffff;
  --brand-accent-soft: #fbe4e8; /* chip/激活底 */
  --status-ok: #3f7a4e; --status-ok-bg: #e6f3ea;
  --status-warn: #8a6116; --status-warn-bg: #fdf3df;
  --status-error: #a63a30; --status-error-bg: #fbeae7;
  --radius-control: 8px;
  --radius-panel: 12px;
  --radius-sheet: 16px;
  --font-sans: "Avenir Next", "Segoe UI", sans-serif;
  --font-mono: ui-monospace, "SF Mono", Menlo, monospace;
}
```

值说明：ground/surface/border 取两端现有值的中间调和（粉米偏中性，不比 pink 侧更粉，不比 SV-Agent 侧更灰）；radius 统一为 8/12/16 三档，SV-Agent 放弃 6px 档，pink 侧药丸只在品牌落地页保留。

## 组件对齐清单

| 组件 | SV-Agent 侧动作 | 粉色侧动作 |
| --- | --- | --- |
| 顶栏 | 结构与 pink 对齐：圆形品牌标 + 图标+文字项 + `--brand-accent-soft` 激活底；保留当前路由 | 已是目标形态，仅换 token 值 |
| 主按钮 | `.button-primary` 由近黑改为 `--brand-accent`，hover 加深 | 已是粉色，确认 token |
| 次按钮/chip | 描边圆角 8px；激活 chip 用 `--brand-accent-soft` 粉底 | 药丸改 8px（内页），落地页保留药丸 |
| 卡片 | 白面 + `--border` 1px + 12px 圆角（放弃 8px） | 已是目标形态 |
| 徽标/状态片 | 描边小片改为 12px 圆角 + 状态色 token | 粉字片改状态 token |
| 表单控件 | 8px 圆角 + `--border`，focus 环改 `--brand-accent` | 同 |
| 页头 | 22-28px 标题 + 句首式副标题（已是），色值换 token | 页头图标可保留，色值换 token |
| 空态/错误态 | 已是块内恢复卡，色值换 token | 对齐同一恢复卡结构 |

## 分批实施

### Phase A：源码收编 + token 分发（前置）

- 把粉色前端源码从服务器收编进本仓 `apps/pink-web/`（或 `sites/pink-web/`），保留其 Next.js 构建与部署脚本；服务器此后从本仓构建，不再服务器直改。这一步消除"服务器非 git 检出"的技术债，也是 token 同源的前提。
- 在本仓建立共享 token 文件（如 `packages/ui-tokens/tokens.css` 或 `apps/web/src/styles/platform-tokens.css` 起步），SV-Agent `index.css` 的 token 块与 pink 主题都引用同一值集。
- 验收：pink 从本仓构建部署成功且行为回归通过（现有 smoke 9/9）；token 文件双端引用。

### Phase B：SV-Agent 侧对齐（本仓）

- 按上表换 token 值与组件几何（顶栏结构、主按钮、卡片圆角、chip、focus 色）。荧光绿收敛为 `--status-ok` 专用。
- 验收：taste lint 维持 0 FAIL；vitest 全绿；`/sv-agent/tasks` 与 populated 三页三视口 0 FAIL；与 pink `/works` 并排截图，组件对照表逐项一致。

### Phase C：粉色侧对齐（收编后的本仓源码）

- 内页（works/library/settings/toolbox）换 token 值与内页控件圆角；品牌落地页保留 hero 个性但用同一 token 家族。
- 顺手修根页实测 4 FAIL（hero 空洞、对比度等，作为粉色侧自己的打磨项）。
- 验收：pink 内页三视口 inspect 0 FAIL；根页 FAIL 清零；pink→/console→pink 双向切换无视觉跳变（同一顶栏几何与色值）。

## 验收标准（平台级）

1. 两端 `:root` token 值完全一致（脚本断言）。
2. 组件对照表 8 项在两端的 DOM 几何（圆角/填充/状态色）一致。
3. 三视口 inspect：SV-Agent 四页 + pink 内页全部 0 FAIL。
4. 导航连续性：pink → SV-Agent → 返回，顶栏高度、品牌位、激活态几何一致，无"换产品"感。
5. 不回归：SV-Agent 全部行为测试与 populated 验收维持绿色；pink 现有 smoke 维持通过。

## 风险与边界

- pink 源码在服务器、不在仓：Phase A 收编是硬前置，否则任何 token 变更都是新的服务器补丁债。收编需一次服务器构建验证窗口。
- 两套框架（Next vs React+Vite）：组件是"同构不同码"，靠 token 与几何约束保持一致，不追求共享组件代码（成本不成比例）。
- 生产部署节奏：pink 侧任何改动都走"本仓构建 → 部署 → smoke"闭环；SV-Agent 侧改动不影响 pink 运行时。
- 不做：共享组件库、字体更换、pink 品牌落地页营销风格阉割、SV-Agent 密度向媒体库看齐。

## 明确保留

- SV-Agent 的状态系统、non-effects、freshness、付费与只读边界（本轮全部不碰）。
- pink 的品牌粉色个性与落地页 hero。
- 两端现有路由与导航项（含 SV-Agent 互通入口）。
