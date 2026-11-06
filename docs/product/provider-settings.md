# Provider 配置与开放访问

> 更新日期：2026-11-06  
> 状态：provider 密钥界面配置已实现；无登录访问是当前部署事实；视频生成仍未实现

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
| `elevenlabs` | 配音 | `https://api.elevenlabs.io/v1` | `eleven_multilingual_v2` | `REM_ELEVENLABS_API_KEY` |

这张表来自 `video.lute-tlz-dddd.top`（Short Video Factory）的 `MODEL_ROUTE_GROUPS`，是 S1-S6 场景要复用的模型矩阵。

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
| `GET` | `/api/v1/settings/providers` | 返回 9 个 provider、掩码、来源、`encryption_configured`、`write_protected` |
| `PUT` | `/api/v1/settings/providers/{provider_key}` | 保存 base URL、模型、密钥、启用状态；省略 `api_key` 时保留旧密文 |
| `DELETE` | `/api/v1/settings/providers/{provider_key}` | 删除数据库记录，环境变量回退仍然生效 |
| `POST` | `/api/v1/settings/providers/{provider_key}/test` | 仅文本 provider 支持；调用 `/models` 验证凭据 |

写入可选要求 `X-Settings-Token`，对应 `REM_SETTINGS_WRITE_TOKEN`。读取永远不需要令牌。

## 5. 脚本工作流如何取值

`REM_SCRIPT_PROVIDER_KEY` 选择脚本 provider（默认 `openai`）。建任务时服务端解析该 provider 的实际模型并写入 generation 的 input digest；Worker 再次通过同一个服务解析凭据后调用 provider。因此页面保存 key 后无需重启。

## 6. 安全边界

- 密钥不进入日志、Problem Details、Job 记录或浏览器响应。
- 页面只显示 `****` 加末四位。
- 写接口默认开放。没有网络边界的公开部署，任何人打开设置页都能改 key 并消耗额度。需要保护时设置 `REM_SETTINGS_WRITE_TOKEN`。
- 这不是账号、RBAC 或租户方案；不新增账号、计费、排名、发布范围。

## 7. 与 S1-S6 的关系

S1-S6 是 Short Video Factory 的六个创作场景：S1 商品直拍、S2 品牌宣传片、S3 网红二创、S4 实拍素材生成、S5 品牌VLOG、Fast 快速模式。当前仓库只有脚本生成、Storyboard preflight 和静帧 animatic，没有视频生成、TTS 或合成实现。

provider 配置是这条链路的前置基础设施，不等于视频生成能力。视频生成需要新的 `VideoGenerationProvider`、`ProviderRun` 账本、受控媒体存储、预算与权利门，以及真实付费 smoke；在这些实现和验证完成前，不得把 S1-S6 写成已支持。
