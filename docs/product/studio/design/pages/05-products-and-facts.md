# 页面规格 05｜商品列表与卖点核对

> 路由：`/products`、`/products/:productId`（支持 `#fact-:factId` 回跳高亮） · 设计原则 #3（卖点有据是看得见的）
> 预留扩展标注：B9“多语言卖点翻译”标签页（`/products/:productId?tab=translations`）由 F6 实现，在开关开启前不显示入口。

## 1. 区块划分与数据来源

| 页面 / 区块 | 内容 | 接口 / Schema / 字段 |
| --- | --- | --- |
| `/products` 页头与搜索 | 标题“商品”、搜索框、“导入商品链接”按钮、“手动新增商品”按钮 | `GET /api/v1/studio/products`（`cursor`, `limit`, `q`）；`POST /api/v1/product-imports`（`url`）+ 轮询 `GET /api/v1/jobs/{job_id}`；`POST /api/v1/studio/products` |
| `/products` 商品列表 | 缩略图、商品名、卖点四态计数徽章（待确认/已确认/已驳回/已锁定）、ISO 更新日期 | `StudioProductSummary`: `product_id`, `title`, `thumbnail_url`, `fact_counts`, `updated_at` |
| `/products/:productId` 摘要头 | 商品图、名称、描述；若从项目工作区跳来，显示“返回项目”按钮；顶部红线说明“仅已确认或已锁定的卖点可用于口播和字幕” | `GET /api/v1/studio/products/{product_id}`（`product_id`, `title`, `description`, `images[]`, `facts[]`, `updated_at`；缺源链接与引用项目列表见 `C-05`） |
| 卖点核对表（核心） | 批量操作工具条（自定义全选、批量确认/锁定/驳回）；逐行 `SellingPointRow`：原文 `data-verbatim`、来源徽标（`页面结构化提取` `source_field` / `商家填写` `user_assertion`）、证据摘录、引用项目数、状态徽章、单行确认/驳回/锁定操作 | `ProductFactOutput`: `id`, `claim_type`, `claim`, `evidence_kind`, `evidence_excerpt`, `status`, `referenced_project_count`, `updated_at`；`PATCH .../facts/{fact_id}`、`POST .../facts/batch-status`（返 `updated_count`, `impacted_project_ids`） |
| 新增卖点表单 | 填写类别、卖点表述、来源说明（始终创建为 `proposed`，界面诚实标注“商家填写”） | `POST /api/v1/products/{product_id}/facts`（`claim_type`, `claim`, `evidence_excerpt`） |

## 2. 八种状态表

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 列表与卖点表显示等高行骨架占位 |
| 空 | 无商品显示 `EmptyStateBlock`（“还没有商品” + “导入链接或手动添加”）；商品无卖点时引导“添加第一条卖点” |
| 错误 | 导入被 SSRF 安全策略拦截或非 Schema.org 页面时，内联提示“无法从该链接读取商品结构化信息，请改为上传图片和手动填写卖点”；状态冲突（`409`）提示刷新快照 |
| 无权限 | `403` 时提示当前团队无权编辑商品或卖点，提供“切换团队” |
| 部分失败 | 批量确认/驳回若部分卖点受保护不可变更，保留失败行并提示哪些已更新、哪些需要手动解锁处理 |
| 生成中 | 链接导入任务处于 `queued/running` 时，商品头部显示“正在提取商品卖点”与进度指示（非视频扣点任务） |
| 已取消 | 导入任务如被中止或失败，提示“本次导入未完成，未扣点”并提供重新导入入口 |
| 等待对账 | 不适用（商品与卖点操作不涉及外部付费视频调用） |

## 3. 中英文文案表

| 位置 | 中文 | English |
| --- | --- | --- |
| 页面标题 | 商品与卖点 | Products & Selling Points |
| 红线提示 | 只有已确认或已锁定的卖点可用于口播和字幕，待确认与已驳回卖点会被拦截 | Only confirmed or locked selling points may be used in voiceover and captions |
| 来源徽标 | 页面结构化提取 / 商家填写 | Page structured data / Merchant declared |
| 状态徽标 | 待确认 / 已确认 / 已驳回 / 已锁定 | Pending review / Confirmed / Rejected / Locked |
| 行操作 | 确认可用 / 驳回 / 锁定 | Confirm / Reject / Lock |
| 批量操作 | 批量确认所选 / 批量锁定 / 批量驳回 | Confirm selected / Lock selected / Reject selected |
| 影响提示 | 已更新 {n} 条卖点，会影响 {m} 个进行中的项目 | Updated {n} selling points affecting {m} active projects |
| 不可用提示 | 待确认卖点不可用于口播和字幕，请先确认 | Pending review and unavailable for voiceover until confirmed |

## 4. 键盘操作与焦点顺序

1. Tab 顺序：返回（如有）→ 导入链接/新增商品 → 搜索框 → 批量全选自定义复选框 → 各卖点行复选框 → 行内操作按钮（确认/驳回/锁定）→ 新增卖点表单。
2. 带 `#fact-:factId` 进入页面时，平滑滚动至该行（尊重 `prefers-reduced-motion`），用 `#EEF4FB` 柔底高亮并聚焦该行标题。
3. 驳回已被项目引用的卖点时弹出 `ConfirmDialog`，明确受影响项目数量，ESC 取消后焦点返回原“驳回”按钮。
