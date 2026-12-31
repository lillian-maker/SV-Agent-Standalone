# 页面规格 06｜资产库

> 路由：`/assets`（支持 `?asset=:assetId` 详情抽屉）

## 1. 区块划分与数据来源

| 区块 | 内容 | 接口 / Schema / 字段 |
| --- | --- | --- |
| 筛选工具栏（50px 形态） | 资产类型分段切换（全部 / 成片 / 片段 / 图片 / 配音）、关联商品自定义下拉（`≥8` 项带实时搜索）、搜索框、是否显示已归档 | `GET /api/v1/studio/media-assets`（`cursor`, `limit`, `asset_kind`, `product_id`, `q`, `include_archived`）；商品选项 `GET /api/v1/media-assets/products`（`product_id`, `title`） |
| 资产网格 | 每张纯白卡片含预览缩略图、标题、类型徽章、时长、ISO 创建日期、标签、快捷操作（预览 / 下载 / 复用） | `StudioMediaAssetItem`: `id`, `title`, `asset_kind`, `source_project_id`, `duration_seconds`, `mime_type`, `file_url`, `downloadable`, `reusable`, `tags[]`, `created_at`（缺 `thumbnail_url`/`aspect_ratio`/`source_project_title` 见 `C-07`） |
| 资产详情抽屉 | 播放器或高清图预览、来源项目链接、文件指纹摘要（折叠显示，不默认铺长哈希）、已知未知项（`known_unknowns`）、“下载”“复用到新项目”按钮 | `GET /api/v1/studio/media-assets/{asset_id}`；下载 `GET /api/v1/media-assets/{asset_id}/file`（配 `POST /api/v1/auth/resource-tickets`）；复用 `POST /api/v1/studio/media-assets/{asset_id}/reuse` |
| 分页加载区 | 游标分页“加载更多” | `next_cursor`, `has_more` |

## 2. 八种状态表

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 展示 8 张等高骨架卡，保留筛选栏 |
| 空 | 暂无资产显示 `EmptyStateBlock`（“还没有资产，完成项目后成片会自动保存在这里” + “去创作”）；筛选无结果提供“重置筛选” |
| 错误 | 加载失败或下载票据失效时块内提示人话原因与“重试”，不跳白屏 |
| 无权限 | `403` 时提示无权访问当前团队资产，或该资产不支持下载（禁用按钮并标明原因） |
| 部分失败 | 不适用（列表只读查询；单次预览失败仅影响抽屉内预览框，不影响网格其余资产） |
| 生成中 | 若存在正在后台合成的项目，右下角 `GlobalTaskBar` 保持显示，成片完成后提示刷新或自动更新 |
| 已取消 | 若在“复用到新项目”弹窗中点击取消，关闭弹窗且不创建草稿 |
| 等待对账 | 不适用（资产库管理已产出的可用素材，不涉及扣费冻结） |

## 3. 中英文文案表

| 位置 | 中文 | English |
| --- | --- | --- |
| 标题 | 资产库 | Assets |
| 类型筛选 | 全部 / 成片 / 片段 / 图片 / 配音 | All / Final videos / Clips / Images / Voiceover |
| 商品筛选 | 全部商品 | All products |
| 操作按钮 | 预览 / 下载 / 复用到新项目 | Preview / Download / Reuse in new project |
| 来源链接 | 查看来源项目 | View source project |
| 未知项标题 | 已知说明 | Known limitations |
| 空态标题 | 资产库还是空的 | No assets yet |
| 空态说明 | 完成视频项目后，成片、片段与配音会自动归档到这里 | Final videos, clips, and voiceovers appear here automatically |
| 复用弹窗标题 | 基于此资产创建新项目 | Start a new project from this asset |

## 4. 键盘操作与焦点顺序

1. Tab 顺序：类型分段切换（方向键）→ 关联商品下拉 → 搜索框 → 各资产卡（回车打开详情抽屉）→ 加载更多。
2. 抽屉内 Tab：关闭 → 预览控制 → 来源项目链接 → 下载 → 复用到新项目；`ESC` 关闭并归还焦点。
3. 复用提交前弹出轻量表单填写标题、目标时长、画面尺寸，提交后跳转新创建的 `/projects/:newId`。
