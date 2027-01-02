# Magpie 中转站模型路由方案

> 测试日期：2026-11-06  
> 中转站：`tokenhub`（`https://tokenhub.tencentmaas.com/v1`）与 `vod`（`https://mmu.vod-qcloud.com/v1`）  
> 状态：测试与选型完成；provider 已加入设置页；自动 fallback 路由已接入运行时（`script.generate` 与 `text.generate`，见 `apps/api/app/domain/providers/model_routes.py`）

## 1. 测试方法

两个中转站都提供 OpenAI-compatible `/v1/chat/completions` 与 `/v1/models`。测试使用：

- 严格 JSON Schema 小任务。
- 3 镜头分镜 JSON（嵌套数组、数字、字符串）。
- 本地静帧视觉任务（一张 256px JPEG，base64 data URI）。
- 翻译任务。

每次记录状态码、延迟、finish_reason、是否解析出 JSON、token 用量。没有记录或输出任何密钥。

## 2. 实测结果

| 中转站 | 模型 | 严格 JSON 小任务 | 3 镜头分镜 | 视觉 | 延迟 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| tokenhub | `deepseek-v4-flash` | OK | OK | - | 1.4s / 5.4s | 结构化首选，快 |
| tokenhub | `deepseek-v4-pro` | OK | OK（需 2500 tokens） | - | 4.6s / 15.5s | 深度推理，慢 |
| tokenhub | `kimi-k3` | OK | OK | - | 2.4s / 13.2s | 中文创意可靠 |
| tokenhub | `glm-5.2` | OK | OK | - | 9.8s / 10.4s | 中文创意备选 |
| tokenhub | `mimo-v2.6-pro` | OK | OK | - | 9.0s / 16.3s | 可用但慢 |
| tokenhub | `hy3` | 严格失败 | OK（纯提示词） | - | 3.1s / 8.8s | 只适合 plain JSON |
| tokenhub | `hy-vision-2.0-instruct` | - | - | OK（plain） | 2.4s | 视觉备选 |
| tokenhub | `glm-5v-turbo` | - | - | OK（plain） | 3.4s | 视觉备选 |
| tokenhub | `hy-mt2-pro` | - | - | 翻译 OK | 0.9s | 翻译首选 |
| tokenhub | `hy-mt2-lite` | - | - | 翻译 OK | 10.1s | 太慢，不首选 |
| tokenhub | `kimi-k2.7-code` | 400 | 400 | - | - | 不可用 |
| tokenhub | `kimi-k3.1-pro` | 400 | 400 | - | - | 不可用 |
| tokenhub | `glm-5.3` / `glm-5.3-flash` | 空 content | - | - | - | 暂不用 |
| tokenhub | `minimax-m3` | 失败 | 失败 | - | - | 暂不用 |
| tokenhub | `minimax-m3.1-flash` / `mimo-v2.6-flash` / `hy4` | 配额耗尽 | - | - | - | 需开通后复测 |
| vod | `gpt-5.4` | OK | OK | OK（strict） | 2.4s / 3.8s / 4.2s | 质量与延迟最均衡 |
| vod | `gpt-5.4-mini` | OK | OK | - | 1.7s / 7.4s | 快速结构化 |
| vod | `gpt-5.5` | OK | OK | OK（strict） | 3.1s / 6.5s | 最高质量 |
| vod | `gpt-5.2` | OK | OK | - | 2.2s / 5.7s | 稳定备选 |
| vod | `gpt-5-mini` | OK | OK | - | 1.7s / 9.3s | 可用 |
| vod | `gpt-5.1-chat` | OK | OK | - | 1.5s / 4.3s | 快速备选 |
| vod | `gpt-5.3-chat` | OK | OK | - | 4.2s | 可用 |
| vod | `gpt-5.4-pro` | OK（必须省略 temperature） | - | - | 6.9s | 可用，注意参数 |
| vod | `gemini-3.8-flash` | OK | OK | 返回 markdown 围栏 | 8.8s | 文本可用，视觉需清洗 |
| vod | `gemini-3.1-pro-preview` | 严格失败 | OK（plain） | 围栏 | 16.3s | 只适合 plain JSON |
| vod | `deepseek-v3.2` | OK | OK | - | 1.4s / 7.0s | 稳定备选 |
| vod | `deepseek-v4-pro` / `deepseek-v4-flash` | 不支持 response_format | - | - | - | 用 plain JSON |
| vod | `deepseek-v4.1-flash` | TPM 限制 | - | - | - | 需提额 |
| vod | `gpt-5.5-pro` | 404 | - | - | - | 不可用 |
| vod | `glm-5.2` | account config empty | - | - | - | 不可用 |
| vod | `kimi-k2.7-code` | 400 | - | - | - | 不可用 |

## 3. 文本与视觉路由

每个调用点只保留主模型和一个备选。所有文本任务共用同一对模型。

| 覆盖的调用点 | 大模型执行什么 | 主模型 | 备选 |
| --- | --- | --- | --- |
| 脚本生成、内容策略、多平台脚本、合规检查、分镜、视频提示词、缩略图提示词、质量审计、角色设定、二创脚本、VLOG 策略、快速模式、翻译 | 生成或校验结构化文本；脚本还负责事实逐字绑定 | `vod/gpt-5.5` | `tokenhub/deepseek-v4-flash` |
| 视频分析、视觉审计 | 抽帧识别镜头、动作、人物、产品、场景、字幕 | `vod/gpt-5.5` | `tokenhub/hy-vision-2.0-instruct` |

`vod/gpt-5.5` 在实测中 strict JSON、分镜、视觉和中文都通过。`tokenhub/deepseek-v4-flash` 是最快的 strict JSON 备选。`hy-vision-2.0-instruct` 只在主模型视觉失败时使用，支持 plain JSON。翻译复用 `gpt-5.5`，没有单独做翻译基准。

> 实施注记（2026-11-12）：运行时 `MODEL_ROUTES` 只注册了 `script.generate` 与 `text.generate` 两个角色；视频分析与视觉审计共用 `text.generate` 路由，其运行时 fallback 是 `tokenhub/deepseek-v4-flash`，而非本表所列的 `hy-vision-2.0-instruct`。`hy-vision-2.0-instruct` 目前只是 catalog 候选（`apps/api/app/domain/providers/credentials.py`）。

不再保留 `gpt-5.4`、`gpt-5.4-mini`、`deepseek-v4-pro`、`kimi-k3`、`glm-5.2`、`hy-mt2-pro` 等中间层。它们不是不可用，而是为了减少模型数量被移除。

## 4. 视频生成模型路由

视频生成只走 `tokenhub`。`vod` 的 68 个模型里没有视频生成模型，也没有 `/v1/videos` 或
`/v1/wand/*` 端点。TokenHub 的视频接口是异步任务模式：

- Kling：`POST /v1/wand/kling/text-to-video`、`/image-to-video`、`/omni-video`、`/motion-control`
- MiniMax：`POST /v1/wand/minimax-video-v2/generation`、`GET /v1/wand/minimax-video-v2/tasks/{task_id}`
- PixVerse：`POST /v1/wand/pixverse/text-to-video`、`/image-to-video`、`/start-end-to-video`、`/reference-to-video`，`GET /v1/wand/pixverse/tasks/{task_id}`
- Vidu：`POST /v1/wand/vidu/text-to-video`、`GET /v1/wand/vidu/tasks/{task_id}`

### 4.1 选中的 5 个视频模型

| 模型 | 最强能力 | 时长 | 清晰度 | 用途 |
| --- | --- | --- | --- | --- |
| `minimax-video-h3` | 2K、多模态参考、原生立体声 | 4-15s | 768P/2K | S1 商品一致性；Fast 备选 |
| `kling-video-v3` | 多镜头、原生音频、4K | 3-15s | 720p/1080p/4K | S2/S5 叙事；S4 备选 |
| `kling-video-v4` | 新旗舰、Omni、最长 30s、21:9 | 3-30s | 720p/1080p | S4 改写；S1/S2/S5 备选 |
| `kling-video-motion-control-v3.0` | 动作迁移、单主体 | 3-30s | 720p/1080p | S3 主模型 |
| `pixverse-video-c1` | 高速动态、1-15s、9:16 | 1-15s | 360p-1080p | Fast 主模型；S3 降级备选 |

其他视频模型（Kling V3 Omni、Kling V3 Turbo、MiniMax H3 Max、Vidu Q3/Q4、PixVerse v6、HY Video、WAND Vega）没有进入默认路由，需要时可以按单场景重新评估。

### 4.2 六个场景的视频选型

| 场景 | 主模型 | 备选 |
| --- | --- | --- |
| S1 商品直拍 | `tokenhub/minimax-video-h3` | `tokenhub/kling-video-v4` |
| S2 品牌宣传片 | `tokenhub/kling-video-v3` | `tokenhub/kling-video-v4` |
| S3 网红二创 | `tokenhub/kling-video-motion-control-v3.0` | `tokenhub/pixverse-video-c1` |
| S4 实拍素材生成 | `tokenhub/kling-video-v4` | `tokenhub/kling-video-v3` |
| S5 品牌VLOG | `tokenhub/kling-video-v3` | `tokenhub/kling-video-v4` |
| Fast 快速模式 | `tokenhub/pixverse-video-c1` | `tokenhub/minimax-video-h3` |

只保留 5 个视频模型：`minimax-video-h3`、`kling-video-v3`、`kling-video-v4`、`kling-video-motion-control-v3.0`、`pixverse-video-c1`。

- S1 商品一致性：MiniMax H3 的 2K 和多模态参考最合适。
- S2/S5 多镜头和原生音频：Kling V3；Kling V4 作为新旗舰备选。
- S3 动作迁移：Motion Control V3；PixVerse C1 是明确标注的降级备选，不冒充动作迁移。P1.5 在没有授权公网动作参考视频时，S3 真实运行会跳过 `seedance_clips`，改用上传源视频作为底片并叠加新配音；这条成片不是动作迁移结果。
- S4 实拍包装/视频改写：Kling V4 的 Omni 能力；Kling V3 作为多镜头/音频备选。
- Fast：PixVerse C1 的 1-15 秒和 9:16 最快；MiniMax H3 作为质量备选。

### 4.3 图像模型

| 用途 | 主模型 | 备选 |
| --- | --- | --- |
| 关键帧 / 缩略图 / 商品多视图 | `tencent_vod_aigc/OG:image2_high` | `tencent_vod_aigc/GG:3.1` |

VOD AIGC 通过 `CreateAigcImageTask` 创建异步任务，`DescribeTaskDetail` 轮询，输出临时图片 URL；模型字符串使用 `ModelName:ModelVersion`。`OG:image2_high` 已通过真实 smoke。

### 4.4 配音

| 用途 | 主模型 | 备选 |
| --- | --- | --- |
| 中文口播 | `tencent_mps/tts-l1-v3` | 暂未接 fallback |

早期选择的 `tokenhub/minimax-speech-2.8-hd` 与 `tokenhub/minimax-speech-2.6-hd` 在当前国内 TokenHub 没有可用的 `/v1/audio/speech` 路由。2026-11-07 改为腾讯云 MPS `TextToSpeech`（TTS-L1），需要 `SecretId:SecretKey` 与 `voice_id`。真实 smoke 已通过：`tts-l1-v3` + `5mZxJZhSmJTjL7GoYfYI` 生成 2.688 秒 MP3。`tts-l1-multilingual_v2` 被底层 `t2a-v2` 拒绝；`DescribeVoices` 返回的 `s1_` 系统音色可能绑定其他引擎，不能保证与 TTS-L1 模型兼容。声音克隆、音乐和真人素材需要单独的权利门，不进入当前默认路由。

### 4.5 真实 smoke 结果

2026-11-06 至 2026-11-07 付费开启后，以下链路真实生成、下载并 ffprobe 成功：

| 模型 | 模式 | 请求 | 产物 |
| --- | --- | --- | --- |
| `pixverse-video-c1` | 文生 | 1s / 360p / 9:16 | 360×640, h264, 1.04s, 77KB |
| `kling-video-v3` | 文生 | 3s / 720p / 9:16 | 720×1280, h264, 3.04s, 1.46MB |
| `kling-video-v4` | 文生 | 3s / 720p / 9:16 | 720×1280, h264, 3.04s, 1.00MB |
| `minimax-video-h3` | 文生 | 4s / 768P / 9:16 | 768×1344, h264, 4.46s, 534KB, 有音轨 |
| `pixverse-video-c1` | 首帧 | 1s / 360p | 360×640, h264, 1.04s, 149KB |
| `kling-video-v3` | 首帧 | 3s / 720p | 720×1280, h264, 3.04s, 1.93MB |
| `minimax-video-h3` | 首帧 | 4s / 768P | 768×1344, h264, 4.46s, 574KB, 有音轨 |
| `kling-video-v4` | 参考图 Omni | 3s / 720p / 9:16 | 720×1280, h264, 3.04s, 1.74MB, 有音轨 |
| `tencent_vod_aigc/OG:image2_high` | 文生图 | 1024×1024 | PNG, 1024×1024, 1.1MB |
| `tencent_vod_aigc/OG:image2_high` | 文生图 | 1024×1792 | PNG, 1440×2560, 3.95MB |
| `tencent_vod_aigc/OG:image2_high` → `pixverse-video-c1` | 首帧生视频 | 1s / 360p / 9:16 | 360×640, h264, 1.04s, 无音轨 |
| `tencent_mps/tts-l1-v3` | 同步 TTS | `5mZxJZhSmJTjL7GoYfYI` | MP3, 2.688s, 16KB |
| `tencent_mps/tts-l1-v3` | executor TTS 步骤 | `5mZxJZhSmJTjL7GoYfYI` | MP3, 3.168s, 19KB |
| `tencent_mps/tts-l1-v3` | P1 时长绑定 | 4s 目标 / 短中文口播 | MP3, 2.856s；合成 4.466s，`audio_truncated=false` |
| `pixverse-video-c1` + TTS | ffmpeg 合成 | 1s / 360p / 9:16 | 360×640, h264+aac, 1.03s, 58KB |

真实 smoke 发现并修复的 adapter bug：

- PixVerse 的 `status` 在 `Resp.status`，不在顶层。
- Kling 的视频地址在 `data[0].outputs[0].url`。

已实现的输入模式：

- 首帧 / 首尾帧：Kling V3/V4、MiniMax H3、PixVerse C1。
- 参考图 / 参考视频：Kling V4 Omni、MiniMax H3；PixVerse 图生（`POST /v1/wand/pixverse/image-to-video`）不接受 `aspect_ratio`、输出比例跟随首帧图，且 `img_ids` 仅用于多图模板、不承载参考图；参考图生成改走参考生视频（`POST /v1/wand/pixverse/reference-to-video`），使用 `image_references`（每项 `{"img_id": url, "type": "subject"}`，最多 7 项，支持公网 URL 与 `data:` base64）并显式传递 `aspect_ratio`，共用 `GET /v1/wand/pixverse/tasks/{task_id}` 轮询（出处：腾讯云 TokenHub PixVerse 文档 [国内站](https://cloud.tencent.com/document/product/1823/135325) / [国际站](https://www.tencentcloud.com/document/product/1300/83713)）。
- 动作控制请求映射：Kling Motion Control V3，`contents` 包含 `image` + `video`，`settings` 包含 `character_orientation`、`audio=off`、`resolution`。

W6-I2 混合镜头路由、商品图净化门禁、提示词方言与 `negative_prompt` 官方文档核验（2027-01-02）：

- 镜头执行分类 `ShotExecutionClass`（`apps/api/app/domain/video/consistency.py`）：
  - 路由元数据按 `str(shot.id)` 存储在 `brief["shot_routing_metadata"]`（`reorder`/`archive`/`create`/`update` 不会串位；`expand_shots_from_step_output` 全量替换旧键）；
  - `T1_PRODUCT_HERO_I2V` → `first_frame`（净化并人工签认的商品主图作首帧）；
  - `T2_HAND_INTERACTION_MID` → `reference_images`（无脸手部单动作；缺参考图支持时安全降级）；
  - `T3_WORN_CONCEALED_LIFESTYLE` / `T4_PAIN_POINT_BROLL` / `T5_EMOTIONAL_PAYOFF` → `text_only`；
  - `T6_STATIC_ENDCARD_PACKSHOT` → `local_ffmpeg`（由 `apps/api/app/adapters/media/ffmpeg_endcard.py` 本地渲染轻推 + 叠字定版卡，零视频模型调用、零出站；仅接受通过 `ProductImageHygieneRecord` 净化签认且具备可校验字节的记录，写盘后二次校验 `cleaned_sha256`，已移除本地路径拷贝分支）。
- 商品图净化门禁（`apps/api/app/domain/video/asset_hygiene.py`）：三档分级（`CLEAN_RAW` / `CLEANABLE_HERO` / `REJECT_INFOGRAPHIC`），纯标准库确定性掩膜/裁剪/扩 9:16（不改商品本体像素、零 OCR 依赖），默认 `ManualAttestationClaimChecker` 严格 fail-closed 校验 `claim_free_attested_by`、`claim_free_attested_at`、可校验字节及 `cleaned_sha256`（仅 `https` URL 无字节时以 `IMAGE_CLAIM_ATTESTATION_REQUIRED` / `unverifiable bytes` 拦截）；`select_primary_product_image` 不再直接透传未签认官网首图。
- 三家视频接口 `negative_prompt`、提示词上限与方言核验（`apps/api/app/domain/video/prompt_compiler.py`、`tokenhub_video.py`）：
  - **Kling**（[国内站](https://cloud.tencent.com/document/product/1823/135742) / [国际站](https://www.tencentcloud.com/document/product/1300/83714)）：提交接口未声明独立 `negative_prompt` 字段，官方明确 `prompt` 可同时承载正向与负向描述；`/wand/kling/omni-video`（`kling-video-v4` 带 `refer_image`）支持 `@image_1` 引用语法（仅该模式注入）；上限 `kling-video-v4` = 11000（纯英 26000 / 非英 11000 / 混合加权 ≤ 1）、`kling-video-v3` = 2500（t2v/omni 推荐 ≤ 2500，i2v ≤ 2500）、`kling-video-motion-control-v3.0` = 2500。
  - **MiniMax**（[国内站](https://cloud.tencent.com/document/product/1823/135737) / [国际站](https://www.tencentcloud.com/document/product/1300/83715)）：`/wand/minimax-video-v2/generation` 未声明 `negative_prompt` 字段且提示避免传未声明字段；支持海螺方括号运镜标签（如 `[Push in]`、`[Pan right]`、`[Static shot]`）；上限 `minimax-video-h3` = 7000。
  - **PixVerse**（[国内站](https://cloud.tencent.com/document/product/1823/135325) / [国际站](https://www.tencentcloud.com/document/product/1300/83713)）：4 个提交端点入参表均未声明 `negative_prompt`（仅轮询响应 `Resp.negative_prompt` 存在该字段）；采用动作优先提示词写法；上限 `pixverse-video-c1` = 5000。
  - 截断优先级：优先裁剪 `visual` 正文，其次 `scene_lighting`、`human_and_wardrobe`（不含敏感约束）、`action`、`framing`、`camera`；商品身份名、吸奶器全遮挡约束与 `BREAST_PUMP_SAFETY_NEGATIVES` 安全负向词永不截断。
  - 因此当前 `TOKENHUB_NEGATIVE_PROMPT_SUPPORTED_ENDPOINTS` 为空集，所有负向质量与敏感品类（如 `wearable_breast_pump` 全遮挡及安全负向词）约束统一折叠进正向提示词（`Avoid: ...`）。

S1-S6 Fast 模式真实 executor 已跑通：

```text
fast_draft      vod/gpt-5.5
seedance_clips  tokenhub/pixverse-video-c1, 3s / 360p / 9:16
assemble_final  ffmpeg
audit           vod/gpt-5.5
final           720x1280, 3.03s, h264, no audio
```

这条链路不经过 PostgreSQL/Celery，直接验证了 `VideoProjectStepExecutor` 的文本、视频和合成执行。

尚未做真实 smoke：

- `kling-video-motion-control-v3.0`：需要公网可访问且已授权的动作参考视频。当前 adapter 已实现，但没有合适素材。
- 图生图 / 缩略图：VOD AIGC 文生图与首帧链路已跑通；多参考图、缩略图场景和费用回执待补。
- TTS：腾讯云 MPS adapter 已通过真实 smoke（`tts-l1-v3` + `5mZx...`，2.688 秒 MP3）；系统音色兼容性与 RPS/RPM 配额仍需按场景验证。
- 视频编辑：`base_video` 未实现。

每个真实产物都保存了本地文件、SHA-256 和 ffprobe 结果；一次 `succeeded` 仍不等于内容、权利或发布批准。

图像与 TTS 端点状态（2026-11-07）：

- 图像改走腾讯云 VOD AIGC `https://vod.tencentcloudapi.com`：`CreateAigcImageTask` + `DescribeTaskDetail`（`Version=2018-07-17`，TC3-HMAC-SHA256），需要 `SubAppId`。`OG:image2_high` 已真实生成 1024×1024 与 1440×2560 PNG，并跑通首帧视频。
- 旧 TokenHub `/v1/images/generations` 仍是 OpenAI-compatible，但 `hy-image-v3.5-preview`、`seedream-image-v5.0-pro`、`hy-image-v3` 返回 400 service ID not found；`vidu-image-q2` 返回 402 未开启后付费。保留为备选，不作为当前主路由。
- TTS 改走腾讯云 MPS `https://mps.tencentcloudapi.com`：`TextToSpeech`（TTS-L1，`Version=2019-06-12`，TC3-HMAC-SHA256），`DescribeVoices` 用于获取系统音色 ID。`SecretId:SecretKey` 存在 `provider_credentials` 的 `tencent_mps` 行，项目 brief 使用 `voice_id`。
- 2026-11-07 MPS 权限开通后，同一组 VOD AIGC SecretId/SecretKey 已能调用 `DescribeVoices`；`tts-l1-v3` + `5mZxJZhSmJTjL7GoYfYI` 已真实生成 2.688 秒 MP3。
- `tts-l1-multilingual_v2` 被底层 `t2a-v2` 拒绝；`tts-l1-v4`、`tts-l1-turbo_v2_5` 对当前音色也返回模型不匹配；`DescribeVoices` 的 `s1_` 系统音色可能属于其他引擎。当前默认使用 `tts-l1-v3` 和文档示例音色。
- VOD AIGC 图像 adapter 与 MPS TTS adapter 均已通过真实 smoke。


## 5. 最终模型清单

| 类别 | 模型数 | 主 | 备选 |
| --- | --- | --- | --- |
| 文本 | 2 | `vod/gpt-5.5` | `tokenhub/deepseek-v4-flash` |
| 视觉 | 2 | `vod/gpt-5.5` | `tokenhub/hy-vision-2.0-instruct` |
| 视频 | 5 | 见 4.2 | 见 4.2 |
| 图像 | 2 | `tencent_vod_aigc/OG:image2_high` | `tencent_vod_aigc/GG:3.1` |
| 配音 | 2 | `tokenhub/minimax-speech-2.8-hd` | `tokenhub/minimax-speech-2.6-hd` |

合计 12 个不同模型。文本和视觉的主模型同为 `gpt-5.5`，所以实际不同 ID 是 12 个。

> TTS 路由已从 `tokenhub/minimax-speech-*` 切换到腾讯云 MPS TTS-L1；上表保留最初 12 个 TokenHub/VOD 模型的已开通记录，不再代表当前 TTS 实际调用。

## 6. 运行时规则

- Fallback 只在 429、5xx、超时、连接失败、空 content 或 JSON 解析失败时触发。
- `vod/gpt-5.5` 和 `tokenhub/deepseek-v4-flash` 都支持 strict JSON；`hy-vision-2.0-instruct` 使用 plain JSON。
- S3 的 PixVerse C1 是降级备选，必须标注“非动作迁移”，不能静默替换成普通图生视频。
- 每次调用记录 relay、model、attempt、延迟、token、是否 fallback。
- 付费视频任务提交后不自动重试，先按 task_id 对账。
- 不把 provider 的 200 当成内容验收。

## 7. 已完成的代码改动

- `tokenhub` 与 `vod` 已加入 `provider_credentials` provider 目录、设置页、migration check constraint、`.env.example` 和 Docker Compose。
- `ModelRoute` 注册表已实现：`apps/api/app/domain/providers/model_routes.py`。
- `FallbackScriptProvider` 已实现：`apps/api/app/adapters/providers/fallback.py`。
- `OpenAICompatibleScriptProvider` 支持 strict / plain 两种 JSON 模式、`max_tokens`、可省略的 `temperature` 和 markdown 围栏清洗。
- Worker、建任务接口和 readiness 已改为解析 `script.generate` 路由，而不是单个 provider key。
- 真实脚本生成已跑通：`vod/gpt-5.5` 第一次尝试成功，4 个镜头，校验 `acceptable=True`。脚本路由现在是 `vod/gpt-5.5` → `tokenhub/deepseek-v4-flash`。

## 8. 下一步

1. 为 S1-S6 的每个文本 step 复用严格 `ScriptDraft` / `StoryboardVersion` 合同，而不是通用 `{summary, items, notes}`。
2. 图像：把 `SubAppId:SecretId:SecretKey` 保存到 `tencent_vod_aigc`，按场景验证 `OG:image2_high` 与多参考图；补费用回执。
3. TTS：保存腾讯云 MPS `SecretId:SecretKey`，用 `DescribeVoices` 选 `voice_id`，再跑一次 `tools/video_smoke/tts.py --confirm-paid`。
4. 视频：补 `ProviderRun` 费用回执与 credits 对账，并跑动作控制真实 smoke。
5. 在设置页增加路由覆盖，让运营可以改主/备模型而不改代码。
