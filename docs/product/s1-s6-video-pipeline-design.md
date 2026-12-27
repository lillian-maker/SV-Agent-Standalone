# S1–S5 + FAST 视频生成链路设计

> 更新日期：2026-12-26（保留原文件名 `s1-s6-video-pipeline-design.md` 以避免历史链接失效；代码权威枚举为 **`S1–S5 + FAST`**，`/s6` 仅作 `/fast` 前端兼容别名）
>
> 状态：**已上线运行并经 M1–M3 加固**。除 2026-11-08/09 初始真实链路验证外，后续已完成：单事务租约/预占与人工对账（`ADR 0009`）、Outbox 与平行入口 `video-generations` 退役（`ADR 0011`）、多租户与租户级动作参考预设 + JIT `≤900s` 签发（`ADR 0012`/`0014`）、FactFrame `confirmed/locked` 事实强绑定（M2-7）、点数账本与合成价卡（`ADR 0016`）、成片资产库（`ADR 0017`）及全局急停开关 `REM_PAID_CALLS_ENABLED`（M3-5）。COS 双写与 `REM_COS_LEGACY_READ_PREFIXES` 只读回源已就绪。

## 1. 目标

把历史 Short Video Factory（`<PUBLIC_DOMAIN>`；旧域名 `<DEPRECATED_DOMAIN>` 已废弃）的六个创作场景（`S1–S5 + FAST`）接入本仓工作台，让每个场景都能从一份绑定事实快照的 brief 跑到可预览的成片。

| 编号 | 场景 | 内部 key | 核心输入 |
| --- | --- | --- | --- |
| S1 | 商品直拍 | `product_direct` | 商品名、卖点、使用场景、语气 |
| S2 | 品牌宣传片 | `brand_campaign` | 品牌包、活动主题、核心信息、目标受众 |
| S3 | 网红二创 | `influencer_remix` | 源视频、商品、网红名称 |
| S4 | 实拍素材生成 | `live_shoot_to_video` | 实拍素材、品牌包 |
| S5 | 品牌VLOG | `brand_vlog` | SKU、模特角色、空间场景、故事方向 |
| Fast | 快速模式 | `fast_mode` | 一句话提示词 |

场景步骤与 Gate 的机器权威是 `apps/api/app/domain/video/scenes.py`。S1 是 12 步 4 Gate：

```text
strategy → scripts ─[Gate 1 脚本]→ compliance → storyboards
→ keyframe_images ─[Gate 2 关键帧]→ video_prompts → thumbnail_prompts
→ seedance_clips ─[Gate 3 片段]→ tts_audio → thumbnail_images
→ assemble_final ─[Gate 4 终审]→ audit
```

其他场景复用同一批 step key，只改变顺序、输入与 Gate 数量。

## 2. 定义完成

一条场景链路算“跑通”，必须同时满足：

1. 从 brief 创建 `VideoProject`，所有步骤有终态（completed / failed / awaiting_approval）。
2. 每个媒体产物有受控存储路径、SHA-256、容器/时长/分辨率探测结果。
3. 最终成片可播放，且 `assemble_final` 的事实与输入 digest 可回放。
4. 失败有稳定错误码，不把 provider 失败写成业务成功。
5. 不把“API 返回 succeeded”当成内容、权利或发布批准。

只跑通 fake provider 不算真实能力；必须另有真实 provider smoke 与人工验收。

## 3. 数据形状

| 实体 | 作用 | 关键字段 |
| --- | --- | --- |
| `VideoProject` | 一次创作 | id、scene_key、brief JSONB、status、current_step、created_at、updated_at |
| `VideoStepRun` | 单步执行 | id、project_id、step_key、status、attempt、input_digest、output JSONB、error_code |
| `VideoAsset` | 受控媒体 | id、project_id、kind、storage_path、sha256、mime、duration、width、height |
| `VideoApproval` | Gate 决策 | id、project_id、gate_key、decision、actor、rationale、created_at |

业务事实仍以 PostgreSQL 为准；Redis/Celery 只负责调度。运行时媒体产物优先双写私有对象存储（本地缓存默认 `outputs/video-projects/<project_id>/`，不入库，遵循 [ADR 0006](../adr/0006-separate-public-synthetic-ci-from-private-asset-validation.md) 2026-12-26 修订），数据库只存相对对象键与 digest。

## 3.1 时长绑定与音频事实

P1 把“脚本”和“配音”从自由文本改成受目标时长约束的合同：

- `scripts` 步骤的严格 JSON schema 增加 `voiceover` 和结构化 `shots`；每个 shot 包含 `index`、`duration_seconds`、`visual`、`voiceover`，提示词写明目标视频时长和最大英文词数。`summary`/`items` 只放视觉/分镜说明，图像/视频 prompt 优先使用 shot visual。
- `tts_audio` 读取 `scripts.voiceover`，合成后如果音频时长超过目标视频时长 + 1 秒，直接以 `TTS_AUDIO_TOO_LONG` 失败，不再静默截断。
- `assemble_final` 记录 `voiceover_duration_seconds`、`video_duration_seconds` 和 `audio_truncated`，让“音频被截断”成为可查询的执行事实。
- 真实验证：4 秒目标下 `scripts` 产出短句，MPS 合成 2.064 秒；合成后 `audio_truncated=false`。
- 对敏感品类支持 `brief.image_prompt` / `brief.video_prompt` 显式覆盖；S1 商品图中的身体/人物语境容易被图像安全系统误判，产品-only prompt 已通过真实出图。
- Docker 全栈验收：静态 ffmpeg 镜像、PostgreSQL 迁移到 `0018`、S1 12 步/4 Gate 完成，最终 720×1280、4.467 秒 h264+aac，web 可预览，receipts 有 2 张图、1 段视频、1 段配音。

## 3.2 Provider 回执与幂等

所有付费 provider 调用都写入 `video_project_events` 的 append-only 事件：

- 图像：`image_submit_attempted` → `image_submitted` → `provider_completed`。重试时如果已有 `TaskId`，直接轮询原任务；只有 attempted、没有 task id 时以 `IMAGE_SUBMIT_UNRECONCILED` fail closed。
- TTS：`tts_submit_attempted` → `tts_completed`。输入按文本、音色、模型、格式、语速做 digest；重试命中同一 digest 且音频 SHA 一致时复用已有音频；只有 attempted 时以 `TTS_SUBMIT_UNRECONCILED` fail closed。
- 视频：沿用 `video_submit_attempted` / `video_submitted`，完成后再写 `provider_completed`。
- `provider_completed` 是用量账本，记录 operation、provider、model、用量（张数/字符/秒）、存储路径、SHA、状态和错误码；恢复执行时 `resumed=true` 且图像用量为空，避免把同一任务重复计费。
- 费用字段为 `estimated_cost=null`、`currency=null`、`cost_basis="unpriced"`；没有费率表或腾讯云账单 API 证据时不编造金额，实际对账留到后续接入。
- VOD 图像 `DescribeTaskDetail` 对临时网络错误最多重试 3 次；`CreateAigcImageTask` 仍 fail closed，避免重复提交。
- 有配音时，ffmpeg 先 probe 拼接后视频时长，再用 `-t` 明确截断；这避免了 `apad + -shortest + -c:v copy` 在静态 ffmpeg 上无限运行。
- `GET /api/v1/video-projects/{id}/receipts` 返回脱敏后的回执；provider task id 和 input digest 不通过 API 暴露。

## 3.3 严格 storyboards

P1.2 把 `storyboards` 从自由文本改成可被下游消费的结构化合同：

- 严格 schema 为 `{shots:[{index,duration_seconds,visual,voiceover,camera,on_screen_text}],notes}`；缺任一字段即校验失败。
- 提示词保留上游 `scripts` 的 shot 数量、index、duration 和 voiceover，只新增机位与屏幕文字，避免重新生成导致剧情/时长漂移。
- 首帧图像优先读取 storyboard shot 的 `visual`；没有 storyboard 时回退到 scripts shot。显式 `brief.image_prompt` 仍优先级最高。
- 真实 S1 验证：12 步/4 Gate 完成，storyboard 带 `camera` 与 `on_screen_text`；TTS 2.856 秒，最终 720×1280、4.467 秒 h264+aac，`audio_truncated=false`，12 条回执不含 provider task id 或 input digest。

## 3.4 账单对账

腾讯云月度产品账单已接入独立页面和 API，详见 [billing-reconciliation.md](billing-reconciliation.md)：

- `GET /api/v1/billing/summary?month=YYYY-MM` 调用 `billing.tencentcloudapi.com` 的 `DescribeBillSummaryByProduct`。
- 使用 `tencent_vod_aigc` 已保存的凭据，不新增 provider 行；需要 CAM 权限 `finance:DescribeBillSummaryByProduct` 或预设策略 `QcloudFinanceReadOnlyAccess`。
- 当前真实查询返回 403 `BILLING_PERMISSION_REQUIRED`，接口只返回通用 CAM 指引，不暴露账号 UIN。
- 账单是月度产品汇总，不是项目级归因；provider 回执仍是 usage-only，`estimated_cost=null`、`cost_basis="unpriced"`。

## 3.5 场景输入目录与 S2/S5 契约

P1.3 把场景输入从任意 JSON brief 收敛为服务端目录：

- `SceneDefinition.inputs` 使用 `SceneInputSpec(key, label, kind, asset_kind)`；`kind` 为 `text`、`list` 或 `asset`。
- `GET /api/v1/video-scenes` 返回场景编码、说明、输入和步骤；前端不再硬编码场景字段。
- 创建项目时校验所有非 asset 必填输入；缺失返回 `422 SCENE_INPUT_MISSING` 并列出字段。asset 输入在对应步骤执行前校验。
- S2 使用品牌资料、活动主题、核心信息、目标受众；提示词要求品牌叙事和单一核心信息，不写成商品规格表。
- S5 使用 SKU、模特角色、空间场景、故事方向；新增严格 `vlog_strategy` 和 `character_identity` schema。
- S3/S4 新增严格 `video_analysis` schema；S3 的 `remix_script` 复用 `scripts` 的 voiceover/时长合同。

## 3.6 受控素材与视觉分析

P1.5 把 S3/S4 的媒介输入落成受控事实：

- 新表 `video_project_assets`：项目、kind（`source_video`/`live_footage`）、相对存储路径、SHA-256、MIME、大小、时长、宽高、编码、是否有音轨、创建时间。
- `POST /api/v1/video-projects/{id}/assets` 流式接收视频，限制大小和扩展名，写入 `outputs/video-projects/{id}/source/`，用 ffprobe 读取真实元数据后写库；同一项目、kind、SHA 的上传幂等返回已有素材。
- 素材记录 append-only；上传事件写入 `video_project_events`。`GET /api/v1/video-projects/{id}/assets/{asset_id}/file` 只在受控输出根内提供文件。
- `video_analysis` 用 ffmpeg 抽取最多 3 个代表帧，作为 OpenAI-compatible 多模态内容发送给文本模型；帧数记录在步骤输出的 `analysis_image_count`。
- S4 `assemble_final` 直接使用 `live_footage` 作为底片并与 TTS 混音；S3 在未运行动作迁移时使用 `source_video` 作为二创底片。两条路径都按素材真实时长约束脚本和 TTS。
- S3 的 `seedance_clips` 已接入可选 `motion_video_url`。提供公网 https URL 且存在 `source_video` 资产时，执行器从源视频提取首帧并走 Kling Motion Control V3（2026-11-12 起与独立生成链路一致仅接受 https，http 不再放行）；未提供 URL 时仍以 `MOTION_INPUT_REQUIRED` 阻塞，P1.5 的 S3 真实运行明确跳过该步骤，不把源视频底片冒充动作迁移。

## 3.7 真实场景验证

2026-11-08 在本机 Docker 全栈跑了四个真实项目：

| 场景 | 步骤/Gate | 真实产出 | provider 完成回执 |
| --- | --- | --- | --- |
| S2 品牌宣传片 | 10 步 / 4 Gate | 4.033 秒、720×1280、h264+aac、`audio_truncated=false` | 图像、视频、TTS 共 3 条 |
| S5 品牌 VLOG | 10 步 / 4 Gate | 4.033 秒、720×1280、h264+aac、`audio_truncated=false` | 图像、视频、TTS 共 3 条 |
| S3 网红二创 | 9 步 / 3 Gate，跳过动作迁移 | 4.0 秒、720×1280、h264+aac、`audio_truncated=false` | TTS 1 条 |
| S4 实拍素材生成 | 7 步 / 2 Gate | 4.0 秒、720×1280、h264+aac、`audio_truncated=false` | TTS 1 条 |

S3/S4 的 `video_analysis` 均实际抽取 2 帧送入视觉模型；S3/S4 的最终成片使用上传素材作为底片。所有回执都不含 provider task id 或 input digest。

2026-11-09 生产 S3 动作迁移跑通：使用 Momcozy 官方 M5 产品页的 single-creator source 和 day-in-the-life motion reference，Kling Motion Control V3 实际返回 3.733 秒；把目标时长改为 4 秒并用 40 字符短配音后，最终成片 3.733 秒、720×1280、h264+aac、2 条字幕、`audio_truncated=false`，技术 verdict `pass`，2 次付费提交，客户已记录人工 pass。

2026-11-09 生产 S1 产品直出跑通：最终成片 4.467 秒、720×1280、h264+aac、1 条字幕、`audio_truncated=false`、静音 0 秒；技术 verdict `pass`，无 warning，2 张图 / 4.46 秒视频 / 46 个 TTS 字符 / 4 次付费提交，客户已记录人工 pass。第一次运行因 4.467 秒对 4.0 秒目标超出容差失败，最终把目标改为 4.5 秒后通过。

## 3.8 字幕、CTA 与媒体质量事实

P1.6 补齐了场景承诺和质量可观测性：

- `assemble_final` 从 storyboards 的 `on_screen_text`（缺失时回退 scripts voiceover）生成 SRT，并追加服务端拥有的品牌/CTA 行。
- S3 新增必填 `product_url` 和 `cta_text`；S4 新增必填 `brand_name` 和可选 `cta_text`。CTA 和商品链接不进入模型自由文案，服务端先从镜头文字中剥离，再统一追加一次，避免重复。
- S5 `vlog_strategy.product_views` 被严格约束为正好 6 项。
- `assemble_final` 记录 `has_subtitles`、`subtitle_path`、`subtitle_cue_count`，以及 `quality`：平均音量、峰值、静音秒数、黑帧秒数、是否有音轨。质量测量失败时记录 `quality.available=false`，不伪造通过。
- `audit` 改为严格 `{verdict, summary, findings, notes}`，提示词要求只依据已记录的媒体事实判断，不能声称未测量的质量。
- 前端项目页显示字幕条数、平均音量、峰值、静音/黑帧。

最终真实运行（2026-11-08，Docker 全栈）：

| 场景 | 字幕 | 质量事实 | 结果 |
| --- | --- | --- | --- |
| S2 | 1 条 | 音量/静音/黑帧可用 | 4.033 秒，`audio_truncated=false` |
| S5 | 3 条，六视图通过 | 音量/静音/黑帧可用 | 4.033 秒，`audio_truncated=false` |
| S3 | 3 条，CTA/URL 各一次 | 音量/静音/黑帧可用 | 4.0 秒，`audio_truncated=false` |
| S4 | 2 条，品牌+CTA | 音量/静音/黑帧可用 | 4.0 秒，`audio_truncated=false` |

字幕烧录使用 Docker 内静态 ffmpeg 的 libass；质量测量使用 `volumedetect`、`silencedetect` 和 `blackdetect`。这些事实证明技术质量，不证明品牌、权利或发布批准。

## 3.9 质量评审门

P1.7 把技术质量事实和人工决策分开：

- `GET /api/v1/video-projects/{id}/review` 返回 13 项检查、facts 和最近一次人工结论。
- `POST` 记录 append-only 人工结论 `pass`/`revise`/`reject`；技术 verdict 为 `fail` 时 `pass` 返回 `409 REVIEW_GATE_BLOCKED`。
- `GET .../review/bundle` 返回 final.mp4、captions.srt、contact sheet、review.json、脱敏回执和项目快照。
- 静音比例采用 0.4 warn、0.8 fail 两级，避免 4 秒短片的正常停顿被误判。
- P1.7b 用本地 Private Gate 素材跑了 8 次：S2 两次 pass；S5/S3/S4 各两次仅静音比例 warn，无 fail。S3/S4 使用 revision-needed 内部选片视频，最终 10.033 秒、720×1280 h264+aac。operator 已对 8 次运行全部记录人工 pass。

详见 [quality-review-gate.md](quality-review-gate.md)。

## 3.10 付费调用护栏

P1.4 在真实 provider 调用前限制项目级用量：

- 默认每项目 4 张图、30 秒视频、2000 TTS 字符、6 次付费提交；设为 0 表示严格禁止对应类别的付费调用（而非不设上限），未设置或空字符串回落默认值。
- 用量从 append-only `video_project_events` 汇总，恢复执行不重复计数。
- 图像、视频和 TTS 在记录新的 submit attempt 之前检查预算；命中返回 `BUDGET_*` 稳定错误码，不调用 provider。
- `GET /api/v1/video-projects/{id}/budget` 返回 usage、limits、remaining 和 exhausted；项目页显示四项计数。
- 只限制用量单位，不编造金额；费用仍以腾讯云月度账单为准。

详见 [paid-call-guardrails.md](paid-call-guardrails.md)。

## 3.11 产线合一与多镜头成片（B2 / AD-3 / ADR 0020）

B2 将脚本分镜与视频制作统一到同一 `video_projects` 主线，并支持逐镜重生成与多镜头转场混音合成（迁移 `0034_shots_and_multiclip`）：

- **分镜建项**：`VideoShotService.create_project_from_storyboard` 从已校验且绑定确认事实快照的 `storyboard_versions` 建项（只写绑定外键，不伪造 `storyboard_versions`）；前置文本步骤标 `SKIPPED`，默认停在 `GateKey.SCRIPT`（`skip_script_gate=True` 可跳过）。未绑定或 `fast_mode` 项目保持 `source_storyboard_version_id = NULL`。
- **三张新表（均通过 `RESTRICT` 外键继承租户隔离）**：`video_project_shots`（软归档 + 位置重排）、`video_project_shot_versions`（append-only 版本快照，单镜最多 1 条活跃版本）、`video_project_stream_events`（项目级 `video_projects FOR UPDATE` 分配无空洞单调 `sequence`，供 B3 SSE/WS 回放）。
- **固定硬顶与并发**：`MAX_SHOTS_BY_TARGET_DURATION = {15: 6, 30: 12}`，`BudgetLimits.for_multi_shot(target_duration_seconds=...)` 仅依赖持久化的目标时长常量（不随当前镜头数浮动）；`max_video_seconds` 按向供应商请求的取整秒数计（如 3s 镜头在 H3 上按 4s 计入），保证“全片一次 + 每镜各重生成一次”可行；单项目并发活跃镜头上限 `3` 在数据库行锁内强制执行，经现有 `video_project_outbox_events`（`video_project.shot.dispatch.v1`）有界调度。
- **逐镜音频与成片合成**：模型原生音频默认关闭（`audio=False`），片段归一化强制 `-an` 丢弃原声；单镜口播创建/编辑前执行零成本语速/字数预检（明显超长返回 `VOICEOVER_TOO_LONG`）；全片各镜使用同一 `voice_id` 与 `tts_speed`；合成前校验 `sum(duration_seconds) == target_duration_seconds`（不等返回 `SHOT_DURATION_SUM_MISMATCH`）；FFmpeg 支持 `xfade`（`fade`/`dissolve`/`wipe_left`/`slide_left`）、`adelay`+`amix` 逐镜配音与 BGM `sidechaincompress` 避让；审片豁免淡入/淡出转场窗口内的过渡暗帧，但保留片段中段真实黑屏失败判定。
- **取消与历史兼容**：内部保留 `VideoProjectStatus` 5 态并派生 Studio 7 态（`derive_studio_project_status`）。取消仅阻止新的付费提交（已提交供应商的任务继续轮询或对账至终态），完成后内部标 `failed` + `PROJECT_CANCELLED` + `cancelled_at`，桌面端重试/恢复/审批/跳过/编辑一律拒绝。历史单片段项目通过 `uuid5(LEGACY_SINGLE_CLIP_SHOT_NAMESPACE, str(project_id))` 只读投影为虚拟镜头，写入返回 `LEGACY_PROJECT_READ_ONLY`。

## 4. 端口与 provider 路由

```text
VideoProjectService
  → SceneRegistry (pure)
  → TextGenerationProvider     [DeepSeek / OpenAI / Anthropic / Kimi]
  → ImageGenerationProvider    [Tencent Cloud VOD AIGC]
  → VideoGenerationProvider    [TokenHub 视频路由（ADR 0008）；poyo Seedance / Seedance native 为备选]
  → TtsProvider                [Tencent Cloud MPS TTS-L1]
  → MediaAssembler             [ffmpeg, local]
  → ProviderRun ledger         [PostgreSQL, append-only]
```

`VideoGenerationProvider` 必须是独立 port，不能复用 `ScriptProvider`。契约与错误码沿用 `docs/research/sv-agent-video-model-selection.md` 的 `VIDEO_*` 稳定错误码。

真实 provider 解析复用 `provider_credentials`：文本走 `text` 路由，图片走 `image`，视频走 `video`，配音走 `voice`。UI 已支持 11 个 provider；S1-S6 的图像步骤使用 `tencent_vod_aigc`，TTS 步骤使用 `tencent_mps`。

## 5. 分阶段实施

### Phase 0：契约与注册表（已完成一部分）

- 六场景注册表与单元测试：`apps/api/app/domain/video/scenes.py`。
- 本设计文档。
- 视频生成运行时 ADR：`docs/adr/0008-video-generation-runtime.md`（2026-11-06 已接受；motion-control 路由此后已实现并于 2026-11-09 生产跑通）。

### Phase 1：本地可跑的假链路

- additive migration：project / step / asset。
- Deterministic text provider（按场景模板）。
- Fake image/video/TTS provider：用 ffmpeg 生成真实可播放的测试素材。
- `MediaAssembler`：拼接片段、混入音轨、输出 MP4。
- API：创建 project、执行一步、执行全部、读取 project、下载资产。
- UI：场景选择页、project 工作区、步骤时间线、成片预览。
- 验收：六个场景各跑一次，输出六个可播放 MP4。

Phase 1 证明编排、账本、存储与 UI，不证明任何真实模型能力。

### Phase 2：真实文本 provider

- 通过 `provider_credentials` 解析 DeepSeek/OpenAI/Anthropic。
- 把 strategy/scripts/compliance/storyboards/prompts 的严格 JSON schema 固定下来。
- 失败映射到稳定错误码；记录 token 与费用。

### Phase 3：真实视频、图片、配音

- TokenHub 视频 adapter 已实现并通过真实 smoke；Seedance/poyo 原生路由仍是备选。
- 腾讯云 VOD AIGC 图片 adapter 已实现，`OG:image2_high` 已通过真实 smoke，并跑通首帧视频。
- 腾讯云 MPS TTS adapter 已实现并通过 mock 测试与真实 smoke：`tts-l1-v3` + `5mZxJZhSmJTjL7GoYfYI`。
- 每个 provider 独立 contract test 与受控 smoke；provider 回执已进入 append-only 事件账本，腾讯云月度账单已接只读查询，但项目级费用归因仍未实现。

### Phase 4：Gate 与审计

- 四道 Gate 的人工决策、版本绑定、stale 检查。
- 质量审计（画面、音轨、文字、品牌事实、儿童/真人风险）。
- 发布仍然不在范围内。

### Phase 5：付费 smoke 与验收

- 每个场景最小样本，禁止自动重试，记录实际费用。
- 人工盲评与 Media Integrity 双门。
- 通过后才把场景标为“可用”。

## 6. 当前阻塞

| 阻塞 | 需要什么 |
| --- | --- |
| 动作控制 smoke | `kling-video-motion-control-v3.0`、可选 `motion_video_url` 和 source-video 首帧提取已实现；2026-11-09 生产 S3 技术 verdict `pass`，客户已记录人工 pass |
| 视频编辑 | `base_video` 与 Kling Omni 的视频改写尚未实现 |
| 付费幂等 | 已加入视频/图像/TTS 的 submit_attempted、submitted/completed 和 `provider_completed` 事件；重试会恢复已提交任务或复用音频 digest，未对账的 attempt 会 fail closed。仍缺项目级费用归因与 credits 对账 |
| 严格脚本合同 | `scripts`、`storyboards` 已有严格 JSON schema 和结构化 shots；storyboards 保留上游 shot 数量、index、duration 和 voiceover。尚未复用领域层 `ScriptDraft`/`StoryboardVersion` 的全部字段 |
| 账单对账 | 腾讯云账单 adapter/API/`/billing` 页面已完成；真实查询因 key 缺少 `finance:DescribeBillSummaryByProduct` 返回 403。2026-11-09 决策暂缓，不申请 CAM 财务权限，不作为当前阻塞 |
| 图像生成 | 已接腾讯云 VOD AIGC；`OG:image2_high` 已通过真实 smoke，`keyframe_images → seedance_clips` 首帧链路已跑通。仍需在设置页保存 `SubAppId:SecretId:SecretKey`，并按场景选择模型；费用回执未对账 |
| TTS | 已通过真实 smoke：`tts-l1-v3` + `5mZxJZhSmJTjL7GoYfYI` 生成 2.688 秒 MP3。`tts-l1-multilingual_v2` 被底层 `t2a-v2` 拒绝；`DescribeVoices` 的 `s1_` 系统音色可能不兼容 TTS-L1 模型，RPM/并发配额需按账号确认 |
| 合成 | `FfmpegMediaAssembler` 已实现片段归一化、拼接、配音/音乐混音、可选 SRT 烧录和 ffprobe，并已接入 S1-S6 编排与 UI；本机 ffmpeg 缺 libass 时字幕会明确报错，Docker 使用 `mwader/static-ffmpeg:7.1` 自带的 libass |
| 场景输入与前端 | `GET /api/v1/video-scenes` 驱动前端必填字段；S2/S5 已跑真实闭环。仍需人工盲评确认文案与画面质量 |
| S3/S4 素材 | `video_project_assets`、上传/ffprobe、抽帧视觉分析、S4 素材合成和 S3 源视频底片已跑真实闭环；S3 动作迁移已用官方 source 和 motion reference 跑通，客户已记录人工 pass |
| 字幕/CTA/质量 | S4 字幕与品牌包装、S3 商品链接 CTA、S5 六视图和媒体质量事实已跑真实闭环；仍需用真实品牌素材做人工盲评 |
| 权利与安全 | 真人、儿童、声音克隆、第三方素材的授权与保留策略 |
| 预算 | 每次 smoke 的单次上限与日预算；当前只有 `video_smoke` 的手动确认 |

## 7. 非目标

- 不做账号、RBAC、计费、排名或社交发布。
- 不把 provider 的 `succeeded` 当成内容验收或发布批准。
- 不在没有权利证明时生成真人/儿童/声音克隆内容。
- 不把 fake provider 的结果报告为真实视频生成能力。

## 8. 验证

```bash
rtk uv run --project apps/api python -m pytest apps/api/tests/unit/video -q
rtk uv run --project apps/api python -m ruff check apps/api/app/domain/video
rtk uv run --project apps/api python -m mypy apps/api/app/domain/video
```

Phase 1 之后追加：project/step/asset 的 PostgreSQL 集成测试、ffmpeg 合成测试、六场景端到端测试。
