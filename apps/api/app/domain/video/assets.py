from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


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
