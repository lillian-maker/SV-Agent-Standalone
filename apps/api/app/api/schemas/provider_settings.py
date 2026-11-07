from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

ProviderKindValue = Literal["text", "image", "video", "voice", "music"]


class ProviderSettingOutput(BaseModel):
    provider_key: str
    label: str
    role: str
    kinds: list[ProviderKindValue]
    base_url: str
    model: str
    candidate_models: list[str]
    configured: bool
    masked_key: str | None
    source: Literal["database", "environment"] | None
    enabled: bool
    revision: int | None
    updated_at: datetime | None


class ProviderSettingListOutput(BaseModel):
    providers: list[ProviderSettingOutput]
    encryption_configured: bool
    write_protected: bool


class ProviderSettingUpdateInput(BaseModel):
    base_url: str = Field(min_length=1, max_length=2048)
    model: str = Field(min_length=1, max_length=200)
    api_key: str | None = Field(default=None, max_length=8192)
    enabled: bool = True


class ProviderTestOutput(BaseModel):
    provider_key: str
    ok: bool
    detail: str


class ProviderDeleteOutput(BaseModel):
    provider_key: str
    deleted: bool


class TtsVoiceOutput(BaseModel):
    voice_id: str
    name: str
    category: str | None = None
    gender: str | None = None
    languages: list[str] = Field(default_factory=list)
    compatible: bool | None = None


class TtsVoiceListOutput(BaseModel):
    verified_voice_id: str
    warning: str
    voices: list[TtsVoiceOutput]
