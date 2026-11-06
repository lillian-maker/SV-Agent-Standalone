# Magpie 模型清单

> 拉取日期：2026-11-06  
> 来源：`tokenhub` 与 `vod` 的 `/v1/models` 实时返回  
> 说明：清单包含模型目录中列出的所有 ID；可调用性、配额和 `response_format` 支持以 `model-routing-plan.md` 的实测结果为准。

## TokenHub（125 个）

| 分类 | 数量 | 模型 |
| --- | --- | --- |
| 文本/通用 | 35 | `deepseek-v4-flash-0731`, `deepseek-v4-flash-202605`, `deepseek-v4-pro`, `deepseek-v4-pro-0813`, `deepseek-v4-pro-202606`, `deepseek-v4.1-flash`, `deepseek-v4.1-flash-1017`, `deepseek/deepseek-flash`, `glm-5.2`, `glm-5.3`, `glm-5.3-flash`, `glm-5.3-flashx`, `hunyuan-role-latest`, `hy-mt2-lite`, `hy-mt2-plus`, `hy-mt2-pro`, `hy-role`, `hy-world2-panorama`, `hy-world2-scene`, `hy3`, `hy4`, `hy4-preview`, `kimi-k2.6`, `kimi-k2.7-code`, `kimi-k2.7-code-highspeed`, `kimi-k2.8-preview`, `kimi-k3`, `kimi-k3.1-pro`, `kimi-k3.1-pro-highspeed`, `mimo-v2.6-flash`, `mimo-v2.6-pro`, `minimax-m2.7`, `minimax-m3`, `minimax-m3.1-flash`, `step-5-preview` |
| 视觉理解 | 7 | `deepseek/deepseek-v4-flash-vision-exp`, `glm-5v-turbo`, `hunyuan-t1-vision-20250916`, `hunyuan-turbos-vision-video-20250728`, `hy-vision-2.0-instruct`, `kinfra-vl-embedding-2b`, `kinfra-vl-embedding-8b` |
| 视频生成 | 27 | `hy-video-v1.5`, `kling-video-motion-control-v2.6`, `kling-video-motion-control-v3.0`, `kling-video-o1`, `kling-video-v2.5-turbo`, `kling-video-v2.6`, `kling-video-v3`, `kling-video-v3-omni`, `kling-video-v3-turbo`, `kling-video-v4`, `minimax-video-h3`, `minimax-video-h3-max`, `minimax-video-v2.3`, `minimax-video-v2.3-fast`, `pixverse-video-c1`, `pixverse-video-v5.6`, `pixverse-video-v6.0`, `vidu-video-q2`, `vidu-video-q2-pro`, `vidu-video-q2-turbo`, `vidu-video-q3`, `vidu-video-q3-pro`, `vidu-video-q3-turbo`, `vidu-video-q4-preview`, `wand-vega-video-1.0-lite`, `wand-vega-video-1.5-lite`, `yt-video-humanactor` |
| 图像生成 | 14 | `hy-3d-polygen-image`, `hy-image-v3`, `hy-image-v3.5-preview`, `kling-image-o1`, `kling-image-v3`, `kling-image-v3-omni`, `seedream-image-v5.0-flash`, `seedream-image-v5.0-lite`, `seedream-image-v5.0-pro`, `vidu-image-q2`, `wand-vega-image-1.5-pro`, `wand-vega-image-flash`, `wand-vega-image-lite`, `wand-vega-image-pro` |
| 语音/音频 | 19 | `hy-asr-3.0-preview`, `indextts-2`, `minimax-music-v2.6`, `minimax-music-v3.0`, `minimax-speech-02-hd`, `minimax-speech-02-turbo`, `minimax-speech-2.6-hd`, `minimax-speech-2.6-turbo`, `minimax-speech-2.8-hd`, `minimax-speech-2.8-turbo`, `minimax-voice-clone`, `minimax-voice-design`, `mureka-music-v9`, `tenlai-asr-v1.0`, `tenlai-tts-v1.0`, `wand-asr-v1`, `wand-dubbing-clone-v1`, `wand-dubbing-clone-v2`, `wand-dubbing-sts-v1` |
| 向量/检索 | 2 | `kinfra-text-embedding-0.6b`, `kinfra-text-embedding-4b` |
| 3D | 21 | `hi3d-2.1`, `hi3d-3.0`, `hy-3d-3.0`, `hy-3d-3.1`, `hy-3d-component`, `hy-3d-express`, `hy-3d-format`, `hy-3d-motion`, `hy-3d-polygen-mesh`, `hy-3d-retopology`, `hy-3d-rigging`, `hy-3d-texture`, `hy-3d-uv`, `rodin-gen-3d-2.5`, `tripo-3d-3.1`, `tripo-3d-animation`, `tripo-3d-format`, `tripo-3d-p1`, `tripo-3d-p2`, `tripo-3d-rigging`, `tripo-3d-rigging-check` |

## VOD relay（74 个）

| 分类 | 数量 | 模型 |
| --- | --- | --- |
| 文本/通用 | 68 | `deepseek-flash`, `deepseek-v3.2`, `deepseek-v4-flash`, `deepseek-v4-pro`, `deepseek-v4.1-flash`, `gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-3-flash-preview`, `gemini-3.1-flash-lite`, `gemini-3.1-flash-lite-preview`, `gemini-3.1-pro-preview`, `gemini-3.5-flash`, `gemini-3.5-flash-lite`, `gemini-3.6-flash`, `gemini-3.7-flash`, `gemini-3.8-flash`, `gemini-4-argon`, `glm-5`, `glm-5-turbo`, `glm-5.1`, `glm-5.2`, `glm-5.3-flash`, `gpt-4.1`, `gpt-4o`, `gpt-5`, `gpt-5-chat`, `gpt-5-mini`, `gpt-5-nano`, `gpt-5.1`, `gpt-5.1-chat`, `gpt-5.2`, `gpt-5.2-chat`, `gpt-5.3-chat`, `gpt-5.3-codex`, `gpt-5.4`, `gpt-5.4-mini`, `gpt-5.4-nano`, `gpt-5.4-pro`, `gpt-5.5`, `gpt-5.5-pro`, `gpt-5.6-luna`, `gpt-5.6-sol`, `gpt-5.6-terra`, `gpt-6-astra`, `gpt-6-luna`, `gpt-6-sol`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-chat-latest`, `hy3`, `hy3-preview`, `hy4-preview`, `jev-1.13.0`, `jev-1.14.0`, `kimi-k2.5`, `kimi-k2.6`, `kimi-k2.7-code`, `kimi-k2.7-code-highspeed`, `kimi-k3`, `minimax-m2.5`, `minimax-m2.7`, `qt-3.5-plus`, `qt-3.8-flash`, `st-2.0-mini`, `st-2.1-pro`, `st-2.1-turbo`, `st-character`, `st-evolving` |
| 视觉理解 | 6 | `gemini-robotics-er-2-preview`, `qt-3.5-omni-flash`, `qt-3.8-omni-flash`, `wand-vega-vl-1.0-flash`, `wand-vega-vl-1.0-lite`, `wand-vega-vl-1.0-pro` |
