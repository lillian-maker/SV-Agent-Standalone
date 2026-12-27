# ADR 0020：统一分镜、独立镜头实体与多镜头合成（AD-3）

- 状态：`Proposed`（W0-2 草案，待 B2 设计闸门实施后更新为 `Accepted`）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B2（实施）
- 关联决策：[ADR 0008](0008-video-generation-runtime.md)、[ADR 0009](0009-paid-submit-fencing-and-reconciliation.md)、[ADR 0011](0011-video-outbox-bounded-worker-and-parallel-api-retirement.md)、[ADR 0016](0016-points-ledger-versioned-pricing-and-budget-attribution.md)

## 背景

现状核实（W0-1 `verification-ledger.md` G2/G3 动态确认）证明：① “商品事实 → 脚本 → 分镜”产线批准的 `storyboard_versions` 与 `video_projects` 完全互不引用；② 视频执行器 `_video` 即使面对上游 3 个计划镜头，仍只发 1 次视频提交请求并写入单个 `clips/seedance_clips.mp4`（5 秒成片）；③ 视频分支丢弃了 `last_frame_url`、`reference_image_urls`、`audio`、`multi_shot`、`seed` 等端口字段；④ `ffmpeg_assembler.py` 仅支持固定音量 `amix`，缺乏视频 `xfade` 转场与口播时背景音乐自动压低；⑤ 迁移 `0020`/`0030` 建立的 `uq_vpsa_active_video_image` 锁在 `(project_id, step_key, operation)` 上，不含镜头维度，直接阻断同项目多镜头并发生成。

## 决定

1. **产线合一（不可变分镜绑定）**：视频项目新增可选且绑定后不可变的 `source_storyboard_version_id` 与 `source_script_version_id` 引用；切换分镜必须新建项目或复制新轮次。
2. **独立镜头实体与只追加版本（数据边界）**：新增 `video_project_shots`（顺序、时长、画面描述、口播、字幕、绑定卖点 ID、转场、状态、`current_version_id`）与只追加 `video_project_shot_versions`（每次重生成新增版本，旧版本与产物永久可查）。
   - 绑定已批准分镜的项目：在创建事务内把分镜条目**拷贝展开**为初始镜头，保留已确认/锁定的 `bound_fact_ids`（修改文案不影响历史 `storyboard_versions`）。
   - 未绑定分镜的新建项目（一句话开工 / 快速模式）：前序脚本分镜步骤产出同样落入 `video_project_shots`，统一走多镜头执行器。
   - 历史单片段存量项目：迁移**不回填、不改写**历史行，读取层将其单文件片段兼容投影为 1 个只读历史镜头（`is_legacy_single_clip: true`）。
3. **事实红线延续**：新增或修改镜头口播/字幕时校验 `bound_fact_ids` 必须全部属于当前项目关联快照的 `confirmed` 或 `locked` 卖点；引用未确认卖点在执行前硬拒并返回稳定错误码（`422 FACT_NOT_CONFIRMED` / `FACT_BINDING_INVALID`）。
4. **镜头粒度付费围栏（延续 ADR 0009）**：
   - 每个镜头版本的生成提交拥有独立幂等键与唯一 `points_ledger_entries` 预扣/结算/释放分录；重生成必生成新版本与新键，禁止复用旧键。
   - B2 必须扩展迁移 `0020`/`0030` 中的部分唯一索引（`uq_vpsa_active_video_image`、`uq_vpsa_active_tts`、`uq_vpsa_active_text`、`uq_vpe_video_image_submit_attempted`）纳入 `shot_version_id` 作用域，以安全支持同项目多镜头并发。
   - 结果不明（`unknown`）严格维持“不重发、不放行、保持预扣进对账”。
5. **一致性与合成升级**：
   - 视频执行分支按模型能力矩阵接通 `reference_image_urls`、`first_frame_url`、`last_frame_url`、`audio`、`seed`（不支持时安全降级）。
   - `MediaAssemblyRequest` 与 `ffmpeg_assembler.py` 新增受限枚举 `xfade` 视频转场（含总时长补偿计算）、跨镜头配音与字幕时间轴对齐，以及口播时段背景音乐自动压低（sidechain ducking），支持 **15 秒** 与 **30 秒** 成片规格。
   - 单独重生成一个镜头仅使合成与技术评审标记为待重做，不影响其他镜头与未受影响的已确认产物。
6. **技术评审与接缝预留**：更新 `domain/video/review.py` 适配多镜头时长容差、转场处黑帧防误报与静音检测。B2 独占执行器 `video_project_executor.py`，向 **B3** 预留取消检查钩子与单调序号 PG 事件写入接缝，向 **B4** 预留取价与托管凭据解析端口接缝。

## 比较过的方案

- **方案 A：把镜头做成 `storyboard_versions` 的动态只读视图**：无法支持项目内逐镜编辑、拖拽排序、单镜重生成与版本级付费账本绑定，否决。
- **方案 B：在 `video_projects.steps` JSONB 内堆叠多镜头数组**：无法建立数据库级并发唯一约束与独立版本外键，极易发生并发覆盖与对账困难，否决。
- **方案 C（采用）：独立持久化 `video_project_shots` + 只追加 `video_project_shot_versions` + 扩展 `0020`/`0030` 唯一索引**。

## 后果

- B2 是 W1 最重的后端会话，涉及核心付费执行器重构（新逻辑拆出独立模块，避免继续膨胀 3366 行主文件）。
- 所有涉及 FFmpeg 的新增测试须在内置 `ffmpeg 7.1` + `libass` 的 API 容器内实跑零跳过。
- M1 资金防线测试与 M3 账本测试必须保持不改且全绿。

## 回滚方式

保留旧的单片段读取兼容分支，通过场景/功能开关关闭多镜头并发派发；新表与新字段均为 expand-only，可按 Alembic 规则完成 `downgrade` 往返验证且不影响既有存量项目可读性。
