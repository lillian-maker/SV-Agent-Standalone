"""Deterministic fake multilingual dubbing TTS provider (B9 / AD-12).

Name contains 'fake' so DeliveryEnvelope automatically records UNKNOWN_FAKE_PROVIDER.
Never calls any external network API.
"""

from __future__ import annotations

import hashlib

from app.domain.video.shots import estimate_voiceover_duration_seconds
from app.ports.tts_provider import TtsProvider, TtsRequest, TtsResult


class FakeDubbingTtsProvider(TtsProvider):
    provider_label: str = "fake-dubbing-tts"
    default_model: str = "fake-dubbing-tts-v1"

    def __init__(self) -> None:
        self.calls: list[TtsRequest] = []

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        self.calls.append(request)
        dur = max(0.8, round(estimate_voiceover_duration_seconds(
            request.text,
            language=request.language,
            speed=request.speed,
        ), 2))
        digest = hashlib.sha256(
            f"fake-dubbing-tts:{request.language}:{request.voice}:{request.text}".encode()
        ).hexdigest()
        payload = f"ID3FAKE_DUBBING_TTS:{request.language}:{digest}:{dur}".encode()
        return TtsResult(
            model=request.model or self.default_model,
            audio=payload,
            mime_type="audio/mpeg",
            duration_seconds=dur,
        )
