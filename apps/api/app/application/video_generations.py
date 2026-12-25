from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_generation_repository import VideoGenerationRepository
from app.domain.video.generation import VideoGeneration


class VideoGenerationNotFound(Exception):
    code = "VIDEO_GENERATION_NOT_FOUND"


class VideoGenerationService:
    """Read-only history access for retired video-generations records."""

    def __init__(self, session: AsyncSession) -> None:
        self._repository = VideoGenerationRepository(session)

    async def get(self, generation_id: UUID) -> VideoGeneration:
        generation = await self._repository.get(generation_id)
        if generation is None:
            raise VideoGenerationNotFound(str(generation_id))
        return generation

    async def list_recent(self, *, limit: int = 50) -> list[VideoGeneration]:
        return await self._repository.list_recent(limit=limit)
