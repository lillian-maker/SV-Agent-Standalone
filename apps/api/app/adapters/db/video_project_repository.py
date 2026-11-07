from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_project_models import (
    VideoProjectEventRecord,
    VideoProjectRecord,
)
from app.domain.video.projects import (
    VideoProject,
    VideoProjectRevisionConflict,
    VideoProjectStatus,
    VideoProjectStep,
)
from app.domain.video.scenes import SceneKey
from app.ports.video_project_journal import PROVIDER_RECEIPT_EVENT_TYPES


class VideoProjectRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, project: VideoProject) -> None:
        self._session.add(_record(project))
        await self._session.flush()

    async def get(self, project_id: UUID) -> VideoProject | None:
        record = await self._session.get(VideoProjectRecord, project_id)
        return _entity(record) if record is not None else None

    async def get_for_update(self, project_id: UUID) -> VideoProject | None:
        record = await self._session.scalar(
            select(VideoProjectRecord).where(VideoProjectRecord.id == project_id).with_for_update()
        )
        return _entity(record) if record is not None else None

    async def save(self, project: VideoProject) -> None:
        result = await self._session.execute(
            update(VideoProjectRecord)
            .where(
                VideoProjectRecord.id == project.id,
                VideoProjectRecord.revision == project.revision - 1,
            )
            .values(
                title=project.title,
                brief=project.brief,
                status=project.status.value,
                steps=[step.to_dict() for step in project.steps],
                current_step_index=project.current_step_index,
                revision=project.revision,
                updated_at=project.updated_at,
            )
        )
        if getattr(result, "rowcount", 0) != 1:
            raise VideoProjectRevisionConflict(
                f"video project {project.id} was updated concurrently"
            )

    async def append_event(
        self,
        project_id: UUID,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        created_at: datetime | None = None,
    ) -> None:
        self._session.add(
            VideoProjectEventRecord(
                project_id=project_id,
                event_type=event_type,
                payload=payload or {},
                created_at=created_at or datetime.now(UTC),
            )
        )
        await self._session.flush()

    async def list_provider_events(
        self,
        project_id: UUID,
        *,
        limit: int = 200,
    ) -> list[VideoProjectEventRecord]:
        records = await self._session.scalars(
            select(VideoProjectEventRecord)
            .where(
                VideoProjectEventRecord.project_id == project_id,
                VideoProjectEventRecord.event_type.in_(PROVIDER_RECEIPT_EVENT_TYPES),
            )
            .order_by(VideoProjectEventRecord.sequence)
            .limit(limit)
        )
        return list(records)

    async def list_recent(self, *, limit: int = 50) -> list[VideoProject]:
        records = await self._session.scalars(
            select(VideoProjectRecord).order_by(VideoProjectRecord.created_at.desc()).limit(limit)
        )
        return [_entity(record) for record in records]


def _record(project: VideoProject) -> VideoProjectRecord:
    return VideoProjectRecord(
        id=project.id,
        scene_key=project.scene.value,
        title=project.title,
        brief=project.brief,
        status=project.status.value,
        steps=[step.to_dict() for step in project.steps],
        current_step_index=project.current_step_index,
        revision=project.revision,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def _entity(record: VideoProjectRecord) -> VideoProject:
    return VideoProject(
        id=record.id,
        scene=SceneKey(record.scene_key),
        title=record.title,
        brief=record.brief,
        status=VideoProjectStatus(record.status),
        steps=tuple(VideoProjectStep.from_dict(step) for step in record.steps),
        current_step_index=record.current_step_index,
        revision=record.revision,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )
