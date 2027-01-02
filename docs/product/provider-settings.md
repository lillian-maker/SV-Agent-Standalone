# Provider 配置与开放访问

> 更新日期：2026-12-26
>
> 状态：11 个 Provider 密钥界面配置、全部 11 个免费只读探活、S1–S5 + FAST 最小可用配置向导、`encryption_configured` 禁用保存与 `write_protected` 提示均已实现（M3-3）。鉴权已升级为多租户 Desktop Bearer 默认拒绝（[ADR 0012](../adr/0012-multi-tenant-data-foundation.md)、[ADR 0013](../adr/0013-desktop-bearer-identity-and-revocation.md)）。

## 1. 解决什么问题

此前真实模型 key 只能通过 `REM_PROVIDER_API_KEY` 环境变量提供，修改需要重启 api 和 worker，且无法在界面里看到是否已配置。现在 provider 密钥保存在 PostgreSQL，使用 `REM_CREDENTIAL_ENCRYPTION_KEY` 加密，页面只显示末四位。

当前系统已启用多租户与 Desktop Bearer v1.2 默认拒绝鉴权（`ADR 0012` / `ADR 0013`），不再是无登录开放访问；`REM_SETTINGS_WRITE_TOKEN` 仅用于形态 A `break-glass` 模式下的额外写入保护。

## 2. Provider 矩阵

| provider_key | 能力 | 默认 base URL | 默认模型 | 环境变量回退 |
| --- | --- | --- | --- | --- |
| `tokenhub` | 文本、图片、视频 | `https://tokenhub.tencentmaas.com/v1` | `deepseek-v4-flash` | `REM_TOKENHUB_API_KEY` |
| `vod` | 文本、图片、视频 | `https://mmu.vod-qcloud.com/v1` | `gpt-5.4`（目录默认值；活跃路由 `model_routes.py` 指向 **`gpt-5.5`**） | `REM_VOD_API_KEY` |
| `deepseek` | 文本 | `https://api.deepseek.com/v1` | `deepseek-v4-pro` | `REM_DEEPSEEK_API_KEY` |
| `openai` | 文本、图片 | `https://api.openai.com/v1` | `gpt-4o` | `REM_PROVIDER_API_KEY` / `REM_OPENAI_API_KEY` |
| `anthropic` | 文本 | `https://api.anthropic.com` | `claude-sonnet-4-20250514` | `REM_ANTHROPIC_API_KEY` |
| `poyo` | 图片、视频、音乐 | `https://api.poyo.ai/v1` | `seedance-2` | `REM_POYO_API_KEY` |
| `seedance` | 视频 | `https://ark.cn-beijing.volces.com/api/v3` | `seedance-2.0` | `REM_SEEDANCE_API_KEY` |
| `siliconflow` | 配音 | `https://api.siliconflow.cn/v1` | `FunAudioLLM/CosyVoice2-0.5B` | `REM_SILICONFLOW_API_KEY` |
| `tencent_mps` | 配音 | `https://mps.tencentcloudapi.com` | `tts-l1-v3` | `REM_TENCENT_MPS_SECRET` |
| `tencent_vod_aigc` | 图像 | `https://vod.tencentcloudapi.com` | `OG:image2_high` | `REM_TENCENT_VOD_AIGC_SECRET` |
| `elevenlabs` | 配音 | `https://api.elevenlabs.io/v1` | `eleven_multilingual_v2` | `REM_ELEVENLABS_API_KEY` |
| `tencent_cloud_tts`（W6-I3） | 原声英文配音（`TextToVoice`） | `https://tts.tencentcloudapi.com` | `501009`（WeWinny） | 复用 `REM_TENCENT_MPS_SECRET`（`SecretId:SecretKey`）；默认 `REM_ENGLISH_TTS_PROVIDER=fake` |

### 2.1 原声英文配音配置开关（W6-I3）

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `REM_ENGLISH_TTS_PROVIDER` | `fake` | 默认关闭（走零出站假实现并标记 `tts_provider_mode="fake"`）；开通腾讯云语音合成后可设为 `tencent_cloud_tts` |
| `REM_TENCENT_CLOUD_TTS_BASE_URL` | `https://tts.tencentcloudapi.com` | `TextToVoice` 接口地址（`service=tts`, `version=2019-08-23`） |
| `REM_TENCENT_CLOUD_TTS_REGION` | `ap-guangzhou` | 请求地域头 `X-TC-Region` |
| `REM_TENCENT_CLOUD_TTS_VOICE_ID` | `501009` | 支持 `501009`（WeWinny，24kHz）、`501008`（WeJames，24kHz）、`101050`（WeJack，16kHz） |
| `REM_TENCENT_CLOUD_TTS_SAMPLE_RATE` | `24000` | 默认采样率（`101050` 固定 `16000`） |

**成本价目卡映射与计费出处（仅成本侧 `synthetic_price_cards.json`，不动售价卡与点数）**：

- 官方计费文档：https://cloud.tencent.com/document/product/1073/34112
- `tencent-tts-llm-v1`（大模型音色 `501009` WeWinny / `501008` WeJames）：预付费最小包参考 ¥1.00/万字符（¥0.10/1k_chars），后付费刊例 ¥1.20/万字符（¥0.12/1k_chars）；成本侧取更高的后付费刊例价 `0.120000` CNY/1k_chars 保守封顶。
- `tencent-tts-premium-v1`（精品音色 `101050` WeJack）：预付费最小包参考 ¥0.21/万字符（¥0.021/1k_chars），后付费刊例 ¥0.30/万字符（¥0.03/1k_chars）；成本侧取更高的后付费刊例价 `0.030000` CNY/1k_chars。
- `fake-english-tts-v1`（默认关闭时的零出站假配音）：与既有 `fake-tts` / `fake-dubbing-tts-v1` 对齐为 `0.200000` CNY/1k_chars，不免除价目卡校验。

这张表来自历史 Short Video Factory（`<PUBLIC_DOMAIN>`；旧域名 `<DEPRECATED_DOMAIN>` 已废弃）的 `MODEL_ROUTE_GROUPS`，是 `S1–S5 + FAST` 场景复用的模型矩阵。

`tencent_mps` 使用腾讯云 API 3.0 的 TC3-HMAC-SHA256 签名，不是 Bearer key。界面只有一个加密密钥字段，因此把 `SecretId` 和 `SecretKey` 以 `SecretId:SecretKey` 形式保存；也接受两行或 JSON。`REM_TENCENT_MPS_SECRET` 使用同样格式。默认音色为 `REM_TENCENT_MPS_VOICE_ID=5mZxJZhSmJTjL7GoYfYI`，也可用项目 brief 的 `voice_id` 覆盖。TTS-L1 实测 `tts-l1-v3` + 该音色可生成 2.688 秒 MP3；`DescribeVoices` 返回的 `s1_` 系统音色可能绑定其他底层引擎，不能保证与 TTS-L1 模型兼容。

`tencent_vod_aigc` 同样使用 TC3 签名，但还需要点播应用 ID。密钥字段保存 `SubAppId:SecretId:SecretKey`，也接受三行或 JSON。模型写成 `ModelName:ModelVersion`，例如 `OG:image2_high`、`GG:3.1`、`Vidu:q2`。它在后台创建异步 `AigcImageTask`，轮询 `DescribeTaskDetail`，再把临时图片 URL 下载到受控目录。`OG:image2_high` 已真实生成 1024×1024 与 1440×2560 PNG，并作为 PixVerse 首帧生成 360×640、1.04 秒片段。

## 3. 存储与解析

- 表 `provider_credentials`，复合主键 `(tenant_id, provider_key)`（已于 M2-2 `0022`–`0024` 升级为租户隔离）。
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

所有写/读接口均受 Desktop Bearer 默认拒绝与租户隔离保护（仅 `break-glass` 模式额外使用 `X-Settings-Token`）。

## 5. 脚本工作流如何取值

`REM_SCRIPT_PROVIDER_KEY` 选择脚本 provider（默认 `openai`）。建任务时服务端解析该 provider 的实际模型并写入 generation 的 input digest；Worker 再次通过同一个服务解析凭据后调用 provider。因此页面保存 key 后无需重启。

## 6. 安全边界

- 密钥不进入日志、Problem Details、Job 记录或浏览器响应。
- 页面只显示 `****` 加末四位。
- 写接口默认开放。没有网络边界的公开部署，任何人打开设置页都能改 key 并消耗额度。需要保护时设置 `REM_SETTINGS_WRITE_TOKEN`。
- 这不是账号、RBAC 或租户方案；不新增账号、计费、排名、发布范围。

## 7. 与 `S1–S5 + FAST` 的关系

`S1–S5 + FAST` 是六个创作场景（`/s6` 为 `/fast` 前端兼容别名）：S1 商品直拍、S2 品牌宣传片、S3 网红二创、S4 实拍素材生成、S5 品牌 VLOG、FAST 快速模式。文本步骤、TokenHub 视频步骤、腾讯云 VOD AIGC 图像步骤、腾讯云 MPS TTS 步骤与 ffmpeg 合成已接入 `VideoProjectStepExecutor` 并纳入点数账本与急停开关。

provider 配置与免费只读探活（M3-3）是前置基础设施，不等于内容、权利或发布验收。真实付费 smoke 与人工评审仍须单独执行与签认。
