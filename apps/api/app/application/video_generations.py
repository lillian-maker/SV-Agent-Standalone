from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_generation_repository import VideoGenerationRepository
from app.domain.video.contracts import validate_video_request
from app.domain.video.generation import VideoGeneration, VideoGenerationInputs
from app.domain.video.scenes import SceneKey


class VideoGenerationIdempotencyConflict(Exception):
    code = "IDEMPOTENCY_CONFLICT"


class VideoGenerationNotFound(Exception):
    code = "VIDEO_GENERATION_NOT_FOUND"


@dataclass(frozen=True, slots=True)
class VideoGenerationCommand:
    scene: SceneKey
    prompt: str
    duration_seconds: int
    resolution: str
    aspect_ratio: str
    audio: bool
    requested_model: str | None
    inputs: VideoGenerationInputs
    idempotency_key: str


class VideoGenerationService:
    def __init__(self, session: AsyncSession) -> None:
        self._repository = VideoGenerationRepository(session)

    async def queue(self, command: VideoGenerationCommand) -> tuple[VideoGeneration, bool]:
        candidate = VideoGeneration.create(
            scene=command.scene,
            prompt=command.prompt,
            duration_seconds=command.duration_seconds,
            resolution=command.resolution,
            aspect_ratio=command.aspect_ratio,
            audio=command.audio,
            idempotency_key=command.idempotency_key,
            requested_model=command.requested_model,
            inputs=command.inputs,
        )
        existing = await self._repository.get_by_idempotency(command.idempotency_key)
        if existing is not None:
            if existing.input_digest != candidate.input_digest:
                raise VideoGenerationIdempotencyConflict(command.idempotency_key)
            return existing, False
        validate_video_request(
            model=candidate.model,
            duration_seconds=candidate.duration_seconds,
            resolution=candidate.resolution,
            aspect_ratio=candidate.aspect_ratio,
            audio=candidate.audio,
        )
        await self._repository.add(candidate)
        await self._repository.append_event(
            candidate.id,
            "video.generation.queued",
            {
                "scene_key": candidate.scene.value,
                "model": candidate.model,
                "fallback_model": candidate.fallback_model,
            },
        )
        return candidate, True

    async def get(self, generation_id: UUID) -> VideoGeneration:
        generation = await self._repository.get(generation_id)
        if generation is None:
            raise VideoGenerationNotFound(str(generation_id))
        return generation

    async def list_recent(self, *, limit: int = 50) -> list[VideoGeneration]:
        return await self._repository.list_recent(limit=limit)
