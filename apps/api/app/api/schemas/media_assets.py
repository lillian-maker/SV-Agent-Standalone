from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domain.video.media_assets import (
    AssetRenditionRole,
    MediaAssetEventType,
    MediaAssetKind,
    MediaAssetReuseRole,
    MediaAssetReviewVerdict,
    MediaAssetRightsStatus,
    MediaAssetStorageStatus,
)
from app.domain.video.scenes import SceneKey


class AssetRenditionOutput(BaseModel):
    id: UUID
    rendition_role: AssetRenditionRole
    sha256: str | None
    size_bytes: int | None
    mime_type: str
    storage_status: MediaAssetStorageStatus
    duration_seconds: float | None
    width: int | None
    height: int | None
    video_codec: str | None
    has_audio: bool | None
    is_primary: bool
    created_at: datetime


class MediaAssetEventOutput(BaseModel):
    sequence: int
    event_type: MediaAssetEventType
    actor_id: str | None
    payload: dict[str, Any]
    created_at: datetime


class MediaAssetItemOutput(BaseModel):
    id: UUID
    asset_kind: MediaAssetKind
    source_project_id: UUID
    product_id: UUID | None
    fact_snapshot_id: UUID | None
    scene_key: SceneKey
    step_key: str
    step_revision: int
    artifact_index: int
    provider: str | None
    model: str | None
    sha256: str | None
    size_bytes: int | None
    mime_type: str
    duration_seconds: float | None
    width: int | None
    height: int | None
    has_audio: bool | None
    storage_status: MediaAssetStorageStatus
    content_duplicate_of_id: UUID | None
    source_asset_id: UUID | None
    title: str
    tags: list[str]
    review_verdict: MediaAssetReviewVerdict
    technical_verdict: str | None
    human_review_decision: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    rights_status: MediaAssetRightsStatus
    effective_rights_status: MediaAssetRightsStatus
    rights_expires_at: datetime | None
    rights_note: str | None
    archived_at: datetime | None
    archived_by: str | None
    downloadable: bool
    download_block_reason: str | None
    reusable: bool
    reuse_block_reason: str | None
    default_reuse_role: MediaAssetReuseRole | None
    created_by_user_id: str | None
    created_at: datetime
    updated_at: datetime


class MediaAssetDetailOutput(MediaAssetItemOutput):
    renditions: list[AssetRenditionOutput]
    events: list[MediaAssetEventOutput]


class MediaAssetListOutput(BaseModel):
    items: list[MediaAssetItemOutput]
    next_cursor: str | None
    has_more: bool


class MediaAssetProductOptionOutput(BaseModel):
    product_id: UUID
    title: str


class MediaAssetUpdateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=500)
    tags: list[str] | None = Field(default=None, max_length=32)
    rights_status: MediaAssetRightsStatus | None = None
    rights_expires_at: datetime | None = None
    rights_note: str | None = Field(default=None, max_length=1000)
