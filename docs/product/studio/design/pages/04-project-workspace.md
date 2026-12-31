# 页面规格 04｜项目工作区（核心页）

> 路由：`/projects/:projectId` · 设计原则 #2、#3、#4、#5、#6
> 预留扩展标注：一键多尺寸（B8/F4）、数字人形象音色与 AI 标识（B9/F6）、多语言派生（B9/F6）在对应前端会话交付且开关开启前**不显示入口**。

## 1. 区块划分与数据来源

| 区块 | 内容 | 接口 / Schema / 字段 |
| --- | --- | --- |
| 顶部成片条（吸顶 50px+ 紧凑条） | 返回项目、项目标题、总时长/尺寸、已预扣/已结算/已退回点数（带“暂定”）、主操作按钮（“生成全部” / “合成成片” / “取消”） | `GET /api/v1/studio/video-projects/{project_id}`（`id`, `title`, `status`, `target_duration_seconds`, `aspect_ratio`, `storyboard_id`, `is_legacy_single_clip`, `credits_reserved`, `credits_settled`, `credits_released`, `provisional`, `latest_event_sequence`, `final_video_url`, `delivery_envelope_ready`）；操作：`POST .../shots/generate-all`、`POST .../assemble`、`POST .../cancel`、`POST .../budget-override`（缺 `product_id`/`fast_mode` 见 `C-01`/`C-04`） |
| 四道闸门进度条 | `脚本 → 关键帧 → 片段 → 成片` 四步，显示当前待决策闸门与“批准 / 退回修改”按钮 | `gates[]`（`gate_key`, `status`, `updated_at`）；决策：`POST .../gates/{gate_key}`（`decision`, `rationale`） |
| 中间分镜条 | 横向可滚动镜头卡片列表：序号、关键帧缩略图、时长、口播两行、状态徽章、转场标签、单镜生成/重生成按钮、前移/后移重排、新增/删除镜头；旧单片段项目只读提示 | `GET .../shots`（`total_duration_seconds`, `is_legacy_single_clip`, `items[]`: `id`, `position`, `visual_prompt`, `voiceover_text`, `caption_text`, `duration_seconds`, `transition_type`, `bound_fact_ids`, `status`, `current_version`, `keyframe_url`, `clip_url`, `credits_used`, `invalidated_downstream`, `updated_at`）；写操作：`POST .../shots`、`PATCH .../shots/{shot_id}`、`DELETE .../shots/{shot_id}`、`PUT .../shots/order`、`POST .../shots/{shot_id}/generate`、`POST .../shots/{shot_id}/regenerate`、`POST .../shots/{shot_id}/cancel`（缺字段见 `C-02`） |
| 右侧镜头详情抽屉（`400px`） | 画面描述、口播、字幕编辑、时长、转场自定义下拉、绑定卖点标签（点击带锚点回跳 `/products/:productId#fact-:factId`）、单镜生成/重生成（旁带点数预估）、历史版本列表（回看失败原因与每版点数） | `PATCH .../shots/{shot_id}`、`GET .../shots/{shot_id}/versions`（`version`, `status`, `clip_url`, `keyframe_url`, `credits_charged`, `error_code`, `created_at`）；回跳受 `C-01` 影响 |
| 成片预览与技术评审区 | 合成完成后展开：自绘视频播放器（字幕开关、比例自适应）、13 项技术评审列表（通过/警告/失败）、下载成片、下载交付包（`.sagepack`）、交付信息抽屉（指纹、引用卖点、已知未知项）、“已存入资产库 · 查看”（见 `C-09`） | `GET .../review`（`verdict`, `checks[]`, `artifact_present`, `subtitle_present`）、`GET .../artifact`、`GET .../delivery-envelope`（`content_hash`, `evidence_refs`, `known_unknowns`, `acceptance_status`）、`GET .../delivery-bundle` |
| 实时事件连接 | 打开先拉快照记录 `latest_event_sequence`，随后订阅 SSE，断线带 `Last-Event-ID` 续传 | `GET /api/v1/video-projects/{project_id}/events/stream?after_sequence=<seq>` |

## 2. 八种状态表

| 状态 | 表现与可用操作 |
| --- | --- |
| 加载 | 顶部成片条与分镜条展示骨架占位（4 张等高分镜骨架卡）；禁用生成与合成按钮 |
| 空 | 新建项目尚无镜头时，中间分镜区显示 `EmptyStateBlock`（“还没有分镜镜头” + “添加第一个镜头”主按钮） |
| 错误 | 项目加载失败时保留页面返回入口，块内显示人话原因（无扣点）与“重试”；单个动作失败（如编辑冲突）弹内联提示不清空输入 |
| 无权限 | `403` 时显示无权访问此项目并引导切换团队或返回 `/projects`；`404` 提示项目不存在或不属于当前团队 |
| 部分失败 | **核心场景**：如 5 个镜头中镜头 3 失败，其余 4 个保持钢蓝“已完成”；镜头 3 卡片显示珊瑚“生成失败”与“预扣 100 点已自动退回（未扣点）”，提供“重新生成此镜头”按钮 |
| 生成中 | 生成中的镜头卡片显示 `5px` 钢蓝进度条与骨架脉冲；顶部显示“取消”按钮；用户可离开页面，右下角 `GlobalTaskBar` 保持同步 |
| 已取消 | 项目级取消后顶部显示三桶统计：“{a} 个已完成保留 · {b} 个已取消（退回 {c} 点） · {d} 个等待对账”，区分清晰不混淆 |
| 等待对账 | 对应镜头与顶部点数条明确显示“等待对账：结果核实前对应 {n} 点先冻结，不会重复扣费”，禁用该镜重发按钮 |

## 3. 中英文文案表

| 位置 | 中文 | English |
| --- | --- | --- |
| 成片条按钮 | 生成全部 / 合成成片 / 取消项目 | Generate all / Assemble video / Cancel project |
| 四道闸门 | 脚本 / 关键帧 / 片段 / 成片 | Script / Keyframes / Clips / Final |
| 闸门操作 | 批准并继续 / 退回修改 | Approve and continue / Request changes |
| 镜头操作 | 生成 / 重新生成 / 历史版本 / 编辑详情 | Generate / Regenerate / Version history / Edit details |
| 排序按钮（键盘等效） | 前移 / 后移 | Move earlier / Move later |
| 下游失效提醒 | 文案已修改，需要重新生成本镜头与成片 | Copy changed. Regenerate this shot and reassemble |
| 卖点追溯链接 | 查看卖点确认记录 | View selling point verification |
| 失败人话提示 | 镜头画面生成未成功，本次预扣 {n} 点已自动退回（未扣点），可单独重试 | Shot generation failed. {n} reserved credits were released automatically. You can retry this shot |
| 等待对账提示 | 结果核实前对应 {n} 点先冻结，请勿重复提交 | {n} credits are held while the result is verified. Do not resubmit |
| 评审标题 | 技术评审（{passed}/{total} 项通过） | Quality check ({passed}/{total} passed) |
| 交付区按钮 | 下载成片 / 下载交付包 / 交付信息 / 查看资产库 | Download video / Download bundle / Delivery info / Open in Assets |
| 资产提示 | 成片已自动存入资产库 | Final video is saved in Assets |

## 4. 键盘操作与焦点顺序

1. Tab 顺序：返回项目 → 顶部成片条操作按钮 → 四道闸门批准按钮 → 分镜卡依次排列（卡片主体打开抽屉，随后卡片内重生成/前移/后移按钮）→ 新增镜头 → 成片预览播放器（空格播放/暂停）→ 交付按钮。
2. 分镜重排必须提供无拖放键盘方式（“前移”/“后移”按钮或聚焦卡片后 `Alt + ←/→`），每次操作后通过 `aria-live="polite"` 播报新位置。
3. 打开镜头详情抽屉时焦点移至抽屉标题，启用焦点陷阱；按 `ESC` 关闭抽屉后焦点精准回到触发该抽屉的分镜卡。
