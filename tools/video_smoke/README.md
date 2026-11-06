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
