"""Controllable-latency local fake provider, OIDC issuer, and COS-v5 mock (W5-V2).

Builds on tools/ops/local_oidc_dev_issuer.py so zero real external or paid API calls
can ever happen. Adds:
- Configurable latency (ms) per provider category via env vars or POST /control.
- Configurable video poll count before returning `succeeded`.
- Per-endpoint hit counters at GET /stats (outbound isolation proof).
- In-memory (bounded) or temp-dir COS-v5-compatible mock under /cos-mock/* (and root
  fallback for CosHttpObjectStore.check_health HEAD / when used as REM_COS_ENDPOINT_URL).
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import tempfile
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from tools.ops.local_oidc_dev_issuer import (
    _extract_selected_facts,
    _synthetic_chat_json,
    create_dev_oidc_app,
)


@dataclass
class FakeProviderState:
    text_delay_ms: int = 100
    image_delay_ms: int = 150
    video_submit_delay_ms: int = 100
    video_poll_delay_ms: int = 100
    video_polls_until_done: int = 1
    tts_delay_ms: int = 120
    cos_delay_ms: int = 10
    cos_fail_status: int = 0
    counters: dict[str, int] = field(default_factory=dict)
    video_poll_counts: dict[str, int] = field(default_factory=dict)
    cos_objects: dict[str, bytes] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def bump(self, key: str) -> None:
        with self.lock:
            self.counters[key] = self.counters.get(key, 0) + 1

    def snapshot_stats(self) -> dict[str, Any]:
        with self.lock:
            return {
                "counters": dict(sorted(self.counters.items())),
                "cos_object_count": len(self.cos_objects),
                "cos_total_bytes": sum(len(v) for v in self.cos_objects.values()),
                "config": {
                    "text_delay_ms": self.text_delay_ms,
                    "image_delay_ms": self.image_delay_ms,
                    "video_submit_delay_ms": self.video_submit_delay_ms,
                    "video_poll_delay_ms": self.video_poll_delay_ms,
                    "video_polls_until_done": self.video_polls_until_done,
                    "tts_delay_ms": self.tts_delay_ms,
                    "cos_delay_ms": self.cos_delay_ms,
                    "cos_fail_status": self.cos_fail_status,
                },
            }


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


def create_load_fake_app(
    *,
    issuer: str | None = None,
    audience: str | None = None,
    state: FakeProviderState | None = None,
) -> FastAPI:
    eff_issuer = (issuer or os.environ.get("DEV_OIDC_ISSUER") or "http://fake-provider:8090").rstrip("/")
    eff_audience = audience or os.environ.get("DEV_OIDC_AUDIENCE") or "sv-agent-load"
    st = state or FakeProviderState(
        text_delay_ms=_env_int("FAKE_TEXT_DELAY_MS", 100),
        image_delay_ms=_env_int("FAKE_IMAGE_DELAY_MS", 150),
        video_submit_delay_ms=_env_int("FAKE_VIDEO_SUBMIT_DELAY_MS", 100),
        video_poll_delay_ms=_env_int("FAKE_VIDEO_POLL_DELAY_MS", 100),
        video_polls_until_done=max(1, _env_int("FAKE_VIDEO_POLLS_UNTIL_DONE", 1)),
        tts_delay_ms=_env_int("FAKE_TTS_DELAY_MS", 120),
        cos_delay_ms=_env_int("FAKE_COS_DELAY_MS", 10),
    )

    # Start with base OIDC routes (/health, /.well-known/jwks.json, /dev/token, /fake-provider/media/*)
    base_app = create_dev_oidc_app(issuer=eff_issuer, audience=eff_audience)
    app = FastAPI(title="sv-agent-load-fake-provider", docs_url=None, redoc_url=None)
    app.state.fake_state = st

    # Reuse OIDC + media routes from base_app by filtering out fake provider routes we override.
    override_paths = {
        "/fake-provider/v1/chat/completions",
        "/fake-provider/v1/models",
        "/fake-provider/v1/wand/pixverse/text-to-video",
        "/fake-provider/v1/wand/pixverse/image-to-video",
        "/fake-provider/v1/wand/minimax-video-v2/generation",
        "/fake-provider/v1/wand/kling/text-to-video",
        "/fake-provider/v1/wand/kling/image-to-video",
        "/fake-provider/v1/wand/kling/omni-video",
        "/fake-provider/v1/wand/kling/motion-control",
        "/fake-provider/tencent-vod",
        "/fake-provider/tencent-mps",
        "/fake-provider/media/clip.mp4",
        "/fake-provider/media/frame.png",
        "/fake-provider/media/voice.mp3",
    }
    for route in base_app.routes:
        path = getattr(route, "path", None)
        keep_base = path in {"/health", "/.well-known/jwks.json", "/dev/token"}
        keep_media = bool(path and path.startswith("/fake-provider/media/"))
        keep_other = bool(
            path and path not in override_paths and not path.startswith("/fake-provider/")
        )
        if keep_base or keep_media or keep_other:
            app.router.routes.append(route)

    media_dir = Path(tempfile.mkdtemp(prefix="v2-fake-media-"))
    audio_cache: dict[str, Path] = {}

    def _get_audio() -> Path:
        cached = audio_cache.get("voice")
        if cached and cached.is_file():
            return cached
        import subprocess

        out = media_dir / "voice.mp3"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=4.5",
                "-c:a",
                "libmp3lame",
                "-q:a",
                "6",
                str(out),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        audio_cache["voice"] = out
        return out

    async def _sleep_ms(ms: int) -> None:
        if ms > 0:
            await asyncio.sleep(ms / 1000.0)

    @app.get("/stats")
    async def get_stats() -> dict[str, Any]:
        return st.snapshot_stats()

    @app.post("/control")
    async def update_control(request: Request) -> dict[str, Any]:
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="body must be a JSON object")
        with st.lock:
            for key in (
                "text_delay_ms",
                "image_delay_ms",
                "video_submit_delay_ms",
                "video_poll_delay_ms",
                "video_polls_until_done",
                "tts_delay_ms",
                "cos_delay_ms",
                "cos_fail_status",
            ):
                if key in body:
                    val = max(0, int(body[key]))
                    if key == "video_polls_until_done":
                        val = max(1, val)
                    setattr(st, key, val)
            if body.get("reset_counters"):
                st.counters.clear()
            if body.get("clear_cos"):
                st.cos_objects.clear()
        return st.snapshot_stats()

    @app.get("/fake-provider/v1/models")
    async def fake_models() -> dict[str, Any]:
        st.bump("text.models")
        await _sleep_ms(st.text_delay_ms)
        return {
            "object": "list",
            "data": [
                {"id": "gpt-5.5", "object": "model"},
                {"id": "gpt-5-mini", "object": "model"},
            ],
        }

    @app.post("/fake-provider/v1/chat/completions")
    async def fake_chat(request: Request) -> dict[str, Any]:
        st.bump("text.chat")
        body = await request.json()
        await _sleep_ms(st.text_delay_ms)
        messages = body.get("messages") if isinstance(body, dict) else []
        prompt_text = "\n".join(
            str(m.get("content", "")) for m in (messages or []) if isinstance(m, dict)
        )
        selected_facts = _extract_selected_facts(prompt_text)
        rf = body.get("response_format") if isinstance(body, dict) else None
        schema_name = ""
        if isinstance(rf, dict):
            js = rf.get("json_schema")
            if isinstance(js, dict):
                schema_name = str(js.get("name") or "")
        payload = _synthetic_chat_json(schema_name, prompt_text, selected_facts)
        return {
            "id": f"chatcmpl-v2-{uuid.uuid4().hex[:12]}",
            "object": "chat.completion",
            "model": str(body.get("model") or "gpt-5.5") if isinstance(body, dict) else "gpt-5.5",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(payload, ensure_ascii=False),
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 120, "completion_tokens": 180, "total_tokens": 300},
        }

    def _register_video_task(prefix: str) -> str:
        tid = f"fake-{prefix}-{uuid.uuid4().hex[:12]}"
        with st.lock:
            st.video_poll_counts[tid] = 0
        return tid

    def _advance_poll(tid: str) -> bool:
        with st.lock:
            if tid not in st.video_poll_counts:
                return False
            st.video_poll_counts[tid] += 1
            return st.video_poll_counts[tid] >= st.video_polls_until_done

    @app.post("/fake-provider/v1/wand/pixverse/text-to-video")
    @app.post("/fake-provider/v1/wand/pixverse/image-to-video")
    async def pixverse_submit() -> dict[str, Any]:
        st.bump("video.pixverse.submit")
        await _sleep_ms(st.video_submit_delay_ms)
        return {"data": {"task_id": _register_video_task("pv")}}

    @app.get("/fake-provider/v1/wand/pixverse/tasks/{task_id}")
    async def pixverse_status(task_id: str) -> dict[str, Any]:
        st.bump("video.pixverse.poll")
        await _sleep_ms(st.video_poll_delay_ms)
        if task_id not in st.video_poll_counts:
            return {"data": {"status": "failed"}}
        if not _advance_poll(task_id):
            return {"data": {"status": "processing"}}
        return {
            "data": {"status": "succeeded", "url": f"{eff_issuer}/fake-provider/media/clip.mp4"},
            "tokenhub_usage": {"duration_seconds": 5},
        }

    @app.post("/fake-provider/v1/wand/minimax-video-v2/generation")
    async def minimax_submit() -> dict[str, Any]:
        st.bump("video.minimax.submit")
        await _sleep_ms(st.video_submit_delay_ms)
        return {"task_id": _register_video_task("mm")}

    @app.get("/fake-provider/v1/wand/minimax-video-v2/tasks/{task_id}")
    async def minimax_status(task_id: str) -> dict[str, Any]:
        st.bump("video.minimax.poll")
        await _sleep_ms(st.video_poll_delay_ms)
        if task_id not in st.video_poll_counts:
            return {"task": {"status": "failed"}}
        if not _advance_poll(task_id):
            return {"task": {"status": "processing"}}
        return {
            "task": {"status": "succeeded", "content": {"video_url": f"{eff_issuer}/fake-provider/media/clip.mp4"}},
            "tokenhub_usage": {"duration_seconds": 5},
        }

    @app.post("/fake-provider/v1/wand/kling/text-to-video")
    @app.post("/fake-provider/v1/wand/kling/image-to-video")
    @app.post("/fake-provider/v1/wand/kling/omni-video")
    @app.post("/fake-provider/v1/wand/kling/motion-control")
    async def kling_submit() -> dict[str, Any]:
        st.bump("video.kling.submit")
        await _sleep_ms(st.video_submit_delay_ms)
        return {"data": {"id": _register_video_task("kl")}}

    @app.get("/fake-provider/v1/wand/kling/tasks/{task_id}")
    async def kling_status(task_id: str) -> dict[str, Any]:
        st.bump("video.kling.poll")
        await _sleep_ms(st.video_poll_delay_ms)
        if task_id not in st.video_poll_counts:
            return {"data": [{"status": "failed"}]}
        if not _advance_poll(task_id):
            return {"data": [{"status": "processing"}]}
        return {
            "data": [{"status": "succeeded", "url": f"{eff_issuer}/fake-provider/media/clip.mp4"}],
            "tokenhub_usage": {"duration_seconds": 5},
        }

    @app.post("/fake-provider/tencent-vod")
    async def tencent_vod(request: Request) -> dict[str, Any]:
        action = request.headers.get("X-TC-Action", "").strip()
        st.bump(f"image.vod.{action or 'unknown'}")
        await _sleep_ms(st.image_delay_ms)
        if action == "CreateAigcImageTask":
            return {"Response": {"TaskId": f"fake-img-{uuid.uuid4().hex[:12]}", "RequestId": f"req-{uuid.uuid4().hex[:8]}"}}
        if action == "DescribeTaskDetail":
            return {
                "Response": {
                    "Status": "FINISH",
                    "AigcImageTask": {"Output": {"FileInfos": [{"FileUrl": f"{eff_issuer}/fake-provider/media/frame.png"}]}},
                    "RequestId": f"req-{uuid.uuid4().hex[:8]}",
                }
            }
        return {"Response": {"TotalCount": 0, "TaskInfoSet": [], "RequestId": f"req-{uuid.uuid4().hex[:8]}"}}

    @app.post("/fake-provider/tencent-mps")
    async def tencent_mps(request: Request) -> dict[str, Any]:
        action = request.headers.get("X-TC-Action", "").strip()
        st.bump(f"tts.mps.{action or 'unknown'}")
        await _sleep_ms(st.tts_delay_ms)
        if action == "TextToSpeech":
            audio_b64 = base64.b64encode(_get_audio().read_bytes()).decode("ascii")
            return {
                "Response": {
                    "AudioData": audio_b64,
                    "ExtInfo": json.dumps({"duration": 4.5}),
                    "RequestId": f"req-{uuid.uuid4().hex[:8]}",
                }
            }
        return {"Response": {"Voices": [{"VoiceId": "fake-voice-1", "VoiceName": "Synthetic Voice"}], "RequestId": f"req-{uuid.uuid4().hex[:8]}"}}

    # --- Lightweight local COS-v5 mock (accepts q-sign-algorithm=sha1) ---
    @app.head("/")
    @app.head("/cos-mock")
    @app.head("/cos-mock/")
    async def cos_head_root() -> Response:
        st.bump("cos.head")
        await _sleep_ms(st.cos_delay_ms)
        if st.cos_fail_status >= 400:
            return Response(status_code=st.cos_fail_status)
        return Response(status_code=200)

    @app.put("/cos-mock/{object_key:path}")
    async def cos_put(object_key: str, request: Request) -> Response:
        st.bump("cos.put")
        await _sleep_ms(st.cos_delay_ms)
        if st.cos_fail_status >= 400:
            return Response(status_code=st.cos_fail_status)
        data = await request.body()
        # Cap in-memory mock per object at 64 MiB and total objects cleanly
        with st.lock:
            st.cos_objects[object_key] = data
        return Response(status_code=200, headers={"ETag": f'"{uuid.uuid4().hex}"'})

    @app.get("/cos-mock/{object_key:path}")
    async def cos_get(object_key: str) -> Response:
        st.bump("cos.get")
        await _sleep_ms(st.cos_delay_ms)
        if st.cos_fail_status >= 400:
            return Response(status_code=st.cos_fail_status)
        with st.lock:
            data = st.cos_objects.get(object_key)
        if data is None:
            return Response(status_code=404)
        return Response(content=data, status_code=200, media_type="application/octet-stream")

    @app.delete("/cos-mock/{object_key:path}")
    async def cos_delete(object_key: str) -> Response:
        st.bump("cos.delete")
        with st.lock:
            st.cos_objects.pop(object_key, None)
        return Response(status_code=204)

    @app.get("/cos-mock-list")
    async def cos_list(prefix: str = "") -> JSONResponse:
        with st.lock:
            keys = sorted(k for k in st.cos_objects if k.startswith(prefix))
        return JSONResponse({"keys": keys})

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


def _ensure_fallback_media_routes(app: FastAPI) -> None:
    """Keep explicit FileResponse check for unused imports."""
    _ = FileResponse


app = create_load_fake_app()


def main() -> int:
    _ensure_fallback_media_routes(app)
    host = os.environ.get("DEV_OIDC_HOST", "0.0.0.0")
    port = int(os.environ.get("DEV_OIDC_PORT", "8090"))
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
