# 页面规格 01｜登录、回调与系统状态页

> 路由：`/login`、`/auth/callback`、`/403`、`/session-expired`、`*`（404） · 无主导航壳层 · 画布：`#F8F9FB` 居中纯白卡片（`max-width: 420px`）

## 1. 区块划分与数据来源

| 区块 | 内容 | 接口 / Schema / 字段 |
| --- | --- | --- |
| 品牌头 | 产品简标（`PVW`）+ 产品名 + 一句定位 | 本地 `config/product-identity.json`（`display_name_zh` / `display_name_en` / `short_mark`） |
| 主操作区（`/login`） | “使用 Sage 账号登录”按钮；可选“帮助 / 服务条款 / 隐私政策”页脚链接 | `GET /api/v1/auth/login`（带安全校验后的 `return_to`）；页脚链接来自 `GET /api/v1/studio/metadata`（`links.*`，允许为 `null`） |
| 回调态（`/auth/callback`） | 登录处理中骨架与失败重试提示 | `GET /api/v1/auth/callback` → 成功后拉 `GET /api/v1/auth/session`（`display_name`, `active_tenant`, `tenants`）与 `GET /api/v1/auth/csrf`（`csrf_token`, `header_name`） |
| 403 无权限（`/403`） | 原因说明 + “切换团队”/“返回项目” | `GET /api/v1/auth/session`（`tenants[]`: `tenant_id`, `name`, `role`）；`POST /api/v1/auth/tenants/switch` |
| 会话已过期（`/session-expired`） | 过期提示（珊瑚色微图标）+ “重新登录” | `GET /api/v1/auth/login?return_to=<原路径>` |
| 404 未找到（`*`） | 提示页面不存在 + “回到创作”/“查看项目” | 无接口调用 |

> 浏览器安全红线：不渲染令牌输入框，不把令牌存入浏览器存储或 URL；所有认证状态依赖同源 `__Host-` `HttpOnly` Cookie。

## 2. 八种状态表

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | `/auth/callback` 显示圆形线性进度指示 + “正在完成登录”提示；禁用重复点击 |
| 空 | 不适用（系统入口页无集合列表） |
| 错误 | `/login` 与 `/auth/callback` 失败时在卡片内显示 `#FFF4F2` 风险提示框（`#C24838` 文字），说明原因（无扣点风险）与“重新尝试”按钮 |
| 无权限 | `/403` 独立页，说明当前团队无权访问该资源；若用户有多个团队提供切换入口，否则提供“返回项目”与“退出登录” |
| 部分失败 | 不适用（单步认证动作，无多子项并发） |
| 生成中 | 不适用（非视频生产页面） |
| 已取消 | 若在身份服务页面取消登录，回调页显示“您已取消登录，未产生任何操作”与“重新登录”按钮 |
| 等待对账 | 不适用（认证页不涉及点数预扣与对账） |

## 3. 中英文文案表

| 位置 | 中文 | English |
| --- | --- | --- |
| `/login` 标题 | 登录商品短视频工作台 | Sign in to Product Video Workbench |
| `/login` 副标题 | 使用 Sage 账号开始创作，卖点可核对，成片可追溯 | Sign in with your Sage account to create verified product videos |
| 主按钮 | 使用 Sage 账号登录 | Sign in with Sage Account |
| 回调中 | 正在验证登录状态 | Completing sign-in |
| 回调失败 | 登录未能完成，请重试；账号与点数未受影响 | Sign-in could not be completed. Please try again. Your account and credits were not affected |
| `/403` 标题 | 当前团队无权访问此页面 | Access denied for this workspace |
| `/403` 操作 | 切换团队 / 返回项目列表 | Switch workspace / Back to projects |
| `/session-expired` 标题 | 登录已过期，请重新登录 | Your session has expired |
| `/session-expired` 按钮 | 重新登录并返回原页面 | Sign in again |
| `404` 标题 | 找不到该页面 | Page not found |
| `404` 按钮 | 回到创作首页 | Go to Create |

## 4. 键盘操作与焦点顺序

1. 进入页面后，焦点自动落在页面主 `h1` 或主操作按钮上（`/login` 优先聚焦主按钮；`/403` 与 `404` 聚焦主恢复按钮）。
2. Tab 顺序：主按钮 → 次按钮（如有）→ 页脚链接（帮助 / 服务条款 / 隐私政策）。
3. 任意错误横幅带 `role="alert"`，出现时立即播报，无需手动聚焦。
