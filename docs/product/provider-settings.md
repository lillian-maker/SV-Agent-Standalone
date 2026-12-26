# Provider 配置与开放访问

> 更新日期：2026-11-07
>
> 状态：provider 密钥界面配置、视频生成与 S1-S6 编排已实现；腾讯云 VOD AIGC 图像与 MPS TTS 均已通过真实 smoke，首帧视频链路已跑通

## 1. 解决什么问题

此前真实模型 key 只能通过 `REM_PROVIDER_API_KEY` 环境变量提供，修改需要重启 api 和 worker，且无法在界面里看到是否已配置。现在 provider 密钥保存在 PostgreSQL，使用 `REM_CREDENTIAL_ENCRYPTION_KEY` 加密，页面只显示末四位。

当前系统没有登录、会话、账号、租户或 RBAC。访问链接即可使用全部页面。`REM_SETTINGS_WRITE_TOKEN` 是可选写入保护，不是登录系统。

## 2. Provider 矩阵

| provider_key | 能力 | 默认 base URL | 默认模型 | 环境变量回退 |
| --- | --- | --- | --- | --- |
| `tokenhub` | 文本、图片、视频 | `https://tokenhub.tencentmaas.com/v1` | `deepseek-v4-flash` | `REM_TOKENHUB_API_KEY` |
| `vod` | 文本、图片、视频 | `https://mmu.vod-qcloud.com/v1` | `gpt-5.4` | `REM_VOD_API_KEY` |
| `deepseek` | 文本 | `https://api.deepseek.com/v1` | `deepseek-v4-pro` | `REM_DEEPSEEK_API_KEY` |
| `openai` | 文本、图片 | `https://api.openai.com/v1` | `gpt-4o` | `REM_PROVIDER_API_KEY` / `REM_OPENAI_API_KEY` |
| `anthropic` | 文本 | `https://api.anthropic.com` | `claude-sonnet-4-20250514` | `REM_ANTHROPIC_API_KEY` |
| `poyo` | 图片、视频、音乐 | `https://api.poyo.ai/v1` | `seedance-2` | `REM_POYO_API_KEY` |
| `seedance` | 视频 | `https://ark.cn-beijing.volces.com/api/v3` | `seedance-2.0` | `REM_SEEDANCE_API_KEY` |
| `siliconflow` | 配音 | `https://api.siliconflow.cn/v1` | `FunAudioLLM/CosyVoice2-0.5B` | `REM_SILICONFLOW_API_KEY` |
| `tencent_mps` | 配音 | `https://mps.tencentcloudapi.com` | `tts-l1-v3` | `REM_TENCENT_MPS_SECRET` |
| `tencent_vod_aigc` | 图像 | `https://vod.tencentcloudapi.com` | `OG:image2_high` | `REM_TENCENT_VOD_AIGC_SECRET` |
| `elevenlabs` | 配音 | `https://api.elevenlabs.io/v1` | `eleven_multilingual_v2` | `REM_ELEVENLABS_API_KEY` |

这张表来自 Short Video Factory（当前工作台 `https://video.luteos.com/`；旧域名 `video.lute-tlz-dddd.top` 已废弃）的 `MODEL_ROUTE_GROUPS`，是 S1-S6 场景要复用的模型矩阵。

`tencent_mps` 使用腾讯云 API 3.0 的 TC3-HMAC-SHA256 签名，不是 Bearer key。界面只有一个加密密钥字段，因此把 `SecretId` 和 `SecretKey` 以 `SecretId:SecretKey` 形式保存；也接受两行或 JSON。`REM_TENCENT_MPS_SECRET` 使用同样格式。默认音色为 `REM_TENCENT_MPS_VOICE_ID=5mZxJZhSmJTjL7GoYfYI`，也可用项目 brief 的 `voice_id` 覆盖。TTS-L1 实测 `tts-l1-v3` + 该音色可生成 2.688 秒 MP3；`DescribeVoices` 返回的 `s1_` 系统音色可能绑定其他底层引擎，不能保证与 TTS-L1 模型兼容。

`tencent_vod_aigc` 同样使用 TC3 签名，但还需要点播应用 ID。密钥字段保存 `SubAppId:SecretId:SecretKey`，也接受三行或 JSON。模型写成 `ModelName:ModelVersion`，例如 `OG:image2_high`、`GG:3.1`、`Vidu:q2`。它在后台创建异步 `AigcImageTask`，轮询 `DescribeTaskDetail`，再把临时图片 URL 下载到受控目录。`OG:image2_high` 已真实生成 1024×1024 与 1440×2560 PNG，并作为 PixVerse 首帧生成 360×640、1.04 秒片段。

## 3. 存储与解析

- 表 `provider_credentials`，主键 `provider_key`。
- 字段：`base_url`、`model`、`encrypted_api_key`、`key_last4`、`enabled`、`revision`、`created_at`、`updated_at`。
- 密钥使用 Fernet 加密；`REM_CREDENTIAL_ENCRYPTION_KEY` 只存在环境变量，不进入数据库、日志或 API 响应。
- 解析顺序：启用的数据库记录 → 环境变量回退 → 未配置。
- `provider_credentials` 允许更新，因此不追加 append-only 触发器；`revision` 记录每次写入。业务事实与版本仍遵守原有 append-only 边界。

生成加密密钥：

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## 4. API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/v1/settings/providers` | 返回 11 个 provider、掩码、来源、`encryption_configured`、`write_protected` |
| `PUT` | `/api/v1/settings/providers/{provider_key}` | 保存 base URL、模型、密钥、启用状态；省略 `api_key` 时保留旧密文 |
| `DELETE` | `/api/v1/settings/providers/{provider_key}` | 删除数据库记录，环境变量回退仍然生效 |
| `POST` | `/api/v1/settings/providers/{provider_key}/test` | 全部 11 个 Provider 均提供免费只读探活（均走 SSRF 防护、超时、`trust_env=False` 与 10 秒冷却限流，返回固定中文分类结果，不透传原始响应体/邮箱/余额）：文本/中继与 `seedance` 调用 `GET /models`（Anthropic `/v1/models`）；`tencent_vod_aigc` 调用 `DescribeTasks`（`Limit=1`）；`tencent_mps` 调用 `DescribeVoices`（`PageSize=1`）；`siliconflow` 调用 `GET /user/info`；`elevenlabs` 调用 `GET /user`；`poyo` 调用 `GET {origin}/api/user/balance` |
| `GET` | `/api/v1/settings/providers/tencent_mps/voices` | 返回已验证音色和 `DescribeVoices` 系统音色；系统音色的 `compatible` 为 `null`，需逐个 smoke |

写入可选要求 `X-Settings-Token`，对应 `REM_SETTINGS_WRITE_TOKEN`。读取永远不需要令牌。

## 5. 脚本工作流如何取值

`REM_SCRIPT_PROVIDER_KEY` 选择脚本 provider（默认 `openai`）。建任务时服务端解析该 provider 的实际模型并写入 generation 的 input digest；Worker 再次通过同一个服务解析凭据后调用 provider。因此页面保存 key 后无需重启。

## 6. 安全边界

- 密钥不进入日志、Problem Details、Job 记录或浏览器响应。
- 页面只显示 `****` 加末四位。
- 写接口默认开放。没有网络边界的公开部署，任何人打开设置页都能改 key 并消耗额度。需要保护时设置 `REM_SETTINGS_WRITE_TOKEN`。
- 这不是账号、RBAC 或租户方案；不新增账号、计费、排名、发布范围。

## 7. 与 S1-S6 的关系

S1-S6 是 Short Video Factory 的六个创作场景：S1 商品直拍、S2 品牌宣传片、S3 网红二创、S4 实拍素材生成、S5 品牌VLOG、Fast 快速模式。文本步骤、TokenHub 视频步骤、腾讯云 VOD AIGC 图像步骤、腾讯云 MPS TTS 步骤与 ffmpeg 合成已经接入 `VideoProjectStepExecutor`。`keyframe_images` 生成的图片会作为下游视频步骤的首帧。

provider 配置是这条链路的前置基础设施，不等于内容、权利或发布验收。视频生成仍需 `ProviderRun` 费用回执与 credits 对账；TTS 仍需在设置页保存腾讯云 SecretId/SecretKey，并在项目 brief 中提供 `voice_id`；VOD AIGC 需要 `SubAppId:SecretId:SecretKey`。真实付费 smoke、人工盲评与 Media Integrity 通过前，不得把场景写成“可用”。
