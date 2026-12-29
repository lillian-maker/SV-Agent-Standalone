"""Deterministic fake translation provider (B9 / AD-12).

Name contains 'fake' so DeliveryEnvelope automatically records UNKNOWN_FAKE_PROVIDER.
Never calls any external network API.
"""

from __future__ import annotations

import math

from app.ports.translation_provider import (
    TranslatedSegment,
    TranslationProvider,
    TranslationRequest,
    TranslationResult,
    TranslationUsage,
)

_SYNTHETIC_GLOSSARY: dict[str, str] = {
    "温和舒适，适合敏感肌": "Gentle comfort for sensitive skin",
    "便携轻巧，随身携带": "Compact and lightweight for everyday carry",
    "长效续航24小时": "Up to 24 hours of battery life",
}


class FakeTranslationProvider(TranslationProvider):
    provider_label: str = "fake-translation"
    default_model: str = "fake-translation-v1"

    def __init__(self) -> None:
        self.calls: list[TranslationRequest] = []

    async def translate(self, request: TranslationRequest) -> TranslationResult:
        self.calls.append(request)
        out_segments: list[TranslatedSegment] = []
        total_chars = 0
        out_chars = 0
        for seg in request.segments:
            total_chars += len(seg.text)
            if seg.text in request.glossary:
                translated = request.glossary[seg.text]
            elif seg.text in _SYNTHETIC_GLOSSARY and request.target_locale == "en-US":
                translated = _SYNTHETIC_GLOSSARY[seg.text]
            elif request.target_locale == "en-US":
                translated = f"[en-US] {seg.text}"
            elif request.target_locale == "zh-CN":
                translated = f"[zh-CN] {seg.text}"
            else:
                translated = f"[{request.target_locale}] {seg.text}"
            out_chars += len(translated)
            out_segments.append(
                TranslatedSegment(
                    segment_id=seg.segment_id,
                    text=translated,
                    fact_id=seg.fact_id,
                )
            )
        return TranslationResult(
            provider=self.provider_label,
            model=request.model or self.default_model,
            source_locale=request.source_locale,
            target_locale=request.target_locale,
            segments=out_segments,
            usage=TranslationUsage(
                prompt_tokens=max(1, math.ceil(total_chars / 2.5)),
                completion_tokens=max(1, math.ceil(out_chars / 2.5)),
                characters=total_chars,
            ),
        )
