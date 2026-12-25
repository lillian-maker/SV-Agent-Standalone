from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

StorageSyncState = Literal["synced", "local_only", "local_only_degraded"]


class AssetKind(StrEnum):
    SOURCE_VIDEO = "source_video"
    LIVE_FOOTAGE = "live_footage"


@dataclass(frozen=True, slots=True)
class VideoProjectAsset:
    id: UUID
    project_id: UUID
    kind: AssetKind
    storage_path: str
    sha256: str
    mime_type: str
    size_bytes: int
    duration_seconds: float | None
    width: int | None
    height: int | None
    video_codec: str | None
    has_audio: bool | None
    created_at: datetime
    storage_sync: StorageSyncState = "local_only"
