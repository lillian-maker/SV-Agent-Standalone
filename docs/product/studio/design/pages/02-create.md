# 页面规格 02｜创作首页

> 路由：`/create`（`/` 默认重定向至此） · 设计原则 #1（第一屏就能开工）、#2（花钱前告知预估与“暂定”）、#7（隐藏未启用入口）

## 1. 区块划分与数据来源

| 区块 | 内容 | 接口 / Schema / 字段 |
| --- | --- | --- |
| 首屏主创作卡（主角） | 三选一输入模式分段切换（`商品链接` / `上传商品图` / `写一句想法`；**参考视频标签仅在 F4 交付且 `feature_flags.reference_video_intent=true` 时显示**）；大输入框或拖放上传区 | `POST /api/v1/studio/intents`（`intent_kind`, `product_url`, `idea_text`, `upload_ids`, `target_duration_seconds`, `aspect_ratio`, `fast_mode`）；上传走 `POST /api/v1/uploads` → `PUT .../content` → `POST .../complete` |
| 参数栏 | 时长（`15 秒` / `30 秒`）、画面尺寸（`9:16` / `16:9` / `1:1`）、快速模式自定义勾选框（带口径 `!` 气泡） | 选项来源：`GET /api/v1/studio/metadata`（`durations_seconds`, `aspect_ratios`, `upload_limits`, `feature_flags`） |
| 预估与提交行 | 浅底槽内联 `CreditEstimateBar`（整数点 + 拆分明细 + “暂定”胶囊 + 可用余额）+ 主按钮“开始生成” | `POST /api/v1/credits/estimate`（`estimated_credits`, `breakdown[]`, `price_card_version`, `provisional`, `available_credits`, `sufficient_balance`）；余额不足或为空时补查 `GET /api/v1/credits/balance`（契约缺口见 [09-contract-issues.md](../09-contract-issues.md) `C-08`） |
| 最近项目区 | 最多 4 条最近项目卡片（缩略图、标题、状态徽章、时长/尺寸、已用点数）+ “查看全部项目” | `GET /api/v1/studio/video-projects?limit=4`（`items[]`: `id`, `title`, `status`, `thumbnail_url`, `target_duration_seconds`, `aspect_ratio`, `shot_count`, `completed_shot_count`, `credits_used`, `provisional`, `updated_at`） |
| 模板区（暂不展示） | 产品规格 §2 提及模板入口，但当前契约无模板接口（见 `C-03`），遵守设计原则 #7 暂不渲染空架子 | 无 |

## 2. 八种状态表

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 元数据与最近项目加载期间显示骨架卡（高与目标卡一致，防布局跳动）；输入框骨架结束后自动聚焦 |
| 空 | 新用户无最近项目时，最近项目区显示简洁单行提示“还没有项目，在上方输入商品信息即可开工”，不喧宾夺主 |
| 错误 | 链接导入被拒/输入校验失败/预估失败：错误内联呈现在输入区或预估条下方（`#FFF4F2` + `#C24838`），保留用户输入不清空，告知“未扣点”与下一步操作（如“改为上传图片”） |
| 无权限 | 若 `POST /studio/intents` 或上传返回 `403`，提示当前团队无创作权限，并提供“切换团队”入口 |
| 部分失败 | 多图上传时若某 1 张失败（格式不符/超大小），仅该文件卡标红并支持单张移除或重试，已校验通过的图片保留 |
| 生成中 | 提交 `intents` 期间主按钮显示加载态并禁用重复提交；若存在其他后台生成项目，右下角 `GlobalTaskBar` 持续显示进度 |
| 已取消 | 若用户手动取消正在直传的文件，立即终止上传并从已选列表移除，不影响其余输入 |
| 等待对账 | 不适用（创作首页仅做预估与建草稿/导商品，不发起结果不明的付费外部生成） |

## 3. 中英文文案表

| 位置 | 中文 | English |
| --- | --- | --- |
| 页面标题 | 开始一条商品短视频 | Create a product video |
| 输入标签 1 / 2 / 3 | 商品链接 / 商品图文 / 想法描述 | Product link / Product media / Idea brief |
| 链接占位符 | 粘贴公开商品页面链接（如 https://shop.example.com/item） | Paste a public product page URL (e.g. https://shop.example.com/item) |
| 想法占位符 | 写下商品亮点、目标人群或希望强调的场景 | Describe the product highlights, audience, or key scene |
| 时长 / 尺寸标签 | 时长 / 画面尺寸 | Duration / Aspect ratio |
| 快速模式标签 | 快速模式（跳过分镜逐项确认） | Fast mode (skip manual storyboard review) |
| 快速模式说明 | 若暂无已确认卖点，系统仍会停在卖点核对页 | If no confirmed selling points exist, you will still review them first |
| 预估条 | 预计消耗 520 点 | Estimated 520 credits |
| 暂定胶囊 | 暂定 | Provisional |
| 余额注释 | 当前可用 2,480 点（1 点 = ¥0.1） | Available 2,480 credits (1 credit = ¥0.1) |
| 主按钮 | 开始生成 | Start creating |
| 错误：链接受限 | 暂不支持抓取此链接，未扣点。您可以改用上传图片或手动填写卖点 | This link could not be imported and no credits were used. Upload product images or enter details instead |
| 错误：余额不足 | 当前可用点数不足，还差 {n} 点，未扣点 | Insufficient credits ({n} more needed). No credits were charged |

## 4. 键盘操作与焦点顺序

1. Tab 顺序：跳过导航 → 主导航 → 输入模式分段切换（方向键左右切换）→ 大输入框/拖放区 → 时长分段 → 尺寸自定义下拉 → 快速模式复选框（空格切换）→ 口径 `!` 气泡 → “开始生成”主按钮 → 最近项目卡片 → 右下角全局任务条。
2. 在大输入框按 `Cmd/Ctrl + Enter` 可触发提交（前置校验通过时）。
3. 表单校验失败时，焦点自动移至第一个报错控件并通过 `aria-describedby` 读出错误原因。
