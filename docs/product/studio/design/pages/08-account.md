# 页面规格 08｜账户菜单与账户页

> 入口：桌面 `68px` 侧栏底部头像菜单 / `<1200px` `56px` 顶栏右侧头像菜单 → 独立页面 `/account`

## 1. 区块划分与数据来源

| 区块 | 内容 | 接口 / Schema / 字段 |
| --- | --- | --- |
| 头像弹出菜单 | 当前用户名与脱敏邮箱、当前团队与切换列表（自定义选择）、语言切换（`中文` / `English`）、“账户详情”、“退出登录” | `GET /api/v1/auth/session`（`display_name`, `email_masked`, `active_tenant`, `tenants[]`, `expires_at`）；切换：`POST /api/v1/auth/tenants/switch`；退出：`POST /api/v1/auth/logout`（`all_devices`） |
| `/account` 个人资料卡 | 只读展示头像首字、姓名、脱敏邮箱、当前会话到期时间（ISO 日期） | 同上 `SessionInfoOutput`（禁止展示 `user_id` 内部 ID） |
| `/account` 所属团队卡 | 列出用户所属全部团队与角色（所有者 / 管理员 / 成员 / 财务），一键切换当前工作团队 | `tenants[]`: `tenant_id`, `name`, `kind`, `role`；`POST /api/v1/auth/tenants/switch`（切换后清空 CSRF 并重拉业务查询） |
| `/account` 偏好与帮助卡 | 界面语言分段切换（`中文` / `English`，内存态/遵循安全规范不存令牌）、帮助中心/服务条款/隐私政策外链、“退出所有设备”破坏性操作（配二次确认） | `GET /api/v1/studio/metadata`（`links.help_url`, `terms_url`, `privacy_url`）；`POST /api/v1/auth/logout`（`all_devices: true`） |

## 2. 八种状态表

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 资料卡与团队列表显示骨架占位 |
| 空 | 正常登录至少有 1 个个人团队；若异常返回空列表，引导重新登录或联系支持 |
| 错误 | 切换团队失败（`403`）或退出失败时内联珊瑚色提示并保持当前有效团队不变 |
| 无权限 | 若团队已被管理员移除，切回时触发 `403` 说明并引导选择其他可用团队 |
| 部分失败 | 不适用（账户信息为单接口原子返回） |
| 生成中 | 若当前团队有项目正在生成，切换团队前弹出轻量提醒：“切换后原团队任务仍在后台继续运行”，确认后再切 |
| 已取消 | 若在“退出所有设备”确认弹窗中点击取消，保持登录状态 |
| 等待对账 | 不适用（账户页不涉及扣点与对账） |

## 3. 中英文文案表

| 位置 | 中文 | English |
| --- | --- | --- |
| 标题 | 账户 | Account |
| 分区标题 | 个人资料 / 所属团队 / 语言与帮助 / 安全 | Profile / Workspaces / Language & Help / Security |
| 角色映射 | 所有者 / 管理员 / 成员 / 账务管理员 | Owner / Admin / Member / Billing admin |
| 团队类型 | 团队工作区 / 个人工作区 | Team / Personal |
| 切换按钮 | 切换至此团队 | Switch to workspace |
| 当前徽章 | 当前使用 | Active |
| 退出按钮 | 退出当前设备 / 退出全部设备 | Sign out / Sign out all devices |
| 退出确认 | 退出全部设备后，其他浏览器也需要重新登录 | All other signed-in browsers will need to sign in again |

## 4. 键盘操作与焦点顺序

1. 头像菜单：点击/回车展开，`ESC` 关闭并归还焦点至头像按钮；内部用 Tab 或方向键遍历菜单项。
2. `/account` 页面 Tab 顺序：团队列表各“切换”按钮 → 语言分段切换 → 帮助/条款/隐私外链 → 退出当前设备 → 退出全部设备。
