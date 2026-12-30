"""Pure port for licensed avatar video generation and lip-sync (B9 / AD-12).

Zero imports from app.adapters.*.
"""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.domain.video.contracts import VideoTaskState

AvatarShotMode = Literal["avatar_talking_head", "product_holding_live"]
LipSyncMode = Literal["speed", "precision"]


class AvatarGenerationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    avatar_ref: str = Field(min_length=1, max_length=128)
    shot_kind: AvatarShotMode = "avatar_talking_head"
    audio_storage_path: str | None = None
    audio_sha256: str | None = None
    script_text: str | None = None
    locale: str = "zh-CN"
    product_reference_image_urls: list[str] = Field(default_factory=list)
    lip_sync_enabled: bool = True
    resolution: str = "720p"
    aspect_ratio: str = "9:16"
    duration_seconds: int = Field(gt=0)
    idempotency_key: str = Field(min_length=1, max_length=255)


class AvatarSubmission(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: str
    model: str
    task_id: str
    state: VideoTaskState


class AvatarTaskResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    task_id: str
    state: VideoTaskState
    video_bytes: bytes | None = None
    mime_type: str = "video/mp4"
    duration_seconds: float | None = None
    has_audio: bool = True
    error_code: str | None = None
    error_message: str | None = None


class LipSyncRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    source_video_path: str = Field(min_length=1)
    source_video_sha256: str = Field(min_length=1)
    audio_path: str = Field(min_length=1)
    audio_sha256: str = Field(min_length=1)
    locale: str = "en-US"
    duration_seconds: int = Field(gt=0)
    sync_mode: LipSyncMode = "speed"
    idempotency_key: str = Field(min_length=1, max_length=255)


class AvatarProviderError(Exception):
    code = "AVATAR_PROVIDER_ERROR"

    def __init__(self, message: str, *, submit_outcome: Literal["not_accepted", "unknown"] = "unknown") -> None:
        super().__init__(message)
        self.submit_outcome = submit_outcome


class AvatarProvider(Protocol):
    provider_label: str

    async def submit(self, request: AvatarGenerationRequest) -> AvatarSubmission: ...

    async def get_status(self, submission: AvatarSubmission) -> AvatarTaskResult: ...

    async def submit_lip_sync(self, request: LipSyncRequest) -> AvatarSubmission: ...

    async def get_lip_sync_status(self, submission: AvatarSubmission) -> AvatarTaskResult: ...
