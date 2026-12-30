# 03｜信息架构与路由表

> 对齐仓内 `apps/studio/src/app/router.tsx` 既有骨架与 `docs/product/studio/api-contract.openapi.yaml` 全量接口。
> 壳层形态依据 `source/DESIGN.md §5`：`≥1200px` 为固定 `68px` 窄侧栏（品牌标识 + 5 个一级导航 + 底部账户菜单）；`<1200px` 为单行 `56px` 顶栏（完整短名不换行 + 右侧账户菜单）。

## 1. 一级导航与当前已定路由

| 导航位 | 中文名 | 英文短名（`68px` / `<1200px`） | 悬停全称（英） | 路由 | 对应页面规格 | 进入方式 | 返回路径 |
| :---: | --- | --- | --- | --- | --- | --- | --- |
| 默认 | — | — | — | `/` | 重定向至 `/create` | 官网/书签直达 | — |
| 一级 #1 | 创作 | Create | Create Video | `/create` | [02-create.md](pages/02-create.md) | 侧栏/顶栏、品牌简标、登录后默认 | — |
| 一级 #2 | 项目 | Projects | Video Projects | `/projects` | [03-projects-list.md](pages/03-projects-list.md) | 侧栏/顶栏、创作提交后跳转 | `/create` |
| 子页 | 项目工作区 | Workspace | Project Workspace | `/projects/:projectId` | [04-project-workspace.md](pages/04-project-workspace.md) | 项目卡片、全局长任务条、卖点页“返回项目”、资产来源链接 | `/projects` |
| 一级 #3 | 商品 | Products | Products | `/products` | [05-products-and-facts.md](pages/05-products-and-facts.md) | 侧栏/顶栏 | — |
| 子页 | 商品与卖点核对 | Facts | Selling Points | `/products/:productId`（支持 `#fact-:factId`） | [05-products-and-facts.md](pages/05-products-and-facts.md) | 商品行、创作提交跳卖点确认、镜头抽屉“核对卖点记录” | `/products` 或来源项目 |
| 一级 #4 | 资产库 | Assets | Assets | `/assets`（支持 `?asset=:assetId`） | [06-assets.md](pages/06-assets.md) | 侧栏/顶栏、成片区“查看资产库” | — |
| 一级 #5 | 用量与点数 | Credits | Credits & Usage | `/billing` | [07-billing-credits.md](pages/07-billing-credits.md) | 侧栏/顶栏、余额不足提示链接 | — |
| 账户菜单 | 账户 | Account | Account | `/account` | [08-account.md](pages/08-account.md) | 侧栏底部/顶栏右侧头像菜单 | 来源页 |

### 认证与系统状态路由（无主导航壳层）

| 路由 | 页面 | 进入方式 | 返回/恢复路径 |
| --- | --- | --- | --- |
| `/login` | 登录入口页 | 未登录访问受保护路由、登出后 | 走 `GET /api/v1/auth/login` 回跳原目标地址 |
| `/auth/callback` | 登录回调页 | 统一身份服务回调 | 成功后跳转 `return_to`（默认 `/create`） |
| `/403` | 无权限页 | 租户无权或资源越权 | 切换团队或返回 `/projects` |
| `/session-expired` | 会话已过期页 | 任意请求返回 `401` | 重新登录并保留原路径 |
| `*` | 页面未找到（404） | 无效路径 | 返回 `/create` 或 `/projects` |

### 受控嵌入预留（F5 / AD-9）

- 现有 `apps/studio/src/app/EmbedContext.tsx` 已预留宿主机上下文接入点；未来 `/embed/*` 受控嵌入由 F5 会话设计（不在 F0 展开）。

### 明确不进侧栏的能力

- 供应商模型密钥配置、账本人工对账、死信重试与诊断包统一留在内部运营台 `/ops/`（冻结的 `apps/web`）。

## 2. 路线图预留路由表（B7 / B8 / B9）

> **强制规则（设计原则第 7 条）**：以下后端接口与假数据已并入仓内 `docs/product/studio/`，但前端页面规格不在本会话编写。**所有条目均由 F4 / F6 实现；在对应前端会话交付且后端对应 `feature_flags` 为 `true` 前，界面上不显示任何入口、占位按钮或“敬请期待”提示。**

| 后端会话 / 数据契约 | 实现会话 | 入口位置 | 预留路由 | 门控开关（`GET /api/v1/studio/metadata`） | 当前状态 |
| --- | :---: | --- | --- | --- | --- |
| **B7 爆款复刻**（`05-viral-replication.json`） | **F4** | `/create` 第 4 种输入标签（参考视频）；`/projects` 二级标签“复刻任务” | `/replications`、`/replications/:jobId` | `feature_flags.reference_video_intent && feature_flags.viral_replication` | **由 F4 实现，交付前不显示入口** |
| **B8 批量多版本**（`05-batches-aspect-quotas.json`） | **F4** | `/create` 批量模式开关；`/projects` 二级标签“批量任务” | `/batches`、`/batches/:batchId` | `feature_flags.batch_variants` | **由 F4 实现，交付前不显示入口** |
| **B8 一键多尺寸**（`05-batches-aspect-quotas.json`） | **F4** | `/projects/:projectId` 顶部成片条“生成多尺寸”抽屉按钮 | `/projects/:projectId` 内抽屉（派生产出独立子项目跳转 `/projects/:childId`） | `feature_flags.multi_aspect_ratio` | **由 F4 实现，交付前不显示入口** |
| **B8 租户配额**（`05-batches-aspect-quotas.json`） | **F4** | `/billing` 页面新增“并发与额度上限”卡片 | `/billing` 页内分区（无新路由） | `feature_flags.batch_variants`（或独立读取 `GET /api/v1/studio/quotas`） | **由 F4 实现，交付前不显示入口** |
| **B9 数字人形象与音色**（`06-avatar-dubbing.json`） | **F6** | `/projects/:projectId` 镜头详情抽屉内形象/音色与 AI 标识选项 | `/projects/:projectId` 内抽屉 | `feature_flags.avatar_dubbing` | **由 F6 实现，交付前不显示入口** |
| **B9 多语言卖点翻译**（`06-avatar-dubbing.json`） | **F6** | `/products/:productId` 二级标签“多语言卖点” | `/products/:productId?tab=translations` | `feature_flags.avatar_dubbing` | **由 F6 实现，交付前不显示入口** |
| **B9 多语言配音派生**（`06-avatar-dubbing.json`） | **F6** | `/projects/:projectId` 顶部成片条“生成多语言版本”操作 | `/projects/:projectId/locales`（独立子页或派生产出子项目 `/projects/:childId`） | `feature_flags.avatar_dubbing` | **由 F6 实现，交付前不显示入口** |

## 3. 路由命名与导航卫生约定

1. 全部路由采用小写连字符英文路径，禁止出现内部模块缩写（如 `sv-agent`）或工程编号（如 `s1-s6`）。
2. 从镜头抽屉跳往 `/products/:productId#fact-:factId` 时，携带来源状态（`state.fromProjectId`），商品页顶部显示“返回项目”按钮。
3. 浏览器 URL **不得**携带任何登录令牌、会话 ID 或敏感密钥参数。
