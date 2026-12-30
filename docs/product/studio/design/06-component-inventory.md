# 06｜组件清单（供 F1 落地）

> 分类依据：对照 `source/DESIGN.md §4` 与 `source/components-manifest.json`（仅 4 个参考变体 + 15 个组件令牌）。
> 全部组件均禁止硬编码颜色/字号/圆角，严禁原生 `<select>` 与 `<input type="checkbox">`。

## 1. 规范已有（12 项，直接复用令牌）

| 组件 | 对应规范令牌 | 变体 | 状态 | 无障碍 / 键盘 |
| --- | --- | --- | --- | --- |
| PrimaryButton | `components.button-primary` | 默认 | 默认 / 悬停 / 按下 / 聚焦 / 禁用 / 加载中 | `button`，回车/空格，`focus-visible` |
| SecondaryButton | `components.button-secondary` | 默认 / 破坏性文字变体 | 默认 / 悬停 / 聚焦 / 禁用 | `button`，破坏性操作配二次确认 |
| SegmentedControl | `segment-track` / `segment-active` / `segment-inactive` | 2～4 项切换 | 选中 / 未选中 / 聚焦 | `role="tablist"` + 方向键；文字用 `#334155`（`#G-15`） |
| Card | `components.card` | 主卡片（`rounded.xl` + 主卡阴影） | 默认 / 可点击悬停 | 语义 `article`/`section`，严禁盒中盒 |
| SurfaceWell | `components.surface-well` | 浅底槽（`#F8F9FB`） | 静态 | 无硬边框、无阴影 |
| CustomSelect | `select-trigger` / `select-popover` | 普通 / 带搜索（`≥8` 项） | 关闭 / 展开 / 近底上翻 / 选中 / 禁用 | `role="listbox"`，上下键/回车/ESC |
| CustomCheckbox | `components.checkbox-custom` | 单独 / 批量全选（半选） | 未选 / 已选 / 半选 / 禁用 | `role="checkbox"`，`aria-checked`，空格切换 |
| RiskBadge | `components.badge-p0` | 失败 / 已拦截 / 余额不足 | 静态 | `role="status"`，`#C24838` on `#FFF4F2` |
| NeutralBadge | `components.badge-neutral` | 排队中 / 草稿 / 已取消 / 待确认 | 静态 | `role="status"`，文字用 `#334155`（`#G-15`） |
| SidebarRail | `components.sidebar-rail` | `68px` 固定窄侧栏 | 默认 / 当前激活 / 悬停全称 | `nav` + `aria-current="page"` |
| StickyBar | `components.filter-bar` | 50px 吸顶成片条/筛选栏 | 默认 / 吸顶 | 单行不溢出 |
| GlassTooltip | `components.tooltip-glass` | 全称提示 / 口径说明气泡 | 隐藏 / 展开 / 近底上翻 | `role="tooltip"`，键盘聚焦触发 |

## 2. 规范已有需扩展（6 项）

| 组件 | 基于规范项 | 扩展内容 | 变体 / 状态 | 无障碍 / 键盘 |
| --- | --- | --- | --- | --- |
| StatusBadge | `badge-p0` / `badge-neutral` | 增加钢蓝已完成/暂定/锁态（`#EEF4FB` + `#396397`），**无绿色** | 成功钢蓝 / 风险珊瑚 / 中性灰 / 暂定 | 靠颜色+文字+图标三重区分 |
| TopbarNarrow | `sidebar-rail`（§5 响应式顶栏） | `<1200px` 切换为 `56px` 单行顶栏，保留 5 菜单短名与账户入口 | 默认 / 激活 | `overflow = 0`，不换行 |
| TextInput / Textarea | `select-trigger` 描边语言 | 创作大输入框、搜索框、镜头文案编辑框 | 默认 / 聚焦 / 错误 / 只读 / 禁用 | 显式 `<label>` + `aria-describedby` |
| ConfirmDialog | `card` + `button-*` | 扣点放宽确认、取消项目、删除镜头、驳回卖点弹窗 | 常规确认 / 破坏性确认 | `role="dialog"`，焦点陷阱，ESC 关闭 |
| DataTable | `card` + `light.border` | 卖点核对表、账目明细表、项目用量表 | 正常 / 加载骨架 / 空态 / 排序 | `table` + `th scope="col"`，数字 `tabular-nums` |
| ProgressBar | `bar-height: 5px` + `chart-steel-primary` | 镜头生成进度条、配额/任务进度条 | 进行中 / 完成 / 失败珊瑚段 | `role="progressbar"` + `aria-valuenow` |

## 3. 需新增（10 项，均已在 `02-spec-gaps.md` 提方案）

| 组件 | 关联缺口 | 变体 / 状态 | 核心约束 |
| --- | :---: | --- | --- |
| VideoPlayer | `#G-01` | 9:16 / 16:9 / 1:1 自适应、封面帧、字幕开关、下载 | 自绘纯瓷控制条，支持键盘空格播放/暂停 |
| StoryboardCard | `#G-02` | 待生成 / 生成中 / 完成 / 失败 / 已取消 / 等待对账 / 需重做 | 含单镜重生成按钮、前移/后移键盘重排 |
| ShotDetailDrawer | `#G-02` | 镜头详情、卖点回跳、转场、历史版本列表 | `400px` 宽，ESC 关闭，焦点回归原卡 |
| GateStepper | `#G-03` | 四道人工闸门（脚本/关键帧/片段/成片） | 已完成 / 待决策 / 未开始 / 快速模式跳过 |
| SkeletonCard | `#G-03` | 列表/工作区/商品页骨架占位 | 遵循 `prefers-reduced-motion` |
| CreditEstimateBar | `#G-04` | 按钮旁内联条：整数点 + 暂定胶囊 + 余额对比 | `provisional: true` 必显“暂定” |
| SellingPointRow | `#G-05` | 四态 + 来源徽标 + 原文 `data-verbatim` + 批量勾选 | 未确认明确不可用于口播，支持 `#fact-:id` 高亮 |
| UploadDropzone | `#G-06` | 待拖入 / 悬停激活 / 上传进度 / 校验失败 / 已上传 | 显示允许格式与大小上限 |
| GlobalTaskBar | `#G-07` | 展开任务卡 / 折叠胶囊 / 失败提醒 / 待对账提醒 | 右下角跨页常驻，不挤压首屏 |
| EmptyStateBlock | `#G-08` | 40px 浅灰圆底 + 线性图标 + 说明 + 单一主行动 | 零插画、零营销口号 |
