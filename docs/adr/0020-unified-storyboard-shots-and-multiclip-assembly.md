# ADR 0020：统一分镜、独立镜头实体与多镜头合成（AD-3）

- 状态：`Accepted`（2026-12-27 经协调人批复 Q1–Q6 全采纳 A 及 9 条附加约束；B2 实施）
- 日期：2026-12-27
- 会话与归属：W0-2（草案）→ B2（实施）
- 关联决策：[ADR 0008](0008-video-generation-runtime.md)、[ADR 0009](0009-paid-submit-fencing-and-reconciliation.md)、[ADR 0011](0011-video-outbox-bounded-worker-and-parallel-api-retirement.md)、[ADR 0016](0016-points-ledger-versioned-pricing-and-budget-attribution.md)

## 背景

现状核实（W0-1 `verification-ledger.md` G2/G3 动态确认）证明：① “商品事实 → 脚本 → 分镜”产线批准的 `storyboard_versions` 与 `video_projects` 完全互不引用；② 视频执行器 `_video` 即使面对上游 3 个计划镜头，仍只发 1 次视频提交请求并写入单个 `clips/seedance_clips.mp4`（5 秒成片）；③ 视频分支丢弃了 `last_frame_url`、`reference_image_urls`、`audio`、`multi_shot`、`seed` 等端口字段；④ `ffmpeg_assembler.py` 仅支持固定音量 `amix`，缺乏视频 `xfade` 转场与口播时背景音乐自动压低；⑤ 迁移 `0020`/`0030` 建立的 `uq_vpsa_active_video_image` 锁在 `(project_id, step_key, operation)` 上，不含镜头维度，直接阻断同项目多镜头并发生成。

## 决定

1. **产线合一（不可变分镜绑定）**：视频项目新增可选且绑定后不可变的 `source_storyboard_version_id` 与 `source_script_version_id` 引用；切换分镜必须新建项目或复制新轮次。
2. **独立镜头实体与只追加版本（数据边界）**：新增 `video_project_shots`（顺序、时长、画面描述、口播、字幕、绑定卖点 ID、转场、状态、`current_version_id`）与只追加 `video_project_shot_versions`（每次重生成新增版本，旧版本与产物永久可查）。
   - 绑定已批准分镜的项目：在创建事务内把分镜条目**拷贝展开**为初始镜头，保留已确认/锁定的 `bound_fact_ids`（修改文案不影响历史 `storyboard_versions`）。
   - **绑定与未绑定（Q1=A、Q2=A）**：绑定已批准分镜的项目跳过前置文本步骤（标 `SKIPPED`，零重复 LLM 消耗），默认停在 `script` 闸门待确认并提供 `skip_script_gate` 选项。未绑定分镜的新建项目（一句话开工 / 快速模式）不反向伪造 `storyboard_versions`，前序脚本分镜步骤产出直接落入 `video_project_shots`，统一走多镜头执行器。
   - **历史单片段存量项目**：迁移**不回填、不改写**历史行，读取层将其单文件片段兼容投影为 1 个只读历史镜头（`is_legacy_single_clip: true`，虚拟镜头 ID 使用 `uuid5(LEGACY_SINGLE_CLIP_SHOT_NAMESPACE, str(project_id))`，不直接等于项目 ID）。
3. **事实红线与口播免费预检（Q4=A）**：新增或修改镜头口播/字幕时校验 `bound_fact_ids` 必须全部属于当前项目关联快照的 `confirmed` 或 `locked` 卖点；引用未确认卖点在执行前硬拒并返回稳定错误码（`422 FACT_NOT_CONFIRMED` / `FACT_BINDING_INVALID`）。写入或修改口播时执行免费时长预检（按字数与语种估算朗读时长，明显超出镜头时长直接 `422 VOICEOVER_TOO_LONG`）；各镜头配音统一使用同一音色和语速参数。
4. **镜头粒度付费围栏、并发上限与取消语义（延续 ADR 0009、0011）**：
   - 每个镜头版本的生成提交拥有独立幂等键与唯一 `points_ledger_entries` 预扣/结算/释放分录；重生成必生成新版本与新键，禁止复用旧键；逐镜失败桶沿用现有项目级账本语义（“失败不扣点”对外承诺由 B4 落实）。
   - 迁移 `0034_shots_and_multiclip`（B1 占用 `0033`）扩展 `0020`/`0030` 中的部分唯一索引（`uq_vpsa_active_video_image`、`uq_vpsa_active_tts`、`uq_vpsa_active_text`、`uq_vpe_video_image_submit_attempted`、`uq_vpe_tts_submit_attempted`）纳入 `shot_version_id` 作用域，并在 `video_project_shot_versions` 建 `uq_vpsv_shot_active`。
   - **硬顶派生（Q3=A，含返工校正）**：派生硬顶仅由项目持久化 `target_duration_seconds`（15/30）和固定常量 `MAX_SHOTS_BY_TARGET_DURATION`（`{15: 6, 30: 12}`）算出，不得随当前镜头数浮动，严格保留 `0` = 禁止语义。`BudgetLimits.for_multi_shot` 对非零运营配置值取 **`max(base, derived)`**，因此运营把全局上限调低**不会**压低多镜头硬顶（只有 `0` 表示禁止）。`max_video_seconds` 按向供应商请求的秒数计数（如 15s 硬顶 `42s`、30s 硬顶 `84s`）。
     - **与事实一致的硬顶说明**：镜头时长允许 `1–15s`，但不同模型存在最小请求时长（`3s` 或 `4s`），因此硬顶偏紧是**安全方向**，**并不保证**极端短镜头布局下的两轮（全片 + 每镜重生成一次）必然在硬顶内。建项、分镜展开、新增与编辑镜头时会先做不花钱的整轮预检（`validate_shots_provider_duration_preflight`），单轮向供应商请求的秒数超过硬顶时立即返 `422 SHOT_PROVIDER_DURATION_EXCEEDS_CAP`，而不是做到一半才触顶。
     - **各受支持模型 1–15s 镜头极端布局最坏请求秒数表**（15s 最多 6 镜，硬顶 `42s`；30s 最多 12 镜，硬顶 `84s`）：

       | 模型 ID | 单次时长范围 | 15s/6 镜 最坏一轮 | 15s/6 镜 最坏两轮 | 15s 硬顶 | 30s/12 镜 最坏一轮 | 30s/12 镜 最坏两轮 | 30s 硬顶 |
       | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
       | `minimax-video-h3` | `4–15s` | 30s（5×1s→4s + 1×10s） | 60s（超） | 42s | 60s（10×1s→4s + 2×10s） | 120s（超） | 84s |
       | `kling-video-v3` | `3–15s` | 25s（5×1s→3s + 1×10s） | 50s（超） | 42s | 50s（10×1s→3s + 2×10s） | 100s（超） | 84s |
       | `kling-video-v4` | `3–30s` | 25s（5×1s→3s + 1×10s） | 50s（超） | 42s | 50s（10×1s→3s + 2×10s） | 100s（超） | 84s |
       | `kling-video-motion-control-v3.0` | `3–30s` | 25s（5×1s→3s + 1×10s） | 50s（超） | 42s | 50s（10×1s→3s + 2×10s） | 100s（超） | 84s |
       | `pixverse-video-c1` | `1–15s` | 15s（按原值） | 30s（内） | 42s | 30s（按原值） | 60s（内） | 84s |

   - **终态账本不变量、有界轮询与执行租约**：数据库触发器 `trg_vpsv_terminal_no_open_attempt` 强制 `video_project_shot_versions` 进入 `failed`/`cancelled` 终态时名下不得存在 `attempting`、`unreconciled` 或未结算/未释放的 `accepted` 提交记录。受理后的瞬时轮询/下载/探测异常复用同一 `task_id` 并受 `max_polls` 与 `count_poll_deferrals`（按 `shot_version_id` 维度）限制，触顶进 `reconciling`（`VIDEO_POLL_TIMEOUT`）；Outbox 死信遇未完结尝试同样进 `reconciling` 并补发事件；对账 `attach_task_id` 在同一事务写入 Outbox 续跑；版本级执行租约（`execution_lease_token`/`execution_lease_expires_at`）防止重复并发投递误判对账。
   - **真实账本事件金额**：面向卖家的流事件 `credits_reserved`/`credits_frozen`/`credits_released`/`credits_released_total` 一律取自账本回执或聚合查询，无记录时省略字段，禁止伪造常量 `0`。
   - **DB 层并发上限与持久化 Outbox**：并发上限（默认 3）在 `video_projects` 行锁内统计活跃镜头版本数强制执行；每镜生成经 `video_project_outbox_events`（`video_project.shot.dispatch.v1`）走有界执行与重启按镜恢复。
   - **取消语义（Q5=A）**：取消仅阻止新的付费提交；已提交给供应商的任务必须继续轮询或进入对账直至结算/释放。内部 `VideoProjectStatus` 保持 5 态不变（取消后落 `failed` + `PROJECT_CANCELLED` + `cancelled_at`），桌面重试/恢复入口遇 `cancelled_at` 一律拒绝；Studio 投影层派生 `cancelled` / `reconciling`。
   - **单调事件表**：新增严格只追加 `video_project_stream_events` 表（项目行锁分配连续 `sequence` `1..N`），支撑 B3 SSE 契约。
   - 结果不明（`unknown`）严格维持“不重发、不放行、保持预扣进对账”。
5. **一致性与合成升级**：
   - 视频执行分支按模型能力矩阵接通 `reference_image_urls`、`first_frame_url`、`last_frame_url`、`seed`（不支持时安全降级）；**模型原生音频默认关闭（`audio=False`）**，合成归一化一律丢弃片段自带音轨（`-an`），成片音轨仅由配音与背景音乐组成。
   - 合成前硬校验各镜头时长之和等于 `target_duration_seconds`（不等返 `422 SHOT_DURATION_SUM_MISMATCH`）；镜头时长范围与契约一致（1–15 秒）。
   - `MediaAssemblyRequest` 与 `ffmpeg_assembler.py` 新增受限枚举 `xfade` 视频转场（含总时长补偿计算）、跨镜头配音（`adelay` 对齐）与字幕时间轴对齐，以及口播时段背景音乐自动压低（`sidechaincompress` + `alimiter`），支持 **15 秒** 与 **30 秒** 成片规格。
   - 单独重生成一个镜头仅使合成与技术评审标记为待重做（`assembly_stale` / `review_stale`），不影响其他镜头与未受影响的已确认产物。
6. **技术评审、成员权限结论与接缝预留（Q6=A）**：更新 `domain/video/review.py` 适配多镜头时长容差、转场处黑帧防误报、有 BGM 时口播存在性校验与镜头完整性。4 道创作闸门属日常创作者流程，领域层允许普通成员（`member` + `desktop.store`）操作，B2 不修改 `auth.py`/`main.py`/`settings.py`，HTTP 层由 B3 在新路由落地。B2 独占执行器，向 **B3** 预留取消检查钩子与单调序号 PG 事件写入接缝，向 **B4** 预留取价与托管凭据解析端口接缝。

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
