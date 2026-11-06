from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from app.domain.common.canonical import canonical_digest
from app.domain.video.contracts import video_model, video_route
from app.domain.video.scenes import SceneKey


class VideoGenerationStatus(StrEnum):
    QUEUED = "queued"
    SUBMITTED = "submitted"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATUSES = frozenset(
    {
        VideoGenerationStatus.SUCCEEDED,
        VideoGenerationStatus.FAILED,
        VideoGenerationStatus.CANCELLED,
    }
)


class InvalidVideoGenerationTransition(Exception):
    code = "INVALID_VIDEO_GENERATION_TRANSITION"


class VideoGenerationRevisionConflict(Exception):
    code = "VIDEO_GENERATION_REVISION_CONFLICT"


class VideoArtifactInvalid(Exception):
    code = "VIDEO_ARTIFACT_INVALID"


@dataclass(frozen=True, slots=True)
class VideoGenerationArtifact:
    storage_path: str
    sha256: str
    mime_type: str
    size_bytes: int
    duration_seconds: float | None
    width: int | None
    height: int | None
    video_codec: str | None
    has_audio: bool | None

    def __post_init__(self) -> None:
        if not self.storage_path or self.storage_path.startswith("/"):
            raise VideoArtifactInvalid("storage_path must be a relative path")
        if len(self.sha256) != 64 or any(
            character not in "0123456789abcdef" for character in self.sha256
        ):
            raise VideoArtifactInvalid("sha256 must be 64 lowercase hex characters")
        if self.size_bytes < 1:
            raise VideoArtifactInvalid("size_bytes must be positive")
        if not self.mime_type.startswith("video/"):
            raise VideoArtifactInvalid("mime_type must be a video type")


@dataclass(frozen=True, slots=True)
class VideoGenerationInputs:
    first_frame_url: str | None = None
    last_frame_url: str | None = None
    reference_image_urls: tuple[str, ...] = ()
    reference_video_url: str | None = None
    base_video_url: str | None = None
    motion_video_url: str | None = None
    character_orientation: str = "video"

    def __post_init__(self) -> None:
        for name, value in (
            ("first_frame_url", self.first_frame_url),
            ("last_frame_url", self.last_frame_url),
            ("reference_video_url", self.reference_video_url),
            ("base_video_url", self.base_video_url),
            ("motion_video_url", self.motion_video_url),
        ):
            _require_https(value, name)
        for url in self.reference_image_urls:
            _require_https(url, "reference_image_urls")
        if self.last_frame_url and not self.first_frame_url:
            raise ValueError("last_frame_url requires first_frame_url")
        if len(self.reference_image_urls) > 10:
            raise ValueError("at most 10 reference images are supported")
        if len(set(self.reference_image_urls)) != len(self.reference_image_urls):
            raise ValueError("reference_image_urls must be unique")
        if self.character_orientation not in {"image", "video"}:
            raise ValueError("character_orientation must be 'image' or 'video'")

    def to_dict(self) -> dict[str, Any]:
        return {
            "first_frame_url": self.first_frame_url,
            "last_frame_url": self.last_frame_url,
            "reference_image_urls": list(self.reference_image_urls),
            "reference_video_url": self.reference_video_url,
            "base_video_url": self.base_video_url,
            "motion_video_url": self.motion_video_url,
            "character_orientation": self.character_orientation,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "VideoGenerationInputs":
        return cls(
            first_frame_url=_optional_text(data.get("first_frame_url")),
            last_frame_url=_optional_text(data.get("last_frame_url")),
            reference_image_urls=tuple(
                item for item in data.get("reference_image_urls") or () if isinstance(item, str)
            ),
            reference_video_url=_optional_text(data.get("reference_video_url")),
            base_video_url=_optional_text(data.get("base_video_url")),
            motion_video_url=_optional_text(data.get("motion_video_url")),
            character_orientation=str(data.get("character_orientation") or "video"),
        )


@dataclass(frozen=True, slots=True)
class VideoGeneration:
    id: UUID
    idempotency_key: str
    input_digest: str
    scene: SceneKey
    prompt: str
    requested_model: str | None
    model: str
    fallback_model: str
    duration_seconds: int
    resolution: str
    aspect_ratio: str
    audio: bool
    inputs: VideoGenerationInputs
    status: VideoGenerationStatus
    provider: str | None
    provider_task_id: str | None
    artifact: VideoGenerationArtifact | None
    error_code: str | None
    error_message: str | None
    revision: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(
        cls,
        *,
        scene: SceneKey,
        prompt: str,
        duration_seconds: int,
        resolution: str,
        aspect_ratio: str,
        audio: bool,
        idempotency_key: str,
        requested_model: str | None = None,
        inputs: VideoGenerationInputs | None = None,
        now: datetime | None = None,
    ) -> "VideoGeneration":
        normalized_prompt = prompt.strip()
        if not normalized_prompt:
            raise ValueError("prompt must not be blank")
        route = video_route(scene)
        model = requested_model or route.primary
        spec = video_model(model)
        resolved_inputs = inputs or VideoGenerationInputs()
        if spec.motion_control:
            if not resolved_inputs.first_frame_url or not resolved_inputs.motion_video_url:
                raise ValueError("motion control requires first_frame_url and motion_video_url")
            if (
                resolved_inputs.last_frame_url
                or resolved_inputs.reference_image_urls
                or resolved_inputs.reference_video_url
                or resolved_inputs.base_video_url
            ):
                raise ValueError("motion control accepts only one image and one motion video")
        elif resolved_inputs.motion_video_url:
            raise ValueError("motion_video_url requires a motion-control model")
        fallback = route.fallback if model == route.primary else route.primary
        timestamp = now or datetime.now(UTC)
        digest = canonical_digest(
            {
                "scene": scene.value,
                "prompt": normalized_prompt,
                "requested_model": requested_model,
                "model": model,
                "fallback_model": fallback,
                "duration_seconds": duration_seconds,
                "resolution": resolution,
                "aspect_ratio": aspect_ratio,
                "audio": audio,
                "inputs": resolved_inputs.to_dict(),
            }
        )
        return cls(
            id=uuid4(),
            idempotency_key=idempotency_key,
            input_digest=digest,
            scene=scene,
            prompt=normalized_prompt,
            requested_model=requested_model,
            model=model,
            fallback_model=fallback,
            duration_seconds=duration_seconds,
            resolution=resolution,
            aspect_ratio=aspect_ratio,
            audio=audio,
            inputs=resolved_inputs,
            status=VideoGenerationStatus.QUEUED,
            provider=None,
            provider_task_id=None,
            artifact=None,
            error_code=None,
            error_message=None,
            revision=1,
            created_at=timestamp,
            updated_at=timestamp,
        )

    def mark_submitted(
        self,
        *,
        provider: str,
        provider_task_id: str,
        model: str,
        now: datetime | None = None,
    ) -> "VideoGeneration":
        self._require({VideoGenerationStatus.QUEUED})
        if not provider or not provider_task_id:
            raise ValueError("provider and provider_task_id are required")
        video_model(model)
        return replace(
            self,
            status=VideoGenerationStatus.SUBMITTED,
            provider=provider,
            provider_task_id=provider_task_id,
            model=model,
            revision=self.revision + 1,
            updated_at=now or datetime.now(UTC),
        )

    def mark_running(self, *, now: datetime | None = None) -> "VideoGeneration":
        self._require({VideoGenerationStatus.SUBMITTED})
        return replace(
            self,
            status=VideoGenerationStatus.RUNNING,
            revision=self.revision + 1,
            updated_at=now or datetime.now(UTC),
        )

    def mark_succeeded(
        self,
        artifact: VideoGenerationArtifact,
        *,
        now: datetime | None = None,
    ) -> "VideoGeneration":
        self._require({VideoGenerationStatus.SUBMITTED, VideoGenerationStatus.RUNNING})
        return replace(
            self,
            status=VideoGenerationStatus.SUCCEEDED,
            artifact=artifact,
            error_code=None,
            error_message=None,
            revision=self.revision + 1,
            updated_at=now or datetime.now(UTC),
        )

    def mark_failed(
        self,
        *,
        error_code: str,
        error_message: str,
        now: datetime | None = None,
    ) -> "VideoGeneration":
        self._require(
            {
                VideoGenerationStatus.QUEUED,
                VideoGenerationStatus.SUBMITTED,
                VideoGenerationStatus.RUNNING,
            }
        )
        if not error_code:
            raise ValueError("error_code is required")
        return replace(
            self,
            status=VideoGenerationStatus.FAILED,
            error_code=error_code,
            error_message=error_message[:2000],
            revision=self.revision + 1,
            updated_at=now or datetime.now(UTC),
        )

    def _require(self, allowed: set[VideoGenerationStatus]) -> None:
        if self.status not in allowed:
            raise InvalidVideoGenerationTransition(f"cannot transition from {self.status.value}")


def _require_https(value: str | None, field: str) -> None:
    if value is None:
        return
    if not value.startswith("https://"):
        raise ValueError(f"{field} must be an https URL")
    if len(value) > 4096:
        raise ValueError(f"{field} is too long")


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
