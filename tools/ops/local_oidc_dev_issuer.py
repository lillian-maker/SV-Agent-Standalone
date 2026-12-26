"""Local development & E2E OIDC JWKS issuer (NEVER use in production).

Generates a fresh ephemeral RSA-2048 keypair in memory on startup (zero static
private keys committed to the repository) and serves:
- GET  /health                  -> {"status": "ok"}
- GET  /.well-known/jwks.json   -> JWKS containing the current public key
- POST /dev/token               -> signs an RS256 Desktop Bearer JWT for dev/E2E
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from jwt.algorithms import RSAAlgorithm

DEFAULT_ISSUER = "http://dev-oidc:8090"
DEFAULT_AUDIENCE = "sv-agent-local"
DEFAULT_SCOPES = "desktop.commerce.read desktop.store desktop.governance.write"
DEFAULT_SUB = "dev-e2e-sub"
DEFAULT_EMAIL = "dev-e2e@example.test"


def create_dev_oidc_app(
    *,
    issuer: str | None = None,
    audience: str | None = None,
) -> FastAPI:
    eff_issuer = (issuer or os.environ.get("DEV_OIDC_ISSUER") or DEFAULT_ISSUER).strip()
    eff_audience = (audience or os.environ.get("DEV_OIDC_AUDIENCE") or DEFAULT_AUDIENCE).strip()
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = f"dev-rsa-{uuid.uuid4().hex[:12]}"
    jwk_dict = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk_dict["kid"] = kid
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "RS256"

    app = FastAPI(title="Local Dev OIDC Issuer", docs_url=None, redoc_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/.well-known/jwks.json")
    async def jwks() -> dict[str, list[dict[str, Any]]]:
        return {"keys": [jwk_dict]}

    @app.post("/dev/token")
    async def issue_dev_token(request: Request) -> dict[str, Any]:
        body: dict[str, Any] = {}
        raw = await request.body()
        if raw.strip():
            parsed = json.loads(raw.decode("utf-8"))
            if isinstance(parsed, dict):
                body = parsed
        now = int(time.time())
        ttl = int(body.get("ttl_seconds", 3600))
        sub = str(body.get("sub", DEFAULT_SUB))
        scope = body.get("scope", DEFAULT_SCOPES)
        if isinstance(scope, list):
            scope = " ".join(str(item) for item in scope)
        claims: dict[str, Any] = {
            "iss": str(body.get("iss", eff_issuer)),
            "sub": sub,
            "aud": body.get("aud", eff_audience),
            "iat": now,
            "nbf": now - 5,
            "exp": now + ttl,
            "jti": str(body.get("jti", f"dev-jti-{uuid.uuid4()}")),
            "scope": str(scope),
            "email": body.get("email", DEFAULT_EMAIL),
            "email_verified": bool(body.get("email_verified", True)),
            "phone_number_verified": bool(body.get("phone_number_verified", False)),
        }
        if body.get("billing_account_id"):
            claims["billing_account_id"] = str(body["billing_account_id"])
        token = jwt.encode(
            claims,
            private_key,
            algorithm="RS256",
            headers={"kid": kid},
        )
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": ttl,
            "issuer": claims["iss"],
            "audience": claims["aud"],
            "sub": sub,
        }

    # --- Dev/E2E fake provider endpoints (zero paid external calls) ---
    fake_video_tasks: dict[str, int] = {}
    fake_clip_path = Path(tempfile.gettempdir()) / "sv-agent-fake-clip.mp4"

    def _ensure_fake_clip() -> Path:
        if fake_clip_path.exists() and fake_clip_path.stat().st_size > 0:
            return fake_clip_path
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=540x960:rate=24:duration=5",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(fake_clip_path),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        return fake_clip_path

    @app.get("/fake-provider/v1/models")
    async def fake_models() -> dict[str, Any]:
        return {
            "object": "list",
            "data": [
                {"id": "deepseek-v4-flash", "object": "model"},
                {"id": "pixverse-video-c1", "object": "model"},
            ],
        }

    @app.post("/fake-provider/v1/chat/completions")
    async def fake_chat_completions(request: Request) -> dict[str, Any]:
        body = await request.json()
        messages = body.get("messages") if isinstance(body, dict) else []
        prompt_text = json.dumps(messages, ensure_ascii=False)
        if '"verdict"' in prompt_text or "quality audit" in prompt_text.lower():
            content = json.dumps(
                {
                    "verdict": "pass",
                    "summary": "Synthetic E2E quality audit passed.",
                    "findings": [],
                    "notes": "Generated by local dev fake provider.",
                },
                ensure_ascii=False,
            )
        else:
            content = json.dumps(
                {
                    "prompt": "A bright tabletop product showcase clip.",
                    "duration_seconds": 5,
                    "resolution": "540p",
                    "aspect_ratio": "9:16",
                },
                ensure_ascii=False,
            )
        return {
            "id": f"fake-chat-{uuid.uuid4().hex[:10]}",
            "object": "chat.completion",
            "model": body.get("model", "deepseek-v4-flash") if isinstance(body, dict) else "deepseek-v4-flash",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180},
        }

    @app.post("/fake-provider/v1/wand/pixverse/text-to-video")
    async def fake_pixverse_submit() -> dict[str, Any]:
        task_id = f"fake-pv-{uuid.uuid4().hex[:12]}"
        fake_video_tasks[task_id] = 0
        return {"ErrCode": 0, "Resp": {"video_id": task_id}}

    @app.get("/fake-provider/v1/wand/pixverse/tasks/{task_id}")
    async def fake_pixverse_status(task_id: str) -> dict[str, Any]:
        if task_id not in fake_video_tasks:
            return {"ErrCode": 0, "Resp": {"status": 5}}
        fake_video_tasks[task_id] += 1
        video_url = f"{eff_issuer.rstrip('/')}/fake-provider/media/clip.mp4"
        return {
            "ErrCode": 0,
            "Resp": {
                "status": 1,
                "url": video_url,
            },
        }

    @app.get("/fake-provider/media/clip.mp4")
    async def fake_clip_media() -> FileResponse:
        clip = _ensure_fake_clip()
        return FileResponse(str(clip), media_type="video/mp4")

    return app


app = create_dev_oidc_app()


def main() -> int:
    host = os.environ.get("DEV_OIDC_HOST", "0.0.0.0")
    port = int(os.environ.get("DEV_OIDC_PORT", "8090"))
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
