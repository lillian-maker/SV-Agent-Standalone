from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.video_generation_repository import VideoGenerationRepository
from app.domain.video.generation import VideoGeneration


class DbVideoGenerationPersister:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def persist(
        self,
        generation: VideoGeneration,
        event_type: str,
        payload: dict[str, Any],
        *,
        save: bool = True,
    ) -> None:
        async with self._session_factory() as session, session.begin():
            repository = VideoGenerationRepository(session)
            if save:
                await repository.save(generation)
            await repository.append_event(
                generation.id,
                event_type,
                payload,
                created_at=generation.updated_at,
            )

    async def has_event(self, generation_id: UUID, event_type: str) -> bool:
        async with self._session_factory() as session:
            return await VideoGenerationRepository(session).has_event(generation_id, event_type)


async def get_video_generation(
    session_factory: async_sessionmaker[AsyncSession],
    generation_id: UUID,
) -> VideoGeneration | None:
    async with session_factory() as session:
        return await VideoGenerationRepository(session).get(generation_id)
