from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_generation_models import (
    VideoGenerationEventRecord,
    VideoGenerationRecord,
)
from app.domain.video.generation import (
    VideoGeneration,
    VideoGenerationArtifact,
    VideoGenerationInputs,
    VideoGenerationRevisionConflict,
    VideoGenerationStatus,
)
from app.domain.video.scenes import SceneKey


class VideoGenerationRepository:
    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def add(self, generation: VideoGeneration) -> None:
        self._session.add(_record(generation, tenant_id=self._tenant_id))
        await self._session.flush()

    async def get(self, generation_id: UUID) -> VideoGeneration | None:
        record = await self._session.scalar(
            select(VideoGenerationRecord).where(
                VideoGenerationRecord.id == generation_id,
                VideoGenerationRecord.tenant_id == self._tenant_id,
            )
        )
        return _entity(record) if record is not None else None

    async def get_by_idempotency(self, key: str) -> VideoGeneration | None:
        record = await self._session.scalar(
            select(VideoGenerationRecord).where(
                VideoGenerationRecord.tenant_id == self._tenant_id,
                VideoGenerationRecord.idempotency_key == key,
            )
        )
        return _entity(record) if record is not None else None

    async def get_for_update(self, generation_id: UUID) -> VideoGeneration | None:
        record = await self._session.scalar(
            select(VideoGenerationRecord)
            .where(
                VideoGenerationRecord.id == generation_id,
                VideoGenerationRecord.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        return _entity(record) if record is not None else None

    async def save(self, generation: VideoGeneration) -> None:
        result = await self._session.execute(
            update(VideoGenerationRecord)
            .where(
                VideoGenerationRecord.id == generation.id,
                VideoGenerationRecord.tenant_id == self._tenant_id,
                VideoGenerationRecord.revision == generation.revision - 1,
            )
            .values(
                requested_model=generation.requested_model,
                model=generation.model,
                fallback_model=generation.fallback_model,
                status=generation.status.value,
                provider=generation.provider,
                provider_task_id=generation.provider_task_id,
                artifact=asdict(generation.artifact) if generation.artifact is not None else None,
                error_code=generation.error_code,
                error_message=generation.error_message,
                revision=generation.revision,
                updated_at=generation.updated_at,
            )
        )
        if getattr(result, "rowcount", 0) != 1:
            raise VideoGenerationRevisionConflict(
                f"video generation {generation.id} was updated concurrently"
            )

    async def append_event(
        self,
        generation_id: UUID,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        created_at: datetime | None = None,
    ) -> None:
        owner_id = await self._session.scalar(
            select(VideoGenerationRecord.id).where(
                VideoGenerationRecord.id == generation_id,
                VideoGenerationRecord.tenant_id == self._tenant_id,
            )
        )
        if owner_id is None:
            raise LookupError(f"video generation {generation_id} does not exist")
        self._session.add(
            VideoGenerationEventRecord(
                generation_id=generation_id,
                event_type=event_type,
                payload=payload or {},
                created_at=created_at or datetime.now(UTC),
            )
        )
        await self._session.flush()

    async def has_event(self, generation_id: UUID, event_type: str) -> bool:
        sequence = await self._session.scalar(
            select(VideoGenerationEventRecord.sequence)
            .join(
                VideoGenerationRecord,
                VideoGenerationRecord.id == VideoGenerationEventRecord.generation_id,
            )
            .where(
                VideoGenerationEventRecord.generation_id == generation_id,
                VideoGenerationRecord.tenant_id == self._tenant_id,
                VideoGenerationEventRecord.event_type == event_type,
            )
            .limit(1)
        )
        return sequence is not None

    async def list_recent(self, *, limit: int = 50) -> list[VideoGeneration]:
        records = await self._session.scalars(
            select(VideoGenerationRecord)
            .where(VideoGenerationRecord.tenant_id == self._tenant_id)
            .order_by(VideoGenerationRecord.created_at.desc())
            .limit(limit)
        )
        return [_entity(record) for record in records]


def _record(generation: VideoGeneration, *, tenant_id: UUID) -> VideoGenerationRecord:
    return VideoGenerationRecord(
        id=generation.id,
        tenant_id=tenant_id,
        idempotency_key=generation.idempotency_key,
        input_digest=generation.input_digest,
        scene_key=generation.scene.value,
        prompt=generation.prompt,
        requested_model=generation.requested_model,
        model=generation.model,
        fallback_model=generation.fallback_model,
        duration_seconds=generation.duration_seconds,
        resolution=generation.resolution,
        aspect_ratio=generation.aspect_ratio,
        audio=generation.audio,
        inputs=generation.inputs.to_dict(),
        status=generation.status.value,
        provider=generation.provider,
        provider_task_id=generation.provider_task_id,
        artifact=asdict(generation.artifact) if generation.artifact is not None else None,
        error_code=generation.error_code,
        error_message=generation.error_message,
        revision=generation.revision,
        created_at=generation.created_at,
        updated_at=generation.updated_at,
    )


def _entity(record: VideoGenerationRecord) -> VideoGeneration:
    artifact = VideoGenerationArtifact(**record.artifact) if record.artifact is not None else None
    return VideoGeneration(
        id=record.id,
        idempotency_key=record.idempotency_key,
        input_digest=record.input_digest,
        scene=SceneKey(record.scene_key),
        prompt=record.prompt,
        requested_model=record.requested_model,
        model=record.model,
        fallback_model=record.fallback_model,
        duration_seconds=record.duration_seconds,
        resolution=record.resolution,
        aspect_ratio=record.aspect_ratio,
        audio=record.audio,
        inputs=VideoGenerationInputs.from_dict(record.inputs or {}),
        status=VideoGenerationStatus(record.status),
        provider=record.provider,
        provider_task_id=record.provider_task_id,
        artifact=artifact,
        error_code=record.error_code,
        error_message=record.error_message,
        revision=record.revision,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )
