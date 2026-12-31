# 页面规格 03｜项目列表

> 路由：`/projects` · 预留入口标注：B7 复刻任务（`/replications`）与 B8 批量任务（`/batches`）由 F4 实现，在开关开启前不显示二级标签。

## 1. 区块划分与数据来源

| 区块 | 内容 | 接口 / Schema / 字段 |
| --- | --- | --- |
| 页头与筛选栏（50px 形态） | 标题“项目”、状态自定义下拉（全部/草稿/生成中/待确认/已完成/失败/已取消/等待对账/已阻塞）、搜索框、“显示已归档”自定义勾选框、右侧“新建视频”主按钮（跳 `/create`） | `GET /api/v1/studio/video-projects`（查询参数：`cursor`, `limit`, `status`, `include_archived`, `q`） |
| 项目卡片网格 | 每张卡片含比例缩略图、项目名、状态徽章、时长/尺寸、镜头完成数（如 `4/5 镜头`）、已用点数（带“暂定”标记）、ISO 更新日期、快捷菜单（打开/归档/取消） | 响应 `StudioProjectSummary`: `id`, `title`, `status`, `thumbnail_url`, `target_duration_seconds`, `aspect_ratio`, `shot_count`, `completed_shot_count`, `credits_used`, `provisional`, `updated_at`（注：缺 `is_archived`/`fast_mode`，见 `C-06`） |
| 分页加载区 | 游标分页“加载更多”按钮（无页码猜测） | `next_cursor`, `has_more` |
| 行内/卡片操作 | 归档 / 取消归档 | `POST /api/v1/video-projects/{project_id}/archive`、`/unarchive` |

## 2. 八种状态表

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 展示 6 张与实际卡片等高的骨架卡，保留筛选栏与标题 |
| 空 | 无项目时显示 `EmptyStateBlock`（线性胶片图标 + “还没有视频项目” + “去创作”按钮）；筛选无结果时显示“没有符合条件的项目” + “重置筛选” |
| 错误 | 列表请求失败保留筛选栏与上次有效数据（如有），块内显示 `#FFF4F2` 错误提示（说明未产生扣点）与“重试”按钮 |
| 无权限 | `403` 时跳转或块内提示当前团队无权查看项目，提供“切换团队” |
| 部分失败 | 项目内部分镜头失败时，项目卡右上角显示珊瑚“部分失败”微徽章与 `4/5 镜头`，点击直达工作区重做失败镜头 |
| 生成中 | 卡片展示 `5px` 钢蓝进度条与实时状态标签“生成中”；若用户刚离开正在生成的项目，卡片与右下角 `GlobalTaskBar` 状态同步 |
| 已取消 | 卡片状态徽章为中性“已取消”，文字注明已退回未结算点数，仍支持打开查看已完成镜头 |
| 等待对账 | 卡片状态徽章为中性/风险提示“等待对账”，悬停说明“结果核实前对应点数先冻结” |

## 3. 中英文文案表

| 位置 | 中文 | English |
| --- | --- | --- |
| 标题 | 项目 | Projects |
| 新建按钮 | 新建视频 | New video |
| 搜索占位 | 搜索项目名称 | Search projects |
| 归档开关 | 包含已归档 | Show archived |
| 卡片进度 | {done}/{total} 镜头完成 | {done}/{total} shots ready |
| 卡片点数 | 已用 {n} 点（暂定） | {n} credits used (Provisional) |
| 状态标签 | 草稿 / 生成中 / 待确认 / 已完成 / 失败 / 已取消 / 等待对账 / 已阻塞 | Draft / Generating / Awaiting review / Completed / Failed / Cancelled / Pending reconciliation / Blocked |
| 空态标题 | 还没有视频项目 | No video projects yet |
| 空态按钮 | 去创作第一条视频 | Create your first video |
| 加载更多 | 加载更多 | Load more |

## 4. 键盘操作与焦点顺序

1. Tab 顺序：页面主按钮“新建视频”→ 状态自定义下拉（方向键/回车/ESC）→ 搜索框 → 显示已归档复选框（空格）→ 各项目卡片（整卡可回车打开，快捷操作按钮独立聚焦）→ “加载更多”。
2. 重置筛选后焦点回到状态下拉触发器。
3. 归档/取消归档成功后通过 `aria-live="polite"` 播报，不强行跳走焦点。
