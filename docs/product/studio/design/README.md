# SV Studio 网页端产品设计产物（F0）

> 会话：`F0` · 分支：`sv/F0-studio-product-design` · 基线：`57ddc99b8453d30e5f5698df8ec75f979cdaeca3`
> 视觉规范依据：采用说明 `SV-Studio-网页端设计规范.md` 及原文 `source/DESIGN.md`（仅限采用章节）
> 数据与契约依据：[产品规格](../product-spec.md)、[OpenAPI 契约草案](../api-contract.openapi.yaml)、[实时事件流契约](../event-stream-contract.md) 与 `docs/product/studio/mocks/`
> 说明：**本目录不含应用代码**；设计闸门材料与交接报告见仓外 `$WEBEXEC/questions/F0.md` 与 `$WEBEXEC/handoffs/F0.md`。

## 产物总览（九项交付物 + 契约问题清单）

| 序号 | 交付物 | 文件 | 下游消费方 |
| :---: | --- | --- | --- |
| 1 | 令牌清单（机器可读 + 人类可读） | [tokens.json](tokens.json)、[01-design-tokens.md](01-design-tokens.md) | F1（生成 `apps/studio/src/styles/tokens.css` 与令牌守卫） |
| 2 | 规范缺口清单（16 项，含方案与推荐） | [02-spec-gaps.md](02-spec-gaps.md) | 协调人拍板 → F1 / F2a / F2b / F3 |
| 3 | 信息架构与路由表（含 B7/B8/B9 预留位） | [03-information-architecture.md](03-information-architecture.md) | F1 / F2a / F2b / F3 / F4 / F5 / F6 |
| 4 | 页面规格（8 份，覆盖区块、字段、8 状态、中英文文案、键盘焦点） | [pages/01-login-and-auth.md](pages/01-login-and-auth.md) ～ [pages/08-account.md](pages/08-account.md) | F1 / F2a / F2b / F3 |
| 5 | 主流程六步走查 + 快速模式走查 | [05-main-flow-walkthrough.md](05-main-flow-walkthrough.md) | F2a / F2b / F-ACC |
| 6 | 组件清单（规范已有 / 需扩展 / 需新增） | [06-component-inventory.md](06-component-inventory.md) | F1 |
| 7 | 中英文术语表与禁用词表 | [07-glossary.md](07-glossary.md) | 全部前端会话与文案评审 |
| 8 | 离线可点击静态 HTML 原型与审计证据 | [prototype/index.html](prototype/index.html)、[verify/audit-summary.md](prototype/verify/audit-summary.md) | 协调人设计闸门走查与复验 |
| 9 | 适配范围建议 | [08-responsive-proposal.md](08-responsive-proposal.md) | 协调人拍板 → F1 / F-ACC |
| 附 | 契约问题清单（10 项，只列不改） | [09-contract-issues.md](09-contract-issues.md) | 后端会话 / W0-2 维护方 |

## 页面规格目录

- [01｜登录、回调与系统状态页](pages/01-login-and-auth.md)（`/login`、`/auth/callback`、`/403`、`/session-expired`、`*`）
- [02｜创作首页](pages/02-create.md)（`/create`）
- [03｜项目列表](pages/03-projects-list.md)（`/projects`）
- [04｜项目工作区](pages/04-project-workspace.md)（`/projects/:projectId`）
- [05｜商品列表与卖点核对](pages/05-products-and-facts.md)（`/products`、`/products/:productId`）
- [06｜资产库](pages/06-assets.md)（`/assets`）
- [07｜用量与点数](pages/07-billing-credits.md)（`/billing`）
- [08｜账户菜单与账户页](pages/08-account.md)（`/account`）

## 离线原型打开与复验方式

1. **直接打开（断网可用）**：在浏览器中打开本地文件 `docs/product/studio/design/prototype/index.html`。
2. **令牌与红线扫描脚本**：
   - `node docs/product/studio/design/prototype/verify/scan-tokens.mjs`（校验零越界色值/字号/圆角、零外部链接、零原生 `select`/`checkbox`、零禁用词，输出 [token-scan-report.txt](prototype/verify/token-scan-report.txt)）。
   - `NODE_PATH="<apps/studio/node_modules>" node docs/product/studio/design/prototype/verify/audit-prototype.mjs`（双视口 `1440×900` 与 `1024×768` 跑 `overflow = 0`、控制台错误 `= 0`、WCAG AA `axe` `0` 违规并生成截图与 [axe-audit-raw.json](prototype/verify/axe-audit-raw.json)）。

## 下游会话消费边界

- **F1（任务 B/C）**：从 `tokens.json` 唯一生成 `apps/studio/src/styles/tokens.css` 与静态扫描守卫；待 `$WEBEXEC/questions/F0.md` 批复后落地 `02-spec-gaps.md` 与 `06-component-inventory.md` 中的组件。
- **F2a / F2b / F3**：严格按 `pages/*.md` 的接口字段、8 种状态、中英文文案和键盘焦点实现，**不得**新增规范外颜色或展示未启用的 B7/B8/B9 入口。
- **F4 / F6**：分别实现 `03-information-architecture.md` 中预留的 B7/B8 与 B9 路由，且在对应 `feature_flags` 开启前保持入口隐藏。
