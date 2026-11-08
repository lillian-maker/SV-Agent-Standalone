# Video smoke

One controlled TokenHub video generation. This tool spends money and refuses to run without
`--confirm-paid`.

```bash
export REM_TOKENHUB_API_KEY=...
rtk uv run --project apps/api python tools/video_smoke/run.py \
  --model pixverse-video-c1 \
  --prompt "A white baby bottle on a clean kitchen counter, soft morning light" \
  --duration 1 \
  --resolution 360p \
  --aspect-ratio 9:16 \
  --confirm-paid
```

The first run should be the cheapest PixVerse task. After that, test `kling-video-v3-turbo`,
`minimax-video-h3-max`, and `vidu-video-q3-turbo` before moving to the primary models.

The tool prints a JSON receipt with the local artifact path, SHA-256, and ffprobe fields. It never
prints the provider output URL or the API key. Every `succeeded` response still needs human content
review; it is not a rights, commercial, brand or publication approval.

## Tencent Cloud VOD AIGC image

VOD AIGC uses `CreateAigcImageTask` and `DescribeTaskDetail`, not the OpenAI-compatible
`/images/generations` route. Store `SubAppId:SecretId:SecretKey` in the settings UI or in
`REM_TENCENT_VOD_AIGC_SECRET`:

```bash
export REM_TENCENT_VOD_AIGC_SECRET='1234567890:SecretId:SecretKey'
rtk uv run --project apps/api python tools/video_smoke/image.py \
  --model OG:image2_high \
  --prompt "A white baby bottle on a clean kitchen counter" \
  --size 1024x1792 \
  --confirm-paid
```

The tool creates one paid async image task, polls it, downloads the temporary output and prints a
local artifact receipt. It never prints the provider output URL or the secret.

## TokenHub image

The TokenHub route calls the OpenAI-compatible `/images/generations` endpoint. Set
`TOKENHUB_API_KEY` and pass `--provider tokenhub` with an explicit model id:

```bash
export TOKENHUB_API_KEY=...
rtk uv run --project apps/api python tools/video_smoke/image.py \
  --provider tokenhub \
  --model hy-image-v3.5-preview \
  --prompt "A white baby bottle on a clean kitchen counter" \
  --size 1024x1792 \
  --confirm-paid
```

`TOKENHUB_BASE_URL` or `--base-url` overrides the default
`https://tokenhub.tencentmaas.com/v1`. As of 2026-11-08 the route still returned
`400 service ID does not exist` for `hy-image-v3.5-preview`, `seedream-image-v5.0-pro` and
`hy-image-v3`. Run this smoke after the online inference service is enabled; a mock-passing adapter
is not provider acceptance.

## Tencent Cloud MPS TTS

The TTS tool uses the Tencent Cloud MPS `TextToSpeech` API, not the OpenAI-compatible
`/audio/speech` route. Store the Tencent Cloud `SecretId:SecretKey` pair in the settings UI or in
`REM_TENCENT_MPS_SECRET`. `DescribeVoices` is a read-only call, but its `s1_` system voices may
belong to other engines and are not guaranteed to work with TTS-L1 models:

```bash
export REM_TENCENT_MPS_SECRET='SecretId:SecretKey'
rtk uv run --project apps/api python tools/video_smoke/tts.py --list-voices
```

The verified combination is `tts-l1-v3` plus the TTS-L1 document's default voice
`5mZxJZhSmJTjL7GoYfYI`. Then synthesize a short, fact-bound line:

```bash
export REM_TENCENT_MPS_VOICE_ID='5mZxJZhSmJTjL7GoYfYI'
rtk uv run --project apps/api python tools/video_smoke/tts.py \
  --text "A practical pouch for busy mornings." \
  --model tts-l1-v3 \
  --confirm-paid
```

Synthesis spends money and refuses to run without `--confirm-paid`. The receipt contains only the
local artifact path, SHA-256, size, MIME type and duration.

## TokenHub TTS

The TokenHub route calls the OpenAI-compatible `/audio/speech` endpoint. Pass the exact model and
voice granted in the TokenHub console. `--voice-id` falls back to `TOKENHUB_TTS_VOICE_ID`:

```bash
export TOKENHUB_API_KEY=...
export TOKENHUB_TTS_VOICE_ID=...
rtk uv run --project apps/api python tools/video_smoke/tts.py \
  --provider tokenhub \
  --model <tokenhub-tts-model> \
  --text "A practical pouch for busy mornings." \
  --confirm-paid
```

This route is not verified. If the domestic `/v1/audio/speech` endpoint is unavailable, use an
international-site key or stay on the verified Tencent Cloud MPS route. `--list-voices` is
Tencent MPS only.
