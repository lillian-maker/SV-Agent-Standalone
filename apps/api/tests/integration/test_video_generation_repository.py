import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_generation_repository import VideoGenerationRepository
from app.domain.video.generation import (
    VideoGeneration,
    VideoGenerationRevisionConflict,
    VideoGenerationStatus,
)
from app.domain.video.scenes import SceneKey


def _generation(key: str = "repository-001") -> VideoGeneration:
    return VideoGeneration.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        prompt="A product on a kitchen counter.",
        duration_seconds=5,
        resolution="720p",
        aspect_ratio="9:16",
        audio=False,
        idempotency_key=key,
    )


async def test_repository_round_trip_and_idempotency(
    db_session: AsyncSession,
) -> None:
    repository = VideoGenerationRepository(db_session)
    generation = _generation()
    await repository.add(generation)
    await repository.append_event(
        generation.id, "video.generation.queued", {"model": generation.model}
    )

    assert await repository.get(generation.id) == generation
    assert await repository.get_by_idempotency("repository-001") == generation
    assert await repository.has_event(generation.id, "video.generation.queued")
    assert not await repository.has_event(generation.id, "video.generation.submit_attempted")


async def test_repository_enforces_revision_guards(
    db_session: AsyncSession,
) -> None:
    repository = VideoGenerationRepository(db_session)
    generation = _generation("repository-002")
    await repository.add(generation)
    submitted = generation.mark_submitted(
        provider="tokenhub",
        provider_task_id="task-1",
        model="minimax-video-h3",
    )
    await repository.save(submitted)

    loaded = await repository.get(generation.id)
    assert loaded is not None
    assert loaded.status is VideoGenerationStatus.SUBMITTED

    with pytest.raises(VideoGenerationRevisionConflict):
        await repository.save(submitted)
