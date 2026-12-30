"""Pure port for localized product-claim translation (B9 / AD-12).

Zero imports from app.adapters.*.
"""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field


class TranslationSegment(BaseModel):
    model_config = ConfigDict(frozen=True)

    segment_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    fact_id: str | None = None


class TranslationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    source_locale: str = "zh-CN"
    target_locale: str
    segments: list[TranslationSegment] = Field(min_length=1)
    glossary: dict[str, str] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=1, max_length=255)


class TranslatedSegment(BaseModel):
    model_config = ConfigDict(frozen=True)

    segment_id: str
    text: str
    fact_id: str | None = None


class TranslationUsage(BaseModel):
    model_config = ConfigDict(frozen=True)

    prompt_tokens: int = 0
    completion_tokens: int = 0
    characters: int = 0


class TranslationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: str
    model: str
    source_locale: str
    target_locale: str
    segments: list[TranslatedSegment]
    usage: TranslationUsage


class TranslationProviderError(Exception):
    code = "TRANSLATION_PROVIDER_ERROR"

    def __init__(self, message: str, *, submit_outcome: str = "unknown") -> None:
        super().__init__(message)
        self.submit_outcome = submit_outcome


class TranslationProvider(Protocol):
    provider_label: str

    async def translate(self, request: TranslationRequest) -> TranslationResult: ...
